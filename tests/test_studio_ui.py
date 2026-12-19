"""Exercise the real Studio shell without a network or a live Magpie account.

Install Playwright and its Chromium browser for the browser tests. Set
STUDIO_BROWSER=webkit to exercise the same flow with WebKit.
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src/searchable_storage_led/static"
ORIGIN = "https://example.com"
BIN = {
    "key": "MPB:" + "A" * 16,
    "name": "SWIFT FOX JUMPS",
    "n": 2,
    "m": 3,
    "u": 4,
    "mode": "both",
    "magnets": "corners",
    "plan": {"drawer": "S1-33-A", "x": 0, "y": 0, "r": 0},
    "home": None,
    "away": False,
}
CABINET = {
    "format": "magpie-cabinet-v1",
    "bays": 1,
    "levels": 1,
    "frame": "back",
    "guidance": "flex",
    "rod": "empty",
    "include": "frame",
    "rows": [[{
        "format": "magpie-r1-layout-v1",
        "scope": "row",
        "widths": [3, 3],
        "bins": [
            {"d": 0, "x": 0, "y": 0, "n": 2, "m": 3},
            {"d": 0, "x": 2, "y": 0, "n": 1, "m": 3},
            {"d": 1, "x": 0, "y": 0, "n": 3, "m": 3},
        ],
        "height": 4,
        "pockets": "none",
        "markings": "words",
    }]],
}


def test_studio_is_reachable_from_places_and_account():
    for page in ["index", "storage", "account"]:
        assert 'href="/studio"' in (STATIC / f"{page}.html").read_text()


@pytest.fixture
def studio():
    playwright = pytest.importorskip("playwright.sync_api")
    html = (STATIC / "studio.html").read_text()
    state = SimpleNamespace(
        me={"signed_in": True, "workspace_id": "shop", "username": "", "can_edit": True},
        bins={"version": 4, "items": [], "revision": 0},
        plans={},
        writes=[],
        errors=[],
    )

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        assert url.hostname == "example.com"
        if path == "/studio":
            return route.fulfill(body=html, content_type="text/html")
        if path in {"/theme.css", "/auth.js", "/product-shell.js", "/app-icon.svg"}:
            return route.fulfill(path=STATIC / path[1:])
        if path == "/auth/config":
            return route.fulfill(json={"mode": "supabase" if state.me["signed_in"] else "none"})
        if path == "/client/bootstrap":
            return route.fulfill(json={
                "identity": {"workspace_id": "shop"},
                "workspaces": [{"id": "shop", "name": "Workshop"}],
            })
        if not path.startswith("/studio/") and path != "/locations":
            return route.fulfill(status=404)
        if state.me["signed_in"]:
            assert request.headers["authorization"].startswith("Bearer ")
            assert request.headers["x-magpie-workspace"] == "shop"
        else:
            assert path == "/studio/me"
        payload = request.post_data_json
        if request.method != "GET":
            state.writes.append((path, payload))
        if path == "/studio/me":
            if payload:
                state.me.update(payload)
            return route.fulfill(json=state.me)
        if path == "/studio/bins":
            if payload:
                if payload["revision"] != state.bins["revision"]:
                    return route.fulfill(status=409, json={"detail": "My bins changed. Reload."})
                state.bins = {**payload, "revision": payload["revision"] + 1}
            return route.fulfill(json=state.bins)
        if path == "/locations":
            return route.fulfill(json={"locations": [
                {"id": "room", "label": "Bench", "type": "area", "active": True}
            ]})
        if path == "/studio/plans":
            if request.method == "GET":
                return route.fulfill(json={"plans": list(state.plans.values())})
            key = str(len(state.plans) + 1)
            state.plans[key] = {**payload, "id": key, "revision": 1, "root_id": None}
            return route.fulfill(json=state.plans[key])
        plan = state.plans[path.split("/")[3]]
        counts = {"rows": 1, "bays": 1, "drawers": 2, "bins": 3, "linked": 1}
        if path.endswith("/preview"):
            return route.fulfill(json={
                "plan_id": plan["id"], "name": plan["name"], "revision": plan["revision"],
                "workspace_id": "shop", "counts": counts, "root_id": None,
                "token": "review-" + str(payload.get("parent_id")),
            })
        if path.endswith("/confirm"):
            assert payload == {"token": "review-room", "parent_id": "room"}
            plan["root_id"] = "cab-1"
            return route.fulfill(json={"root_id": "cab-1", "created": True, "counts": counts})
        if request.method == "PUT":
            assert payload["revision"] == plan["revision"]
            plan.update(payload)
            plan["revision"] += 1
        return route.fulfill(json=plan)

    with playwright.sync_playwright() as driver:
        engine = getattr(driver, os.environ.get("STUDIO_BROWSER", "chromium"))
        if not Path(engine.executable_path).exists():
            pytest.skip(f"Install Playwright {engine.name} for browser checks")
        with engine.launch() as browser:
            page = browser.new_page(service_workers="block")
            page.set_default_timeout(3500)
            page.on("pageerror", lambda error: state.errors.append(str(error)))
            page.route("**/*", serve)
            page.add_init_script("""
                localStorage.setItem("magpie.auth.session.v1",
                    JSON.stringify({access_token:crypto.randomUUID()}));
                localStorage.setItem("Magpie.GFBins.local.v4", "untouched");
            """)
            state.page = page
            state.button = lambda text: page.get_by_role("button", name=text, exact=True)
            state.expect = playwright.expect
            yield state
            assert not state.errors
            assert page.evaluate('localStorage.getItem("Magpie.GFBins.local.v4")') == "untouched"


def upload(page, selector, name, value):
    page.locator(selector).set_input_files({
        "name": name, "mimeType": "application/json", "buffer": json.dumps(value).encode(),
    })


def download(studio, label):
    with studio.page.expect_download() as event:
        studio.button(label).click()
    return json.loads(event.value.path().read_text())


def test_private_bins_and_plan_then_explicit_shared_places(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    button("Set username").click()
    page.get_by_label("Username", exact=True).fill("Robin")
    button("Save username").click()
    expect(button("Robin")).to_be_visible()
    page.get_by_role("button", name="My bins").click()
    backup = {"version": 4, "items": [BIN]}
    upload(page, "#binFile", "Marked-bins.json", backup)
    expect(button("Add to My bins")).to_be_visible()
    assert not studio.bins["items"]
    button("Add to My bins").click()
    expect(page.get_by_text(BIN["key"], exact=True)).to_be_visible()
    assert download(studio, "Export bins") == backup
    upload(page, "#binFile", "My-bins.json", backup)
    expect(page.get_by_text("already in My bins", exact=False)).to_be_visible()
    upload(page, "#binFile", "My-bins.json", {"version": 4, "items": [{**BIN, "n": 1}]})
    expect(page.get_by_text("conflict", exact=False)).to_be_visible()
    assert [path for path, _ in studio.writes] == ["/studio/me", "/studio/bins"]

    button("Cabinets").click()
    upload(page, "#planFile", "Cabinet.json", CABINET)
    expect(button("Bin B1, 3 × 3")).to_be_visible()
    assert not studio.plans
    page.get_by_label("Cabinet name").fill("Hardware")
    button("Bin A1, 2 × 3").click()
    page.get_by_label("Printed ID").select_option(BIN["key"])
    button("Link bin").click()
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    assert studio.plans["1"]["links"] == [{"row": 0, "bay": 0, "bin": 0, "key": BIN["key"]}]
    page.reload()
    expect(page.get_by_label("Cabinet name")).to_have_value("Hardware")
    assert download(studio, "Download Cabinet.json") == CABINET
    button("Review for Places").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Workshop")
    expect(dialog).to_contain_text("3 bins")
    expect(dialog).to_contain_text(BIN["name"])
    button("Cancel").click()
    assert not studio.plans["1"]["root_id"]
    button("Review for Places").click()
    page.get_by_label("Add inside").select_option("room")
    button("Add to Places").click()
    manage = page.get_by_role("link", name="Manage in Places")
    expect(manage).to_have_attribute("href", "/storage?view=places&location=cab-1")
    page.reload()
    expect(manage).to_be_visible()
    expect(page.get_by_label("Cabinet name")).to_be_disabled()
    button("Duplicate").click()
    page.get_by_label("Cabinet name").fill("Hardware 2")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    assert studio.plans["2"]["links"] == []
    assert sum(path.endswith("/confirm") for path, _ in studio.writes) == 1


def test_new_cabinet_is_responsive_and_viewer_keeps_it_private(studio):
    studio.me["can_edit"] = False
    page, button, expect = studio.page, studio.button, studio.expect
    page.set_viewport_size({"width": 360, "height": 780})
    page.goto(ORIGIN + "/studio")
    page.get_by_label("Cabinet name").fill("Small parts")
    page.get_by_label("Levels").select_option("2")
    page.get_by_label("Drawer widths").select_option("111111")
    button("Save plan").click()
    expect(page.get_by_text("Saved privately", exact=False)).to_be_visible()
    assert studio.plans["1"]["plan"]["rows"][0][0]["widths"] == [1] * 6
    assert studio.plans["1"]["plan"]["rows"][1][0]["widths"] == [3, 3]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(button("Review for Places")).not_to_be_visible()
    page.get_by_label("Cabinet name").fill("Fasteners")
    button("Save plan").click()
    expect(page.get_by_text("Saved privately", exact=False)).to_be_visible()
    assert studio.plans["1"]["revision"] == 2


def test_no_account_keeps_files_local(studio):
    studio.me.update(signed_in=False, can_edit=False, workspace_id=None)
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    expect(page.get_by_text("Local only", exact=False)).to_be_visible()
    upload(page, "#planFile", "Cabinet.json", CABINET)
    expect(button("Bin B1, 3 × 3")).to_be_visible()
    assert download(studio, "Download Cabinet.json") == CABINET
    expect(button("Save plan")).not_to_be_visible()
    assert not studio.writes
