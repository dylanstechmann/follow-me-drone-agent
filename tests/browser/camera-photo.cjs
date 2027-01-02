"use strict";
// Offline browser E2E test for camera.html photo mode against real vendored
// onnxruntime-web + YOLOX-Nano + js-aruco2 + Pyodide (camera_view.py),
// live FOV re-evaluation on a loaded photo, malformed-image rejection & recovery,
// non-vendored disabled controls, and zero external requests.
// Usage: PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome node tests/browser/camera-photo.cjs [_site] [receipt.json]
const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, writeFile } = require("node:fs/promises");
const { resolve, extname, sep } = require("node:path");
const { createHash } = require("node:crypto");
const { deflateSync } = require("node:zlib");

const root = resolve(process.argv[2] || "_site");
const types = {
  ".html": "text/html",
  ".js": "application/javascript",
  ".mjs": "application/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".wasm": "application/wasm",
  ".zip": "application/zip",
  ".py": "text/plain",
  ".txt": "text/plain",
  ".onnx": "application/octet-stream",
  ".stl": "model/stl",
};

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let c = i;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    table[i] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let c = 0xffffffff;
  for (let i = 0; i < buffer.length; i += 1) {
    c = CRC_TABLE[(c ^ buffer[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBytes = Buffer.from(type, "ascii");
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBytes, data])), 0);
  return Buffer.concat([len, typeBytes, data, crcBuf]);
}

function makeSyntheticPng(width, height, bgRgb = [196, 212, 228], boxRgb = [42, 120, 214]) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // 8-bit depth
  ihdr[9] = 2; // RGB
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const rowStride = 1 + width * 3;
  const raw = Buffer.alloc(rowStride * height);
  const x0 = Math.floor(width * 0.35);
  const x1 = Math.floor(width * 0.65);
  const y0 = Math.floor(height * 0.2);
  const y1 = Math.floor(height * 0.85);
  for (let y = 0; y < height; y += 1) {
    const rowOff = y * rowStride;
    raw[rowOff] = 0; // filter None
    for (let x = 0; x < width; x += 1) {
      const rgb = (x >= x0 && x <= x1 && y >= y0 && y <= y1) ? boxRgb : bgRgb;
      const px = rowOff + 1 + x * 3;
      raw[px] = rgb[0];
      raw[px + 1] = rgb[1];
      raw[px + 2] = rgb[2];
    }
  }
  const idat = deflateSync(raw);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    pngChunk("IHDR", ihdr),
    pngChunk("IDAT", idat),
    pngChunk("IEND", Buffer.alloc(0)),
  ]);
}

