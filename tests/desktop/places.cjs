const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");

const staticDir = path.resolve(__dirname, "../../src/searchable_storage_led/static");

async function checkPlaces(browser, width) {
  const page = await browser.newPage({viewport: {width, height: 844}});
  const root = {id: "workshop", label: "Workshop", type: "room", active: true};
  const drawer = {id: "drawer", parent_id: root.id, type: "drawer", label: "Drawer", active: true, accepts_items: true, capacity_class: "small"};
  let updates = 0;
  await page.route("http://magpie.test/**", async route => {
    const url = new URL(route.request().url());
    const name = path.basename(url.pathname);
    if (name === "cabinet") return route.fulfill({path: path.join(staticDir, "index.html")});
    if (name === "layout") return route.fulfill({json: {bins: []}});
    if (name === "storage" || /\.(js|css)$/.test(name)) {
      const filename = name === "storage" ? "storage.html" : name;
      return route.fulfill({path: path.join(staticDir, filename)});
    }
    if (url.pathname === "/locations") return route.fulfill({json: {roots: [root.id], locations: [root, drawer]}});
    if (url.pathname === "/locations/drawer/update") {
      updates++;
      if (updates === 1) return route.fulfill({status: 409, json: {detail: "Name already in use"}});
      drawer.label = route.request().postDataJSON().label;
    }
    if (url.pathname === "/locations/drawer") return route.fulfill({json: {location: drawer, path: [root, drawer]}});
    return route.fulfill({json: {}});
  });

  await page.goto("http://magpie.test/cabinet");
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
  await page.close();
}

(async () => {
  const browser = await chromium.launch({channel: process.env.CHROME_CHANNEL || undefined});
  try {
    for (const width of [390, 1366]) await checkPlaces(browser, width);
    console.log("PASS: browse, edit selected place, cancel, retry failed save and see renamed place on phone and desktop");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
