// Pure ES module barrel for validating, comparing, filtering, and exporting offline
// follow_me.blackbox JSON/CSV artifacts. Zero DOM access, zero external dependencies.

import { fixed, sanitizeDownloadStem } from "./common.js";
import {
  AUDIT_ESCALATION_KEYS,
  AUDIT_SCHEMA,
  AUDIT_TOTAL_KEYS,
  CMD_KEYS,
  DIFF_ROOT_KEYS,
  DIFF_ROOT_SET,
  DIFF_SCHEMA,
  ESCALATION_REASONS,
  FILTERED_DECISIONS_EXPORT_SCHEMA,
  FORBIDDEN_KEYS,
  GATE_SCHEMA,
  INSPECT_SCHEMA,
  MAX_AUDIT_FILE_BYTES,
  MAX_JSON_DEPTH,
  POLICY_GATE_EXPORT_SCHEMA,
  auditFileSelection,
  checkTreeSafety,
  classifyAuditPayload,
  escapeSegment,
  isPlainObject,
  parseStrictAuditText,
  scanStrictJson,
  validateAudit,
  validateAuditDecision,
  validateAuditHeader,
  validateDiff,
  validateGate,
  validateGateCase,
  validateInspect,
} from "./audit-schema.js";

export {
  AUDIT_SCHEMA,
  DIFF_SCHEMA,
  ESCALATION_REASONS,
  FILTERED_DECISIONS_EXPORT_SCHEMA,
  FORBIDDEN_KEYS,
  GATE_SCHEMA,
  INSPECT_SCHEMA,
  MAX_AUDIT_FILE_BYTES,
  MAX_JSON_DEPTH,
  POLICY_GATE_EXPORT_SCHEMA,
  auditFileSelection,
  classifyAuditPayload,
  parseStrictAuditText,
  scanStrictJson,
  validateAudit,
  validateAuditDecision,
  validateDiff,
  validateGate,
  validateGateCase,
  validateInspect,
};

const MAX_CLIENT_DIVERGENCES = 50;
const FORMULA_INJECTION_PREFIX = /^(?:[\t\r\n]|[\s\x00-\x1f]*[=+\-@])/;
const UTF8_ENCODER = new TextEncoder();

function decisionSnap(d) {
  return {
    seq: d.seq,
    timestamp_s: d.timestamp_s,
    clamped: d.clamped,
    kill_latched: d.kill_latched,
    reasons: [...d.reasons],
    safe_command: { yaw: d.safe_command.yaw, forward: d.safe_command.forward, climb: d.safe_command.climb },
  };
}

function cmdsClose(a, b, tol) {
  for (const axis of CMD_KEYS) {
    const va = a[axis];
    const vb = b[axis];
    if (va === null && vb === null) continue;
    if (va === null || vb === null) return false;
    if (Math.abs(va - vb) > tol) return false;
  }
  return true;
}