const bad = [];
const requests = [];
const pageErrors = [];
const consoleErrors = [];
const cameraWorkerEvents = [];
const followWorkerEvents = [];
const hashes = {};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    let relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "camera.html";
    let forceNoVendor = false;
    if (relative.startsWith("no-vendor/")) {
      forceNoVendor = true;
      relative = relative.slice("no-vendor/".length) || "camera.html";
    }
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      bad.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    let body = await readFile(file);
    if (forceNoVendor && relative === "data/build.json") {
      const parsed = JSON.parse(body.toString("utf8"));
      body = Buffer.from(JSON.stringify({ ...parsed, camera: false, python: false }));
    } else {
      hashes[relative] = createHash("sha256").update(body).digest("hex");
    }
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
  await new Promise((resolveListen) => server.listen(0, "127.0.0.1", resolveListen));
  const base = `http://127.0.0.1:${server.address().port}`;
  let browser;
  try {
    const build = JSON.parse(await readFile(resolve(root, "data/build.json"), "utf8"));
    assert.equal(build.camera, true, "The offline fixture build must include camera libraries (--vendor)");
    assert.equal(build.python, true, "The offline fixture build must include Pyodide (--vendor)");

    browser = await chromium.launch({ executablePath: process.env.CHROME || chromium.executablePath() });
    const context = await browser.newContext({ serviceWorkers: "block" });
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.protocol === "blob:" || url.protocol === "data:") {
        return route.continue();
      }
      requests.push([req.method(), url.pathname]);
      if (url.origin !== base || req.method() !== "GET" || url.search || req.postData()) {
        bad.push([req.method(), req.url()]);
        return route.abort();
      }
      return route.continue();
    });

    await context.addInitScript(() => {
      const NativeWorker = window.Worker;
      window.__cameraWorkerInstantiations = 0;
      window.__followWorkerInstantiations = 0;
      window.Worker = class {
        constructor(...args) {
          const worker = new NativeWorker(...args);
          const urlStr = String(args[0]);
          if (urlStr.includes("camera-worker")) {
            window.__cameraWorkerInstantiations += 1;
            worker.addEventListener("message", (event) => {
              const data = event.data || {};
              if (!window.__recordCameraWorker) return;
              if (data.ready) window.__recordCameraWorker("ready");
              else if (Array.isArray(data.people)) window.__recordCameraWorker(`people:${data.people.length}`);
              else if (data.error) window.__recordCameraWorker(`error:${data.error}`);
            });
          } else if (urlStr.includes("follow-worker")) {
            window.__followWorkerInstantiations += 1;
            worker.addEventListener("message", (event) => {
              const data = event.data || {};
              if (!window.__recordFollowWorker) return;
              if (data.ok) window.__recordFollowWorker("ok");
              else if (data.tick) {
                const parsed = JSON.parse(data.tick);
                window.__recordFollowWorker(`tick:${parsed.mode}`);
              } else if (data.error) window.__recordFollowWorker(`error:${data.error}`);
            });
          }
          return worker;
        }
      };
    });

    const page = await context.newPage();
    await page.exposeFunction("__recordCameraWorker", (ev) => cameraWorkerEvents.push(ev));
    await page.exposeFunction("__recordFollowWorker", (ev) => followWorkerEvents.push(ev));
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));

    // 1. Load camera.html and confirm vendored js-aruco2 rendered the marker SVG and benchmark table loaded 6 rows.
    await page.goto(`${base}/camera.html`);
    await page.waitForFunction(() =>
      Boolean(document.querySelector("#marker svg rect")) &&
      document.querySelectorAll("#colab-detector-table tbody tr").length === 6,
    );
    const benchRows = await page.evaluate(() =>
      Array.from(document.querySelectorAll("#colab-detector-table tbody tr")).map((tr) => {
        const tds = Array.from(tr.querySelectorAll("td"));
        const lastTd = tds[tds.length - 1];
        return {
          rowHeader: tr.querySelector("th[scope='row']")?.textContent?.trim() || "",
          cells: tds.map((td) => td.textContent.trim()),
          cropAriaHidden: lastTd?.querySelector('span[aria-hidden="true"]')?.textContent?.trim() || null,
          cropSrText: lastTd?.querySelector(".visually-hidden")?.textContent?.trim() || null,
        };
      }),
    );
    assert.equal(benchRows.length, 6);
    assert.ok(benchRows.every((r) => r.rowHeader.length > 0 && r.cells.length === 8), JSON.stringify(benchRows));
    assert.ok(benchRows.every((r) => !r.rowHeader.includes(r.cells[0])), "row header must not repeat licence");
    assert.ok(benchRows.some((r) => /YOLOX-Nano/i.test(r.rowHeader) && r.cells[0] === "Apache-2.0"));
    assert.ok(benchRows.some((r) => /YOLOX-Tiny/i.test(r.rowHeader) && r.cells[0] === "Apache-2.0"));
    assert.ok(benchRows.some((r) => /SSDLite320/i.test(r.rowHeader) && r.cells[0] === "BSD-3-Clause"));
    // Verify ResizeObserver-driven scroll hint visibility and mobile overflow containment on populated table.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForFunction(() => document.querySelector("#colab-benchmarks-scroll-hint")?.hidden === false);
    const mobileOverflow = await page.evaluate(() => ({
      pageOverflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
      wrapOverflow: (() => {
        const w = document.querySelector(".bench-table-wrap");
        return w ? w.scrollWidth - w.clientWidth : 0;
      })(),
    }));
    assert.equal(mobileOverflow.pageOverflow, 0, `mobile camera.html overflowed horizontally: ${mobileOverflow.pageOverflow}px`);
    assert.ok(mobileOverflow.wrapOverflow > 0, "expected internal table-wrap horizontal scroll on 390px viewport");
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.waitForFunction(() => document.querySelector("#colab-benchmarks-scroll-hint")?.hidden === true);
    const wholeOnlyRows = benchRows.filter((r) => r.cropAriaHidden === "—");
    assert.equal(wholeOnlyRows.length, 2, "expected 2 whole-frame-only rows (YOLOX-Nano INT8 & SSDLite320) with accessible em-dash markup");
    assert.ok(wholeOnlyRows.every((r) => /Not measured/i.test(r.cropSrText || "")));
    const tinyInt8Row = benchRows.find((r) => /YOLOX-Tiny.*INT8/i.test(r.rowHeader));
    assert.ok(tinyInt8Row && tinyInt8Row.cells[7] === "76.05%", `expected YOLOX-Tiny INT8 3x crop recall 76.05%, got ${JSON.stringify(tinyInt8Row)}`);
    const benchFootnoteText = await page.locator("#colab-benchmarks-footnote").textContent();
    assert.match(benchFootnoteText, /71\.08%/);
    assert.match(benchFootnoteText, /76\.05%/);
    assert.match(benchFootnoteText, /35\.86 MB/);
    assert.match(benchFootnoteText, /Static QDQ INT8/i);
    assert.equal(await page.locator("#start").isDisabled(), false);
    assert.equal(await page.locator("#stop").isDisabled(), true);
    assert.equal(await page.locator("#photo").isDisabled(), false);
    assert.equal(await page.locator("#fov").isDisabled(), false);

    // 2. Upload synthetic valid PNG #1 -> exercises real onnxruntime-web + YOLOX-Nano + Pyodide.
    const photo1 = makeSyntheticPng(320, 240);
    await page.locator("#photo").setInputFiles({
      name: "synthetic-photo-1.png",
      mimeType: "image/png",
      buffer: photo1,
    });
    await page.waitForFunction(
      () => {
        const status = document.querySelector("#status");
        return Boolean(
          status &&
          !status.classList.contains("error") &&
          status.textContent.includes("synthetic-photo-1.png") &&
          status.textContent.includes("It was not uploaded."),
        );
      },
      null,
      { timeout: 120000 },
    );

    const photo1Check = await page.evaluate(() => {
      const view = document.querySelector("#view");
      const panel = document.querySelector("#panel");
      return {
        viewW: view.width,
        viewH: view.height,
        panelText: panel.textContent,
        cmdCount: panel.querySelectorAll(".cmd .val").length,
        hasChip: Boolean(panel.querySelector(".tick-head .chip")),
        camWorkers: window.__cameraWorkerInstantiations,
        followWorkers: window.__followWorkerInstantiations,
      };
    });
    assert.equal(photo1Check.viewW, 320);
    assert.equal(photo1Check.viewH, 240);
    assert.equal(photo1Check.hasChip, true);
    assert.equal(photo1Check.cmdCount, 3);
    assert.match(photo1Check.panelText, /Where the rider is/);
    assert.match(photo1Check.panelText, /What the drone would do/);
    assert.equal(photo1Check.camWorkers, 1);
    assert.equal(photo1Check.followWorkers, 1);
    assert.equal(cameraWorkerEvents.filter((e) => e === "ready").length, 1);
    assert.equal(cameraWorkerEvents.filter((e) => e.startsWith("people:")).length, 1);
    assert.equal(followWorkerEvents.filter((e) => e === "ok").length, 1);
    assert.equal(followWorkerEvents.filter((e) => e.startsWith("tick:")).length, 1);

    // 3. Changing #fov (70 -> 80) re-runs follow logic on the loaded photo without rebooting ONNX.
    await page.locator("#fov").selectOption("80");
    await page.waitForFunction(
      () => {
        const status = document.querySelector("#status");
        return Boolean(
          status &&
          !status.classList.contains("error") &&
          status.textContent.includes("80° field of view") &&
          status.textContent.includes("It was not uploaded."),
        );
      },
      null,
      { timeout: 60000 },
    );
    assert.equal(cameraWorkerEvents.filter((e) => e === "ready").length, 1, "ONNX session must stay cached across FOV update");
    assert.equal(cameraWorkerEvents.filter((e) => e.startsWith("people:")).length, 2);
    assert.equal(followWorkerEvents.filter((e) => e === "ok").length, 2);
    assert.equal(followWorkerEvents.filter((e) => e.startsWith("tick:")).length, 2);

    // 4. Corrupt and zero-byte uploads fail cleanly with readable errors and zero page/console errors.
    await page.locator("#photo").setInputFiles({
      name: "corrupt.png",
      mimeType: "image/png",
      buffer: Buffer.from("not-a-valid-png"),
    });
    await page.waitForFunction(() => {
      const status = document.querySelector("#status");
      return Boolean(
        status &&
        status.classList.contains("error") &&
        status.textContent.includes("Could not use corrupt.png"),
      );
    });

    await page.locator("#photo").setInputFiles({
      name: "empty.png",
      mimeType: "image/png",
      buffer: Buffer.alloc(0),
    });
    await page.waitForFunction(() => {
      const status = document.querySelector("#status");
      return Boolean(
        status &&
        status.classList.contains("error") &&
        status.textContent.includes("Could not use empty.png"),
      );
    });

    // 5. Recovery: subsequent valid synthetic PNG succeeds using the preserved workers.
    const photo2 = makeSyntheticPng(400, 225, [215, 220, 210], [27, 175, 122]);
    await page.locator("#photo").setInputFiles({
      name: "synthetic-recovery.png",
      mimeType: "image/png",
      buffer: photo2,
    });
    await page.waitForFunction(
      () => {
        const status = document.querySelector("#status");
        return Boolean(
          status &&
          !status.classList.contains("error") &&
          status.textContent.includes("synthetic-recovery.png") &&
          status.textContent.includes("It was not uploaded."),
        );
      },
      null,
      { timeout: 60000 },
    );
    const recoveryCheck = await page.evaluate(() => ({
      viewW: document.querySelector("#view").width,
      viewH: document.querySelector("#view").height,
      camWorkers: window.__cameraWorkerInstantiations,
      followWorkers: window.__followWorkerInstantiations,
    }));
    assert.equal(recoveryCheck.viewW, 400);
    assert.equal(recoveryCheck.viewH, 225);
    assert.equal(recoveryCheck.camWorkers, 1, "camera-worker must survive corrupt upload without respawn");
    assert.equal(recoveryCheck.followWorkers, 1, "follow-worker must survive corrupt upload without respawn");
    assert.equal(cameraWorkerEvents.filter((e) => e === "ready").length, 2, "each usePhoto warmup pings cached detector");
    assert.equal(
      requests.filter(([, pathname]) => pathname.endsWith("/yolox_nano.onnx")).length,
      1,
      "3.7 MB YOLOX-Nano ONNX model must only be fetched once across all photo runs",
    );
    assert.equal(cameraWorkerEvents.filter((e) => e.startsWith("people:")).length, 3);
    assert.equal(followWorkerEvents.filter((e) => e === "ok").length, 3);
    assert.equal(followWorkerEvents.filter((e) => e.startsWith("tick:")).length, 3);

    // 6. Non-vendored build simulation (build.camera: false) disables #start, #photo, .file-btn, and #fov.
    const noVendorPage = await context.newPage();
    noVendorPage.on("pageerror", (error) => pageErrors.push(error.message));
    noVendorPage.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    noVendorPage.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));
    await noVendorPage.goto(`${base}/no-vendor/camera.html`);
    await noVendorPage.waitForFunction(() => {
      const status = document.querySelector("#status");
      return Boolean(
        status &&
        status.classList.contains("error") &&
        /no detector/i.test(status.textContent) &&
        document.querySelectorAll("#colab-detector-table tbody tr").length === 6,
      );
    });
    const disabledState = await noVendorPage.evaluate(() => {
      const fileBtn = document.querySelector("#photo").closest(".file-btn");
      return {
        startDisabled: document.querySelector("#start").disabled,
        photoDisabled: document.querySelector("#photo").disabled,
        fovDisabled: document.querySelector("#fov").disabled,
        fileBtnDisabledClass: Boolean(fileBtn && fileBtn.classList.contains("disabled")),
        fileBtnAriaDisabled: fileBtn ? fileBtn.getAttribute("aria-disabled") : null,
      };
    });
    assert.deepEqual(disabledState, {
      startDisabled: true,
      photoDisabled: true,
      fovDisabled: true,
      fileBtnDisabledClass: true,
      fileBtnAriaDisabled: "true",
    });

    // 7. Missing (404), bad-schema, fail-closed safety-flag, and partial/custom dataset data/colab-benchmarks.json handling.
    for (const [label, checkConsole, handler] of [
      ["bad-schema", true, (route) => route.fulfill({ status: 200, contentType: "application/json", body: '{"schema":"wrong/0"}' })],
      ["flight-ready-true", true, (route) => route.fulfill({ status: 200, contentType: "application/json", body: '{"schema":"follow-me-site-colab-benchmarks/1","flight_ready":true,"synthetic_research_only":true,"detector_models":[{"id":"x"}]}' })],
      ["not-synthetic", true, (route) => route.fulfill({ status: 200, contentType: "application/json", body: '{"schema":"follow-me-site-colab-benchmarks/1","flight_ready":false,"synthetic_research_only":false,"detector_models":[{"id":"x"}]}' })],
      ["http-404", false, (route) => route.fulfill({ status: 404, contentType: "text/plain", body: "not found" })],
    ]) {
      const fbPage = await context.newPage();
      const fbPageErrors = [];
      const fbConsoleErrors = [];
      let intercepted = 0;
      fbPage.on("pageerror", (error) => fbPageErrors.push(error.message));
      fbPage.on("console", (msg) => { if (msg.type() === "error") fbConsoleErrors.push(msg.text()); });
      fbPage.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));
      try {
        await fbPage.route("**/data/colab-benchmarks.json", (route) => {
          intercepted += 1;
          return handler(route);
        });
        const [resp] = await Promise.all([
          fbPage.waitForResponse((r) => r.url().endsWith("/data/colab-benchmarks.json")),
          fbPage.goto(`${base}/camera.html`, { waitUntil: "networkidle" }),
        ]);
        assert.ok(resp, `${label}: expected benchmark JSON fetch response`);
        await resp.finished();
        await fbPage.waitForFunction(() =>
          Boolean(document.querySelector("#marker svg rect")) &&
          document.querySelector("#colab-detector-table")?.dataset.benchState === "fallback",
        );
        const fbState = await fbPage.evaluate(() => ({
          rowCount: document.querySelectorAll("#colab-detector-table tbody tr").length,
          text: document.querySelector("#colab-detector-table")?.textContent || "",
          scrollHintHidden: Boolean(document.querySelector("#colab-benchmarks-scroll-hint")?.hidden),
        }));
        assert.equal(intercepted, 1, `${label}: route handler must fire once`);
        assert.equal(fbState.rowCount, 1, `${label}: expected single fallback row`);
        assert.match(fbState.text, /docs\/colab-benchmarks\.md/, `${label}: expected fallback docs link`);
        assert.equal(fbState.scrollHintHidden, true, `${label}: fallback must keep scroll hint hidden`);
        assert.deepEqual(fbPageErrors, [], `${label}: expected zero pageerror`);
        if (checkConsole) assert.deepEqual(fbConsoleErrors, [], `${label}: expected zero console errors`);
      } finally {
        await fbPage.close();
      }
    }

    // Partial custom JSON verifies dynamic #colab-benchmarks-note update and omitted Takeaway sentence.
    const partialPage = await context.newPage();
    const partialPageErrors = [];
    const partialConsoleErrors = [];
    let partialIntercepted = 0;
    partialPage.on("pageerror", (error) => partialPageErrors.push(error.message));
    partialPage.on("console", (msg) => { if (msg.type() === "error") partialConsoleErrors.push(msg.text()); });
    partialPage.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));
    try {
      const partialJson = JSON.stringify({
        schema: "follow-me-site-colab-benchmarks/1",
        synthetic_research_only: true,
        flight_ready: false,
        dataset: { photo_count: 123, person_count_all: 456, eval_hfov_deg: 82 },
        quant_followup: {
          calibration_disjoint_verified: false,
          calibration_photo_count: 100,
          yolox_nano_qdq_full_recall_035: 0.01,
          yolox_nano_qdq_selective_recall_035: 0.02,
          yolox_nano_qdq_selective_excluded_nodes: 21,
        },
        detector_models: [{
          id: "yolox_nano_fp32",
          profile_id: "yolox_nano",
          display_name: "YOLOX-Nano (Apache-2.0, 0.91M)",
          license: "Apache-2.0",
          input_size: 416,
          size_mb: 3.66,
          size_basis: "onnx_file_bytes",
          median_cpu_1t_ms: 25.0,
          whole_recall_035: 0.5,
          wrong_per_photo_035: 0.25,
          max_dist_50pct_m: 11.0,
          crop_recall_035: 0.7,
        }],
      });
      await partialPage.route("**/data/colab-benchmarks.json", (route) => {
        partialIntercepted += 1;
        return route.fulfill({ status: 200, contentType: "application/json", body: partialJson });
      });
      await Promise.all([
        partialPage.waitForResponse((r) => r.url().endsWith("/data/colab-benchmarks.json")),
        partialPage.goto(`${base}/camera.html`),
      ]);
      await partialPage.waitForFunction(() => document.querySelectorAll("#colab-detector-table tbody tr").length === 1 && Boolean(document.querySelector("#colab-detector-table thead")));
      assert.equal(partialIntercepted, 1);
      const partialNote = await partialPage.locator("#colab-benchmarks-note").textContent();
      assert.match(partialNote, /123 public COCO/);
      assert.match(partialNote, /456 people/);
      assert.match(partialNote, /82°/);
      assert.match(await partialPage.locator("#colab-detector-table thead").textContent(), /50% range \(82°\)/);
      const partialFoot = await partialPage.locator("#colab-benchmarks-footnote").textContent();
      assert.equal(/Takeaway:/i.test(partialFoot), false, "partial models must omit hardcoded Takeaway sentence");
      assert.equal(/Static QDQ INT8 follow-up/i.test(partialFoot), false, "unverified QDQ disjoint flag must omit QDQ footnote");
      assert.match(partialFoot, /1 operational profiles/);
      assert.deepEqual(partialPageErrors, []);
      assert.deepEqual(partialConsoleErrors, []);
    } finally {
      await partialPage.close();
    }

    assert.deepEqual(cameraWorkerEvents.filter((e) => e.startsWith("error:")), []);
    assert.deepEqual(followWorkerEvents.filter((e) => e.startsWith("error:")), []);
    assert.deepEqual(bad, []);
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);

    const receipt = {
      browser: browser.version(),
      markerSvgRendered: true,
      photoModeOnnxAndPyodideVerified: true,
      fovPhotoRerunVerified: true,
      corruptAndEmptyUploadsRejectedAndRecovered: true,
      nonVendoredControlsDisabled: disabledState,
      cameraWorkerEvents,
      followWorkerEvents,
      observedRequests: requests.length,
      methods: [...new Set(requests.map((entry) => entry[0]))],
      unexpectedRequestsOrSockets: bad,
      pageErrors,
      consoleErrors,
      inputSha256: hashes,
      limitations: "Offline synthetic PNG photo check only with vendored onnxruntime-web, YOLOX-Nano, js-aruco2, and Pyodide. No live webcam, real rider, external requests, hardware, or flight validation.",
    };
    const serialized = JSON.stringify(receipt, null, 2) + "\n";
    if (process.argv[3]) await writeFile(process.argv[3], serialized);
    process.stdout.write(serialized);
  } finally {
    if (browser) await browser.close();
    server.closeAllConnections();
    await new Promise((resolveClose) => server.close(resolveClose));
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
