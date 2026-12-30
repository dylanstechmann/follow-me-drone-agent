// Runs the repo's own Python in this browser tab with Pyodide, so a GPX recording is
// read and simulated without leaving the visitor's machine. Nothing is uploaded: the
// worker only fetches Pyodide and the package's .py files from this site.
import { errorText, loadPython } from "./python.js";
import { DETECTOR_PROFILES, WHOLE_FRAME_ONLY_DETECTORS } from "./detector-profiles.js";

const OPTION_KEYS = new Set([
  "follow_filtered", "close_approach_camera_gate_m", "camera", "camera_crop", "camera_detector",
  "range_sensor", "noise_m", "seed", "gnss_bias_en",
]);
const DETECTOR_PROFILE_SET = new Set(DETECTOR_PROFILES);
const WHOLE_FRAME_ONLY_DETECTOR_SET = new Set(WHOLE_FRAME_ONLY_DETECTORS);
const RANGE_SENSOR_KEYS = new Set(["ble", "tof", "ble_noise_db", "tof_noise_m", "seed"]);
const MAX_RANGE_NOISE = 100;
const MAX_GNSS_NOISE_M = 100;
const MAX_GNSS_BIAS_M = 500;

export const DEFAULT_PYTHON =
  "import json\nfrom follow_me.recording import run_gpx\ntry:\n    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None))\nfinally:\n    del gpx_text, gpx_second\nout";
export const OPTIONS_PYTHON =
  "import json\nfrom follow_me.recording import run_gpx\ntry:\n    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None, **json.loads(gpx_options)))\nfinally:\n    del gpx_text, gpx_second, gpx_options\nout";

function isPlainObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function isFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

export function stringifyStrictJson(value) {
  return JSON.stringify(value, (_key, item) => {
    if (typeof item === "number" && !Number.isFinite(item)) {
      throw new Error("Simulation options must not contain non-finite numbers.");
    }
    return item;
  });
}

function validateRangeSensor(sensor) {
  if (!isPlainObject(sensor) || !Object.keys(sensor).every((key) => RANGE_SENSOR_KEYS.has(key))) {
    throw new Error("Simulation options range_sensor must be an object of known options.");
  }
  const cleanSensor = {};
  for (const flag of ["ble", "tof"]) {
    if (Object.hasOwn(sensor, flag)) {
      const val = sensor[flag];
      if (typeof val !== "boolean") {
        throw new Error(`Simulation options range_sensor.${flag} must be a boolean.`);
      }
      cleanSensor[flag] = val;
    }
  }
  const ble = Object.hasOwn(cleanSensor, "ble") ? cleanSensor.ble : false;
  const tof = Object.hasOwn(cleanSensor, "tof") ? cleanSensor.tof : false;
  if (!(ble || tof)) {
    throw new Error("Simulation options range_sensor must enable ble, tof, or both.");
  }
  for (const noise of ["ble_noise_db", "tof_noise_m"]) {
    if (Object.hasOwn(sensor, noise)) {
      const val = sensor[noise];
      if (!isFiniteNumber(val) || val < 0 || val > MAX_RANGE_NOISE) {
        throw new Error(`Simulation options range_sensor.${noise} must be a finite number between 0 and ${MAX_RANGE_NOISE}.`);
      }
      cleanSensor[noise] = val;
    }
  }
  if (Object.hasOwn(sensor, "seed")) {
    const seed = sensor.seed;
    if (!Number.isSafeInteger(seed)) {
      throw new Error("Simulation options range_sensor.seed must be a safe integer.");
    }
    cleanSensor.seed = seed;
  }
  return cleanSensor;
}

function validateGnssBias(bias) {
  if (!Array.isArray(bias) || Object.getPrototypeOf(bias) !== Array.prototype || bias.length !== 2) {
    throw new Error("Simulation options gnss_bias_en must be a pair of finite numbers.");
  }
  if (!Object.hasOwn(bias, 0) || !Object.hasOwn(bias, 1)) {
    throw new Error("Simulation options gnss_bias_en must be a pair of finite numbers.");
  }
  const e = bias[0];
  const n = bias[1];
  if (
    !isFiniteNumber(e) || e < -MAX_GNSS_BIAS_M || e > MAX_GNSS_BIAS_M ||
    !isFiniteNumber(n) || n < -MAX_GNSS_BIAS_M || n > MAX_GNSS_BIAS_M
  ) {
    throw new Error(`Simulation options gnss_bias_en values must be finite numbers between -${MAX_GNSS_BIAS_M} and ${MAX_GNSS_BIAS_M}.`);
  }
  return [e === 0 ? 0 : e, n === 0 ? 0 : n];
}

