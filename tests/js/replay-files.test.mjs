import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DETECTOR_LABELS,
  DETECTOR_PROFILES,
  WHOLE_FRAME_ONLY_DETECTORS,
  buildSimOptions,
  detectorLabel,
  formatRecordingCommand,
  isWholeFrameOnlyDetector,
  replayFileKind,
  traceDownloadName,
  traceProblem,
} from "../../site/assets/replay-files.js";

const file = (name, size = 1) => ({ name, size });

test("routes complete local selections, including a trace without an extension", () => {
  assert.equal(replayFileKind([]), null);
  assert.equal(replayFileKind([file("example")]), "trace");
  assert.equal(replayFileKind([file("recording")], true), "recording");
  assert.equal(replayFileKind([file("one.GPX"), file("two.gpx")]), "recording");
});

test("reports ambiguous selections and oversized traces or recordings before parsing", () => {
  assert.throws(() => replayFileKind([file("a.json"), file("b.json")]), /one JSON/);
  assert.throws(() => replayFileKind([file("a.gpx"), file("b.json")]), /separately/);
  assert.throws(() => replayFileKind(["a", "b", "c"].map((x) => file(x + ".gpx"))), /one or two/);
  assert.throws(() => replayFileKind([file("a.json")], true), /trace picker/);
  for (const name of ["demo.json", "demo.gpx"]) {
    assert.throws(() => replayFileKind([file(name, 50_000_001)]), /50 MB/);
    assert.doesNotThrow(() => replayFileKind([file(name, 50_000_000)]));
  }
});

test("checks imported ticks before they replace the current offline replay", () => {
  const tick = { t: 0, mode: "hold", readings: [], command: { yaw: 0, forward: 0, climb: 0 } };
  const position = { x: 1, y: 2, variance: 0 };
  const trace = (second) => ({ format: "follow-me-trace/1", ticks: [tick, second] });
  assert.equal(traceProblem(trace({ ...tick, readings: [{ ...position, source: "fixture" }], estimate: position })), null);
  for (const [second, expected] of [
    [null, /Tick 2 needs a time/],
    [{ ...tick, t: Infinity }, /Tick 2 needs a time/],
    [{ ...tick, command: null }, /Tick 2 needs numeric/],
    [{ ...tick, readings: [null] }, /Tick 2, reading 1/],
    [{ ...tick, readings: [{ ...position, source: "fixture", variance: -1 }] }, /Tick 2, reading 1/],
    [{ ...tick, estimate: {} }, /Tick 2 has an invalid estimate/],
    [{ ...tick, attention: "wrong" }, /Tick 2 needs attention/],
  ]) {
    assert.match(traceProblem(trace(second)), expected);
  }
  assert.match(traceProblem({ ticks: [tick] }), /raw log/);
});

const simTick = (overrides = {}) => ({
  t: 0,
  mode: "tracking",
  readings: [],
  command: { yaw: 0, forward: 0, climb: 0 },
  world: { distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0] },
  ...overrides,
});

const simTrace = (overrides = {}) => ({
  format: "follow-me-trace/1",
  kind: "simulation",
  summary: {
    duration_s: 10,
    seconds_in_mode: { tracking: 10 },
    band_m: [3.79, 5.05],
    in_band_share: 1,
    too_close_share: 0,
    median_distance_m: 4.4,
    min_distance_m: 4.4,
    max_distance_m: 4.4,
    return_home_requested: false,
  },
  ticks: [simTick()],
  ...overrides,
});

const without = (object, key) => {
  const copy = { ...object };
  delete copy[key];
  return copy;
};

test("accepts a well-formed simulated follow trace", () => {
  assert.equal(traceProblem(simTrace()), null);
  const world = { distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0], second: [1, 2] };
  assert.equal(traceProblem(simTrace({ ticks: [simTick(), simTick({ world })] })), null);
  assert.equal(traceProblem(simTrace({ ticks: [simTick({ world: { ...world, second: null } })] })), null);
  assert.equal(traceProblem(simTrace({ summary: { ...simTrace().summary, in_band_share: undefined } })), null);
});

