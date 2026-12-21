// Finds people in the camera page's frames with YOLOX-Nano in onnxruntime-web, in this
// tab. Each frame arrives as the letterboxed square's pixels, is used once, and is not
// kept. Only this site is contacted, for the runtime and the model.
import { INPUT, detectPeople } from "./detector.js";

export const EXPECTED_PIXEL_BYTES = INPUT * INPUT * 4;

function isPlainObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function isArrayBufferValue(value) {
  return value instanceof ArrayBuffer || Object.prototype.toString.call(value) === "[object ArrayBuffer]";
}

async function start() {
  const ort = await import("./vendor/onnxruntime/ort.wasm.min.mjs");
  ort.env.wasm.wasmPaths = new URL("./vendor/onnxruntime/", import.meta.url).href;
  ort.env.wasm.numThreads = 1; // GitHub Pages cannot enable the cross-origin isolation threads need
  const response = await fetch(new URL("./vendor/yolox/yolox_nano.onnx", import.meta.url));
  if (!response.ok) throw new Error("could not load the detector's model");
  const session = await ort.InferenceSession.create(await response.arrayBuffer(), { executionProviders: ["wasm"] });
  return { ort, session };
}

// Reset cached startup only on boot failure, preserving a healthy loaded ONNX
// InferenceSession across subsequent per-frame inference errors.
export function createDetectorLoader(loaderFn = start) {
  let ready = null;
  return function load() {
    if (!ready) {
      ready = Promise.resolve().then(loaderFn).catch((error) => {
        ready = null;
        throw error;
      });
    }
    return ready;
  };
}

// Single-read copy validates warmup vs frame payload and closes getter TOCTOU traps.
export function validateCameraPayload(data) {
  if (!isPlainObject(data)) {
    throw new Error("Camera frame payload must be a plain object.");
  }
  const pixels = data.pixels;
  if (pixels === null || pixels === undefined) {
    return { warmup: true, rgba: null, scale: null };
  }
  let rgba;
  if (isArrayBufferValue(pixels)) {
    if (pixels.byteLength !== EXPECTED_PIXEL_BYTES) {
      throw new Error(`Camera frame pixels must be exactly ${EXPECTED_PIXEL_BYTES} bytes.`);
    }
    rgba = new Uint8ClampedArray(pixels);
  } else if (ArrayBuffer.isView(pixels)) {
    const { buffer, byteOffset, byteLength } = pixels;
    if (!isArrayBufferValue(buffer)) {
      throw new Error("Camera frame pixels must be backed by an ArrayBuffer.");
    }
    if (
      byteLength !== EXPECTED_PIXEL_BYTES ||
      typeof byteOffset !== "number" ||
      !Number.isInteger(byteOffset) ||
      byteOffset < 0 ||
      byteOffset + EXPECTED_PIXEL_BYTES > buffer.byteLength
    ) {
      throw new Error(`Camera frame pixels must be exactly ${EXPECTED_PIXEL_BYTES} bytes.`);
    }
    rgba = new Uint8ClampedArray(buffer, byteOffset, EXPECTED_PIXEL_BYTES);
  } else {
    throw new Error("Camera frame pixels must be an ArrayBuffer or typed-array view.");
  }
  if (rgba.byteLength !== EXPECTED_PIXEL_BYTES) {
    throw new Error(`Camera frame pixels must be exactly ${EXPECTED_PIXEL_BYTES} bytes.`);
  }
  const scale = data.scale;
  if (
    typeof scale !== "number" ||
    !Number.isFinite(scale) ||
    scale <= 0 ||
    !Number.isFinite(INPUT / scale)
  ) {
    throw new Error("Camera frame scale must be a finite positive number.");
  }
  return { warmup: false, rgba, scale };
}

const defaultLoad = createDetectorLoader(start);

export async function handleCameraMessage(event, deps = {}) {
  const data = event && event.data && typeof event.data === "object" ? event.data : null;
  if (!data) return;
  const id = data.id;
  const load = deps.load || defaultLoad;
  const detect = deps.detect || detectPeople;
  const post = deps.postMessage || ((msg) => self.postMessage(msg));
  const now = deps.now || (() => performance.now());

  let payload;
  try {
    payload = validateCameraPayload(data);
  } catch (error) {
    post({ id, error: String((error && error.message) || error) });
    return;
  }

  try {
    const { ort, session } = await load();
    if (payload.warmup) {
      post({ id, ready: true });
      return;
    }
    const started = now();
    const people = await detect(ort, session, payload.rgba, payload.scale);
    post({ id, people, ms: now() - started });
  } catch (error) {
    post({ id, error: String((error && error.message) || error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handleCameraMessage(event));
}
