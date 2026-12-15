// Decide which local viewer handles the complete selection before reading any bytes.
export function replayFileKind(files, recordingPicker = false) {
  if (!files.length) return null;
  const gpxCount = files.filter((file) => /\.gpx$/i.test(file.name)).length;
  if (gpxCount && gpxCount !== files.length) {
    throw new Error("Open GPX recordings separately from JSON traces.");
  }
  if (recordingPicker && files.some((file) => /\.json$/i.test(file.name))) {
    throw new Error("Use the trace picker to open a JSON replay.");
  }
  const recording = recordingPicker || gpxCount > 0;
  if (recording && files.length > 2) throw new Error("Open one or two GPX recordings at a time.");
  if (!recording && files.length > 1) throw new Error("Open one JSON trace at a time.");
  const big = files.find((file) => file.size > 50e6);
  if (big) throw new Error(`${big.name} exceeds the 50 MB local replay file limit.`);
  return recording ? "recording" : "trace";
}

const TRACE_FORMAT = "follow-me-trace/1";
const MAKE_TRACE = "PYTHONPATH=src python3 -m follow_me.replay --json LOG.json > trace.json";

function validPosition(value) {
  return Number.isFinite(value?.x) && Number.isFinite(value.y) &&
    Number.isFinite(value.variance) && value.variance >= 0;
}

function plainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function finitePair(value) {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
}

function simulationProblem(data) {
  const summary = data.summary;
  if (!plainObject(summary)) return "Simulation summary needs a follow band and per-mode seconds.";
  const band = summary.band_m;
  if (!finitePair(band) || band[0] > band[1]) {
    return "Simulation summary needs a follow band of two finite numbers, ordered near to far.";
  }
  const seconds = summary.seconds_in_mode;
  if (!plainObject(seconds) || !Object.values(seconds).every(Number.isFinite)) {
    return "Simulation summary needs per-mode seconds as finite numbers.";
  }
  const share = summary.too_close_share === undefined ? summary.in_band_share : summary.too_close_share;
  if (!Number.isFinite(share)) return "Simulation summary needs a finite follow share.";
  for (const [index, tick] of data.ticks.entries()) {
    const at = `Tick ${index + 1}`;
    const world = tick?.world;
    if (!plainObject(world) || !Number.isFinite(world.distance)) {
      return `${at} has an incomplete simulated world.`;
    }
    if (!finitePair(world.rider)) {
      return `${at}'s simulated world needs a rider position of two finite numbers.`;
    }
    if (!Array.isArray(world.drone) || world.drone.length < 3 || !world.drone.every(Number.isFinite)) {
      return `${at}'s simulated world needs a drone position and heading.`;
    }
    if (world.second != null && !finitePair(world.second)) {
      return `${at}'s simulated world has an invalid second-phone position.`;
    }
  }
  return null;
}

function rangeCheckProblem(check) {
  return plainObject(check) &&
    typeof check.consistent === "boolean" &&
    (check.z_score === null || Number.isFinite(check.z_score)) &&
    Number.isFinite(check.variance_scale) && check.variance_scale > 0 &&
    Array.isArray(check.checked_sources) && check.checked_sources.every((s) => typeof s === "string")
    ? null
    : "an invalid range check";
}

const GATE_TEXT = /^[+]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;

// Turn the Simulation options controls into run_gpx keyword options (or say why not).
// The gate only counts while the simulated camera is on, and it must be a number above zero.
export function buildSimOptions({ followFiltered, camera, cameraGateText, ble, tof } = {}) {
  const options = {};
  if (followFiltered) options.follow_filtered = true;
  if (camera) {
    options.camera = true;
    const text = String(cameraGateText ?? "").trim();
    if (text) {
      const gate = GATE_TEXT.test(text) ? Number(text) : NaN;
      if (!Number.isFinite(gate) || gate <= 0) {
        return { options: null, error: "The camera gate distance must be a number of meters above zero, or empty for no gate." };
      }
      options.close_approach_camera_gate_m = gate;
    }
  }
  if (ble || tof) options.range_sensor = { ble: Boolean(ble), tof: Boolean(tof) };
  return { options: Object.keys(options).length ? options : null, error: null };
}

export function traceProblem(data) {
  if (!data || typeof data !== "object") return "This file is not a replay trace.";
  if (data.format !== TRACE_FORMAT) {
    if (Array.isArray(data.ticks)) return `This looks like a raw log, not a trace. Make a trace first: ${MAKE_TRACE}`;
    return `This file is not a replay trace (expected format ${TRACE_FORMAT}).`;
  }
  if (!Array.isArray(data.ticks) || data.ticks.length === 0) return "This trace has no ticks.";
  if (data.settings != null && !plainObject(data.settings)) return "This trace's settings must be an object.";
  for (const [index, tick] of data.ticks.entries()) {
    const at = `Tick ${index + 1}`;
    if (!Number.isFinite(tick?.t) || !Array.isArray(tick.readings) || typeof tick.mode !== "string") {
      return `${at} needs a time, a readings list and a mode.`;
    }
    if (!["yaw", "forward", "climb"].every((axis) => Number.isFinite(tick.command?.[axis]))) {
      return `${at} needs numeric yaw, forward and climb command values.`;
    }
    for (const [i, reading] of tick.readings.entries()) {
      if (typeof reading?.source !== "string" || !validPosition(reading)) {
        return `${at}, reading ${i + 1} needs a source, finite coordinates and nonnegative variance.`;
      }
    }
    if (tick.estimate != null && !validPosition(tick.estimate)) {
      return `${at} has an invalid estimate position or variance.`;
    }
    if (tick.attention != null && (typeof tick.attention !== "object" || Array.isArray(tick.attention))) {
      return `${at} needs attention values keyed by source.`;
    }
    if (tick.range_check != null) {
      const problem = rangeCheckProblem(tick.range_check);
      if (problem) return `${at} has ${problem}.`;
    }
  }
  if (data.kind === "simulation") return simulationProblem(data);
  return null;
}
