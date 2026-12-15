// Runs the repo's own Python in this browser tab with Pyodide, so a GPX recording is
// read and simulated without leaving the visitor's machine. Nothing is uploaded: the
// worker only fetches Pyodide and the package's .py files from this site.
import { errorText, loadPython } from "./python.js";

let ready = null;

const OPTION_KEYS = new Set(["follow_filtered", "close_approach_camera_gate_m", "camera", "range_sensor"]);
const isPlainObject = (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value);

async function start() {
  const pyodide = await loadPython();
  pyodide.runPython("import follow_me.recording");
  return pyodide;
}

self.addEventListener("message", async (event) => {
  const { id, text, second, options } = event.data;
  // Options are opt-in run_gpx keywords from the page; Python checks them again as untrusted input.
  const hasOptions = options != null && !(isPlainObject(options) && Object.keys(options).length === 0);
  if (hasOptions && !(isPlainObject(options) && Object.keys(options).every((key) => OPTION_KEYS.has(key)))) {
    self.postMessage({ id, error: "Simulation options must be an object of known options." });
    return;
  }
  try {
    ready = ready || start();
    const pyodide = await ready;
    self.postMessage({ id, status: "running" });
    pyodide.globals.set("gpx_text", text);
    pyodide.globals.set("gpx_second", second || "");
    let code =
      "import json\nfrom follow_me.recording import run_gpx\ntry:\n    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None))\nfinally:\n    del gpx_text, gpx_second\nout";
    if (hasOptions) {
      pyodide.globals.set("gpx_options", JSON.stringify(options));
      code =
        "import json\nfrom follow_me.recording import run_gpx\ntry:\n    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None, **json.loads(gpx_options)))\nfinally:\n    del gpx_text, gpx_second, gpx_options\nout";
    }
    const trace = pyodide.runPython(code);
    self.postMessage({ id, trace });
  } catch (error) {
    // A Python error carries its type; anything else means Pyodide did not load, so retry next time.
    if (!(error && error.type)) ready = null;
    self.postMessage({ id, error: errorText(error) });
  }
});
