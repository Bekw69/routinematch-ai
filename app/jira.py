"""Jira Cloud REST API v3 client with safe Atlassian Document Format (ADF) and offline backlog fallback."""

from __future__ import annotations

import base64
import csv
import re
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import ROOT_DIR, Settings, settings


BACKLOG_CSV_PATH = ROOT_DIR / "jira" / "backlog.csv"

CATEGORY_ISSUE_TYPE: dict[str, str] = {
    "bug": "Bug",
    "catalog": "Bug",
    "idea": "Task",
}


class JiraError(RuntimeError):
    """Raised when Jira Cloud rejects or fails a request."""


def _auth_headers(cfg: Settings) -> dict[str, str]:
    raw = f"{cfg.jira_email.strip()}:{cfg.jira_api_token.strip()}".encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    return {
        "Authorization": f"Basic {encoded}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _clean_base_url(cfg: Settings) -> str:
    return cfg.jira_base_url.strip().rstrip("/")


def to_adf(text: str) -> dict[str, Any]:
    """Convert plain text into valid Atlassian Document Format (ADF v1)."""
    lines = [line.rstrip() for line in (text or "").splitlines()]
    blocks: list[dict[str, Any]] = []
    paragraph_buf: list[str] = []

    def flush() -> None:
        if not paragraph_buf:
            return
        body = "\n".join(paragraph_buf).strip()
        paragraph_buf.clear()
        if body:
            blocks.append({
                "type": "paragraph",
                "content": [{"type": "text", "text": body}],
            })

    for line in lines:
        if not line.strip():
            flush()
        else:
            paragraph_buf.append(line)
    flush()

    if not blocks:
        blocks = [{"type": "paragraph", "content": [{"type": "text", "text": "—"}]}]
    return {"type": "doc", "version": 1, "content": blocks}


def _safe_label(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip().lower()).strip("-")
    return cleaned[:40] or "general"


def check_connection(cfg: Settings = settings) -> dict[str, Any]:
    """Verify Jira Cloud credentials and project key without exposing secrets."""
    if not cfg.jira_configured:
        return {"connected": False, "configured": False, "project_key": cfg.jira_project_key.strip()}
    base = _clean_base_url(cfg)
    key = cfg.jira_project_key.strip().upper()
    try:
        with httpx.Client(timeout=cfg.jira_timeout_seconds) as client:
            resp = client.get(f"{base}/rest/api/3/project/{key}", headers=_auth_headers(cfg))
        if resp.status_code != 200:
            raise JiraError(f"Jira HTTP {resp.status_code}")
        data = resp.json()
        return {
            "connected": True,
            "configured": True,
            "project_key": data.get("key", key),
            "project_name": data.get("name", key),
            "browse_url": f"{base}/jira/software/projects/{data.get('key', key)}/boards",
        }
    except JiraError:
        raise
    except Exception as exc:
        raise JiraError(f"Не удалось подключиться к Jira: {exc}") from exc


def create_issue(
    *,
    summary: str,
    description: str = "",
    category: str = "bug",
    product_id: Optional[str] = None,
    product_name: str = "",
    page_view: str = "",
    issue_type: Optional[str] = None,
    priority: Optional[str] = None,
    labels: Optional[list[str]] = None,
    cfg: Settings = settings,
) -> dict[str, Any]:
    """Create a real Jira Cloud issue via REST API v3. Falls back from Bug to Task if Bug is unavailable."""
    if not cfg.jira_configured:
        raise JiraError("Jira не настроена в переменных окружения.")

    base = _clean_base_url(cfg)
    project_key = cfg.jira_project_key.strip().upper()
    primary_type = issue_type or CATEGORY_ISSUE_TYPE.get(category, "Task")

    details: list[str] = []
    if description.strip():
        details.append(description.strip())
    meta_lines: list[str] = []
    if product_name or product_id:
        meta_lines.append(f"Товар: {product_name or '—'}" + (f" (ID: {product_id})" if product_id else ""))
    if page_view:
        meta_lines.append(f"Раздел интерфейса: {page_view}")
    meta_lines.append("Источник: MySelfCare Web App")
    details.append("\n".join(meta_lines))

    merged_labels = ["myselfcare", "user-feedback", _safe_label(category)]
    for lb in labels or []:
        safe = _safe_label(lb)
        if safe not in merged_labels:
            merged_labels.append(safe)

    def _post_with_type(itype: str) -> httpx.Response:
        fields: dict[str, Any] = {
            "project": {"key": project_key},
            "summary": summary.strip()[:240],
            "description": to_adf("\n\n".join(details)),
            "issuetype": {"name": itype},
            "labels": merged_labels,
        }
        if priority:
            fields["priority"] = {"name": priority}
        with httpx.Client(timeout=cfg.jira_timeout_seconds) as client:
            return client.post(
                f"{base}/rest/api/3/issue",
                headers=_auth_headers(cfg),
                json={"fields": fields},
            )

    try:
        resp = _post_with_type(primary_type)
        if resp.status_code == 400 and primary_type != "Task":
            # Some team-managed Jira projects only enable "Task" by default.
            resp = _post_with_type("Task")
        if resp.status_code not in (200, 201):
            detail = ""
            try:
                err_json = resp.json()
                msgs = err_json.get("errorMessages") or list((err_json.get("errors") or {}).values())
                detail = "; ".join(str(m) for m in msgs[:2])
            except Exception:
                detail = resp.text[:160]
            raise JiraError(f"Jira HTTP {resp.status_code}" + (f": {detail}" if detail else ""))
        data = resp.json()
        key = data.get("key") or ""
        if not key:
            raise JiraError("Jira не вернула ключ задачи.")
        return {
            "synced": True,
            "issue_id": str(data.get("id") or ""),
            "issue_key": key,
            "issue_url": f"{base}/browse/{key}",
        }
    except JiraError:
        raise
    except Exception as exc:
        raise JiraError(f"Ошибка соединения с Jira: {exc}") from exc


def list_project_issues(max_results: int = 25, cfg: Settings = settings) -> list[dict[str, Any]]:
    """Fetch latest project issues from Jira Cloud via REST API v3 JQL search."""
    if not cfg.jira_configured:
        return []
    base = _clean_base_url(cfg)
    project_key = cfg.jira_project_key.strip().upper()
    payload = {
        "jql": f"project = {project_key} ORDER BY updated DESC",
        "maxResults": max(1, min(max_results, 50)),
        "fields": ["summary", "status", "issuetype", "priority", "assignee", "labels", "updated"],
    }
    try:
        with httpx.Client(timeout=cfg.jira_timeout_seconds) as client:
            resp = client.post(
                f"{base}/rest/api/3/search/jql",
                headers=_auth_headers(cfg),
                json=payload,
            )
        if resp.status_code != 200:
            raise JiraError(f"Jira HTTP {resp.status_code}")
        issues = []
        for raw in resp.json().get("issues") or []:
            fields = raw.get("fields") or {}
            status_obj = fields.get("status") or {}
            status_cat = ((status_obj.get("statusCategory") or {}).get("key") or "new").lower()
            assignee_obj = fields.get("assignee") or {}
            key = raw.get("key") or ""
            issues.append({
                "key": key,
                "summary": fields.get("summary") or "",
                "status": status_obj.get("name") or "To Do",
                "status_bucket": "done" if status_cat == "done" else ("in_progress" if status_cat == "indeterminate" else "todo"),
                "issue_type": (fields.get("issuetype") or {}).get("name") or "Task",
                "priority": (fields.get("priority") or {}).get("name") or "Medium",
                "assignee": assignee_obj.get("displayName") or "",
                "labels": list(fields.get("labels") or []),
                "sprint": "",
                "story_points": None,
                "url": f"{base}/browse/{key}" if key else "",
            })
        return issues
    except JiraError:
        raise
    except Exception as exc:
        raise JiraError(f"Не удалось загрузить задачи из Jira: {exc}") from exc


def load_local_backlog(csv_path: Path = BACKLOG_CSV_PATH) -> list[dict[str, Any]]:
    """Load the project's structured Jira backlog CSV for offline board display and CLI import."""
    if not csv_path.exists():
        return []
    items: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for idx, row in enumerate(reader, start=1):
            status = (row.get("Status") or "To Do").strip()
            norm = status.lower()
            bucket = "done" if norm in ("done", "готово", "closed") else (
                "in_progress" if norm in ("in progress", "в работе", "in review") else "todo"
            )
            pts_raw = (row.get("Story Points") or "").strip()
            items.append({
                "key": (row.get("Issue Key") or f"MSC-{idx}").strip(),
                "summary": (row.get("Summary") or "").strip(),
                "description": (row.get("Description") or "").strip(),
                "status": status,
                "status_bucket": bucket,
                "issue_type": (row.get("Issue Type") or "Task").strip(),
                "priority": (row.get("Priority") or "Medium").strip(),
                "assignee": (row.get("Assignee") or "").strip(),
                "labels": [lb.strip() for lb in (row.get("Labels") or "").split() if lb.strip()],
                "sprint": (row.get("Sprint") or "").strip(),
                "story_points": int(pts_raw) if pts_raw.isdigit() else None,
                "url": "",
            })
    return items
