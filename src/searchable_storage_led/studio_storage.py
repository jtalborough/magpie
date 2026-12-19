"""Studio persistence. Private rows are always scoped by the authenticated user.

A plan belongs to one workspace. Confirming it creates all the Places and records
the cabinet ID in one transaction. Later changes to a private list cannot move it.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .auth import AuthIdentity
from .locations import Location, LocationStore
from .supabase_client import SupabaseError
from .supabase_repositories import SupabaseLocationRepository, ordered_rows

SUMMARY = "id,name,revision,root_id,updated_at"
EMPTY_PROFILE = {"username": "", "revision": 0, "items": []}


class StudioConflict(Exception):
    pass


def now():
    return datetime.now(UTC).isoformat()


class SQLiteStudio:
    def __init__(self, locations: LocationStore, identity: AuthIdentity, profile_path: Path):
        self.locations = locations
        self.user = identity.user_id
        self.space = identity.workspace_id
        self.profile_path = profile_path
        self.shared = profile_path.resolve() != locations.path.resolve()
        self.profiles = "account.studio_profiles" if self.shared else "main.studio_profiles"
        with self.connection() as db:
            db.executescript(f"""
              CREATE TABLE IF NOT EXISTS {self.profiles} (
                user_id TEXT PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
                items TEXT NOT NULL DEFAULT '[]', revision INTEGER NOT NULL DEFAULT 0
              );
              CREATE TABLE IF NOT EXISTS studio_plans (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                name TEXT NOT NULL, plan TEXT NOT NULL, links TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL,
                preview_key TEXT NOT NULL, root_id TEXT, installed_token TEXT, parent_id TEXT
              );
              CREATE INDEX IF NOT EXISTS studio_owner ON studio_plans (user_id,workspace_id,updated_at DESC);
            """)

    @contextmanager
    def connection(self, *, write=False):
        with closing(self.locations.connect()) as db, db:
            if self.shared:
                # A routed SQLite deployment can share one account file across workspaces.
                db.execute("ATTACH DATABASE ? AS account", (str(self.profile_path),))
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def profile(self):
        with self.connection() as db:
            row = db.execute(
                f"SELECT username,items,revision FROM {self.profiles} WHERE user_id=?", (self.user,)
            ).fetchone()
        return dict(row) | {"items": json.loads(row["items"])} if row else EMPTY_PROFILE

    def set_username(self, username):
        with self.connection(write=True) as db:
            db.execute(
                f"""INSERT INTO {self.profiles}(user_id,username) VALUES(?,?)
                        ON CONFLICT(user_id) DO UPDATE SET username=excluded.username""",
                (self.user, username),
            )

    def save_bins(self, items, revision):
        with self.connection(write=True) as db:
            db.execute(f"INSERT OR IGNORE INTO {self.profiles}(user_id) VALUES(?)", (self.user,))
            changed = db.execute(
                f"""UPDATE {self.profiles} SET items=?,revision=revision+1
                                WHERE user_id=? AND revision=?""",
                (json.dumps(items), self.user, revision),
            )
            if not changed.rowcount:
                raise StudioConflict()

    def plans(self):
        with self.connection() as db:
            rows = db.execute(
                f"""SELECT {SUMMARY} FROM studio_plans WHERE user_id=? AND workspace_id=?
                              ORDER BY updated_at DESC,id""",
                (self.user, self.space),
            ).fetchall()
        return [dict(row) for row in rows]

    def plan(self, key):
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM studio_plans WHERE user_id=? AND workspace_id=? AND id=?",
                (self.user, self.space, key),
            ).fetchone()
        if not row:
            return None
        return dict(row) | {k: json.loads(row[k]) for k in ("plan", "links")}

    def create(self, key, preview_key, draft):
        with self.connection(write=True) as db:
            db.execute(
                """INSERT INTO studio_plans(id,user_id,workspace_id,name,plan,links,preview_key,updated_at)
                        VALUES (?,?,?,?,?,?,?,?)""",
                (
                    key,
                    self.user,
                    self.space,
                    draft["name"],
                    json.dumps(draft["plan"]),
                    json.dumps(draft["links"]),
                    preview_key,
                    now(),
                ),
            )

    def update(self, key, revision, draft):
        with self.connection(write=True) as db:
            changed = db.execute(
                """UPDATE studio_plans SET name=?,plan=?,links=?,revision=revision+1,updated_at=?
                        WHERE id=? AND user_id=? AND workspace_id=? AND revision=? AND root_id IS NULL""",
                (
                    draft["name"],
                    json.dumps(draft["plan"]),
                    json.dumps(draft["links"]),
                    now(),
                    key,
                    self.user,
                    self.space,
                    revision,
                ),
            )
            if not changed.rowcount:
                raise StudioConflict()

    def install(self, plan, bin_revision, token, places: list[Location]):
        with self.connection(write=True) as db:
            args = (plan["id"], self.user, self.space, plan["revision"])
            receipt = db.execute(
                """SELECT root_id,installed_token FROM studio_plans
                            WHERE id=? AND user_id=? AND workspace_id=? AND revision=?""",
                args,
            ).fetchone()
            if not receipt:
                raise StudioConflict()
            if receipt["root_id"]:
                if receipt["installed_token"] != token:
                    raise StudioConflict()
                return {"root_id": receipt["root_id"], "created": False}
            current = db.execute(
                f"SELECT revision FROM {self.profiles} WHERE user_id=?", (self.user,)
            ).fetchone()
            if (current["revision"] if current else 0) != bin_revision:
                raise StudioConflict()
            try:
                for pos in range(0, len(places), 121):
                    self.locations.create_many_with_connection(db, places[pos : pos + 121])
            except (ValueError, KeyError, sqlite3.IntegrityError) as exc:
                raise StudioConflict() from exc
            db.execute(
                """UPDATE studio_plans SET root_id=?,parent_id=?,installed_token=?,updated_at=?
                         WHERE id=? AND user_id=? AND workspace_id=? AND revision=?""",
                (places[0].id, places[0].parent_id, token, now(), *args),
            )
        return {"root_id": places[0].id, "created": True}


class SupabaseStudio:
    def __init__(self, locations: SupabaseLocationRepository, identity: AuthIdentity):
        self.locations = locations
        self.client = locations.client
        self.owner = {"user_id": identity.user_id, "workspace_id": identity.workspace_id}
        self.user = {"user_id": identity.user_id}
        self.user_filter = {"user_id": "eq." + identity.user_id}
        self.filters = {**self.user_filter, "workspace_id": "eq." + identity.workspace_id}

    def profile(self):
        rows = self.client.select(
            "studio_profiles", columns="username,items,revision", filters=self.user_filter
        )
        return rows[0] if rows else EMPTY_PROFILE

    def set_username(self, username):
        self.client.upsert(
            "studio_profiles", {**self.user, "username": username}, on_conflict="user_id"
        )

    def save_bins(self, items, revision):
        if not revision:
            self.client.upsert(
                "studio_profiles", self.user, on_conflict="user_id", ignore_duplicates=True
            )
        updated = self.client.update(
            "studio_profiles",
            {"items": items, "revision": revision + 1},
            filters={**self.user_filter, "revision": f"eq.{revision}"},
        )
        if not updated:
            raise StudioConflict()

    def plans(self):
        return ordered_rows(
            self.client,
            "studio_plans",
            columns=SUMMARY,
            filters=self.filters,
            order="updated_at.desc,id.asc",
        )

    def plan(self, key):
        rows = self.client.select("studio_plans", filters={**self.filters, "id": "eq." + key})
        return rows[0] if rows else None

    def create(self, key, preview_key, draft):
        self.client.insert(
            "studio_plans", {**self.owner, "id": key, "preview_key": preview_key, **draft}
        )

    def update(self, key, revision, draft):
        rows = self.client.update(
            "studio_plans",
            {**draft, "revision": revision + 1, "updated_at": now()},
            filters={
                **self.filters,
                "id": "eq." + key,
                "revision": f"eq.{revision}",
                "root_id": "is.null",
            },
        )
        if not rows:
            raise StudioConflict()

    def install(self, plan, bin_revision, token, places: list[Location]):
        # Large trees also update the content revision of every ancestor.
        timeout = max(30, self.client.timeout_seconds) if len(places) > 1000 else None
        try:
            result = self.client.rpc(
                "magpie_install_studio_plan",
                {
                    "target_workspace_id": self.owner["workspace_id"],
                    "target_user_id": self.owner["user_id"],
                    "target_plan_id": plan["id"],
                    "expected_revision": plan["revision"],
                    "expected_bins_revision": bin_revision,
                    "confirmation_token": token,
                    "location_rows": self.locations.creation_rows(places),
                },
                timeout_seconds=timeout,
            )
        finally:
            # The server may have committed even when the receipt was lost.
            self.locations.invalidate_cache()
        if isinstance(result, dict) and result.get("error") == "forbidden":
            raise PermissionError()
        if isinstance(result, dict) and result.get("error") in ("stale", "conflict"):
            raise StudioConflict()
        if (
            not isinstance(result, dict)
            or result.get("root_id") != places[0].id
            or not isinstance(result.get("created"), bool)
        ):
            raise SupabaseError("Invalid Studio installation receipt.")
        return result
