"use strict";
// Offline browser E2E test for scenario.html presets, dirty-export guard, real Pyodide worker,
// and zero-upload local .trace.json export.
// Usage: PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome node tests/browser/scenario-sandbox.cjs [_site]
const { chromium } = require(process.env.PW_CORE || "playwright-core");
const assert = require("node:assert/strict");
const { createServer } = require("node:http");
const { readFile, writeFile } = require("node:fs/promises");
const { resolve, extname, sep } = require("node:path");
const { createHash } = require("node:crypto");

const root = resolve(process.argv[2] || "_site");
const types = {
  ".html": "text/html", ".js": "application/javascript", ".mjs": "application/javascript",
  ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml",
  ".wasm": "application/wasm", ".zip": "application/zip", ".py": "text/plain",
  ".txt": "text/plain", ".onnx": "application/octet-stream", ".stl": "model/stl",
};
const bad = [], requests = [], pageErrors = [], consoleErrors = [], workerEvents = [];
const hashes = {};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "scenario.html";
    const file = resolve(root, relative);
    if (req.method !== "GET" || url.search || relative.includes("..") || !file.startsWith(root + sep)) {
      bad.push([req.method, req.url]);
      res.writeHead(404);
      return res.end();
    }
    const body = await readFile(file);
    hashes[relative] = createHash("sha256").update(body).digest("hex");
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
    const build = JSON.parse(await readFile(resolve(root, "data/build.json"), "utf8"));
    assert.equal(build.python, true, "The offline fixture build must include Pyodide (--vendor)");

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
          if (String(args[0]).includes("scenario-worker")) {
            worker.addEventListener("message", (event) => {
              const data = event.data || {};
              if (data.status && window.__recordScenarioWorker) window.__recordScenarioWorker(`status:${data.status}`);
              if (data.trace && window.__recordScenarioWorker) {
                const parsed = JSON.parse(data.trace);
                window.__recordScenarioWorker(parsed.frames?.length ? "finished" : "error:empty worker trace");
              }
              if (data.error && window.__recordScenarioWorker) window.__recordScenarioWorker(`error:${data.error}`);
            });
          }
          return worker;
        }
      };
    });

    const page = await context.newPage();
    await page.exposeFunction("__recordScenarioWorker", (event) => workerEvents.push(event));
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("websocket", (socket) => bad.push(["WebSocket", socket.url()]));

    await page.goto(`${base}/scenario.html`);
    await page.waitForFunction(() =>
      /^1 \/ [1-9]\d*$/.test(document.querySelector("#frame-counter").textContent.trim()) &&
      !document.querySelector("#download-trace").disabled);

    // 1. Prebuilt presets load cleanly without spawning or messaging the Python worker.
    assert.equal(await page.evaluate(() => window.__workerPostCount), 0, "Initial preset must not call worker");
    await page.locator("#scenario-select").selectOption("soccer_water");
    await page.waitForFunction(() =>
      document.querySelector("#load-status").textContent.includes("Waterproof soccer retrieval") &&
      !document.querySelector("#download-trace").disabled);
    assert.equal(await page.evaluate(() => window.__workerPostCount), 0, "Switching presets must not call worker");

    const [presetDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#download-trace").click(),
    ]);
    assert.equal(presetDownload.suggestedFilename(), "soccer_water.trace.json");
    const presetTrace = JSON.parse(await readFile(await presetDownload.path(), "utf8"));
    assert.equal(presetTrace.format, "follow-me-scenario-v1");
    assert.equal(presetTrace.config.preset_id, "soccer_water");
    assert.equal(presetTrace.summary.success, true);
    assert.match(await page.locator("#load-status").textContent(), /Saved soccer_water\.trace\.json locally from this tab\. Nothing was uploaded\./);

    // 2. Dirty settings immediately disable #download-trace; Reset restores preset without worker.
    await page.locator("#sandbox-waterproof").uncheck();
    assert.equal(await page.locator("#download-trace").isDisabled(), true, "Dirty settings must disable #download-trace");
    assert.equal(await page.locator("#btn-play").isDisabled(), true, "Dirty settings must disable playback");
    await page.locator("#reset-scenario").click();
    await page.waitForFunction(() => !document.querySelector("#download-trace").disabled);
    assert.equal(await page.locator("#sandbox-waterproof").isChecked(), true);
    assert.equal(await page.evaluate(() => window.__workerPostCount), 0, "Reset to preset must not call worker");

    // 3. Invalid mass is refused BEFORE messaging the worker (both native form submit and direct JS submit).
    await page.locator("#sandbox-target").selectOption("object");
    await page.locator("#sandbox-mass").fill("25");
    assert.equal(await page.locator("#download-trace").isDisabled(), true);
    await page.locator("#run-scenario").click();
    assert.equal(await page.evaluate(() => window.__workerPostCount), 0, "Out-of-range mass must not post to worker");
    await page.evaluate(() => {
      document.querySelector("#sandbox-form").dispatchEvent(new Event("submit", { cancelable: true }));
    });
    await page.waitForFunction(() => !document.querySelector("#scenario-error").hidden);
    assert.match(await page.locator("#scenario-error").textContent(), /0\.05 and 20 kg/);
    assert.equal(await page.evaluate(() => window.__workerPostCount), 0, "Direct invalid submit must not post to worker");
    assert.equal(await page.locator("#download-trace").isDisabled(), true);

    // 4. Live vendored Pyodide run #1: non-waterproof water mission stops cleanly before submerging.
    await page.locator("#sandbox-mass").fill("0.25");
    await page.locator("#sandbox-setting").selectOption("outdoor");
    await page.locator("#sandbox-surface").selectOption("water");
    await page.locator("#sandbox-waterproof").uncheck();
    assert.equal(await page.locator("#download-trace").isDisabled(), true);
    await page.locator("#run-scenario").click();
    await page.waitForFunction(() =>
      document.querySelector("#frame-counter").textContent.trim() === "1 / 1" &&
      !document.querySelector("#download-trace").disabled,
    null, { timeout: 120000 });
    assert.equal(await page.evaluate(() => window.__workerPostCount), 1);
    assert.match(await page.locator("#scenario-error").textContent(), /waterproof.*before submerging/i);

    const [stoppedDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#download-trace").click(),
    ]);
    assert.equal(stoppedDownload.suggestedFilename(), "object_sandbox-object-outdoor-water-dry.trace.json");
    const stoppedTrace = JSON.parse(await readFile(await stoppedDownload.path(), "utf8"));
    assert.equal(stoppedTrace.format, "follow-me-scenario-v1");
    assert.equal(stoppedTrace.config.surface, "water");
    assert.equal(stoppedTrace.config.waterproof, false);
    assert.equal(stoppedTrace.summary.success, false);
    assert.equal(stoppedTrace.summary.final_phase, "stopped");

    // 5. Live vendored Pyodide run #2: waterproof indoor shallow-water soccer_ball completes with tentacle water contact.
    await page.locator("#sandbox-target").selectOption("soccer_ball");
    await page.locator("#sandbox-setting").selectOption("indoor");
    await page.locator("#sandbox-waterproof").check();
    await page.locator("#sandbox-mass").fill("0.5");
    assert.equal(await page.locator("#download-trace").isDisabled(), true, "Editing controls after run must disable download");
    await page.locator("#run-scenario").click();
    await page.waitForFunction(() =>
      document.querySelector("#scenario-error").hidden &&
      /^1 \/ (?:[2-9]|[1-9]\d+)$/.test(document.querySelector("#frame-counter").textContent.trim()) &&
      !document.querySelector("#download-trace").disabled,
    null, { timeout: 120000 });
    assert.equal(await page.evaluate(() => window.__workerPostCount), 2);
    assert.match(await page.locator("#load-status").textContent(), /nothing was uploaded/i);

    const [waterproofDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("#download-trace").click(),
    ]);
    assert.equal(waterproofDownload.suggestedFilename(), "object_sandbox-soccer_ball-indoor-water-waterproof.trace.json");
    const waterproofTrace = JSON.parse(await readFile(await waterproofDownload.path(), "utf8"));
    assert.equal(waterproofTrace.format, "follow-me-scenario-v1");
    assert.equal(waterproofTrace.config.target_kind, "soccer_ball");
    assert.equal(waterproofTrace.config.setting, "indoor");
    assert.equal(waterproofTrace.config.surface, "water");
    assert.equal(waterproofTrace.config.waterproof, true);
    assert.equal(waterproofTrace.config.generic_mass_kg, 0.5);
    assert.equal(waterproofTrace.summary.success, true);
    assert.equal(waterproofTrace.summary.water_contact, true);
    assert.equal(waterproofTrace.summary.drone_water_contact, false);

    assert.deepEqual(workerEvents.filter((event) => event.startsWith("error:")), []);
    assert.equal(workerEvents.filter((event) => event === "finished").length, 2);
    assert.deepEqual(bad, []);
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);

    const receipt = {
      browser: browser.version(),
      presetsLoadedWithoutWorker: true,
      dirtySettingsDisabledDownload: true,
      invalidMassRefusedPreWorker: true,
      livePyodideStoppedWaterRunVerified: true,
      livePyodideWaterproofRunVerified: true,
      downloadedFiles: [
        presetDownload.suggestedFilename(),
        stoppedDownload.suggestedFilename(),
        waterproofDownload.suggestedFilename(),
      ],
      workerEvents,
      observedRequests: requests.length,
      methods: [...new Set(requests.map((entry) => entry[0]))],
      unexpectedRequestsOrSockets: bad,
      pageErrors,
      consoleErrors,
      inputSha256: hashes,
      limitations: "Offline synthetic browser simulation only with vendored Pyodide and three.js. No hardware, real coordinates, external requests, SITL, or flight validation.",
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
