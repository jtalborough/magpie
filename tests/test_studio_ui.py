"""Exercise the real Studio shell without a network or a live Magpie account.

Install Playwright and its Chromium browser for the browser tests. Set
STUDIO_BROWSER=webkit to exercise the same flow with WebKit.
"""

import json
import os
import shutil
import subprocess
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
    "rows": [
        [
            {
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
            }
        ]
    ],
}


def test_studio_is_reachable_from_places_and_account():
    for page in ["index", "storage", "account"]:
        assert 'href="/studio"' in (STATIC / f"{page}.html").read_text()


def test_studio_file_contracts():
    """Check every offered layout and name even when browsers are unavailable."""
    from searchable_storage_led.studio import BIN_NAMES, Cabinet

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for Studio file checks")
    html = (STATIC / "studio.html").read_text()
    script = html.split('<script id="studio-files">', 1)[1].split("</script>", 1)[0]
    result = subprocess.run(
        [node, "-"],
        check=True,
        capture_output=True,
        text=True,
        input=script
        + "\nconst kit = "
        + json.dumps(matching_set())
        + ";\n"
        + "const cabinet = "
        + json.dumps(CABINET)
        + ";\n"
        + """
            const assert = require("node:assert/strict");
            const plans = [];
            for (const i of range(31)) {
              for (const style of patterns) {
                const row = layout(widthsFor(i + 1), style);
                plans.push(checkPlan({...newPlan(), rows:[[row]]}));
              }
            }
            const row = cabinet.rows[0][0];
            const second = kit.map((b, i) => ({
              ...b, name:["TINY FOX WAVES", "HAPPY FOX SINGS", "KEEN FOX HOPS"][i],
              key:"MPB:" + "DEF"[i].repeat(16)
            }));
            const merged = mergeBins(kit, second);
            assert.equal(merged.renumbered, 1);
            assert.equal(merged.added[0].plan.drawer, "S2-33-A");
            assert.deepEqual(mergeBins(merged.items, second).items, merged.items);
            // The second kit was renumbered to set 2. One bin now lives in set 1.
            const relocated = structuredClone(merged.items);
            relocated[3].home = {...second[0].plan};
            assert.deepEqual(mergeBins(relocated, second).items, relocated);
            const extra = {...kit[0], name:"MERRY FOX EATS", key:"MPB:" + "G".repeat(16), plan:null};
            assert.deepEqual(mergeBins(relocated, [...second, extra]).items, [...relocated, extra]);
            assert.deepEqual(matchingSet(row, kit, []).keys, kit.map(b => b.key));
            assert(!matchingSet(row, merged.items, []));
            assert(!matchingSet(row, kit, [{key:kit[0].key}]));
            assert(!matchingSet(row, kit.slice(1), []));
            const moved = structuredClone(kit);
            moved[0].home = {...moved[0].plan, drawer:"S2-33-B"};
            assert(!matchingSet(row, moved, []));
            assert.deepEqual(mergeBins(moved, kit).items, moved);
            assert.throws(() => mergeBins(kit, [{...second[0], name:kit[0].name}]));
            assert.throws(() => mergeBins(kit, [{...kit[0], magnets:"all"}]));
            console.log(JSON.stringify({names:[...binNames], plans}));
        """,
    )
    data = json.loads(result.stdout)
    assert len(data["names"]) == 1024
    assert set(data["names"]) == BIN_NAMES
    assert len(data["plans"]) == 155
    for plan in data["plans"]:
        assert Cabinet.model_validate(plan).model_dump() == plan


