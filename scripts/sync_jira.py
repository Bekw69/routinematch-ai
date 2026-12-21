"""CLI utility to verify Jira Cloud connection, import team backlog CSV, and sync local feedback issues.

Usage:
    python scripts/sync_jira.py --check
    python scripts/sync_jira.py --import-backlog
    python scripts/sync_jira.py --sync-feedback
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.jira import BACKLOG_CSV_PATH, JiraError, check_connection, create_issue, list_project_issues, load_local_backlog
from app.storage import get_store


def cmd_check() -> int:
    if not settings.jira_configured:
        print("Jira is not configured in .env. Set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEY.")
        return 1
    info = check_connection()
    print(f"Connected to Jira project {info['project_key']} ({info.get('project_name', '')})")
    print(f"Board URL: {info.get('browse_url', '')}")
    return 0


def cmd_import_backlog(csv_path: Path) -> int:
    if not settings.jira_configured:
        print("Jira is not configured in .env. Configure credentials first or upload jira/backlog.csv via Jira CSV Import.")
        return 1
    backlog = load_local_backlog(csv_path)
    if not backlog:
        print(f"No backlog items found in {csv_path}")
        return 1
    existing = {it["summary"].strip().lower() for it in list_project_issues(max_results=50)}
    created = 0
    skipped = 0
    for item in backlog:
        if item["summary"].strip().lower() in existing:
            skipped += 1
            continue
        extra_desc = item.get("description") or ""
        meta = [p for p in [item.get("sprint"), f"Assignee: {item['assignee']}" if item.get("assignee") else "", f"Status: {item.get('status')}"] if p]
        full_desc = f"{extra_desc}\n\n{' · '.join(meta)}".strip()
        res = create_issue(
            summary=item["summary"],
            description=full_desc,
            issue_type=item.get("issue_type") or "Task",
            priority=item.get("priority") or None,
            labels=item.get("labels") or [],
            category="backlog",
        )
        print(f"Created {res['issue_key']}: {item['summary']}")
        created += 1
    print(f"Done. Created: {created}, skipped (already existed): {skipped}.")
    return 0


def cmd_sync_feedback() -> int:
    if not settings.jira_configured:
        print("Jira is not configured in .env.")
        return 1
    store = get_store()
    pending = store.list_unsynced_feedback_issues()
    if not pending:
        print("All local feedback issues are already synced with Jira.")
        return 0
    synced_count = 0
    for issue in pending:
        try:
            res = create_issue(
                summary=issue["summary"],
                description=issue["description"],
                category=issue["category"],
                product_id=issue.get("product_id"),
                product_name=issue.get("product_name") or "",
                page_view=issue.get("page_view") or "",
            )
            store.update_feedback_sync(
                issue["workspace_id"],
                issue["id"],
                jira_key=res["issue_key"],
                jira_url=res["issue_url"],
                sync_status="synced",
            )
            print(f"Synced {issue['local_key']} -> {res['issue_key']} ({res['issue_url']})")
            synced_count += 1
        except JiraError as exc:
            store.update_feedback_sync(
                issue["workspace_id"],
                issue["id"],
                jira_key=None,
                jira_url=None,
                sync_status="failed",
                sync_error=str(exc),
            )
            print(f"Failed {issue['local_key']}: {exc}")
    print(f"Synced {synced_count}/{len(pending)} local feedback issues.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Jira Cloud sync helper for MySelfCare.")
    parser.add_argument("--check", action="store_true", help="Verify Jira Cloud credentials and project access.")
    parser.add_argument("--import-backlog", action="store_true", help="Push jira/backlog.csv tasks to Jira Cloud (idempotent).")
    parser.add_argument("--sync-feedback", action="store_true", help="Push unsynced local SQLite feedback tickets to Jira Cloud.")
    parser.add_argument("--csv", type=Path, default=BACKLOG_CSV_PATH, help="Path to Jira backlog CSV.")
    args = parser.parse_args()

    if not (args.check or args.import_backlog or args.sync_feedback):
        parser.print_help()
        return 0

    try:
        if args.check:
            code = cmd_check()
            if code != 0:
                return code
        if args.import_backlog:
            code = cmd_import_backlog(args.csv)
            if code != 0:
                return code
        if args.sync_feedback:
            code = cmd_sync_feedback()
            if code != 0:
                return code
        return 0
    except JiraError as exc:
        print(f"Jira error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
