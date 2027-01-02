// Camera page: a person detector in this tab, a marker that says who the rider is, a
// blurred picture, and the repo's follow logic. Frames stay in the tab: each one is
// drawn blurred except for the rider's box, then dropped. Nothing is recorded or sent.
import { clear, fetchJSON, fixed, h, initPage, modeInfo, signed } from "./common.js";
import { INPUT, PAD } from "./detector.js";
import { askWorker } from "./python.js";
import { MARKER_DICTIONARY, MARKER_ID, cropAround, pickRider, shareBox } from "./rider.js";

const $ = (id) => document.getElementById(id);
const els = {
  start: $("start"), stop: $("stop"), photo: $("photo"), fov: $("fov"), status: $("status"),
  view: $("view"), caption: $("caption"), panel: $("panel"), marker: $("marker"), print: $("print-marker"),
  benchTable: $("colab-detector-table"),
  benchNote: $("colab-benchmarks-note"),
  benchScrollHint: $("colab-benchmarks-scroll-hint"),
  benchFootnote: $("colab-benchmarks-footnote"),
};
const frame = document.createElement("canvas"); // the frame being worked on, never shown as is
const square = document.createElement("canvas"); // the detector's letterboxed input
const small = document.createElement("canvas"); // the picture shrunk, for the blur
square.width = square.height = INPUT;
const state = {
  stream: null, video: null, running: false, rider: null, ready: false,
  detectMs: 0, frames: 0, crop: null, session: 0, photo: null, cameraAvailable: true,
};
let markers = null; // js-aruco2's detector
let detector = null; // camera-worker.js
let follower = null; // follow-worker.js

function say(text, isError = false) {
  els.status.textContent = text;
  els.status.classList.toggle("error", isError);
}

function dropWorker(worker) {
  if (worker === detector) {
    detector.terminate();
    detector = null;
    state.ready = false;
  } else if (worker === follower) {
    follower.terminate();
    follower = null;
    state.ready = false;
  }
}

function resetWorkers() {
  if (detector) {
    detector.terminate();
    detector = null;
  }
  if (follower) {
    follower.terminate();
    follower = null;
  }
  state.ready = false;
}

// One request to a worker, answered by its id and rejected cleanly on worker failure.
function ask(worker, message, transfer = []) {
  return askWorker(worker, message, transfer, { onFatal: () => dropWorker(worker) });
}

async function setUp(aspect) {
  if (!window.AR || !window.CV) throw new Error("the marker detector did not load (this build may lack its libraries)");
  markers = markers || new AR.Detector({ dictionaryName: MARKER_DICTIONARY });
  detector = detector || new Worker(new URL("./camera-worker.js", import.meta.url), { type: "module" });
  follower = follower || new Worker(new URL("./follow-worker.js", import.meta.url), { type: "module" });
  if (!state.ready) say("Loading the detector and Python in this tab, about 15 MB the first time. Nothing is uploaded.");
  await Promise.all([
    ask(detector, {}),
    ask(follower, { kind: "setup", hfov: Number(els.fov.value), aspect }),
  ]);
  state.ready = Boolean(detector && follower);
}

// Find people and the marker in the frame on `frame`, pick the rider, and step the follow logic.
// While there is a rider, found last frame or being waited for, the detector looks at a
// crop around their last box, enlarged, which finds a small rider far more often, and
// where a briefly missed rider most likely still is. Otherwise it looks at the whole frame.
async function work(width, height, expectedSession = null) {
  if (expectedSession !== null && expectedSession !== state.session) return;
  const fctx = frame.getContext("2d", { willReadFrequently: true });
  const seen = markers.detect(fctx.getImageData(0, 0, width, height));
  const sctx = square.getContext("2d", { willReadFrequently: true });
  sctx.fillStyle = `rgb(${PAD}, ${PAD}, ${PAD})`;
  sctx.fillRect(0, 0, INPUT, INPUT);
  state.crop = state.rider ? cropAround(state.rider.box, width, height) : null;
  const region = state.crop || { x: 0, y: 0, side: Math.max(width, height) };
  const scale = INPUT / region.side;
  sctx.drawImage(frame, region.x, region.y, region.side, region.side, 0, 0, INPUT, INPUT);
  const pixels = sctx.getImageData(0, 0, INPUT, INPUT).data.buffer;
  const found = await ask(detector, { pixels, scale }, [pixels]);
  if (expectedSession !== null && expectedSession !== state.session) return;
  state.detectMs = found.ms;
  const people = found.people.map((p) => ({ ...p, x: p.x + region.x, y: p.y + region.y }));
  state.rider = pickRider(people, seen, state.rider, performance.now());
  const box = state.rider && state.rider.found ? shareBox(state.rider.box, width, height) : null;
  const reply = await ask(follower, { kind: "step", now: performance.now() / 1000, box });
  if (expectedSession !== null && expectedSession !== state.session) return;
  draw(width, height, seen);
  panel(JSON.parse(reply.tick), people.length, seen.some((m) => m.id === MARKER_ID));
}

