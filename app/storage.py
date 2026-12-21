"""Lightweight SQLite persistence for profiles, shelf, routines, pins, and chat history."""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from threading import local
from contextlib import closing, contextmanager
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from app.auth import GENDER_PROFILE_LABELS_RU, GENDER_PROFILE_TO_USER_GENDER
from app.config import DATA_DIR


DEFAULT_DB_PATH = DATA_DIR / "routinematch.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LocalStore:
    """Thread-safe SQLite store isolated per workspace_id (zero external DB dependencies)."""

    # Cleared on reset and moved to the account when a guest registers.
    WORKSPACE_TABLES = ("shares", "care_marks", "care_days", "purchases", "memories", "price_notes", "diary", "feedback_issues")

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._transaction = local()
        self._init_schema()

    @contextmanager
    def apply_transaction(self):
        """Re-use one connection for all synchronous operations in a chat confirmation."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._transaction.connection = conn
            try:
                yield
            finally:
                del self._transaction.connection

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        active = getattr(self._transaction, "connection", None)
        if active is not None:
            yield active
            return
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        # Without this a deleted photo or note stays readable in the free space of the file.
        conn.execute("PRAGMA secure_delete = ON")
        with closing(conn), conn:
            yield conn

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

                CREATE TABLE IF NOT EXISTS shares (
                    workspace_id TEXT PRIMARY KEY,
                    token TEXT UNIQUE NOT NULL,
                    settings_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS care_marks (
                    workspace_id TEXT NOT NULL,
                    day TEXT NOT NULL,
                    period TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, day, period, item_id)
                );

                CREATE TABLE IF NOT EXISTS care_days (
                    workspace_id TEXT NOT NULL,
                    day TEXT NOT NULL,
                    period TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, day, period)
                );

                CREATE TABLE IF NOT EXISTS purchases (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    shelf_item_id TEXT,
                    product_id TEXT,
                    name TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    category TEXT NOT NULL,
                    store_name TEXT NOT NULL DEFAULT '',
                    price_usd REAL NOT NULL,
                    saved_usd REAL NOT NULL DEFAULT 0,
                    purchased_on TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_purchases_workspace
                    ON purchases(workspace_id, purchased_on);

                CREATE TABLE IF NOT EXISTS price_notes (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    item_key TEXT NOT NULL,
                    store TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    seen_on TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_price_notes_workspace
                    ON price_notes(workspace_id, item_key);

                CREATE TABLE IF NOT EXISTS diary (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    day TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    photo TEXT,
                    thumb TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_diary_workspace
                    ON diary(workspace_id, day);

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_memories_workspace
                    ON memories(workspace_id);

                CREATE TABLE IF NOT EXISTS feedback_issues (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    local_key TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'bug',
                    summary TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    product_id TEXT,
                    product_name TEXT NOT NULL DEFAULT '',
                    page_view TEXT NOT NULL DEFAULT '',
                    jira_key TEXT,
                    jira_url TEXT,
                    sync_status TEXT NOT NULL DEFAULT 'local_only',
                    sync_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_feedback_workspace
                    ON feedback_issues(workspace_id, created_at);

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    login TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    gender_profile TEXT NOT NULL DEFAULT 'individual',
                    password_hash TEXT NOT NULL,
                    workspace_id TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_user
                    ON sessions(user_id);
                """
            )
            if not any(row["name"] == "products_json" for row in conn.execute("PRAGMA table_info(chat_messages)")):
                conn.execute("ALTER TABLE chat_messages ADD COLUMN products_json TEXT")
            # Idempotent migration for existing SQLite databases created before v0.3
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(workspaces)").fetchall()}
            if "display_name" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
            if "avatar_data_url" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN avatar_data_url TEXT")
            if "bio" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN bio TEXT NOT NULL DEFAULT ''")
            if "city" not in cols:
                conn.execute("ALTER TABLE workspaces ADD COLUMN city TEXT")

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
                "bio": row["bio"] if row else "",
                "city": row["city"] if row else None,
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
        bio: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute(
                "SELECT display_name, avatar_data_url, bio, profile_json FROM workspaces WHERE workspace_id = ?",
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

            new_bio = (row["bio"] if row else "") if bio is None else " ".join(bio.split())[:160]

            if profile_json and display_name is not None:
                prof = json.loads(profile_json)
                prof["display_name"] = new_name
                profile_json = json.dumps(prof, ensure_ascii=False)

            conn.execute(
                """
                UPDATE workspaces
                SET display_name = ?, avatar_data_url = ?, bio = ?, profile_json = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (new_name, new_avatar, new_bio, profile_json, _utc_now(), workspace_id),
            )
            if display_name is not None:
                conn.execute(
                    "UPDATE users SET display_name = ? WHERE workspace_id = ?",
                    (new_name, workspace_id),
                )
        return {"display_name": new_name, "avatar_data_url": new_avatar, "bio": new_bio}

    def set_stores(self, workspace_id: str, stores: list[str]) -> Optional[dict[str, Any]]:
        """Save store preferences in an existing profile. Returns the profile, or None without one."""
        return self.update_profile(workspace_id, stores=stores)

    def update_profile(self, workspace_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        """Change fields of an existing profile. Returns the profile, or None without one."""
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute("SELECT profile_json FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
            if not row or not row["profile_json"]:
                return None
            profile = {**json.loads(row["profile_json"]), **fields}
            conn.execute(
                "UPDATE workspaces SET profile_json = ?, updated_at = ? WHERE workspace_id = ?",
                (json.dumps(profile, ensure_ascii=False), _utc_now(), workspace_id),
            )
            return profile

    def set_gender(self, workspace_id: str, gender: str) -> None:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            row = conn.execute("SELECT profile_json FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
            if row["profile_json"]:
                profile = {**json.loads(row["profile_json"]), "gender": gender}
                conn.execute("UPDATE workspaces SET profile_json = ?, updated_at = ? WHERE workspace_id = ?",
                             (json.dumps(profile, ensure_ascii=False), _utc_now(), workspace_id))

    def set_city(self, workspace_id: str, city: Optional[str]) -> None:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute("UPDATE workspaces SET city = ?, updated_at = ? WHERE workspace_id = ?", (city, _utc_now(), workspace_id))

    # --- Public profile link ---

    def get_share(self, workspace_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shares WHERE workspace_id = ?", (workspace_id,)).fetchone()
            return {"token": row["token"], "settings": json.loads(row["settings_json"])} if row else None

    def save_share(self, workspace_id: str, share_settings: dict[str, Any]) -> dict[str, Any]:
        """Create the link or update what it shows. The address stays the same until the link is turned off."""
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                """
                INSERT INTO shares (workspace_id, token, settings_json, created_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id) DO UPDATE SET settings_json = excluded.settings_json
                """,
                (workspace_id, secrets.token_urlsafe(16), json.dumps(share_settings), _utc_now()),
            )
        return self.get_share(workspace_id)

    def delete_share(self, workspace_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM shares WHERE workspace_id = ?", (workspace_id,))

    def find_share(self, token: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shares WHERE token = ?", (token,)).fetchone()
            return {"workspace_id": row["workspace_id"], "settings": json.loads(row["settings_json"])} if row else None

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
            for table in self.WORKSPACE_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE workspace_id = ?", (workspace_id,))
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

    # --- Daily marks ---

    def set_care_marks(self, workspace_id: str, day: str, period: str, item_ids: list[str], done: bool) -> None:
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            sql = (
                "INSERT OR IGNORE INTO care_marks (workspace_id, day, period, item_id) VALUES (?, ?, ?, ?)"
                if done
                else "DELETE FROM care_marks WHERE workspace_id = ? AND day = ? AND period = ? AND item_id = ?"
            )
            conn.executemany(sql, [(workspace_id, day, period, item_id) for item_id in item_ids])

    def list_care_marks(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT day, period, item_id FROM care_marks WHERE workspace_id = ? ORDER BY day", (workspace_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def set_care_day(self, workspace_id: str, day: str, period: str, complete: bool) -> None:
        """Remember a finished morning or evening, so later shelf changes do not rewrite history."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO care_days (workspace_id, day, period) VALUES (?, ?, ?)"
                if complete
                else "DELETE FROM care_days WHERE workspace_id = ? AND day = ? AND period = ?",
                (workspace_id, day, period),
            )

    def list_care_days(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT day, period FROM care_days WHERE workspace_id = ?", (workspace_id,)).fetchall()
            return [dict(r) for r in rows]

    # --- Purchases ---

    def add_purchase(self, workspace_id: str, purchase: dict[str, Any]) -> dict[str, Any]:
        row = {"id": f"buy-{uuid.uuid4().hex[:10]}", "workspace_id": workspace_id, "created_at": _utc_now(), **purchase}
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                """
                INSERT INTO purchases (id, workspace_id, shelf_item_id, product_id, name, domain, category,
                                       store_name, price_usd, saved_usd, purchased_on, created_at)
                VALUES (:id, :workspace_id, :shelf_item_id, :product_id, :name, :domain, :category,
                        :store_name, :price_usd, :saved_usd, :purchased_on, :created_at)
                """,
                row,
            )
        return row

    def list_purchases(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM purchases WHERE workspace_id = ? ORDER BY purchased_on DESC, created_at DESC",
                (workspace_id,),
            ).fetchall()
            return [{k: r[k] for k in r.keys() if k != "workspace_id"} for r in rows]

    def delete_purchase(self, workspace_id: str, purchase_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM purchases WHERE workspace_id = ? AND id = ?", (workspace_id, purchase_id))
            return cur.rowcount > 0

    # --- Prices seen in stores ---

    def list_price_notes(self, workspace_id: str, item_key: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, store, price_usd, seen_on FROM price_notes WHERE workspace_id = ? AND item_key = ? ORDER BY price_usd",
                (workspace_id, item_key),
            ).fetchall()
            return [dict(r) for r in rows]

    def save_price_note(self, workspace_id: str, item_key: str, store: str, price_usd: float, seen_on: str) -> None:
        """One current price per store: a new one replaces the old one."""
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute("DELETE FROM price_notes WHERE workspace_id = ? AND item_key = ? AND store = ?", (workspace_id, item_key, store))
            conn.execute(
                "INSERT INTO price_notes (id, workspace_id, item_key, store, price_usd, seen_on) VALUES (?, ?, ?, ?, ?, ?)",
                (f"pr-{uuid.uuid4().hex[:10]}", workspace_id, item_key, store, price_usd, seen_on),
            )

    def delete_price_note(self, workspace_id: str, note_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM price_notes WHERE workspace_id = ? AND id = ?", (workspace_id, note_id)).rowcount > 0

    # --- Skin diary ---

    def add_diary_entry(self, workspace_id: str, entry: dict[str, Any]) -> str:
        entry_id = f"day-{uuid.uuid4().hex[:10]}"
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                "INSERT INTO diary (id, workspace_id, day, tags_json, note, photo, thumb, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (entry_id, workspace_id, entry["day"], json.dumps(entry["tags"]), entry["note"], entry["photo"], entry["thumb"], _utc_now()),
            )
        return entry_id

    def list_diary(self, workspace_id: str, limit: int = 60) -> list[dict[str, Any]]:
        """Full photos are large, so the list carries only thumbnails."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, day, tags_json, note, thumb, photo IS NOT NULL AS has_photo FROM diary "
                "WHERE workspace_id = ? ORDER BY day DESC, created_at DESC LIMIT ?",
                (workspace_id, limit),
            ).fetchall()
            return [{"id": r["id"], "day": r["day"], "tags": json.loads(r["tags_json"]), "note": r["note"],
                     "thumb": r["thumb"], "has_photo": bool(r["has_photo"])} for r in rows]

    def get_diary_photo(self, workspace_id: str, entry_id: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT photo FROM diary WHERE workspace_id = ? AND id = ?", (workspace_id, entry_id)).fetchone()
            return row["photo"] if row else None

    def delete_diary_entry(self, workspace_id: str, entry_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM diary WHERE workspace_id = ? AND id = ?", (workspace_id, entry_id)).rowcount > 0

    # --- Memory: allergies, dislikes, likes ---

    def list_memories(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, kind, text FROM memories WHERE workspace_id = ? ORDER BY created_at, rowid", (workspace_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def add_memory(self, workspace_id: str, kind: str, text: str) -> dict[str, Any]:
        """Save one entry. The same phrase again only changes its kind."""
        clean = " ".join(text.split())[:80]
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            rows = conn.execute("SELECT id, text FROM memories WHERE workspace_id = ?", (workspace_id,)).fetchall()
            same = next((r["id"] for r in rows if r["text"].lower() == clean.lower()), None)
            if same:
                conn.execute("UPDATE memories SET kind = ? WHERE id = ?", (kind, same))
            elif len(rows) >= 40:
                raise ValueError("Можно сохранить не больше 40 записей. Удалите лишние.")
            else:
                same = f"mem-{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO memories (id, workspace_id, kind, text, created_at) VALUES (?, ?, ?, ?, ?)",
                    (same, workspace_id, kind, clean, _utc_now()),
                )
        return {"id": same, "kind": kind, "text": clean}

    def delete_memory(self, workspace_id: str, memory_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE workspace_id = ? AND id = ?", (workspace_id, memory_id))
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
            "product_ids": json.loads(row["products_json"] or "[]"),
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
        product_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        msg_id = f"msg-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, workspace_id, role, content, ai_source,
                    proposal_json, proposal_status, created_at, products_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    workspace_id,
                    role,
                    content,
                    ai_source,
                    json.dumps(proposal, ensure_ascii=False) if proposal else None,
                    proposal_status or ("pending" if proposal else None),
                    now, json.dumps(product_ids or []),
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

    # --- Users & Sessions (Personal Accounts) ---

    @staticmethod
    def _row_to_user_public(row: sqlite3.Row) -> dict[str, Any]:
        gp = row["gender_profile"] if row["gender_profile"] in ("male", "female", "individual") else "individual"
        return {
            "id": row["id"],
            "login": row["login"],
            "display_name": row["display_name"] or row["login"],
            "gender_profile": gp,
            "gender_profile_label": GENDER_PROFILE_LABELS_RU[gp],
            "workspace_id": row["workspace_id"],
            "created_at": row["created_at"],
        }

    def create_user(
        self,
        login: str,
        display_name: str,
        gender_profile: str,
        password_hash: str,
        guest_id: Optional[str] = None,
    ) -> dict[str, Any]:
        user_id = f"usr-{uuid.uuid4().hex[:10]}"
        ws_id = f"acct-{user_id}"
        now = _utc_now()
        clean_name = (display_name or "").strip()[:60] or login.split("@")[0][:60]
        gp = gender_profile if gender_profile in ("male", "female", "individual") else "individual"

        with self._connect() as conn:
            exists = conn.execute("SELECT id FROM users WHERE login = ?", (login,)).fetchone()
            if exists:
                raise ValueError("Аккаунт с таким логином или email уже существует.")
            conn.execute(
                """
                INSERT INTO users (id, login, display_name, gender_profile, password_hash, workspace_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, login, clean_name, gp, password_hash, ws_id, now),
            )
            # Transfer only the registering browser's guest workspace in this transaction.
            if guest_id and guest_id.startswith("ws-"):
                conn.execute(
                    "UPDATE workspaces SET workspace_id=?, display_name=?, updated_at=? WHERE workspace_id=?",
                    (ws_id, clean_name, now, guest_id),
                )
                conn.execute("UPDATE shelf_items SET workspace_id=? WHERE workspace_id=?", (ws_id, guest_id))
                conn.execute("UPDATE chat_messages SET workspace_id=? WHERE workspace_id=?", (ws_id, guest_id))
                for table in self.WORKSPACE_TABLES:
                    conn.execute(f"UPDATE {table} SET workspace_id=? WHERE workspace_id=?", (ws_id, guest_id))
            conn.execute(
                """
                INSERT OR IGNORE INTO workspaces (workspace_id, display_name, currency, pinned_slots_json, updated_at)
                VALUES (?, ?, 'KZT', '{}', ?)
                """,
                (ws_id, clean_name, now),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._row_to_user_public(row)

    def get_user_auth_by_login(self, login: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE login = ?", (login,)).fetchone()
            if not row:
                return None
            return {
                **self._row_to_user_public(row),
                "password_hash": row["password_hash"],
            }

    def get_user_by_workspace(self, workspace_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE workspace_id = ?", (workspace_id,)).fetchone()
            return self._row_to_user_public(row) if row else None

    def update_user_gender_profile(self, user_id: str, gender_profile: str) -> Optional[dict[str, Any]]:
        gp = gender_profile if gender_profile in ("male", "female", "individual") else "individual"
        mapped_gender = GENDER_PROFILE_TO_USER_GENDER[gp]
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE users SET gender_profile = ? WHERE id = ?", (gp, user_id))
            ws_id = row["workspace_id"]
            ws_row = conn.execute(
                "SELECT profile_json FROM workspaces WHERE workspace_id = ?",
                (ws_id,),
            ).fetchone()
            if ws_row and ws_row["profile_json"]:
                prof = json.loads(ws_row["profile_json"])
                prof["gender"] = mapped_gender
                conn.execute(
                    "UPDATE workspaces SET profile_json = ?, updated_at = ? WHERE workspace_id = ?",
                    (json.dumps(prof, ensure_ascii=False), _utc_now(), ws_id),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._row_to_user_public(updated)

    def create_session(self, user_id: str, token_hash: str, ttl_days: int = 30) -> None:
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=ttl_days)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, user_id, now.isoformat(), expires.isoformat()),
            )

    def get_user_by_session_hash(self, token_hash: str) -> Optional[dict[str, Any]]:
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                return None
            return self._row_to_user_public(row)

    def change_password(self, user_id: str, previous_hash: str, new_hash: str) -> bool:
        with self._connect() as conn:
            changed = conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?",
                (new_hash, user_id, previous_hash),
            )
            if not changed.rowcount:
                return False
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            return True

    def delete_session(self, token_hash: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    # --- Feedback / Jira Issues ---

    @staticmethod
    def _row_to_feedback(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "workspace_id": row["workspace_id"],
            "local_key": row["local_key"],
            "category": row["category"],
            "summary": row["summary"],
            "description": row["description"],
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "page_view": row["page_view"],
            "jira_key": row["jira_key"],
            "jira_url": row["jira_url"],
            "sync_status": row["sync_status"],
            "sync_error": row["sync_error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_feedback_issues(self, workspace_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback_issues WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50",
                (workspace_id,),
            ).fetchall()
            return [self._row_to_feedback(r) for r in rows]

    def get_feedback_issue(self, workspace_id: str, issue_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM feedback_issues WHERE workspace_id = ? AND id = ?",
                (workspace_id, issue_id),
            ).fetchone()
            return self._row_to_feedback(row) if row else None

    def list_unsynced_feedback_issues(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback_issues WHERE sync_status != 'synced' ORDER BY created_at ASC"
            ).fetchall()
            return [self._row_to_feedback(r) for r in rows]

    def create_feedback_issue(self, workspace_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        issue_id = f"fb-{uuid.uuid4().hex[:10]}"
        with self._connect() as conn:
            self._ensure_workspace(conn, workspace_id)
            count = conn.execute(
                "SELECT COUNT(*) FROM feedback_issues WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()[0]
            local_key = f"LOCAL-{count + 1}"
            conn.execute(
                """
                INSERT INTO feedback_issues (
                    id, workspace_id, local_key, category, summary, description,
                    product_id, product_name, page_view, jira_key, jira_url,
                    sync_status, sync_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 'local_only', '', ?, ?)
                """,
                (
                    issue_id,
                    workspace_id,
                    local_key,
                    data.get("category", "bug"),
                    data["summary"].strip(),
                    (data.get("description") or "").strip(),
                    data.get("product_id"),
                    (data.get("product_name") or "").strip(),
                    (data.get("page_view") or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM feedback_issues WHERE id = ?", (issue_id,)).fetchone()
            return self._row_to_feedback(row)

    def update_feedback_sync(
        self,
        workspace_id: str,
        issue_id: str,
        *,
        jira_key: Optional[str],
        jira_url: Optional[str],
        sync_status: str,
        sync_error: str = "",
    ) -> Optional[dict[str, Any]]:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE feedback_issues
                SET jira_key = COALESCE(?, jira_key),
                    jira_url = COALESCE(?, jira_url),
                    sync_status = ?,
                    sync_error = ?,
                    updated_at = ?
                WHERE workspace_id = ? AND id = ?
                """,
                (jira_key, jira_url, sync_status, sync_error[:240], now, workspace_id, issue_id),
            )
            if not cur.rowcount:
                return None
            row = conn.execute(
                "SELECT * FROM feedback_issues WHERE workspace_id = ? AND id = ?",
                (workspace_id, issue_id),
            ).fetchone()
            return self._row_to_feedback(row) if row else None

    def delete_feedback_issue(self, workspace_id: str, issue_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM feedback_issues WHERE workspace_id = ? AND id = ?",
                (workspace_id, issue_id),
            )
            return cur.rowcount > 0


_store_instance: Optional[LocalStore] = None


def get_store() -> LocalStore:
    global _store_instance
    if _store_instance is None:
        _store_instance = LocalStore()
    return _store_instance
