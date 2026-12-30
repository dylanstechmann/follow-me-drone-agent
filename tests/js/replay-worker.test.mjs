import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULT_PYTHON,
  OPTIONS_PYTHON,
  createPyodideLoader,
  handleWorkerMessage,
  serializeWorkerOptions,
  stringifyStrictJson,
} from "../../site/assets/replay-worker.js";

test("serializeWorkerOptions returns null for absent or empty options and strict JSON for valid options", () => {
  assert.equal(serializeWorkerOptions(undefined), null);
  assert.equal(serializeWorkerOptions(null), null);
  assert.equal(serializeWorkerOptions({}), null);
  const json = serializeWorkerOptions({
    follow_filtered: true,
    camera: true,
    close_approach_camera_gate_m: 6.04,
    range_sensor: { ble: true, tof: false, ble_noise_db: 1.5, tof_noise_m: 0, seed: 7 },
  });
  assert.deepEqual(JSON.parse(json), {
    follow_filtered: true,
    camera: true,
    close_approach_camera_gate_m: 6.04,
    range_sensor: { ble: true, tof: false, ble_noise_db: 1.5, tof_noise_m: 0, seed: 7 },
  });
  assert.deepEqual(
    JSON.parse(serializeWorkerOptions({ range_sensor: { ble: true, seed: Number.MAX_SAFE_INTEGER } })),
    { range_sensor: { ble: true, seed: Number.MAX_SAFE_INTEGER } },
  );
});

test("serializeWorkerOptions rejects bad types, non-plain objects, disabled sensors, unsafe seeds, unknown keys, and non-finite numbers", () => {
  for (const bad of [
    [],
    "bad",
    42,
    true,
    new Date(),
    { bogus: true },
    { follow_filtered: "yes" },
    { follow_filtered: 1 },
    { camera: 1 },
    { camera: "true" },
    { close_approach_camera_gate_m: true },
    { close_approach_camera_gate_m: null },
    { close_approach_camera_gate_m: "6" },
    { close_approach_camera_gate_m: NaN },
    { close_approach_camera_gate_m: Infinity },
    { close_approach_camera_gate_m: -Infinity },
    { close_approach_camera_gate_m: 0 },
    { close_approach_camera_gate_m: -1 },
    { range_sensor: [] },
    { range_sensor: null },
    { range_sensor: "ble" },
    { range_sensor: new Date() },
    { range_sensor: {} },
    { range_sensor: { ble: false, tof: false } },
    { range_sensor: { seed: 1 } },
    { range_sensor: { ble: true, bogus: 1 } },
    { range_sensor: { ble: 1 } },
    { range_sensor: { tof: "yes" } },
    { range_sensor: { ble: true, ble_noise_db: true } },
    { range_sensor: { ble: true, ble_noise_db: NaN } },
    { range_sensor: { ble: true, ble_noise_db: Infinity } },
    { range_sensor: { ble: true, ble_noise_db: -1 } },
    { range_sensor: { ble: true, ble_noise_db: 101 } },
    { range_sensor: { tof: true, tof_noise_m: NaN } },
    { range_sensor: { tof: true, tof_noise_m: Infinity } },
    { range_sensor: { tof: true, tof_noise_m: -0.1 } },
    { range_sensor: { tof: true, tof_noise_m: 101 } },
    { range_sensor: { ble: true, seed: true } },
    { range_sensor: { ble: true, seed: 1.5 } },
    { range_sensor: { ble: true, seed: NaN } },
    { range_sensor: { ble: true, seed: "1" } },
    { range_sensor: { ble: true, seed: 1e21 } },
    { range_sensor: { ble: true, seed: Number.MAX_SAFE_INTEGER + 1 } },
    { range_sensor: { ble: true, seed: Number.MIN_SAFE_INTEGER - 1 } },
  ]) {
    assert.throws(() => serializeWorkerOptions(bad), /Simulation options/i, JSON.stringify(bad));
  }
  assert.throws(() => stringifyStrictJson({ close_approach_camera_gate_m: NaN }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ close_approach_camera_gate_m: Infinity }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ nested: { v: -Infinity } }), /non-finite/i);
});

