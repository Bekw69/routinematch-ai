"""Offline and mocked-cloud tests for Jira integration, feedback queue, and team backlog."""

from fastapi.testclient import TestClient

from app import jira as jira_mod
from app.config import settings
from app.main import app
from app.storage import LocalStore


client = TestClient(app)


def test_adf_builder_and_local_backlog_csv():
    adf = jira_mod.to_adf("Line 1\nLine 2\n\nSecond paragraph")
    assert adf["type"] == "doc" and adf["version"] == 1
    assert len(adf["content"]) == 2
    assert adf["content"][0]["content"][0]["text"] == "Line 1\nLine 2"

    backlog = jira_mod.load_local_backlog()
    assert len(backlog) >= 15
    buckets = {item["status_bucket"] for item in backlog}
    assert {"done", "in_progress", "todo"} <= buckets
    assert all(item["key"] and item["summary"] for item in backlog)


def test_feedback_offline_sqlite_crud_and_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "jira_offline.db"), raising=False)
    monkeypatch.setattr(settings, "jira_base_url", "")
    monkeypatch.setattr(settings, "jira_email", "")
    monkeypatch.setattr(settings, "jira_api_token", "")

    ws_a = {"X-Workspace-Id": "ws-jira-user-a"}
    ws_b = {"X-Workspace-Id": "ws-jira-user-b"}

    r_create = client.post(
        "/api/feedback",
        headers=ws_a,
        json={
            "category": "catalog",
            "summary": "Wrong price on cleanser",
            "description": "Store shows 5200 KZT instead of 4500 KZT.",
            "product_id": "sk-cln-01",
            "product_name": "Vanicream Gentle Facial Cleanser",
            "page_view": "routine",
        },
    )
    assert r_create.status_code == 200
    payload = r_create.json()
    assert payload["jira_configured"] is False
    issue = payload["issue"]
    assert issue["local_key"] == "LOCAL-1"
    assert issue["sync_status"] == "local_only"
    assert issue["jira_key"] is None

    # Workspace isolation: user B cannot see or delete user A's ticket
    assert client.get("/api/feedback", headers=ws_b).json()["issues"] == []
    assert client.delete(f"/api/feedback/{issue['id']}", headers=ws_b).status_code == 404

    # User A sees the ticket and can delete it
    listed = client.get("/api/feedback", headers=ws_a).json()["issues"]
    assert len(listed) == 1 and listed[0]["id"] == issue["id"]

    # Offline board returns structured local backlog from jira/backlog.csv
    board = client.get("/api/jira/board", headers=ws_a)
    assert board.status_code == 200
    assert board.json()["source"] == "local_backlog"
    assert len(board.json()["issues"]) >= 15

    # Deleting works cleanly
    assert client.delete(f"/api/feedback/{issue['id']}", headers=ws_a).status_code == 200
    assert client.get("/api/feedback", headers=ws_a).json()["issues"] == []


def test_feedback_live_jira_sync_and_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "jira_live.db"), raising=False)
    monkeypatch.setattr(settings, "jira_base_url", "https://example.atlassian.net")
    monkeypatch.setattr(settings, "jira_email", "team@example.com")
    monkeypatch.setattr(settings, "jira_api_token", "dummy-token-for-unit-test")
    monkeypatch.setattr(settings, "jira_project_key", "MSC")

    ws = {"X-Workspace-Id": "ws-jira-live"}

    # 1. Simulate transient Jira outage -> ticket is still safely saved locally with sync_status=failed
    def fail_create(**kwargs):
        raise jira_mod.JiraError("Jira HTTP 503")

    monkeypatch.setattr(jira_mod, "create_issue", fail_create)
    r_fail = client.post(
        "/api/feedback",
        headers=ws,
        json={"category": "bug", "summary": "Slider arrow clips on narrow screen", "description": "At 800px width."},
    )
    assert r_fail.status_code == 200
    failed_issue = r_fail.json()["issue"]
    assert failed_issue["sync_status"] == "failed"
    assert "503" in failed_issue["sync_error"]

    # 2. Retry sync when Jira recovers -> transitions cleanly to synced with real key & URL
    captured = {}

    def ok_create(**kwargs):
        captured.update(kwargs)
        return {
            "synced": True,
            "issue_id": "10042",
            "issue_key": "MSC-42",
            "issue_url": "https://example.atlassian.net/browse/MSC-42",
        }

    monkeypatch.setattr(jira_mod, "create_issue", ok_create)
    r_sync = client.post(f"/api/feedback/{failed_issue['id']}/sync", headers=ws)
    assert r_sync.status_code == 200
    synced_issue = r_sync.json()["issue"]
    assert synced_issue["sync_status"] == "synced"
    assert synced_issue["jira_key"] == "MSC-42"
    assert synced_issue["jira_url"] == "https://example.atlassian.net/browse/MSC-42"
    assert captured["summary"] == "Slider arrow clips on narrow screen"

    # 3. Live board path when Jira responds
    monkeypatch.setattr(
        jira_mod,
        "list_project_issues",
        lambda max_results=25: [
            {
                "key": "MSC-42",
                "summary": "Slider arrow clips on narrow screen",
                "status": "To Do",
                "status_bucket": "todo",
                "issue_type": "Bug",
                "priority": "Medium",
                "assignee": "Beknazar",
                "labels": ["myselfcare"],
                "sprint": "",
                "story_points": None,
                "url": "https://example.atlassian.net/browse/MSC-42",
            }
        ],
    )
    r_board = client.get("/api/jira/board", headers=ws)
    assert r_board.status_code == 200
    assert r_board.json()["source"] == "jira_live"
    assert r_board.json()["issues"][0]["key"] == "MSC-42"