test("diagnoses a simulation summary the follow view cannot draw", () => {
  const summary = simTrace().summary;
  for (const [bad, expected] of [
    [{}, /Simulation summary needs a follow band/],
    [without(summary, "band_m"), /follow band/],
    [{ ...summary, band_m: [3.79] }, /follow band/],
    [{ ...summary, band_m: [3.79, Infinity] }, /follow band/],
    [{ ...summary, band_m: [5.05, 3.79] }, /follow band/],
    [without(summary, "seconds_in_mode"), /per-mode seconds/],
    [{ ...summary, seconds_in_mode: [] }, /per-mode seconds/],
    [{ ...summary, seconds_in_mode: { tracking: "10" } }, /per-mode seconds/],
    [{ ...summary, in_band_share: undefined, too_close_share: undefined }, /follow share/],
    [{ ...summary, too_close_share: "0" }, /follow share/],
  ]) {
    assert.match(traceProblem(simTrace({ summary: bad })), expected);
  }
});

test("diagnoses simulated ticks with incomplete worlds before the viewer draws them", () => {
  const world = () => ({ distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0] });
  const worldTick = (bad) => simTrace({ ticks: [simTick({ world: bad })] });
  for (const [bad, expected] of [
    [{}, /Tick 1 has an incomplete simulated world/],
    [without(world(), "distance"), /incomplete simulated world/],
    [{ ...world(), distance: Infinity }, /incomplete simulated world/],
    [without(world(), "rider"), /rider position/],
    [{ ...world(), rider: [0] }, /rider position/],
    [{ ...world(), rider: [0, "north"] }, /rider position/],
    [without(world(), "drone"), /drone position/],
    [{ ...world(), drone: [0, 4.4] }, /drone position/],
    [{ ...world(), drone: [0, 4.4, NaN] }, /drone position/],
    [{ ...world(), second: [1] }, /second-phone position/],
    [{ ...world(), second: [1, Infinity] }, /second-phone position/],
    [{ ...world(), second: "1,2" }, /second-phone position/],
  ]) {
    assert.match(traceProblem(worldTick(bad)), expected);
  }
  assert.match(traceProblem(simTrace({ ticks: [simTick(), simTick({ world: {} })] })), /Tick 2 has an incomplete simulated world/);
});

test("leaves non-simulation traces on the existing tick checks", () => {
  const tick = { t: 0, mode: "hold", readings: [], command: { yaw: 0, forward: 0, climb: 0 } };
  assert.equal(traceProblem({ format: "follow-me-trace/1", ticks: [tick] }), null);
  assert.equal(traceProblem({ format: "follow-me-trace/1", ticks: [{ ...tick, world: {} }] }), null);
});

const rangeCheck = (overrides = {}) => ({
  consistent: true,
  z_score: 0.4,
  variance_scale: 1,
  checked_sources: ["phone_gnss"],
  ...overrides,
});

test("accepts settings and range_check values the Replay panel can draw", () => {
  for (const check of [rangeCheck(), rangeCheck({ z_score: null }), rangeCheck({ consistent: false, variance_scale: 4.5, checked_sources: [] })]) {
    assert.equal(traceProblem(simTrace({ ticks: [simTick({ range_check: check })] })), null);
  }
  assert.equal(traceProblem(simTrace({ settings: { range_sensor: { ble: true }, camera: { simulated: true } } })), null);
  assert.equal(traceProblem(simTrace({ ticks: [simTick({ range_check: null })], settings: null })), null);
});

test("diagnoses malformed settings and range_check before the panel reads them", () => {
  for (const settings of [[], "x", 3, true]) {
    assert.match(traceProblem(simTrace({ settings })), /settings/);
  }
  for (const bad of [
    "bad", [], 7, true,
    rangeCheck({ consistent: "true" }),
    rangeCheck({ consistent: 1 }),
    rangeCheck({ consistent: undefined }),
    rangeCheck({ z_score: "3.0" }),
    rangeCheck({ z_score: NaN }),
    rangeCheck({ z_score: Infinity }),
    rangeCheck({ z_score: undefined }),
    rangeCheck({ variance_scale: 0 }),
    rangeCheck({ variance_scale: -1 }),
    rangeCheck({ variance_scale: "NaN" }),
    rangeCheck({ variance_scale: "2" }),
    rangeCheck({ variance_scale: Infinity }),
    rangeCheck({ variance_scale: undefined }),
    rangeCheck({ checked_sources: "phone_gnss" }),
    rangeCheck({ checked_sources: [123] }),
    rangeCheck({ checked_sources: ["a", null] }),
    rangeCheck({ checked_sources: undefined }),
  ]) {
    assert.match(traceProblem(simTrace({ ticks: [simTick(), simTick({ range_check: bad })] })), /Tick 2 has an invalid range check/);
  }
  const plain = { format: "follow-me-trace/1", ticks: [{ t: 0, mode: "hold", readings: [], command: { yaw: 0, forward: 0, climb: 0 }, range_check: "bad" }] };
  assert.match(traceProblem(plain), /Tick 1 has an invalid range check/);
});

