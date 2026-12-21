// Parts page: shows each part from cad/ in 3D with a printer-bed outline and live
// overhang shading, re-renders with OpenSCAD in a worker when a slider moves, shows
// R0-R5 fabrication readiness + slicer estimates alongside catalog estimates, and
// builds downloadable local-only R3/R4 measurement JSON files (nothing uploaded).
import { clear, fetchJSON, fixed, h, initPage } from "./common.js";
import { askWorker } from "./python.js";
import { analyzeMesh } from "./stl.js";
import { buildMeasurementRecord, previewHoleSuggestions, readinessBadge } from "./parts-readiness.js";

const $ = (id) => document.getElementById(id);
const DEFAULT_BED_MM = [220, 220, 250];
const DEFAULT_OVERHANG_DEG = 45;

const state = {
  data: null,
  spc: null,
  part: null,
  values: {},
  bytes: null,
  liveAnalysis: null,
  viewer: null,
  sources: {},
  renderId: 0,
  timer: null,
  worker: null,
  showBed: true,
  showOverhangs: true,
};

function bedConfig() {
  const profile = state.data?.readiness_meta?.printer_profile;
  return {
    bedMm: Array.isArray(profile?.bed_mm) ? profile.bed_mm : DEFAULT_BED_MM,
    overhangThresholdDeg: typeof profile?.overhang_threshold_deg === "number" ? profile.overhang_threshold_deg : DEFAULT_OVERHANG_DEG,
  };
}

// ---- the 3D view -------------------------------------------------------------

function cssColor(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888888";
}

async function createViewer(container) {
  const THREE = await import("three");
  const { OrbitControls } = await import("three/addons/controls/OrbitControls.js");
  const { STLLoader } = await import("three/addons/loaders/STLLoader.js");

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  container.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 4 / 3, 0.5, 5000);
  camera.up.set(0, 0, 1); // OpenSCAD's Z is up
  const controls = new OrbitControls(camera, renderer.domElement);
  const sky = new THREE.HemisphereLight(0xffffff, 0x303030, 0.9);
  sky.position.set(0, 0, 1);
  scene.add(sky);
  const sun = new THREE.DirectionalLight(0xffffff, 2.2);
  scene.add(sun);
  const fill = new THREE.DirectionalLight(0xffffff, 0.5);
  scene.add(fill);
  const material = new THREE.MeshStandardMaterial({ roughness: 0.6, metalness: 0, vertexColors: true });
  const loader = new STLLoader();

  let mesh = null;
  let grid = null;
  let bedOutline = null;
  let gridAt = null;
  let lastAnalysis = null;

  const draw = () => renderer.render(scene, camera);
  controls.addEventListener("change", draw);

  const paintVertexColors = () => {
    if (!mesh || !lastAnalysis) return;
    const pos = mesh.geometry.getAttribute("position");
    if (!pos) return;
    const baseColor = new THREE.Color(cssColor("--accent"));
    const warnColor = new THREE.Color(cssColor("--critical"));
    const colors = new Float32Array(pos.count * 3);
    const flags = lastAnalysis.overhangFlags;
    const highlight = state.showOverhangs;
    for (let t = 0; t < lastAnalysis.triangles; t += 1) {
      const c = highlight && flags[t] ? warnColor : baseColor;
      const start = t * 9;
      if (start + 8 >= colors.length) break;
      for (let v = 0; v < 3; v += 1) {
        colors[start + v * 3] = c.r;
        colors[start + v * 3 + 1] = c.g;
        colors[start + v * 3 + 2] = c.b;
      }
    }
    mesh.geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    mesh.geometry.attributes.color.needsUpdate = true;
  };

  const disposeObject = (obj) => {
    if (!obj) return;
    scene.remove(obj);
    if (obj.geometry) obj.geometry.dispose();
    if (obj.material) obj.material.dispose();
  };

  const placeBedAndGrid = () => {
    disposeObject(grid);
    disposeObject(bedOutline);
    grid = null;
    bedOutline = null;
    if (!gridAt) return;

    const color = new THREE.Color(cssColor("--muted"));
    grid = new THREE.GridHelper(gridAt.cells * 10, gridAt.cells, color, color); // 10 mm squares
    grid.rotation.x = Math.PI / 2;
    grid.position.set(gridAt.x, gridAt.y, gridAt.z);
    grid.material.transparent = true;
    grid.material.opacity = 0.32;
    scene.add(grid);

    if (state.showBed && lastAnalysis) {
      const [bx, by] = lastAnalysis.bedMm;
      const hx = bx / 2;
      const hy = by / 2;
      const z = gridAt.z + 0.02;
      const pts = [
        new THREE.Vector3(gridAt.x - hx, gridAt.y - hy, z),
        new THREE.Vector3(gridAt.x + hx, gridAt.y - hy, z),
        new THREE.Vector3(gridAt.x + hx, gridAt.y + hy, z),
        new THREE.Vector3(gridAt.x - hx, gridAt.y + hy, z),
      ];
      const bedGeo = new THREE.BufferGeometry().setFromPoints(pts);
      const bedColor = new THREE.Color(lastAnalysis.fitsBed ? cssColor("--good") : cssColor("--critical"));
      const bedMat = new THREE.LineBasicMaterial({ color: bedColor });
      bedOutline = new THREE.LineLoop(bedGeo, bedMat);
      scene.add(bedOutline);
    }
  };

  const recolor = () => {
    scene.background = new THREE.Color(cssColor("--surface"));
    paintVertexColors();
    placeBedAndGrid();
    draw();
  };

  const resize = () => {
    const width = container.clientWidth || 600;
    const height = Math.round(Math.min(width * 0.72, 520));
    renderer.setSize(width, height);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    draw();
  };

  const frame = () => {
    if (!mesh) return;
    const box = mesh.geometry.boundingBox;
    const centre = new THREE.Vector3();
    box.getCenter(centre);
    const size = new THREE.Vector3();
    box.getSize(size);
    const span = Math.max(size.x, size.y, size.z, 10);
    controls.target.copy(centre);
    camera.position.set(centre.x + span * 1.15, centre.y - span * 1.55, centre.z + span * 1.15);
    sun.position.set(centre.x + span, centre.y - span * 0.6, centre.z + span * 2);
    fill.position.set(centre.x - span * 1.5, centre.y + span, centre.z + span * 0.5);
    camera.near = Math.max(0.2, span / 100);
    camera.far = Math.max(span * 50, 2000);
    camera.updateProjectionMatrix();
    controls.update();
    draw();
  };

  const show = (bytes, analysis, refit) => {
    const buffer = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    const geometry = loader.parse(buffer);
    geometry.computeBoundingBox();
    if (mesh) {
      scene.remove(mesh);
      mesh.geometry.dispose();
    }
    lastAnalysis = analysis;
    mesh = new THREE.Mesh(geometry, material);
    scene.add(mesh);
    const box = geometry.boundingBox;
    const [bx, by] = analysis.bedMm;
    const size = Math.max(box.max.x - box.min.x, box.max.y - box.min.y, bx, by);
    gridAt = {
      cells: Math.max(10, Math.ceil(size / 10)),
      x: (box.min.x + box.max.x) / 2,
      y: (box.min.y + box.max.y) / 2,
      z: box.min.z - 0.05,
    };
    recolor();
    if (refit) frame();
    else draw();
  };

  const refreshOverlays = () => {
    paintVertexColors();
    placeBedAndGrid();
    draw();
  };

  if (window.ResizeObserver) new ResizeObserver(resize).observe(container);
  new MutationObserver(recolor).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", recolor);
  resize();
  return { show, frame, refreshOverlays };
}

