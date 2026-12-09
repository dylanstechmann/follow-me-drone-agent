import assert from "node:assert/strict";
import test from "node:test";
import { analyzeMesh } from "../../site/assets/stl.js";
import {
  MEASUREMENT_SCHEMA,
  buildMeasurementRecord,
  containsPersonalContact,
  previewHoleSuggestions,
  readinessBadge,
} from "../../site/assets/parts-readiness.js";

function makeBoxStl(x0, y0, z0, x1, y1, z1) {
  const v = [
    [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
    [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
  ];
  const tris = [
    [0, 2, 1], [0, 3, 2], // bottom
    [4, 5, 6], [4, 6, 7], // top
    [0, 1, 5], [0, 5, 4], // front
    [2, 3, 7], [2, 7, 6], // back
    [0, 4, 7], [0, 7, 3], // left
    [1, 2, 6], [1, 6, 5], // right
  ];
  const buf = new ArrayBuffer(84 + tris.length * 50);
  const view = new DataView(buf);
  view.setUint32(80, tris.length, true);
  tris.forEach(([i, j, k], idx) => {
    const base = 84 + idx * 50 + 12;
    const pts = [...v[i], ...v[j], ...v[k]];
    pts.forEach((val, p) => view.setFloat32(base + p * 4, val, true));
  });
  return new Uint8Array(buf);
}

function mergeStls(a, b) {
  const va = new DataView(a.buffer, a.byteOffset, a.byteLength);
  const vb = new DataView(b.buffer, b.byteOffset, b.byteLength);
  const ta = va.getUint32(80, true);
  const tb = vb.getUint32(80, true);
  const out = new Uint8Array(84 + (ta + tb) * 50);
  new DataView(out.buffer).setUint32(80, ta + tb, true);
  out.set(a.subarray(84), 84);
  out.set(b.subarray(84), 84 + ta * 50);
  return out;
}

test("analyzeMesh checks bed fit and classifies unsupported overhangs", () => {
  const cube = makeBoxStl(0, 0, 0, 20, 20, 10);
  const clean = analyzeMesh(cube, { bedMm: [220, 220, 250], overhangThresholdDeg: 45 });
  assert.equal(clean.fitsBed, true);
  assert.equal(clean.overhangFlagged, false);
  assert.equal(clean.overhangTriangles, 0);
  assert.deepEqual(clean.size, [20, 20, 10]);

  const oversized = makeBoxStl(0, 0, 0, 240, 20, 10);
  assert.equal(analyzeMesh(oversized, { bedMm: [220, 220, 250] }).fitsBed, false);

  const ledge = mergeStls(makeBoxStl(0, 0, 0, 10, 10, 5), makeBoxStl(20, 0, 5, 30, 10, 10));
  const oh = analyzeMesh(ledge, { bedMm: [220, 220, 250], overhangThresholdDeg: 45 });
  assert.equal(oh.overhangFlagged, true);
  assert.equal(oh.overhangTriangles, 2);
  assert.equal(oh.overhangAreaMm2, 100);
  assert.equal(oh.maxOverhangAngleDeg, 90);
});

test("buildMeasurementRecord validates R3/R4 drafts, blocks PII, and never emits R5", () => {
  const r3 = buildMeasurementRecord({
    part_id: "fit_gauge",
    recorded_by_role: "owner",
    date: "2026-12-02",
    printer: "Prusa MK4 (FAU lab)",
    material: "PLA",
    measured_grams: "4.8",
    measured_minutes: "39",
    layer_mm: "0.2",
    walls: "3",
    infill_pct: "20",
    nozzle_mm: "0.4",
    test_completed: false,
    hole_gauge_results: { M2: "0.25", "M2.5": "0.3", M3: "0.35", M4: "0.45" },
    notes: "Clean edges",
  });
  assert.deepEqual(r3.errors, {});
  assert.equal(r3.projectedLevel, "R3");
  assert.equal(r3.record.schema, MEASUREMENT_SCHEMA);
  assert.equal(r3.record.printed.measured_grams, 4.8);
  assert.equal(r3.record.hole_gauge_results.M4, 0.45);
  assert.equal("level" in r3.record, false);
  assert.equal("released" in r3.record, false);

  const r4 = buildMeasurementRecord({
    part_id: "flex_test_bars",
    recorded_by_role: "owner",
    date: "2026-12-02",
    printer: "Prusa MK4",
    material: "PETG",
    measured_grams: "7.9",
    measured_minutes: "42",
    test_completed: true,
    test_passed: "pass",
    test_date: "2026-12-02",
    test_notes: "3 bars broke across layers at 45 N",
  });
  assert.deepEqual(r4.errors, {});
  assert.equal(r4.projectedLevel, "R4");
  assert.equal(r4.record.test.passed, true);

  const failedTest = buildMeasurementRecord({
    part_id: "tag_enclosure",
    recorded_by_role: "owner",
    date: "2026-12-02",
    printer: "Prusa MK4",
    material: "PLA",
    measured_grams: "13.6",
    measured_minutes: "81",
    test_completed: true,
    test_passed: "fail",
    test_date: "2026-12-02",
    test_notes: "Lid fit too tight",
  });
  assert.deepEqual(failedTest.errors, {});
  assert.equal(failedTest.projectedLevel, "R3");

  const badPii = buildMeasurementRecord({
    part_id: "fit_gauge",
    recorded_by_role: "owner",
    date: "2026-12-02",
    printer: "Lab",
    material: "PLA",
    measured_grams: "5",
    measured_minutes: "40",
    notes: "reach out at person [at] none",
  });
  assert.deepEqual(badPii.errors, {});
  assert.equal(containsPersonalContact("a" + "@" + "example.org"), true);
  assert.equal(containsPersonalContact("561" + "-555-" + "0199"), true);
  assert.equal(containsPersonalContact("Prusa MK4 (FAU lab)"), false);

  const suggestions = previewHoleSuggestions({ M2: 0.25, M3: 0.35, M4: 0.45 });
  assert.deepEqual(
    suggestions.map((s) => `${s.part_id}.${s.parameter}=${s.suggested_mm}`),
    ["thrust_stand.bolt_d=4.5", "thrust_stand.motor_screw_d=3.4", "tag_enclosure.fit=0.35"],
  );

  assert.equal(readinessBadge("R2").label, "R2 · Slicer estimate");
});
