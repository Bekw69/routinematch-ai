"""Lightweight SQLite persistence for profiles, shelf, routines, pins, and chat history."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DATA_DIR


DEFAULT_DB_PATH = DATA_DIR / "routinematch.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LocalStore:
    """Thread-safe SQLite store isolated per workspace_id (zero external DB dependencies)."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    workspace_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    avatar_data_url TEXT,
                    profile_json TEXT,
                    currency TEXT NOT NULL DEFAULT 'KZT',
                    pinned_slots_json TEXT NOT NULL DEFAULT '{}',
                    routine_json TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shelf_items (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    product_id TEXT,
                    name TEXT NOT NULL,
                    brand TEXT NOT NULL DEFAULT '',
                    domain TEXT NOT NULL,
                    category TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'using',
                    in_active_routine INTEGER NOT NULL DEFAULT 1,
                    opened_date TEXT,
                    pao_months INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    price_usd REAL,
                    estimated_days_supply INTEGER,
                    ingredients_known INTEGER NOT NULL DEFAULT 0,
                    key_ingredients_json TEXT NOT NULL DEFAULT '[]',
                    usage_time TEXT NOT NULL DEFAULT 'По необходимости',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_shelf_workspace
                    ON shelf_items(workspace_id, status);

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    ai_source TEXT NOT NULL DEFAULT 'user',
                    proposal_json TEXT,
                    proposal_status TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_chat_workspace
                    ON chat_messages(workspace_id, created_at);
                """
            )
            # Idempotent migration for existing SQLite databases created before v0.3
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(workspaces)").fetchall()}
            if "display_name" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
            if "avatar_data_url" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN avatar_data_url TEXT")

    def _ensure_workspace(self, conn: sqlite3.Connection, workspace_id: str) -> None:
        conn.execute(
            """
            INSERT OR IGNORE INTO workspaces (workspace_id, currency, pinned_slots_json, updated_at)
            VALUES (?, 'KZT', '{}', ?)
            """,
            (workspace_id, _utc_now()),
        )

    # --- Workspace / Profile / Routine / Pins ---

    def get_workspace_state(self, workspace_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT * FROM workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            shelf = self.list_shelf_items(workspace_id)
            chat = self.list_chat_messages(workspace_id)
            profile_obj = json.loads(row["profile_json"]) if row and row["profile_json"] else None
            display_name = (row["display_name"] if row else "") or (
                (profile_obj.get("display_name") or "") if isinstance(profile_obj, dict) else ""
            )
            return {
                "workspace_id": workspace_id,
                "display_name": display_name,
                "avatar_data_url": row["avatar_data_url"] if row else None,
                "currency": row["currency"] if row else "KZT",
                "profile": profile_obj,
                "pinned_slots": json.loads(row["pinned_slots_json"]) if row and row["pinned_slots_json"] else {},
                "routine": json.loads(row["routine_json"]) if row and row["routine_json"] else None,
                "shelf": shelf,
                "chat": chat,
                "updated_at": row["updated_at"] if row else _utc_now(),
            }

    def update_identity(
        self,
        workspace_id: str,
        display_name: Optional[str] = None,
        avatar_data_url: Optional[str] = None,
        remove_avatar: bool = False,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT display_name, avatar_data_url, profile_json FROM workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            cur_name = row["display_name"] if row else ""
            cur_avatar = row["avatar_data_url"] if row else None
            profile_json = row["profile_json"] if row else None

            new_name = cur_name if display_name is None else display_name.strip()[:60]
            if remove_avatar:
                new_avatar = None
            elif avatar_data_url is not None:
                new_avatar = avatar_data_url or None
            else:
                new_avatar = cur_avatar

            if profile_json and display_name is not None:
                prof = json.loads(profile_json)
                prof["display_name"] = new_name
                profile_json = json.dumps(prof, ensure_ascii=False)

            conn.execute(
                """
                UPDATE workspaces
                SET display_name = ?, avatar_data_url = ?, profile_json = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (new_name, new_avatar, profile_json, _utc_now(), workspace_id),
            )
        return {"display_name": new_name, "avatar_data_url": new_avatar}

    def save_profile(self, workspace_id: str, profile: dict[str, Any]) -> None:
        currency = profile.get("currency", "KZT")
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT display_name FROM workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            existing_name = row["display_name"] if row else ""
            prof_name = (profile.get("display_name") or "").strip()[:60]
            final_name = prof_name if "display_name" in profile and prof_name else existing_name
            if final_name and not profile.get("display_name"):
                profile = {**profile, "display_name": final_name}
            conn.execute(
                """
                UPDATE workspaces
                SET profile_json = ?, currency = ?, display_name = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (json.dumps(profile, ensure_ascii=False), currency, final_name, _utc_now(), workspace_id),
            )

    def set_currency(self, workspace_id: str, currency: str) -> None:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT profile_json FROM workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            profile_json = row["profile_json"] if row else None
            if profile_json:
                prof = json.loads(profile_json)
                prof["currency"] = currency
                profile_json = json.dumps(prof, ensure_ascii=False)
            conn.execute(
                """
                UPDATE workspaces
                SET currency = ?, profile_json = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (currency, profile_json, _utc_now(), workspace_id),
            )

    def save_routine(self, workspace_id: str, routine: dict[str, Any]) -> None:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                "UPDATE workspaces SET routine_json = ?, updated_at = ? WHERE workspace_id = ?",
                (json.dumps(routine, ensure_ascii=False), _utc_now(), workspace_id),
            )

    def get_pinned_slots(self, workspace_id: str) -> dict[str, str]:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT pinned_slots_json FROM workspaces WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            return json.loads(row["pinned_slots_json"]) if row and row["pinned_slots_json"] else {}

    def set_pinned_slots(self, workspace_id: str, pinned_slots: dict[str, str]) -> dict[str, str]:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                "UPDATE workspaces SET pinned_slots_json = ?, updated_at = ? WHERE workspace_id = ?",
                (json.dumps(pinned_slots, ensure_ascii=False), _utc_now(), workspace_id),
            )
        return pinned_slots

    def reset_workspace(self, workspace_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM shelf_items WHERE workspace_id = ?", (workspace_id,))
            conn.execute("DELETE FROM chat_messages WHERE workspace_id = ?", (workspace_id,))
            conn.execute("DELETE FROM workspaces WHERE workspace_id = ?", (workspace_id,))
            self._ensure_workspace(conn, workspace_id)

    # --- Shelf CRUD ---

    @staticmethod
    def _row_to_shelf(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "product_id": row["product_id"],
            "name": row["name"],
            "brand": row["brand"],
            "domain": row["domain"],
            "category": row["category"],
            "status": row["status"],
            "in_active_routine": bool(row["in_active_routine"]),
            "opened_date": row["opened_date"],
            "pao_months": row["pao_months"],
            "notes": row["notes"],
            "price_usd": row["price_usd"],
            "estimated_days_supply": row["estimated_days_supply"],
            "ingredients_known": bool(row["ingredients_known"]),
            "key_ingredients": json.loads(row["key_ingredients_json"] or "[]"),
            "usage_time": row["usage_time"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_shelf_items(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM shelf_items WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
            return [self._row_to_shelf(r) for r in rows]

    def get_shelf_item(self, workspace_id: str, item_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shelf_items WHERE workspace_id = ? AND id = ?",
                (workspace_id, item_id),
            ).fetchone()
            return self._row_to_shelf(row) if row else None

    def upsert_shelf_item(self, workspace_id: str, item: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)

            # Avoid duplicate catalog product_id entries in the same workspace: update existing item instead
            existing_id = item.get("id")
            if not existing_id and item.get("product_id"):
                row = conn.execute(
                    "SELECT id FROM shelf_items WHERE workspace_id = ? AND product_id = ?",
                    (workspace_id, item["product_id"]),
                ).fetchone()
                if row:
                    existing_id = row["id"]

            item_id = existing_id or f"sh-{uuid.uuid4().hex[:10]}"
            status = item.get("status", "using")
            in_active = bool(item.get("in_active_routine", status == "using"))
            if status in ("finished", "disliked", "wishlist"):
                in_active = False

            exists = conn.execute(
                "SELECT id, created_at FROM shelf_items WHERE workspace_id = ? AND id = ?",
                (workspace_id, item_id),
            ).fetchone()

            if exists:
                conn.execute(
                    """
                    UPDATE shelf_items
                    SET product_id = ?, name = ?, brand = ?, domain = ?, category = ?,
                        status = ?, in_active_routine = ?, opened_date = ?, pao_months = ?,
                        notes = ?, price_usd = ?, estimated_days_supply = ?,
                        ingredients_known = ?, key_ingredients_json = ?, usage_time = ?,
                        updated_at = ?
                    WHERE workspace_id = ? AND id = ?
                    """,
                    (
                        item.get("product_id"),
                        item["name"],
                        item.get("brand", ""),
                        item["domain"],
                        item["category"],
                        status,
                        1 if in_active else 0,
                        item.get("opened_date"),
                        item.get("pao_months"),
                        item.get("notes", ""),
                        item.get("price_usd"),
                        item.get("estimated_days_supply"),
                        1 if item.get("ingredients_known", False) else 0,
                        json.dumps(item.get("key_ingredients", []), ensure_ascii=False),
                        item.get("usage_time", "По необходимости"),
                        now,
                        workspace_id,
                        item_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO shelf_items (
                        id, workspace_id, product_id, name, brand, domain, category,
                        status, in_active_routine, opened_date, pao_months, notes,
                        price_usd, estimated_days_supply, ingredients_known,
                        key_ingredients_json, usage_time, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        workspace_id,
                        item.get("product_id"),
                        item["name"],
                        item.get("brand", ""),
                        item["domain"],
                        item["category"],
                        status,
                        1 if in_active else 0,
                        item.get("opened_date"),
                        item.get("pao_months"),
                        item.get("notes", ""),
                        item.get("price_usd"),
                        item.get("estimated_days_supply"),
                        1 if item.get("ingredients_known", False) else 0,
                        json.dumps(item.get("key_ingredients", []), ensure_ascii=False),
                        item.get("usage_time", "По необходимости"),
                        now,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM shelf_items WHERE workspace_id = ? AND id = ?",
                (workspace_id, item_id),
            ).fetchone()
            return self._row_to_shelf(row)

    def delete_shelf_item(self, workspace_id: str, item_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM shelf_items WHERE workspace_id = ? AND id = ?",
                (workspace_id, item_id),
            )
            return cur.rowcount > 0

    # --- Chat CRUD ---

    @staticmethod
    def _row_to_chat(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "role": row["role"],
            "content": row["content"],
            "ai_source": row["ai_source"],
            "proposal": json.loads(row["proposal_json"]) if row["proposal_json"] else None,
            "proposal_status": row["proposal_status"],
            "created_at": row["created_at"],
        }

    def list_chat_messages(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE workspace_id = ? ORDER BY created_at ASC, rowid ASC",
                (workspace_id,),
            ).fetchall()
            return [self._row_to_chat(r) for r in rows]

    def add_chat_message(
        self,
        workspace_id: str,
        role: str,
        content: str,
        ai_source: str = "user",
        proposal: Optional[dict[str, Any]] = None,
        proposal_status: Optional[str] = None,
    ) -> dict[str, Any]:
        msg_id = f"msg-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, workspace_id, role, content, ai_source,
                    proposal_json, proposal_status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    workspace_id,
                    role,
                    content,
                    ai_source,
                    json.dumps(proposal, ensure_ascii=False) if proposal else None,
                    proposal_status or ("pending" if proposal else None),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE id = ?",
                (msg_id,),
            ).fetchone()
            return self._row_to_chat(row)

    def get_chat_message(self, workspace_id: str, message_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE workspace_id = ? AND id = ?",
                (workspace_id, message_id),
            ).fetchone()
            return self._row_to_chat(row) if row else None

    def update_chat_proposal_status(self, workspace_id: str, message_id: str, status: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            conn.execute(
                "UPDATE chat_messages SET proposal_status = ? WHERE workspace_id = ? AND id = ?",
                (status, workspace_id, message_id),
            )
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE workspace_id = ? AND id = ?",
                (workspace_id, message_id),
            ).fetchone()
            return self._row_to_chat(row) if row else None

    def clear_chat(self, workspace_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM chat_messages WHERE workspace_id = ?", (workspace_id,))


_store_instance: Optional[LocalStore] = None


def get_store() -> LocalStore:
    global _store_instance
    if _store_instance is None:
        _store_instance = LocalStore()
    return _store_instance
