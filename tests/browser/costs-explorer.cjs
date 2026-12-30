"use strict";
// Offline headless Chromium E2E test for site/costs.html:
// - Zero external requests / zero WebSockets / zero non-GET requests
// - KPI tiles, #pass-select, .pass-row click + focus retention + #pass-status announcement
// - 'Changes Pass N' base link focus routing to #pass-detail region
// - #drone-slider & #drone-chart SVG click + pointer tooltip
// - #price-search, #price-status, and #price-fresh filtering & clear recovery
// - Valid hash (#pass5_made_tag), unknown hash (#pass5), & malformed hash (#%E0%A4%A) recovery
// - Light & dark themes at 1280x900 and 390x844 with 0 px horizontal overflow
//
// Usage:
//   PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome \
//     node tests/browser/costs-explorer.cjs [_site] [SCREENSHOT_DIR]

const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, mkdir } = require("node:fs/promises");
const { resolve, extname, sep, join } = require("node:path");

const root = resolve(process.argv[2] || "_site");
const shotDir = process.argv[3] ? resolve(process.argv[3]) : null;

const VIEWPORTS = [
  { width: 1280, height: 900, label: "desktop" },
  { width: 390, height: 844, label: "mobile" },
];
const THEMES = ["light", "dark"];

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".txt": "text/plain; charset=utf-8",
};