// Blur the whole picture, then draw only the rider's box sharp, so anyone the detector
// missed stays blurred too.
function draw(width, height, seen) {
  const view = els.view;
  view.width = width;
  view.height = height;
  const ctx = view.getContext("2d");
  small.width = Math.max(4, Math.round(width / 24));
  small.height = Math.max(3, Math.round(height / 24));
  small.getContext("2d").drawImage(frame, 0, 0, small.width, small.height);
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(small, 0, 0, width, height);
  const line = Math.max(2, Math.round(width / 240));
  if (state.crop) {
    ctx.setLineDash([6, 6]);
    ctx.lineWidth = 1;
    ctx.strokeStyle = "rgba(255, 255, 255, 0.8)";
    ctx.strokeRect(state.crop.x, state.crop.y, state.crop.side, state.crop.side);
    ctx.setLineDash([]);
  }
  // Only a rider found in this very frame is drawn sharp: a lost rider's last box may hold someone else.
  if (state.rider && state.rider.found) {
    const b = state.rider.box;
    const x = Math.max(0, Math.floor(b.x));
    const y = Math.max(0, Math.floor(b.y));
    const w = Math.min(width, Math.ceil(b.x + b.w)) - x;
    const hgt = Math.min(height, Math.ceil(b.y + b.h)) - y;
    if (w > 0 && hgt > 0) ctx.drawImage(frame, x, y, w, hgt, x, y, w, hgt);
    ctx.lineWidth = line;
    ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue("--good").trim() || "#0ca30c";
    ctx.strokeRect(x, y, w, hgt);
  }
  for (const m of seen.filter((s) => s.id === MARKER_ID)) {
    ctx.beginPath();
    m.corners.forEach((c, i) => (i ? ctx.lineTo(c.x, c.y) : ctx.moveTo(c.x, c.y)));
    ctx.closePath();
    ctx.lineWidth = line;
    ctx.strokeStyle = "#2a78d6";
    ctx.stroke();
  }
  const cropping = state.crop ? " The detector looked at the dashed crop around them." : "";
  els.caption.textContent = !state.rider
    ? "Nobody is followed: everything is blurred. Show the marker to start a follow."
    : !state.rider.found
      ? "Lost the rider: waiting a moment, with everything blurred, before the follow stops."
      : (state.rider.byMarker ? "Following the person holding the marker." : "Following the same person by box overlap; the marker can be too small to read.") +
        ` Everything else is blurred.${cropping}`;
}

function commandRows(command) {
  return [["Yaw", "+ turns right", command.yaw], ["Forward", "+ toward the rider", command.forward], ["Climb", "+ up", command.climb]]
    .flatMap(([label, hint, value]) => {
      const v = Math.max(-1, Math.min(1, value));
      return [
        h("div", {}, label, h("div", { class: "small muted" }, hint)),
        h("div", { class: "track", role: "img", "aria-label": `${label} ${signed(value)}` }, h("div", { class: "zero" }),
          h("div", { class: "bar", style: { left: `${v < 0 ? 50 + v * 50 : 50}%`, width: `${Math.abs(v) * 50}%` } })),
        h("div", { class: "val" }, signed(value)),
      ];
    });
}