test("buildSimOptions returns no options when everything is off", () => {
  assert.deepEqual(buildSimOptions({}), { options: null, error: null });
  assert.deepEqual(
    buildSimOptions({ followFiltered: false, camera: false, cameraGateText: "", ble: false, tof: false }),
    { options: null, error: null },
  );
  assert.deepEqual(buildSimOptions(), { options: null, error: null });
});

test("buildSimOptions maps the controls to run_gpx keyword options", () => {
  assert.deepEqual(buildSimOptions({ followFiltered: true }).options, { follow_filtered: true });
  assert.deepEqual(buildSimOptions({ camera: true }).options, { camera: true });
  assert.deepEqual(buildSimOptions({ camera: true, cameraGateText: "  6.5 " }).options, {
    camera: true,
    close_approach_camera_gate_m: 6.5,
  });
  assert.deepEqual(buildSimOptions({ camera: true, cameraGateText: "   " }).options, { camera: true });
  assert.deepEqual(buildSimOptions({ ble: true }).options, { range_sensor: { ble: true, tof: false } });
  assert.deepEqual(buildSimOptions({ tof: true }).options, { range_sensor: { ble: false, tof: true } });
  assert.deepEqual(buildSimOptions({ ble: true, tof: true }).options, { range_sensor: { ble: true, tof: true } });
  const all = buildSimOptions({ followFiltered: true, camera: true, cameraGateText: "5", ble: true, tof: true });
  assert.equal(all.error, null);
  assert.deepEqual(all.options, {
    follow_filtered: true,
    camera: true,
    close_approach_camera_gate_m: 5,
    range_sensor: { ble: true, tof: true },
  });
});

test("buildSimOptions ignores the gate while the simulated camera is off", () => {
  for (const text of ["12", "0", "abc", ""]) {
    assert.deepEqual(buildSimOptions({ camera: false, cameraGateText: text }), { options: null, error: null });
  }
});

test("buildSimOptions accepts valid scientific, decimal, and boundary camera gates", () => {
  for (const [text, expected] of [
    ["0.01", 0.01],
    ["6.04", 6.04],
    ["1e2", 100],
    [".5", 0.5],
    ["5.", 5],
    ["+5", 5],
  ]) {
    const result = buildSimOptions({ camera: true, cameraGateText: text });
    assert.equal(result.error, null, text);
    assert.deepEqual(result.options, { camera: true, close_approach_camera_gate_m: expected }, text);
  }
});

test("buildSimOptions refuses a bad camera gate before any worker is messaged", () => {
  for (const text of [
    "0", "0.004", "0.009", "-1", "-2", "abc", "not a number", "e",
    "NaN", "Infinity", "-Infinity", "1e999", "5m", "0x10", "1,5", "--1", ".",
  ]) {
    const result = buildSimOptions({ camera: true, cameraGateText: text, ble: true });
    assert.equal(result.options, null, text);
    assert.match(result.error, /camera gate/i, text);
  }
});

