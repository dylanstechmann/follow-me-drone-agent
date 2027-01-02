// Offline browser regression for replay import/Forget races.
// Usage: PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome node tests/browser/replay-forget.cjs [_site]
const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, writeFile } = require("node:fs/promises");
const { resolve, extname, sep } = require("node:path");
const { createHash } = require("node:crypto");

const root = resolve(process.argv[2] || "_site");
const marker = "synthetic-replay-probe-z41";
const gpx = `<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Synthetic offline replay fixture" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Fake fixture, not a real route</name><trkseg>
    <trkpt lat="0.000000" lon="0.000000"><time>2000-01-01T00:00:00Z</time><hdop>1.0</hdop></trkpt>
    <trkpt lat="0.000010" lon="0.000000"><time>2000-01-01T00:00:01Z</time><hdop>1.0</hdop></trkpt>
    <trkpt lat="0.000020" lon="0.000000"><time>2000-01-01T00:00:02Z</time><hdop>1.0</hdop></trkpt>
  </trkseg></trk>
</gpx>`;
const gpxTight = `<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Synthetic offline replay fixture" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Fake fixture, not a real route</name><trkseg>
    <trkpt lat="0.000000" lon="0.000000"><time>2000-01-01T00:00:00Z</time><extensions><accuracy>1.0</accuracy></extensions></trkpt>
    <trkpt lat="0.000010" lon="0.000000"><time>2000-01-01T00:00:01Z</time><extensions><accuracy>1.0</accuracy></extensions></trkpt>
    <trkpt lat="0.000020" lon="0.000000"><time>2000-01-01T00:00:02Z</time><extensions><accuracy>1.0</accuracy></extensions></trkpt>
  </trkseg></trk>
</gpx>`;
const types = {
  ".html": "text/html", ".js": "application/javascript", ".mjs": "application/javascript",
  ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml",
  ".wasm": "application/wasm", ".zip": "application/zip", ".py": "text/plain",
  ".txt": "text/plain", ".onnx": "application/octet-stream", ".stl": "model/stl",
};
const bad = [], requests = [], pageErrors = [], workerEvents = [];
const hashes = {};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "replay.html";
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      bad.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    let body = await readFile(file);
    hashes[relative] = createHash("sha256").update(body).digest("hex");
    // Hold the real Python worker at its parsing boundary so Forget deterministically
    // races the parsing job rather than depending on a fast machine's timing.
    if (relative === "assets/replay-worker.js") {
      const source = body.toString("utf8");
      const needle = 'self.postMessage({ id, status: "running" });';
      assert.ok(source.includes(needle));
      body = Buffer.from(source.replace(needle, needle + '\n    await new Promise((resolve) => setTimeout(resolve, 1000));'));
    }
    res.writeHead(200, { "content-type": types[extname(file)] || "application/octet-stream", "cache-control": "no-store" });
    res.end(body);
  } catch (error) {
    res.writeHead(404);
    res.end();
  }
});

