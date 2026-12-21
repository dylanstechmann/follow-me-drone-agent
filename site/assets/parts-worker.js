// Runs OpenSCAD in a worker, so the page stays responsive while a part renders.
import { renderStl } from "./stl.js";

const SAFE_OVERRIDE_KEY = /^[A-Za-z_][A-Za-z0-9_]*$/;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function isPlainObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

async function start() {
  const mod = await import("./vendor/openscad/openscad.js");
  if (!mod || typeof mod.createOpenSCAD !== "function") {
    throw new Error("OpenSCAD worker runtime did not export createOpenSCAD.");
  }
  return mod.createOpenSCAD;
}

// Reset cached startup only on boot failure, keeping a loaded OpenSCAD module
// available across subsequent per-render errors.
export function createOpenScadLoader(loaderFn = start) {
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

// Single-read copy validates source and primitive overrides and blocks prototype pollution.
export function validatePartsPayload(data) {
  if (!isPlainObject(data)) {
    throw new Error("Parts render payload must be a plain object.");
  }
  const source = data.source;
  if (typeof source !== "string" || source.trim().length === 0) {
    throw new Error("Parts render source must be a non-empty string.");
  }
  const rawOverrides = data.overrides;
  const overrides = {};
  if (rawOverrides !== null && rawOverrides !== undefined) {
    if (!isPlainObject(rawOverrides)) {
      throw new Error("Parts render overrides must be a plain object.");
    }
    for (const key of Object.keys(rawOverrides)) {
      if (FORBIDDEN_KEYS.has(key) || !SAFE_OVERRIDE_KEY.test(key)) {
        throw new Error(`Parts render override key "${key}" is not allowed.`);
      }
      const value = rawOverrides[key];
      const ok =
        (typeof value === "number" && Number.isFinite(value)) ||
        typeof value === "boolean" ||
        typeof value === "string";
      if (!ok) {
        throw new Error(`Parts render override "${key}" must be a finite number, boolean, or string.`);
      }
      overrides[key] = value;
    }
  }
  return { source, overrides };
}

const defaultLoad = createOpenScadLoader(start);

export async function handlePartsMessage(event, deps = {}) {
  const data = event && event.data && typeof event.data === "object" ? event.data : null;
  if (!data) return;
  const id = data.id;
  const load = deps.load || defaultLoad;
  const render = deps.render || renderStl;
  const post = deps.postMessage || ((msg, transfer) => self.postMessage(msg, transfer));
  const now = deps.now || (() => performance.now());

  let payload;
  try {
    payload = validatePartsPayload(data);
  } catch (error) {
    post({ id, error: String((error && error.message) || error) });
    return;
  }

  try {
    const createOpenSCAD = await load();
    const started = now();
    const { bytes, warnings } = await render(createOpenSCAD, payload.source, payload.overrides);
    const buffer = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    post({ id, buffer, warnings, ms: now() - started }, [buffer]);
  } catch (error) {
    post({ id, error: String((error && error.message) || error) });
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("message", (event) => handlePartsMessage(event));
}
