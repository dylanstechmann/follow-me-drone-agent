// Pure helpers for fabrication readiness badges and local-only print measurement JSON
// generation (schema: follow-me-drone-agent/print-measurement/1).
// Never sends data over the network; never sets R5 (manual owner release only).

export const MEASUREMENT_SCHEMA = "follow-me-drone-agent/print-measurement/1";

const EMAIL_RE = /[\w.+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b/;
const PHONE_RE = /\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const SCREWS = ["M2", "M2.5", "M3", "M4"];

const BADGE_INFO = {
  R0: { icon: "○", label: "R0 · Designed", tone: "neutral" },
  R1: { icon: "◐", label: "R1 · Geometry checked", tone: "info" },
  R2: { icon: "◑", label: "R2 · Slicer estimate", tone: "warn" },
  R3: { icon: "◕", label: "R3 · Printed", tone: "good" },
  R4: { icon: "●", label: "R4 · Tested", tone: "good" },
};

export function readinessBadge(level, levelName = "") {
  const info = BADGE_INFO[level];
  if (info) return { level, ...info };
  return {
    level: level || "R0",
    icon: "○",
    label: `${level || "R0"}${levelName ? ` · ${levelName}` : ""}`,
    tone: "neutral",
  };
}

export function containsPersonalContact(text) {
  if (!text) return false;
  return EMAIL_RE.test(text) || PHONE_RE.test(text);
}

function parsePositiveNumber(raw) {
  if (raw === null || raw === undefined || String(raw).trim() === "") return null;
  const num = Number(String(raw).trim());
  return Number.isFinite(num) && num > 0 ? num : NaN;
}

function parseClearance(raw) {
  if (raw === null || raw === undefined || String(raw).trim() === "") return null;
  const num = Number(String(raw).trim());
  return Number.isFinite(num) && num >= 0 && num <= 1.5 ? Math.round(num * 1000) / 1000 : NaN;
}

// Validate form fields and return { errors: { field: message }, record: object | null }.
export function buildMeasurementRecord(input) {
  const errors = {};
  const partId = String(input.part_id || "").trim();
  if (!partId) errors.part_id = "Select a part first.";

  const role = String(input.recorded_by_role || "").trim();
  if (!role) errors.recorded_by_role = "Enter a role such as owner or ieee-member (no personal names).";
  else if (containsPersonalContact(role)) errors.recorded_by_role = "Use roles only; remove email addresses or phone numbers.";

  const date = String(input.date || "").trim();
  if (!DATE_RE.test(date)) errors.date = "Enter a print date in YYYY-MM-DD format.";

  const printer = String(input.printer || "").trim();
  if (!printer) errors.printer = "Enter the printer model or lab station used.";
  else if (containsPersonalContact(printer)) errors.printer = "Remove email addresses or phone numbers from the printer field.";

  let material = String(input.material || "").trim();
  if (material === "Other") material = String(input.material_other || "").trim();
  if (!material) errors.material = "Choose or enter the filament material.";
  else if (containsPersonalContact(material)) errors.material = "Remove email addresses or phone numbers from the material field.";

  const grams = parsePositiveNumber(input.measured_grams);
  if (grams === null || Number.isNaN(grams)) errors.measured_grams = "Enter the weighed print mass in grams (greater than 0).";

  const minutes = parsePositiveNumber(input.measured_minutes);
  if (minutes === null || Number.isNaN(minutes)) errors.measured_minutes = "Enter the measured print duration in minutes (greater than 0).";

  const layerMm = parsePositiveNumber(input.layer_mm);
  if (layerMm !== null && Number.isNaN(layerMm)) errors.layer_mm = "Layer height must be a positive number in mm.";

  const walls = parsePositiveNumber(input.walls);
  if (walls !== null && (Number.isNaN(walls) || !Number.isInteger(walls))) errors.walls = "Walls must be a whole number.";

  const infillRaw = input.infill_pct;
  let infillPct = null;
  if (infillRaw !== null && infillRaw !== undefined && String(infillRaw).trim() !== "") {
    const val = Number(String(infillRaw).trim());
    if (!Number.isFinite(val) || val < 0 || val > 100) errors.infill_pct = "Infill must be between 0 and 100 percent.";
    else infillPct = Math.round(val);
  }

  const nozzleMm = parsePositiveNumber(input.nozzle_mm);
  if (nozzleMm !== null && Number.isNaN(nozzleMm)) errors.nozzle_mm = "Nozzle size must be a positive number in mm.";

  const testCompleted = Boolean(input.test_completed);
  let testPassed = null;
  let testDate = null;
  const testNotes = String(input.test_notes || "").trim();
  if (testCompleted) {
    if (input.test_passed !== "pass" && input.test_passed !== "fail") {
      errors.test_passed = "Select whether the print-card test passed or failed.";
    } else {
      testPassed = input.test_passed === "pass";
    }
    testDate = String(input.test_date || "").trim();
    if (!DATE_RE.test(testDate)) errors.test_date = "Enter the test date in YYYY-MM-DD format.";
    if (!testNotes) errors.test_notes = "Describe what happened during the print-card test.";
    else if (containsPersonalContact(testNotes)) errors.test_notes = "Remove email addresses or phone numbers from the test notes.";
  }

  let holeGaugeResults = null;
  if (partId === "fit_gauge") {
    holeGaugeResults = {};
    for (const screw of SCREWS) {
      const parsed = parseClearance(input.hole_gauge_results?.[screw]);
      if (Number.isNaN(parsed)) {
        errors[`hole_${screw}`] = `${screw} clearance must be between 0 and 1.5 mm (or leave blank).`;
      } else {
        holeGaugeResults[screw] = parsed;
      }
    }
  }

  const notes = String(input.notes || "").trim();
  if (containsPersonalContact(notes)) errors.notes = "Remove email addresses or phone numbers from the notes.";

  if (Object.keys(errors).length > 0) return { errors, record: null, projectedLevel: null };

  const overrides = input.parameter_overrides && typeof input.parameter_overrides === "object"
    ? Object.fromEntries(Object.entries(input.parameter_overrides).sort(([a], [b]) => a.localeCompare(b)))
    : {};

  const record = {
    disclaimer:
      "Owner-recorded print measurement generated locally in the browser (nothing uploaded). " +
      "Save as fabrication/measurements/" + partId + ".json and run `PYTHONPATH=src python3 -m follow_me.fabrication check`. " +
      "R5 (Released) cannot be set by this file or any tool.",
    hole_gauge_results: holeGaugeResults,
    notes,
    part_id: partId,
    printed: {
      date,
      infill_pct: infillPct,
      layer_mm: layerMm,
      material,
      measured_grams: Math.round(grams * 100) / 100,
      measured_minutes: Math.round(minutes * 10) / 10,
      nozzle_mm: nozzleMm,
      parameter_overrides: overrides,
      printer,
      walls,
    },
    recorded_by_role: role,
    schema: MEASUREMENT_SCHEMA,
    test: {
      completed: testCompleted,
      date: testCompleted ? testDate : null,
      notes: testCompleted ? testNotes : "",
      passed: testCompleted ? testPassed : null,
    },
  };

  const projectedLevel = testCompleted && testPassed ? "R4" : "R3";
  return { errors: {}, record, projectedLevel };
}

export function previewHoleSuggestions(holeResults) {
  if (!holeResults) return [];
  const out = [];
  const snap = (val, min, max, step, digits) => {
    const clamped = Math.min(max, Math.max(min, val));
    const snapped = min + Math.round((clamped - min) / step) * step;
    return Number(Math.min(max, Math.max(min, snapped)).toFixed(digits));
  };
  if (typeof holeResults.M4 === "number") {
    out.push({
      part_id: "thrust_stand",
      parameter: "bolt_d",
      suggested_mm: snap(4.0 + holeResults.M4, 3.0, 6.0, 0.1, 1),
      note: "M4 load-cell bolt clearance (suggestion only)",
    });
  }
  if (typeof holeResults.M3 === "number") {
    out.push({
      part_id: "thrust_stand",
      parameter: "motor_screw_d",
      suggested_mm: snap(3.0 + holeResults.M3, 2.0, 4.0, 0.1, 1),
      note: "M3 motor screw clearance (suggestion only)",
    });
  }
  const lidSrc = typeof holeResults.M3 === "number" ? holeResults.M3 : holeResults.M2;
  if (typeof lidSrc === "number") {
    out.push({
      part_id: "tag_enclosure",
      parameter: "fit",
      suggested_mm: snap(lidSrc, 0.1, 0.6, 0.05, 2),
      note: "Starting lid push-fit clearance (suggestion only)",
    });
  }
  return out;
}