function panel(tick, people, markerSeen) {
  const info = modeInfo(tick.mode);
  const e = tick.estimate;
  const where = e
    ? `${fixed(Math.hypot(e.x, e.y), 1)} m away, ${fixed(Math.abs((Math.atan2(e.y, e.x) * 180) / Math.PI), 0)}° ${e.y > 0 ? "left" : "right"}, one sigma ${fixed(Math.sqrt(e.variance), 1)} m.` +
      (tick.margin ? ` Safety margin: the controller treats the rider as ${fixed(tick.margin, 1)} m closer.` : "")
    : "No rider this frame.";
  state.frames += 1;
  clear(els.panel).append(
    h("div", { class: "tick-head" },
      h("span", { class: "chip" }, h("span", { class: "dot", style: { background: info.color } }), `${info.icon} ${info.label}`),
      h("span", { class: "small muted" }, `${people} ${people === 1 ? "person" : "people"} found${state.crop ? " in the crop" : ""}, marker ${markerSeen ? "seen" : "not seen"}, ${fixed(state.detectMs, 0)} ms to detect`)),
    h("div", { class: "panel-block" }, h("h2", { class: "chart-title" }, "Where the rider is"), h("p", { class: "small" }, where)),
    h("div", { class: "panel-block" }, h("h2", { class: "chart-title" }, "What the drone would do"), h("div", { class: "cmd" }, commandRows(tick.command))),
    h("p", { class: "small muted" }, "The drone does not move here, so a lost rider walks down the modes: dead reckoning, hold after 5 s, a return-home request after 50 s."),
  );
}

async function loop(session) {
  const video = state.video;
  while (state.running && session === state.session) {
    const width = video.videoWidth;
    const height = video.videoHeight;
    if (width && height) {
      frame.width = width;
      frame.height = height;
      frame.getContext("2d", { willReadFrequently: true }).drawImage(video, 0, 0, width, height);
      try {
        await work(width, height, session);
      } catch (error) {
        if (session !== state.session || !state.running) return;
        say(`Something went wrong: ${error.message}`, true);
        stop();
        return;
      }
    }
    if (session !== state.session || !state.running) return;
    await new Promise((resolve) => requestAnimationFrame(resolve));
  }
}

async function start() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    say("This browser cannot open a camera here. Try a photo instead.", true);
    return;
  }
  const session = ++state.session;
  state.photo = null;
  els.start.disabled = true;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 } }, audio: false });
  } catch (error) {
    if (session !== state.session) return;
    els.start.disabled = !state.cameraAvailable;
    say(`The camera did not start: ${error.message}. Try a photo instead.`, true);
    return;
  }
  if (session !== state.session || document.hidden) {
    stream.getTracks().forEach((track) => track.stop());
    if (session === state.session) {
      stop();
      say("The camera was turned off when the page was hidden.");
    }
    return;
  }
  state.stream = stream;
  const video = (state.video = state.video || document.createElement("video"));
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  try {
    await video.play();
    if (session !== state.session) return;
    const aspect = (video.videoWidth && video.videoHeight ? video.videoWidth / video.videoHeight : 0) || 4 / 3;
    await setUp(aspect);
    if (session !== state.session) return;
  } catch (error) {
    if (session !== state.session) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    say(`Could not start the detector: ${error.message}`, true);
    stop();
    return;
  }
  if (document.hidden) {
    stop();
    say("The camera was turned off when the page was hidden.");
    return;
  }
  els.stop.disabled = false;
  say("Running in this tab. Hold up the marker to be followed.");
  state.running = true;
  loop(session);
}

function stop() {
  state.session += 1;
  state.running = false;
  state.photo = null;
  if (state.stream) state.stream.getTracks().forEach((track) => track.stop());
  state.stream = null;
  if (state.video) state.video.srcObject = null;
  els.start.disabled = !state.cameraAvailable;
  els.stop.disabled = true;
}

async function usePhoto(file) {
  stop();
  const session = state.session;
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    if (session !== state.session) return;
    if (
      !Number.isFinite(img.width) || !Number.isFinite(img.height) ||
      img.width < 1 || img.height < 1
    ) {
      throw new Error("the image has invalid dimensions");
    }
    const scale = Math.min(1, 1280 / Math.max(img.width, img.height));
    const width = Math.round(img.width * scale);
    const height = Math.round(img.height * scale);
    const aspect = width / height;
    if (width < 1 || height < 1 || !Number.isFinite(aspect) || aspect <= 0) {
      throw new Error("the image dimensions or aspect ratio are out of range");
    }
    frame.width = width;
    frame.height = height;
    frame.getContext("2d", { willReadFrequently: true }).drawImage(img, 0, 0, width, height);
    await setUp(aspect);
    if (session !== state.session) return;
    state.rider = null;
    await work(width, height, session);
    if (session !== state.session) return;
    state.photo = { width, height, aspect, name: file.name };
    say(`Your photo, ${file.name}, worked on in this tab. It was not uploaded.`);
  } catch (error) {
    if (session !== state.session) return;
    say(`Could not use ${file.name}: ${error.message}`, true);
  } finally {
    URL.revokeObjectURL(url);
  }
}