export function compareAuditSummaries(beforeObj, afterObj, floatTol = 1e-6) {
  if (typeof floatTol !== "number" || !Number.isFinite(floatTol) || floatTol < 0) {
    throw new Error("floatTol must be a finite non-negative number.");
  }
  const cA = classifyAuditPayload(beforeObj);
  const cB = classifyAuditPayload(afterObj);
  if (cA.kind !== "audit" || cB.kind !== "audit") {
    throw new Error("Two-file comparison requires two follow-me-safety-audit/1 files.");
  }
  const a = cA.data;
  const b = cB.data;

  const rdc = a.record_decisions === b.record_decisions
    ? null
    : { before: a.record_decisions, after: b.record_decisions };

  const totalsDelta = Object.create(null);
  let totalsMatch = true;
  for (const key of AUDIT_TOTAL_KEYS) {
    const delta = b[key] - a[key];
    totalsDelta[key] = { before: a[key], after: b[key], delta };
    if (delta !== 0) totalsMatch = false;
  }

  const allReasons = Array.from(new Set([...Object.keys(a.reason_counts), ...Object.keys(b.reason_counts)])).sort();
  const reasonDeltas = Object.create(null);
  const addedReasons = [];
  const removedReasons = [];
  let reasonsMatch = true;
  for (const r of allReasons) {
    const ca = a.reason_counts[r] || 0;
    const cb = b.reason_counts[r] || 0;
    const delta = cb - ca;
    reasonDeltas[r] = { before: ca, after: cb, delta };
    if (delta !== 0) reasonsMatch = false;
    if (ca === 0 && cb > 0) addedReasons.push(r);
    else if (ca > 0 && cb === 0) removedReasons.push(r);
  }

  const escChanges = Object.create(null);
  let escMatch = true;
  for (const key of AUDIT_ESCALATION_KEYS) {
    if (a.escalation[key] !== b.escalation[key]) {
      escChanges[key] = { before: a.escalation[key], after: b.escalation[key] };
      escMatch = false;
    }
  }

  const hasA = Array.isArray(a.decisions);
  const hasB = Array.isArray(b.decisions);
  let dc;
  if (hasA && hasB) {
    const beforeCount = a.decisions.length;
    const afterCount = b.decisions.length;
    const compared = Math.min(beforeCount, afterCount);
    let matching = 0;
    let divergent = 0;
    const divergences = [];
    let truncated = false;
    for (let i = 0; i < compared; i += 1) {
      const da = a.decisions[i];
      const db = b.decisions[i];
      const fields = [];
      if (da.seq !== db.seq) fields.push("seq");
      if (da.clamped !== db.clamped) fields.push("clamped");
      if (da.kill_latched !== db.kill_latched) fields.push("kill_latched");
      if (da.reasons.length !== db.reasons.length || da.reasons.some((r, idx) => r !== db.reasons[idx])) {
        fields.push("reasons");
      }
      if (!cmdsClose(da.safe_command, db.safe_command, floatTol)) fields.push("safe_command");
      if (fields.length) {
        divergent += 1;
        if (divergences.length < MAX_CLIENT_DIVERGENCES) {
          divergences.push({
            index: i,
            kind: "mismatch",
            fields: fields.sort(),
            before: decisionSnap(da),
            after: decisionSnap(db),
          });
        } else {
          truncated = true;
        }
      } else {
        matching += 1;
      }
    }
    const maxLen = Math.max(beforeCount, afterCount);
    for (let i = compared; i < maxLen; i += 1) {
      divergent += 1;
      if (divergences.length < MAX_CLIENT_DIVERGENCES) {
        divergences.push({
          index: i,
          kind: "length_mismatch",
          fields: ["decision_count"],
          before: i < beforeCount ? decisionSnap(a.decisions[i]) : null,
          after: i < afterCount ? decisionSnap(b.decisions[i]) : null,
        });
      } else {
        truncated = true;
      }
    }
    dc = {
      status: "both_present",
      before_count: beforeCount,
      after_count: afterCount,
      compared_steps: compared,
      matching_steps: matching,
      divergent_steps: divergent,
      first_divergence: divergences[0] || null,
      divergences,
      divergences_truncated: truncated,
    };
  } else if (!hasA && !hasB) {
    dc = {
      status: "neither_present",
      before_count: null,
      after_count: null,
      compared_steps: 0,
      matching_steps: 0,
      divergent_steps: 0,
      first_divergence: null,
      divergences: [],
      divergences_truncated: false,
    };
  } else {
    dc = {
      status: "presence_mismatch",
      before_count: hasA ? a.decisions.length : null,
      after_count: hasB ? b.decisions.length : null,
      compared_steps: 0,
      matching_steps: 0,
      divergent_steps: 0,
      first_divergence: null,
      divergences: [],
      divergences_truncated: false,
    };
  }

  const identical = rdc === null && totalsMatch && reasonsMatch && escMatch &&
    dc.status !== "presence_mismatch" && dc.divergent_steps === 0 && dc.before_count === dc.after_count;

  return {
    schema: DIFF_SCHEMA,
    synthetic: Boolean(a.synthetic || b.synthetic),
    flight_ready: false,
    float_tol: floatTol,
    identical,
    record_decisions_change: rdc,
    totals_delta: totalsDelta,
    reason_count_deltas: reasonDeltas,
    added_reasons: addedReasons,
    removed_reasons: removedReasons,
    escalation_changes: escChanges,
    decision_comparison: dc,
    client_side_compare: true,
  };
}

function sanitizeCliFilename(raw, fallback) {
  const leaf = String(raw ?? "").replace(/[\x00-\x1f\x7f]/g, "").split(/[/\\]/).filter(Boolean).pop() || "";
  const cleaned = leaf.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/\.{2,}/g, ".").replace(/^[^A-Za-z0-9]+/, "").slice(0, 80);
  if (!cleaned || cleaned === "." || cleaned === "..") return fallback;
  return cleaned;
}

export function formatBlackboxDiffCommand(nameA = "audit_a.json", nameB = "audit_b.json") {
  const safeA = sanitizeCliFilename(nameA, "audit_a.json");
  const safeB = sanitizeCliFilename(nameB, "audit_b.json");
  return `PYTHONPATH=src python3 -m follow_me.blackbox diff ${safeA} ${safeB} --fail-on-diff --json`;
}

function sanitizeDiffStem(raw) {
  return sanitizeDownloadStem(raw, {
    coerceString: false,
    filterEmptySegments: false,
    extPattern: /(?:\.diff\.json|\.json)+$/i,
    maxLength: 36,
    reservedPrefix: "",
  });
}

export function auditDiffDownloadName(nameA, nameB) {
  const stemA = sanitizeDiffStem(nameA);
  const stemB = sanitizeDiffStem(nameB);
  if (!stemA || !stemB) return "audit-compare.diff.json";
  return `${stemA}-vs-${stemB}.diff.json`;
}

function sanitizeTriageStem(raw, fallback) {
  const stem = sanitizeDownloadStem(raw, {
    coerceString: false,
    filterEmptySegments: true,
    extPattern: /(?:\.filtered-decisions\.json|\.filtered-decisions\.csv|\.policy-gate\.json|\.policy-gate\.csv|\.json|\.csv)+$/i,
    maxLength: 48,
    reservedPrefix: "export-",
  });
  return stem || fallback;
}