// ---- rendering ---------------------------------------------------------------

function overrides() {
  const changed = {};
  for (const p of state.part.params) {
    if (state.values[p.name] !== p.default) changed[p.name] = state.values[p.name];
  }
  return changed;
}

async function sourceOf(part) {
  if (!state.sources[part.id]) {
    const response = await fetch(part.scad);
    if (!response.ok) throw new Error(`${part.scad}: ${response.status}`);
    state.sources[part.id] = await response.text();
  }
  return state.sources[part.id];
}

function resetWorker() {
  if (state.worker) {
    state.worker.terminate();
    state.worker = null;
  }
}

function renderInBrowser(id, source, changed) {
  if (!state.worker) state.worker = new Worker(new URL("./parts-worker.js", import.meta.url), { type: "module" });
  const worker = state.worker;
  return askWorker(worker, { id, source, overrides: changed }, [], {
    onFatal: () => {
      if (state.worker === worker) resetWorker();
    },
  });
}

function setStatus(text, isError = false) {
  $("render-status").textContent = text;
  $("render-status").classList.toggle("error", isError);
}

function updateLiveGeometryStatus(analysis) {
  const el = $("geometry-live-status");
  if (!analysis) {
    el.textContent = "";
    return;
  }
  const bedText = `${analysis.bedMm.join(" × ")} mm assumed bed`;
  const fitText = analysis.fitsBed ? `Fits ${bedText}` : `Exceeds ${bedText}`;
  const ohText = analysis.overhangFlagged
    ? `Overhangs (> ${analysis.overhangThresholdDeg}°): ${fixed(analysis.overhangAreaMm2, 1)} mm² (${analysis.overhangTriangles} triangles, max ${fixed(analysis.maxOverhangAngleDeg, 0)}°)`
    : `No unsupported overhangs > ${analysis.overhangThresholdDeg}°`;
  el.textContent = `${fitText} · ${ohText}.`;
  el.classList.toggle("warn-text", !analysis.fitsBed || analysis.overhangFlagged);
}

function showBytes(bytes, refit) {
  state.bytes = bytes;
  const cfg = bedConfig();
  state.liveAnalysis = analyzeMesh(bytes, cfg);
  $("download-stl").disabled = false;
  if (state.viewer) state.viewer.show(bytes, state.liveAnalysis, refit);
  updateLiveGeometryStatus(state.liveAnalysis);
  renderCard();
}

