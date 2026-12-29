import { sanitizeDownloadStem } from "./common.js";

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
  return Array.isArray(value) && value.length === 2 && Number.isFinite(value[0]) && Number.isFinite(value[1]);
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
const SIGNED_NUMBER_TEXT = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const MAX_GNSS_NOISE_M = 100;
const MAX_GNSS_BIAS_M = 500;
export const DETECTOR_PROFILES = Object.freeze([
  "yolox_nano", "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320",
]);
const DETECTOR_PROFILE_SET = new Set(DETECTOR_PROFILES);
export const WHOLE_FRAME_ONLY_DETECTORS = Object.freeze(["yolox_tiny_int8", "ssdlite320"]);
const WHOLE_FRAME_ONLY_DETECTOR_SET = new Set(WHOLE_FRAME_ONLY_DETECTORS);

export function isWholeFrameOnlyDetector(name) {
  return typeof name === "string" && WHOLE_FRAME_ONLY_DETECTOR_SET.has(name);
}

function parseBoundedSigned(raw, min, max, label) {
  const text = String(raw ?? "").trim();
  if (!text) return { value: 0, error: null };
  const num = SIGNED_NUMBER_TEXT.test(text) ? Number(text) : NaN;
  if (!Number.isFinite(num) || num < min || num > max) {
    return {
      value: 0,
      error: `${label} must be a finite number between ${min} and ${max} m, or empty for off.`,
    };
  }
  return { value: num === 0 ? 0 : num, error: null };
}

// Turn the Simulation options controls into run_gpx keyword options (or say why not).
// Detector profile, camera crop, and the close-approach gate only count while the simulated camera is on.
export function buildSimOptions({
  followFiltered, camera, cameraDetector = "", cameraCrop, cameraGateText, ble, tof,
  noiseMText, biasEastText, biasNorthText,
} = {}) {
  const options = {};
  if (followFiltered) options.follow_filtered = true;
  if (camera) {
    options.camera = true;
    const detector = String(cameraDetector ?? "").trim();
    if (detector) {
      if (!DETECTOR_PROFILE_SET.has(detector)) {
        return { options: null, error: "Unknown camera detector profile." };
      }
      if (cameraCrop && WHOLE_FRAME_ONLY_DETECTOR_SET.has(detector)) {
        return { options: null, error: `Crop is not available for ${detector} (whole-frame curve only).` };
      }
      options.camera_detector = detector;
    }
    if (cameraCrop) options.camera_crop = true;
    const text = String(cameraGateText ?? "").trim();
    if (text) {
      const gate = GATE_TEXT.test(text) ? Number(text) : NaN;
      if (!Number.isFinite(gate) || gate < 0.01) {
        return { options: null, error: "The camera gate distance must be at least 0.01 m, or empty for no gate." };
      }
      options.close_approach_camera_gate_m = gate;
    }
  }
  if (ble || tof) options.range_sensor = { ble: Boolean(ble), tof: Boolean(tof) };
  const noise = parseBoundedSigned(noiseMText, 0, MAX_GNSS_NOISE_M, "GNSS noise sigma");
  if (noise.error) return { options: null, error: noise.error };
  if (noise.value > 0) options.noise_m = noise.value;
  const east = parseBoundedSigned(biasEastText, -MAX_GNSS_BIAS_M, MAX_GNSS_BIAS_M, "GNSS east bias");
  if (east.error) return { options: null, error: east.error };
  const north = parseBoundedSigned(biasNorthText, -MAX_GNSS_BIAS_M, MAX_GNSS_BIAS_M, "GNSS north bias");
  if (north.error) return { options: null, error: north.error };
  if (east.value !== 0 || north.value !== 0) options.gnss_bias_en = [east.value, north.value];
  return { options: Object.keys(options).length ? options : null, error: null };
}

function sanitizeStem(raw) {
  return sanitizeDownloadStem(raw, {
    coerceString: true,
    preprocess: (text) => text.replace(/^(?:gpx|file):/, "").replace(/:\d+$/, ""),
    filterEmptySegments: true,
    extPattern: /(?:\.trace\.json|\.json|\.gpx)+$/i,
    maxLength: 80,
    reservedPrefix: "trace-",
  });
}

export function traceDownloadName(key, label = "") {
  const stem = sanitizeStem(key) || sanitizeStem(label) || "replay";
  return `${stem}.trace.json`;
}