export function auditFilteredDownloadName(sourceName, ext = "json") {
  if (ext !== "json" && ext !== "csv") {
    throw new Error('Export extension must be "json" or "csv".');
  }
  return `${sanitizeTriageStem(sourceName, "safety-audit")}.filtered-decisions.${ext}`;
}

export function policyGateDownloadName(sourceName, ext = "json") {
  if (ext !== "json" && ext !== "csv") {
    throw new Error('Export extension must be "json" or "csv".');
  }
  return `${sanitizeTriageStem(sourceName, "policy-suite")}.policy-gate.${ext}`;
}

export function filterAuditDecisions(decisions, { filter = "all", reason = "" } = {}) {
  if (!Array.isArray(decisions)) return [];
  return decisions.filter((d) => {
    if (!d || typeof d !== "object") return false;
    if (filter === "clamped" && !d.clamped) return false;
    if (filter === "passed" && d.clamped) return false;
    if (filter === "escalated") {
      const isEscalated = Boolean(
        d.escalated ||
        d.kill_latched ||
        (Array.isArray(d.reasons) && d.reasons.some((r) => ESCALATION_REASONS.has(r))),
      );
      if (!isEscalated) return false;
    }
    if (reason && (!Array.isArray(d.reasons) || !d.reasons.includes(reason))) return false;
    return true;
  });
}

export function filterPolicyGateCases(cases, { status = "all", query = "" } = {}) {
  if (!Array.isArray(cases)) return [];
  const needle = String(query ?? "").trim().toLowerCase();
  return cases.filter((c) => {
    if (!c || typeof c !== "object") return false;
    if (status === "passed" && !c.passed) return false;
    if (status === "failed" && c.passed) return false;
    if (!needle) return true;
    if (typeof c.id === "string" && c.id.toLowerCase().includes(needle)) return true;
    if (isPlainObject(c.reason_counts) && Object.keys(c.reason_counts).some((r) => r.toLowerCase().includes(needle))) {
      return true;
    }
    if (Array.isArray(c.failures) && c.failures.some((f) => typeof f === "string" && f.toLowerCase().includes(needle))) {
      return true;
    }
    return false;
  });
}

function parameterSearchFields(name, value) {
  return {
    nameLower: name.toLowerCase(),
    valLower: value === null || value === undefined ? "" : String(value).toLowerCase(),
    fmtVal: typeof value === "number" && Number.isFinite(value) ? fixed(value, 3) : "",
  };
}

function matchesParameterNeedle(fields, needle) {
  return (
    fields.nameLower.includes(needle) ||
    fields.valLower.includes(needle) ||
    fields.fmtVal.includes(needle)
  );
}

export function createInspectParameterFilter(parameters) {
  if (!isPlainObject(parameters)) {
    return { all: [], filter: () => [] };
  }
  const all = [];
  const indexed = [];
  for (const name of Object.keys(parameters).sort()) {
    const p = parameters[name];
    if (!isPlainObject(p)) continue;
    const entry = {
      name,
      value: p.value,
      type: p.type,
      index: p.index,
      count: p.count,
    };
    all.push(entry);
    indexed.push({ entry, fields: parameterSearchFields(name, p.value) });
  }
  return {
    all,
    filter(query = "") {
      const needle = String(query ?? "").trim().toLowerCase();
      if (!needle) return all;
      const out = [];
      for (const row of indexed) {
        if (matchesParameterNeedle(row.fields, needle)) out.push(row.entry);
      }
      return out;
    },
  };
}

export function filterInspectParameters(parameters, query = "") {
  if (!isPlainObject(parameters)) return [];
  const needle = String(query ?? "").trim().toLowerCase();
  const out = [];
  for (const name of Object.keys(parameters).sort()) {
    const p = parameters[name];
    if (!isPlainObject(p)) continue;
    if (needle && !matchesParameterNeedle(parameterSearchFields(name, p.value), needle)) {
      continue;
    }
    out.push({
      name,
      value: p.value,
      type: p.type,
      index: p.index,
      count: p.count,
    });
  }
  return out;
}

export function filterInspectStatustexts(statustexts, options = {}) {
  if (!Array.isArray(statustexts)) return [];
  const opts = isPlainObject(options) ? options : {};
  const maxSeverity = Object.hasOwn(opts, "maxSeverity") ? opts.maxSeverity : null;
  const query = Object.hasOwn(opts, "query") ? opts.query : "";
  let sevCap = null;
  if (maxSeverity !== null && maxSeverity !== undefined && maxSeverity !== "") {
    if (typeof maxSeverity !== "number" || !Number.isFinite(maxSeverity)) {
      return [];
    }
    sevCap = maxSeverity;
  }
  const needle = String(query ?? "").trim().toLowerCase();
  return statustexts.filter((s) => {
    if (!isPlainObject(s)) return false;
    if (sevCap !== null && (typeof s.severity !== "number" || !Number.isFinite(s.severity) || s.severity > sevCap)) {
      return false;
    }
    if (!needle) return true;
    return String(s.text ?? "").toLowerCase().includes(needle);
  });
}

