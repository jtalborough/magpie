const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");

const staticDir = path.resolve(__dirname, "../../src/searchable_storage_led/static");

async function checkPlaces(browser, width) {
  const page = await browser.newPage({viewport: {width, height: 844}});
  const root = {id: "workshop", label: "Workshop", type: "room", active: true};
  const drawer = {id: "drawer", parent_id: root.id, type: "drawer", label: "Drawer", active: true, accepts_items: true, capacity_class: "small"};
  const shelf = {...drawer, id:"shelf", label:"Shelf", type:"shelf"};
  const bottom = {...drawer, id:"bottom", label:"Bottom drawer"};
  let drawerIds = [drawer.id, bottom.id];
  let concurrentReorder = false;
  let updates = 0;
  const contents = [];
  await page.route("http://magpie.test/**", async route => {
    const url = new URL(route.request().url());
    const name = path.basename(url.pathname);
    if (name === "mobile") return route.fulfill({path: path.join(staticDir, "mobile.html")});
    if (name === "cabinet") return route.fulfill({path: path.join(staticDir, "index.html")});
    if (name === "layout") return route.fulfill({json: {bins: []}});
    if (name === "storage" || /\.(js|css)$/.test(name)) {
      const filename = name === "storage" ? "storage.html" : name;
      return route.fulfill({path: path.join(staticDir, filename)});
    }
    if (url.pathname === "/inventory/catalog") return route.fulfill({json:{items:contents, total:contents.length}});
    if (url.pathname === "/locations") return route.fulfill({json: {roots: [root.id], locations: [root, drawer, shelf]}});
    if (url.pathname === "/locations/drawer/update") {
      updates++;
      if (updates === 1) return route.fulfill({status: 409, json: {detail: "Name already in use"}});
      drawer.label = route.request().postDataJSON().label;
    }
    if (url.pathname === "/locations/drawer/items") {
      const item = route.request().postDataJSON();
      assert.equal(item.quantity, 3);
      assert.equal(item.create_only, true);
      contents.push({item_id: 11 + contents.length, bin_id: "drawer", name: item.name, quantity: item.quantity, unit: "each"});
      drawer.item_count = contents.length;
      return route.fulfill({json: {ok: true, item_id: 11, location_id: "drawer"}});
    }
    if (url.pathname === "/locations/drawer/contents") return route.fulfill({json: {items: contents, total: contents.length}});
    if (url.pathname === "/locations/workshop/drawer-order") {
      assert.deepEqual(route.request().postDataJSON().previous_ids, drawerIds);
      drawerIds = route.request().postDataJSON().drawer_ids;
      if (concurrentReorder) {
        concurrentReorder = false;
        return route.fulfill({status:409, json:{detail:"The drawers changed."}});
      }
      return route.fulfill({json:{drawer_ids:drawerIds}});
    }
    if (url.pathname === "/locations/workshop/tree") return route.fulfill({json: {...root, drawer_ids:drawerIds, children: [...drawerIds.map(id=>id===drawer.id?drawer:bottom), shelf]}});
    if (url.pathname === "/locations/drawer") return route.fulfill({json: {location: drawer, path: [root, drawer], children: [], contents}});
    return route.fulfill({json: {}});
  });

  await page.goto("http://magpie.test/cabinet");
  const nav = page.locator(width <= 680 ? ".product-bottom-nav" : ".product-header nav");
  const current = nav.locator('[aria-current="page"]');
  await current.waitFor();
  assert.equal(await current.getAttribute("data-product-view"), "places");
  assert(await current.getByText("Places", {exact:true}).isVisible());
  assert(await current.locator("svg[aria-hidden=true]").isVisible(), "Navigation pairs icons with labels");
  if (width > 1200) {
    await page.getByRole("button", {name:"Find an item", exact:true}).click();
    assert.equal(await page.locator("#command").inputValue(), "Where is ");
    await page.locator("#command").fill("");
  }
  const mapOptions = page.getByLabel("Map options", {exact:true});
  await mapOptions.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  assert(await page.getByRole("checkbox", {name:"Memorable bin names"}).isVisible());
  await page.keyboard.press("Escape");
  for (const colorScheme of ["dark", "light"]) {
    await page.emulateMedia({colorScheme});
    const visibleFocus = await mapOptions.evaluate(node => {
      const style = getComputedStyle(node);
      return node.matches(":focus-visible") && style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 2;
    });
    assert(visibleFocus, `Map options retains a visible keyboard focus indicator in ${colorScheme} appearance`);
  }
  assert(!await page.getByRole("checkbox", {name:"Memorable bin names"}).isVisible());
  const drawerRow = page.locator("#grid [data-bin-id=drawer]");
  const shelfRow = page.locator("#grid [data-bin-id=shelf]");
  await drawerRow.waitFor();
  const drawerBox = await drawerRow.boundingBox();
  const shelfBox = await shelfRow.boundingBox();
  assert(shelfBox.y >= drawerBox.y + drawerBox.height - 1, "Unmapped places form a vertical list");
  await drawerRow.click();
  assert.equal(await drawerRow.getAttribute("aria-pressed"), "true");
  const add = page.locator("#binDetail").getByRole("button", {name:"Add item"});
  await add.waitFor();
  await mapOptions.click();
  await page.getByRole("button", {name:"Arrange drawers",exact:true}).click({timeout:1800});
  const arrange = page.getByRole("dialog", {name:"Arrange drawers"});
  await arrange.getByRole("button",{name:"Move Bottom drawer up"}).press("Enter");
  await arrange.getByRole("button",{name:"Save order"}).click();
  await page.waitForFunction(()=>document.querySelector("#grid [data-bin-id]")?.dataset.binId === "bottom");
  assert.equal(await page.locator("#grid [aria-pressed=true]").first().getAttribute("data-bin-id"), "drawer");
  await mapOptions.click();
  await page.getByRole("button",{name:"Arrange drawers",exact:true}).click();
  concurrentReorder = true;
  await arrange.getByRole("button",{name:"Move Drawer up",exact:true}).click();
  await arrange.getByRole("button",{name:"Save order"}).click();
  await arrange.getByRole("alert").getByText("The drawers changed. The current order is shown.").waitFor();
  assert(await arrange.getByRole("button",{name:"Move Drawer up",exact:true}).isDisabled());
  assert(await arrange.getByRole("button",{name:"Save order"}).isDisabled());
  await arrange.getByRole("button",{name:"Cancel"}).click();
  const heading = page.locator("#selectionPanel").getByRole("heading", {name:"Drawer", exact:true});
  const h = await heading.boundingBox(), a = await add.boundingBox();
  assert(a.y < h.y + h.height && h.y < a.y + a.height, "Add item stays alongside the selected drawer name");
  if (width > 1200) assert(h.x > drawerBox.x + drawerBox.width, "Desktop selection opens beside a drawer list");
  if (width <= 680) {
    const dock = await nav.boundingBox();
    assert(dock.x >= 8 && dock.y + dock.height <= 836, "Mobile navigation is inset from screen edges");
  }
  const options = page.locator("#binDetail").getByText("Location options", {exact:true});
  await options.click();
  assert(await page.getByRole("button", {name:"Print Label", exact:true}).isVisible());
  await options.click();
  assert(!await page.getByRole("button", {name:"Print Label", exact:true}).isVisible());
  await page.locator("#binDetail").getByRole("button", {name: "Add item"}).click();
  const mapForm = page.getByRole("dialog", {name: "Add item"});
  assert((await mapForm.innerText()).includes("Workshop › Drawer"));
  await page.emulateMedia({colorScheme:"dark"});
  assert.equal(await mapForm.evaluate(dialog => getComputedStyle(dialog).colorScheme), "dark");
  await page.emulateMedia({colorScheme:"light"});
  await mapForm.getByLabel("Item name").fill("Spare nozzle");
  await mapForm.getByLabel("Quantity").fill("3");
  await mapForm.getByRole("button", {name: "Add item"}).click();
  await page.locator("#binDetail").getByText("Spare nozzle", {exact: true}).waitFor();
  assert((await drawerRow.innerText()).includes("1 item"), "Drawer count refreshes after adding an item");
  const managerRequest = page.waitForRequest(request =>
    request.resourceType() === "document" && new URL(request.url()).pathname === "/storage");
  await page.getByRole("button", {name: "Manage places", exact: true}).click();
  const managerUrl = new URL((await managerRequest).url());
  assert.equal(managerUrl.searchParams.get("view"), "places");
  assert.equal(managerUrl.searchParams.get("create"), null, "Manage places should open the browser");
  const manager = width <= 680 ? page : page.frameLocator('iframe[title="Manage places"]');
  await manager.locator('[data-location="drawer"]').waitFor();
  assert.equal(await manager.locator("dialog:modal").count(), 0);
  await page.goto("http://magpie.test/storage?view=places");
  if (width <= 680) {
    const row = page.locator('[data-location="drawer"]');
    await row.waitFor();
    assert((await row.boundingBox()).y < 780, "First place should be above the bottom navigation");
    await page.getByRole("button", {name: "Browse Workshop"}).click();
    assert(await row.isVisible(), "Browsing a space should show its hierarchy");
    await page.getByRole("button", {name: "Open Workshop details"}).click();
    await page.locator("#mobileBackToStorage").click();
  }
  await page.locator('[data-location="drawer"]').click();
  await page.locator("#detailEditPlace").waitFor();
  if (width <= 680) await page.locator("#mobileBackToStorage").click();
  await page.locator("#organizePlaces").click();
  const edit = page.getByRole("button", {name: "Edit Drawer", exact: true});
  await edit.click();
  const dialog = page.getByRole("dialog", {name: "Edit place"});
  await dialog.waitFor({timeout: 2000});
  assert(await dialog.getByText("Workshop", {exact: false}).count());
  await dialog.getByLabel("Name", {exact: true}).fill("Canceled");
  await dialog.getByRole("button", {name: "Cancel"}).click();
  assert.equal(updates, 0);
  await edit.click();
  assert.equal(await dialog.getByLabel("Name", {exact: true}).inputValue(), "Drawer");
  await dialog.getByLabel("Name", {exact: true}).fill("Bolts");
  await dialog.getByRole("button", {name: "Save changes"}).click();
  await dialog.getByText("Name already in use").waitFor();
  assert.equal(await dialog.getByLabel("Name", {exact: true}).inputValue(), "Bolts");
  await dialog.getByRole("button", {name: "Save changes"}).click();
  await page.locator(".location-overview h3").getByText("Bolts", {exact: true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("location"), "drawer");
  assert.equal(updates, 2);
  await page.getByRole("button", {name: "Add item", exact: true}).click({timeout: 2000});
  const addItem = page.getByRole("dialog", {name: "Add item"});
  assert((await addItem.innerText()).includes("Workshop"));
  await addItem.getByLabel("Item name").fill("Knurled nut");
  await addItem.getByLabel("Quantity").fill("3");
  await addItem.getByRole("button", {name: "Add item", exact: true}).click();
  await page.locator("#locationContents").getByText("Knurled nut", {exact: true}).waitFor();
  if (width <= 680) {
    await page.goto("http://magpie.test/storage?view=inventory");
    await page.emulateMedia({colorScheme:"dark"});
    const placeholderUsesSecondaryText = await page.locator("#inventorySearch").evaluate(input => {
      const hint = getComputedStyle(input, "::placeholder");
      return hint.color === getComputedStyle(document.querySelector(".product-status")).color && hint.opacity === "1";
    });
    assert(placeholderUsesSecondaryText, "The search hint should use the secondary text color in dark appearance");
    const select = page.getByRole("button", {name:"Select", exact:true});
    const selectItem = page.getByRole("checkbox", {name:"Select Spare nozzle", exact:true});
    assert(!await selectItem.isVisible());
    await select.click();
    await selectItem.check();
    await page.getByRole("button", {name:"Move selected", exact:true}).waitFor();
    await page.getByRole("button", {name:"Done", exact:true}).click();
    assert(!await selectItem.isVisible());
    assert(!await page.getByRole("button", {name:"Move selected", exact:true}).isVisible());
    const filters = page.getByRole("button", {name:"Filters", exact:true});
    assert(!await page.getByRole("combobox", {name:"Sort inventory"}).isVisible());
    await filters.click();
    await page.getByRole("combobox", {name:"Sort inventory"}).selectOption("quantity");
    await page.getByRole("button", {name:"Filters (1)", exact:true}).click();
    assert(!await page.getByRole("combobox", {name:"Sort inventory"}).isVisible());
    await page.goto("http://magpie.test/mobile");
    assert((await page.locator(".composer").boundingBox()).height <= 80, "Empty mobile composer fits a single row");
    const tools = page.getByText("Tools", {exact:true});
    await tools.click();
    assert(await page.getByRole("button", {name:"Scan", exact:true}).isVisible());
    await tools.click();
    assert(!await page.getByRole("button", {name:"Scan", exact:true}).isVisible());
    assert(await page.getByRole("button", {name:"Send", exact:true}).isVisible());
  }
  await page.close();
}

async function checkHeaderBounds(page) {
  const report = await page.evaluate(() => {
    const header = document.querySelector(".product-header");
    if (!header.querySelector(".magpie-workspace-control")) {
      const controls = document.createElement("div");
      controls.className = "magpie-workspace-control";
      controls.innerHTML = '<select class="magpie-workspace-select" aria-label="Workspace"><option>Workshop inventory</option></select><button class="magpie-workspace-add">+</button>';
      const signout = document.createElement("button");
      signout.className = "magpie-auth-signout with-workspace";
      signout.textContent = "Sign out";
      header.append(controls, signout);
    }
    const nodes = [...header.querySelectorAll(".product-mark,h1,.product-nav a,#cabinetConnection,#checkConnection,#retryLoadBtn,#status,.magpie-workspace-select,.magpie-workspace-add,.magpie-auth-signout")].filter(node=>node.getClientRects().length);
    const bounds = nodes.map(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return {name:node.id || node.className || node.tagName, box:node.matches("#cabinetConnection,h1") ? range.getBoundingClientRect() : node.getBoundingClientRect()};
    });
    return bounds.flatMap(({name,box},i) => {
      const outside = box.right > innerWidth+1 || box.left < -1 ? [name+" exceeds viewport"] : [];
      return outside.concat(bounds.slice(i+1).filter(other =>
        Math.min(box.right,other.box.right)-Math.max(box.left,other.box.left)>1 &&
        Math.min(box.bottom,other.box.bottom)-Math.max(box.top,other.box.top)>1
      ).map(other => name+" overlaps "+other.name));
    });
  });
  assert.deepEqual(report,[], "Brand, workspace controls, notices and actions must remain distinct");
}