@pytest.fixture
def studio(tmp_path, request):
    """Serve Magpie directly through TestClient, with no HTTP server or outside calls."""
    from test_studio import OTHER, SPACE, headers, studio_client

    playwright = pytest.importorskip("playwright.sync_api")
    mode = getattr(request, "param", "owner")
    offline = mode == "offline"
    role = "viewer" if mode == "viewer" else "owner"
    state = SimpleNamespace(writes=[], errors=[])

    def serve(route):
        req = route.request
        url = urlsplit(req.url)
        path = url.path
        assert url.hostname == "example.com"
        if path == "/auth/config":
            return route.fulfill(json={"mode": "none" if offline else "supabase"})
        if path == "/studio/print":
            # A tiny, opaque-origin print session. No generated print assets needed.
            return route.fulfill(
                content_type="text/html",
                body="""
                <script>
                  const {port1, port2} = new MessageChannel();
                  let snapshot;
                  port1.onmessage = ({data}) => {
                    if (data.type === "start") {
                      snapshot = data;
                      port1.postMessage({type:"ready"});
                    } else if (data.type === "return") {
                      snapshot.plan.rod = "quarter";
                      port1.postMessage({type:"result", value:snapshot});
                    }
                  };
                  parent.postMessage("magpie-designer-v1", location.origin, [port2]);
                </script>""",
            )
        if path.startswith("/studio/"):
            if offline:
                assert path == "/studio/me"
            else:
                assert req.headers["x-magpie-workspace"] in {SPACE, OTHER}
                assert req.headers["authorization"] == state.headers["Authorization"]
            if req.method != "GET":
                state.writes.append((path, req.post_data_json))
        response = client.request(
            req.method,
            path + ("?" + url.query if url.query else ""),
            content=req.post_data_buffer,
            headers={
                k: v
                for k, v in req.headers.items()
                if k in {"authorization", "x-magpie-workspace", "content-type"}
            },
        )
        if path == "/studio/me" and mode == "designer":
            return route.fulfill(json={**response.json(), "designer": True})
        route.fulfill(
            status=response.status_code,
            body=response.content,
            content_type=response.headers.get("content-type"),
        )

    with (
        playwright.sync_playwright() as driver,
        studio_client(tmp_path, offline=offline) as client,
    ):
        engine = getattr(driver, os.environ.get("STUDIO_BROWSER", "chromium"))
        if not Path(engine.executable_path).exists():
            pytest.skip(f"Install Playwright {engine.name} for browser checks")
        with engine.launch() as browser:
            page = browser.new_context(service_workers="block").new_page()
            page.set_default_timeout(5000)
            page.on("pageerror", lambda error: state.errors.append(str(error)))
            page.route("**/*", serve)
            page.add_init_script("""
                if (window === top) {
                    localStorage.setItem("Magpie.GFBins.local.v4", "untouched");
                }
            """)
            if not offline:
                page.add_init_script(f"""
                    if (window === top && !localStorage.getItem("magpie.auth.session.v1")) {{
                        localStorage.setItem("magpie.auth.session.v1",
                            JSON.stringify({{access_token:{json.dumps(role)}}}));
                    }}
                """)
            state.page = page
            state.client = client
            state.headers = headers(role)
            state.get = lambda path: client.get(path, headers=state.headers).json()
            state.button = lambda text: page.get_by_role(
                "button", name=text, exact=True
            )
            state.expect = playwright.expect
            yield state
            assert not state.errors
            assert (
                page.evaluate('localStorage.getItem("Magpie.GFBins.local.v4")')
                == "untouched"
            )


def upload(page, selector, name, value):
    page.locator(selector).set_input_files(
        {
            "name": name,
            "mimeType": "application/json",
            "buffer": json.dumps(value).encode(),
        }
    )


def download(studio, label):
    with studio.page.expect_download() as event:
        studio.button(label).click()
    return json.loads(event.value.path().read_text())


