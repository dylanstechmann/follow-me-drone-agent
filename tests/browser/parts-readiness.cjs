// Offline headless Chromium regression for parts.html: Three.js bed outline & live
// overhang shading, OpenSCAD-WASM slider re-render, readiness badges, Blender
// turntable preview, and local-only Record a Print form accessibility/validation.
//
// Usage:
//   PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome \
//     node tests/browser/parts-readiness.cjs [_site] [SCREENSHOT_DIR]
const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, mkdir } = require("node:fs/promises");
const { resolve, extname, sep, join } = require("node:path");

const root = resolve(process.argv[2] || "_site");
const shotDir = process.argv[3] ? resolve(process.argv[3]) : null;

const types = {
  ".html": "text/html",
  ".js": "application/javascript",
  ".mjs": "application/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".wasm": "application/wasm",
  ".stl": "model/stl",
  ".glb": "model/gltf-binary",
  ".scad": "text/plain",
  ".txt": "text/plain",
};

const bad = [];
const pageErrors = [];
const consoleErrors = [];
const requests = [];

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "parts.html";
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      bad.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    const body = await readFile(file);
    res.writeHead(200, {
      "content-type": types[extname(file)] || "application/octet-stream",
      "cache-control": "no-store",
    });
    res.end(body);
  } catch {
    res.writeHead(404);
    res.end();
  }
});