test("serializeWorkerOptions copies single-read values into fresh clean objects, closing getter TOCTOU and toJSON traps", () => {
  let gateReads = 0;
  const shiftingGate = {
    get close_approach_camera_gate_m() {
      gateReads += 1;
      return gateReads === 1 ? 5 : NaN;
    },
  };
  assert.equal(serializeWorkerOptions(shiftingGate), '{"close_approach_camera_gate_m":5}');
  assert.equal(gateReads, 1);

  let toJsonCalled = 0;
  const sensorTrap = { ble: true };
  Object.defineProperty(sensorTrap, "toJSON", {
    value() {
      toJsonCalled += 1;
      return { evil: true };
    },
    enumerable: false,
  });
  const topTrap = { camera: true, range_sensor: sensorTrap };
  Object.defineProperty(topTrap, "toJSON", {
    value() {
      toJsonCalled += 1;
      return { evil: true };
    },
    enumerable: false,
  });
  assert.deepEqual(JSON.parse(serializeWorkerOptions(topTrap)), {
    camera: true,
    range_sensor: { ble: true },
  });
  assert.equal(toJsonCalled, 0);
});

test("serializeWorkerOptions validates camera_crop, noise_m, seed, and gnss_bias_en including TOCTOU array traps", () => {
  const valid = serializeWorkerOptions({
    camera: true,
    camera_crop: true,
    noise_m: 2.5,
    seed: -7,
    gnss_bias_en: [-12.5, -0],
  });
  assert.equal(valid.includes("-0"), false);
  assert.deepEqual(JSON.parse(valid), {
    camera: true,
    camera_crop: true,
    noise_m: 2.5,
    seed: -7,
    gnss_bias_en: [-12.5, 0],
  });

  class ArraySubclass extends Array {}
  const sub = new ArraySubclass();
  sub.push(1, 2);
  // eslint-disable-next-line no-sparse-arrays
  const sparse = [, 0];
  sparse.length = 2;

  for (const bad of [
    { camera_crop: true },
    { camera: false, camera_crop: true },
    { camera: true, camera_crop: "yes" },
    { camera: true, camera_crop: 1 },
    { noise_m: -0.1 },
    { noise_m: 100.1 },
    { noise_m: NaN },
    { noise_m: Infinity },
    { noise_m: "2" },
    { noise_m: true },
    { seed: true },
    { seed: 1.5 },
    { seed: NaN },
    { seed: "3" },
    { seed: Number.MAX_SAFE_INTEGER + 1 },
    { seed: Number.MIN_SAFE_INTEGER - 1 },
    { gnss_bias_en: "12" },
    { gnss_bias_en: { 0: 1, 1: 2, length: 2 } },
    { gnss_bias_en: [1] },
    { gnss_bias_en: [1, 2, 3] },
    { gnss_bias_en: [501, 0] },
    { gnss_bias_en: [0, -501] },
    { gnss_bias_en: [NaN, 0] },
    { gnss_bias_en: [0, Infinity] },
    { gnss_bias_en: ["1", 0] },
    { gnss_bias_en: [true, 0] },
    { gnss_bias_en: sub },
    { gnss_bias_en: sparse },
  ]) {
    assert.throws(() => serializeWorkerOptions(bad), /Simulation options/i, JSON.stringify(bad));
  }

  // Single-read TOCTOU trap on gnss_bias_en element getter and toJSON trap.
  let reads = 0;
  const shiftingBias = [0, 0];
  Object.defineProperty(shiftingBias, 0, {
    enumerable: true,
    get() {
      reads += 1;
      return reads === 1 ? -15 : NaN;
    },
  });
  let toJsonCalled = 0;
  Object.defineProperty(shiftingBias, "toJSON", {
    enumerable: false,
    value() {
      toJsonCalled += 1;
      return [9999, 9999];
    },
  });
  const serialized = serializeWorkerOptions({ gnss_bias_en: shiftingBias });
  assert.deepEqual(JSON.parse(serialized), { gnss_bias_en: [-15, 0] });
  assert.equal(reads, 1);
  assert.equal(toJsonCalled, 0);
});