// Validate whitelisted option keys/types into fresh plain objects and serialize with a strict
// finite-number replacer. Returns null when no options are set so the default call stays unchanged.
export function serializeWorkerOptions(options) {
  if (options == null) return null;
  if (!isPlainObject(options)) {
    throw new Error("Simulation options must be an object of known options.");
  }
  const keys = Object.keys(options);
  if (keys.length === 0) return null;
  if (!keys.every((key) => OPTION_KEYS.has(key))) {
    throw new Error("Simulation options must be an object of known options.");
  }
  const clean = {};
  for (const flag of ["follow_filtered", "camera", "camera_crop"]) {
    if (Object.hasOwn(options, flag)) {
      const val = options[flag];
      if (typeof val !== "boolean") {
        throw new Error(`Simulation options ${flag} must be a boolean.`);
      }
      clean[flag] = val;
    }
  }
  if (clean.camera_crop === true && clean.camera !== true) {
    throw new Error("Simulation options camera_crop requires camera to be true.");
  }
  if (Object.hasOwn(options, "camera_detector")) {
    const detector = options.camera_detector;
    if (typeof detector !== "string" || !DETECTOR_PROFILE_SET.has(detector)) {
      throw new Error("Simulation options camera_detector must be a known permissive detector profile.");
    }
    if (clean.camera !== true) {
      throw new Error("Simulation options camera_detector requires camera to be true.");
    }
    if (clean.camera_crop === true && WHOLE_FRAME_ONLY_DETECTOR_SET.has(detector)) {
      throw new Error(`Simulation options camera_crop is not supported with camera_detector ${detector}.`);
    }
    clean.camera_detector = detector;
  }
  if (Object.hasOwn(options, "close_approach_camera_gate_m")) {
    const gate = options.close_approach_camera_gate_m;
    if (!isFiniteNumber(gate) || gate <= 0) {
      throw new Error("Simulation options close_approach_camera_gate_m must be a finite number above zero.");
    }
    clean.close_approach_camera_gate_m = gate;
  }
  if (Object.hasOwn(options, "range_sensor")) {
    clean.range_sensor = validateRangeSensor(options.range_sensor);
  }
  if (Object.hasOwn(options, "noise_m")) {
    const noise = options.noise_m;
    if (!isFiniteNumber(noise) || noise < 0 || noise > MAX_GNSS_NOISE_M) {
      throw new Error(`Simulation options noise_m must be a finite number between 0 and ${MAX_GNSS_NOISE_M}.`);
    }
    clean.noise_m = noise === 0 ? 0 : noise;
  }
  if (Object.hasOwn(options, "seed")) {
    const seed = options.seed;
    if (!Number.isSafeInteger(seed)) {
      throw new Error("Simulation options seed must be a safe integer.");
    }
    clean.seed = seed === 0 ? 0 : seed;
  }
  if (Object.hasOwn(options, "gnss_bias_en")) {
    clean.gnss_bias_en = validateGnssBias(options.gnss_bias_en);
  }
  return stringifyStrictJson(clean);
}

export function clearPyodideGlobals(globals, names) {
  for (const name of names) {
    try {
      globals.delete(name);
    } catch {
      // Ignore keys already removed by Python's finally block or never set.
    }
  }
}

async function start() {
  const pyodide = await loadPython();
  pyodide.runPython("import follow_me.recording");
  return pyodide;
}

// Reset cached startup on any boot failure (including PythonError during import),
// while preserving a healthy loaded runtime across subsequent per-message errors.
export function createPyodideLoader(boot = start) {
  let ready = null;
  return function load() {
    if (!ready) {
      ready = Promise.resolve().then(boot).catch((error) => {
        ready = null;
        throw error;
      });
    }
    return ready;
  };
}

const getPyodide = createPyodideLoader(start);

export async function handleWorkerMessage(event, load = getPyodide) {
  const data = event && event.data && typeof event.data === "object" ? event.data : null;
  if (!data) return;
  const { id, text, second, options } = data;
  // Options are opt-in run_gpx keywords from the page; Python checks them again as untrusted input.
  let optionsJson;
  try {
    optionsJson = serializeWorkerOptions(options);
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
    return;
  }
  try {
    const pyodide = await load();
    self.postMessage({ id, status: "running" });
    let trace;
    try {
      pyodide.globals.set("gpx_text", text);
      pyodide.globals.set("gpx_second", second || "");
      let code = DEFAULT_PYTHON;
      if (optionsJson !== null) {
        pyodide.globals.set("gpx_options", optionsJson);
        code = OPTIONS_PYTHON;
      }
      trace = pyodide.runPython(code);
    } finally {
      clearPyodideGlobals(pyodide.globals, ["gpx_text", "gpx_second", "gpx_options"]);
    }
    self.postMessage({ id, trace });
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handleWorkerMessage(event));
}