test("buildSimOptions handles cameraCrop, noiseMText, and biasEastText/biasNorthText with strict bounds", () => {
  assert.deepEqual(buildSimOptions({ camera: false, cameraCrop: true }), { options: null, error: null });
  assert.deepEqual(buildSimOptions({ camera: true, cameraCrop: true }), {
    options: { camera: true, camera_crop: true },
    error: null,
  });

  // Noise: empty, 0, -0 omitted; positive valid emitted; negative/overflow/garbage rejected.
  for (const text of ["", "   ", "0", "-0", "0.0"]) {
    assert.deepEqual(buildSimOptions({ noiseMText: text }), { options: null, error: null }, text);
  }
  assert.deepEqual(buildSimOptions({ noiseMText: " 2.5 " }), { options: { noise_m: 2.5 }, error: null });
  assert.deepEqual(buildSimOptions({ noiseMText: "100" }), { options: { noise_m: 100 }, error: null });
  for (const bad of ["-1", "-0.01", "101", "1e3", "abc", "NaN", "Infinity", "not a number"]) {
    const res = buildSimOptions({ noiseMText: bad, camera: true });
    assert.equal(res.options, null, bad);
    assert.match(res.error, /noise/i, bad);
  }

  // Bias: both empty/0/-0 omitted; non-zero emitted with -0 normalized to 0; out of [-500, 500] rejected.
  assert.deepEqual(buildSimOptions({ biasEastText: "-0", biasNorthText: "0" }), { options: null, error: null });
  assert.deepEqual(buildSimOptions({ biasEastText: "", biasNorthText: "" }), { options: null, error: null });
  const both = buildSimOptions({ biasEastText: "-12.5", biasNorthText: "3" });
  assert.deepEqual(both, { options: { gnss_bias_en: [-12.5, 3] }, error: null });
  const eastOnly = buildSimOptions({ biasEastText: "15", biasNorthText: "-0" });
  assert.deepEqual(eastOnly, { options: { gnss_bias_en: [15, 0] }, error: null });
  assert.equal(Object.is(eastOnly.options.gnss_bias_en[1], 0), true);
  assert.deepEqual(buildSimOptions({ biasEastText: "-500", biasNorthText: "500" }), {
    options: { gnss_bias_en: [-500, 500] },
    error: null,
  });
  for (const [east, north] of [
    ["501", "0"],
    ["-501", "0"],
    ["0", "501"],
    ["0", "-501"],
    ["NaN", "0"],
    ["0", "Infinity"],
    ["abc", ""],
    ["", "not a number"],
  ]) {
    const res = buildSimOptions({ biasEastText: east, biasNorthText: north });
    assert.equal(res.options, null, `${east},${north}`);
    assert.match(res.error, /bias/i, `${east},${north}`);
  }
});

test("traceDownloadName always returns a safe <stem>.trace.json filename", () => {
  const safePattern = /^[A-Za-z0-9][A-Za-z0-9._-]*\.trace\.json$/;
  assert.equal(traceDownloadName("example", "Example: three sources, made up"), "example.trace.json");
  assert.equal(traceDownloadName("sim-camera", "Example: camera"), "sim-camera.trace.json");
  assert.equal(traceDownloadName("gpx:my ride (1).gpx:4", "Your recording: my ride (1).gpx"), "my-ride-1.trace.json");
  assert.equal(traceDownloadName("gpx:CON.gpx:1", ""), "trace-CON.trace.json");
  assert.equal(traceDownloadName("file:nul.json:2", ""), "trace-nul.trace.json");
  assert.equal(traceDownloadName("gpx:LPT1.foo.gpx:3", ""), "trace-LPT1.foo.trace.json");
  for (const [key, label] of [
    ["example", "Example"],
    ["gpx:my ride (1).gpx:4", "Your recording"],
    ["file:../../evil/..trace.json:2", "Your file"],
    ["file:..\\..\\bad\\foo..bar.trace.json:7", ""],
    ["gpx:CON.gpx:1", ""],
    ["file:nul.json:2", ""],
    ["gpx:LPT1.foo.gpx:3", ""],
    [`gpx:CON.${"a".repeat(80)}.gpx:4`, ""],
    ["", ""],
    ["...", "..."],
    ["\x00\x07\x1f", "\n\t"],
    [`gpx:${"a".repeat(120)}.gpx:1`, ""],
  ]) {
    const out = traceDownloadName(key, label);
    assert.match(out, safePattern, `${key} -> ${out}`);
    assert.equal(out.includes(".."), false, `${key} -> ${out}`);
    assert.ok(out.length <= 80 + ".trace.json".length, `${key} -> ${out}`);
  }
});