(async () => {
  await new Promise((resolveListen) => server.listen(0, "127.0.0.1", resolveListen));
  const base = `http://127.0.0.1:${server.address().port}`;
  let browser;
  try {
    browser = await chromium.launch({ executablePath: process.env.CHROME || chromium.executablePath() });
    const context = await browser.newContext({ serviceWorkers: "block", acceptDownloads: true });
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      requests.push([req.method(), url.pathname]);
      if (url.origin !== base || req.method() !== "GET" || url.search || req.postData()) {
        bad.push([req.method(), req.url()]);
        return route.abort();
      }
      return route.continue();
    });
    await context.addInitScript(() => {
      const NativeWorker = window.Worker;
      const nativePostMessage = NativeWorker.prototype.postMessage;
      window.__workerPostCount = 0;
      NativeWorker.prototype.postMessage = function (...args) {
        window.__workerPostCount += 1;
        return nativePostMessage.apply(this, args);
      };
      window.Worker = class {
        constructor(...args) {
          const worker = new NativeWorker(...args);
          if (String(args[0]).includes("replay-worker")) {
            worker.addEventListener("message", (event) => {
              const data = event.data || {};
              if (data.status === "running" && window.__recordReplayWorker) window.__recordReplayWorker("running");
              if (data.trace && window.__recordReplayWorker) {
                const parsed = JSON.parse(data.trace);
                window.__recordReplayWorker(parsed.ticks?.length ? "finished" : "error:empty worker trace");
              }
              if (data.error && window.__recordReplayWorker) window.__recordReplayWorker(`error:${data.error}`);
            });
          }
          return worker;
        }
      };
    });
    const page = await context.newPage();
    await page.exposeFunction("__recordReplayWorker", (event) => workerEvents.push(event));
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));
    const options = page.locator("#log-select option");
    const builtIns = ["example", "sim-example", "sim-camera", "sim-before"];
    const ready = () => page.waitForFunction(() =>
      document.querySelectorAll("#log-select option").length === 4 &&
      document.querySelector("#tick-count").textContent.startsWith("Tick 1 of"));
    const assertForgotten = async () => {
      await ready();
      assert.deepEqual(await options.evaluateAll((nodes) => nodes.map((node) => node.value)), builtIns);
      assert.equal(await page.locator("#log-select").inputValue(), "example");
      assert.equal(await page.locator("#forget-files").isHidden(), true);
      assert.equal(await page.evaluate((text) => document.body.innerText.includes(text), marker), false);
    };
    const forget = async () => {
      await Promise.all([page.waitForEvent("load"), page.locator("#forget-files").click()]);
      await assertForgotten();
    };
    const optionState = () => page.evaluate(() => ({
      open: document.querySelector("#sim-options").open,
      follow: document.querySelector("#opt-follow-filtered").checked,
      camera: document.querySelector("#opt-camera").checked,
      cameraDetector: document.querySelector("#opt-camera-detector").value,
      cameraDetectorDisabled: document.querySelector("#opt-camera-detector").disabled,
      cameraCrop: document.querySelector("#opt-camera-crop").checked,
      cameraCropDisabled: document.querySelector("#opt-camera-crop").disabled,
      gate: document.querySelector("#opt-camera-gate").value,
      gateDisabled: document.querySelector("#opt-camera-gate").disabled,
      ble: document.querySelector("#opt-ble").checked,
      tof: document.querySelector("#opt-tof").checked,
      noiseM: document.querySelector("#opt-noise-m").value,
      biasEast: document.querySelector("#opt-bias-east").value,
      biasNorth: document.querySelector("#opt-bias-north").value,
    }));
    const defaultOptions = {
      open: false, follow: false, camera: false, cameraDetector: "", cameraDetectorDisabled: true,
      cameraCrop: false, cameraCropDisabled: true, gate: "", gateDisabled: true,
      ble: false, tof: false, noiseM: "", biasEast: "", biasNorth: "",
    };
    const upload = async (selector, name, data, mimeType) => page.locator(selector).setInputFiles({
      name, mimeType, buffer: Buffer.from(data),
    });

    await page.goto(`${base}/replay.html`);
    await ready();
    // Verify offline wind + altitude-hold/corridor benchmark showcase loaded cleanly (4 wind rows + 6 ablation rows).
    await page.waitForFunction(() =>
      document.querySelectorAll("#colab-wind-table tbody tr").length === 4 &&
      document.querySelectorAll("#colab-ablation-table tbody tr").length === 6 &&
      document.querySelector("#colab-wind-table")?.dataset.benchState === "loaded" &&
      document.querySelector("#colab-ablation-table")?.dataset.benchState === "loaded",
    );
    const windFootnote = await page.locator("#colab-wind-footnote").textContent();
    assert.match(windFootnote, /79\.59%/);
    assert.match(windFootnote, /40\.20%/);
    assert.doesNotMatch(windFootnote, /NaN/);
    assert.equal(await page.locator("#colab-wind-table").getAttribute("aria-labelledby"), "colab-wind-bins-title");
    assert.equal(await page.locator("#colab-ablation-table").getAttribute("aria-labelledby"), "colab-ablation-title");
    assert.equal(await page.locator('#colab-wind-table tbody th[scope="row"]').count(), 4);
    assert.equal(await page.locator('#colab-ablation-table tbody th[scope="row"]').count(), 6);
    const offCells = await page.evaluate(() =>
      [...document.querySelectorAll("#colab-ablation-table tbody tr")].filter((tr) =>
        tr.querySelector('td span[aria-hidden="true"]')?.textContent === "—" &&
        tr.querySelector("td span.visually-hidden")?.textContent === "Off",
      ).length,
    );
    assert.equal(offCells, 2, "expected 2 disabled altitude-hold rows with accessible Off markup");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForFunction(() =>
      document.querySelector("#colab-wind-scroll-hint")?.hidden === false &&
      document.querySelector("#colab-ablation-scroll-hint")?.hidden === false,
    );
    const replayMobileOverflow = await page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth));
    assert.equal(replayMobileOverflow, 0, `mobile replay.html overflowed horizontally: ${replayMobileOverflow}px`);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.waitForFunction(() =>
      document.querySelector("#colab-wind-scroll-hint")?.hidden === true &&
      document.querySelector("#colab-ablation-scroll-hint")?.hidden === true,
    );
    assert.equal(await page.locator("#download-trace").isDisabled(), false, "Download button must enable once a trace loads");
    assert.deepEqual(await optionState(), defaultOptions, "Simulation options must start collapsed and off");
    await page.locator("#sim-options > summary").click();
    assert.equal(await page.locator("#opt-camera-detector").isDisabled(), true);
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), true);
    assert.equal(await page.locator("#opt-camera-gate").isDisabled(), true);
    await page.locator("#opt-camera").check();
    assert.equal(await page.locator("#opt-camera-detector").isDisabled(), false);
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), false);
    assert.equal(await page.locator("#opt-camera-gate").isDisabled(), false);
    await page.locator("#opt-camera-crop").check();
    // YOLOX-Tiny INT8 now supports 3x crop-zoom; SSDLite320 remains whole-frame-only and disables crop.
    await page.locator("#opt-camera-detector").selectOption("yolox_tiny_int8");
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), false);
    assert.equal(await page.locator("#opt-camera-crop").isChecked(), true);
    await page.locator("#opt-camera-detector").selectOption("ssdlite320");
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), true);
    assert.equal(await page.locator("#opt-camera-crop").isChecked(), false);
    assert.match(await page.locator("#opt-camera-gate-note").textContent(), /SSDLite320.*whole-frame/i);
    await page.locator("#opt-camera-detector").selectOption("yolox_tiny");
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), false);
    await page.locator("#opt-camera-crop").check();
    await page.locator("#opt-camera").uncheck();
    assert.equal(await page.locator("#opt-camera-detector").isDisabled(), true);
    assert.equal(await page.locator("#opt-camera-detector").inputValue(), "");
    assert.equal(await page.locator("#opt-camera-crop").isDisabled(), true);
    assert.equal(await page.locator("#opt-camera-crop").isChecked(), false);
    assert.equal(await page.locator("#opt-camera-gate").isDisabled(), true);
    await page.locator("#opt-camera").check();
    await page.locator("#opt-camera-gate").fill("0");
    const eventsBeforeBadGate = workerEvents.length;
    const postsBeforeBadGate = await page.evaluate(() => window.__workerPostCount);
    await upload("#gpx-input", `${marker}-gate.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelector("#log-note").classList.contains("error"));
    assert.match(await page.locator("#log-note").textContent(), /camera gate/i);
    assert.equal(
      await page.evaluate(() => window.__workerPostCount),
      postsBeforeBadGate,
      "A bad gate must be refused before Worker.prototype.postMessage is called",
    );
    assert.equal(workerEvents.length, eventsBeforeBadGate, "A bad gate must be refused before the worker is messaged");

    // Invalid noise (>100) and invalid east bias (>500) must also be refused before posting to the worker.
    await page.locator("#opt-camera").uncheck();
    await page.locator("#opt-noise-m").fill("101");
    await upload("#gpx-input", `${marker}-noise.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => /noise/i.test(document.querySelector("#log-note").textContent));
    assert.equal(await page.evaluate(() => window.__workerPostCount), postsBeforeBadGate, "Bad noise must not post to worker");
    await page.locator("#opt-noise-m").fill("");
    await page.locator("#opt-bias-east").fill("600");
    await upload("#gpx-input", `${marker}-bias.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => /bias/i.test(document.querySelector("#log-note").textContent));
    assert.equal(await page.evaluate(() => window.__workerPostCount), postsBeforeBadGate, "Bad bias must not post to worker");

    await forget();
    assert.deepEqual(await optionState(), defaultOptions, "Forget must reset the options");
    assert.equal(await options.count(), 4);
    const trace = JSON.parse(await readFile(resolve(root, "data/replay-example.json"), "utf8"));
    trace.note = marker;
    trace.ticks = trace.ticks.slice(0, 2);
    await upload("#file-input", `${marker}.json`, JSON.stringify(trace), "application/json");
    await page.waitForFunction((text) =>
      document.querySelector("#tick-count").textContent === "Tick 1 of 2" &&
      document.querySelector("#log-note").textContent.includes(text), marker);
    assert.equal(await options.count(), 5);
    await page.locator("#btn-next").click();
    assert.equal(await page.locator("#tick-count").textContent(), "Tick 2 of 2");
    await forget();

    await upload("#file-input", `${marker}-broken.json`, "{", "application/json");
    await page.waitForFunction(() => document.querySelector("#log-note").classList.contains("error"));
    assert.equal(await options.count(), 4);
    assert.match(await page.locator("#log-note").textContent(), /Could not read/);
    await forget();

    // A simulation trace the follow view cannot draw must be diagnosed, not loaded.
    const badSim = {
      format: "follow-me-trace/1",
      kind: "simulation",
      summary: { band_m: [5, 3], seconds_in_mode: { tracking: 10 }, in_band_share: 1 },
      ticks: [{
        t: 0, mode: "tracking", readings: [],
        command: { yaw: 0, forward: 0, climb: 0 },
        world: { distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0] },
      }],
    };
    await upload("#file-input", `${marker}-bad-sim.json`, JSON.stringify(badSim), "application/json");
    await page.waitForFunction(() => document.querySelector("#log-note").classList.contains("error"));
    assert.equal(await options.count(), 4);
    assert.match(await page.locator("#log-note").textContent(), /follow band/);
    await forget();

    const build = JSON.parse(await readFile(resolve(root, "data/build.json"), "utf8"));
    assert.equal(build.python, true, "The offline fixture build must include Pyodide");
    assert.equal(await page.locator("#sim-options-python-note").isHidden(), true);
    await page.evaluate(() => { window.__noReloadSentinel = "alive"; });
    await page.locator("#sim-options > summary").click();
    await page.locator("#opt-follow-filtered").check();
    await page.locator("#opt-camera").check();
    await page.locator("#opt-camera-detector").selectOption("yolox_s");
    await page.locator("#opt-camera-crop").check();
    await page.locator("#opt-camera-gate").fill("5");
    assert.deepEqual(
      await page.evaluate(() => {
        const v = document.querySelector("#opt-camera-gate").validity;
        return { valid: v.valid, stepMismatch: v.stepMismatch };
      }),
      { valid: true, stepMismatch: false },
      'Gate input "5" must satisfy HTML5 step validity',
    );
    await page.locator("#opt-ble").check();
    await page.locator("#opt-tof").check();
    await page.locator("#opt-noise-m").fill("2.5");
    await page.locator("#opt-bias-east").fill("-10");
    await page.locator("#opt-bias-north").fill("5");
    const postsBeforeLiveWorker = await page.evaluate(() => window.__workerPostCount);
    await upload("#gpx-input", `${marker}.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelector("#log-note").textContent.includes("Starting Python"));
    assert.equal(
      await page.evaluate(() => window.__workerPostCount),
      postsBeforeLiveWorker + 1,
      "Worker.prototype.postMessage instrumentation must count live GPX posts",
    );
    // The binding, rather than page globals, survives any accidental reload.
    await page.waitForFunction(() => document.querySelector("#log-note").textContent.includes("Simulating"), null, { timeout: 120000 });
    assert.ok(workerEvents.includes("running"), "The real Python GPX worker must be active before Forget");
    assert.equal(await options.count(), 4);
    assert.equal(workerEvents.includes("finished"), false, "Forget must happen before parsing completes");
    await page.locator("#forget-files").click();
    await assertForgotten();
    assert.equal(
      await page.evaluate(() => window.__noReloadSentinel),
      "alive",
      "Forget with a live worker must resetSimOptions() without reloading the page",
    );
    assert.deepEqual(await optionState(), defaultOptions, "Forget with a live worker must reset the options without a reload");
    const deadline = Date.now() + 120000;
    while (!workerEvents.includes("finished") && !workerEvents.some((event) => event.startsWith("error:"))) {
      if (Date.now() > deadline) throw new Error("GPX worker did not finish after Forget");
      await new Promise((resolveWait) => setTimeout(resolveWait, 25));
    }
    assert.deepEqual(workerEvents.filter((event) => event.startsWith("error:")), []);
    assert.ok(workerEvents.includes("finished"), "Forget must not reload and terminate the parsing worker");
    assert.equal(await page.evaluate(() => window.__noReloadSentinel), "alive");
    await assertForgotten();

    // Options reach the real worker: a synthetic BLE check with filtered follow shows its panel and pills.
    const finishedBefore = workerEvents.filter((event) => event === "finished").length;
    await page.locator("#sim-options > summary").click();
    await page.locator("#opt-follow-filtered").check();
    await page.locator("#opt-camera").check();
    await page.locator("#opt-camera-gate").fill("6.04");
    assert.deepEqual(
      await page.evaluate(() => {
        const v = document.querySelector("#opt-camera-gate").validity;
        return { valid: v.valid, stepMismatch: v.stepMismatch };
      }),
      { valid: true, stepMismatch: false },
      'Gate input "6.04" must satisfy HTML5 step validity',
    );
    await page.locator("#opt-ble").check();
    await page.locator("#opt-tof").check();
    await upload("#gpx-input", `${marker}-range.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelectorAll("#log-select option").length === 5, null, { timeout: 120000 });
    assert.equal(workerEvents.filter((event) => event === "finished").length, finishedBefore + 1);
    await page.waitForFunction(() => document.querySelector("#tick-panel .range-check"), null, { timeout: 5000 });
    assert.match(await page.locator("#tick-panel .range-check h3").textContent(), /Range-only check/);
    assert.equal(await page.locator("#tick-panel .settings-badges").getAttribute("role"), "group");
    const pills = await page.locator("#tick-panel .settings-badges .badge").allTextContents();
    for (const pill of ["Filtered follow", "Camera gate ≤ 6.04 m", "Simulated camera", "Synthetic BLE + ToF"]) {
      assert.ok(pills.includes(pill), `missing settings pill: ${pill} in ${pills}`);
    }
    await forget();
    assert.deepEqual(await optionState(), defaultOptions, "Forget after a finished run must reset the options");

    // Wave 9 + Wave 28 E2E: detector profile (yolox_tiny) + crop + BLE + synthetic GNSS east bias (+15 m)
    // triggers range discrepancy, renders Detector badge, downloads locally as .trace.json, and re-imports cleanly.
    const finishedBeforeCrop = workerEvents.filter((event) => event === "finished").length;
    await page.locator("#sim-options > summary").click();
    await page.locator("#opt-camera").check();
    await page.locator("#opt-camera-detector").selectOption("yolox_tiny");
    await page.locator("#opt-camera-crop").check();
    await page.locator("#opt-ble").check();
    await page.locator("#opt-bias-east").fill("15");
    await upload("#gpx-input", `${marker} ride (1).gpx`, gpxTight, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelectorAll("#log-select option").length === 5, null, { timeout: 120000 });
    assert.equal(workerEvents.filter((event) => event === "finished").length, finishedBeforeCrop + 1);
    await page.waitForFunction(() => document.querySelector("#tick-panel .range-check"), null, { timeout: 5000 });
    const cropPills = await page.locator("#tick-panel .settings-badges .badge").allTextContents();
    for (const pill of ["Simulated camera (crop)", "Detector: YOLOX-Tiny FP32", "Synthetic BLE", "GNSS bias +15.0 E, +0.0 N m"]) {
      assert.ok(cropPills.includes(pill), `missing Wave 9/28 pill: ${pill} in ${cropPills}`);
    }
    const rangePanelText = await page.locator("#tick-panel .range-check").textContent();
    assert.match(rangePanelText, /Consistent: no — variance inflated/);
    assert.match(rangePanelText, /Variance scale: ×[1-9]\d*\./);
    const kpiText = await page.locator("#follow-kpis").textContent();
    const inconsistentMatch = kpiText.match(/Range check inconsistent\s*(\d+)\s+of\s+(\d+)\s+ticks/);
    assert.ok(inconsistentMatch && Number(inconsistentMatch[1]) > 0, `expected inconsistent ticks > 0 in KPIs: ${kpiText}`);

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#download-trace").click(),
    ]);
    const suggested = download.suggestedFilename();
    assert.ok(suggested.endsWith(".trace.json"), `expected .trace.json download name, got ${suggested}`);
    assert.equal(suggested.includes("/") || suggested.includes("\\") || suggested.includes(".."), false);
    const downloadedPath = await download.path();
    const downloadedBytes = await readFile(downloadedPath, "utf8");
    const downloadedTrace = JSON.parse(downloadedBytes);
    assert.equal(downloadedTrace.format, "follow-me-trace/1");
    assert.equal(downloadedTrace.settings.camera.crop, true);
    assert.equal(downloadedTrace.settings.camera.detector, "yolox_tiny");
    assert.deepEqual(downloadedTrace.settings.gnss_bias_en, [15, 0]);
    assert.deepEqual(bad, [], "Local trace export must make zero unexpected requests");

    // Re-import the exported trace cleanly via #file-input.
    await upload("#file-input", suggested, downloadedBytes, "application/json");
    await page.waitForFunction(() => document.querySelectorAll("#log-select option").length === 6, null, { timeout: 10000 });
    const reimportedPills = await page.locator("#tick-panel .settings-badges .badge").allTextContents();
    for (const pill of ["Simulated camera (crop)", "Detector: YOLOX-Tiny FP32", "Synthetic BLE", "GNSS bias +15.0 E, +0.0 N m"]) {
      assert.ok(reimportedPills.includes(pill), `missing re-imported pill: ${pill} in ${reimportedPills}`);
    }

    // Forward-compatible safe unknown detector ID in imported trace displays cleanly as Detector: <id>.
    const futureTrace = structuredClone(downloadedTrace);
    futureTrace.settings.camera.detector = "future_det_v2";
    await upload("#file-input", `${marker}-future.trace.json`, JSON.stringify(futureTrace), "application/json");
    await page.waitForFunction(() => document.querySelectorAll("#log-select option").length === 7, null, { timeout: 10000 });
    const futurePills = await page.locator("#tick-panel .settings-badges .badge").allTextContents();
    assert.ok(futurePills.includes("Detector: future_det_v2"), `missing forward-compatible detector badge: ${futurePills}`);
    await forget();
    assert.deepEqual(await optionState(), defaultOptions, "Forget after export/re-import must reset the options");

    // In-flight worker cancellation on validation error: start a valid GPX worker run, then trigger a
    // newer GPX selection with invalid gate ("0") while running; the older worker finishing must NOT
    // overwrite the validation error or append a stale trace.
    const finishedBeforeRace = workerEvents.filter((event) => event === "finished").length;
    const errorsBeforeRace = workerEvents.filter((event) => event.startsWith("error:")).length;
    await page.locator("#sim-options > summary").click();
    await page.locator("#opt-camera").check();
    await upload("#gpx-input", `${marker}-race-ok.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelector("#log-note").textContent.includes("Simulating"), null, { timeout: 120000 });
    assert.equal(
      workerEvents.filter((event) => event === "finished").length,
      finishedBeforeRace,
      "prior worker run finished before the bad-gate cancellation race began",
    );
    await page.locator("#opt-camera-gate").fill("0");
    await upload("#gpx-input", `${marker}-race-bad-gate.gpx`, gpx, "application/gpx+xml");
    await page.waitForFunction(() => document.querySelector("#log-note").classList.contains("error"));
    assert.match(await page.locator("#log-note").textContent(), /camera gate/i);
    const raceDeadline = Date.now() + 120000;
    while (
      workerEvents.filter((event) => event === "finished").length < finishedBeforeRace + 1 &&
      workerEvents.filter((event) => event.startsWith("error:")).length === errorsBeforeRace
    ) {
      if (Date.now() > raceDeadline) throw new Error("GPX worker did not finish during bad-gate race check");
      await new Promise((resolveWait) => setTimeout(resolveWait, 25));
    }
    assert.equal(
      workerEvents.filter((event) => event.startsWith("error:")).length,
      errorsBeforeRace,
      `unexpected worker error during bad-gate race: ${workerEvents.filter((e) => e.startsWith("error:"))}`,
    );
    await new Promise((resolveWait) => setTimeout(resolveWait, 100));
    assert.equal(await page.locator("#log-note").evaluate((el) => el.classList.contains("error")), true);
    assert.match(await page.locator("#log-note").textContent(), /camera gate/i);
    assert.equal(await options.count(), 4, "stale in-flight worker completion must not add a trace over validation error");
    await forget();
    assert.deepEqual(await optionState(), defaultOptions, "Forget after race check must reset options");

    // Verify fail-closed & partial-dataset fallback states for #colab-wind-section on a separate offline page.
    const fbPage = await context.newPage();
    fbPage.on("pageerror", (err) => pageErrors.push(err.message));
    const checkBenchFallback = async (routeHandler, expectWindState, expectAblState) => {
      await fbPage.route("**/data/colab-benchmarks.json", routeHandler);
      try {
        await fbPage.goto(`${base}/replay.html`);
        await fbPage.waitForFunction(
          ([ew, ea]) =>
            document.querySelector("#colab-wind-table")?.dataset.benchState === ew &&
            document.querySelector("#colab-ablation-table")?.dataset.benchState === ea,
          [expectWindState, expectAblState],
        );
        const hints = await fbPage.evaluate(() => ({
          wHint: document.querySelector("#colab-wind-scroll-hint")?.hidden,
          aHint: document.querySelector("#colab-ablation-scroll-hint")?.hidden,
          foot: document.querySelector("#colab-wind-footnote")?.textContent || "",
        }));
        if (expectWindState === "fallback") assert.equal(hints.wHint, true);
        if (expectAblState === "fallback") assert.equal(hints.aHint, true);
        assert.doesNotMatch(hints.foot, /NaN/);
      } finally {
        await fbPage.unroute("**/data/colab-benchmarks.json", routeHandler);
      }
    };
    const fullBench = await page.evaluate(async () => (await fetch("data/colab-benchmarks.json")).json());
    await checkBenchFallback((route) => route.fulfill({ status: 404, body: "missing" }), "fallback", "fallback");
    await checkBenchFallback(
      (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...fullBench, flight_ready: true }),
      }),
      "fallback",
      "fallback",
    );
    await checkBenchFallback(
      (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...fullBench, synthetic_research_only: false }),
      }),
      "fallback",
      "fallback",
    );
    const partialBench = { ...fullBench };
    delete partialBench.altitude_corridor_ablation;
    await checkBenchFallback(
      (route) => route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(partialBench),
      }),
      "loaded",
      "fallback",
    );
    const ablOnly25 = {
      ...fullBench,
      altitude_corridor_ablation: {
        ...fullBench.altitude_corridor_ablation,
        corridor_half_width_m: 25,
        regimes: fullBench.altitude_corridor_ablation.regimes.map((r) => (
          r.corridor_half_width_m != null
            ? {
                ...r,
                id: r.id.replace("30m", "25m"),
                envelope_kind: r.envelope_kind.replace("30m", "25m"),
                corridor_half_width_m: 25,
              }
            : r
        )),
      },
    };
    delete ablOnly25.wind_mc_summary;
    const abl25Handler = (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(ablOnly25),
    });
    await fbPage.route("**/data/colab-benchmarks.json", abl25Handler);
    try {
      await fbPage.goto(`${base}/replay.html`, { waitUntil: "networkidle" });
      await fbPage.waitForFunction(() =>
        document.querySelector("#colab-wind-table")?.dataset.benchState === "fallback" &&
        document.querySelector("#colab-ablation-table")?.dataset.benchState === "loaded",
      );
      const abl25State = await fbPage.evaluate(() => ({
        title: document.querySelector("#colab-ablation-title")?.textContent || "",
        note: document.querySelector("#colab-wind-note")?.textContent || "",
        tableText: document.querySelector("#colab-ablation-table")?.textContent || "",
        foot: document.querySelector("#colab-wind-footnote")?.textContent || "",
      }));
      assert.match(abl25State.title, /±25 m corridor ablation/);
      assert.match(abl25State.tableText, /±25 m corridor \+ 0\.60/);
      assert.match(abl25State.note, /50,000 paired 3D wind/);
      assert.match(abl25State.foot, /±25 m corridor/);
      assert.doesNotMatch(abl25State.note + abl25State.foot, /NaN/);
    } finally {
      await fbPage.unroute("**/data/colab-benchmarks.json", abl25Handler);
    }
    await fbPage.close();

    assert.deepEqual(bad, []);
    assert.deepEqual(pageErrors, []);
    const receipt = {
      browser: browser.version(),
      fixtures: "Static synthetic two-tick JSON, malformed JSON, malformed simulation trace, and three-fix fake GPX at 0,0",
      validLoadedAndStepped: true,
      malformedRejected: true,
      malformedSimulationRejected: true,
      forgetRestoredFourBuiltIns: 4,
      pythonWorkerRunningBeforeForget: true,
      pythonWorkerFinishedAfterForget: true,
      importedTraceRemainedAbsent: true,
      simulationOptionsDefaultOffAndResetByForget: true,
      badGateRefusedBeforeWorker: true,
      badDisturbanceRefusedBeforeWorker: true,
      rangeCheckPanelAndSettingsPillsRendered: true,
      cropAndBiasDiscrepancyRendered: true,
      localTraceExportAndReimportVerified: true,
      observedRequests: requests.length,
      methods: [...new Set(requests.map((entry) => entry[0]))],
      observedStaticPaths: [...new Set(requests.map((entry) => entry[1]))].sort(),
      unexpectedRequestsOrSockets: bad,
      pageErrors,
      inputSha256: hashes,
      limitations: "Offline synthetic browser simulation only; worker start is delayed at the parsing boundary for a deterministic race. No hardware, real route, external request, SITL, or flight validation.",
    };
    const serialized = JSON.stringify(receipt, null, 2) + "\n";
    if (process.argv[3]) await writeFile(process.argv[3], serialized);
    console.log(serialized, end="");
  } finally {
    if (browser) await browser.close();
    server.closeAllConnections();
    await new Promise((resolveClose) => server.close(resolveClose));
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