const badRequests = [];
const requests = [];
const pageErrors = [];
const consoleErrors = [];

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "costs.html";
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      badRequests.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    const body = await readFile(file);
    res.writeHead(200, {
      "content-type": MIME[extname(file)] || "application/octet-stream",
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
    browser = await chromium.launch({ executablePath: process.env.CHROME || chromium.executablePath() });
    const context = await browser.newContext({
      viewport: { width: 1280, height: 900 },
      serviceWorkers: "block",
    });
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.protocol === "blob:" || url.protocol === "data:") return route.continue();
      requests.push([req.method(), url.pathname]);
      if (url.origin !== base || req.method() !== "GET" || url.search || req.postData()) {
        badRequests.push([req.method(), req.url()]);
        return route.abort();
      }
      return route.continue();
    });

    const page = await context.newPage();
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("websocket", (ws) => badRequests.push(["WebSocket", ws.url()]));

    // 1. Initial load: KPIs, pass controls, empty #pass-status, slider, charts, price table, suppliers.
    await page.goto(`${base}/costs.html`, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelectorAll("#pass-chart button.pass-row").length >= 10 &&
      document.querySelectorAll("#price-table tbody tr").length >= 20 &&
      document.querySelectorAll("#drone-chart circle").length >= 4,
    );
    const initial = await page.evaluate(() => ({
      kpiCount: document.querySelectorAll("#kpis .tile").length,
      passOptionCount: document.querySelectorAll("#pass-select option").length,
      passRowCount: document.querySelectorAll("#pass-chart button.pass-row").length,
      selectedPass: document.querySelector("#pass-select").value,
      passStatus: document.querySelector("#pass-status").textContent,
      droneOut: document.querySelector("#drone-out").textContent,
      droneSliderMax: Number(document.querySelector("#drone-slider").max),
      priceRows: document.querySelectorAll("#price-table tbody tr").length,
      depSingle: document.querySelectorAll("#dep-single li").length,
      depNone: document.querySelectorAll("#dep-none li").length,
    }));
    assert.equal(initial.kpiCount, 4);
    assert.equal(initial.passOptionCount, initial.passRowCount);
    assert.ok(initial.passOptionCount >= 10);
    assert.equal(initial.passStatus, "", "#pass-status must start empty on initial load");
    assert.ok(initial.droneSliderMax >= 3);
    assert.ok(initial.priceRows >= 20);
    assert.ok(initial.depSingle >= 1 && initial.depNone >= 1);

    // 2. #pass-select switches pass, updates #pass-detail, #drone-title, hash, and #pass-status.
    const passOptions = await page.evaluate(() =>
      Array.from(document.querySelectorAll("#pass-select option")).map((o) => ({
        value: o.value,
        label: o.textContent,
      })),
    );
    const targetSelect = passOptions.find((o) => o.value !== initial.selectedPass && o.value !== passOptions[0].value);
    assert.ok(targetSelect, "expected a distinct non-baseline pass option");
    await page.locator("#pass-select").selectOption(targetSelect.value);
    assert.equal(await page.evaluate(() => location.hash), `#${targetSelect.value}`);
    assert.ok((await page.locator("#drone-title").textContent()).includes(targetSelect.label));
    const statusAfterSelect = await page.locator("#pass-status").textContent();
    assert.ok(statusAfterSelect.includes(targetSelect.label), `expected #pass-status to mention ${targetSelect.label}, got: ${statusAfterSelect}`);
    assert.match(statusAfterSelect, /\$[\d,]+/);

    // 3. .pass-row click selects a distinct pass, retains focus on rebuilt matching button, updates #pass-status.
    const rowTarget = passOptions.find((o) => o.value !== targetSelect.value && o.value !== passOptions[0].value);
    assert.ok(rowTarget, "expected another distinct non-baseline pass option");
    await page.locator(`#pass-chart button.pass-row[data-pass-id="${rowTarget.value}"]`).click();
    const afterRowClick = await page.evaluate((expectedId) => {
      const active = document.activeElement;
      return {
        selectVal: document.querySelector("#pass-select").value,
        pressedAttr: active?.getAttribute("aria-pressed"),
        focusedPassId: active?.matches("button.pass-row") ? active.dataset.passId : null,
        status: document.querySelector("#pass-status").textContent,
        detailTitle: document.querySelector("#pass-detail-title")?.textContent || "",
      };
    }, rowTarget.value);
    assert.equal(afterRowClick.selectVal, rowTarget.value);
    assert.equal(afterRowClick.focusedPassId, rowTarget.value, ".pass-row click must retain focus on rebuilt matching row");
    assert.equal(afterRowClick.pressedAttr, "true");
    assert.ok(afterRowClick.status.includes(rowTarget.label));
    assert.ok(afterRowClick.detailTitle.length > 0);

    // 3b. Clicking 'Changes Pass N' base link inside #pass-detail switches pass and focuses #pass-detail region.
    const beforeBaseLinkPass = await page.locator("#pass-select").inputValue();
    await page.locator("#pass-detail a").first().click();
    const afterBaseLink = await page.evaluate(() => ({
      selectedPass: document.querySelector("#pass-select")?.value || "",
      focusedDetail: document.activeElement === document.querySelector("#pass-detail"),
      role: document.querySelector("#pass-detail")?.getAttribute("role"),
      labelledBy: document.querySelector("#pass-detail")?.getAttribute("aria-labelledby"),
    }));
    assert.ok(afterBaseLink.selectedPass.length > 0, "base link click must select a valid pass");
    assert.notEqual(
      afterBaseLink.selectedPass,
      beforeBaseLinkPass,
      `clicking 'Changes Pass N' must switch #pass-select away from ${beforeBaseLinkPass}`,
    );
    assert.deepEqual(
      { focusedDetail: afterBaseLink.focusedDetail, role: afterBaseLink.role, labelledBy: afterBaseLink.labelledBy },
      { focusedDetail: true, role: "region", labelledBy: "pass-detail-title" },
    );

    // 4. Hovering #drone-chart opens tooltip; moving #drone-slider hides it (renderDrones tip.hide)
    //    and updates #drone-out, #drone-kpis, and #pass-detail.
    const hitRect = page.locator("#drone-chart rect").last();
    await hitRect.scrollIntoViewIfNeeded();
    const box = await hitRect.boundingBox();
    assert.ok(box && box.width > 100 && box.height > 50, "expected interactive #drone-chart hit rect");
    await page.mouse.move(box.x + 4, box.y + box.height / 2);
    assert.equal(
      await page.evaluate(() => document.querySelector("#floating-tooltip")?.hidden),
      false,
      "hovering #drone-chart before slider input must open tooltip",
    );
    const beforeDroneOut = await page.locator("#drone-out").textContent();
    const beforePassDetail = await page.locator("#pass-detail").textContent();
    await page.evaluate(() => {
      const slider = document.querySelector("#drone-slider");
      slider.value = slider.max;
      slider.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const maxDroneOut = await page.locator("#drone-out").textContent();
    assert.notEqual(maxDroneOut, beforeDroneOut, "moving #drone-slider to max must update #drone-out");
    assert.ok((await page.locator("#drone-kpis").textContent()).includes(maxDroneOut));
    assert.notEqual(
      await page.locator("#pass-detail").textContent(),
      beforePassDetail,
      "moving #drone-slider must re-render #pass-detail for the selected drone count",
    );
    assert.equal(
      await page.evaluate(() => document.querySelector("#floating-tooltip")?.hidden),
      true,
      "moving #drone-slider must hide an open #drone-chart tooltip via renderDrones()",
    );

    // 5. #drone-chart pointermove shows role="tooltip", pointerleave hides it, and click selects count without orphaning the tooltip.
    await hitRect.scrollIntoViewIfNeeded();
    const boxStep5 = await hitRect.boundingBox();
    assert.ok(boxStep5 && boxStep5.width > 100 && boxStep5.height > 50, "expected refreshed #drone-chart hit rect in step 5");
    await page.mouse.move(1, 1);
    await page.mouse.move(boxStep5.x + 4, boxStep5.y + boxStep5.height / 2);
    const tipVisible = await page.evaluate(() => {
      const tip = document.querySelector("#floating-tooltip");
      return { hidden: tip?.hidden, role: tip?.getAttribute("role"), text: tip?.textContent || "" };
    });
    assert.equal(tipVisible.hidden, false, "hovering #drone-chart must show tooltip");
    assert.equal(tipVisible.role, "tooltip");
    assert.match(tipVisible.text, /drone/);
    await page.mouse.move(1, 1);
    assert.equal(await page.evaluate(() => document.querySelector("#floating-tooltip").hidden), true, "leaving #drone-chart must hide tooltip");
    await page.mouse.move(boxStep5.x + 4, boxStep5.y + boxStep5.height / 2);
    assert.equal(await page.evaluate(() => document.querySelector("#floating-tooltip").hidden), false, "re-entering #drone-chart must show tooltip");
    await page.mouse.click(boxStep5.x + 4, boxStep5.y + boxStep5.height / 2);
    const afterChartClickOut = await page.locator("#drone-out").textContent();
    assert.equal(afterChartClickOut, "1", "clicking left side of #drone-chart must select 1 drone");
    assert.equal(await page.locator("#drone-slider").inputValue(), "0");
    assert.equal(await page.evaluate(() => document.querySelector("#floating-tooltip").hidden), true, "clicking #drone-chart must not orphan tooltip across re-render");

    // 6. #price-search, #price-status, and #price-fresh filters narrow #price-table and recover cleanly.
    await page.locator("#price-status").selectOption("placeholder");
    const placeholderRows = await page.locator("#price-table tbody tr").count();
    assert.ok(placeholderRows > 0 && placeholderRows < initial.priceRows, `expected filtered placeholder rows, got ${placeholderRows}/${initial.priceRows}`);
    await page.locator("#price-status").selectOption("");
    assert.equal(await page.locator("#price-table tbody tr").count(), initial.priceRows);

    await page.locator("#price-fresh").selectOption("fresh");
    const freshRows = await page.locator("#price-table tbody tr").count();
    assert.ok(freshRows > 0 && freshRows < initial.priceRows, `expected filtered fresh rows, got ${freshRows}/${initial.priceRows}`);
    await page.locator("#price-search").fill("motor");
    const freshMotorRows = await page.locator("#price-table tbody tr").count();
    assert.ok(
      freshMotorRows > 0 && freshMotorRows < freshRows,
      `expected fresh+"motor" rows in (0, ${freshRows}), got ${freshMotorRows}`,
    );
    await page.locator("#price-search").fill("zzz-no-matching-part-999");
    assert.equal(await page.locator("#price-table tbody tr").count(), 0);
    await page.locator("#price-search").fill("");
    await page.locator("#price-fresh").selectOption("");
    assert.equal(await page.locator("#price-table tbody tr").count(), initial.priceRows);

    // 7. Cold-load valid hash (#pass5_made_tag), unknown short hash (#pass5), & malformed hash (#%E0%A4%A) recovery,
    //    plus same-document hashchange with valid and malformed hashes.
    await page.goto("about:blank");
    await page.goto(`${base}/costs.html#pass5_made_tag`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => document.querySelector("#pass-select")?.value === "pass5_made_tag");
    assert.equal(await page.locator("#pass-select").inputValue(), "pass5_made_tag");

    await page.goto("about:blank");
    await page.goto(`${base}/costs.html#pass5`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => Boolean(document.querySelector("#pass-select")?.value));
    const fallbackAfterShortHash = await page.locator("#pass-select").inputValue();
    assert.equal(fallbackAfterShortHash, initial.selectedPass, "unknown hash on cold load must fall back to default pass");

    await page.goto("about:blank");
    await page.goto(`${base}/costs.html#%E0%A4%A`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => Boolean(document.querySelector("#pass-select")?.value));
    const fallbackAfterMalformedHash = await page.locator("#pass-select").inputValue();
    assert.equal(fallbackAfterMalformedHash, initial.selectedPass, "malformed percent-encoded hash on cold load must fall back to default pass");

    // Same-document hashchange with bounded timeout + distinct-hash guard:
    // start on #pass5_made_tag, fire real hashchange to malformed #%E0%A4%A (must not throw or corrupt selection),
    // then fire real hashchange to another valid pass.
    const setHashAndWait = async (targetHash) => {
      const curHash = await page.evaluate(() => location.hash);
      assert.notEqual(curHash, targetHash, `expected location.hash (${curHash}) to differ from ${targetHash}`);
      await page.evaluate((nextHash) => new Promise((resolveDone, rejectDone) => {
        const timer = setTimeout(() => rejectDone(new Error(`hashchange timeout waiting for ${nextHash}`)), 5000);
        window.addEventListener("hashchange", () => {
          clearTimeout(timer);
          resolveDone();
        }, { once: true });
        location.hash = nextHash;
      }), targetHash);
    };
    await setHashAndWait("#pass5_made_tag");
    await page.waitForFunction(() => document.querySelector("#pass-select")?.value === "pass5_made_tag");
    await setHashAndWait("#%E0%A4%A");
    assert.equal(
      await page.locator("#pass-select").inputValue(),
      "pass5_made_tag",
      "same-document malformed hashchange must keep current valid pass without throwing",
    );
    const altPassId = passOptions.find((o) => o.value !== "pass5_made_tag")?.value;
    assert.ok(altPassId, "expected another valid pass for same-document hashchange recovery");
    await setHashAndWait(`#${altPassId}`);
    await page.waitForFunction((nextId) => document.querySelector("#pass-select")?.value === nextId, altPassId);

    // 8. Light & dark themes at 1280x900 and 390x844 -> 0 px horizontal overflow + accessible regions.
    const layoutChecks = [];
    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      for (const theme of THEMES) {
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
        const metrics = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
          overflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
        }));
        assert.equal(
          metrics.overflowPx,
          0,
          `Horizontal overflow (${metrics.overflowPx}px) on costs.html at ${vp.width}x${vp.height} (${theme})`,
        );
        layoutChecks.push({ viewport: `${vp.width}x${vp.height}`, theme, overflowPx: metrics.overflowPx });
        if (shotDir && vp.label === "desktop") {
          await page.screenshot({ path: join(shotDir, `costs-${theme}.png`), fullPage: true });
        }
      }
    }

    assert.deepEqual(badRequests, [], `Unexpected network requests: ${JSON.stringify(badRequests)}`);
    assert.deepEqual(pageErrors, [], `Page errors: ${JSON.stringify(pageErrors)}`);
    assert.deepEqual(consoleErrors, [], `Console errors: ${JSON.stringify(consoleErrors)}`);

    console.log(JSON.stringify({
      browser: browser.version(),
      page: "costs.html",
      passCount: initial.passOptionCount,
      priceRows: initial.priceRows,
      placeholderRows,
      freshRows,
      hashRecoveryVerified: {
        validHash: "pass5_made_tag",
        unknownShortHashFallback: fallbackAfterShortHash,
        malformedHashFallback: fallbackAfterMalformedHash,
      },
      layoutChecks,
      observedRequests: requests.length,
      badRequests,
      pageErrors,
      consoleErrors,
    }, null, 2));
  } finally {
    if (browser) await browser.close();
    server.closeAllConnections();
    await new Promise((done) => server.close(done));
  }
})().catch((err) => {
  console.error(err);
  if (pageErrors.length) console.error("pageErrors:", JSON.stringify(pageErrors));
  if (consoleErrors.length) console.error("consoleErrors:", JSON.stringify(consoleErrors));
  if (badRequests.length) console.error("badRequests:", JSON.stringify(badRequests));
  process.exitCode = 1;
});
