// Runs the repo's follow logic on the rider's box from the camera page, in this tab,
// with Pyodide. follow_me.camera_view keeps one council between frames, so a lost
// rider is timed as on the drone. Only the box's position and size arrive here.
import {
  clearPyodideGlobals,
  createPyodideLoader,
  errorText,
  loadPython,
  stringifyStrictJson,
} from "./python.js";

const TEMP_GLOBALS = ["setup_json", "s", "frame_json", "f"];

export const SETUP_PYTHON =
  "try:\n    s = json.loads(setup_json)\n    view = CameraView(s['hfov'], s['aspect'])\nfinally:\n    globals().pop('setup_json', None)\n    globals().pop('s', None)";
export const STEP_PYTHON =
  "try:\n    f = json.loads(frame_json)\n    out = json.dumps(view.step(f['now'], f['box']), allow_nan=False)\nfinally:\n    globals().pop('frame_json', None)\n    globals().pop('f', None)\nout";

function isPlainObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function isFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

// Single-read validation into a fresh plain object closes NaN, getter TOCTOU, and toJSON traps.
export function serializeSetupPayload(msg) {
  if (!isPlainObject(msg)) {
    throw new Error("Camera setup payload must be a plain object.");
  }
  const hfov = msg.hfov;
  const aspect = msg.aspect;
  if (!isFiniteNumber(hfov) || hfov < 10 || hfov > 170) {
    throw new Error("Camera setup hfov must be a finite number between 10 and 170 degrees.");
  }
  if (!isFiniteNumber(aspect) || aspect <= 0) {
    throw new Error("Camera setup aspect must be a finite positive number.");
  }
  const halfTan = Math.tan((hfov * Math.PI) / 360) / aspect;
  const vfovDeg = (2 * Math.atan(halfTan) * 180) / Math.PI;
  if (
    !Number.isFinite(halfTan) || halfTan <= 0 ||
    !Number.isFinite(vfovDeg) || vfovDeg <= 0 || vfovDeg >= 180 ||
    !Number.isFinite((1 / halfTan) * (1 / halfTan))
  ) {
    throw new Error("Camera setup aspect produced an invalid vertical field of view.");
  }
  return stringifyStrictJson({ hfov, aspect }, "Camera setup must not contain non-finite numbers.");
}

export function serializeStepPayload(msg) {
  if (!isPlainObject(msg)) {
    throw new Error("Camera frame payload must be a plain object.");
  }
  const now = msg.now;
  if (!isFiniteNumber(now)) {
    throw new Error("Camera frame timestamp must be a finite number.");
  }
  const rawBox = msg.box;
  let cleanBox = null;
  if (rawBox !== null && rawBox !== undefined) {
    if (!isPlainObject(rawBox)) {
      throw new Error("Camera frame box must be a plain object or null.");
    }
    const cx = rawBox.cx;
    const cy = rawBox.cy;
    const height = rawBox.height;
    if (!isFiniteNumber(cx) || !isFiniteNumber(cy) || !isFiniteNumber(height) || height < 0) {
      throw new Error("Camera frame box requires finite cx, cy, and non-negative height.");
    }
    cleanBox = { cx, cy, height };
  }
  return stringifyStrictJson({ now, box: cleanBox }, "Camera frame must not contain non-finite numbers.");
}

async function start() {
  const pyodide = await loadPython();
  pyodide.runPython("import json\nfrom follow_me.camera_view import CameraView\nview = CameraView()");
  return pyodide;
}

const getPyodide = createPyodideLoader(start);

export async function handleWorkerMessage(event, load = getPyodide) {
  const data = event && event.data && typeof event.data === "object" ? event.data : null;
  if (!data) return;
  const id = data.id;
  const kind = data.kind;
  if (kind !== "setup" && kind !== "step") {
    self.postMessage({ id, error: "Unsupported camera follow worker message kind." });
    return;
  }
  let payloadJson;
  try {
    payloadJson = kind === "setup" ? serializeSetupPayload(data) : serializeStepPayload(data);
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
    return;
  }
  try {
    const pyodide = await load();
    if (kind === "setup") {
      try {
        pyodide.globals.set("setup_json", payloadJson);
        pyodide.runPython(SETUP_PYTHON);
      } finally {
        clearPyodideGlobals(pyodide.globals, TEMP_GLOBALS);
      }
      self.postMessage({ id, ok: true });
      return;
    }
    let tick;
    try {
      pyodide.globals.set("frame_json", payloadJson);
      tick = pyodide.runPython(STEP_PYTHON);
    } finally {
      clearPyodideGlobals(pyodide.globals, TEMP_GLOBALS);
    }
    self.postMessage({ id, tick });
  } catch (error) {
    self.postMessage({ id, error: errorText(error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handleWorkerMessage(event));
}