function classifyReasonDelta(reason, row, addedSet, removedSet) {
  return addedSet.has(reason)
    ? "Added"
    : removedSet.has(reason)
      ? "Removed"
      : row.delta !== 0
        ? "Changed"
        : "Unchanged";
}

function matchesReasonDelta(reasonLower, changeLower, change, changedOnly, needle) {
  if (changedOnly && change === "Unchanged") return false;
  if (needle && !reasonLower.includes(needle) && !changeLower.includes(needle)) {
    return false;
  }
  return true;
}

export function createReasonDeltaFilter(deltas, added = [], removed = []) {
  if (!isPlainObject(deltas)) {
    return { all: [], filter: () => [] };
  }
  const addedSet = new Set(Array.isArray(added) ? added : []);
  const removedSet = new Set(Array.isArray(removed) ? removed : []);
  const all = [];
  const indexed = [];
  for (const reason of Object.keys(deltas).sort()) {
    const row = deltas[reason];
    if (!isPlainObject(row)) continue;
    const change = classifyReasonDelta(reason, row, addedSet, removedSet);
    const entry = {
      reason,
      before: row.before,
      after: row.after,
      delta: row.delta,
      change,
    };
    all.push(entry);
    indexed.push({
      entry,
      reasonLower: reason.toLowerCase(),
      changeLower: change.toLowerCase(),
    });
  }
  return {
    all,
    filter(options = {}) {
      const opts = isPlainObject(options) ? options : {};
      const changedOnly = Boolean(opts.changedOnly);
      const needle = String((Object.hasOwn(opts, "query") ? opts.query : "") ?? "").trim().toLowerCase();
      if (!changedOnly && !needle) return all;
      const out = [];
      for (const item of indexed) {
        if (matchesReasonDelta(item.reasonLower, item.changeLower, item.entry.change, changedOnly, needle)) {
          out.push(item.entry);
        }
      }
      return out;
    },
  };
}

export function filterReasonCountDeltas(deltas, added = [], removed = [], options = {}) {
  if (!isPlainObject(deltas)) return [];
  const opts = isPlainObject(options) ? options : {};
  const changedOnly = Boolean(opts.changedOnly);
  const needle = String((Object.hasOwn(opts, "query") ? opts.query : "") ?? "").trim().toLowerCase();
  const addedSet = new Set(Array.isArray(added) ? added : []);
  const removedSet = new Set(Array.isArray(removed) ? removed : []);
  const out = [];
  for (const reason of Object.keys(deltas).sort()) {
    const row = deltas[reason];
    if (!isPlainObject(row)) continue;
    const change = classifyReasonDelta(reason, row, addedSet, removedSet);
    if (!matchesReasonDelta(reason.toLowerCase(), change.toLowerCase(), change, changedOnly, needle)) {
      continue;
    }
    out.push({
      reason,
      before: row.before,
      after: row.after,
      delta: row.delta,
      change,
    });
  }
  return out;
}

export function filterDecisionDivergences(divergences, options = {}) {
  if (!Array.isArray(divergences)) return [];
  const opts = isPlainObject(options) ? options : {};
  const field = Object.hasOwn(opts, "field") ? opts.field : "";
  if (field !== "" && field !== null && field !== undefined && typeof field !== "string") {
    return [];
  }
  const fieldFilter = typeof field === "string" ? field : "";
  const needle = String((Object.hasOwn(opts, "query") ? opts.query : "") ?? "").trim().toLowerCase();
  return divergences.filter((item) => {
    if (!isPlainObject(item)) return false;
    if (fieldFilter && (!Array.isArray(item.fields) || !item.fields.includes(fieldFilter))) {
      return false;
    }
    if (!needle) return true;
    const indexStr = item.index === null || item.index === undefined ? "" : String(item.index);
    if (indexStr.toLowerCase().includes(needle)) return true;
    if (String(item.kind ?? "").toLowerCase().includes(needle)) return true;
    const fieldsStr = Array.isArray(item.fields) ? item.fields.join(" ") : "";
    if (fieldsStr.toLowerCase().includes(needle)) return true;
    for (const side of [item.before, item.after]) {
      if (!isPlainObject(side)) continue;
      if (side.seq !== null && side.seq !== undefined && String(side.seq).toLowerCase().includes(needle)) {
        return true;
      }
      if (Array.isArray(side.reasons) && side.reasons.some((r) => typeof r === "string" && r.toLowerCase().includes(needle))) {
        return true;
      }
    }
    return false;
  });
}