test("formatRecordingCommand matches recording.main() CLI flags and baseline command", () => {
  const baseline = "PYTHONPATH=src python3 -m follow_me.recording --json RECORDING.gpx > recording.trace.json";
  assert.equal(formatRecordingCommand(), baseline);
  assert.equal(formatRecordingCommand(null), baseline);
  assert.equal(formatRecordingCommand({}), baseline);
  assert.equal(
    formatRecordingCommand({
      follow_filtered: true,
      camera: true,
      camera_crop: true,
      close_approach_camera_gate_m: 5.5,
      range_sensor: { ble: true, tof: true, ble_noise_db: 1.5, tof_noise_m: 0.05, seed: 9 },
      noise_m: 1.5,
      seed: 4,
      gnss_bias_en: [-10, 2.5],
    }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --follow-filtered --camera --camera-crop " +
      "--camera-gate 5.5 --ble --tof --ble-noise-db 1.5 --tof-noise-m 0.05 --range-seed 9 " +
      "--noise-m 1.5 --seed 4 --gnss-bias-east -10 --gnss-bias-north 2.5 RECORDING.gpx > recording.trace.json",
  );
  assert.equal(
    formatRecordingCommand({ camera: true, gnss_bias_en: [15, 0] }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera --gnss-bias-east 15 RECORDING.gpx > recording.trace.json",
  );
  // eslint-disable-next-line no-sparse-arrays
  const sparseBias = [, 5];
  sparseBias.length = 2;
  assert.equal(formatRecordingCommand({ gnss_bias_en: sparseBias }), baseline);
});

test("traceProblem validates optional settings.camera, settings.gnss_noise, and settings.gnss_bias_en", () => {
  assert.equal(
    traceProblem(simTrace({
      settings: {
        camera: { simulated: true, crop: true },
        gnss_noise: { sigma_m: 2.5, seed: 7, synthetic: true },
        gnss_bias_en: [-12.5, 3],
      },
    })),
    null,
  );
  // eslint-disable-next-line no-sparse-arrays
  const sparsePair = [, 5];
  sparsePair.length = 2;
  for (const [settings, expected] of [
    [{ camera: [] }, /camera settings/i],
    [{ camera: "yes" }, /camera settings/i],
    [{ camera: { simulated: "yes" } }, /camera settings/i],
    [{ camera: { simulated: true, crop: "yes" } }, /camera settings/i],
    [{ gnss_noise: [] }, /GNSS noise settings/i],
    [{ gnss_noise: { sigma_m: -1 } }, /GNSS noise settings/i],
    [{ gnss_noise: { sigma_m: NaN } }, /GNSS noise settings/i],
    [{ gnss_noise: { sigma_m: Infinity } }, /GNSS noise settings/i],
    [{ gnss_noise: { sigma_m: "2" } }, /GNSS noise settings/i],
    [{ gnss_noise: { sigma_m: 2, seed: 1.5 } }, /GNSS noise settings/i],
    [{ gnss_bias_en: [1] }, /GNSS bias settings/i],
    [{ gnss_bias_en: [1, 2, 3] }, /GNSS bias settings/i],
    [{ gnss_bias_en: [1, NaN] }, /GNSS bias settings/i],
    [{ gnss_bias_en: sparsePair }, /GNSS bias settings/i],
    [{ gnss_bias_en: "1,2" }, /GNSS bias settings/i],
  ]) {
    assert.match(traceProblem(simTrace({ settings })), expected, JSON.stringify(settings));
  }
});

test("buildSimOptions, formatRecordingCommand, and traceProblem handle cameraDetector profiles", () => {
  assert.equal(Object.isFrozen(DETECTOR_PROFILES), true);
  assert.equal(Object.isFrozen(WHOLE_FRAME_ONLY_DETECTORS), true);
  assert.equal(Object.isFrozen(DETECTOR_LABELS), true);
  assert.deepEqual(Object.keys(DETECTOR_LABELS), [...DETECTOR_PROFILES]);
  assert.equal(detectorLabel("yolox_tiny_int8"), "YOLOX-Tiny INT8");
  assert.equal(detectorLabel("future_det_v2"), "future_det_v2");
  assert.equal(detectorLabel("constructor"), "constructor");
  assert.equal(detectorLabel(null), "");
  assert.equal(isWholeFrameOnlyDetector("yolox_tiny_int8"), false);
  assert.equal(isWholeFrameOnlyDetector("ssdlite320"), true);
  assert.equal(isWholeFrameOnlyDetector("yolox_nano"), false);
  assert.equal(isWholeFrameOnlyDetector("yolox_tiny"), false);
  assert.equal(isWholeFrameOnlyDetector("__proto__"), false);
  assert.equal(isWholeFrameOnlyDetector(null), false);

  // Default empty detector omitted; ignored when camera is off.
  assert.deepEqual(buildSimOptions({ camera: false, cameraDetector: "yolox_tiny" }), { options: null, error: null });
  assert.deepEqual(buildSimOptions({ camera: true, cameraDetector: "" }), { options: { camera: true }, error: null });

  // Valid profiles (including yolox_nano) with and without crop.
  assert.deepEqual(buildSimOptions({ camera: true, cameraDetector: "yolox_nano", cameraCrop: true }), {
    options: { camera: true, camera_detector: "yolox_nano", camera_crop: true },
    error: null,
  });
  assert.deepEqual(buildSimOptions({ camera: true, cameraDetector: "yolox_tiny", cameraCrop: true }), {
    options: { camera: true, camera_detector: "yolox_tiny", camera_crop: true },
    error: null,
  });
  assert.deepEqual(buildSimOptions({ camera: true, cameraDetector: "yolox_tiny_int8", cameraCrop: true }), {
    options: { camera: true, camera_detector: "yolox_tiny_int8", camera_crop: true },
    error: null,
  });
  assert.deepEqual(buildSimOptions({ camera: true, cameraDetector: "ssdlite320" }), {
    options: { camera: true, camera_detector: "ssdlite320" },
    error: null,
  });

  // Unknown profile and whole-frame-only + crop rejected cleanly.
  assert.match(buildSimOptions({ camera: true, cameraDetector: "yolov8n" }).error, /detector profile/i);
  assert.equal(buildSimOptions({ camera: true, cameraDetector: "yolov8n" }).options, null);
  for (const [wholeOnly, label] of [["ssdlite320", "SSDLite320"]]) {
    const res = buildSimOptions({ camera: true, cameraDetector: wholeOnly, cameraCrop: true });
    assert.equal(res.options, null, wholeOnly);
    assert.match(res.error, /Crop is not available/i, wholeOnly);
    assert.ok(res.error.includes(label), `${wholeOnly} error must use human label ${label}: ${res.error}`);
  }

  // formatRecordingCommand emits --camera-detector only when valid & camera=true,
  // and never emits --camera-crop alongside a whole-frame-only profile.
  assert.equal(
    formatRecordingCommand({ camera: true, camera_detector: "yolox_nano", camera_crop: true }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera --camera-detector yolox_nano --camera-crop RECORDING.gpx > recording.trace.json",
  );
  assert.equal(
    formatRecordingCommand({ camera: true, camera_detector: "yolox_tiny", camera_crop: true }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera --camera-detector yolox_tiny --camera-crop RECORDING.gpx > recording.trace.json",
  );
  assert.equal(
    formatRecordingCommand({ camera: true, camera_detector: "ssdlite320" }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera --camera-detector ssdlite320 RECORDING.gpx > recording.trace.json",
  );
  assert.equal(
    formatRecordingCommand({ camera: true, camera_detector: "yolox_tiny_int8", camera_crop: true }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera --camera-detector yolox_tiny_int8 --camera-crop RECORDING.gpx > recording.trace.json",
  );
  for (const wholeOnly of ["ssdlite320"]) {
    assert.equal(
      formatRecordingCommand({ camera: true, camera_detector: wholeOnly, camera_crop: true }),
      `PYTHONPATH=src python3 -m follow_me.recording --json --camera --camera-detector ${wholeOnly} RECORDING.gpx > recording.trace.json`,
      wholeOnly,
    );
  }
  assert.equal(
    formatRecordingCommand({ camera: true, camera_detector: "unknown" }),
    "PYTHONPATH=src python3 -m follow_me.recording --json --camera RECORDING.gpx > recording.trace.json",
  );

  // traceProblem accepts known profiles and forward-compatible safe detector IDs for display,
  // while rejecting malformed detector strings/types and whole-frame-only + crop combinations.
  assert.equal(traceProblem(simTrace({ settings: { camera: { simulated: true, detector: "yolox_nano", crop: true } } })), null);
  assert.equal(traceProblem(simTrace({ settings: { camera: { simulated: true, detector: "yolox_s", crop: true } } })), null);
  assert.equal(traceProblem(simTrace({ settings: { camera: { simulated: true, detector: "yolox_tiny_int8", crop: true } } })), null);
  assert.equal(traceProblem(simTrace({ settings: { camera: { simulated: true, detector: "future_det_v2" } } })), null);
  for (const badCam of [
    { simulated: true, detector: "" },
    { simulated: true, detector: "bad space" },
    { simulated: true, detector: "../evil" },
    { simulated: true, detector: "x".repeat(65) },
    { simulated: true, detector: 42 },
    { simulated: true, detector: "ssdlite320", crop: true },
  ]) {
    assert.match(traceProblem(simTrace({ settings: { camera: badCam } })), /camera settings/i, JSON.stringify(badCam));
  }
});
