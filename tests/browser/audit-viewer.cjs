"use strict";
// Offline headless Chromium E2E test for audit.html and all 7 site pages:
// - Zero external requests / zero WebSockets / zero non-GET requests
// - Prebuilt Safety Audit, Black-Box Inspect, Counterfactual Diff, and Policy Gate views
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
      acceptDownloads: true,
    });
    await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: base });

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
    assert.equal(await page.locator("#audit-view").getAttribute("aria-live"), null);

    // Floating tooltip uses role="tooltip" (not noisy role="status") + roving tabindex & Escape dismiss on BOTH SVG plots
    const tooltipMeta = await page.evaluate(() => {
      const tip = document.querySelector("#floating-tooltip");
      return tip ? { id: tip.id, role: tip.getAttribute("role"), hidden: tip.hidden } : null;
    });
    assert.deepEqual(tooltipMeta, { id: "floating-tooltip", role: "tooltip", hidden: true });
    assert.equal(await page.locator("#audit-view h2.chart-title").count(), 2, "Audit plots must use <h2 class='chart-title'>");

    const rovingCounts = await page.evaluate(() =>
      Array.from(document.querySelectorAll("#audit-view svg.audit-svg")).map((svgEl) => ({
        tabZero: svgEl.querySelectorAll('circle.audit-marker[tabindex="0"]').length,
        tabNeg: svgEl.querySelectorAll('circle.audit-marker[tabindex="-1"]').length,
        total: svgEl.querySelectorAll("circle.audit-marker").length,
      })),
    );
    assert.equal(rovingCounts.length, 2);
    for (const [idx, rc] of rovingCounts.entries()) {
      assert.equal(rc.tabZero, 1, `SVG plot ${idx} must expose exactly 1 roving tabindex="0" stop, got ${rc.tabZero}`);
      assert.ok(rc.total >= 2 && rc.tabNeg === rc.total - 1, `SVG plot ${idx} roving counts mismatch: ${JSON.stringify(rc)}`);
    }

    const firstMarker = page.locator('#audit-view svg.audit-svg').nth(0).locator('circle.audit-marker[tabindex="0"]');
    assert.equal(await firstMarker.getAttribute("role"), "button");
    assert.match(await firstMarker.getAttribute("aria-label"), /^Seq #\d+, .*, -?\d+\.\d+ E, -?\d+\.\d+ N m, alt /);

    // 1a. Blur-driven hide + aria-describedby cleanup + pointerleave retention on focused marker
    await firstMarker.focus();
    const afterMarkerFocus = await page.evaluate(() => {
      const tip = document.querySelector("#floating-tooltip");
      const active = document.activeElement;
      return {
        tipHidden: tip.hidden,
        tipText: tip.textContent || "",
        describedBy: active?.getAttribute("aria-describedby"),
      };
    });
    assert.equal(afterMarkerFocus.tipHidden, false, "Focusing SVG marker must display floating tooltip");
    assert.match(afterMarkerFocus.tipText, /Seq #\d+/);
    assert.equal(afterMarkerFocus.describedBy, "floating-tooltip");

    // pointerleave while marker stays focused must keep tooltip visible
    const afterPointerLeaveFocused = await page.evaluate(() => {
      const active = document.activeElement;
      active.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false }));
      return {
        tipHidden: document.querySelector("#floating-tooltip").hidden,
        describedBy: active.getAttribute("aria-describedby"),
      };
    });
    assert.equal(afterPointerLeaveFocused.tipHidden, false, "pointerleave on focused SVG marker must keep tooltip visible");
    assert.equal(afterPointerLeaveFocused.describedBy, "floating-tooltip");

    await page.evaluate(() => document.activeElement?.blur());
    const afterMarkerBlur = await page.evaluate(() => {
      const tip = document.querySelector("#floating-tooltip");
      const m = document.querySelector('#audit-view svg.audit-svg circle.audit-marker[tabindex="0"]');
      return {
        tipHidden: tip.hidden,
        describedBy: m?.getAttribute("aria-describedby"),
      };
    });
    assert.equal(afterMarkerBlur.tipHidden, true, "Blurring SVG marker must hide floating tooltip");
    assert.equal(afterMarkerBlur.describedBy, null, "Blurring SVG marker must clear aria-describedby");

    // 1b. Roving ArrowRight / ArrowLeft / End / Home navigation on BOTH drawLocalEnPlot (0) and drawAltitudePlot (1)
    for (const plotIdx of [0, 1]) {
      const plotActive = page.locator("#audit-view svg.audit-svg").nth(plotIdx).locator('circle.audit-marker[tabindex="0"]');
      await plotActive.focus();
      const getPlotState = (idx) =>
        page.evaluate((pIdx) => {
          const svgEl = document.querySelectorAll("#audit-view svg.audit-svg")[pIdx];
          const markers = Array.from(svgEl.querySelectorAll("circle.audit-marker"));
          const activeIdx = markers.indexOf(document.activeElement);
          const tabZeroIdx = markers.findIndex((m) => m.getAttribute("tabindex") === "0");
          const tabZeroCount = markers.filter((m) => m.getAttribute("tabindex") === "0").length;
          return { count: markers.length, activeIdx, tabZeroIdx, tabZeroCount };
        }, idx);

      const s0 = await getPlotState(plotIdx);
      assert.equal(s0.activeIdx, 0, `plot ${plotIdx}: expected initial active marker 0`);
      assert.equal(s0.tabZeroCount, 1);

      // Modifier-chord guard: Alt+ArrowRight must NOT move roving focus or intercept browser shortcuts
      await page.keyboard.press("Alt+ArrowRight");
      const sAlt = await getPlotState(plotIdx);
      assert.equal(sAlt.activeIdx, 0, `plot ${plotIdx}: Alt+ArrowRight must not hijack browser navigation or move marker focus`);
      assert.equal(sAlt.tabZeroIdx, 0);

      await page.keyboard.press("ArrowRight");
      const s1 = await getPlotState(plotIdx);
      assert.equal(s1.activeIdx, 1, `plot ${plotIdx}: ArrowRight must move focus to marker 1`);
      assert.equal(s1.tabZeroIdx, 1);
      assert.equal(s1.tabZeroCount, 1);

      await page.keyboard.press("ArrowLeft");
      const sBack = await getPlotState(plotIdx);
      assert.equal(sBack.activeIdx, 0, `plot ${plotIdx}: ArrowLeft must move focus back to marker 0`);
      assert.equal(sBack.tabZeroIdx, 0);

      await page.keyboard.press("End");
      const sEnd = await getPlotState(plotIdx);
      assert.equal(sEnd.activeIdx, sEnd.count - 1, `plot ${plotIdx}: End must move focus to last marker`);
      assert.equal(sEnd.tabZeroIdx, sEnd.count - 1);

      await page.keyboard.press("Home");
      const sHome = await getPlotState(plotIdx);
      assert.equal(sHome.activeIdx, 0, `plot ${plotIdx}: Home must move focus back to marker 0`);
      assert.equal(sHome.tabZeroIdx, 0);
    }

    // 1c. Keyboard Tab jumps from Plot 0 directly to Plot 1 (1 Tab stop per SVG),
    //     draws :focus-visible outline in light & dark themes, Escape defaultPrevented open vs closed, Enter/Space reopen
    await firstMarker.focus();
    await page.keyboard.press("Tab");
    for (const theme of THEMES) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      const focusStyle = await page.evaluate(() => {
        const el = document.activeElement;
        const plot1 = document.querySelectorAll("#audit-view svg.audit-svg")[1];
        const cs = el ? getComputedStyle(el) : null;
        return {
          inPlot1: Boolean(el && plot1 && plot1.contains(el)),
          isMarker: Boolean(el && el.matches("circle.audit-marker")),
          focusVisible: Boolean(el && el.matches(":focus-visible")),
          outlineStyle: cs?.outlineStyle || "",
          outlineWidth: parseFloat(cs?.outlineWidth || "0"),
        };
      });
      assert.equal(focusStyle.inPlot1, true, `${theme}: single Tab from plot 0 marker must jump directly to plot 1 marker`);
      assert.equal(focusStyle.isMarker, true, `${theme}: Tab must focus plot 1 SVG marker`);
      assert.equal(focusStyle.focusVisible, true, `${theme}: Tabbed SVG marker must match :focus-visible`);
      assert.notEqual(focusStyle.outlineStyle, "none", `${theme}: .audit-marker:focus-visible must draw an outline`);
      assert.ok(focusStyle.outlineWidth >= 2, `${theme}: outlineWidth must be >= 2px, got ${focusStyle.outlineWidth}`);
    }
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });

    const escapeOpenPrevented = await page.evaluate(() => {
      const ev = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
      document.activeElement.dispatchEvent(ev);
      return ev.defaultPrevented;
    });
    assert.equal(escapeOpenPrevented, true, "Escape while tooltip is open must call preventDefault()");
    const afterMarkerEscape = await page.evaluate(() => {
      const tip = document.querySelector("#floating-tooltip");
      const active = document.activeElement;
      return {
        tipHidden: tip.hidden,
        describedBy: active?.getAttribute("aria-describedby"),
        stillOnMarker: Boolean(active && active.matches("circle.audit-marker")),
      };
    });
    assert.equal(afterMarkerEscape.tipHidden, true, "Pressing Escape must dismiss SVG marker tooltip");
    assert.equal(afterMarkerEscape.describedBy, null, "Dismissing tooltip must clear aria-describedby");
    assert.equal(afterMarkerEscape.stillOnMarker, true, "Dismissing tooltip must keep focus on SVG marker");

    const escapeClosedPrevented = await page.evaluate(() => {
      const ev = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
      document.activeElement.dispatchEvent(ev);
      return ev.defaultPrevented;
    });
    assert.equal(escapeClosedPrevented, false, "Escape while tooltip is already closed must NOT call preventDefault()");

    await page.keyboard.press("Enter");
    assert.equal(
      await page.evaluate(() => document.querySelector("#floating-tooltip").hidden),
      false,
      "Pressing Enter on focused SVG marker after Escape must reopen tooltip",
    );
    await page.keyboard.press("Escape");
    assert.equal(await page.evaluate(() => document.querySelector("#floating-tooltip").hidden), true);
    await page.keyboard.press("Space");
    assert.equal(
      await page.evaluate(() => document.querySelector("#floating-tooltip").hidden),
      false,
      "Pressing Space on focused SVG marker after Escape must reopen tooltip",
    );
    await page.keyboard.press("Escape");
    await page.evaluate(() => document.activeElement?.blur());

    // Baseline audit (<= 100 rows): summary bar stays visible while Prev/Next buttons stay hidden
    assert.equal(await page.locator("#audit-view .audit-page-bar").isHidden(), false);
    assert.equal(await page.locator("#audit-view .audit-page-btns").isHidden(), true);

    // Filter decision table: Clamped -> Passed -> Escalated -> All
    const initialRows = await page.locator("#audit-view tbody tr").count();
    assert.ok(initialRows >= 10, `expected >= 10 rows in baseline example, got ${initialRows}`);
    await page.locator('#audit-view button[data-filter="clamped"]').click();
    const clampedRows = await page.locator("#audit-view tbody tr").count();
    assert.ok(clampedRows > 0 && clampedRows < initialRows, `clamped filter mismatch: ${clampedRows}/${initialRows}`);
    await page.locator('#audit-view button[data-filter="passed"]').click();
    const passedRows = await page.locator("#audit-view tbody tr").count();
    assert.equal(clampedRows + passedRows, initialRows);

    // Interactive reason-code bar click while on "passed": auto-switches to "all", syncs <select>, filters rows
    const barBtnCount = await page.locator("#audit-view button.audit-bar-btn").count();
    assert.ok(barBtnCount >= 2, `expected >= 2 interactive reason bars, got ${barBtnCount}`);
    const servoBar = page.locator('#audit-view button.audit-bar-btn[data-reason="servo_output_saturated"]');
    assert.match(await servoBar.getAttribute("aria-label"), /^Filter decisions by reason servo_output_saturated: 3$/);
    await servoBar.click();
    assert.equal(await servoBar.getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator('#audit-view button[data-filter="all"]').getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator('#audit-view button[data-filter="passed"]').getAttribute("aria-pressed"), "false");
    assert.equal(await page.locator("#audit-view select.audit-reason-select").inputValue(), "servo_output_saturated");
    assert.equal(await page.locator("#audit-view button.audit-reset-btn").isHidden(), false);
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /reason: servo_output_saturated/);
    const servoRows = await page.locator("#audit-view tbody tr").count();
    assert.equal(servoRows, 3, `expected 3 servo_output_saturated rows, got ${servoRows}`);

    // Offline filtered Safety Audit JSON & CSV downloads (exact 3 filtered rows, flight_ready: false, zero network egress)
    const auditExportGroupMeta = await page.evaluate(() => {
      const group = document.querySelector('#audit-view .audit-cli-actions[role="group"]');
      const status = document.querySelector("#audit-view .audit-action-status");
      const filterBar = document.querySelector("#audit-view .audit-filter-bar");
      return {
        groupAria: group?.getAttribute("aria-label"),
        hasJsonBtn: Boolean(group?.querySelector("#btn-export-audit-json")),
        hasCsvBtn: Boolean(group?.querySelector("#btn-export-audit-csv")),
        notInFilterBar: !filterBar?.querySelector("#btn-export-audit-json"),
        statusRole: status?.getAttribute("role"),
        statusLive: status?.getAttribute("aria-live"),
        statusAtomic: status?.getAttribute("aria-atomic"),
        statusHiddenAttr: status?.hidden,
        statusEmptyDisplay: status ? getComputedStyle(status).display : "",
        statusEmptyMarginTop: status ? getComputedStyle(status).marginTop : "",
        statusEmptyHeight: status ? status.getBoundingClientRect().height : -1,
      };
    });
    assert.deepEqual(auditExportGroupMeta, {
      groupAria: "Export filtered decisions",
      hasJsonBtn: true,
      hasCsvBtn: true,
      notInFilterBar: true,
      statusRole: "status",
      statusLive: "polite",
      statusAtomic: "true",
      statusHiddenAttr: false,
      statusEmptyDisplay: "block",
      statusEmptyMarginTop: "0px",
      statusEmptyHeight: 0,
    });

    const pageStatusBeforeAuditExport = await page.locator("#audit-status").textContent();
    const [auditJsonDl] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-export-audit-json").click(),
    ]);
    assert.equal(
      await page.evaluate(() => document.activeElement === document.querySelector("#btn-export-audit-json")),
      true,
      "Safety Audit JSON export click must retain focus on export button",
    );
    assert.equal(auditJsonDl.suggestedFilename(), "audit-example-baseline.filtered-decisions.json");
    const auditJsonExport = JSON.parse(await readFile(await auditJsonDl.path(), "utf8"));
    assert.equal(auditJsonExport.schema, "follow-me-safety-audit-filtered-export/1");
    assert.equal(auditJsonExport.synthetic, true);
    assert.equal(auditJsonExport.flight_ready, false);
    assert.equal(auditJsonExport.filtered_decisions_count, 3);
    assert.equal(auditJsonExport.decisions.length, 3);
    assert.ok(auditJsonExport.decisions.every((d) => d.reasons.includes("servo_output_saturated")));
    assert.ok(auditJsonExport.source_escalation && typeof auditJsonExport.source_escalation.kill_latched === "boolean");
    assert.equal(typeof auditJsonExport.source_totals.clamped_decisions, "number");

    const [auditCsvDl] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-export-audit-csv").click(),
    ]);
    assert.equal(auditCsvDl.suggestedFilename(), "audit-example-baseline.filtered-decisions.csv");
    const auditCsvLines = (await readFile(await auditCsvDl.path(), "utf8")).split("\r\n").filter(Boolean);
    assert.equal(auditCsvLines.length, 4, `expected header + 3 CSV rows, got ${auditCsvLines.length}`);
    assert.match(auditCsvLines[0], /^seq,timestamp_s,east_m,/);
    assert.ok(auditCsvLines.slice(1).every((line) => line.includes("servo_output_saturated")));
    const firstCsvInlineText = await page.locator("#audit-view .audit-action-status").textContent();
    assert.match(firstCsvInlineText, /Saved audit-example-baseline\.filtered-decisions\.csv locally \(3 decision rows\)\. Nothing was uploaded\./);
    assert.equal(
      await page.locator("#audit-status").textContent(),
      pageStatusBeforeAuditExport,
      "Scoped inline audit export feedback must NOT clobber #audit-status",
    );

    // Repeating identical CSV export toggles trailing \u00a0 to force screen-reader re-announcement
    await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-export-audit-csv").click(),
    ]);
    const repeatCsvInlineText = await page.locator("#audit-view .audit-action-status").textContent();
    assert.notEqual(repeatCsvInlineText, firstCsvInlineText, "Repeat identical export must toggle trailing NBSP for re-announcement");
    assert.equal(repeatCsvInlineText.trim(), firstCsvInlineText.trim());

    // URL.createObjectURL error fallback displays inline live-region error WITHOUT clobbering #audit-status
    const auditErrCheck = await page.evaluate(() => {
      const origCreate = URL.createObjectURL;
      try {
        URL.createObjectURL = () => {
          throw new Error("simulated blob error");
        };
        document.querySelector("#btn-export-audit-json").click();
        const inline = document.querySelector("#audit-view .audit-action-status");
        const live = document.querySelector("#audit-status");
        return {
          inlineDisplay: getComputedStyle(inline).display,
          inlineError: inline.classList.contains("error"),
          inlineText: inline.textContent,
          liveError: live.classList.contains("error"),
          liveText: live.textContent,
        };
      } finally {
        URL.createObjectURL = origCreate;
      }
    });
    assert.notEqual(auditErrCheck.inlineDisplay, "none");
    assert.equal(auditErrCheck.inlineError, true);
    assert.match(auditErrCheck.inlineText, /Could not export filtered JSON: simulated blob error/);
    assert.equal(auditErrCheck.liveError, false, "Inline export error must not clobber #audit-status");
    assert.equal(auditErrCheck.liveText, pageStatusBeforeAuditExport);

    // Second click on active reason bar toggles it off, restores all rows, and clears stale exportStatus without clobbering #audit-status
    await servoBar.click();
    assert.equal(await servoBar.getAttribute("aria-pressed"), "false");
    assert.equal(await page.locator("#audit-view select.audit-reason-select").inputValue(), "");
    assert.equal(await page.locator("#audit-view tbody tr").count(), initialRows);
    assert.equal(await page.locator("#audit-view .audit-action-status").textContent(), "");
    const emptyAuditStatusBox = await page.evaluate(() => {
      const el = document.querySelector("#audit-view .audit-action-status");
      const cs = getComputedStyle(el);
      return { display: cs.display, marginTop: cs.marginTop, height: el.getBoundingClientRect().height };
    });
    assert.notEqual(emptyAuditStatusBox.display, "none", "Empty live region must remain mounted (display !== none) in accessibility tree");
    assert.equal(emptyAuditStatusBox.marginTop, "0px", "Empty inline audit exportStatus must collapse margin via :empty CSS rule");
    assert.equal(emptyAuditStatusBox.height, 0, "Empty inline audit exportStatus must render at 0px height");
    assert.equal(await page.locator("#audit-status").textContent(), pageStatusBeforeAuditExport, "Clearing inline exportStatus must not clobber #audit-status");

    // Selecting "escalated" + incompatible reason renders empty-state message
    await page.locator('#audit-view button[data-filter="escalated"]').click();
    await page.locator("#audit-view select.audit-reason-select").selectOption("servo_output_saturated");
    assert.equal(
      await page.locator("#audit-view tbody tr td").textContent(),
      "No decisions match the active filter.",
    );
    assert.equal(await page.locator("#btn-export-audit-json").isDisabled(), true);
    assert.equal(await page.locator("#btn-export-audit-csv").isDisabled(), true);

    // Synced <select> reason filter switches active reason bar & rows
    await page.locator('#audit-view button[data-filter="all"]').click();
    await page.locator("#audit-view select.audit-reason-select").selectOption("autopilot_non_guided");
    assert.equal(await servoBar.getAttribute("aria-pressed"), "false");
    assert.equal(
      await page.locator('#audit-view button.audit-bar-btn[data-reason="autopilot_non_guided"]').getAttribute("aria-pressed"),
      "true",
    );
    assert.equal(await page.locator("#audit-view tbody tr").count(), 5);

    // Clicking "Passed" while a reason filter is active symmetrically clears activeReason so passed rows render
    await page.locator('#audit-view button[data-filter="passed"]').click();
    assert.equal(await page.locator('#audit-view button[data-filter="passed"]').getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator("#audit-view select.audit-reason-select").inputValue(), "");
    assert.equal(
      await page.locator('#audit-view button.audit-bar-btn[data-reason="autopilot_non_guided"]').getAttribute("aria-pressed"),
      "false",
    );
    assert.equal(await page.locator("#audit-view tbody tr").count(), passedRows);
    assert.equal(await page.locator("#audit-view button.audit-reset-btn").isHidden(), false);

    // Reset filters restores all rows, hides Reset button, and retains focus on All button
    await page.locator("#audit-view button.audit-reset-btn").click();
    assert.equal(
      await page.evaluate(() => document.activeElement === document.querySelector('#audit-view button[data-filter="all"]')),
      true,
      "Reset filters must move focus to All filter button before hiding",
    );
    assert.equal(await page.locator("#audit-view tbody tr").count(), initialRows);
    assert.equal(await page.locator("#audit-view select.audit-reason-select").inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-reset-btn").isHidden(), true);
    assert.equal(
      await page.locator('#audit-view button.audit-bar-btn[data-reason="autopilot_non_guided"]').getAttribute("aria-pressed"),
      "false",
    );

    // Optional light/dark desktop screenshots of audit.html
    if (shotDir) {
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
      await page.screenshot({ path: join(shotDir, "fmd-w16-audit-light.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
      await page.screenshot({ path: join(shotDir, "fmd-w16-audit-dark.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    }

    // 2. Re-render cleanup while tooltip is open + switch to prebuilt Black-Box Inspect (27 message types + all 12 Wave 18-21 telemetry_bounds cards)
    await page.locator('#audit-view svg.audit-svg circle.audit-marker[tabindex="0"]').first().focus();
    assert.equal(await page.evaluate(() => document.querySelector("#floating-tooltip").hidden), false);
    await page.locator("#btn-ex-inspect").click();
    await page.waitForFunction(() => {
      const txt = document.querySelector("#audit-view")?.textContent || "";
      return (
        txt.includes("follow-me-mavlink-inspect/1") &&
        txt.includes("SERVO_OUTPUT_RAW") &&
        txt.includes("POSITION_TARGET_LOCAL_NED") &&
        txt.includes("ATTITUDE_QUATERNION") &&
        txt.includes("SCALED_IMU2") &&
        txt.includes("SCALED_PRESSURE2") &&
        txt.includes("ESC_TELEMETRY_1_TO_4") &&
        txt.includes("IMU max accel") &&
        txt.includes("Baro pressure") &&
        txt.includes("AHRS max error_rp") &&
        txt.includes("Attitude target thrust") &&
        txt.includes("Max attitude tracking err") &&
        txt.includes("Max IMU1/2 disagreement") &&
        txt.includes("Max Baro1/2 discrepancy") &&
        txt.includes("Max ESC RPM") &&
        txt.includes("Max ESC RPM imbalance") &&
        txt.includes("Max ESC temp") &&
        txt.includes("RC max stick deflection") &&
        txt.includes("SYS_STATUS unhealthy") &&
        txt.includes("FENCE_ENABLE")
      );
    });
    assert.equal(
      await page.evaluate(() => document.querySelector("#floating-tooltip").hidden),
      true,
      "Re-rendering view while SVG tooltip is open must hide floating tooltip",
    );
    assert.equal(await page.locator("#btn-ex-inspect").getAttribute("aria-pressed"), "true");

    // Inspect Wire & Sig Errors subtitle includes Malformed count
    assert.match(await page.locator("#audit-view").textContent(), /Malformed:\s*\d+/);

    // Inspect STATUSTEXT severity/search + Reset filters focus retention
    const stInitialRows = await page.locator('div[aria-label="STATUSTEXT log"] tbody tr').count();
    assert.equal(stInitialRows, 7, `expected 7 STATUSTEXT rows in prebuilt inspect, got ${stInitialRows}`);
    assert.equal(await page.locator("#audit-view button.audit-statustext-reset").isHidden(), true);
    await page.locator('#audit-view select[aria-label="Filter STATUSTEXT by severity"]').selectOption("4");
    const stWarnRows = await page.locator('div[aria-label="STATUSTEXT log"] tbody tr').count();
    assert.ok(stWarnRows > 0 && stWarnRows < stInitialRows, `expected severity<=4 to narrow rows, got ${stWarnRows}/${stInitialRows}`);
    assert.equal(await page.locator("#audit-view button.audit-statustext-reset").isHidden(), false);
    await page.locator('#audit-view input[aria-label="Search STATUSTEXT messages"]').fill("baro");
    assert.equal(await page.locator('div[aria-label="STATUSTEXT log"] tbody tr').count(), 1);
    await page.locator("#audit-view button.audit-statustext-reset").click();
    assert.equal(
      await page.evaluate(() =>
        document.activeElement === document.querySelector('#audit-view select[aria-label="Filter STATUSTEXT by severity"]'),
      ),
      true,
      "Inspect STATUSTEXT Reset filters must move focus to severity select before hiding",
    );
    assert.equal(await page.locator('#audit-view select[aria-label="Filter STATUSTEXT by severity"]').inputValue(), "");
    assert.equal(await page.locator('#audit-view input[aria-label="Search STATUSTEXT messages"]').inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-statustext-reset").isHidden(), true);
    assert.equal(await page.locator('div[aria-label="STATUSTEXT log"] tbody tr').count(), stInitialRows);

    // 3. Switch to prebuilt Counterfactual Diff
    await page.locator("#btn-ex-diff").click();
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-safety-audit-diff/1") &&
      document.querySelector("#audit-view")?.textContent?.includes("DIVERGENT") &&
      document.querySelector("#audit-view")?.textContent?.includes("board_voltage_low"),
    );
    assert.equal(await page.locator("#btn-ex-diff").getAttribute("aria-pressed"), "true");

    // Diff reason-count deltas changed-only/search + Reset filters focus retention
    const deltaInitialRows = await page.locator('div[aria-label="Reason-count deltas"] tbody tr').count();
    assert.equal(deltaInitialRows, 3, `expected 3 reason-count delta rows, got ${deltaInitialRows}`);
    assert.equal(await page.locator("#audit-view button.audit-delta-reset").isHidden(), true);
    await page.locator("#audit-view button[data-diff-changed-only]").click();
    assert.equal(await page.locator("#audit-view button[data-diff-changed-only]").getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator('div[aria-label="Reason-count deltas"] tbody tr').count(), 2);
    assert.equal(await page.locator("#audit-view button.audit-delta-reset").isHidden(), false);
    await page.locator('#audit-view input[aria-label="Search reason deltas"]').fill("board");
    assert.equal(await page.locator('div[aria-label="Reason-count deltas"] tbody tr').count(), 1);
    await page.locator("#audit-view button.audit-delta-reset").click();
    assert.equal(
      await page.evaluate(() =>
        document.activeElement === document.querySelector("#audit-view button[data-diff-changed-only]"),
      ),
      true,
      "Diff reason-delta Reset filters must move focus to Changed-only button before hiding",
    );
    assert.equal(await page.locator("#audit-view button[data-diff-changed-only]").getAttribute("aria-pressed"), "false");
    assert.equal(await page.locator('#audit-view input[aria-label="Search reason deltas"]').inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-delta-reset").isHidden(), true);
    assert.equal(await page.locator('div[aria-label="Reason-count deltas"] tbody tr').count(), deltaInitialRows);

    // Diff step-by-step decision divergences field/search + Reset filters focus retention
    const divInitialRows = await page.locator('div[aria-label="Step-by-step decision divergences"] tbody tr').count();
    assert.equal(divInitialRows, 6, `expected 6 divergence rows, got ${divInitialRows}`);
    assert.equal(await page.locator("#audit-view button.audit-div-reset").isHidden(), true);
    await page.locator('#audit-view select[aria-label="Filter divergences by changed field"]').selectOption("reasons");
    assert.equal(await page.locator("#audit-view button.audit-div-reset").isHidden(), false);
    await page.locator('#audit-view input[aria-label="Search decision divergences"]').fill("12");
    assert.equal(await page.locator('div[aria-label="Step-by-step decision divergences"] tbody tr').count(), 1);
    await page.locator("#audit-view button.audit-div-reset").click();
    assert.equal(
      await page.evaluate(() =>
        document.activeElement === document.querySelector('#audit-view select[aria-label="Filter divergences by changed field"]'),
      ),
      true,
      "Diff divergence Reset filters must move focus to changed-field select before hiding",
    );
    assert.equal(await page.locator('#audit-view select[aria-label="Filter divergences by changed field"]').inputValue(), "");
    assert.equal(await page.locator('#audit-view input[aria-label="Search decision divergences"]').inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-div-reset").isHidden(), true);
    assert.equal(await page.locator('div[aria-label="Step-by-step decision divergences"] tbody tr').count(), divInitialRows);

    // 3b. Switch to 4th prebuilt Policy Gate example (4 cases including redundancy_esc_gate)
    await page.locator("#btn-ex-gate").click();
    await page.waitForFunction(() => {
      const txt = document.querySelector("#audit-view")?.textContent || "";
      return (
        txt.includes("follow-me-blackbox-gate/1") &&
        txt.includes("ALL PASSED") &&
        txt.includes("pilot_stick_override") &&
        txt.includes("sensor_unhealthy") &&
        txt.includes("attitude_target_thrust_high") &&
        txt.includes("attitude_tracking_error_high") &&
        txt.includes("imu_accel_high") &&
        txt.includes("redundancy_esc_gate") &&
        txt.includes("imu_disagreement_high") &&
        txt.includes("baro_discrepancy_high") &&
        txt.includes("esc_rpm_imbalance_high")
      );
    });
    assert.equal(await page.locator("#btn-ex-gate").getAttribute("aria-pressed"), "true");

    // Verify all 4 desktop (1280x900) Policy Gate Case IDs stay single-line (no mid-word wrap)
    const gateCaseLineCounts = await page.evaluate(() =>
      Array.from(document.querySelectorAll("#audit-view code.audit-case-id")).map((el) => ({
        text: el.textContent,
        rects: el.getClientRects().length,
        height: el.getBoundingClientRect().height,
      })),
    );
    assert.equal(gateCaseLineCounts.length, 4, `expected 4 Policy Gate Case ID cells, got ${gateCaseLineCounts.length}`);
    for (const item of gateCaseLineCounts) {
      assert.equal(
        item.rects,
        1,
        `Policy Gate Case ID "${item.text}" wrapped across ${item.rects} lines on desktop`,
      );
      assert.ok(
        item.height <= 32,
        `Policy Gate Case ID "${item.text}" height ${item.height}px exceeds single-line ceiling`,
      );
    }

    if (shotDir) {
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
      await page.screenshot({ path: join(shotDir, "fmd-w22-audit-light.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
      await page.screenshot({ path: join(shotDir, "fmd-w22-audit-dark.png"), fullPage: true });
      await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    }

    // Policy Gate interactive status filter + search input + Clear (with distinct aria-labels & focus retention)
    assert.equal(await page.locator("#audit-view .audit-filter-bar").getAttribute("aria-label"), "Filter policy gate cases");
    assert.equal(await page.locator("#audit-view input.audit-search-input").getAttribute("aria-label"), "Search policy gate cases");
    assert.equal(await page.locator("#audit-view button.audit-gate-clear").textContent(), "Reset filters");
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 4 of 4 cases\./);
    await page.locator('#audit-view button[data-gate-filter="failed"]').click();
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 0 of 4 cases\./);
    assert.equal(await page.locator("#audit-view button.audit-gate-clear").isHidden(), false);
    await page.locator('#audit-view button[data-gate-filter="passed"]').click();
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 4 of 4 cases\./);
    await page.locator("#audit-view input.audit-search-input").fill("esc_rpm_imbalance");
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 1 of 4 cases\./);
    assert.equal(await page.locator("#audit-view code.audit-case-id").textContent(), "redundancy_esc_gate");
    await page.locator("#audit-view button.audit-gate-clear").click();
    assert.equal(
      await page.evaluate(() => document.activeElement === document.querySelector('#audit-view button[data-gate-filter="all"]')),
      true,
      "Policy Gate Reset filters must move focus to All gate filter button before hiding",
    );
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 4 of 4 cases\./);
    assert.equal(await page.locator("#audit-view input.audit-search-input").inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-gate-clear").isHidden(), true);
    assert.equal(await page.locator('#audit-view button[data-gate-filter="all"]').getAttribute("aria-pressed"), "true");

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

    // 4a. Real escalated decision -> incompatible reason filter transition
    const escalatedAudit = JSON.parse(JSON.stringify(baselineObj));
    escalatedAudit.decisions[0].clamped = true;
    escalatedAudit.decisions[0].kill_latched = true;
    escalatedAudit.decisions[0].reasons = ["mission_rtl_requested"];
    escalatedAudit.clamped_decisions += 1;
    escalatedAudit.passed_decisions -= 1;
    escalatedAudit.kill_latched_decisions += 1;
    escalatedAudit.reason_counts.mission_rtl_requested = 1;
    escalatedAudit.escalation.kill_latched = true;
    escalatedAudit.escalation.rtl_requested = true;
    await uploadFiles([{ name: "escalated-audit.json", body: escalatedAudit }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-status")?.textContent?.includes("escalated-audit.json") &&
      document.querySelector("#audit-view")?.textContent?.includes("mission_rtl_requested"),
    );
    await page.locator('#audit-view button[data-filter="escalated"]').click();
    assert.equal(await page.locator("#audit-view tbody tr").count(), 1);
    assert.match(await page.locator("#audit-view tbody tr").textContent(), /mission_rtl_requested/);
    await page.locator("#audit-view select.audit-reason-select").selectOption("servo_output_saturated");
    assert.equal(
      await page.locator("#audit-view tbody tr td").textContent(),
      "No decisions match the active filter.",
    );
    assert.equal(await page.locator("#btn-export-audit-json").isDisabled(), true);
    assert.equal(await page.locator("#btn-export-audit-csv").isDisabled(), true);

    // 4b. Summary-only audit keeps Reason-code breakdown static (no clickable bar buttons)
    const summaryOnlyAudit = JSON.parse(JSON.stringify(baselineObj));
    delete summaryOnlyAudit.decisions;
    await uploadFiles([{ name: "summary-only.json", body: summaryOnlyAudit }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-status")?.textContent?.includes("summary-only.json") &&
      document.querySelector("#audit-view")?.textContent?.includes("without --include-decisions"),
    );
    assert.equal(await page.locator("#audit-view button.audit-bar-btn").count(), 0);
    assert.ok((await page.locator("#audit-view li.audit-bar-row").count()) >= 1);

    // 4c. Minimal 1-decision safety audit uses singular "(1 marker focusable)" without Arrow/Home/End claim on both SVGs
    const singleDecisionAudit = {
      schema: "follow-me-safety-audit/1",
      synthetic: true,
      flight_ready: false,
      record_decisions: true,
      max_decision_log: 100,
      total_decisions: 1,
      retained_decisions: 1,
      dropped_decisions: 0,
      clamped_decisions: 0,
      passed_decisions: 1,
      kill_latched_decisions: 0,
      reason_counts: {},
      escalation: {
        kill_latched: false,
        kill_cause: null,
        rtl_requested: false,
        land_requested: false,
        escalation_attempts: 0,
        escalation_confirmed: false,
        escalation_exhausted: false,
        escalation_last_ack_result: null,
      },
      decisions: [
        {
          seq: 1,
          timestamp_s: 0.5,
          pose_en_m: { east_m: 1.0, north_m: 2.0, heading_deg: 0.0 },
          altitude_m: 4.5,
          raw_command: { yaw: 0.0, forward: 0.25, climb: 0.0 },
          safe_command: { yaw: 0.0, forward: 0.25, climb: 0.0 },
          clamped: false,
          kill_latched: false,
          reasons: [],
        },
      ],
    };
    await uploadFiles([{ name: "single-decision.json", body: singleDecisionAudit }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-status")?.textContent?.includes("single-decision.json") &&
      document.querySelectorAll("#audit-view svg.audit-svg").length === 2,
    );
    const singleSvgLabels = await page.evaluate(() =>
      Array.from(document.querySelectorAll("#audit-view svg.audit-svg")).map((el) => el.getAttribute("aria-label") || ""),
    );
    assert.equal(singleSvgLabels.length, 2);
    for (const lbl of singleSvgLabels) {
      assert.ok(lbl.endsWith("(1 marker focusable)"), `expected "(1 marker focusable)" suffix, got: ${lbl}`);
      assert.equal(lbl.includes("Arrow, Home, and End keys"), false, `1-marker plot must not claim Arrow/Home/End keys: ${lbl}`);
    }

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

    // 7. Local gate report upload (mixed pass/fail exercising Passed/Failed chips & failure-text search)
    const localGate = {
      schema: "follow-me-blackbox-gate/1",
      synthetic: true,
      flight_ready: false,
      passed: false,
      total_cases: 2,
      passed_cases: 1,
      failed_cases: 1,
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
        {
          id: "ci_case_beta",
          passed: false,
          failures: ["forbidden reason esc_temp_high observed"],
          framing_errors: 0,
          signature_errors: 0,
          unknown_msgid_count: 0,
          total_decisions: 4,
          passed_decisions: 2,
          clamped_decisions: 2,
          escalated_decisions: 0,
          reason_counts: { esc_temp_high: 2 },
          baseline_identical: false,
        },
      ],
    };
    await uploadFiles([{ name: "local-gate.json", body: localGate }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-blackbox-gate/1") &&
      document.querySelector("#audit-view")?.textContent?.includes("FAILED") &&
      document.querySelector("#audit-view")?.textContent?.includes("ci_case_alpha") &&
      document.querySelector("#audit-view")?.textContent?.includes("ci_case_beta"),
    );
    const gateStatusMeta = await page.evaluate(() => {
      const bar = document.querySelector("#audit-view .audit-page-bar");
      const wrap = document.querySelector('div[aria-label="Policy-suite case results"]');
      wrap.style.maxHeight = "48px";
      wrap.style.overflowY = "auto";
      wrap.scrollTop = 40;
      return {
        role: bar?.getAttribute("role"),
        ariaLive: bar?.getAttribute("aria-live"),
        ariaAtomic: bar?.getAttribute("aria-atomic"),
        scrollable: wrap.scrollHeight > wrap.clientHeight,
        preScrollTop: wrap.scrollTop,
      };
    });
    assert.equal(gateStatusMeta.role, "status");
    assert.equal(gateStatusMeta.ariaLive, "polite");
    assert.equal(gateStatusMeta.ariaAtomic, "true");
    assert.equal(gateStatusMeta.scrollable, true, "Policy Gate table wrap must be scrollable for non-vacuous scrollTop check");
    assert.ok(gateStatusMeta.preScrollTop > 0, `expected preScrollTop > 0, got ${gateStatusMeta.preScrollTop}`);
    await page.locator('#audit-view button[data-gate-filter="failed"]').click();
    const gatePostScrollTop = await page.evaluate(() => {
      const wrap = document.querySelector('div[aria-label="Policy-suite case results"]');
      const top = wrap.scrollTop;
      wrap.style.maxHeight = "";
      wrap.style.overflowY = "";
      return top;
    });
    assert.equal(gatePostScrollTop, 0, "Policy Gate filtering must reset wrap.scrollTop to 0");
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 1 of 2 cases\./);
    assert.equal(await page.locator("#audit-view code.audit-case-id").textContent(), "ci_case_beta");
    await page.locator('#audit-view button[data-gate-filter="all"]').click();
    await page.locator("#audit-view input.audit-search-input").fill("forbidden reason");
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 1 of 2 cases\./);
    assert.equal(await page.locator("#audit-view code.audit-case-id").textContent(), "ci_case_beta");

    // Policy Gate passed + searching failed case ID "ci_case_beta" -> 0 of 2 cases (export buttons disabled)
    await page.locator('#audit-view button[data-gate-filter="passed"]').click();
    await page.locator("#audit-view input.audit-search-input").fill("ci_case_beta");
    assert.match(await page.locator("#audit-view .audit-page-bar").textContent(), /Showing 0 of 2 cases\./);
    assert.equal(
      await page.locator("#audit-view tbody tr td").textContent(),
      "No policy gate cases match the active filter.",
    );
    assert.equal(await page.locator("#btn-export-gate-json").isDisabled(), true);
    assert.equal(await page.locator("#btn-export-gate-csv").isDisabled(), true);

    // 7b. Policy Gate filtered JSON & formula-neutralized CSV export on local adversarial case
    const formulaGate = {
      schema: "follow-me-blackbox-gate/1",
      synthetic: true,
      flight_ready: false,
      passed: false,
      total_cases: 2,
      passed_cases: 1,
      failed_cases: 1,
      cases: [
        {
          id: "safe_pass_case",
          passed: true,
          failures: [],
          framing_errors: 0,
          signature_errors: 0,
          unknown_msgid_count: 0,
          total_decisions: 2,
          passed_decisions: 2,
          clamped_decisions: 0,
          escalated_decisions: 0,
          reason_counts: {},
          baseline_identical: true,
        },
        {
          id: "=cmd_case",
          passed: false,
          failures: ["-1+SUM(A1)"],
          framing_errors: 0,
          signature_errors: 0,
          unknown_msgid_count: 0,
          total_decisions: 2,
          passed_decisions: 1,
          clamped_decisions: 1,
          escalated_decisions: 0,
          reason_counts: { "+1_reason": 1 },
          baseline_identical: false,
        },
      ],
    };
    await uploadFiles([{ name: "triage-gate.json", body: formulaGate }]);
    await page.waitForFunction(() => document.querySelector("#audit-view")?.textContent?.includes("=cmd_case"));
    const gateExportGroupMeta = await page.evaluate(() => {
      const group = document.querySelector('#audit-view .audit-cli-actions[role="group"]');
      const status = document.querySelector("#audit-view .audit-action-status");
      const filterBar = document.querySelector("#audit-view .audit-filter-bar");
      return {
        groupAria: group?.getAttribute("aria-label"),
        hasJsonBtn: Boolean(group?.querySelector("#btn-export-gate-json")),
        hasCsvBtn: Boolean(group?.querySelector("#btn-export-gate-csv")),
        notInFilterBar: !filterBar?.querySelector("#btn-export-gate-json"),
        statusRole: status?.getAttribute("role"),
        statusLive: status?.getAttribute("aria-live"),
        statusAtomic: status?.getAttribute("aria-atomic"),
      };
    });
    assert.deepEqual(gateExportGroupMeta, {
      groupAria: "Export filtered policy gate cases",
      hasJsonBtn: true,
      hasCsvBtn: true,
      notInFilterBar: true,
      statusRole: "status",
      statusLive: "polite",
      statusAtomic: "true",
    });

    const pageStatusBeforeGateExport = await page.locator("#audit-status").textContent();
    await page.locator('#audit-view button[data-gate-filter="failed"]').click();
    const [gateJsonDl] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-export-gate-json").click(),
    ]);
    assert.equal(
      await page.evaluate(() => document.activeElement === document.querySelector("#btn-export-gate-json")),
      true,
      "Policy Gate JSON export click must retain focus on export button",
    );
    assert.equal(gateJsonDl.suggestedFilename(), "triage-gate.policy-gate.json");
    const gateJsonExport = JSON.parse(await readFile(await gateJsonDl.path(), "utf8"));
    assert.equal(gateJsonExport.schema, "follow-me-blackbox-gate-filtered-export/1");
    assert.equal(gateJsonExport.synthetic, true);
    assert.equal(gateJsonExport.flight_ready, false);
    assert.equal(gateJsonExport.filtered_cases_count, 1);
    assert.equal(gateJsonExport.cases[0].id, "=cmd_case");

    const [gateCsvDl] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-export-gate-csv").click(),
    ]);
    assert.equal(gateCsvDl.suggestedFilename(), "triage-gate.policy-gate.csv");
    const gateCsvText = await readFile(await gateCsvDl.path(), "utf8");
    const gateCsvLines = gateCsvText.split("\r\n").filter(Boolean);
    assert.equal(gateCsvLines.length, 2);
    assert.ok(gateCsvLines[1].startsWith("'=cmd_case,false,"), `expected formula-neutralized case ID, got: ${gateCsvLines[1]}`);
    assert.ok(gateCsvLines[1].includes("'+1_reason=1,'-1+SUM(A1)"), `expected formula-neutralized reason/failure, got: ${gateCsvLines[1]}`);
    assert.equal(
      await page.locator("#audit-status").textContent(),
      pageStatusBeforeGateExport,
      "Scoped inline Policy Gate export feedback must NOT clobber #audit-status",
    );
    assert.match(await page.locator("#audit-view .audit-action-status").textContent(), /Saved triage-gate\.policy-gate\.csv locally \(1 case\)\. Nothing was uploaded\./);

    // Changing Policy Gate filter clears stale inline gateExportStatus (collapsing margin/height while staying mounted) without clobbering #audit-status
    await page.locator('#audit-view button[data-gate-filter="all"]').click();
    assert.equal(await page.locator("#audit-view .audit-action-status").textContent(), "");
    const emptyGateStatusBox = await page.evaluate(() => {
      const el = document.querySelector("#audit-view .audit-action-status");
      const cs = getComputedStyle(el);
      return { display: cs.display, marginTop: cs.marginTop, height: el.getBoundingClientRect().height };
    });
    assert.notEqual(emptyGateStatusBox.display, "none", "Empty Policy Gate live region must remain mounted (display !== none)");
    assert.equal(emptyGateStatusBox.marginTop, "0px", "Policy Gate filter change must collapse stale gateExportStatus margin");
    assert.equal(emptyGateStatusBox.height, 0, "Empty Policy Gate live region must render at 0px height");
    assert.equal(await page.locator("#audit-status").textContent(), pageStatusBeforeGateExport, "Clearing Policy Gate inline status must not clobber #audit-status");

    // 8. Local 2-file compare upload + real Blob download + re-upload round-trip + Copy CLI command
    await uploadFiles([
      { name: "before.json", body: baselineObj },
      { name: "after.json", body: localAudit },
    ]);
    await page.waitForFunction((m) =>
      document.querySelector("#audit-view")?.textContent?.includes("Client-side 2-file compare") &&
      document.querySelector("#audit-view")?.textContent?.includes("follow_me.blackbox diff") &&
      document.querySelector("#btn-download-compare") !== null &&
      document.querySelector("#btn-copy-cli") !== null &&
      document.querySelector("#audit-view")?.textContent?.includes(m), marker,
    );

    const [compareDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#btn-download-compare").click(),
    ]);
    assert.equal(compareDownload.suggestedFilename(), "before-vs-after.diff.json");
    assert.match(
      await page.locator("#audit-status").textContent(),
      /Saved before-vs-after\.diff\.json locally from this tab\. Nothing was uploaded\./,
    );
    const downloadedPath = await compareDownload.path();
    assert.ok(downloadedPath, "expected browser download to produce a local temp file");
    const downloadedText = await readFile(downloadedPath, "utf8");
    const downloadedObj = JSON.parse(downloadedText);
    assert.equal(downloadedObj.schema, "follow-me-safety-audit-diff/1");
    assert.equal(Object.hasOwn(downloadedObj, "client_side_compare"), false);
    assert.equal(Object.keys(downloadedObj).length, 12);

    // Click Copy CLI command with clipboard permissions granted -> exact copied CLI text + notice
    await page.locator("#btn-copy-cli").click();
    await page.waitForFunction(() =>
      (document.querySelector("#audit-view .audit-action-status")?.textContent || "") ===
      "Copied blackbox diff CLI command to clipboard.",
    );
    const copiedCli = await page.evaluate(() => navigator.clipboard.readText());
    assert.equal(
      copiedCli,
      "PYTHONPATH=src python3 -m follow_me.blackbox diff before.json after.json --fail-on-diff --json",
    );

    // Blocked clipboard fallback renders graceful error notice
    await page.evaluate(() => {
      window.__origWriteText = navigator.clipboard.writeText.bind(navigator.clipboard);
      navigator.clipboard.writeText = () => Promise.reject(new Error("blocked"));
    });
    await page.locator("#btn-copy-cli").click();
    await page.waitForFunction(() =>
      document.querySelector("#audit-view .audit-action-status")?.classList.contains("error"),
    );
    assert.equal(
      await page.locator("#audit-view .audit-action-status").textContent(),
      "Clipboard copy was blocked by the browser; select the command above to copy.",
    );
    await page.evaluate(() => {
      if (window.__origWriteText) {
        navigator.clipboard.writeText = window.__origWriteText;
        delete window.__origWriteText;
      }
    });

    // Re-upload downloaded .diff.json back into audit.html and assert clean strict validation!
    await uploadFiles([{ name: compareDownload.suggestedFilename(), body: downloadedText }]);
    await page.waitForFunction((m) =>
      document.querySelector("#audit-status")?.textContent?.includes("Loaded local file before-vs-after.diff.json (follow-me-safety-audit-diff/1)") &&
      document.querySelector("#audit-view")?.textContent?.includes("DIVERGENT") &&
      !document.querySelector("#audit-view")?.textContent?.includes("Client-side 2-file compare") &&
      document.querySelector("#audit-view")?.textContent?.includes(m), marker,
    );

    // 9. Negative forbidden geo & privacy keys, duplicate-key smuggling, & malformed JSON rejected fail-closed
    for (const [fname, badBody, expectedPattern] of [
      ["bad-lat.json", { ...baselineObj, extra: { lat: 26.37 } }, /Forbidden geographic\/privacy key/i],
      ["bad-uid.json", { ...baselineObj, reason_counts: { uid: 1 } }, /Forbidden geographic\/privacy key/i],
      ["bad-epoch.json", { ...baselineObj, nested: [{ time_unix_usec: 1700000000 }] }, /Forbidden geographic\/privacy key/i],
      ["bad-dup-geo.json", '{"schema":"follow-me-safety-audit/1","lat":1.0,"lat":2.0}', /Forbidden geographic\/privacy key|Duplicate JSON key/i],
      ["bad-dup-key.json", '{"schema":"follow-me-safety-audit/1","flight_ready":true,"flight_ready":false}', /Duplicate JSON key/i],
      ["bad-syntax.json", "{not-json", /Invalid JSON/i],
    ]) {
      await page.evaluate(() => {
        const el = document.querySelector("#audit-status");
        el.textContent = "";
        el.classList.remove("error");
      });
      await uploadFiles([{ name: fname, body: badBody }]);
      await page.waitForFunction(() => document.querySelector("#audit-status").classList.contains("error"));
      const errMsg = await page.locator("#audit-status").textContent();
      assert.match(errMsg, /Rejected local file/);
      assert.match(errMsg, expectedPattern, `${fname}: unexpected error message: ${errMsg}`);
    }

    // 9b. Stress test SVG node cap (<= 600 circles per plot) & NaN-proof huge identical timestamps (2**53) + dropped_decisions UI
    const bigN = 900;
    const bigTs = 9007199254740992; // 2**53 where ts + 1 === ts in float64
    const bigDecisions = [];
    for (let i = 0; i < bigN; i += 1) {
      bigDecisions.push({
        seq: 51 + i,
        timestamp_s: bigTs,
        pose_en_m: { east_m: i * 0.01, north_m: (i % 10) * 0.1, heading_deg: 0.0 },
        altitude_m: 3.0 + (i % 5) * 0.1,
        raw_command: { yaw: 0, forward: 1, climb: 0 },
        safe_command: { yaw: 0, forward: 0, climb: 0 },
        clamped: true,
        kill_latched: false,
        reasons: i === bigN - 1 ? ["battery_rtl_escalation"] : ["geofence_radius"],
      });
    }
    const bigAudit = {
      schema: "follow-me-safety-audit/1",
      synthetic: true,
      flight_ready: false,
      record_decisions: true,
      max_decision_log: bigN,
      total_decisions: bigN + 50,
      passed_decisions: 0,
      clamped_decisions: bigN + 50,
      kill_latched_decisions: 5,
      retained_decisions: bigN,
      dropped_decisions: 50,
      reason_counts: { geofence_radius: bigN + 49, battery_rtl_escalation: 1, dropped_only_reason: 5 },
      escalation: {
        kill_latched: false,
        kill_cause: null,
        rtl_requested: false,
        land_requested: false,
        escalation_attempts: 0,
        escalation_confirmed: false,
        escalation_exhausted: false,
        escalation_last_ack_result: null,
      },
      decisions: bigDecisions,
    };
    await uploadFiles([{ name: "big-clamped.json", body: bigAudit }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-status")?.textContent?.includes("Loaded local file big-clamped.json") &&
      document.querySelectorAll("#audit-view svg.audit-svg").length === 2,
    );
    const svgStats = await page.evaluate(() => {
      const svgs = Array.from(document.querySelectorAll("#audit-view svg.audit-svg"));
      return svgs.map((el) => {
        const circles = Array.from(el.querySelectorAll("circle"));
        const keyboardMarkers = Array.from(el.querySelectorAll("circle.audit-marker"));
        const tabZeroCount = el.querySelectorAll('circle.audit-marker[tabindex="0"]').length;
        const polylines = Array.from(el.querySelectorAll("polyline"));
        const hasNaN =
          circles.some((c) => c.getAttribute("cx")?.includes("NaN") || c.getAttribute("cy")?.includes("NaN")) ||
          polylines.some((p) => p.getAttribute("points")?.includes("NaN"));
        return {
          circleCount: circles.length,
          keyboardMarkerCount: keyboardMarkers.length,
          tabZeroCount,
          ariaLabel: el.getAttribute("aria-label") || "",
          hasNaN,
        };
      });
    });
    assert.equal(svgStats.length, 2);
    for (const st of svgStats) {
      assert.ok(st.circleCount > 0 && st.circleCount <= 600, `expected <= 600 SVG circles, got ${st.circleCount}`);
      assert.ok(
        st.keyboardMarkerCount > 0 && st.keyboardMarkerCount <= 24,
        `expected 1..24 keyboard-focusable SVG markers (MAX_KEYBOARD_MARKERS), got ${st.keyboardMarkerCount}`,
      );
      assert.equal(st.tabZeroCount, 1, `big-clamped SVG must still expose exactly 1 roving tabindex="0", got ${st.tabZeroCount}`);
      assert.match(st.ariaLabel, /24 key markers focusable.*all 900 retained decisions appear in the table below/);
      assert.equal(st.hasNaN, false, "SVG attributes must never contain NaN");
    }
    assert.match(await page.locator("#audit-view").textContent(), /Escalated \(retained\)/);
    assert.match(await page.locator("#audit-view").textContent(), /In 900 retained rows/);
    assert.match(
      await page.locator("#audit-view").textContent(),
      /Bar totals reflect lifetime counts across 950 decisions; the decision table holds the 900 retained rows \(50 earlier rows dropped\)\./,
    );
    assert.equal(
      await page.locator('#audit-view button.audit-bar-btn[data-reason="dropped_only_reason"]').getAttribute("aria-label"),
      "Filter decisions by reason dropped_only_reason: 0 retained / 5 total",
    );
    assert.equal(
      await page.locator('#audit-view select.audit-reason-select option[value="dropped_only_reason"]').textContent(),
      "dropped_only_reason (0 retained / 5 total)",
    );
    await page.locator("#audit-view select.audit-reason-select").selectOption("dropped_only_reason");
    assert.equal(
      await page.locator("#audit-view tbody tr td").textContent(),
      'All 5 occurrence(s) of "dropped_only_reason" were in the 50 dropped earlier rows (not retained in this 900-row buffer).',
    );
    assert.equal(await page.locator("#audit-view .audit-page-bar").isHidden(), false);
    assert.equal(await page.locator("#audit-view .audit-page-btns").isHidden(), true);

    // Reset filter on big-clamped.json and verify renderAuditView() pagination (9 pages, persistent nodes, boundary focus shift, scrollTop reset)
    await page.locator("#audit-view button.audit-reset-btn").click();
    assert.equal(await page.locator('div[aria-label="Safety supervisor decisions table"] tbody tr').count(), 100);
    assert.equal(await page.locator("#audit-view .audit-page-btns").isHidden(), false);
    const auditPageSetup = await page.evaluate(() => {
      const wrap = document.querySelector('div[aria-label="Safety supervisor decisions table"]');
      const card = wrap.closest(".card");
      const btns = Array.from(card.querySelectorAll(".audit-page-btns button"));
      const summary = card.querySelector(".audit-page-bar [role='status']");
      window.__w25AuditPrev = btns[0];
      window.__w25AuditNext = btns[1];
      wrap.style.maxHeight = "180px";
      wrap.style.overflowY = "auto";
      wrap.scrollTop = 120;
      return {
        prevAria: btns[0].getAttribute("aria-label"),
        nextAria: btns[1].getAttribute("aria-label"),
        prevDisabled: btns[0].disabled,
        nextDisabled: btns[1].disabled,
        hasLiveStatus: Boolean(summary),
        scrollable: wrap.scrollHeight > wrap.clientHeight,
        preScrollTop: wrap.scrollTop,
      };
    });
    assert.equal(auditPageSetup.scrollable, true, "Paginated decisions table wrap must be scrollable before Next");
    assert.ok(auditPageSetup.preScrollTop > 0, `expected pre-Next scrollTop > 0, got ${auditPageSetup.preScrollTop}`);
    assert.deepEqual(
      {
        prevAria: auditPageSetup.prevAria,
        nextAria: auditPageSetup.nextAria,
        prevDisabled: auditPageSetup.prevDisabled,
        nextDisabled: auditPageSetup.nextDisabled,
        hasLiveStatus: auditPageSetup.hasLiveStatus,
      },
      {
        prevAria: "Previous page of Safety supervisor decisions table",
        nextAria: "Next page of Safety supervisor decisions table",
        prevDisabled: true,
        nextDisabled: false,
        hasLiveStatus: true,
      },
    );
    const auditNextBtn = page.locator('button[aria-label="Next page of Safety supervisor decisions table"]');
    const auditPrevBtn = page.locator('button[aria-label="Previous page of Safety supervisor decisions table"]');
    await auditNextBtn.focus();
    await auditNextBtn.click();
    assert.equal(
      await page.evaluate(() => document.querySelector('div[aria-label="Safety supervisor decisions table"]').scrollTop),
      0,
      "Clicking Next must reset scrollTop to 0",
    );
    for (let step = 1; step < 8; step += 1) {
      await auditNextBtn.click();
    }
    const auditAtEnd = await page.evaluate(() => {
      const wrap = document.querySelector('div[aria-label="Safety supervisor decisions table"]');
      const btns = Array.from(wrap.closest(".card").querySelectorAll(".audit-page-btns button"));
      wrap.scrollTop = 120;
      return {
        samePrevNode: btns[0] === window.__w25AuditPrev,
        sameNextNode: btns[1] === window.__w25AuditNext,
        prevDisabled: btns[0].disabled,
        nextDisabled: btns[1].disabled,
        focusedPrev: document.activeElement === btns[0],
        prePrevScrollTop: wrap.scrollTop,
        summaryText: wrap.closest(".card").querySelector(".audit-page-bar [role='status']").textContent,
      };
    });
    assert.equal(auditAtEnd.samePrevNode, true);
    assert.equal(auditAtEnd.sameNextNode, true);
    assert.equal(auditAtEnd.prevDisabled, false);
    assert.equal(auditAtEnd.nextDisabled, true);
    assert.equal(auditAtEnd.focusedPrev, true, "renderAuditView() pagination must shift focus from disabled Next to Prev");
    assert.ok(auditAtEnd.prePrevScrollTop > 0, `expected pre-Prev scrollTop > 0, got ${auditAtEnd.prePrevScrollTop}`);
    assert.match(auditAtEnd.summaryText, /page 9\/9/);

    await auditPrevBtn.click();
    assert.equal(
      await page.evaluate(() => document.querySelector('div[aria-label="Safety supervisor decisions table"]').scrollTop),
      0,
      "Clicking Prev must reset scrollTop to 0",
    );
    for (let step = 1; step < 8; step += 1) {
      await auditPrevBtn.click();
    }
    const auditAtStart = await page.evaluate(() => {
      const wrap = document.querySelector('div[aria-label="Safety supervisor decisions table"]');
      const btns = Array.from(wrap.closest(".card").querySelectorAll(".audit-page-btns button"));
      const res = {
        samePrevNode: btns[0] === window.__w25AuditPrev,
        sameNextNode: btns[1] === window.__w25AuditNext,
        prevDisabled: btns[0].disabled,
        nextDisabled: btns[1].disabled,
        focusedNext: document.activeElement === btns[1],
        scrollTop: wrap.scrollTop,
      };
      wrap.style.maxHeight = "";
      wrap.style.overflowY = "";
      delete window.__w25AuditPrev;
      delete window.__w25AuditNext;
      return res;
    });
    assert.deepEqual(auditAtStart, {
      samePrevNode: true,
      sameNextNode: true,
      prevDisabled: true,
      nextDisabled: false,
      focusedNext: true,
      scrollTop: 0,
    });

    // 9c. Stress test paginated inspect parameter table (150 params -> 100 rows on page 1) + incomplete STATUSTEXT notice
    const manyParamsInspect = JSON.parse(JSON.stringify(inspectObj));
    manyParamsInspect.adapter_diagnostics.statustext_incomplete_dropped = 2;
    manyParamsInspect.statustexts = [
      ...manyParamsInspect.statustexts,
      { t_s: 12.5, severity: 12, text: "VENDOR_SEV12_CUSTOM", chunk_count: 1 },
    ];
    manyParamsInspect.parameters = {};
    for (let i = 0; i < 150; i += 1) {
      manyParamsInspect.parameters[`PARAM_${String(i).padStart(3, "0")}`] = {
        value: i === 1 ? 14.399999618530273 : i * 0.5,
        type: 9,
        index: i,
        count: 150,
      };
    }
    await uploadFiles([{ name: "many-params.json", body: manyParamsInspect }]);
    await page.waitForFunction(() =>
      document.querySelector("#audit-status")?.textContent?.includes("Loaded local file many-params.json") &&
      document.querySelector('div[aria-label="Parameter readback table"] tbody tr') !== null,
    );
    assert.match(
      await page.locator("#audit-view").textContent(),
      /2 incomplete multi-chunk STATUSTEXT entries dropped before completion\./,
    );
    const paramRowsPage1 = await page.locator('div[aria-label="Parameter readback table"] tbody tr').count();
    assert.equal(paramRowsPage1, 100, `expected 100 paginated parameter rows on page 1, got ${paramRowsPage1}`);

    // Formatted 3-decimal parameter value search ("14.400" matches PARAM_001 = 14.399999618530273)
    await page.locator('#audit-view input[aria-label="Search parameters"]').fill("14.400");
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 1);
    assert.match(await page.locator('div[aria-label="Parameter readback table"] tbody tr').textContent(), /PARAM_001/);
    assert.match(await page.locator('div[aria-label="Parameter readback table"] tbody tr').textContent(), /14\.400/);
    await page.locator("#audit-view button.audit-param-reset").click();
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 100);

    // STATUSTEXT "All severities" (value="") shows uint8 severity 12 (and pure helper keeps severity: null & 12),
    // while numeric severity cap ("4") filters them out.
    const stTableLoc = page.locator('div[aria-label="STATUSTEXT log"] tbody');
    assert.equal(await page.locator('#audit-view select[aria-label="Filter STATUSTEXT by severity"]').inputValue(), "");
    assert.match(await stTableLoc.textContent(), /VENDOR_SEV12_CUSTOM/);
    assert.match(await stTableLoc.textContent(), /SEV 12/);
    await page.locator('#audit-view select[aria-label="Filter STATUSTEXT by severity"]').selectOption("4");
    assert.doesNotMatch(await stTableLoc.textContent(), /VENDOR_SEV12_CUSTOM/);
    await page.locator("#audit-view button.audit-statustext-reset").click();
    assert.match(await stTableLoc.textContent(), /VENDOR_SEV12_CUSTOM/);
    const browserStHelperCheck = await page.evaluate(async () => {
      const { filterInspectStatustexts } = await import("/assets/audit-files.js");
      const sample = [
        { t_s: 1.0, severity: 3, text: "ERR_ROW", chunk_count: 1 },
        { t_s: 2.0, severity: 12, text: "SEV12_ROW", chunk_count: 1 },
        { t_s: 3.0, severity: null, text: "NULL_SEV_ROW", chunk_count: 1 },
      ];
      return {
        allCount: filterInspectStatustexts(sample, { maxSeverity: null }).length,
        cap4Count: filterInspectStatustexts(sample, { maxSeverity: 4 }).length,
      };
    });
    assert.deepEqual(browserStHelperCheck, { allCount: 3, cap4Count: 1 });

    // Persistent Prev/Next pagination button focus retention (forward to page 2 -> Prev, backward to page 1 -> Next)
    const paramPageCheck = await page.evaluate(() => {
      const card = document.querySelector('div[aria-label="Parameter readback table"]')?.closest(".card");
      const btns = Array.from(card.querySelectorAll(".audit-page-btns button"));
      window.__w25ParamPrev = btns[0];
      window.__w25ParamNext = btns[1];
      return {
        count: btns.length,
        prevDisabled: btns[0]?.disabled,
        nextDisabled: btns[1]?.disabled,
      };
    });
    assert.equal(paramPageCheck.count, 2);
    assert.equal(paramPageCheck.prevDisabled, true);
    assert.equal(paramPageCheck.nextDisabled, false);

    await page.evaluate(() => window.__w25ParamNext.focus());
    await page.locator('div[aria-label="Parameter readback table"] + .audit-page-bar .audit-page-btns button:nth-child(2)').click();
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 50);
    const afterNext = await page.evaluate(() => {
      const card = document.querySelector('div[aria-label="Parameter readback table"]')?.closest(".card");
      const btns = Array.from(card.querySelectorAll(".audit-page-btns button"));
      return {
        samePrevNode: btns[0] === window.__w25ParamPrev,
        sameNextNode: btns[1] === window.__w25ParamNext,
        prevDisabled: btns[0].disabled,
        nextDisabled: btns[1].disabled,
        focusedPrev: document.activeElement === btns[0],
      };
    });
    assert.deepEqual(afterNext, {
      samePrevNode: true,
      sameNextNode: true,
      prevDisabled: false,
      nextDisabled: true,
      focusedPrev: true,
    });

    await page.locator('div[aria-label="Parameter readback table"] + .audit-page-bar .audit-page-btns button:nth-child(1)').click();
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 100);
    const afterPrev = await page.evaluate(() => {
      const card = document.querySelector('div[aria-label="Parameter readback table"]')?.closest(".card");
      const btns = Array.from(card.querySelectorAll(".audit-page-btns button"));
      const res = {
        samePrevNode: btns[0] === window.__w25ParamPrev,
        sameNextNode: btns[1] === window.__w25ParamNext,
        prevDisabled: btns[0].disabled,
        nextDisabled: btns[1].disabled,
        focusedNext: document.activeElement === btns[1],
      };
      delete window.__w25ParamPrev;
      delete window.__w25ParamNext;
      return res;
    });
    assert.deepEqual(afterPrev, {
      samePrevNode: true,
      sameNextNode: true,
      prevDisabled: true,
      nextDisabled: false,
      focusedNext: true,
    });

    // Inspect parameter search + Reset filters focus retention & .audit-page-btns / .audit-page-bar [hidden] visibility
    const paramPageBar = page.locator('div[aria-label="Parameter readback table"] + .audit-page-bar');
    const paramPageBtns = page.locator('div[aria-label="Parameter readback table"] + .audit-page-bar .audit-page-btns');
    assert.equal(await paramPageBar.isHidden(), false);
    assert.equal(await paramPageBtns.isHidden(), false);
    assert.equal(await page.locator("#audit-view button.audit-param-reset").isHidden(), true);
    await page.locator('#audit-view input[aria-label="Search parameters"]').fill("PARAM_14");
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 10);
    assert.equal(await paramPageBar.isHidden(), false, "filtered <=100-row parameter table must keep summary bar visible");
    assert.equal(await paramPageBtns.isHidden(), true, "filtered <=100-row parameter table must hide Prev/Next buttons");
    assert.equal(await page.locator("#audit-view button.audit-param-reset").isHidden(), false);
    await page.locator("#audit-view button.audit-param-reset").click();
    assert.equal(
      await page.evaluate(() =>
        document.activeElement === document.querySelector('#audit-view input[aria-label="Search parameters"]'),
      ),
      true,
      "Inspect parameter Reset filters must move focus to search input before hiding",
    );
    assert.equal(await page.locator('#audit-view input[aria-label="Search parameters"]').inputValue(), "");
    assert.equal(await page.locator("#audit-view button.audit-param-reset").isHidden(), true);
    assert.equal(await page.locator('div[aria-label="Parameter readback table"] tbody tr').count(), 100);
    assert.equal(await paramPageBar.isHidden(), false);
    assert.equal(await paramPageBtns.isHidden(), false, "resetting back to 150 params must show Prev/Next buttons again");

    // Re-load local audit with marker so we verify #forget-audit synchronously wipes DOM
    await uploadFiles([{ name: "local-audit-final.json", body: localAudit }]);
    await page.waitForFunction((m) =>
      document.querySelector("#audit-view")?.textContent?.includes(m) &&
      !document.querySelector("#forget-audit").hidden, marker,
    );

    // 10. #forget-audit synchronously wipes local DOM before async restore, hides button, moves focus, removes marker
    const syncAfterForget = await page.evaluate(() => {
      document.querySelector("#forget-audit").click();
      return {
        viewText: document.querySelector("#audit-view").textContent,
        hidden: document.querySelector("#forget-audit").hidden,
        focusedBaseline: document.activeElement === document.querySelector("#btn-ex-baseline"),
      };
    });
    assert.equal(syncAfterForget.viewText, "", "#forget-audit must wipe local DOM synchronously");
    assert.equal(syncAfterForget.hidden, true);
    assert.equal(syncAfterForget.focusedBaseline, true, "#forget-audit must move focus to #btn-ex-baseline");
    await page.waitForFunction((m) =>
      document.querySelector("#forget-audit").hidden === true &&
      document.querySelector("#btn-ex-baseline").getAttribute("aria-pressed") === "true" &&
      document.querySelector("#audit-view")?.textContent?.includes("follow-me-safety-audit/1") &&
      !document.body.innerText.includes(m), marker,
    );

    // Verify audit.html made zero vendor requests
    assert.equal(
      auditRequests.some(([, path]) => path.startsWith("/assets/vendor/")),
      false,
      `audit.html must not load vendored libraries: ${JSON.stringify(auditRequests)}`,
    );

    // 11. 0px horizontal overflow, computed WCAG 2.1 AA contrast (>= 4.5:1), & skip-link checks across ALL 7 pages x light & dark!
    trackingAuditOnly = false;
    const overflowChecks = [];
    const contrastChecks = [];
    const skipLinkChecks = [];
    const CONTRAST_SELECTORS = [
      "a:not(.skip-link)",
      ".explore .card h3",
      ".btn-primary",
      ".scenario-page .btn.primary",
      ".console-kicker",
      ".view-badge",
      "#event-table .event-kind",
    ];
    for (const pageName of ALL_PAGES) {
      await page.goto(`${base}/${pageName}`, { waitUntil: "networkidle" });
      if (pageName === "audit.html") {
        await page.waitForFunction(() => document.querySelectorAll("#audit-view svg.audit-svg").length === 2);
      } else if (pageName === "scenario.html") {
        await page.waitForFunction(() => document.querySelectorAll("#event-table tbody tr").length > 0);
      } else if (pageName === "costs.html") {
        await page.waitForFunction(() => document.querySelectorAll("#pass-chart .pass-row").length > 0);
      } else if (pageName === "replay.html") {
        await page.waitForFunction(() => document.querySelectorAll("#tick-table tbody tr").length > 0);
      } else if (pageName === "parts.html") {
        await page.waitForFunction(() => document.querySelectorAll("#part-tabs .part-tab-btn").length > 0);
      } else if (pageName === "camera.html") {
        await page.waitForFunction(() => document.querySelectorAll("#colab-detector-table tbody tr").length === 6);
        const camTableWrap = await page.evaluate(() => {
          const wrap = document.querySelector("#colab-benchmarks-section .table-wrap");
          return {
            exists: Boolean(wrap),
            tabindex: wrap?.getAttribute("tabindex"),
            role: wrap?.getAttribute("role"),
            ariaLabelledBy: wrap?.getAttribute("aria-labelledby"),
            rows: document.querySelectorAll("#colab-detector-table tbody tr").length,
          };
        });
        assert.deepEqual(camTableWrap, {
          exists: true,
          tabindex: "0",
          role: "region",
          ariaLabelledBy: "colab-benchmarks-title",
          rows: 6,
        });
      }

      if (pageName === "costs.html") {
        // #pass-status must start empty on initial load (no unsolicited screen-reader announcement)
        assert.equal(await page.locator("#pass-status").textContent(), "");
      } else if (pageName === "replay.html") {
        // #tick-status must start empty on initial load
        assert.equal(await page.locator("#tick-status").textContent(), "");
      }

      // Monotonic heading hierarchy (starts at h1; never jumps > +1 level, e.g. h1 -> h3) across all 7 rendered pages
      const headingLevels = await page.evaluate(() =>
        Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, h6")).map((el) => Number(el.tagName.slice(1))),
      );
      assert.ok(headingLevels.length >= 1 && headingLevels[0] === 1, `${pageName}: expected rendered h1 first, got ${JSON.stringify(headingLevels)}`);
      for (let hi = 1; hi < headingLevels.length; hi += 1) {
        assert.ok(
          headingLevels[hi] <= headingLevels[hi - 1] + 1,
          `${pageName}: skipped heading level h${headingLevels[hi - 1]} -> h${headingLevels[hi]} in ${JSON.stringify(headingLevels)}`,
        );
      }

      // Skip-link focus visibility and activation moving focus/scroll to #main-content
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.evaluate(() => document.documentElement.dataset.theme = "light");
      const skipLoc = page.locator("a.skip-link");
      assert.equal(await skipLoc.getAttribute("href"), "#main-content", `${pageName}: skip-link href`);
      await skipLoc.focus();
      const skipBox = await skipLoc.boundingBox();
      assert.ok(
        skipBox && skipBox.width >= 40 && skipBox.height >= 20 && skipBox.x >= 0 && skipBox.y >= 0,
        `${pageName}: focused skip-link must be visible in viewport, got ${JSON.stringify(skipBox)}`,
      );
      await skipLoc.press("Enter");
      await page.waitForFunction(() => window.location.hash === "#main-content");
      const afterSkip = await page.evaluate(() => {
        const main = document.querySelector("#main-content");
        const rect = main ? main.getBoundingClientRect() : null;
        return {
          hash: window.location.hash,
          hasMain: Boolean(main),
          mainInView: Boolean(rect && rect.top >= -4 && rect.top < window.innerHeight),
          mainMatchesTarget: Boolean(main && main.matches(":target")),
        };
      });
      assert.equal(afterSkip.hash, "#main-content", `${pageName}: skip-link activation must target #main-content`);
      assert.equal(afterSkip.hasMain, true, `${pageName}: missing #main-content`);
      assert.equal(afterSkip.mainInView, true, `${pageName}: #main-content must be scrolled into view`);
      assert.equal(afterSkip.mainMatchesTarget, true, `${pageName}: #main-content must match :target`);
      skipLinkChecks.push(pageName);

      // Computed WCAG 2.1 AA contrast (>= 4.5:1) in BOTH light & dark themes at desktop viewport
      for (const theme of THEMES) {
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
        const pageContrast = await page.evaluate((selectors) => {
          function parseRgba(cssColor) {
            if (!cssColor || cssColor === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
            const m = /^rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/i.exec(cssColor);
            if (m) {
              const alpha = m[4] === undefined ? 1 : m[4].endsWith("%") ? Number(m[4].slice(0, -1)) / 100 : Number(m[4]);
              return { r: Number(m[1]), g: Number(m[2]), b: Number(m[3]), a: alpha };
            }
            const srgb = /^color\(\s*srgb\s+([\d.+-]+)\s+([\d.+-]+)\s+([\d.+-]+)(?:\s*\/\s*([\d.+-]+%?))?\s*\)$/i.exec(cssColor);
            if (srgb) {
              const alpha = srgb[4] === undefined ? 1 : srgb[4].endsWith("%") ? Number(srgb[4].slice(0, -1)) / 100 : Number(srgb[4]);
              return {
                r: Math.max(0, Math.min(255, Number(srgb[1]) * 255)),
                g: Math.max(0, Math.min(255, Number(srgb[2]) * 255)),
                b: Math.max(0, Math.min(255, Number(srgb[3]) * 255)),
                a: alpha,
              };
            }
            return null;
          }
          function compositeOver(fg, bg) {
            const a = fg.a + bg.a * (1 - fg.a);
            if (a === 0) return { r: 0, g: 0, b: 0, a: 0 };
            return {
              r: (fg.r * fg.a + bg.r * bg.a * (1 - fg.a)) / a,
              g: (fg.g * fg.a + bg.g * bg.a * (1 - fg.a)) / a,
              b: (fg.b * fg.a + bg.b * bg.a * (1 - fg.a)) / a,
              a,
            };
          }
          function relLum(rgb) {
            const lin = [rgb.r, rgb.g, rgb.b].map((c) => {
              const s = c / 255;
              return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
            });
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
          }
          function contrastRatio(c1, c2) {
            const l1 = relLum(c1);
            const l2 = relLum(c2);
            const hi = Math.max(l1, l2);
            const lo = Math.min(l1, l2);
            return (hi + 0.05) / (lo + 0.05);
          }
          function effectiveBackground(el) {
            const layers = [];
            let cur = el;
            while (cur && cur.nodeType === 1) {
              const rawBg = getComputedStyle(cur).backgroundColor;
              const bg = parseRgba(rawBg);
              if (!bg) {
                throw new Error(`Unparsed non-transparent backgroundColor: ${rawBg}`);
              }
              if (bg.a > 0) layers.push(bg);
              cur = cur.parentElement;
            }
            const base = document.documentElement.dataset.theme === "dark"
              ? { r: 13, g: 13, b: 13, a: 1 }
              : { r: 249, g: 249, b: 247, a: 1 };
            let out = base;
            for (let i = layers.length - 1; i >= 0; i -= 1) {
              out = compositeOver(layers[i], out);
            }
            return out;
          }
          const results = [];
          for (const sel of selectors) {
            const els = Array.from(document.querySelectorAll(sel));
            for (const el of els) {
              const cs = getComputedStyle(el);
              if (cs.display === "none" || cs.visibility === "hidden") continue;
              const rect = el.getBoundingClientRect();
              if (rect.width === 0 || rect.height === 0) continue;
              const fgRaw = parseRgba(cs.color);
              if (!fgRaw) {
                throw new Error(`Unparsed foreground color for "${sel}": ${cs.color}`);
              }
              const bg = effectiveBackground(el);
              const fg = fgRaw.a < 1 ? compositeOver(fgRaw, bg) : fgRaw;
              const ratio = contrastRatio(fg, bg);
              results.push({
                selector: sel,
                text: (el.textContent || "").trim().slice(0, 40),
                ratio: Number(ratio.toFixed(2)),
              });
            }
          }
          return results;
        }, CONTRAST_SELECTORS);
        for (const item of pageContrast) {
          assert.ok(
            item.ratio >= 4.5,
            `WCAG AA contrast failure (${item.ratio}:1 < 4.5:1) for "${item.selector}" (${item.text}) on ${pageName} (${theme})`,
          );
          contrastChecks.push({ page: pageName, theme, ...item });
        }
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

      // Page-specific keyboard scrolling, focus restoration, dynamic table regions & live-region checks
      if (pageName === "costs.html") {
        await page.setViewportSize({ width: 1280, height: 900 });
        const passDetailWrap = await page.evaluate(() => {
          const wrap = document.querySelector("#pass-detail .table-wrap");
          return {
            exists: Boolean(wrap),
            tabindex: wrap?.getAttribute("tabindex"),
            role: wrap?.getAttribute("role"),
            ariaLabel: wrap?.getAttribute("aria-label"),
          };
        });
        assert.deepEqual(passDetailWrap, {
          exists: true,
          tabindex: "0",
          role: "region",
          ariaLabel: "Items in this pass",
        });

        const passOptions = await page.evaluate(() =>
          Array.from(document.querySelectorAll("#pass-select option")).map((o) => ({
            value: o.value,
            label: o.textContent,
          })),
        );
        const currentVal = await page.locator("#pass-select").inputValue();
        const otherOpt = passOptions.find((o) => o.value !== currentVal);
        assert.ok(otherOpt, "costs.html must expose at least two pass options");
        await page.locator("#pass-select").selectOption(otherOpt.value);
        const statusText = await page.locator("#pass-status").textContent();
        assert.ok(statusText.includes(otherOpt.label), `expected #pass-status to include pass name, got: ${statusText}`);
        assert.match(statusText, /\$[\d,]+/, `expected #pass-status to include price range, got: ${statusText}`);
        assert.match(statusText, /budget/i, `expected #pass-status to include budget status, got: ${statusText}`);
        assert.equal(statusText.includes("undefined"), false, `#pass-status must never contain "undefined": ${statusText}`);

        // Deterministically click a DIFFERENT .pass-row than the currently selected pass
        const beforeRowVal = await page.locator("#pass-select").inputValue();
        const diffRowBtn = page.locator(`#pass-chart button.pass-row:not([data-pass-id="${beforeRowVal}"])`).first();
        const diffPassId = await diffRowBtn.getAttribute("data-pass-id");
        assert.ok(diffPassId && diffPassId !== beforeRowVal, "expected a distinct .pass-row button");
        await diffRowBtn.click();
        assert.equal(
          await page.evaluate((id) =>
            document.activeElement?.matches("button.pass-row") && document.activeElement?.dataset.passId === id,
          diffPassId),
          true,
          "costs.html .pass-row selection must restore focus to the matching rebuilt .pass-row button",
        );
        const clickedLabel = passOptions.find((o) => o.value === diffPassId)?.label || "";
        assert.ok(
          (await page.locator("#pass-status").textContent()).includes(clickedLabel),
          "clicking a distinct .pass-row must update #pass-status",
        );

        // Deterministically select a pass with a base pass (non-baseline pass) and verify 'Changes Pass N' link focus + landmark
        const passWithBase = passOptions.find((o) => o.value !== passOptions[0].value);
        assert.ok(passWithBase, "costs.html must include at least one pass derived from a base pass");
        await page.locator("#pass-select").selectOption(passWithBase.value);
        const baseLink = page.locator("#pass-detail a").first();
        assert.equal(await baseLink.count(), 1, `expected 'Changes Pass N' link for ${passWithBase.value}`);
        await baseLink.click();
        const detailFocusInfo = await page.evaluate(() => {
          const detail = document.querySelector("#pass-detail");
          const heading = document.querySelector("#pass-detail-title");
          return {
            focusedDetail: document.activeElement === detail,
            role: detail?.getAttribute("role"),
            ariaLabelledby: detail?.getAttribute("aria-labelledby"),
            headingText: heading?.textContent?.trim() || "",
          };
        });
        assert.equal(detailFocusInfo.focusedDetail, true, "costs.html 'Changes Pass N' link must focus #pass-detail");
        assert.equal(detailFocusInfo.role, "region");
        assert.equal(detailFocusInfo.ariaLabelledby, "pass-detail-title");
        assert.ok(detailFocusInfo.headingText.length > 0, "#pass-detail-title must have non-empty text");
      } else if (pageName === "replay.html") {
        await page.setViewportSize({ width: 1280, height: 900 });
        const replayDynWrap = await page.evaluate(() => {
          const wrap = document.querySelector("#tick-panel .table-wrap");
          return {
            exists: Boolean(wrap),
            tabindex: wrap?.getAttribute("tabindex"),
            role: wrap?.getAttribute("role"),
            ariaLabel: wrap?.getAttribute("aria-label"),
          };
        });
        assert.deepEqual(replayDynWrap, {
          exists: true,
          tabindex: "0",
          role: "region",
          ariaLabel: "Current tick sources table",
        });

        const startCount = await page.locator("#tick-count").textContent();
        const tickDetails = page.locator("details:has(#tick-table)");
        const tickSummary = tickDetails.locator("summary");
        await tickSummary.focus();
        await tickSummary.press(" ");
        assert.equal(await tickDetails.evaluate((el) => el.open), true, "Space on <summary> must open <details>");
        assert.equal(await page.locator("#btn-play").getAttribute("aria-pressed"), "false");

        const tableWrap = tickDetails.locator(".table-wrap");
        await tableWrap.focus();
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press(" ");
        assert.equal(await page.locator("#tick-count").textContent(), startCount, "ArrowRight inside .table-wrap must not scrub replay timeline");
        assert.equal(await page.locator("#btn-play").getAttribute("aria-pressed"), "false", "Space inside .table-wrap must not toggle replay playback");

        // Positive global ArrowRight shortcut + Alt+ArrowRight non-hijack + #tick-status clear on non-announced seek
        await page.evaluate(() => document.activeElement?.blur());
        await page.keyboard.press("Alt+ArrowRight");
        assert.equal(await page.locator("#tick-count").textContent(), startCount, "Alt+ArrowRight must not advance replay timeline");
        await page.keyboard.press("ArrowRight");
        const afterArrowCount = await page.locator("#tick-count").textContent();
        assert.notEqual(afterArrowCount, startCount, "Global ArrowRight must advance replay timeline");
        assert.match(await page.locator("#tick-status").textContent(), /^Tick \d+ of \d+, t = /);

        // Non-announced scrub clears stale #tick-status announcement
        await page.evaluate(() => {
          const scrub = document.querySelector("#scrub");
          scrub.value = "0";
          scrub.dispatchEvent(new Event("input", { bubbles: true }));
        });
        assert.equal(await page.locator("#tick-status").textContent(), "", "Non-announced scrub must clear stale #tick-status");

        await page.locator("#btn-next").click();
        assert.notEqual(await page.locator("#tick-count").textContent(), startCount);
        assert.match(await page.locator("#tick-status").textContent(), /^Tick \d+ of \d+, t = /);
      } else if (pageName === "scenario.html") {
        await page.setViewportSize({ width: 1280, height: 900 });
        const beforeFrame = await page.locator("#timeline").inputValue();
        const eventWrap = page.locator(".event-table-wrap");
        await eventWrap.focus();
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press(" ");
        assert.equal(await page.locator("#timeline").inputValue(), beforeFrame, "ArrowRight inside .table-wrap must not scrub scenario timeline");
        assert.equal(await page.locator("#btn-play").getAttribute("aria-pressed"), "false", "Space inside .table-wrap must not toggle scenario playback");

        // Positive global ArrowRight shortcut + Alt+ArrowRight non-hijack on scenario.html
        await page.evaluate(() => document.activeElement?.blur());
        await page.keyboard.press("Alt+ArrowRight");
        assert.equal(await page.locator("#timeline").inputValue(), beforeFrame, "Alt+ArrowRight must not advance scenario timeline");
        await page.keyboard.press("ArrowRight");
        assert.notEqual(await page.locator("#timeline").inputValue(), beforeFrame, "Global ArrowRight must advance scenario timeline");
      }
    }
    for (const reqSel of CONTRAST_SELECTORS) {
      assert.ok(
        contrastChecks.some((c) => c.selector === reqSel),
        `Contrast selector "${reqSel}" matched zero visible elements across all pages`,
      );
    }

    // Also verify tablet (600x900) & mobile (390x844) light & dark overflow on audit.html Inspect, Diff, Policy Gate, and 2-file compare views!
    await page.goto(`${base}/audit.html`, { waitUntil: "networkidle" });
    let extraLayoutChecks = 0;
    for (const vp of [
      { width: 600, height: 900 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(vp);
      for (const [btnSel, schemaText] of [
        ["#btn-ex-inspect", "follow-me-mavlink-inspect/1"],
        ["#btn-ex-diff", "follow-me-safety-audit-diff/1"],
        ["#btn-ex-gate", "follow-me-blackbox-gate/1"],
      ]) {
        await page.locator(btnSel).click();
        await page.waitForFunction((s) => document.querySelector("#audit-view")?.textContent?.includes(s), schemaText);
        for (const theme of THEMES) {
          await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
          const ov = await page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth));
          assert.equal(ov, 0, `${vp.width}x${vp.height} overflow (${ov}px) on audit.html ${schemaText} (${theme})`);
          extraLayoutChecks += 1;
        }
      }
      await uploadFiles([
        { name: "before.json", body: baselineObj },
        { name: "after.json", body: localAudit },
      ]);
      await page.waitForFunction(() => document.querySelector("#btn-download-compare") !== null);
      for (const theme of THEMES) {
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
        const ov = await page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth));
        assert.equal(ov, 0, `${vp.width}x${vp.height} overflow (${ov}px) on audit.html 2-file compare (${theme})`);
        extraLayoutChecks += 1;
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
          skipLinkPagesChecked: skipLinkChecks.length,
          contrastChecksPassed: contrastChecks.length,
          minContrastRatio: Math.min(...contrastChecks.map((c) => c.ratio)),
          layoutChecksPassed: overflowChecks.length + extraLayoutChecks,
          desktopCaseIdsSingleLine: gateCaseLineCounts.length,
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