export function fmtBoundNum(val, digits = 2, suffix = "") {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${fixed(val, digits)}${suffix}`;
}

function fmtBoundsPair(pair, digits = 2, suffix = "") {
  if (!isPlainObject(pair)) return "—";
  const minOk = typeof pair.min === "number" && Number.isFinite(pair.min);
  const maxOk = typeof pair.max === "number" && Number.isFinite(pair.max);
  if (!minOk && !maxOk) return "—";
  if (pair.min === pair.max) return fmtBoundNum(pair.min, digits, suffix);
  return `${fmtBoundNum(pair.min, digits)} .. ${fmtBoundNum(pair.max, digits, suffix)}`;
}

export function computeAltitudeScale(minAlt, maxAlt) {
  if (typeof minAlt !== "number" || typeof maxAlt !== "number" || !Number.isFinite(minAlt) || !Number.isFinite(maxAlt)) {
    return null;
  }
  const lo = Math.min(minAlt, maxAlt);
  const hi = Math.max(minAlt, maxAlt);
  const halfSpan = hi / 2 - lo / 2;
  if (!Number.isFinite(halfSpan)) return null;
  const rawSpan = halfSpan * 2;
  if (!Number.isFinite(rawSpan)) return null;
  const baseSpan = Math.max(2, rawSpan);
  const spanAlt = baseSpan + baseSpan * 0.12;
  if (!Number.isFinite(spanAlt) || spanAlt <= 0) return null;
  const ticks = [0, 1, 2].map((i) => lo + (spanAlt / 2) * i);
  if (!ticks.every(Number.isFinite)) return null;
  return { baseAlt: lo, spanAlt, ticks };
}

export function formatTelemetryBoundsSummary(bounds) {
  if (!isPlainObject(bounds)) return [];
  const tb = bounds;
  const entries = [
    { label: "Altitude (local)", value: fmtBoundsPair(tb.altitude_m, 2, " m") },
    { label: "Groundspeed", value: fmtBoundsPair(tb.groundspeed_mps, 2, " m/s") },
    { label: "Airspeed", value: fmtBoundsPair(tb.airspeed_mps, 2, " m/s") },
    { label: "Battery voltage", value: fmtBoundsPair(tb.battery_voltage_v, 2, " V") },
    { label: "Battery remaining", value: fmtBoundsPair(tb.battery_remaining_pct, 0, "%") },
    { label: "Board rail Vcc", value: fmtBoundsPair(tb.board_voltage_v, 2, " V") },
    { label: "Max vibration", value: fmtBoundNum(tb.max_vibration_mps2, 2, " m/s²") },
    { label: "Max tilt", value: fmtBoundNum(tb.max_tilt_deg, 1, "°") },
    { label: "Max EKF variance", value: fmtBoundNum(tb.max_ekf_variance, 3) },
    { label: "EKF unhealthy samples", value: tb.ekf_unhealthy_samples == null ? "—" : String(tb.ekf_unhealthy_samples) },
    { label: "Fence breach samples", value: tb.fence_breach_samples == null ? "—" : String(tb.fence_breach_samples) },
    { label: "Max servo raw PWM", value: tb.max_servo_raw_us == null ? "—" : `${tb.max_servo_raw_us} µs` },
    { label: "Nav max xtrack error", value: fmtBoundNum(tb.nav_max_xtrack_error_m, 2, " m") },
    { label: "Min GPS sats", value: tb.min_gps_satellites == null ? "—" : String(tb.min_gps_satellites) },
    {
      label: "Max GPS HDOP / h_acc",
      value: `${fmtBoundNum(tb.max_gps_hdop, 2)} / ${fmtBoundNum(tb.max_gps_h_acc_m, 2, " m")}`,
    },
    {
      label: "Boot-clock rollback",
      value: tb.system_time_max_rollback_ms == null
        ? "—"
        : `${tb.system_time_max_rollback_ms} ms (n=${tb.system_time_rollback_count ?? 0})`,
    },
  ];
  if (Object.hasOwn(tb, "imu_max_accel_g")) {
    entries.push({ label: "IMU max accel", value: fmtBoundNum(tb.imu_max_accel_g, 2, " g") });
  }
  if (Object.hasOwn(tb, "baro_pressure_hpa")) {
    entries.push({ label: "Baro pressure", value: fmtBoundsPair(tb.baro_pressure_hpa, 1, " hPa") });
  }
  if (Object.hasOwn(tb, "ahrs_max_error_rp")) {
    entries.push({ label: "AHRS max error_rp", value: fmtBoundNum(tb.ahrs_max_error_rp, 3) });
  }
  if (Object.hasOwn(tb, "attitude_target_max_thrust")) {
    entries.push({ label: "Attitude target thrust", value: fmtBoundNum(tb.attitude_target_max_thrust, 2) });
  }
  if (Object.hasOwn(tb, "max_attitude_tracking_error_deg")) {
    entries.push({ label: "Max attitude tracking err", value: fmtBoundNum(tb.max_attitude_tracking_error_deg, 1, "°") });
  }
  if (tb.max_imu_disagreement_g !== null && tb.max_imu_disagreement_g !== undefined) {
    entries.push({ label: "Max IMU1/2 disagreement", value: fmtBoundNum(tb.max_imu_disagreement_g, 3, " g") });
  }
  if (tb.max_baro_discrepancy_hpa !== null && tb.max_baro_discrepancy_hpa !== undefined) {
    entries.push({ label: "Max Baro1/2 discrepancy", value: fmtBoundNum(tb.max_baro_discrepancy_hpa, 2, " hPa") });
  }
  if (tb.max_esc_rpm !== null && tb.max_esc_rpm !== undefined) {
    entries.push({ label: "Max ESC RPM", value: `${tb.max_esc_rpm} RPM` });
  }
  if (tb.max_esc_rpm_imbalance_pct !== null && tb.max_esc_rpm_imbalance_pct !== undefined) {
    entries.push({ label: "Max ESC RPM imbalance", value: fmtBoundNum(tb.max_esc_rpm_imbalance_pct, 1, "%") });
  }
  if (tb.max_esc_temp_c !== null && tb.max_esc_temp_c !== undefined) {
    entries.push({ label: "Max ESC temp", value: `${tb.max_esc_temp_c} °C` });
  }
  if (Object.hasOwn(tb, "rc_max_stick_deflection_us")) {
    entries.push({
      label: "RC max stick deflection",
      value: tb.rc_max_stick_deflection_us == null ? "—" : `${tb.rc_max_stick_deflection_us} µs`,
    });
  }
  if (Object.hasOwn(tb, "sys_status_unhealthy_samples")) {
    entries.push({
      label: "SYS_STATUS unhealthy",
      value: tb.sys_status_unhealthy_samples == null ? "—" : String(tb.sys_status_unhealthy_samples),
    });
  }
  return entries;
}

export function tallyRetainedReasons(decisions) {
  const counts = Object.create(null);
  if (!Array.isArray(decisions)) return counts;
  for (const d of decisions) {
    if (!d || !Array.isArray(d.reasons)) continue;
    for (const r of d.reasons) {
      if (typeof r !== "string" || !r) continue;
      counts[r] = (counts[r] || 0) + 1;
    }
  }
  return counts;
}

export function serializeAuditDiffForExport(diffData) {
  if (!isPlainObject(diffData)) {
    throw new Error("Cannot export diff: expected a plain diff object.");
  }
  checkTreeSafety(diffData, "diff");
  for (const key of Object.keys(diffData)) {
    if (!DIFF_ROOT_SET.has(key) && key !== "client_side_compare") {
      throw new Error(`Cannot export diff: unexpected key "${escapeSegment(key)}".`);
    }
  }
  if (Object.hasOwn(diffData, "client_side_compare") && typeof diffData.client_side_compare !== "boolean") {
    throw new Error("Cannot export diff: client_side_compare must be a boolean.");
  }
  const clean = {};
  for (const key of DIFF_ROOT_KEYS) {
    if (!Object.hasOwn(diffData, key)) {
      throw new Error(`Cannot export diff: missing required key "${key}".`);
    }
    clean[key] = diffData[key];
  }
  const validated = classifyAuditPayload(clean);
  if (validated.kind !== "diff") {
    throw new Error(`Cannot export diff: expected ${DIFF_SCHEMA}, got "${validated.schema}".`);
  }
  const exportObj = {};
  for (const key of DIFF_ROOT_KEYS) {
    exportObj[key] = validated.data[key];
  }
  const text = `${JSON.stringify(exportObj, null, 2)}\n`;
  const reparsed = parseStrictAuditText(text);
  const rechecked = classifyAuditPayload(reparsed);
  if (rechecked.kind !== "diff") {
    throw new Error("Cannot export diff: serialized output failed round-trip validation.");
  }
  return text;
}

// ---- Offline filtered triage export helpers (JSON & formula-safe RFC 4180 CSV) ----

export function neutralizeCsvFormula(text) {
  if (text === null || text === undefined) return "";
  let s;
  if (typeof text === "string") {
    s = text;
  } else if (typeof text === "number") {
    if (!Number.isFinite(text)) {
      throw new Error("Cannot export CSV: cell value must be a finite number.");
    }
    s = String(Object.is(text, -0) ? 0 : text);
  } else if (typeof text === "boolean") {
    s = text ? "true" : "false";
  } else {
    throw new Error("Cannot export CSV: cell value must be a string, finite number, boolean, or nullish.");
  }
  return FORMULA_INJECTION_PREFIX.test(s) ? `'${s}` : s;
}