function showMarker() {
  if (!window.AR) {
    els.marker.textContent = "The marker library is not in this build of the site.";
    return;
  }
  // The library builds the marker's SVG from its own dictionary; nothing from a visitor goes in.
  const svgText = new AR.Dictionary(MARKER_DICTIONARY).generateSVG(MARKER_ID);
  const svgNode = new DOMParser().parseFromString(svgText, "image/svg+xml").documentElement;
  els.marker.replaceChildren(svgNode);
}

function wire() {
  els.start.addEventListener("click", start);
  els.stop.addEventListener("click", () => {
    stop();
    say("Stopped. The camera is off.");
  });
  els.photo.addEventListener("change", () => {
    const file = els.photo.files && els.photo.files[0];
    if (file) usePhoto(file);
    els.photo.value = "";
  });
  els.fov.addEventListener("change", () => {
    if (!state.ready || !follower) return;
    if (state.running && state.video) {
      const session = state.session;
      const aspect = (state.video.videoWidth && state.video.videoHeight
        ? state.video.videoWidth / state.video.videoHeight
        : 0) || 4 / 3;
      ask(follower, { kind: "setup", hfov: Number(els.fov.value), aspect }).catch((error) => {
        if (session !== state.session || !state.running) return;
        say(`Could not update the field of view: ${error.message}`, true);
        stop();
      });
      return;
    }
    if (state.photo && !state.running && detector) {
      const photo = state.photo;
      const session = ++state.session;
      ask(follower, { kind: "setup", hfov: Number(els.fov.value), aspect: photo.aspect })
        .then(() => {
          if (session !== state.session || state.running || state.photo !== photo) return;
          state.rider = null;
          return work(photo.width, photo.height, session);
        })
        .then(() => {
          if (session !== state.session || state.running || state.photo !== photo) return;
          say(`Your photo, ${photo.name}, worked on in this tab (${els.fov.value}° field of view). It was not uploaded.`);
        })
        .catch((error) => {
          if (session !== state.session || state.running) return;
          say(`Could not update the field of view: ${error.message}`, true);
        });
    }
  });
  els.print.addEventListener("click", () => {
    document.body.classList.add("printing-marker");
    window.print();
    document.body.classList.remove("printing-marker");
  });
  // Leaving the page, or hiding it, turns the camera off.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && (state.running || state.stream)) {
      stop();
      say("The camera was turned off when the page was hidden.");
    }
  });
  window.addEventListener("pagehide", () => {
    stop();
    resetWorkers();
  });
}

let benchResizeObserver = null;

function syncBenchScrollHint() {
  if (!els.benchScrollHint || !els.benchTable) return;
  const wrap = els.benchTable.closest(".bench-table-wrap");
  const populated = els.benchTable.classList.contains("bench-table-ready");
  if (!wrap || !populated) {
    els.benchScrollHint.hidden = true;
    return;
  }
  els.benchScrollHint.hidden = !(wrap.scrollWidth > wrap.clientWidth + 1);
}

function shortBenchModelName(m) {
  const raw = String(m.display_name || m.id || "");
  const lic = String(m.license || "");
  if (!lic) return raw;
  return raw
    .replace(`(${lic}, `, "(")
    .replace(`, ${lic})`, ")")
    .replace(` (${lic})`, "");
}