async function rerender(refit = false) {
  const part = state.part;
  const changed = overrides();
  if (!Object.keys(changed).length && part.stl) return loadPrebuilt(part, refit);
  if (!state.data.openscad) {
    setStatus("This build of the site cannot render in the browser. Download the OpenSCAD source and open it in OpenSCAD.");
    return;
  }
  const id = ++state.renderId;
  setStatus("Rendering in your browser…");
  try {
    const source = await sourceOf(part);
    if (id !== state.renderId || part !== state.part) return;
    const result = await renderInBrowser(id, source, changed);
    if (result.id !== state.renderId || id !== state.renderId || part !== state.part) return;
    const note = result.warnings.length ? ` OpenSCAD warned: ${result.warnings.join(" ")}` : "";
    setStatus(`Rendered in your browser in ${fixed(result.ms / 1000, 1)} s.${note}`, Boolean(result.warnings.length));
    showBytes(new Uint8Array(result.buffer), refit);
  } catch (error) {
    if (id !== state.renderId || part !== state.part) return;
    setStatus(`OpenSCAD could not render these settings: ${error.message}`, true);
  }
}

async function loadPrebuilt(part, refit) {
  const id = ++state.renderId;
  setStatus("Loading…");
  try {
    const response = await fetch(part.stl);
    if (id !== state.renderId || part !== state.part) return;
    if (!response.ok) throw new Error(`${part.stl}: ${response.status}`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (id !== state.renderId || part !== state.part) return;
    setStatus("Default settings, rendered when the site was built.");
    showBytes(bytes, refit);
  } catch (error) {
    if (id !== state.renderId || part !== state.part) return;
    setStatus(`Could not load the STL: ${error.message}`, true);
  }
}

// ---- the panels --------------------------------------------------------------

function makeBadgeElement(part) {
  const rd = part.readiness;
  const badge = readinessBadge(rd?.level || "R0", rd?.level_name || "Designed");
  return h(
    "span",
    { class: `readiness-badge tone-${badge.tone}` },
    h("span", { "aria-hidden": "true" }, badge.icon),
    ` ${badge.label}`,
  );
}

function renderTabs() {
  const tabs = clear($("part-tabs"));
  for (const part of state.data.parts) {
    const lvl = part.readiness?.level || "R0";
    tabs.appendChild(h(
      "button",
      {
        type: "button",
        class: "btn part-tab-btn",
        "aria-pressed": part === state.part ? "true" : "false",
        onclick: () => selectPart(part.id),
      },
      h("span", {}, part.title),
      h("span", { class: `tab-level tone-${readinessBadge(lvl).tone}` }, lvl),
    ));
  }
}

function renderTurntable() {
  const part = state.part;
  const glbLink = $("download-glb");
  if (part.glb) {
    glbLink.href = part.glb;
    glbLink.download = `${part.id}.glb`;
    glbLink.hidden = false;
  } else {
    glbLink.hidden = true;
    glbLink.removeAttribute("href");
  }

  const section = $("turntable-section");
  if (part.preview_png) {
    const img = $("turntable-img");
    img.src = part.preview_png;
    img.alt = `Headless Blender Cycles render of ${part.title} at default parameters`;
    $("turntable-caption").textContent = `${part.title} (${part.file}) rendered at build time with headless Blender Cycles CPU. Not committed to git.`;
    section.hidden = false;
  } else {
    section.hidden = true;
  }
}

function renderCard() {
  const part = state.part;
  const rd = part.readiness;
  const customActive = Object.keys(overrides()).length > 0;
  const facts = [];
  const analysis = state.liveAnalysis;

  if (analysis) {
    const cm3 = analysis.volume / 1000;
    facts.push(["Size on the plate", `${analysis.size.map((s) => fixed(s, 1)).join(" × ")} mm`]);
    facts.push(["Printer-bed fit", analysis.fitsBed
      ? `Fits assumed ${analysis.bedMm.join(" × ")} mm bed`
      : `Exceeds assumed ${analysis.bedMm.join(" × ")} mm bed`]);
    facts.push(["Overhangs (> " + analysis.overhangThresholdDeg + "°)", analysis.overhangFlagged
      ? `${fixed(analysis.overhangAreaMm2, 1)} mm² (${analysis.overhangTriangles} triangles, max ${fixed(analysis.maxOverhangAngleDeg, 0)}°)`
      : "None flagged"]);
    facts.push(["Solid volume", `${fixed(cm3, 1)} cm³`]);
    const solid = Object.entries(state.data.density).map(([m, d]) => `${Math.round(cm3 * d)} g of ${m}`).join(", ");
    facts.push(["If printed fully solid", solid]);
  } else if (rd?.geometry) {
    facts.push(["Default size on plate", `${rd.geometry.size_mm.join(" × ")} mm`]);
    facts.push(["Mesh manifold check", rd.geometry.closed_manifold ? "Closed manifold" : "Open / non-manifold"]);
  }

  if (rd?.r2_slicer) {
    const slc = rd.r2_slicer;
    const suffix = customActive ? " (default parameters; move sliders to inspect geometry live)" : " (assumed generic printer profile, estimate only)";
    facts.push([
      "PrusaSlicer estimate (R2)",
      `${slc.estimated_grams} g ${slc.material}, ${slc.estimated_minutes} min (${slc.estimated_time_label})${suffix}`,
    ]);
  }
  if (part.catalog) {
    facts.push(["Parts catalog estimate", `${part.catalog.grams} g of ${part.catalog.material} (kept until measured)`]);
  }

  facts.push(
    ["Material", part.material],
    ["Layer height", `${part.layer_mm} mm`],
    ["Walls", String(part.walls)],
    ["Infill", part.infill],
    ["Supports", part.supports],
    ["Stage", part.gate],
  );

  const callouts = [];

  if (rd?.catalog_comparison?.flagged) {
    callouts.push(h(
      "div",
      { class: "notice callout-gap", role: "note" },
      h("p", { class: "small" }, h("strong", {}, "Catalog vs slicer discrepancy (flagged): "), rd.catalog_comparison.flag_reasons.join(" ")),
    ));
  }

  const geomFlags = [];
  if (rd?.r1_geometry?.flags?.length && !customActive) {
    geomFlags.push(...rd.r1_geometry.flags);
  } else if (analysis) {
    if (!analysis.fitsBed) geomFlags.push(`Current slider settings exceed the assumed ${analysis.bedMm.join(" × ")} mm printer bed.`);
    if (analysis.overhangFlagged) {
      geomFlags.push(`Current slider geometry has ${fixed(analysis.overhangAreaMm2, 1)} mm² of overhangs above ${analysis.overhangThresholdDeg}° (highlighted in red in the 3D view).`);
    }
  }
  if (geomFlags.length) {
    callouts.push(h(
      "div",
      { class: "dfm-flags" },
      h("h3", {}, "Geometry & printability flags"),
      h("ul", { class: "small" }, geomFlags.map((flag) => h("li", {}, flag))),
    ));
  }

  const holeMeta = state.data?.readiness_meta?.hole_suggestions;
  const partSuggestions = (holeMeta?.suggestions || []).filter((s) => s.part_id === part.id);
  if (partSuggestions.length) {
    callouts.push(h(
      "div",
      { class: "dfm-flags" },
      h("h3", {}, "Hole-gauge parameter suggestions (not auto-applied)"),
      h("ul", { class: "small" }, partSuggestions.map((s) => h(
        "li",
        {},
        `${s.parameter}: default ${s.current_default_mm} mm → suggested ${s.suggested_mm} mm (${s.basis})`,
      ))),
    ));
  }

  const measured = part.measured
    ? h("p", { class: "small" }, h("strong", {}, "Measured: "), `${part.measured.grams} g, ${part.measured.minutes} min in ${part.measured.material}, ${part.measured.date}.`)
    : h("p", { class: "small muted" }, "No real print recorded yet (R3/R4 pending). Use the Record a print form below after printing and weighing this part.");

  clear($("part-card")).append(
    h("div", { class: "card-status-row" },
      makeBadgeElement(part),
      h("span", { class: "small muted" }, "Tools check R0–R2 · R5 owner manual only"),
    ),
    h("h2", {}, part.title),
    h("p", { class: "small" }, part.purpose),
    h("dl", { class: "facts parts-facts" }, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    ...callouts,
    measured,
    h("h3", {}, "How to print it"),
    h("p", { class: "small" }, part.orientation),
    h("h3", {}, "Test before you rely on it"),
    h("p", { class: "small" }, part.test),
    h("h3", {}, "Safety"),
    h("p", { class: "small" }, part.safety),
  );
}

function formatValue(p, value) {
  if (typeof value === "number") {
    const digits = p.step && p.step < 1 ? String(p.step).split(".")[1].length : 0;
    return value.toFixed(digits);
  }
  return String(value);
}

function renderParams() {
  const form = clear($("params"));
  const canRender = state.data.openscad;
  $("params-note").textContent = canRender
    ? "Changes render in your browser with OpenSCAD, about a second each, and update printer-bed fit and overhang shading live. The defaults are guesses: measure your own hardware."
    : "This build of the site cannot render in the browser, so the sliders are off. Download the source and change the same values in OpenSCAD's Customizer.";
  const groups = new Map();
  for (const p of state.part.params) {
    if (!groups.has(p.group)) groups.set(p.group, []);
    groups.get(p.group).push(p);
  }
  for (const [group, list] of groups) {
    const fieldset = h("fieldset", {}, h("legend", {}, group));
    for (const p of list) {
      const id = `param-${p.name}`;
      const output = h("output", { for: id }, formatValue(p, state.values[p.name]));
      let input;
      if (p.choices && p.choices.length) {
        input = h("select", { id, name: p.name, disabled: !canRender }, p.choices.map((c) => h("option", { value: c, selected: String(state.values[p.name]) === c }, c)));
      } else {
        input = h("input", { id, name: p.name, type: "range", min: p.min, max: p.max, step: p.step, value: state.values[p.name], disabled: !canRender });
      }
      input.addEventListener("input", () => {
        const raw = input.value;
        state.values[p.name] = p.choices && p.choices.length ? raw : Number(raw);
        output.textContent = formatValue(p, state.values[p.name]);
        clearTimeout(state.timer);
        state.timer = setTimeout(() => rerender(false), 300);
      });
      fieldset.appendChild(h("div", { class: "param" }, h("label", { for: id }, p.label), input, output));
    }
    form.appendChild(fieldset);
  }
}

// ---- Record a print form (post-interaction accessible validation) ------------

function todayIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function syncRecordFormForPart(part) {
  $("record-part-label").textContent = `${part.title} (${part.id})`;
  $("rec-holes-fieldset").hidden = part.id !== "fit_gauge";
  $("rec-layer").value = String(part.layer_mm);
  $("rec-walls").value = String(part.walls);
  const infillMatch = String(part.infill).match(/(\d+)/);
  $("rec-infill").value = infillMatch ? infillMatch[1] : "20";
  const prefMat = part.readiness?.r2_slicer?.material || "PLA";
  const matRadio = document.querySelector(`#record-print-form input[name="material"][value="${prefMat}"]`);
  if (matRadio) matRadio.checked = true;
  $("rec-material-other-wrap").hidden = true;
  $("rec-material-other").required = false;
  if (!$("rec-date").value) $("rec-date").value = todayIso();
  if (!$("rec-test-date").value) $("rec-test-date").value = todayIso();
  $("record-status").textContent = "";
  $("record-status").classList.remove("error");
  $("record-preview-wrap").hidden = true;
  updateHolePreview();
}

function readRecordFormValues() {
  const form = $("record-print-form");
  const fd = new FormData(form);
  const holeResults = state.part?.id === "fit_gauge"
    ? {
        M2: fd.get("hole_M2"),
        "M2.5": fd.get("hole_M2.5"),
        M3: fd.get("hole_M3"),
        M4: fd.get("hole_M4"),
      }
    : null;
  return {
    part_id: state.part?.id || "",
    recorded_by_role: fd.get("recorded_by_role"),
    date: fd.get("date"),
    printer: fd.get("printer"),
    material: fd.get("material"),
    material_other: fd.get("material_other"),
    measured_grams: fd.get("measured_grams"),
    measured_minutes: fd.get("measured_minutes"),
    layer_mm: fd.get("layer_mm"),
    walls: fd.get("walls"),
    infill_pct: fd.get("infill_pct"),
    nozzle_mm: fd.get("nozzle_mm"),
    test_completed: $("rec-test-completed").checked,
    test_passed: fd.get("test_passed"),
    test_date: fd.get("test_date"),
    test_notes: fd.get("test_notes"),
    hole_gauge_results: holeResults,
    notes: fd.get("notes"),
    parameter_overrides: state.part ? overrides() : {},
  };
}

function updateHolePreview() {
  const box = $("rec-hole-suggestions-preview");
  if (!box || state.part?.id !== "fit_gauge") return;
  const parse = (id) => {
    const raw = $(id).value.trim();
    if (!raw) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n <= 1.5 ? n : null;
  };
  const suggestions = previewHoleSuggestions({
    M2: parse("rec-hole-M2"),
    "M2.5": parse("rec-hole-M25"),
    M3: parse("rec-hole-M3"),
    M4: parse("rec-hole-M4"),
  });
  if (!suggestions.length) {
    box.textContent = "";
    return;
  }
  box.textContent = "Preview suggestions (not auto-applied): " + suggestions
    .map((s) => `${s.part_id}.${s.parameter} → ${s.suggested_mm} mm`)
    .join(" · ");
}

function initAccessibleRecordForm() {
  const form = $("record-print-form");
  const announcer = document.createElement("div");
  announcer.setAttribute("aria-live", "polite");
  announcer.className = "visually-hidden";
  document.body.append(announcer);
  let announceTimer = null;
  let announcedField = null;

  const fieldMap = {
    recorded_by_role: $("rec-role"),
    date: $("rec-date"),
    printer: $("rec-printer"),
    material: $("rec-material-other"),
    measured_grams: $("rec-grams"),
    measured_minutes: $("rec-minutes"),
    layer_mm: $("rec-layer"),
    walls: $("rec-walls"),
    infill_pct: $("rec-infill"),
    nozzle_mm: $("rec-nozzle"),
    test_date: $("rec-test-date"),
    test_notes: $("rec-test-notes"),
    hole_M2: $("rec-hole-M2"),
    "hole_M2.5": $("rec-hole-M25"),
    hole_M3: $("rec-hole-M3"),
    hole_M4: $("rec-hole-M4"),
    notes: $("rec-notes"),
  };

  const linkError = (el, shown) => {
    const errorId = el?.dataset?.error;
    if (!errorId) return;
    const ids = (el.getAttribute("aria-describedby") || "").split(/\s+/).filter((id) => id && id !== errorId);
    if (shown) ids.push(errorId);
    if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
    else el.removeAttribute("aria-describedby");
  };

  const announceError = (el, msg) => {
    const label = el.labels?.[0]?.textContent?.replace("*", "").trim() || "";
    clearTimeout(announceTimer);
    announcer.textContent = "";
    announcedField = el;
    announceTimer = setTimeout(() => {
      announcer.textContent = `${label ? `${label}: ` : ""}${msg}`;
    }, 500);
  };

  const setFieldError = (el, message, { announce = false, forceMark = false } = {}) => {
    if (!el || !el.matches?.("input, select, textarea")) return;
    el.setCustomValidity(message || "");
    const errorEl = el.dataset.error ? $(el.dataset.error) : null;
    if (errorEl && message) {
      errorEl.textContent = `⚠ ${message}`;
    }
    const invalid = Boolean(message) && (forceMark || el.matches(":user-invalid") || el.classList.contains("user-invalid-fallback"));
    el.classList.toggle("user-invalid-fallback", invalid);
    el.setAttribute("aria-invalid", invalid ? "true" : "false");
    linkError(el, invalid);
    if (invalid && announce) announceError(el, message);
    if (!invalid && announcedField === el) {
      clearTimeout(announceTimer);
      announcer.textContent = "";
    }
  };

  const validateSingleField = (el, { announce = false, forceMark = false } = {}) => {
    if (!el || !el.matches?.("input, select, textarea")) return;
    const key = Object.entries(fieldMap).find(([, node]) => node === el)?.[0];
    if (!key) return;
    const { errors } = buildMeasurementRecord(readRecordFormValues());
    const msg = errors[key] || "";
    setFieldError(el, msg, { announce, forceMark: forceMark || Boolean(msg) });
  };

  // Start every input at aria-invalid="false" so screen readers never announce errors prematurely.
  form.querySelectorAll("input, select, textarea").forEach((el) => {
    el.setAttribute("aria-invalid", "false");
  });

  form.addEventListener("blur", (e) => {
    if (e.target.matches?.("input, select, textarea")) {
      validateSingleField(e.target, { announce: true, forceMark: true });
    }
  }, true);

  form.addEventListener("input", (e) => {
    const el = e.target;
    if (el.id?.startsWith("rec-hole-")) updateHolePreview();
    if (el.getAttribute("aria-invalid") === "true") {
      validateSingleField(el, { announce: false, forceMark: true });
    }
  });

  form.querySelectorAll('input[name="material"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      const other = radio.value === "Other" && radio.checked;
      $("rec-material-other-wrap").hidden = !other;
      $("rec-material-other").required = other;
      if (!other) setFieldError($("rec-material-other"), "");
    });
  });

  $("rec-test-completed").addEventListener("change", (e) => {
    const on = e.target.checked;
    e.target.setAttribute("aria-expanded", on ? "true" : "false");
    $("rec-test-fields").hidden = !on;
    $("rec-test-date").required = on;
    $("rec-test-notes").required = on;
    if (!on) {
      $("rec-test-passed-error").classList.remove("shown");
      setFieldError($("rec-test-date"), "");
      setFieldError($("rec-test-notes"), "");
    }
  });

  form.querySelectorAll('input[name="test_passed"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      $("rec-test-passed-error").classList.remove("shown");
    });
  });

  form.addEventListener("reset", () => {
    setTimeout(() => {
      form.querySelectorAll("input, select, textarea").forEach((el) => {
        el.setCustomValidity("");
        el.classList.remove("user-invalid-fallback");
        el.setAttribute("aria-invalid", "false");
        linkError(el, false);
      });
      $("rec-test-fields").hidden = true;
      $("rec-test-completed").setAttribute("aria-expanded", "false");
      $("rec-test-passed-error").classList.remove("shown");
      if (state.part) syncRecordFormForPart(state.part);
    });
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const { errors, record, projectedLevel } = buildMeasurementRecord(readRecordFormValues());
    let firstInvalid = null;

    for (const [key, el] of Object.entries(fieldMap)) {
      const msg = errors[key] || "";
      setFieldError(el, msg, { announce: false, forceMark: Boolean(msg) });
      if (msg && !firstInvalid) firstInvalid = el;
    }

    const testPassedErr = $("rec-test-passed-error");
    if (errors.test_passed) {
      testPassedErr.textContent = `⚠ ${errors.test_passed}`;
      testPassedErr.classList.add("shown");
      if (!firstInvalid) firstInvalid = form.querySelector('input[name="test_passed"]');
    } else {
      testPassedErr.classList.remove("shown");
    }

    if (firstInvalid || !record) {
      $("record-status").textContent = "Fix the highlighted fields before downloading the measurement file.";
      $("record-status").classList.add("error");
      if (firstInvalid) firstInvalid.focus();
      return;
    }

    const pretty = JSON.stringify(record, null, 2) + "\n";
    const filename = `${record.part_id}.json`;
    download(filename, new Blob([pretty], { type: "application/json" }));
    $("record-preview").textContent = pretty;
    $("record-preview-wrap").hidden = false;
    $("record-status").textContent = `Downloaded ${filename} (qualifies for ${projectedLevel} once saved in fabrication/measurements/${filename} and checked with follow_me.fabrication). Nothing was uploaded.`;
    $("record-status").classList.remove("error");
  });
}

