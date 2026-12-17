// Runs the repo's own Python in this browser tab with Pyodide, so a GPX recording is
// read and simulated without leaving the visitor's machine. Nothing is uploaded: the
// worker only fetches Pyodide and the package's .py files from this site.
import { errorText, loadPython } from "./python.js";

let ready = null;

const OPTION_KEYS = new Set(["follow_filtered", "close_approach_camera_gate_m", "camera", "range_sensor"]);
const RANGE_SENSOR_KEYS = new Set(["ble", "tof", "ble_noise_db", "tof_noise_m", "seed"]);
const MAX_RANGE_NOISE = 100;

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
  for (const flag of ["ble", "tof"]) {
    if (Object.hasOwn(sensor, flag) && typeof sensor[flag] !== "boolean") {
      throw new Error(`Simulation options range_sensor.${flag} must be a boolean.`);
    }
  }
  for (const noise of ["ble_noise_db", "tof_noise_m"]) {
    if (Object.hasOwn(sensor, noise) && (!isFiniteNumber(sensor[noise]) || sensor[noise] < 0 || sensor[noise] > MAX_RANGE_NOISE)) {
      throw new Error(`Simulation options range_sensor.${noise} must be a finite number between 0 and ${MAX_RANGE_NOISE}.`);
    }
  }
  if (Object.hasOwn(sensor, "seed") && !Number.isInteger(sensor.seed)) {
    throw new Error("Simulation options range_sensor.seed must be an integer.");
  }
}

// Validate whitelisted option keys/types and serialize with a strict finite-number replacer.
// Returns null when no options are set so the default run_gpx() call stays unchanged.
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
  for (const flag of ["follow_filtered", "camera"]) {
    if (Object.hasOwn(options, flag) && typeof options[flag] !== "boolean") {
      throw new Error(`Simulation options ${flag} must be a boolean.`);
    }
  }
  if (Object.hasOwn(options, "close_approach_camera_gate_m")) {
    const gate = options.close_approach_camera_gate_m;
    if (!isFiniteNumber(gate) || gate <= 0) {
      throw new Error("Simulation options close_approach_camera_gate_m must be a finite number above zero.");
    }
  }
  if (Object.hasOwn(options, "range_sensor")) {
    validateRangeSensor(options.range_sensor);
  }
  return stringifyStrictJson(options);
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

async function getPyodide() {
  ready = ready || start();
  return ready;
}

export async function handleWorkerMessage(event, load = getPyodide) {
  const { id, text, second, options } = event.data;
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
    // A Python error carries its type; anything else means Pyodide did not load, so retry next time.
    if (!(error && error.type)) ready = null;
    self.postMessage({ id, error: errorText(error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handleWorkerMessage(event));
}
