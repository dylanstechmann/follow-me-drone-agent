"use strict";
// Offline headless Chromium E2E test for audit.html and all 7 site pages:
// - Zero external requests / zero WebSockets / zero non-GET requests
// - Prebuilt Safety Audit, Black-Box Inspect, and Counterfactual Diff views
// - Local file upload: single audit, inspect, diff, gate, 2-file compare
// - Negative fail-closed rejections: lat, uid, time_unix_usec, malformed JSON
// - #forget-audit reset clears local marker and restores clean prebuilt view
// - 0px horizontal overflow across 1280x900, 600x900, 390x844 x light & dark on ALL 7 pages
//
// Usage:
//   NODE_PATH=... node tests/browser/audit-viewer.cjs [_site] [SCREENSHOT_DIR]

const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, mkdir } = require("node:fs/promises");
const { resolve, extname, sep, join } = require("node:path");

const root = resolve(process.argv[2] || "_site");
const shotDir = process.argv[3] ? resolve(process.argv[3]) : null;

const ALL_PAGES = [
  "index.html",
  "replay.html",
  "camera.html",
  "scenario.html",
  "audit.html",
  "costs.html",
  "parts.html",
];

const VIEWPORTS = [
  { width: 1280, height: 900, label: "desktop" },
  { width: 600, height: 900, label: "tablet" },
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
  ".wasm": "application/wasm",
  ".scad": "text/plain; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
};

