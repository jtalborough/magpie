"""Human-only Studio data routes. Only confirmation can modify shared Places."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator

from .auth import AuthIdentity
from .locations import LocationStore
from .repositories import WorkspaceRepositoryRouter
from .studio import BinList, Draft, Record
from .studio_storage import SUMMARY, SQLiteStudio, StudioConflict, SupabaseStudio
from .supabase_client import SupabaseError
from .supabase_repositories import SupabaseLocationRepository


class Username(Record):
    username: str = Field(min_length=1, max_length=80)

    @field_validator("username")
    @classmethod
    def display_name(cls, value):
        if not value.isprintable() or not value.strip():
            raise ValueError("Enter a single-line display name.")
        return value.strip()


class Edit(Draft):
    revision: int = Field(ge=1)


class Target(Record):
    parent_id: str | None = Field(default=None, min_length=1, max_length=256)


class Confirmation(Target):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


def private_studio_write(method: str, path: str) -> bool:
    """Read-only members may change their own files, never the shared tree."""
    if method == "POST":
        return path == "/studio/plans" or bool(re.fullmatch(r"/studio/plans/[^/]+/preview", path))
    return method == "PUT" and (
        path in {"/studio/me", "/studio/bins"} or bool(re.fullmatch(r"/studio/plans/[^/]+", path))
    )


def _identity(request: Request) -> AuthIdentity:
    user = getattr(request.state, "magpie_identity", None)
    if not isinstance(user, AuthIdentity):
        raise HTTPException(401, "Sign in to use Studio account storage.")
    if (
        not user.user_id
        or user.user_id.startswith("agent:")
        or not user.workspace_id
        or user.role not in {"owner", "admin", "member", "viewer"}
    ):
        raise HTTPException(403, "Studio needs a human workspace member.")
    return user


def _read_plan(db, key: UUID):
    row = db.plan(str(key))
    if not row:
        raise HTTPException(404, "No such Studio plan in this workspace.")
    return row


def _public(row):
    return {k: row[k] for k in (*SUMMARY.split(","), "plan", "links")}


def _draft(row):
    return Draft(name=row["name"], plan=row["plan"], links=row["links"])


def _resolve(draft, items):
    try:
        return draft.resolve(items)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _token(row, bin_revision, parent):
    # A private per-plan key keeps previews valid across API workers and restarts.
    message = json.dumps(
        [row["user_id"], row["workspace_id"], row["id"], row["revision"], bin_revision, parent]
    )
    return hmac.digest(bytes.fromhex(row["preview_key"]), message.encode(), "sha256").hex()


def _check_destination(db, parent, draft):
    existing = db.locations.all(include_archived=True)
    if parent and not any(p.active and p.id == parent for p in existing):
        raise HTTPException(404, "The selected parent is unavailable.")
    keys = {link.key for link in draft.links}
    label = " ".join(draft.name.split()).casefold()
    for place in existing:
        if place.id in keys:
            raise HTTPException(409, "A linked bin is already a Place in this workspace.")
        if (
            place.active
            and place.parent_id == parent
            and " ".join((place.label or place.id).split()).casefold() == label
        ):
            raise HTTPException(409, "A Place with that name already exists at this level.")


def studio_router(
    repositories: WorkspaceRepositoryRouter,
    *,
    local: bool,
    profile_path: Path,
    designer: Callable[[], Path],
) -> APIRouter:
    router = APIRouter(prefix="/studio")

    def storage(request: Request):
        if local and request.url.path == "/studio/me" and request.method == "GET":
            yield None
            return
        user = _identity(request)
        places = repositories.current().locations
        try:
            if isinstance(places, LocationStore):
                yield SQLiteStudio(
                    places, user, profile_path if repositories.dynamic else places.path
                )
            elif (
                isinstance(places, SupabaseLocationRepository)
                and places.workspace_id == user.workspace_id
            ):
                yield SupabaseStudio(places, user)
            else:
                raise HTTPException(403, "No matching workspace storage.")
        except StudioConflict:
            raise HTTPException(
                409, "The plan, bins or Places changed. Reload and preview again."
            ) from None
        except PermissionError:
            raise HTTPException(403, "This workspace is read-only.") from None
        except (SupabaseError, sqlite3.Error):
            raise HTTPException(503, "Studio storage is unavailable. Try again.") from None

    @router.get("/me")
    def me(request: Request, db=Depends(storage)):
        if db is None:
            return dict(
                signed_in=False,
                username="",
                workspace_id=None,
                can_edit=False,
                designer=designer().is_file(),
            )
        user = _identity(request)
        return dict(
            signed_in=True,
            username=db.profile()["username"],
            workspace_id=user.workspace_id,
            can_edit=user.role in {"owner", "admin", "member"},
            designer=designer().is_file(),
        )

    @router.put("/me")
    def set_name(request: Request, body: Username, db=Depends(storage)):
        db.set_username(body.username)
        return me(request, db)

    @router.get("/bins")
    def bins(db=Depends(storage)):
        profile = db.profile()
        return {"version": 4, "items": profile["items"], "revision": profile["revision"]}

    @router.put("/bins")
    def save_bins(body: BinList, db=Depends(storage)):
        current = db.profile()
        if current["revision"] != body.revision:
            raise StudioConflict()
        items = body.model_dump(exclude_unset=True)["items"]
        existing = {item["key"]: item for item in current["items"]}
        for item in items:
            old = existing.get(item["key"])
            if old and any(old[k] != item[k] for k in ("name", "n", "m", "u", "mode", "magnets")):
                raise HTTPException(
                    409, "A printed bin ID cannot change its name or physical design."
                )
        db.save_bins(items, body.revision)
        return {"version": 4, "items": items, "revision": body.revision + 1}

    @router.get("/plans")
    def plans(db=Depends(storage)):
        return {"plans": db.plans()}

    @router.post("/plans")
    def create(body: Draft, db=Depends(storage)):
        _resolve(body, db.profile()["items"])
        key = uuid4()
        db.create(str(key), secrets.token_hex(32), body.model_dump())
        return _public(_read_plan(db, key))

    @router.get("/plans/{key}")
    def load(key: UUID, db=Depends(storage)):
        return _public(_read_plan(db, key))

    @router.put("/plans/{key}")
    def edit(key: UUID, body: Edit, db=Depends(storage)):
        current = _read_plan(db, key)
        if current["root_id"]:
            raise HTTPException(
                409, "This cabinet is already in Places. Save a new plan to change the design."
            )
        if body.revision != current["revision"]:
            raise StudioConflict()
        if "links" not in body.model_fields_set and current["links"]:
            original = _draft(current)
            if body.plan.rows != original.plan.rows:
                raise HTTPException(
                    422, "Review linked bins before saving a changed drawer layout."
                )
            body.links = original.links
        _resolve(body, db.profile()["items"])
        db.update(str(key), body.revision, body.model_dump(exclude={"revision"}))
        return _public(_read_plan(db, key))

    @router.post("/plans/{key}/preview")
    def preview(key: UUID, body: Target, db=Depends(storage)):
        row = _read_plan(db, key)
        draft = _draft(row)
        parent = body.parent_id
        if row["root_id"]:
            parent = row["parent_id"]
            token = row["installed_token"]
        else:
            profile = db.profile()
            _resolve(draft, profile["items"])
            _check_destination(db, parent, draft)
            token = _token(row, profile["revision"], parent)
        return dict(
            plan_id=row["id"],
            name=row["name"],
            revision=row["revision"],
            workspace_id=row["workspace_id"],
            root_id=row["root_id"],
            counts=draft.counts(),
            parent_id=parent,
            token=token,
        )

    @router.post("/plans/{key}/confirm")
    def confirm(request: Request, key: UUID, body: Confirmation, db=Depends(storage)):
        if _identity(request).role not in {"owner", "admin", "member"}:
            raise HTTPException(403, "This workspace is read-only.")
        row = _read_plan(db, key)
        draft = _draft(row)
        if row["root_id"]:
            if row["parent_id"] != body.parent_id or not hmac.compare_digest(
                row["installed_token"], body.token
            ):
                raise StudioConflict()
            return dict(root_id=row["root_id"], created=False, counts=draft.counts())
        profile = db.profile()
        if not hmac.compare_digest(_token(row, profile["revision"], body.parent_id), body.token):
            raise StudioConflict()
        selected = _resolve(draft, profile["items"])
        locations = draft.places(row["id"], body.parent_id, selected)
        return db.install(row, profile["revision"], body.token, locations) | {
            "counts": draft.counts()
        }

    return router