function csvQuote(str) {
  return /[",;\t\r\n]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
}

function csvTextCell(value) {
  return csvQuote(neutralizeCsvFormula(value));
}

function csvOptionalNumberCell(value, label) {
  if (value === null || value === undefined) return "";
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`Cannot export CSV: ${label} must be a finite number or null.`);
  }
  return String(Object.is(value, -0) ? 0 : value);
}

function csvBoolCell(value, label) {
  if (typeof value !== "boolean") {
    throw new Error(`Cannot export CSV: ${label} must be a boolean.`);
  }
  return value ? "true" : "false";
}

function decisionStatusTag(dec) {
  if (dec.kill_latched) return "kill_latched";
  if (dec.reasons.some((r) => ESCALATION_REASONS.has(r))) return "escalated";
  if (dec.clamped) return "clamped";
  return "passed";
}

function serializeBoundedExportJson(exportObj, label) {
  checkTreeSafety(exportObj, label);
  let text = `${JSON.stringify(exportObj, null, 2)}\n`;
  if (UTF8_ENCODER.encode(text).byteLength > MAX_AUDIT_FILE_BYTES) {
    text = `${JSON.stringify(exportObj)}\n`;
    if (UTF8_ENCODER.encode(text).byteLength > MAX_AUDIT_FILE_BYTES) {
      throw new Error(`Cannot export ${label}: serialized JSON exceeds the 16 MB export limit.`);
    }
  }
  return text;
}