function renderColabBenchmarks(data) {
  if (!els.benchTable) return false;
  const models = Array.isArray(data?.detector_models) ? data.detector_models : [];
  if (
    data?.schema !== "follow-me-site-colab-benchmarks/1"
    || data?.flight_ready !== false
    || data?.synthetic_research_only !== true
    || !models.length
  ) {
    els.benchTable.dataset.benchState = "fallback";
    syncBenchScrollHint();
    return false;
  }
  const ds = data.dataset || {};
  const hfovText = Number.isFinite(ds.eval_hfov_deg) ? `${fixed(ds.eval_hfov_deg, 0)}°` : "70°";
  if (els.benchNote && Number.isFinite(ds.photo_count) && Number.isFinite(ds.person_count_all)) {
    const photos = Number(ds.photo_count).toLocaleString("en-US");
    const people = Number(ds.person_count_all).toLocaleString("en-US");
    clear(els.benchNote).append(
      "Pre-flight research only (",
      h("code", {}, "flight_ready: false"),
      `): ${models.length} Apache-2.0 / BSD-3-Clause models evaluated offline on ${photos} public COCO `,
      h("code", {}, "val2017"),
      ` photos (`,
      h("code", {}, "seed=2026"),
      `, ${people} people, `,
      h("code", {}, "score >= 0.35"),
      ", ",
      h("code", {}, hfovText),
      " camera height bins). Not aerial rider footage, and timings are single-thread Colab x86 CPU — not Raspberry Pi or Pixel bench numbers. No AGPL/GPL models are included.",
    );
  }
  const head = h("thead", {}, h("tr", {},
    h("th", { scope: "col" }, "Model"),
    h("th", { scope: "col" }, "Licence"),
    h("th", { scope: "col", class: "num" }, "Input"),
    h("th", { scope: "col", class: "num" }, "Size (MB)*"),
    h("th", { scope: "col", class: "num" }, "1T CPU (ms)"),
    h("th", { scope: "col", class: "num" }, "Whole @ 0.35"),
    h("th", { scope: "col", class: "num" }, "Wrong / photo"),
    h("th", { scope: "col", class: "num" }, `50% range (${hfovText})`),
    h("th", { scope: "col", class: "num" }, "Crop @ 0.35"),
  ));
  const body = h("tbody", {}, models.map((m) => {
    const sizeText = `${fixed(m.size_mb, 2)}${m.size_basis === "fp32_param_bytes" ? "*" : ""}`;
    const cropCell = m.crop_recall_035 == null
      ? h("td", { class: "num" },
          h("span", { "aria-hidden": "true" }, "—"),
          h("span", { class: "visually-hidden" }, "Not measured (whole-frame only)"),
        )
      : h("td", { class: "num" }, `${fixed(m.crop_recall_035 * 100, 2)}%`);
    return h("tr", {},
      h("th", { scope: "row" }, shortBenchModelName(m)),
      h("td", {}, String(m.license || "")),
      h("td", { class: "num" }, `${fixed(m.input_size, 0)} px`),
      h("td", { class: "num" }, sizeText),
      h("td", { class: "num" }, fixed(m.median_cpu_1t_ms, 1)),
      h("td", { class: "num" }, `${fixed(m.whole_recall_035 * 100, 2)}%`),
      h("td", { class: "num" }, fixed(m.wrong_per_photo_035, 3)),
      h("td", { class: "num" }, `${fixed(m.max_dist_50pct_m, 2)} m`),
      cropCell,
    );
  }));
  clear(els.benchTable).append(head, body);
  els.benchTable.classList.add("bench-table-ready");
  els.benchTable.dataset.benchState = "loaded";
  syncBenchScrollHint();
  const benchWrap = els.benchTable.closest(".bench-table-wrap");
  if (benchWrap && typeof ResizeObserver === "function" && !benchResizeObserver) {
    benchResizeObserver = new ResizeObserver(syncBenchScrollHint);
    benchResizeObserver.observe(benchWrap);
  }
  if (els.benchFootnote) {
    const byId = Object.fromEntries(models.map((m) => [m.id, m]));
    const nano = byId.yolox_nano_fp32;
    const nanoInt8 = byId.yolox_nano_int8_dyn;
    const tiny = byId.yolox_tiny_fp32;
    const tinyInt8 = byId.yolox_tiny_int8_dyn;
    const yoloxS = byId.yolox_s_fp32;
    const operationalCount = models.filter((m) => Boolean(m.profile_id)).length;
    const parts = [
      "*Size basis: YOLOX rows report on-disk .onnx file size; SSDLite320 reports raw FP32 parameter bytes (omitting BatchNorm buffers and archive overhead). \"—\" = not measured (whole-frame curve only). ",
    ];
    if (nano && nanoInt8 && tiny && tinyInt8 && yoloxS && tinyInt8.size_mb > 0 && nano.crop_recall_035 != null) {
      const shrink = fixed(tiny.size_mb / tinyInt8.size_mb, 1);
      const tinyCropClause = tinyInt8.crop_recall_035 != null
        ? ` and ${fixed(tinyInt8.crop_recall_035 * 100, 2)}% 3× crop-zoom recall`
        : "";
      parts.push(
        `Takeaway: 3× crop-zoom on YOLOX-Nano (${fixed(nano.size_mb, 2)} MB, ${fixed(nano.crop_recall_035 * 100, 2)}% crop recall) ` +
        `outperforms whole-frame YOLOX-S ${fixed(yoloxS.input_size, 0)} (${fixed(yoloxS.size_mb, 2)} MB, ${fixed(yoloxS.whole_recall_035 * 100, 2)}%); ` +
        `YOLOX-Tiny dynamic INT8 shrinks ${shrink}× to ${fixed(tinyInt8.size_mb, 2)} MB while keeping ` +
        `${fixed(tinyInt8.whole_recall_035 * 100, 2)}% whole-frame recall (${fixed(tinyInt8.max_dist_50pct_m, 2)} m)${tinyCropClause}, ` +
        `whereas naive dynamic INT8 collapses YOLOX-Nano to ${fixed(nanoInt8.whole_recall_035 * 100, 2)}%. `,
      );
    }
    const qf = data.quant_followup;
    if (
      qf && typeof qf === "object"
      && qf.calibration_disjoint_verified === true
      && Number.isFinite(qf.calibration_photo_count)
      && Number.isFinite(qf.yolox_nano_qdq_full_recall_035)
      && Number.isFinite(qf.yolox_nano_qdq_selective_recall_035)
      && Number.isFinite(qf.yolox_nano_qdq_selective_excluded_nodes)
    ) {
      parts.push(
        `Static QDQ INT8 follow-up (${fixed(qf.calibration_photo_count, 0)} disjoint calibration photos): ` +
        `YOLOX-Nano still collapses to ${fixed(qf.yolox_nano_qdq_full_recall_035 * 100, 2)}% full QDQ ` +
        `and ${fixed(qf.yolox_nano_qdq_selective_recall_035 * 100, 2)}% selective QDQ ` +
        `(${fixed(qf.yolox_nano_qdq_selective_excluded_nodes, 0)} FP32 depthwise+head nodes) — keep YOLOX-Nano FP32 or use YOLOX-Tiny INT8. `,
      );
    }
    parts.push(
      `You can compare the ${operationalCount} operational profiles in `,
      h("a", { href: "replay.html" }, "the Replay viewer"),
      " (GPX simulation options) or read the full scorecard in ",
      h("a", { href: "https://github.com/dylanstechmann/follow-me-drone-agent/blob/main/docs/colab-benchmarks.md" }, "docs/colab-benchmarks.md"),
      ".",
    );
    clear(els.benchFootnote).append(...parts);
  }
  return true;
}

async function loadColabBenchmarks() {
  if (!els.benchTable) return;
  try {
    const data = await fetchJSON("data/colab-benchmarks.json");
    renderColabBenchmarks(data);
  } catch {
    // Keep the static fallback table row and docs link without raising errors.
    els.benchTable.dataset.benchState = "fallback";
    syncBenchScrollHint();
  }
}

async function main() {
  initPage();
  wire();
  showMarker();
  const benchmarksTask = loadColabBenchmarks();
  try {
    const build = await fetchJSON("data/build.json");
    if (!build.camera) {
      state.cameraAvailable = false;
      els.start.disabled = true;
      els.photo.disabled = true;
      const fileBtn = els.photo.closest(".file-btn");
      if (fileBtn) {
        fileBtn.classList.add("disabled");
        fileBtn.setAttribute("aria-disabled", "true");
      }
      els.fov.disabled = true;
      say("This build of the site has no detector. The published site has one.", true);
    }
  } catch (error) {
    // The page still offers the marker without build information.
  }
  await benchmarksTask;
}

main();
