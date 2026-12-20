// Custom sandbox settings are evaluated by the repo's Python in this tab. The worker
// fetches only the site's pinned Pyodide and package modules; nothing is uploaded.
import {
  clearPyodideGlobals,
  createPyodideLoader,
  errorText,
  loadPython,
  stringifyStrictJson,
} from "./python.js";

const CONFIG_KEYS = new Set(["target_kind", "setting", "surface", "waterproof", "generic_mass_kg"]);
const TARGET_KINDS = new Set(["object", "generic", "generic_object", "soccer_ball", "soda_can", "pennyboard"]);
const SETTINGS = new Set(["indoor", "outdoor"]);
const SURFACES = new Set(["land", "water"]);
const MIN_MASS_KG = 0.05;
const MAX_MASS_KG = 20;

export const SCENARIO_PYTHON =
  "import json\nfrom follow_me.scenario import sandbox_config, trace_scenario\ntry:\n    options = json.loads(scenario_json)\n    result = trace_scenario(sandbox_config(**options))\n    out = json.dumps(result, allow_nan=False, separators=(',', ':'))\nfinally:\n    del scenario_json\nout";

function isPlainObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

// Single-read validation into a fresh plain object closes NaN -> null fallback,
// getter TOCTOU, and toJSON traps before Pyodide is loaded or invoked.
export function serializeScenarioConfig(config) {
  if (!isPlainObject(config)) {
    throw new Error("Scenario configuration must be a plain object.");
  }
  const keys = Object.keys(config);
  if (!keys.every((key) => CONFIG_KEYS.has(key))) {
    throw new Error("Scenario configuration contains unknown settings.");
  }
  const clean = {};
  if (Object.hasOwn(config, "target_kind")) {
    const val = config.target_kind;
    if (typeof val !== "string" || !TARGET_KINDS.has(val)) {
      throw new Error("Scenario configuration target_kind is not supported.");
    }
    clean.target_kind = val;
  }
  if (Object.hasOwn(config, "setting")) {
    const val = config.setting;
    if (typeof val !== "string" || !SETTINGS.has(val)) {
      throw new Error("Scenario configuration setting must be indoor or outdoor.");
    }
    clean.setting = val;
  }
  if (Object.hasOwn(config, "surface")) {
    const val = config.surface;
    if (typeof val !== "string" || !SURFACES.has(val)) {
      throw new Error("Scenario configuration surface must be land or water.");
    }
    clean.surface = val;
  }
  if (Object.hasOwn(config, "waterproof")) {
    const val = config.waterproof;
    if (typeof val !== "boolean") {
      throw new Error("Scenario configuration waterproof must be a boolean.");
    }
    clean.waterproof = val;
  }
  if (Object.hasOwn(config, "generic_mass_kg")) {
    const val = config.generic_mass_kg;
    if (typeof val !== "number" || !Number.isFinite(val) || val < MIN_MASS_KG || val > MAX_MASS_KG) {
      throw new Error(
        `Scenario configuration generic_mass_kg must be a finite number between ${MIN_MASS_KG} and ${MAX_MASS_KG}.`,
      );
    }
    clean.generic_mass_kg = val;
  }
  return stringifyStrictJson(clean, "Scenario configuration must not contain non-finite numbers.");
}

async function start() {
  const pyodide = await loadPython();
  pyodide.runPython("import follow_me.scenario");
  return pyodide;
}

const getPyodide = createPyodideLoader(start);

export async function handleWorkerMessage(event, load = getPyodide) {
  const data = event && event.data && typeof event.data === "object" ? event.data : null;
  if (!data) return;
  const { id, config } = data;
  let scenarioJson;
  try {
    scenarioJson = serializeScenarioConfig(config);
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
    return;
  }
  try {
    self.postMessage({ id, status: "loading" });
    const pyodide = await load();
    self.postMessage({ id, status: "running" });
    let trace;
    try {
      pyodide.globals.set("scenario_json", scenarioJson);
      trace = pyodide.runPython(SCENARIO_PYTHON);
    } finally {
      clearPyodideGlobals(pyodide.globals, ["scenario_json"]);
    }
    self.postMessage({ id, trace });
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handleWorkerMessage(event));
}