export function serializeFilteredDecisionsJson(audit, filteredDecisions, filterMeta = {}) {
  if (!isPlainObject(audit)) {
    throw new Error("Cannot export filtered decisions: expected a safety audit object.");
  }
  const auditHeaderView = Object.create(null);
  for (const key of Object.keys(audit)) {
    if (key !== "decisions") auditHeaderView[key] = audit[key];
  }
  checkTreeSafety(auditHeaderView, "audit");
  const header = validateAuditHeader(audit);
  if (!Array.isArray(filteredDecisions)) {
    throw new Error("Cannot export filtered decisions: filteredDecisions must be an array.");
  }
  if (filterMeta !== null && filterMeta !== undefined && !isPlainObject(filterMeta)) {
    throw new Error("Cannot export filtered decisions: filterMeta must be a plain object.");
  }
  if (isPlainObject(filterMeta)) {
    checkTreeSafety(filterMeta, "filterMeta");
  }
  const cleanDecisions = filteredDecisions.map((d, idx) => {
    checkTreeSafety(d, `filteredDecisions[${idx}]`);
    return validateAuditDecision(d, idx, {
      allowEscalated: true,
      stripEscalated: true,
      clone: true,
      labelPrefix: "filteredDecisions",
    });
  });
  const sortedReasonCounts = Object.create(null);
  const rawCounts = tallyRetainedReasons(cleanDecisions);
  for (const key of Object.keys(rawCounts).sort()) {
    sortedReasonCounts[key] = rawCounts[key];
  }
  const statusFilter = typeof filterMeta?.filter === "string"
    ? filterMeta.filter
    : typeof filterMeta?.status === "string"
      ? filterMeta.status
      : "all";
  const exportObj = {
    schema: FILTERED_DECISIONS_EXPORT_SCHEMA,
    source_schema: AUDIT_SCHEMA,
    synthetic: header.synthetic,
    flight_ready: false,
    filter: {
      status: statusFilter,
      reason: typeof filterMeta?.reason === "string" ? filterMeta.reason : "",
    },
    source_totals: {
      total_decisions: header.total_decisions,
      retained_decisions: header.retained_decisions,
      dropped_decisions: header.dropped_decisions,
      clamped_decisions: header.clamped_decisions,
      passed_decisions: header.passed_decisions,
      kill_latched_decisions: header.kill_latched_decisions,
    },
    source_escalation: {
      kill_latched: header.escalation.kill_latched,
      kill_cause: header.escalation.kill_cause,
      rtl_requested: header.escalation.rtl_requested,
      land_requested: header.escalation.land_requested,
      escalation_attempts: header.escalation.escalation_attempts,
      escalation_confirmed: header.escalation.escalation_confirmed,
      escalation_exhausted: header.escalation.escalation_exhausted,
      escalation_last_ack_result: header.escalation.escalation_last_ack_result,
    },
    filtered_decisions_count: cleanDecisions.length,
    filtered_reason_counts: sortedReasonCounts,
    decisions: cleanDecisions,
  };
  return serializeBoundedExportJson(exportObj, "filtered_export");
}

const DECISIONS_CSV_HEADER = [
  "seq",
  "timestamp_s",
  "east_m",
  "north_m",
  "heading_deg",
  "altitude_m",
  "raw_yaw",
  "raw_forward",
  "raw_climb",
  "safe_yaw",
  "safe_forward",
  "safe_climb",
  "clamped",
  "kill_latched",
  "status",
  "reasons",
].join(",");

export function serializeFilteredDecisionsCsv(filteredDecisions) {
  if (!Array.isArray(filteredDecisions)) {
    throw new Error("Cannot export CSV: filteredDecisions must be an array.");
  }
  const rows = [DECISIONS_CSV_HEADER];
  for (let i = 0; i < filteredDecisions.length; i += 1) {
    const pfx = `filteredDecisions[${i}]`;
    const raw = filteredDecisions[i];
    checkTreeSafety(raw, pfx);
    const d = validateAuditDecision(raw, i, {
      allowEscalated: true,
      stripEscalated: true,
      clone: false,
      labelPrefix: "filteredDecisions",
    });
    const reasonsText = d.reasons.map((r) => neutralizeCsvFormula(r)).join("; ");
    rows.push(
      [
        csvOptionalNumberCell(d.seq, `${pfx}.seq`),
        csvOptionalNumberCell(d.timestamp_s, `${pfx}.timestamp_s`),
        csvOptionalNumberCell(d.pose_en_m.east_m, `${pfx}.pose_en_m.east_m`),
        csvOptionalNumberCell(d.pose_en_m.north_m, `${pfx}.pose_en_m.north_m`),
        csvOptionalNumberCell(d.pose_en_m.heading_deg, `${pfx}.pose_en_m.heading_deg`),
        csvOptionalNumberCell(d.altitude_m, `${pfx}.altitude_m`),
        csvOptionalNumberCell(d.raw_command.yaw, `${pfx}.raw_command.yaw`),
        csvOptionalNumberCell(d.raw_command.forward, `${pfx}.raw_command.forward`),
        csvOptionalNumberCell(d.raw_command.climb, `${pfx}.raw_command.climb`),
        csvOptionalNumberCell(d.safe_command.yaw, `${pfx}.safe_command.yaw`),
        csvOptionalNumberCell(d.safe_command.forward, `${pfx}.safe_command.forward`),
        csvOptionalNumberCell(d.safe_command.climb, `${pfx}.safe_command.climb`),
        csvBoolCell(d.clamped, `${pfx}.clamped`),
        csvBoolCell(d.kill_latched, `${pfx}.kill_latched`),
        csvTextCell(decisionStatusTag(d)),
        csvTextCell(reasonsText),
      ].join(","),
    );
  }
  return `${rows.join("\r\n")}\r\n`;
}

