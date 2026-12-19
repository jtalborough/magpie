"""Exercise Studio through the same login and Places routes as the web client."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from searchable_storage_led.api import create_app
from searchable_storage_led.auth import (
    AuthIdentity,
    InvalidTokenError,
    WorkspaceAccessError,
)
from searchable_storage_led.backup import create_backup_bundle, verify_backup_bundle
from searchable_storage_led.config import (
    AuthConfig,
    EdgeConfig,
    LedConfig,
    StorageConfig,
)
from searchable_storage_led.edge import (
    SqliteEdgeRepository,
    WorkspaceEdgeRepositoryRouter,
)
from searchable_storage_led.repositories import (
    StorageRepositories,
    WorkspaceRepositoryRouter,
)
from searchable_storage_led.supabase_client import HttpResponse, SupabaseRestClient
from searchable_storage_led.supabase_repositories import SupabaseLocationRepository
from searchable_storage_led.workspace_admin import WorkspaceMemberServiceRouter

SPACE = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
KEY = "MPB:ABCDEFGHIJKLMNOP"


class Members:
    roles = {
        "owner": {SPACE: "owner", OTHER: "member"},
        "member": {SPACE: "member"},
        "viewer": {SPACE: "viewer"},
        "agent:test": {SPACE: "member"},
    }

    def authenticate(self, token, workspace_id=None, *, allow_unassigned=False):
        if token not in self.roles:
            raise InvalidTokenError("sign in")
        selected = workspace_id or SPACE
        if selected not in self.roles[token]:
            raise WorkspaceAccessError("workspace access denied")
        return AuthIdentity(token, f"{token}@example.com", selected, self.roles[token][selected])

    def workspaces(self, user_id):
        return [
            {"id": space, "name": "Workshop " + space[-1], "role": role}
            for space, role in self.roles[user_id].items()
        ]


def headers(user="owner", space=SPACE):
    return {"Authorization": "Bearer " + user, "X-Magpie-Workspace": space}


def studio_client(tmp_path: Path, *, offline=False, cloud=None):
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"name": "software", "columns": 1, "rows_bottom_to_top": []}))
    local = dict(
        pixel_count=0,
        backend="none",
        layout_path=str(layout),
        database_path=str(tmp_path / "local.db"),
    )
    if offline:
        return TestClient(create_app(LedConfig(**local)))

    def repositories(space):
        local_store = StorageRepositories.sqlite(tmp_path / f"{space}.db")
        return StorageRepositories(
            local_store.inventory,
            local_store.locations
            if cloud is None
            else SupabaseLocationRepository(cloud, workspace_id=space),
            backend="supabase",
            workspace_id=space,
        )

    router = WorkspaceRepositoryRouter(repositories, backend="supabase")
    edge = WorkspaceEdgeRepositoryRouter(
        lambda space: SqliteEdgeRepository(tmp_path / f"{space}-edge.db", workspace_id=space),
        router.current_workspace_id,
    )
    shared = dict(supabase_url="https://project.example.com", workspace_id="")
    cfg = LedConfig(
        **local,
        storage=StorageConfig(backend="supabase", **shared),
        auth=AuthConfig(mode="supabase", multi_workspace=True, **shared),
        edge=EdgeConfig(mode="workspace", machine_url="https://edge.example.com"),
    ).validated()
    members = Members()
    return TestClient(
        create_app(
            cfg,
            repository_router=router,
            edge_repository=edge,
            auth_service=members,
            workspace_member_router=WorkspaceMemberServiceRouter(
                lambda space: SimpleNamespace(
                    workspace=lambda: {"id": space, "name": "Workshop " + space[-1]}
                )
            ),
            workspace_catalog_service=members,
        )
    )


def bin_file():
    return {
        "version": 4,
        "revision": 0,
        "items": [
            {
                "n": 2,
                "m": 2,
                "u": 4,
                "mode": "both",
                "magnets": "corners",
                "name": "CALM FOX PLAYS",
                "key": KEY,
                "home": None,
                "away": False,
                "plan": {"drawer": "S1-33-A", "x": 0, "y": 1, "r": 0},
            },
        ],
    }


def draft(*, linked=True, levels=1, bays=1):
    def layout():
        return {
            "format": "magpie-r1-layout-v1",
            "scope": "row",
            "widths": [3, 3],
            "height": 4,
            "markings": "plain",
            "pockets": "none",
            "bins": [
                {"d": 0, "x": 0, "y": 0, "n": 2, "m": 1},
                {"d": 0, "x": 0, "y": 1, "n": 2, "m": 2},
                {"d": 0, "x": 2, "y": 0, "n": 1, "m": 3},
                {"d": 1, "x": 0, "y": 0, "n": 3, "m": 3},
            ],
        }

    return {
        "name": "Fasteners",
        "plan": {
            "format": "magpie-cabinet-v1",
            "frame": "open",
            "guidance": "guided",
            "rod": "wide",
            "include": "all",
            "levels": levels,
            "bays": bays,
            "rows": [[layout() for _ in range(bays)] for _ in range(levels)],
        },
        "links": [{"row": 0, "bay": 0, "bin": 1, "key": KEY}] if linked else [],
    }


def good(response):
    assert response.status_code == 200, response.text[:400]
    return response.json()


def test_save_preview_confirm_retry_and_inventory(tmp_path):
    h = headers()
    with studio_client(tmp_path) as client:
        assert client.get("/studio/me").status_code == 401
        assert good(client.get("/studio/me", headers=h))["username"] == ""
        assert good(client.get("/studio/bins", headers=h)) == {
            "revision": 0,
            "version": 4,
            "items": [],
        }
        good(client.put("/studio/me", json={"username": "  Maker  "}, headers=h))
        saved = good(client.put("/studio/bins", json=bin_file(), headers=h))
        assert saved == {**bin_file(), "revision": 1}
        good(
            client.post(
                "/locations",
                json={"id": "bench", "label": "Bench", "type": "room"},
                headers=h,
            )
        )
        good(
            client.post(
                "/locations",
                json={
                    "id": "old",
                    "label": "Old bin",
                    "type": "bin",
                    "parent_id": "bench",
                },
                headers=h,
            )
        )
        good(
            client.post(
                "/inventory",
                json={"name": "Washers", "quantity": 12, "bin_id": "old"},
                headers=h,
            )
        )
        plan = good(client.post("/studio/plans", headers=h, json=draft(levels=2, bays=2)))
        p = "/studio/plans/" + plan["id"]
        assert plan["revision"] == 1 and plan["root_id"] is None
        assert plan["links"] == draft()["links"]
    # Reopening a fresh application catches process-local state.
    with studio_client(tmp_path) as client:
        me = good(client.get("/studio/me", headers=h))
        assert me["username"] == "Maker" and me["signed_in"] and me["can_edit"]
        assert good(client.get("/studio/bins", headers=h)) == saved
        assert good(client.get(p, headers=h)) == plan
        assert plan["plan"] == draft(levels=2, bays=2)["plan"]
        assert good(client.get("/studio/plans", headers=h))["plans"][0]["id"] == plan["id"]
        preview = good(client.post(p + "/preview", json={"parent_id": "bench"}, headers=h))
        assert preview["workspace_id"] == SPACE
        assert preview["counts"] == dict(rows=2, bays=4, drawers=8, bins=16, linked=1)
        assert len(good(client.get("/locations", headers=h))["locations"]) == 2
        assert (
            client.post(p + "/confirm", json={"token": preview["token"]}, headers=h).status_code
            == 409
        )
        payload = {"parent_id": "bench", "token": preview["token"]}
        created = good(client.post(p + "/confirm", json=payload, headers=h))
        assert created["created"] is True
        root = created["root_id"]
        assert good(client.get(p, headers=h))["root_id"] == root
        assert good(client.post(p + "/confirm", json=payload, headers=h)) == {
            **created,
            "created": False,
        }
        tree = {q["id"]: q for q in good(client.get("/locations", headers=h))["locations"]}
        assert len(tree) == 33 and tree[root]["parent_id"] == "bench"
        assert tree[root]["type"] == "cabinet" and tree[root]["label"] == "Fasteners"
        back = tree[KEY]
        assert (back["label"], back["col"], back["row"], back["w"], back["h"]) == (
            "CALM FOX PLAYS",
            0,
            1,
            2,
            2,
        )
        drawer = tree[back["parent_id"]]
        bay = tree[drawer["parent_id"]]
        row = tree[bay["parent_id"]]
        assert row["parent_id"] == root and row["row"] == 0 and bay["col"] == 0
        assert drawer["grid"] == {"cols": 3, "rows": 3} and drawer["col"] == 0 and drawer["w"] == 3
        assert not drawer["accepts_items"] and back["accepts_items"]
        assert all(not loc["light_indexes"] for loc in tree.values())
        inventory = good(client.get("/inventory", headers=h))["items"]
        assert [(q["bin_id"], q["quantity"]) for q in inventory] == [("old", 12)]
        assert (
            good(client.get("/locations/" + KEY, headers=headers("member")))["location"]["id"]
            == KEY
        )
        good(
            client.post(
                "/inventory",
                json={"bin_id": KEY, "name": "M3", "quantity": 5},
                headers=h,
            )
        )
        source = SimpleNamespace(json=lambda path: good(client.get(path, headers=h)))
        backup = tmp_path / "places.zip"
        create_backup_bundle(source, backup)
        assert verify_backup_bundle(backup)["locations"] == len(tree)
        with ZipFile(backup) as package:
            raw = package.read("manifest.json")
            assert all(
                private not in raw for private in (b"Maker", b"preview_key", b"installed_token")
            )
            shared = json.loads(raw)["snapshot"]["locations"]
            same = next(row for row in shared if row["id"] == KEY)
            assert (same["parent_id"], same["col"], same["row"], same["w"], same["h"]) == (
                drawer["id"],
                0,
                1,
                2,
                2,
            )

        assert client.put(p, json={**draft(), "revision": 1}, headers=h).status_code == 409
    with studio_client(tmp_path) as client:
        assert good(client.post(p + "/confirm", json=payload, headers=h))["root_id"] == root
        assert len(good(client.get("/locations", headers=h))["locations"]) == 33


def test_private_profiles_workspace_scope_and_read_only_member(tmp_path):
    with studio_client(tmp_path) as client:
        h = headers()
        viewer, member, other = (
            headers("viewer"),
            headers("member"),
            headers(space=OTHER),
        )
        assert client.get("/studio/me", headers=headers("agent:test")).status_code == 403
        assert client.get("/studio/me", headers=headers("member", OTHER)).status_code == 403
        good(client.put("/studio/me", headers=h, json={"username": "Blue"}))
        good(client.put("/studio/bins", headers=h, json=bin_file()))
        plan = good(client.post("/studio/plans", headers=h, json=draft()))
        path = "/studio/plans/" + plan["id"]
        for headers_ in [other, viewer, member]:
            assert not good(client.get("/studio/plans", headers=headers_))["plans"]
            assert client.get(path, headers=headers_).status_code == 404
            assert client.post(path + "/preview", headers=headers_, json={}).status_code == 404
            assert (
                client.put(
                    path, headers=headers_, json={**draft(linked=False), "revision": 1}
                ).status_code
                == 404
            )
        assert good(client.get("/studio/me", headers=other))["username"] == "Blue"
        assert good(client.get("/studio/bins", headers=other))["items"] == bin_file()["items"]
        assert good(client.get("/studio/me", headers=member))["username"] == ""
        assert not good(client.get("/studio/bins", headers=member))["items"]
        assert client.post("/studio/plans", headers=member, json=draft()).status_code == 422
        assert not good(client.get("/studio/me", headers=viewer))["can_edit"]
        good(client.put("/studio/me", headers=viewer, json={"username": "Blue"}))
        view_plan = good(client.post("/studio/plans", headers=viewer, json=draft(linked=False)))
        view_path = "/studio/plans/" + view_plan["id"]
        preview = good(client.post(view_path + "/preview", headers=viewer, json={}))
        assert (
            client.post(
                view_path + "/confirm", headers=viewer, json={"token": preview["token"]}
            ).status_code
            == 403
        )
        assert good(client.get("/locations", headers=h))["locations"] == []
        for user in [member, viewer]:
            assert not good(client.get("/studio/bins", headers=user))["items"]


def test_local_mode_has_no_invented_identity_or_public_data(tmp_path, monkeypatch):
    import searchable_storage_led.api as api

    monkeypatch.setattr(api, "__file__", str(tmp_path / "api.py"))
    monkeypatch.setattr(api.resources, "files", lambda package: tmp_path)
    static = tmp_path / "static"
    static.mkdir()
    (static / "studio.html").write_text("<p>Test shell</p>")
    with studio_client(tmp_path, offline=True) as client:
        assert client.get("/studio").status_code == 200
        me = good(client.get("/studio/me"))
        assert me == dict(
            signed_in=False,
            username="",
            can_edit=False,
            workspace_id=None,
            designer=False,
        )
        assert client.get("/studio/bins").status_code == 401
        assert client.get("/studio/plans").status_code == 401
        assert client.put("/studio/me", json={"username": "Local"}).status_code == 401
        assert client.get("/studio/print").status_code == 404
        (static / "studio-print.html").write_text("<p>Optional designer</p>")
        assert good(client.get("/studio/me"))["designer"] is True
        response = client.get("/studio/print")
        assert response.status_code == 200 and response.text == "<p>Optional designer</p>"
        csp = response.headers["content-security-policy"]
        assert "sandbox allow-scripts allow-downloads allow-modals" in csp
        assert "connect-src 'none'" in csp and "frame-ancestors 'self'" in csp
        assert "allow-same-origin" not in csp and "img-src data: blob:" in csp
        assert "no-store" in response.headers["cache-control"]
    with studio_client(tmp_path) as client:
        assert client.get("/studio").status_code == 200
        assert client.get("/studio/print").status_code == 200
        assert client.get("/studio/me").status_code == 401


def test_layout_rejections_and_immutable_physical_identity(tmp_path):
    with studio_client(tmp_path) as client:
        h = headers()

        def invalid(method, url, body):
            assert (
                client.request(method, "/studio/" + url, json=body, headers=h).status_code == 422
            ), body

        for value in ["   ", "x" * 81, "\n<script>"]:
            invalid("PUT", "me", {"username": value})
        d = bin_file()
        invalid("PUT", "bins", {**d, "items": d["items"] * 2})
        for bad in [
            {"key": "MPB:NO"},
            {"n": True},
            {"m": 4},
            {"reassign": "not allowed"},
            {"plan": {"drawer": "S1-33-B", "x": 2, "y": 0, "r": 0}},
        ]:
            invalid("PUT", "bins", {**d, "items": [d["items"][0] | bad]})
        good(client.put("/studio/bins", headers=h, json=d))
        assert client.put("/studio/bins", headers=h, json=d).status_code == 409
        d["revision"] = 1
        d["items"][0]["name"] = "BOLD FOX NAPS"
        assert client.put("/studio/bins", headers=h, json=d).status_code == 409
        for bad in [
            {"bays": 13},
            {"rows": []},
            {"format": "other"},
            {"levels": True},
            {"extra": 1},
        ]:
            body = draft()
            body["plan"].update(bad)
            invalid("POST", "plans", body)
        for bad in [
            {"n": 3},
            {"m": 2},
            {"x": 2},
            {"d": 2},
            {"y": 1},
            {"d": "0"},
            {"n": 1},
        ]:
            body = draft(linked=False)
            body["plan"]["rows"][0][0]["bins"][0].update(bad)
            invalid("POST", "plans", body)
        for bad in [
            {"row": 1},
            {"bay": 1},
            {"bin": 0},
            {"bin": 4},
            {"key": "MPB:BCDEFGHIJKLMNOPQ"},
        ]:
            body = draft()
            body["links"][0].update(bad)
            invalid("POST", "plans", body)
        body = draft()
        body["links"] *= 2
        invalid("POST", "plans", body)
        assert not good(client.get("/studio/plans", headers=h))["plans"]
        assert not good(client.get("/locations", headers=h))["locations"]


def test_stale_previews_duplicate_names_and_reused_keys(tmp_path):
    h = headers()
    with studio_client(tmp_path) as client:
        saved = good(client.put("/studio/bins", headers=h, json=bin_file()))
        plan = good(client.post("/studio/plans", headers=h, json=draft()))
        path = "/studio/plans/" + plan["id"]

        def preview():
            return good(client.post(path + "/preview", headers=h, json={}))["token"]

        def confirm(token):
            return client.post(path + "/confirm", headers=h, json={"token": token})

        token = preview()
        edited = {**draft(), "revision": 1, "name": "Bolts"}
        del edited["links"]
        result = good(client.put(path, headers=h, json=edited))
        assert result["revision"] == 2 and result["links"] == draft()["links"]
        assert client.put(path, headers=h, json=edited).status_code == 409
        assert confirm(token).status_code == 409
        token = preview()
        saved["items"][0]["plan"] = None
        good(client.put("/studio/bins", headers=h, json=saved))
        assert confirm(token).status_code == 409
        assert confirm("0" * 64).status_code == 409
        assert (
            client.post(path + "/preview", headers=h, json={"parent_id": "unknown"}).status_code
            == 404
        )
        token = preview()
        for body in [{**draft(linked=False), "name": "  bolts  "}, draft()]:
            conflicting = good(client.post("/studio/plans", headers=h, json=body))
            alternate = "/studio/plans/" + conflicting["id"]
            assert (
                client.post(alternate + "/confirm", headers=h, json={"token": token}).status_code
                == 409
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: good(confirm(token)), range(2)))
        assert sorted(p["created"] for p in results) == [False, True]
        assert results[0]["root_id"] == results[1]["root_id"]
        assert client.post(alternate + "/preview", headers=h, json={}).status_code == 409
        assert len(good(client.get("/locations", headers=h))["locations"]) == 9


def test_database_fault_rolls_back_places_and_plan(tmp_path):
    h = headers()
    with studio_client(tmp_path) as client:
        plan = good(client.post("/studio/plans", headers=h, json=draft(linked=False)))
        path = "/studio/plans/" + plan["id"]
        preview = good(client.post(path + "/preview", headers=h, json={}))
        body = {"token": preview["token"]}
        with sqlite3.connect(tmp_path / f"{SPACE}.db") as db:
            db.execute("""CREATE TRIGGER fail_bin BEFORE INSERT ON locations WHEN NEW.type='bin'
                          BEGIN SELECT RAISE(ABORT,'late bin failure'); END;""")
        failure = client.post(path + "/confirm", headers=h, json=body)
        assert failure.status_code in (409, 503)
        assert not good(client.get("/locations", headers=h))["locations"]
        assert good(client.get(path, headers=h))["root_id"] is None
        with sqlite3.connect(tmp_path / f"{SPACE}.db") as db:
            db.execute("DROP TRIGGER fail_bin")
        assert good(client.post(path + "/confirm", headers=h, json=body))["created"]


@pytest.mark.parametrize("include", ["frame", "drawers", "all"])
def test_layout_is_independent_of_print_selection(tmp_path, include):
    """The print checklist does not remove designed bins from a saved cabinet."""
    with studio_client(tmp_path) as client:
        h = headers("member")
        design = draft(linked=False)
        design["plan"].update(frame="back", include=include, guidance="flex", rod="empty")
        block = design["plan"]["rows"][0][0]
        block["widths"] = [1, 5]
        block["bins"] = [dict(d=0, x=0, y=0, n=1, m=3), dict(d=1, x=0, y=0, n=5, m=3)]
        plan = good(client.post("/studio/plans", headers=h, json=design))
        base = "/studio/plans/" + plan["id"]
        assert good(client.get(base, headers=h))["plan"] == design["plan"]
        preview = good(client.post(base + "/preview", headers=h, json={}))
        assert preview["counts"] == dict(rows=1, bays=1, drawers=2, bins=2, linked=0)
        receipt = good(client.post(base + "/confirm", headers=h, json={"token": preview["token"]}))
        assert receipt["created"] and receipt["root_id"].startswith("studio-")
        shared = good(client.get("/locations", headers=headers("viewer")))["locations"]
        assert len(shared) == 7
        assert any(p["type"] == "drawer" and p["col"] == 1 and p["w"] == 5 for p in shared)
        assert not good(client.get("/locations", headers=headers(space=OTHER)))["locations"]


def test_exact_r1_legacy_bin_formats_can_be_reimported(tmp_path):
    from searchable_storage_led.studio import BIN_NAMES

    assert len(BIN_NAMES) == 1024
    rows = bin_file()
    rows["items"].append(
        dict(
            key="MPB:BCDEFGHIJKLMNOPQ",
            name="BOLD FOX NAPS",
            n=1,
            m=2,
            u=5,
            mode="words",
            magnets="all",
            home=dict(drawer="D04", x=0, y=1, r=0),
            plan=None,
            away=True,
            sample=False,
        )
    )
    with studio_client(tmp_path) as client:
        h = headers()
        saved = good(client.put("/studio/bins", headers=h, json=rows))
        assert good(client.get("/studio/bins", headers=h)) == saved
        saved["items"][1]["home"]["y"] = 0
        assert client.put("/studio/bins", headers=h, json=saved).status_code == 422
        assert not good(client.get("/locations", headers=h))["locations"]


@pytest.mark.parametrize(("size", "count", "expected_timeout"), [(1, 9, 10), (12, 1021, 30)])
def test_hosted_confirm_lost_response_reopens_receipt(tmp_path, size, count, expected_timeout):
    """Run through the production REST adapter without connecting to any services."""
    state = {}
    rpc_calls = []
    reads = []

    def transport(request, timeout):
        url = urlsplit(request.full_url)
        table = url.path.split("/")[-1]
        method = request.get_method()
        query = parse_qs(url.query)
        body = json.loads(request.data) if request.data else None
        data = []
        if table == "studio_profiles":
            assert query["user_id"] == ["eq.owner"] and "workspace_id" not in query
            data = [{"username": "Test", "revision": 1, "items": bin_file()["items"]}]
        elif table == "studio_plans" and method == "POST":
            assert body["workspace_id"] == SPACE and body["user_id"] == "owner"
            state.update(body, root_id=None, revision=1, updated_at="2026-01-01T00:00:00Z")
            data = [state]
        elif table == "studio_plans" and method == "GET":
            assert query["workspace_id"] == ["eq." + SPACE]
            assert query["user_id"] == ["eq.owner"] and query["id"] == ["eq." + state["id"]]
            data = [state]
        elif table == "locations":
            assert query["workspace_id"] == ["eq." + SPACE]
            reads.append(table)
        elif table == "magpie_install_studio_plan":
            rpc_calls.append(timeout)
            assert body["target_user_id"] == "owner" and body["target_workspace_id"] == SPACE
            assert body["expected_revision"] == body["expected_bins_revision"] == 1
            places = body["location_rows"]
            assert len(places) == count
            linked = next(row for row in places if row["local_code"] == KEY)
            assert (linked["cell_col"], linked["cell_row"], linked["cell_w"], linked["cell_h"]) == (
                0,
                1,
                2,
                2,
            )
            state.update(
                root_id=places[0]["local_code"],
                installed_token=body["confirmation_token"],
                parent_id=None,
            )
            return HttpResponse(502, b'{"message":"lost response"}')
        else:
            pytest.fail(f"Unexpected hosted request {table} {method}")
        assert timeout == 10
        return HttpResponse(200, json.dumps(data).encode())

    cloud = SupabaseRestClient(
        url="https://project.example.com", api_key="test", transport=transport
    )
    h = headers()
    with studio_client(tmp_path, cloud=cloud) as client:
        saved = good(client.post("/studio/plans", headers=h, json=draft(levels=size, bays=size)))
        assert not {"preview_key", "installed_token", "user_id"} & saved.keys()
        path = "/studio/plans/" + saved["id"]
        preview = good(client.post(path + "/preview", headers=h, json={}))
        body = {"token": preview["token"]}
        assert client.post(path + "/confirm", json=body, headers=h).status_code == 503
        receipt = good(client.post(path + "/confirm", json=body, headers=h))
        assert receipt["root_id"] == state["root_id"] and not receipt["created"]
        assert rpc_calls == [expected_timeout]
        assert reads == ["locations"]


def test_deep_guidance_round_trip_requires_open_frame(tmp_path):
    design = draft(linked=False)
    design["plan"]["guidance"] = "deep"
    h = headers()
    with studio_client(tmp_path) as client:
        result = good(client.post("/studio/plans", headers=h, json=design))
    with studio_client(tmp_path) as client:
        path = "/studio/plans/" + result["id"]
        assert good(client.get(path, headers=h))["plan"] == design["plan"]
        assert good(client.post(path + "/preview", headers=h, json={}))["counts"]["drawers"] == 2
        design["plan"]["frame"] = "back"
        assert client.post("/studio/plans", headers=h, json=design).status_code == 422
        assert client.put(path, headers=h, json={**design, "revision": 1}).status_code == 422
        assert good(client.get(path, headers=h))["revision"] == 1