(async () => {
  if (shotDir) await mkdir(shotDir, { recursive: true });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const base = `http://127.0.0.1:${server.address().port}`;
  let browser;
  try {
    browser = await chromium.launch({
      executablePath: process.env.CHROME || chromium.executablePath(),
      args: [
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-webgl",
        "--ignore-gpu-blocklist",
      ],
    });
    const context = await browser.newContext({
      viewport: { width: 1280, height: 900 },
      serviceWorkers: "block",
      acceptDownloads: true,
    });
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.protocol === "blob:" || url.protocol === "data:") return route.continue();
      requests.push([req.method(), url.pathname]);
      if (url.origin !== base || req.method() !== "GET" || url.search || req.postData()) {
        bad.push([req.method(), req.url()]);
        return route.abort();
      }
      return route.continue();
    });

    const page = await context.newPage();
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    // 1. Load tag_enclosure default view
    await page.goto(`${base}/parts.html#tag_enclosure`, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.getElementById("render-status")?.textContent?.includes("Default settings") &&
      document.getElementById("geometry-live-status")?.textContent?.includes("17.1 mm")
    );
    await page.waitForFunction(() => {
      const canvas = document.querySelector("#viewer canvas");
      return Boolean(canvas && canvas.width > 100 && canvas.height > 100);
    });

    const tagCheck = await page.evaluate(() => {
      const card = document.getElementById("part-card").textContent;
      const badge = document.querySelector(".readiness-badge")?.textContent || "";
      const tabs = [...document.querySelectorAll("#part-tabs button")].map((b) => b.textContent.trim());
      const glbHidden = document.getElementById("download-glb").hidden;
      const printerAriaBefore = document.getElementById("rec-printer").getAttribute("aria-invalid");
      return { card, badge, tabs, glbHidden, printerAriaBefore };
    });
    assert.equal(tagCheck.tabs.length, 4);
    assert.ok(tagCheck.tabs.every((t) => t.includes("R2")), `expected R2 badges on all tabs: ${tagCheck.tabs}`);
    assert.ok(tagCheck.badge.includes("R2 · Slicer estimate"), tagCheck.badge);
    assert.ok(tagCheck.card.includes("13.33 g PLA"), "missing PrusaSlicer R2 estimate");
    assert.ok(tagCheck.card.includes("25 g of PLA"), "missing kept catalog estimate");
    assert.ok(tagCheck.card.includes("Catalog vs slicer discrepancy"), "missing discrepancy callout");
    assert.equal(tagCheck.glbHidden, false, "GLB download should be visible when built with --render-previews");
    assert.equal(tagCheck.printerAriaBefore, "false", "aria-invalid must start false before user interaction");

    if (shotDir) {
      await page.screenshot({ path: join(shotDir, "parts-tag-enclosure-top.png") });
    }

    // 2. Move slider usb_w (9.5 -> 12.0) and confirm live OpenSCAD-WASM re-render updates overhangs
    await page.evaluate(() => {
      const input = document.getElementById("param-usb_w");
      input.value = "12";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.waitForFunction(
      () => document.getElementById("render-status")?.textContent?.includes("Rendered in your browser in"),
      { timeout: 15000 },
    );
    const liveAfterSlider = await page.evaluate(() => ({
      renderStatus: document.getElementById("render-status").textContent,
      geomStatus: document.getElementById("geometry-live-status").textContent,
    }));
    assert.ok(liveAfterSlider.geomStatus.includes("21.6 mm"), `expected updated 21.6 mm² overhang, got ${liveAfterSlider.geomStatus}`);

    // 3. Scroll down to verify Blender turntable image loaded cleanly
    await page.locator("#turntable-section").scrollIntoViewIfNeeded();
    await page.waitForFunction(() => {
      const img = document.getElementById("turntable-img");
      return img && img.complete && img.naturalWidth === 640 && img.naturalHeight === 480;
    });

    // 4. Test Record a Print form validation (post-interaction aria-invalid + focus routing)
    await page.locator("#record-submit").scrollIntoViewIfNeeded();
    await page.click("#record-submit");
    const invalidState = await page.evaluate(() => ({
      activeId: document.activeElement?.id,
      printerAria: document.getElementById("rec-printer").getAttribute("aria-invalid"),
      printerDescribedBy: document.getElementById("rec-printer").getAttribute("aria-describedby") || "",
      status: document.getElementById("record-status").textContent,
    }));
    assert.equal(invalidState.activeId, "rec-printer");
    assert.equal(invalidState.printerAria, "true");
    assert.ok(invalidState.printerDescribedBy.includes("rec-printer-error"));

    // 5. Fill valid R3 measurement values and submit -> triggers local Blob download with zero uploads
    await page.fill("#rec-printer", "Prusa MK4 (FAU lab)");
    await page.fill("#rec-grams", "13.5");
    await page.fill("#rec-minutes", "81");
    const [dl] = await Promise.all([
      page.waitForEvent("download"),
      page.click("#record-submit"),
    ]);
    assert.equal(dl.suggestedFilename(), "tag_enclosure.json");
    const previewJson = JSON.parse(await page.locator("#record-preview").textContent());
    assert.equal(previewJson.schema, "follow-me-drone-agent/print-measurement/1");
    assert.equal(previewJson.part_id, "tag_enclosure");
    assert.equal(previewJson.printed.measured_grams, 13.5);
    assert.equal(previewJson.printed.parameter_overrides.usb_w, 12);
    assert.equal("level" in previewJson, false);
    assert.equal("released" in previewJson, false);

    // Verify hidden conditional fields truly have display: none (not overridden by .field flex)
    const otherHiddenDisplay = await page.evaluate(() => getComputedStyle(document.getElementById("rec-material-other-wrap")).display);
    assert.equal(otherHiddenDisplay, "none", "hidden material-other wrapper must stay display: none when PLA is selected");

    await page.locator("#record-preview-wrap summary").click();
    const noHorizontalOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
    assert.equal(noHorizontalOverflow, true, "parts.html must not overflow horizontally after opening JSON preview");
    if (shotDir) {
      await page.locator("#turntable-section").scrollIntoViewIfNeeded();
      await page.screenshot({ path: join(shotDir, "parts-blender-turntable.png") });
      await page.locator("#record-print-form").screenshot({ path: join(shotDir, "parts-record-form.png") });
    }

    // 6. Switch to thrust_stand tab and confirm PETG slicer estimate + counterbore overhangs
    await page.locator("#part-tabs button", { hasText: "Thrust-stand jig" }).click();
    await page.waitForFunction(() =>
      document.getElementById("geometry-live-status")?.textContent?.includes("60.1 mm")
    );
    const standCard = await page.locator("#part-card").textContent();
    assert.ok(standCard.includes("36.16 g PETG"), "missing thrust_stand PETG slicer estimate");
    assert.ok(standCard.includes("80 g of PLA"), "missing thrust_stand kept catalog estimate");
    await page.evaluate(() => window.scrollTo(0, 0));
    if (shotDir) {
      await page.screenshot({ path: join(shotDir, "parts-thrust-stand.png") });
    }

    // 7. Verify read-only Synthetic R3 SPC & Lip Trade panel (keeps 4 tabs, zero overflow)
    const spcCheck = await page.evaluate(() => {
      const section = document.getElementById("spc-summary-section");
      const text = section?.textContent || "";
      const regimeRows = document.querySelectorAll("#spc-regimes-body tr").length;
      const lipRows = document.querySelectorAll("#lip-trade-body tr").length;
      const tabCount = document.querySelectorAll("#part-tabs button").length;
      const desktopOverflow = document.documentElement.scrollWidth > document.documentElement.clientWidth;
      return {
        hidden: section?.hidden ?? true,
        text,
        regimeRows,
        lipRows,
        tabCount,
        desktopOverflow,
      };
    });
    assert.equal(spcCheck.hidden, false, "Synthetic R3 SPC summary section should be visible");
    assert.equal(spcCheck.tabCount, 4, "parts page must still have exactly 4 interactive part tabs");
    assert.equal(spcCheck.regimeRows, 4, "expected 4 SPC dry-run regimes");
    assert.equal(spcCheck.lipRows, 15, "expected 15 tag_enclosure lip-trade rows");
    assert.equal(spcCheck.desktopOverflow, false, "parts.html must not overflow horizontally at desktop width");
    assert.ok(spcCheck.text.includes("48"), "missing 48 seeded batches");
    assert.ok(spcCheck.text.includes("720 samples"), "missing 720 samples");
    assert.ok(spcCheck.text.includes("180/180"), "missing 180/180 adversarial rejections");
    assert.ok(spcCheck.text.includes("Unprinted"), "missing explicit unprinted disclaimer");
    assert.ok(spcCheck.text.includes("r5_released=false"), "missing r5_released=false flag");

    if (shotDir) {
      await page.locator("#spc-summary-section").scrollIntoViewIfNeeded();
      await page.locator("#spc-summary-section").screenshot({ path: join(shotDir, "parts-spc-summary.png") });
    }

    // Check mobile viewport (390 px) has no horizontal overflow and keeps sticky corner header aligned.
    await page.setViewportSize({ width: 390, height: 844 });
    const mobileCheck = await page.evaluate(() => {
      const wrap = document.querySelector("#lip-trade-table")?.closest(".spc-table-wrap");
      if (wrap) wrap.scrollLeft = 240;
      const headCell = document.querySelector("#lip-trade-table thead th:first-child");
      const bodyCell = document.querySelector("#lip-trade-table tbody th");
      const headLeft = headCell ? headCell.getBoundingClientRect().left : -1;
      const bodyLeft = bodyCell ? bodyCell.getBoundingClientRect().left : -2;
      return {
        mobileOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
        scrolled: wrap ? wrap.scrollLeft : 0,
        stickyAligned: Math.abs(headLeft - bodyLeft) <= 1,
      };
    });
    assert.equal(mobileCheck.mobileOverflow, false, "parts.html must not overflow horizontally at 390 px mobile width");
    assert.ok(mobileCheck.scrolled > 0, "expected #lip-trade-table wrapper to scroll horizontally at 390 px");
    assert.equal(mobileCheck.stickyAligned, true, "sticky top-left column header must stay aligned with sticky row header");

    // Check dark theme renders cleanly without overflow or script errors.
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.evaluate(() => {
      document.documentElement.dataset.theme = "dark";
    });
    const darkCheck = await page.evaluate(() => {
      const section = document.getElementById("spc-summary-section");
      const bg = getComputedStyle(document.body).backgroundColor;
      return {
        hidden: section?.hidden ?? true,
        overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
        bg,
      };
    });
    assert.equal(darkCheck.hidden, false, "SPC summary section must stay visible in dark theme");
    assert.equal(darkCheck.overflow, false, "parts.html must not overflow in dark theme");
    assert.equal(darkCheck.bg, "rgb(13, 13, 13)", "dark theme body background did not apply");
    if (shotDir) {
      await page.locator("#spc-summary-section").scrollIntoViewIfNeeded();
      await page.locator("#spc-summary-section").screenshot({ path: join(shotDir, "parts-spc-summary-dark.png") });
    }

    assert.deepEqual(bad, [], `blocked unexpected network requests: ${JSON.stringify(bad)}`);
    assert.deepEqual(pageErrors, [], `page errors: ${JSON.stringify(pageErrors)}`);
    assert.deepEqual(consoleErrors, [], `console errors: ${JSON.stringify(consoleErrors)}`);

    console.log(JSON.stringify({
      ok: true,
      requests: requests.length,
      liveAfterSlider,
      downloadFilename: dl.suggestedFilename(),
      screenshots: shotDir ? [
        join(shotDir, "parts-tag-enclosure-top.png"),
        join(shotDir, "parts-blender-turntable.png"),
        join(shotDir, "parts-record-form.png"),
        join(shotDir, "parts-thrust-stand.png"),
      ] : [],
    }, null, 2));
  } finally {
    if (browser) await browser.close();
    server.close();
  }
})();