def test_private_bins_and_plan_then_explicit_shared_places(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    studio.client.post(
        "/locations",
        headers=studio.headers,
        json={"id": "room", "label": "Bench", "type": "room"},
    ).raise_for_status()
    page.goto(ORIGIN + "/studio")
    button("Set username").click()
    page.get_by_label("Username", exact=True).fill("Robin")
    button("Save username").click()
    expect(button("Robin")).to_be_visible()
    page.get_by_role("button", name="My bins").click()
    backup = {"version": 4, "items": [BIN]}
    upload(page, "#binFile", "Marked-bins.json", backup)
    expect(button("Add to My bins")).to_be_visible()
    assert not studio.get("/studio/bins")["items"]
    button("Add to My bins").click()
    expect(page.get_by_text(BIN["key"], exact=True)).to_be_visible()
    assert download(studio, "Export bins") == backup
    upload(page, "#binFile", "My-bins.json", backup)
    expect(page.locator("#message")).to_contain_text("already in My bins")
    upload(page, "#binFile", "My-bins.json", {"version": 4, "items": [{**BIN, "n": 1}]})
    expect(page.get_by_text("conflict", exact=False)).to_be_visible()
    assert [path for path, _ in studio.writes] == ["/studio/me", "/studio/bins"]

    button("Cabinets").click()
    upload(page, "#planFile", "Cabinet.json", CABINET)
    expect(button("Bin B1, 3 × 3")).to_be_visible()
    assert not studio.get("/studio/plans")["plans"]
    page.get_by_label("Cabinet name").fill("Hardware")
    button("Bin A1, 2 × 3").click()
    page.get_by_label("Printed ID").select_option(BIN["key"])
    button("Link bin").click()
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    plan = "/studio/plans/" + studio.get("/studio/plans")["plans"][0]["id"]
    assert studio.get(plan)["links"] == [
        {"row": 0, "bay": 0, "bin": 0, "key": BIN["key"]}
    ]
    page.reload()
    expect(page.get_by_label("Cabinet name")).to_have_value("Hardware")
    assert download(studio, "Download Cabinet.json") == CABINET
    button("Review for Places").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Workshop")
    expect(dialog).to_contain_text("3 bins")
    expect(dialog).to_contain_text(BIN["name"])
    button("Cancel").click()
    assert not studio.get(plan)["root_id"]
    button("Review for Places").click()
    page.get_by_label("Add inside").select_option("room")
    button("Add to Places").click()
    manage = page.get_by_role("link", name="Manage in Places")
    expect(manage).to_be_visible()
    root = studio.get(plan)["root_id"]
    expect(manage).to_have_attribute("href", "/storage?view=places&location=" + root)
    places = {p["id"]: p for p in studio.get("/locations")["locations"]}
    assert places[root]["parent_id"] == "room"
    assert places[BIN["key"]]["label"] == BIN["name"]
    manage.click()
    page.get_by_role("link", name="View Studio plan").click()
    expect(manage).to_be_visible()
    page.reload()
    expect(manage).to_be_visible()
    expect(page.get_by_label("Cabinet name")).to_be_disabled()
    button("Duplicate").click()
    page.get_by_label("Cabinet name").fill("Hardware 2")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    copy = next(
        p for p in studio.get("/studio/plans")["plans"] if p["name"] == "Hardware 2"
    )
    assert studio.get("/studio/plans/" + copy["id"])["links"] == []
    assert sum(path.endswith("/confirm") for path, _ in studio.writes) == 1


@pytest.mark.parametrize("studio", ["viewer"], indirect=True)
def test_new_cabinet_is_responsive_and_viewer_keeps_it_private(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.set_viewport_size({"width": 360, "height": 780})
    page.goto(ORIGIN + "/studio")
    page.get_by_label("Cabinet name").fill("Small parts")
    page.get_by_label("Levels").select_option("2")
    page.get_by_label("Drawer widths").select_option("111111")
    button("Save plan").click()
    expect(page.get_by_text("Saved privately", exact=False)).to_be_visible()
    plan = "/studio/plans/" + studio.get("/studio/plans")["plans"][0]["id"]
    assert studio.get(plan)["plan"]["rows"][0][0]["widths"] == [1] * 6
    assert studio.get(plan)["plan"]["rows"][1][0]["widths"] == [3, 3]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(button("Review for Places")).not_to_be_visible()
    page.get_by_label("Cabinet name").fill("Fasteners")
    button("Save plan").click()
    expect(page.get_by_text("Saved privately", exact=False)).to_be_visible()
    assert studio.get(plan)["revision"] == 2


@pytest.mark.parametrize("studio", ["offline"], indirect=True)
def test_no_account_keeps_files_local(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    expect(page.get_by_text("Local only", exact=False)).to_be_visible()
    upload(page, "#planFile", "Cabinet.json", CABINET)
    expect(button("Bin B1, 3 × 3")).to_be_visible()
    assert download(studio, "Download Cabinet.json") == CABINET
    expect(button("Save plan")).not_to_be_visible()
    assert not studio.writes


@pytest.mark.parametrize("studio", ["designer"], indirect=True)
def test_optional_print_session_returns_edits_to_the_draft_only(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    page.get_by_label("Cabinet name").fill("Fittings")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_visible()
    button("Design & print").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    button("Use changes").click()
    expect(page.get_by_role("dialog")).not_to_be_visible()
    assert download(studio, "Download Cabinet.json")["rod"] == "quarter"
    plan = "/studio/plans/" + studio.get("/studio/plans")["plans"][0]["id"]
    assert studio.get(plan)["plan"]["rod"] == "wide"
    assert len(studio.writes) == 1


def matching_set():
    return [
        {
            **BIN,
            "mode": "words",
            "magnets": "none",
            "n": width,
            "key": "MPB:" + letter * 16,
            "name": name,
            "plan": {**BIN["plan"], "x": x, "drawer": "S1-33-" + drawer},
        }
        for letter, name, width, x, drawer in [
            ("A", "SWIFT FOX JUMPS", 2, 0, "A"),
            ("B", "CALM FOX PLAYS", 1, 2, "A"),
            ("C", "BOLD FOX NAPS", 3, 0, "B"),
        ]
    ]


def test_matching_set_requires_review_and_layout_edits_cannot_silently_unlink(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    expect(button("Cabinets")).to_be_visible()
    upload(page, "#planFile", "Cabinet.json", CABINET)
    expect(button("Bin B1, 3 × 3")).to_be_visible()
    page.get_by_label("Cabinet name").fill("Clips")
    page.get_by_role("button", name="My bins").click()
    items = matching_set()
    upload(page, "#binFile", "Marked-bins.json", {"version": 4, "items": items})
    button("Add to My bins").click()
    expect(page.get_by_text(items[0]["key"], exact=True)).to_be_visible()
    button("Cabinets").click()
    button("Review set 1").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Clips")
    for item in items:
        expect(dialog).to_contain_text(item["name"])
    button("Cancel").click()
    expect(button("Bin A1, 2 × 3")).to_be_visible()
    button("Review set 1").click()
    button("Link 3 bins").click()
    expect(button("Bin A1, 2 × 3, linked")).to_be_visible()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_label("Drawer widths").select_option("51")
    expect(page.get_by_label("Drawer widths")).to_have_value("33")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    plan = "/studio/plans/" + studio.get("/studio/plans")["plans"][0]["id"]
    assert studio.get(plan)["links"] == [
        {"row": 0, "bay": 0, "bin": i, "key": b["key"]} for i, b in enumerate(items)
    ]
    assert studio.get("/studio/bins")["items"] == items
    assert not studio.get("/locations")["locations"]


def test_invalid_files_and_stale_import_leave_existing_work_intact(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    page.get_by_label("Cabinet name").fill("Original draft")
    bad = json.loads(json.dumps(CABINET))
    bad["rows"][0][0]["bins"][1]["x"] = 0
    upload(page, "#planFile", "Cabinet.json", bad)
    expect(page.locator("#message")).to_contain_text("overlap")
    expect(page.get_by_label("Cabinet name")).to_have_value("Original draft")
    page.get_by_role("button", name="My bins").click()
    upload(page, "#binFile", "My-bins.json", {"version": 4, "items": [BIN]})
    expect(button("Add to My bins")).to_be_visible()
    studio.client.put(
        "/studio/bins",
        headers=studio.headers,
        json={"version": 4, "items": matching_set(), "revision": 0},
    ).raise_for_status()
    button("Add to My bins").click()
    expect(page.get_by_role("alert")).to_contain_text("changed")
    assert studio.get("/studio/bins")["items"] == matching_set()
    button("Cancel").click()
    button("Cabinets").click()
    expect(page.get_by_label("Cabinet name")).to_have_value("Original draft")


@pytest.mark.parametrize("studio", ["designer"], indirect=True)
def test_print_handoff_keeps_placements_and_requires_consent_for_lost_links(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    items = matching_set()
    links = [
        {"row": 0, "bay": 0, "bin": i, "key": b["key"]} for i, b in enumerate(items)
    ]
    studio.client.put(
        "/studio/bins",
        headers=studio.headers,
        json={"version": 4, "items": items, "revision": 0},
    ).raise_for_status()
    studio.client.post(
        "/studio/plans",
        headers=studio.headers,
        json={"name": "Fasteners", "plan": CABINET, "links": links},
    ).raise_for_status()
    page.goto(ORIGIN + "/studio")
    expect(button("Review for Places")).to_be_enabled()
    assert page.evaluate("""async () => {
        const session = window.studioDesignerEntry;
        return await session.apply(session.snapshot());
    }""")
    page.once("dialog", lambda dialog: dialog.dismiss())
    assert not page.evaluate("""async () => {
        const session = window.studioDesignerEntry;
        return await session.apply({...session.snapshot(), links:[]});
    }""")
    expect(button("Bin A1, 2 × 3, linked")).to_be_visible()
    assert not studio.writes


def test_workspace_switch_does_not_move_a_draft_or_ask_for_a_new_profile(studio):
    from test_studio import OTHER, SPACE

    page, button, expect = studio.page, studio.button, studio.expect
    studio.client.put(
        "/studio/me", headers=studio.headers, json={"username": "Robin"}
    ).raise_for_status()
    page.goto(ORIGIN + "/studio")
    page.get_by_label("Cabinet name").fill("Desk")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    page.get_by_label("Cabinet name").fill("Unsaved")
    switch = page.get_by_title("Storage workspace")
    page.once("dialog", lambda dialog: dialog.dismiss())
    switch.select_option(OTHER)
    expect(switch).to_have_value(SPACE)
    expect(page.get_by_label("Cabinet name")).to_have_value("Unsaved")
    page.once("dialog", lambda dialog: dialog.accept())
    switch.select_option(OTHER)
    expect(page.get_by_label("Cabinet name")).to_have_value("")
    expect(switch).to_have_value(OTHER)
    expect(button("Robin")).to_be_visible()
    switch.select_option(SPACE)
    expect(page.get_by_label("Cabinet name")).to_have_value("Desk")
    assert len(studio.writes) == 1


def test_universal_guides_require_open_back_and_round_trip(studio):
    page, button, expect = studio.page, studio.button, studio.expect
    page.goto(ORIGIN + "/studio")
    page.get_by_text("Print settings", exact=True).click()
    guides, frame = (
        page.get_by_label("Guides"),
        page.get_by_role("combobox", name="Frame", exact=True),
    )
    expect(guides).to_have_value("guided")
    guides.select_option("deep")
    expect(page.get_by_text("R2 wide drawers", exact=False)).to_be_visible()
    frame.select_option("back")
    expect(guides).to_have_value("guided")
    assert guides.locator('option[value="deep"]').is_disabled()
    upload(page, "#planFile", "Cabinet.json", {**CABINET, "guidance": "deep"})
    expect(page.locator("#message")).to_contain_text("open back")
    prototype = {**CABINET, "frame": "open", "guidance": "deep"}
    page.once("dialog", lambda dialog: dialog.accept())
    upload(page, "#planFile", "Cabinet.json", prototype)
    expect(guides).to_have_value("deep")
    page.get_by_label("Cabinet name").fill("Prototype")
    button("Save plan").click()
    expect(button("Review for Places")).to_be_enabled()
    page.reload()
    expect(page.get_by_text("R2 wide drawers", exact=False)).to_be_visible()
    assert download(studio, "Download Cabinet.json") == prototype


def test_other_tabs_cannot_discard_or_take_ownership_of_a_draft(studio):
    from test_studio import OTHER, SPACE, headers

    page, button, expect = studio.page, studio.button, studio.expect
    studio.client.put(
        "/studio/me", headers=headers("member"), json={"username": "Scout"}
    ).raise_for_status()
    page.goto(ORIGIN + "/studio")
    name = page.get_by_label("Cabinet name")
    name.fill("Bench")
    other = page.context.new_page()
    other.route("**/*", lambda route: route.fulfill(content_type="text/html", body=""))
    other.goto(ORIGIN + "/another-tab")

    other.evaluate("id => localStorage.setItem('magpie.auth.workspace.v1', id)", OTHER)
    expect(page.get_by_text("Another tab switched", exact=False)).to_be_visible()
    expect(page.get_by_title("Storage workspace")).to_have_value(SPACE)
    expect(name).to_have_value("Bench")
    page.route(
        ORIGIN + "/auth/session", lambda route: route.fulfill(status=503), times=1
    )
    with page.expect_response(ORIGIN + "/auth/session"):
        other.evaluate("""localStorage.setItem("magpie.auth.session.v1",
            JSON.stringify({access_token:"owner", expires_in:3600}))""")
    expect(button("Check again")).to_be_visible()
    page.keyboard.press("Escape")
    button("Check again").click()
    expect(name).to_have_value("Bench")
    button("Save plan").click()
    expect(page.get_by_text("Saved privately", exact=False)).to_be_visible()
    expect(button("Review for Places")).not_to_be_visible()
    assert studio.get("/studio/plans")["plans"][0]["name"] == "Bench"
    assert not studio.client.get("/studio/plans", headers=headers(space=OTHER)).json()[
        "plans"
    ]

    other.evaluate("id => localStorage.setItem('magpie.auth.workspace.v1', id)", SPACE)
    expect(page.get_by_text("Another tab switched", exact=False)).not_to_be_visible()
    expect(button("Review for Places")).to_be_enabled()
    name.fill("Owner's edits")
    studio.headers = headers("member")
    other.evaluate("""localStorage.setItem("magpie.auth.session.v1",
        JSON.stringify({access_token:"member"}))""")
    expect(button("Scout")).to_be_visible()
    expect(name).to_have_value("")
    assert not studio.get("/studio/plans")["plans"]
    assert len(studio.writes) == 1
    other.close()