async function checkCabinetStatus(browser, width) {
  const page = await browser.newPage({viewport:{width, height:844}});
  let reachable = false, onlineLights = false, mode = "workspace", bindsLight = true, lightResult = {};
  let reads = 0, commands = 0;
  await page.route("http://magpie.test/**", async route => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === "/cabinet") return route.fulfill({path:path.join(staticDir,"index.html")});
    if (/\.(js|css)$/.test(pathname)) return route.fulfill({path:path.join(staticDir,path.basename(pathname))});
    if (pathname.startsWith("/auth/") || pathname === "/client/bootstrap") return route.fulfill({json:{}});
    if (!reachable && (width <= 680 || pathname === "/health")) {
      if (width > 680) return route.fulfill({status:503,contentType:"text/html",body:"<h1>Gateway unavailable</h1>"});
      return route.abort("connectionrefused");
    }
    if (pathname === "/health") return route.fulfill({json:{
      backend:mode === "local" ? "wled" : "none", runtime:{hardware_owner:mode === "local"},
      edge:{enabled:mode === "workspace", mode}
    }});
    const root = {id:"cab",type:"cabinet",label:"Printer"};
    const drawer = {id:"lower",parent_id:root.id,type:"drawer",label:"Drawer",light_target:"cab-pi",light_indexes:bindsLight ? [0] : []};
    if (pathname === "/layout") return route.fulfill({json:{bins:[]}});
    if (pathname === "/locations") return route.fulfill({json:{roots:[root.id],locations:[root,drawer]}});
    if (pathname === "/locations/cab/tree") return route.fulfill({json:{...root,children:[drawer]}});
    if (pathname === "/workspace/devices") {
      reads++;
      return route.fulfill({json:{devices:[
        {device_id:"voice-pi", enrolled:true,connection_state:"offline"},
        {device_id:"cab-pi", enrolled:true,connection_state:onlineLights?"connected":"offline",service_readiness:{lights:{granted:true,reported:true,ready:onlineLights}}}
      ]}});
    }
    if (pathname.endsWith("/light")) { commands++; return route.fulfill({json:lightResult}); }
    if (pathname === "/locations/lower/contents") return route.fulfill({json:{items:[],total:0}});
    return route.fulfill({json:{}});
  });
  await page.goto("http://magpie.test/cabinet");
  const notice = page.locator("#cabinetConnection");
  await notice.filter({hasText:/^Magpie service unreachable$/}).waitFor({timeout:2200});
  await page.evaluate(()=>api("/build").catch(()=>{}));
  assert.equal(await notice.innerText(),"Magpie service unreachable","Background requests cannot clear startup failures");
  assert(!(await page.locator("#status").innerText()).includes("<h1>"));
  await checkHeaderBounds(page);
  reachable = true;
  await page.getByRole("button",{name:"Retry loading"}).click();
  await notice.filter({hasText:/^Cabinet lights unavailable$/}).waitFor();
  {
    await page.evaluate(()=>setStatus("Drawer order saved"));
    await checkHeaderBounds(page);
  }
  if (width <= 680) assert((await page.locator("#checkConnection").boundingBox()).height >= 44);
  assert.equal(commands,0,"Checking status must not activate the hardware");
  onlineLights = true;
  if (width <= 680) {
    lightResult = {lit:false,lit_location:"lower"};
    await page.locator("#grid .drawer-row").click();
    await page.getByRole("button",{name:"Check connection"}).click({timeout:1800});
  }
  else {
    lightResult = {lit:true,lit_location:"lower"};
    await page.locator("#grid .drawer-row").click();
  }
  await page.waitForFunction(()=>!document.getElementById("cabinetConnection").textContent,null,{timeout:2500});
  assert(!(await page.locator("#status").innerText()).includes("Connected"));
  assert.equal(reads,2);
  bindsLight = false;
  onlineLights = false;
  await page.reload();
  await page.locator("#grid .drawer-row").waitFor();
  assert.equal(reads,2,"No device lookup for an unconfigured cabinet");
  assert.equal(await notice.innerText(),"");
  mode = "local"; bindsLight = true;
  await page.reload();
  const select = page.locator("#grid .drawer-row");
  await select.waitFor();
  lightResult = {lit:false, lit_location:"lower"};
  await select.click();
  await notice.filter({hasText:/^Cabinet lights unavailable$/}).waitFor();
  lightResult = {lit:true, lit_location:"lower"};
  await select.click();
  await page.waitForFunction(()=>!document.getElementById("cabinetConnection").textContent,null,{timeout:2500});
  await page.close();
}

(async () => {
  const browser = await chromium.launch({channel: process.env.CHROME_CHANNEL || undefined});
  try {
    for (const width of [320, 681, 768, 1024, 1224]) await checkCabinetStatus(browser, width);
    for (const width of [390, 1366]) {
      await checkCabinetStatus(browser, width);
      await checkPlaces(browser, width);
    }
    console.log("PASS: phone and desktop navigation, map options, drawer entry and editing, system appearance, mobile filters and chat tools");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