export function serializePolicyGateCasesJson(gate, filteredCases, filterMeta = {}) {
  if (!isPlainObject(gate)) {
    throw new Error("Cannot export policy gate cases: expected a policy gate object.");
  }
  const validated = classifyAuditPayload(gate);
  if (validated.kind !== "gate") {
    throw new Error(`Cannot export policy gate cases: expected ${GATE_SCHEMA}, got "${validated.schema}".`);
  }
  if (!Array.isArray(filteredCases)) {
    throw new Error("Cannot export policy gate cases: filteredCases must be an array.");
  }
  if (filterMeta !== null && filterMeta !== undefined && !isPlainObject(filterMeta)) {
    throw new Error("Cannot export policy gate cases: filterMeta must be a plain object.");
  }
  if (isPlainObject(filterMeta)) {
    checkTreeSafety(filterMeta, "filterMeta");
  }
  const cleanCases = filteredCases.map((c, idx) => {
    checkTreeSafety(c, `filteredCases[${idx}]`);
    return validateGateCase(c, idx, { clone: true, labelPrefix: "filteredCases" });
  });
  const exportObj = {
    schema: POLICY_GATE_EXPORT_SCHEMA,
    source_schema: GATE_SCHEMA,
    synthetic: validated.data.synthetic,
    flight_ready: false,
    filter: {
      status: typeof filterMeta?.status === "string" ? filterMeta.status : "all",
      query: typeof filterMeta?.query === "string" ? filterMeta.query : "",
    },
    source_totals: {
      passed: validated.data.passed,
      total_cases: validated.data.total_cases,
      passed_cases: validated.data.passed_cases,
      failed_cases: validated.data.failed_cases,
    },
    filtered_cases_count: cleanCases.length,
    cases: cleanCases,
  };
  return serializeBoundedExportJson(exportObj, "policy_gate_export");
}

const GATE_CASES_CSV_HEADER = [
  "id",
  "passed",
  "total_decisions",
  "passed_decisions",
  "clamped_decisions",
  "escalated_decisions",
  "framing_errors",
  "signature_errors",
  "unknown_msgid_count",
  "baseline_identical",
  "reason_counts",
  "failures",
].join(",");

export function serializePolicyGateCasesCsv(filteredCases) {
  if (!Array.isArray(filteredCases)) {
    throw new Error("Cannot export CSV: filteredCases must be an array.");
  }
  const rows = [GATE_CASES_CSV_HEADER];
  for (let i = 0; i < filteredCases.length; i += 1) {
    const pfx = `filteredCases[${i}]`;
    const raw = filteredCases[i];
    checkTreeSafety(raw, pfx);
    const c = validateGateCase(raw, i, { clone: false, labelPrefix: "filteredCases" });
    const reasonsText = Object.keys(c.reason_counts)
      .sort()
      .map((k) => `${neutralizeCsvFormula(k)}=${c.reason_counts[k]}`)
      .join("; ");
    const failuresText = c.failures.map((f) => neutralizeCsvFormula(f)).join("; ");
    const baselineStr = c.baseline_identical === null ? "" : c.baseline_identical ? "true" : "false";
    rows.push(
      [
        csvTextCell(c.id),
        csvBoolCell(c.passed, `${pfx}.passed`),
        csvOptionalNumberCell(c.total_decisions, `${pfx}.total_decisions`),
        csvOptionalNumberCell(c.passed_decisions, `${pfx}.passed_decisions`),
        csvOptionalNumberCell(c.clamped_decisions, `${pfx}.clamped_decisions`),
        csvOptionalNumberCell(c.escalated_decisions, `${pfx}.escalated_decisions`),
        csvOptionalNumberCell(c.framing_errors, `${pfx}.framing_errors`),
        csvOptionalNumberCell(c.signature_errors, `${pfx}.signature_errors`),
        csvOptionalNumberCell(c.unknown_msgid_count, `${pfx}.unknown_msgid_count`),
        baselineStr,
        csvTextCell(reasonsText),
        csvTextCell(failuresText),
      ].join(","),
    );
  }
  return `${rows.join("\r\n")}\r\n`;
}
