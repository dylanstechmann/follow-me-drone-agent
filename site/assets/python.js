// Loads Pyodide from this site, and the package's modules into it, for the workers that
// run the repo's own Python in the browser (replay-worker.js, scenario-worker.js,
// follow-worker.js). Only this site is contacted.
export async function loadPython() {
  const { loadPyodide } = await import("./vendor/pyodide/pyodide.mjs");
  const pyodide = await loadPyodide({ indexURL: new URL("./vendor/pyodide/", import.meta.url).href });
  const base = new URL("../py/", import.meta.url);
  const manifest = await (await fetch(new URL("manifest.json", base))).json();
  pyodide.FS.mkdirTree("/home/pyodide/follow_me");
  for (const name of manifest.files) {
    const response = await fetch(new URL(`follow_me/${name}`, base));
    if (!response.ok) throw new Error(`could not load ${name}`);
    pyodide.FS.writeFile(`/home/pyodide/follow_me/${name}`, await response.text());
  }
  pyodide.runPython("import sys\nsys.path.insert(0, '/home/pyodide')");
  return pyodide;
}

// The last line of an error, without Python's exception name for the common ValueError.
export function errorText(error) {
  const last = String((error && error.message) || error).trim().split("\n").pop();
  return last.replace(/^ValueError: /, "");
}

// Serialize JSON strictly, rejecting NaN, Infinity, -Infinity, and unserializable top-level values.
export function stringifyStrictJson(value, message = "Data must not contain non-finite numbers.") {
  const encoded = JSON.stringify(value, (_key, item) => {
    let raw = item;
    if (typeof item === "object" && item !== null) {
      try {
        raw = Number.prototype.valueOf.call(item);
      } catch {
        return item;
      }
    }
    if (typeof raw === "number") {
      if (!Number.isFinite(raw)) {
        throw new Error(message);
      }
      return raw;
    }
    return item;
  });
  if (encoded === undefined) {
    throw new Error("Data could not be serialized to JSON.");
  }
  return encoded;
}

// Delete named globals from Pyodide even if Python already removed them or failed before setting them.
export function clearPyodideGlobals(globals, names) {
  if (!globals || typeof globals.delete !== "function") return;
  for (const name of names) {
    try {
      globals.delete(name);
    } catch {
      // Ignore keys already removed by Python's finally block or never set.
    }
  }
}

// Reset cached startup on any boot failure (including PythonError during import),
// while preserving a healthy loaded runtime across subsequent per-message errors.
export function createPyodideLoader(boot) {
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

let workerRequestSerial = 0;

// Send one id-correlated request to a Worker, rejecting cleanly on worker errors,
// deserialization failures, or postMessage throws instead of hanging forever.
export function askWorker(worker, message, transfer = [], { onFatal } = {}) {
  if (
    !worker ||
    typeof worker.addEventListener !== "function" ||
    typeof worker.removeEventListener !== "function" ||
    typeof worker.postMessage !== "function"
  ) {
    return Promise.reject(new Error("Worker is unavailable."));
  }
  const payload = message && typeof message === "object" ? message : {};
  const id = Object.hasOwn(payload, "id") && payload.id !== undefined ? payload.id : ++workerRequestSerial;
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      worker.removeEventListener("message", onMessage);
      worker.removeEventListener("error", onError);
      worker.removeEventListener("messageerror", onMessageError);
    };
    const fail = (error, fatal) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (fatal && typeof onFatal === "function") {
        try {
          onFatal(error);
        } catch {
          // Do not mask the primary worker failure.
        }
      }
      reject(error);
    };
    const onMessage = (event) => {
      const data = event && event.data && typeof event.data === "object" ? event.data : null;
      if (!data || data.id !== id) return;
      if (settled) return;
      settled = true;
      cleanup();
      if (Object.hasOwn(data, "error") && data.error != null && data.error !== false) {
        reject(new Error(String(data.error) || "Worker returned an error."));
        return;
      }
      resolve(data);
    };
    const onError = (event) => {
      const detail = event && event.message ? `: ${event.message}` : "";
      fail(new Error(`Worker failed${detail}`), true);
    };
    const onMessageError = () => {
      fail(new Error("Worker returned an unreadable message."), true);
    };
    worker.addEventListener("message", onMessage);
    worker.addEventListener("error", onError);
    worker.addEventListener("messageerror", onMessageError);
    try {
      worker.postMessage({ ...payload, id }, transfer);
    } catch (error) {
      fail(error instanceof Error ? error : new Error(String(error)), true);
    }
  });
}