export function formatRecordingCommand(options = null) {
  const flags = ["--json"];
  if (plainObject(options)) {
    if (options.follow_filtered === true) flags.push("--follow-filtered");
    if (options.camera === true) {
      flags.push("--camera");
      const validDetector = typeof options.camera_detector === "string" && DETECTOR_PROFILE_SET.has(options.camera_detector);
      if (validDetector) {
        flags.push("--camera-detector", options.camera_detector);
      }
      if (options.camera_crop === true && !(validDetector && WHOLE_FRAME_ONLY_DETECTOR_SET.has(options.camera_detector))) {
        flags.push("--camera-crop");
      }
    }
    if (typeof options.close_approach_camera_gate_m === "number" &&
        Number.isFinite(options.close_approach_camera_gate_m) &&
        options.close_approach_camera_gate_m > 0) {
      flags.push("--camera-gate", String(options.close_approach_camera_gate_m));
    }
    if (plainObject(options.range_sensor)) {
      const rs = options.range_sensor;
      if (rs.ble === true) flags.push("--ble");
      if (rs.tof === true) flags.push("--tof");
      if (rs.ble === true && typeof rs.ble_noise_db === "number" && Number.isFinite(rs.ble_noise_db) && rs.ble_noise_db >= 0) {
        flags.push("--ble-noise-db", String(rs.ble_noise_db));
      }
      if (rs.tof === true && typeof rs.tof_noise_m === "number" && Number.isFinite(rs.tof_noise_m) && rs.tof_noise_m >= 0) {
        flags.push("--tof-noise-m", String(rs.tof_noise_m));
      }
      if ((rs.ble === true || rs.tof === true) && Number.isSafeInteger(rs.seed)) {
        flags.push("--range-seed", String(rs.seed));
      }
    }
    if (typeof options.noise_m === "number" && Number.isFinite(options.noise_m) && options.noise_m > 0) {
      flags.push("--noise-m", String(options.noise_m));
      if (Number.isSafeInteger(options.seed) && options.seed !== 0) {
        flags.push("--seed", String(options.seed));
      }
    }
    if (finitePair(options.gnss_bias_en)) {
      const [e, n] = options.gnss_bias_en;
      if (e !== 0) flags.push("--gnss-bias-east", String(e));
      if (n !== 0) flags.push("--gnss-bias-north", String(n));
    }
  }
  return `PYTHONPATH=src python3 -m follow_me.recording ${flags.join(" ")} RECORDING.gpx > recording.trace.json`;
}

function settingsProblem(settings) {
  if (!plainObject(settings)) return "This trace's settings must be an object.";
  if (settings.camera != null) {
    const cam = settings.camera;
    const badDetector = cam.detector !== undefined &&
      (typeof cam.detector !== "string" || !DETECTOR_PROFILE_SET.has(cam.detector));
    const badDetectorCrop = cam.crop === true && typeof cam.detector === "string" &&
      WHOLE_FRAME_ONLY_DETECTOR_SET.has(cam.detector);
    if (!plainObject(cam) || typeof cam.simulated !== "boolean" ||
        (cam.crop !== undefined && typeof cam.crop !== "boolean") ||
        badDetector || badDetectorCrop) {
      return "This trace has invalid camera settings.";
    }
  }
  if (settings.gnss_noise != null) {
    const gn = settings.gnss_noise;
    if (!plainObject(gn) || typeof gn.sigma_m !== "number" || !Number.isFinite(gn.sigma_m) || gn.sigma_m < 0 ||
        (gn.seed !== undefined && !Number.isSafeInteger(gn.seed)) ||
        (gn.synthetic !== undefined && typeof gn.synthetic !== "boolean")) {
      return "This trace has invalid GNSS noise settings.";
    }
  }
  if (settings.gnss_bias_en != null && !finitePair(settings.gnss_bias_en)) {
    return "This trace has invalid GNSS bias settings.";
  }
  return null;
}

export function traceProblem(data) {
  if (!data || typeof data !== "object") return "This file is not a replay trace.";
  if (data.format !== TRACE_FORMAT) {
    if (Array.isArray(data.ticks)) return `This looks like a raw log, not a trace. Make a trace first: ${MAKE_TRACE}`;
    return `This file is not a replay trace (expected format ${TRACE_FORMAT}).`;
  }
  if (!Array.isArray(data.ticks) || data.ticks.length === 0) return "This trace has no ticks.";
  if (data.settings != null) {
    const problem = settingsProblem(data.settings);
    if (problem) return problem;
  }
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