// ---- downloads & selection ---------------------------------------------------

function download(name, blob) {
  const url = URL.createObjectURL(blob);
  const link = h("a", { href: url, download: name });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadScad() {
  const part = state.part;
  let text = await sourceOf(part);
  const changed = overrides();
  if (Object.keys(changed).length) {
    text += "\n// Values chosen on the website\n";
    for (const [name, value] of Object.entries(changed)) text += `${name} = ${typeof value === "string" ? JSON.stringify(value) : value};\n`;
  }
  download(`${part.id}${Object.keys(changed).length ? "-custom" : ""}.scad`, new Blob([text], { type: "text/plain" }));
}

const REGIME_LABELS = {
  nominal_centered: "Nominal centered",
  calibration_drift: "Calibration drift",
  extrusion_jitter: "Extrusion jitter",
  adversarial: "Adversarial (4 attack classes)",
};

function fmtDecimal(raw, digits = 3) {
  const n = Number(raw);
  return Number.isFinite(n) ? n.toFixed(digits) : String(raw ?? "");
}

function renderSpcSummary() {
  const section = $("spc-summary-section");
  const spcData = state.spc;
  if (!section || !spcData) return;

  const summary = spcData.spc.summary;
  const lip = spcData.lip_trade;

  clear($("spc-kpis")).append(
    h("div", { class: "card tile" },
      h("p", { class: "label" }, "Seeded dry-run batches"),
      h("p", { class: "value" }, String(summary.total_batches)),
      h("p", { class: "sub" }, `${summary.total_samples_evaluated} samples · N ∈ {${spcData.spc.batch_sizes.join(", ")}} across ${spcData.spc.evaluated_parts.length} parts`),
    ),
    h("div", { class: "card tile" },
      h("p", { class: "label" }, "Adversarial fail-closed"),
      h("p", { class: "value" }, `${summary.adversarial_samples_rejected}/${summary.adversarial_samples_evaluated}`),
      h("p", { class: "sub" }, `${summary.adversarial_fail_closed_rejection_rate_pct}% rejected · ${summary.adversarial_samples_accepted} accepted · PII/R5 blocked`),
    ),
    h("div", { class: "card tile" },
      h("p", { class: "label" }, "Tag lip trade (15 rows)"),
      h("p", { class: "value" }, `${lip.clearing_row_count}/${lip.row_count} clear`),
      h("p", { class: "sub" }, `Current lip ${lip.current_lid_lip_thickness_mm} mm · CAD unchanged`),
    ),
    h("div", { class: "card tile" },
      h("p", { class: "label" }, "Hardware & release state"),
      h("p", { class: "value" }, "Unprinted (R2)"),
      h("p", { class: "sub" }, "R3/R4 pending real prints · R5 owner manual only"),
    ),
  );

  $("spc-regimes-note").textContent =
    `Evaluated offline through follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement ` +
    `against assumed profile ${spcData.assumed_printer_profile.profile_id} ` +
    `(${spcData.assumed_printer_profile.nozzle_mm} mm nozzle, ${spcData.assumed_printer_profile.extrusion_width_mm} mm extrusion). ` +
    `Adversarial classes: ${spcData.spc.adversarial_attack_classes.join(", ")}.`;

  const regimesBody = clear($("spc-regimes-body"));
  for (const row of spcData.spc.regimes) {
    regimesBody.appendChild(h("tr", {},
      h("th", { scope: "row" }, REGIME_LABELS[row.id] || row.id),
      h("td", { class: "num" }, String(row.batch_count)),
      h("td", { class: "num" }, String(row.total_samples_evaluated)),
      h("td", { class: "num" }, `${row.overall_any_char_oos_count} (${fmtDecimal(row.overall_any_char_oos_defect_rate_pct, 1)}%)`),
      h("td", { class: "num" }, String(row.overall_validator_accepted_count)),
      h("td", { class: "num" }, `${row.overall_validator_rejected_count} (${fmtDecimal(row.overall_validator_rejection_rate_pct, 1)}%)`),
      h("td", { class: "num" }, fmtDecimal(row.n30_min_dimensional_cp, 3)),
      h("td", { class: "num" }, fmtDecimal(row.n30_min_dimensional_cpk, 3)),
    ));
  }

  const minOpts = Object.entries(lip.min_clearing_by_extrusion_width_mm)
    .map(([ew, opt]) => {
      const sign = Number(opt.estimated_pla_mass_delta_grams) > 0 ? "+" : "";
      return `${ew} mm width → ${opt.min_clearing_lid_lip_thickness_mm} mm lip (${sign}${fmtDecimal(opt.estimated_pla_mass_delta_grams, 3)} g PLA, ${opt.requires_scad_edit ? "SCAD edit needed" : "matches current 1.2 mm"})`;
    })
    .join(" · ");
  $("lip-trade-summary").textContent =
    `Minimum 3-perimeter-clearing lip by extrusion width (baseline R2 ${lip.baseline_r2_slicer_pla_grams} g PLA vs ${lip.baseline_solid_stl_pla_ceiling_grams} g solid ceiling, auto_applied=false): ${minOpts}.`;
  $("lip-trade-clearance-note").textContent = lip.board_clearance_note;

  const lipBody = clear($("lip-trade-body"));
  for (const row of lip.rows) {
    const clears = Boolean(row.clears_3_perimeter_advisory);
    const deltaSign = Number(row.estimated_pla_mass_delta_grams) > 0 ? "+" : "";
    lipBody.appendChild(h("tr", {},
      h("th", { scope: "row", class: "num" }, fmtDecimal(row.lid_lip_thickness_mm, 2)),
      h("td", { class: "num" }, fmtDecimal(row.extrusion_width_mm, 2)),
      h("td", { class: "num" }, String(row.full_perimeter_count)),
      h("td", { class: "num" }, fmtDecimal(row.gap_fill_width_mm, 2)),
      h("td", {}, h("span", { class: `spc-pill ${clears ? "spc-clear" : "spc-flag"}` }, clears ? "Clears 3 walls" : "Below 3 walls")),
      h("td", { class: "num" }, `${deltaSign}${fmtDecimal(row.estimated_pla_mass_delta_grams, 3)}`),
      h("td", { class: "num" }, fmtDecimal(row.projected_r2_slicer_pla_mass_grams, 3)),
      h("td", {}, `${row.inner_cavity_mm[0]} × ${row.inner_cavity_mm[1]}`),
      h("td", {}, row.requires_scad_edit ? "Yes (not applied)" : "No (baseline)"),
    ));
  }

  $("spc-source-meta").textContent =
    `Read-only summary of ${spcData.source_file} (${spcData.scenario_id}, SHA-256 ${spcData.source_sha256.slice(0, 12)}…). ` +
    `All flags preserved: synthetic=${spcData.synthetic}, r3_printed=${spcData.r3_printed}, r5_released=${spcData.r5_released}, cad_file_modified=${spcData.cad_file_modified}.`;

  section.hidden = false;
}

function safeHashId() {
  try {
    return decodeURIComponent(location.hash.slice(1));
  } catch {
    return "";
  }
}

function selectPart(id) {
  clearTimeout(state.timer);
  state.timer = null;
  state.renderId += 1;
  const part = state.data.parts.find((p) => p.id === id) || state.data.parts[0];
  state.part = part;
  state.values = Object.fromEntries(part.params.map((p) => [p.name, p.default]));
  state.bytes = null;
  state.liveAnalysis = null;
  $("download-stl").disabled = true;
  $("geometry-live-status").textContent = "";
  history.replaceState(null, "", `#${part.id}`);
  renderTabs();
  renderParams();
  renderTurntable();
  renderCard();
  syncRecordFormForPart(part);
  if (part.stl) loadPrebuilt(part, true);
  else rerender(true);
}

async function main() {
  initPage();
  initAccessibleRecordForm();
  try {
    state.data = await fetchJSON("data/parts.json");
  } catch (error) {
    setStatus(`Could not load the parts list (${error.message}).`, true);
    return;
  }
  try {
    state.spc = await fetchJSON("data/spc_summary.json");
    renderSpcSummary();
  } catch {
    state.spc = null;
  }
  if (state.data.viewer) {
    try {
      state.viewer = await createViewer($("viewer"));
    } catch (error) {
      $("viewer").textContent = `The 3D view could not start (${error.message}). The downloads still work.`;
    }
  } else {
    $("viewer").textContent = "This build of the site has no 3D viewer (it was built without --vendor). The downloads still work.";
  }
  $("toggle-bed").addEventListener("change", (e) => {
    state.showBed = e.target.checked;
    if (state.viewer) state.viewer.refreshOverlays();
  });
  $("toggle-overhangs").addEventListener("change", (e) => {
    state.showOverhangs = e.target.checked;
    if (state.viewer) state.viewer.refreshOverlays();
  });
  $("download-stl").addEventListener("click", () => {
    if (state.bytes) download(`${state.part.id}${Object.keys(overrides()).length ? "-custom" : ""}.stl`, new Blob([state.bytes], { type: "model/stl" }));
  });
  $("download-scad").addEventListener("click", downloadScad);
  $("reset-view").addEventListener("click", () => state.viewer && state.viewer.frame());
  $("reset-params").addEventListener("click", () => selectPart(state.part.id));
  window.addEventListener("hashchange", () => {
    const id = safeHashId();
    if (id !== state.part.id && state.data.parts.some((p) => p.id === id)) selectPart(id);
  });
  window.addEventListener("pagehide", resetWorker);
  selectPart(safeHashId());
}

main();
