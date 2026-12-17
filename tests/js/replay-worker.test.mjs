import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULT_PYTHON,
  OPTIONS_PYTHON,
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
});

test("serializeWorkerOptions rejects bad types, non-plain objects, unknown keys, and non-finite numbers", () => {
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
  ]) {
    assert.throws(() => serializeWorkerOptions(bad), /Simulation options/i, JSON.stringify(bad));
  }
  assert.throws(() => stringifyStrictJson({ close_approach_camera_gate_m: NaN }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ close_approach_camera_gate_m: Infinity }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ nested: { v: -Infinity } }), /non-finite/i);
  // Getter changing to NaN during stringify is still caught by the replacer.
  let reads = 0;
  const shifting = {
    get close_approach_camera_gate_m() {
      reads += 1;
      return reads === 1 ? 5 : NaN;
    },
  };
  assert.throws(() => serializeWorkerOptions(shifting), /non-finite/i);
});

test("handleWorkerMessage validates options before loading/globals, keeps default call clean, and clears globals in finally", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    let loads = 0;
    const makePyodide = ({ throwOnRun = false, throwOnMissingDelete = false } = {}) => {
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
          if (throwOnRun) {
            const err = new Error("ValueError: simulated python failure");
            err.type = "ValueError";
            throw err;
          }
          return '{"ok":true}';
        },
      };
    };

    // 1. Invalid options must fail BEFORE load() or setting gpx_text.
    await handleWorkerMessage(
      { data: { id: 1, text: "<gpx/>", second: null, options: { close_approach_camera_gate_m: NaN } } },
      async () => { loads += 1; return makePyodide(); },
    );
    assert.equal(loads, 0);
    assert.equal(posted.length, 1);
    assert.equal(posted[0].id, 1);
    assert.match(posted[0].error, /Simulation options/i);

    // 2. Default (no options) uses exact DEFAULT_PYTHON without gpx_options and cleans up missing keys safely.
    posted.length = 0;
    const pyDefault = makePyodide({ throwOnMissingDelete: true });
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
    const pyFail = makePyodide({ throwOnRun: true });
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