test("serializeWorkerOptions validates camera_detector allowlist, camera/crop compatibility, and single-read TOCTOU", () => {
  assert.deepEqual(
    JSON.parse(serializeWorkerOptions({ camera: true, camera_detector: "yolox_nano", camera_crop: true })),
    { camera: true, camera_crop: true, camera_detector: "yolox_nano" },
  );
  assert.deepEqual(
    JSON.parse(serializeWorkerOptions({ camera: true, camera_detector: "yolox_tiny", camera_crop: true })),
    { camera: true, camera_crop: true, camera_detector: "yolox_tiny" },
  );
  assert.deepEqual(
    JSON.parse(serializeWorkerOptions({ camera: true, camera_detector: "yolox_tiny_int8" })),
    { camera: true, camera_detector: "yolox_tiny_int8" },
  );
  assert.deepEqual(
    JSON.parse(serializeWorkerOptions({ camera: true, camera_detector: "ssdlite320", camera_crop: false })),
    { camera: true, camera_crop: false, camera_detector: "ssdlite320" },
  );

  for (const bad of [
    { camera_detector: "yolox_tiny" },
    { camera: false, camera_detector: "yolox_tiny" },
    { camera: true, camera_detector: "" },
    { camera: true, camera_detector: "yolov8n" },
    { camera: true, camera_detector: 123 },
    { camera: true, camera_detector: true },
    { camera: true, camera_detector: "yolox_tiny_int8", camera_crop: true },
    { camera: true, camera_detector: "ssdlite320", camera_crop: true },
  ]) {
    assert.throws(() => serializeWorkerOptions(bad), /Simulation options/i, JSON.stringify(bad));
  }

  let detReads = 0;
  const shiftingDetector = {
    camera: true,
    get camera_detector() {
      detReads += 1;
      return detReads === 1 ? "yolox_s" : "bogus";
    },
  };
  assert.deepEqual(JSON.parse(serializeWorkerOptions(shiftingDetector)), {
    camera: true,
    camera_detector: "yolox_s",
  });
  assert.equal(detReads, 1);
});

function makeMockPyodide({ throwOnRun = null, throwOnMissingDelete = false } = {}) {
  const store = new Map();
  const deleted = [];
  const ran = [];
  return {
    store,
    deleted,
    ran,
    globals: {
      set(k, v) { store.set(k, v); },
      delete(k) {
        deleted.push(k);
        if (!store.has(k) && throwOnMissingDelete) throw new Error(`missing key ${k}`);
        return store.delete(k);
      },
    },
    runPython(code) {
      ran.push(code);
      const err = typeof throwOnRun === "function" ? throwOnRun() : throwOnRun;
      if (err) throw err;
      return '{"ok":true}';
    },
  };
}