const badRequests = [];
const allRequests = [];
const auditRequests = [];
const pageErrors = [];
const consoleErrors = [];

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "audit.html";
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      badRequests.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    try {
      const body = await readFile(file);
      res.writeHead(200, {
        "content-type": MIME[extname(file)] || "application/octet-stream",
        "cache-control": "no-store",
      });
      return res.end(body);
    } catch {
      // Optional non-vendored camera.html scripts when built without --vendor.
      if (relative === "assets/vendor/aruco/cv.js" || relative === "assets/vendor/aruco/aruco.js") {
        res.writeHead(200, { "content-type": "application/javascript; charset=utf-8", "cache-control": "no-store" });
        return res.end("// optional non-vendored stub\n");
      }
      res.writeHead(404);
      return res.end();
    }
  } catch {
    res.writeHead(500);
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

    let trackingAuditOnly = true;
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.protocol === "blob:" || url.protocol === "data:") return route.continue();
      allRequests.push([req.method(), url.pathname]);
      if (trackingAuditOnly) auditRequests.push([req.method(), url.pathname]);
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

    const uploadFiles = (files) =>
      page.locator("#audit-file-input").setInputFiles(
        files.map((f) => ({
          name: f.name,
          mimeType: "application/json",
          buffer: Buffer.from(typeof f.body === "string" ? f.body : JSON.stringify(f.body), "utf8"),
        })),
      );

    // 1. Load audit.html -> default prebuilt Safety Audit view
    await page.goto(`${base}/audit.html`, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-safety-audit/1") &&
      document.querySelectorAll("#audit-view svg.audit-svg").length === 2,
    );
    assert.equal(await page.locator("#btn-ex-baseline").getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator("#forget-audit").isHidden(), true);

    // Filter decision table: Clamped -> Passed -> Escalated -> All
    const initialRows = await page.locator("#audit-view tbody tr").count();
    assert.ok(initialRows >= 10, `expected >= 10 rows in baseline example, got ${initialRows}`);
    await page.locator('#audit-view button[data-filter="clamped"]').click();
    const clampedRows = await page.locator("#audit-view tbody tr").count();
    assert.ok(clampedRows > 0 && clampedRows < initialRows, `clamped filter mismatch: ${clampedRows}/${initialRows}`);
    await page.locator('#audit-view button[data-filter="passed"]').click();
    const passedRows = await page.locator("#audit-view tbody tr").count();
    assert.equal(clampedRows + passedRows, initialRows);
    await page.locator('#audit-view button[data-filter="all"]').click();
    assert.equal(await page.locator("#audit-view tbody tr").count(), initialRows);

    // Optional light/dark desktop screenshots of audit.html
    if (shotDir) {
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
      await page.screenshot({ path: join(shotDir, "fmd-w16-audit-light.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
      await page.screenshot({ path: join(shotDir, "fmd-w16-audit-dark.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    }

    // 2. Switch to prebuilt Black-Box Inspect
    await page.locator("#btn-ex-inspect").click();
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-mavlink-inspect/1") &&
      document.querySelector("#audit-view")?.textContent?.includes("SERVO_OUTPUT_RAW") &&
      document.querySelector("#audit-view")?.textContent?.includes("FENCE_ENABLE"),
    );
    assert.equal(await page.locator("#btn-ex-inspect").getAttribute("aria-pressed"), "true");

    // 3. Switch to prebuilt Counterfactual Diff
    await page.locator("#btn-ex-diff").click();
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-safety-audit-diff/1") &&
      document.querySelector("#audit-view")?.textContent?.includes("DIVERGENT") &&
      document.querySelector("#audit-view")?.textContent?.includes("board_voltage_low"),
    );
    assert.equal(await page.locator("#btn-ex-diff").getAttribute("aria-pressed"), "true");

    // Load exact prebuilt JSON fixtures from disk to test local upload paths
    const baselineObj = JSON.parse(await readFile(resolve(root, "data/audit-example-baseline.json"), "utf8"));
    const inspectObj = JSON.parse(await readFile(resolve(root, "data/audit-example-inspect.json"), "utf8"));
    const diffObj = JSON.parse(await readFile(resolve(root, "data/audit-example-diff.json"), "utf8"));

    // 4. Local single audit upload with unique marker
    const marker = "synthetic_local_marker_w16";
    const localAudit = JSON.parse(JSON.stringify(baselineObj));
    localAudit.reason_counts[marker] = 1;
    localAudit.decisions[0].clamped = true;
    localAudit.decisions[0].reasons = [marker];
    localAudit.clamped_decisions += 1;
    localAudit.passed_decisions -= 1;

    await uploadFiles([{ name: "local-audit.json", body: localAudit }]);
    await page.waitForFunction((m) =>
      document.querySelector("#audit-view")?.textContent?.includes(m) &&
      !document.querySelector("#forget-audit").hidden, marker,
    );
    assert.match(await page.locator("#audit-status").textContent(), /Nothing was uploaded/);

    // 5. Local inspect upload
    await uploadFiles([{ name: "local-inspect.json", body: inspectObj }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-mavlink-inspect/1") &&
      document.querySelector("#audit-status")?.textContent?.includes("local-inspect.json"),
    );

    // 6. Local diff upload
    await uploadFiles([{ name: "local-diff.json", body: diffObj }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-safety-audit-diff/1") &&
      document.querySelector("#audit-status")?.textContent?.includes("local-diff.json"),
    );

    // 7. Local gate report upload
    const localGate = {
      schema: "follow-me-blackbox-gate/1",
      synthetic: true,
      flight_ready: false,
      passed: true,
      total_cases: 1,
      passed_cases: 1,
      failed_cases: 0,
      cases: [
        {
          id: "ci_case_alpha",
          passed: true,
          failures: [],
          framing_errors: 0,
          signature_errors: 0,
          unknown_msgid_count: 0,
          total_decisions: 4,
          passed_decisions: 3,
          clamped_decisions: 1,
          escalated_decisions: 0,
          reason_counts: { autopilot_non_guided: 1 },
          baseline_identical: true,
        },
      ],
    };
    await uploadFiles([{ name: "local-gate.json", body: localGate }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-blackbox-gate/1") &&
      document.querySelector("#audit-view")?.textContent?.includes("ALL PASSED") &&
      document.querySelector("#audit-view")?.textContent?.includes("ci_case_alpha"),
    );

    // 8. Local 2-file compare upload
    await uploadFiles([
      { name: "before.json", body: baselineObj },
      { name: "after.json", body: localAudit },
    ]);
    await page.waitForFunction((m) =>
      document.querySelector("#audit-view")?.textContent?.includes("Client-side 2-file compare") &&
      document.querySelector("#audit-view")?.textContent?.includes("follow_me.blackbox diff") &&
      document.querySelector("#audit-view")?.textContent?.includes(m), marker,
    );

    // 9. Negative forbidden geo & privacy keys + malformed JSON rejected fail-closed
    for (const [fname, badBody] of [
      ["bad-lat.json", { ...baselineObj, extra: { lat: 26.37 } }],
      ["bad-uid.json", { ...baselineObj, reason_counts: { uid: 1 } }],
      ["bad-epoch.json", { ...baselineObj, nested: [{ time_unix_usec: 1700000000 }] }],
      ["bad-syntax.json", "{not-json"],
    ]) {
      await uploadFiles([{ name: fname, body: badBody }]);
      await page.waitForFunction(() => document.querySelector("#audit-status").classList.contains("error"));
      const errMsg = await page.locator("#audit-status").textContent();
      assert.match(errMsg, /Rejected local file/);
    }

    // 10. #forget-audit clears local state, hides button, removes local marker, restores clean prebuilt view
    await page.locator("#forget-audit").click();
    await page.waitForFunction((m) =>
      document.querySelector("#forget-audit").hidden === true &&
      document.querySelector("#btn-ex-baseline").getAttribute("aria-pressed") === "true" &&
      !document.body.innerText.includes(m), marker,
    );

    // Verify audit.html made zero vendor requests
    assert.equal(
      auditRequests.some(([, path]) => path.startsWith("/assets/vendor/")),
      false,
      `audit.html must not load vendored libraries: ${JSON.stringify(auditRequests)}`,
    );

    // 11. 0px horizontal overflow check across ALL 7 pages x 3 viewports x 2 themes!
    trackingAuditOnly = false;
    const overflowChecks = [];
    for (const pageName of ALL_PAGES) {
      await page.goto(`${base}/${pageName}`, { waitUntil: "networkidle" });
      if (pageName === "audit.html") {
        await page.waitForFunction(() => document.querySelectorAll("#audit-view svg.audit-svg").length === 2);
      }
      for (const vp of VIEWPORTS) {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        for (const theme of THEMES) {
          await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
          const metrics = await page.evaluate(() => ({
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
            overflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
          }));
          overflowChecks.push({ page: pageName, viewport: `${vp.width}x${vp.height}`, theme, ...metrics });
          assert.equal(
            metrics.overflowPx,
            0,
            `Horizontal overflow (${metrics.overflowPx}px) on ${pageName} at ${vp.width}x${vp.height} (${theme})`,
          );
        }
      }
    }

    // Also verify mobile (390x844) light & dark overflow on audit.html Inspect and Diff views!
    await page.goto(`${base}/audit.html`, { waitUntil: "networkidle" });
    await page.setViewportSize({ width: 390, height: 844 });
    for (const [btnSel, schemaText] of [
      ["#btn-ex-inspect", "follow-me-mavlink-inspect/1"],
      ["#btn-ex-diff", "follow-me-safety-audit-diff/1"],
    ]) {
      await page.locator(btnSel).click();
      await page.waitForFunction((s) => document.querySelector("#audit-view")?.textContent?.includes(s), schemaText);
      for (const theme of THEMES) {
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
        const ov = await page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth));
        assert.equal(ov, 0, `Mobile overflow (${ov}px) on audit.html ${schemaText} (${theme})`);
      }
    }

    assert.deepEqual(badRequests, [], `Unexpected network requests: ${JSON.stringify(badRequests)}`);
    assert.deepEqual(pageErrors, [], `Page errors: ${JSON.stringify(pageErrors)}`);
    assert.deepEqual(consoleErrors, [], `Console errors: ${JSON.stringify(consoleErrors)}`);

    console.log(
      JSON.stringify(
        {
          browser: browser.version(),
          pagesChecked: ALL_PAGES.length,
          layoutChecksPassed: overflowChecks.length + 4,
          maxOverflowPx: 0,
          auditRequests: auditRequests.length,
          totalRequests: allRequests.length,
          badRequests,
          pageErrors,
          consoleErrors,
        },
        null,
        2,
      ),
    );
  } finally {
    if (browser) await browser.close();
    server.closeAllConnections();
    await new Promise((done) => server.close(done));
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
