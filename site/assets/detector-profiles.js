// Pure zero-dependency metadata for the five operational permissive-licence
// detector recall profiles (matching Python src/follow_me/sim.py DETECTOR_PROFILES).
// Kept DOM-free so Dedicated Web Workers (replay-worker.js) can import it without
// pulling browser/page helpers from common.js.

export const DETECTOR_PROFILES = Object.freeze([
  "yolox_nano", "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320",
]);

export const WHOLE_FRAME_ONLY_DETECTORS = Object.freeze([
  "yolox_tiny_int8", "ssdlite320",
]);

export const DETECTOR_LABELS = Object.freeze({
  yolox_nano: "YOLOX-Nano",
  yolox_tiny: "YOLOX-Tiny FP32",
  yolox_tiny_int8: "YOLOX-Tiny INT8",
  yolox_s: "YOLOX-S 640",
  ssdlite320: "SSDLite320",
});

const WHOLE_FRAME_ONLY_DETECTOR_SET = new Set(WHOLE_FRAME_ONLY_DETECTORS);

export function isWholeFrameOnlyDetector(name) {
  return typeof name === "string" && WHOLE_FRAME_ONLY_DETECTOR_SET.has(name);
}

export function detectorLabel(name) {
  if (typeof name !== "string") return "";
  return Object.hasOwn(DETECTOR_LABELS, name) ? DETECTOR_LABELS[name] : name;
}