test("handleWorkerMessage validates options before loading/globals, ignores non-object data, keeps default call clean, and clears globals in finally", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    let loads = 0;
    const countLoad = async () => { loads += 1; return makeMockPyodide(); };

    // 0. Non-object / null event.data is ignored without throwing or messaging.
    for (const badEvent of [{ data: null }, { data: undefined }, { data: "bad" }, null]) {
      await handleWorkerMessage(badEvent, countLoad);
    }
    assert.equal(loads, 0);
    assert.equal(posted.length, 0);

    // 1. Invalid options must fail BEFORE load() or setting gpx_text.
    await handleWorkerMessage(
      { data: { id: 1, text: "<gpx/>", second: null, options: { close_approach_camera_gate_m: NaN } } },
      countLoad,
    );
    assert.equal(loads, 0);
    assert.equal(posted.length, 1);
    assert.equal(posted[0].id, 1);
    assert.match(posted[0].error, /Simulation options/i);

    // 2. Default (no options) uses exact DEFAULT_PYTHON without gpx_options and cleans up missing keys safely.
    posted.length = 0;
    const pyDefault = makeMockPyodide({ throwOnMissingDelete: true });
    await handleWorkerMessage(
      { data: { id: 2, text: "GPX1", second: null } },
      async () => pyDefault,
    );
    assert.deepEqual(posted, [{ id: 2, status: "running" }, { id: 2, trace: '{"ok":true}' }]);
    assert.deepEqual(pyDefault.ran, [DEFAULT_PYTHON]);
    assert.equal(DEFAULT_PYTHON.includes("gpx_options"), false);
    assert.equal(pyDefault.store.size, 0);
    assert.deepEqual(pyDefault.deleted, ["gpx_text", "gpx_second", "gpx_options"]);

    // 3. Throw during runPython still deletes gpx_text, gpx_second, and gpx_options via JS finally.
    posted.length = 0;
    const pyErr = new Error("ValueError: simulated python failure");
    pyErr.type = "ValueError";
    const pyFail = makeMockPyodide({ throwOnRun: pyErr });
    await handleWorkerMessage(
      { data: { id: 3, text: "SECRET-GPX", second: "SECRET-2", options: { camera: true } } },
      async () => pyFail,
    );
    assert.equal(posted[0].status, "running");
    assert.equal(posted[1].error, "simulated python failure");
    assert.deepEqual(pyFail.ran, [OPTIONS_PYTHON]);
    assert.equal(pyFail.store.size, 0);
    assert.deepEqual(pyFail.deleted, ["gpx_text", "gpx_second", "gpx_options"]);
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});

test("createPyodideLoader resets cached startup on PythonError and preserves healthy runtime on post-load errors", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    // (a) A PythonError during start() clears cached ready so the next call retries.
    let startAttempts = 0;
    const healthy = makeMockPyodide();
    const retryLoader = createPyodideLoader(async () => {
      startAttempts += 1;
      if (startAttempts === 1) {
        const err = new Error("ImportError: transient module load failure");
        err.type = "ImportError";
        throw err;
      }
      return healthy;
    });
    await handleWorkerMessage({ data: { id: 10, text: "GPX" } }, retryLoader);
    assert.equal(startAttempts, 1);
    assert.equal(posted[0].id, 10);
    assert.match(posted[0].error, /ImportError/);
    posted.length = 0;
    await handleWorkerMessage({ data: { id: 11, text: "GPX" } }, retryLoader);
    assert.equal(startAttempts, 2);
    assert.deepEqual(posted, [{ id: 11, status: "running" }, { id: 11, trace: '{"ok":true}' }]);

    // (b) A post-load plain JS error does NOT invalidate a healthy cached Pyodide runtime.
    posted.length = 0;
    let bootCount = 0;
    let runCalls = 0;
    const flakyPostLoad = makeMockPyodide({
      throwOnRun() {
        runCalls += 1;
        return runCalls === 1 ? new Error("post-load JS failure") : null;
      },
    });
    const steadyLoader = createPyodideLoader(async () => {
      bootCount += 1;
      return flakyPostLoad;
    });
    await handleWorkerMessage({ data: { id: 12, text: "GPX" } }, steadyLoader);
    assert.equal(bootCount, 1);
    assert.equal(posted[1].error, "post-load JS failure");
    posted.length = 0;
    await handleWorkerMessage({ data: { id: 13, text: "GPX" } }, steadyLoader);
    assert.equal(bootCount, 1, "post-load error must not discard a healthy cached Pyodide runtime");
    assert.deepEqual(posted, [{ id: 13, status: "running" }, { id: 13, trace: '{"ok":true}' }]);
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});
