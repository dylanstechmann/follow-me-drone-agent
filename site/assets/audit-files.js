// Pure ES module for validating and comparing offline follow_me.blackbox JSON artifacts.
// Zero DOM access, zero external dependencies, strict no-geo / no-hardware-UID / no-Unix-epoch checks.

import { fixed, sanitizeDownloadStem } from "./common.js";

export const AUDIT_SCHEMA = "follow-me-safety-audit/1";
export const INSPECT_SCHEMA = "follow-me-mavlink-inspect/1";
export const DIFF_SCHEMA = "follow-me-safety-audit-diff/1";
export const GATE_SCHEMA = "follow-me-blackbox-gate/1";

export const MAX_AUDIT_FILE_BYTES = 16 * 1024 * 1024;
export const MAX_JSON_DEPTH = 256;

export const FORBIDDEN_KEYS = new Set([
  "lat",
  "lon",
  "latitude",
  "longitude",
  "lat_deg",
  "lon_deg",
  "uid",
  "uid2",
  "time_unix_usec",
]);

export const ESCALATION_REASONS = new Set([
  "mission_rtl_requested",
  "mission_land_requested",
  "gps_loss_land_requested",
  "ekf_unhealthy_land_requested",
]);

const AUDIT_BASE_KEYS = [
  "schema",
  "synthetic",
  "flight_ready",
  "record_decisions",
  "max_decision_log",
  "total_decisions",
  "retained_decisions",
  "dropped_decisions",
  "clamped_decisions",
  "passed_decisions",
  "kill_latched_decisions",
  "reason_counts",
  "escalation",
];
const AUDIT_BASE_SET = new Set(AUDIT_BASE_KEYS);
const AUDIT_TOTAL_KEYS = [
  "total_decisions",
  "retained_decisions",
  "dropped_decisions",
  "clamped_decisions",
  "passed_decisions",
  "kill_latched_decisions",
];
const AUDIT_ESCALATION_KEYS = [
  "kill_latched",
  "kill_cause",
  "rtl_requested",
  "land_requested",
  "escalation_attempts",
  "escalation_confirmed",
  "escalation_exhausted",
  "escalation_last_ack_result",
];
const AUDIT_ESCALATION_SET = new Set(AUDIT_ESCALATION_KEYS);
const AUDIT_DECISION_KEYS = [
  "seq",
  "timestamp_s",
  "pose_en_m",
  "altitude_m",
  "raw_command",
  "safe_command",
  "clamped",
  "kill_latched",
  "reasons",
];
const AUDIT_DECISION_SET = new Set(AUDIT_DECISION_KEYS);
const POSE_EN_KEYS = ["east_m", "north_m", "heading_deg"];
const CMD_KEYS = ["yaw", "forward", "climb"];
const DIFF_STATUS_SET = new Set(["both_present", "neither_present", "presence_mismatch"]);
const DIFF_KIND_SET = new Set(["mismatch", "length_mismatch"]);
const DIFF_ROOT_KEYS = [
  "schema",
  "synthetic",
  "flight_ready",
  "float_tol",
  "identical",
  "record_decisions_change",
  "totals_delta",
  "reason_count_deltas",
  "added_reasons",
  "removed_reasons",
  "escalation_changes",
  "decision_comparison",
];
const DIFF_ROOT_SET = new Set(DIFF_ROOT_KEYS);
const DIFF_DC_KEYS = [
  "status",
  "before_count",
  "after_count",
  "compared_steps",
  "matching_steps",
  "divergent_steps",
  "first_divergence",
  "divergences",
  "divergences_truncated",
];
const DIFF_DC_SET = new Set(DIFF_DC_KEYS);
const AUDIT_TOTAL_SET = new Set(AUDIT_TOTAL_KEYS);
const DELTA_ROW_SET = new Set(["before", "after", "delta"]);
const GATE_ROOT_KEYS = [
  "schema",
  "synthetic",
  "flight_ready",
  "passed",
  "total_cases",
  "passed_cases",
  "failed_cases",
  "cases",
];
const GATE_ROOT_SET = new Set(GATE_ROOT_KEYS);
const GATE_CASE_KEYS = [
  "id",
  "passed",
  "failures",
  "framing_errors",
  "signature_errors",
  "unknown_msgid_count",
  "total_decisions",
  "passed_decisions",
  "clamped_decisions",
  "escalated_decisions",
  "reason_counts",
  "baseline_identical",
];
const GATE_CASE_SET = new Set(GATE_CASE_KEYS);
const MAX_GATE_CASES = 32;
const TELEMETRY_BOUNDS_KEYS = [
  "altitude_m",
  "groundspeed_mps",
  "airspeed_mps",
  "battery_voltage_v",
  "battery_remaining_pct",
  "board_voltage_v",
  "max_vibration_mps2",
  "max_tilt_deg",
  "min_gps_satellites",
  "max_gps_hdop",
  "max_gps_h_acc_m",
  "max_ekf_variance",
  "ekf_unhealthy_samples",
  "fence_breach_samples",
  "max_servo_raw_us",
  "nav_max_xtrack_error_m",
  "system_time_max_rollback_ms",
  "system_time_rollback_count",
];
const MAX_CLIENT_DIVERGENCES = 50;

function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isNonNegInt(value) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isSafeInt(value) {
  return typeof value === "number" && Number.isSafeInteger(value);
}

function isFiniteOrNull(value) {
  return value === null || (typeof value === "number" && Number.isFinite(value));
}

function escapeSegment(seg) {
  let out = "";
  const text = String(seg);
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) {
      out += `\\x${code.toString(16).padStart(2, "0")}`;
    } else {
      out += text[i];
    }
  }
  return out;
}

function formatPath(node) {
  const parts = [];
  let cur = node;
  while (cur !== null) {
    const seg = escapeSegment(cur.seg);
    if (cur.sep === "[") parts.push(`[${seg}]`);
    else if (cur.sep) parts.push(`${cur.sep}${seg}`);
    else parts.push(seg);
    cur = cur.parent;
  }
  parts.reverse();
  return parts.join("");
}

function checkTreeSafety(root, rootLabel = "root") {
  if (!isPlainObject(root)) {
    throw new Error(`${rootLabel} must be a JSON object.`);
  }
  const stack = [{ value: root, node: { parent: null, sep: "", seg: rootLabel }, depth: 0 }];
  while (stack.length > 0) {
    const { value, node, depth } = stack.pop();
    if (depth > MAX_JSON_DEPTH) {
      throw new Error(`JSON nesting depth exceeds limit (${MAX_JSON_DEPTH}).`);
    }
    if (Array.isArray(value)) {
      const childDepth = depth + 1;
      for (let i = value.length - 1; i >= 0; i -= 1) {
        const item = value[i];
        if (childDepth > MAX_JSON_DEPTH) {
          throw new Error(`JSON nesting depth exceeds limit (${MAX_JSON_DEPTH}).`);
        }
        if (typeof item === "number" && !Number.isFinite(item)) {
          throw new Error(`Non-finite number at ${formatPath({ parent: node, sep: "[", seg: i })}.`);
        }
        if (item !== null && typeof item === "object") {
          stack.push({ value: item, node: { parent: node, sep: "[", seg: i }, depth: childDepth });
        }
      }
    } else if (isPlainObject(value)) {
      const childDepth = depth + 1;
      const keys = Object.keys(value);
      for (let i = keys.length - 1; i >= 0; i -= 1) {
        const key = keys[i];
        if (FORBIDDEN_KEYS.has(key.toLowerCase())) {
          const path = formatPath({ parent: node, sep: ".", seg: key });
          throw new Error(`Forbidden geographic/privacy key "${escapeSegment(key)}" rejected at ${path}.`);
        }
        if (childDepth > MAX_JSON_DEPTH) {
          throw new Error(`JSON nesting depth exceeds limit (${MAX_JSON_DEPTH}).`);
        }
        const child = value[key];
        if (typeof child === "number" && !Number.isFinite(child)) {
          throw new Error(`Non-finite number at ${formatPath({ parent: node, sep: ".", seg: key })}.`);
        }
        if (child !== null && typeof child === "object") {
          stack.push({ value: child, node: { parent: node, sep: ".", seg: key }, depth: childDepth });
        }
      }
    }
  }
}

export function auditFileSelection(files) {
  const list = Array.from(files || []);
  if (!list.length) return null;
  if (list.length > 2) {
    throw new Error("Open one or two JSON audit files at a time.");
  }
  for (const file of list) {
    const name = String(file?.name || "");
    if (!/\.json$/i.test(name)) {
      throw new Error(`${name || "Selected file"} must be a .json audit file.`);
    }
    if (typeof file?.size === "number" && file.size > MAX_AUDIT_FILE_BYTES) {
      throw new Error(`${name} exceeds the 16 MB local audit file limit.`);
    }
  }
  return { count: list.length, mode: list.length === 2 ? "compare" : "single" };
}

function isHexDigit(code) {
  return (code >= 0x30 && code <= 0x39) || (code >= 0x41 && code <= 0x46) || (code >= 0x61 && code <= 0x66);
}

function skipWs(text, pos) {
  let i = pos;
  const n = text.length;
  while (i < n) {
    const c = text.charCodeAt(i);
    if (c === 0x20 || c === 0x09 || c === 0x0a || c === 0x0d) i += 1;
    else break;
  }
  return i;
}

function readJsonString(text, pos) {
  const n = text.length;
  if (pos >= n || text.charCodeAt(pos) !== 0x22) {
    throw new Error("Invalid JSON: expected string.");
  }
  let i = pos + 1;
  let out = "";
  let chunkStart = i;
  while (i < n) {
    const c = text.charCodeAt(i);
    if (c === 0x22) {
      if (i > chunkStart) out += text.slice(chunkStart, i);
      return { value: out, next: i + 1 };
    }
    if (c < 0x20) {
      throw new Error("Invalid JSON: unescaped control character in string.");
    }
    if (c === 0x5c) {
      if (i > chunkStart) out += text.slice(chunkStart, i);
      i += 1;
      if (i >= n) throw new Error("Invalid JSON: unterminated escape sequence.");
      const esc = text.charCodeAt(i);
      if (esc === 0x22) out += '"';
      else if (esc === 0x5c) out += "\\";
      else if (esc === 0x2f) out += "/";
      else if (esc === 0x62) out += "\b";
      else if (esc === 0x66) out += "\f";
      else if (esc === 0x6e) out += "\n";
      else if (esc === 0x72) out += "\r";
      else if (esc === 0x74) out += "\t";
      else if (esc === 0x75) {
        if (i + 4 >= n) throw new Error("Invalid JSON: incomplete unicode escape.");
        for (let k = 1; k <= 4; k += 1) {
          if (!isHexDigit(text.charCodeAt(i + k))) {
            throw new Error("Invalid JSON: invalid unicode escape.");
          }
        }
        out += String.fromCharCode(parseInt(text.slice(i + 1, i + 5), 16));
        i += 4;
      } else {
        throw new Error("Invalid JSON: invalid escape sequence.");
      }
      i += 1;
      chunkStart = i;
    } else {
      i += 1;
    }
  }
  throw new Error("Invalid JSON: unterminated string.");
}

function readJsonNumber(text, pos) {
  const n = text.length;
  let i = pos;
  if (i < n && text.charCodeAt(i) === 0x2d) i += 1;
  if (i >= n) throw new Error("Invalid JSON: malformed number.");
  const first = text.charCodeAt(i);
  if (first === 0x30) {
    i += 1;
  } else if (first >= 0x31 && first <= 0x39) {
    i += 1;
    while (i < n && text.charCodeAt(i) >= 0x30 && text.charCodeAt(i) <= 0x39) i += 1;
  } else {
    throw new Error("Invalid JSON: malformed number.");
  }
  if (i < n && text.charCodeAt(i) === 0x2e) {
    i += 1;
    if (i >= n || text.charCodeAt(i) < 0x30 || text.charCodeAt(i) > 0x39) {
      throw new Error("Invalid JSON: malformed fractional number.");
    }
    while (i < n && text.charCodeAt(i) >= 0x30 && text.charCodeAt(i) <= 0x39) i += 1;
  }
  if (i < n && (text.charCodeAt(i) === 0x65 || text.charCodeAt(i) === 0x45)) {
    i += 1;
    if (i < n && (text.charCodeAt(i) === 0x2b || text.charCodeAt(i) === 0x2d)) i += 1;
    if (i >= n || text.charCodeAt(i) < 0x30 || text.charCodeAt(i) > 0x39) {
      throw new Error("Invalid JSON: malformed exponent in number.");
    }
    while (i < n && text.charCodeAt(i) >= 0x30 && text.charCodeAt(i) <= 0x39) i += 1;
  }
  const num = Number(text.slice(pos, i));
  if (!Number.isFinite(num)) {
    throw new Error("Non-finite JSON number is not allowed.");
  }
  return i;
}

export function scanStrictJson(text, maxDepth = MAX_JSON_DEPTH) {
  if (typeof text !== "string") throw new Error("Audit file is empty.");
  if (!Number.isSafeInteger(maxDepth) || maxDepth < 1) {
    throw new Error("maxDepth must be a positive integer.");
  }
  const n = text.length;
  let i = skipWs(text, 0);
  if (i >= n) throw new Error("Audit file is empty.");
  if (text.charCodeAt(i) !== 0x7b) {
    const ch = text.charCodeAt(i);
    if (ch === 0x5b || ch === 0x22 || ch === 0x2d || (ch >= 0x30 && ch <= 0x39) ||
        text.startsWith("true", i) || text.startsWith("false", i) || text.startsWith("null", i)) {
      throw new Error("root must be a JSON object.");
    }
    throw new Error("Invalid JSON: expected root object.");
  }
  const stack = [{ kind: "object", keys: new Set(), state: "key_or_end" }];
  i += 1;

  const parseValue = () => {
    i = skipWs(text, i);
    if (i >= n) throw new Error("Invalid JSON: unexpected end of input.");
    const c = text.charCodeAt(i);
    if (c === 0x7b) {
      stack.push({ kind: "object", keys: new Set(), state: "key_or_end" });
      i += 1;
    } else if (c === 0x5b) {
      stack.push({ kind: "array", state: "value_or_end" });
      i += 1;
    } else if (c === 0x22) {
      i = readJsonString(text, i).next;
    } else if (c === 0x2d || (c >= 0x30 && c <= 0x39)) {
      i = readJsonNumber(text, i);
    } else if (text.startsWith("true", i)) {
      i += 4;
    } else if (text.startsWith("false", i)) {
      i += 5;
    } else if (text.startsWith("null", i)) {
      i += 4;
    } else {
      throw new Error("Invalid JSON: unexpected token.");
    }
  };

  while (stack.length > 0) {
    i = skipWs(text, i);
    if (i >= n) throw new Error("Invalid JSON: unexpected end of input.");
    const top = stack[stack.length - 1];
    if (top.kind === "object") {
      if (top.state === "key_or_end") {
        if (text.charCodeAt(i) === 0x7d) {
          stack.pop();
          i += 1;
          continue;
        }
        top.state = "key";
      }
      if (top.state === "key") {
        if (stack.length > maxDepth) {
          throw new Error(`JSON nesting depth exceeds limit (${maxDepth}).`);
        }
        if (text.charCodeAt(i) !== 0x22) {
          throw new Error("Invalid JSON: expected object key string.");
        }
        const { value: key, next } = readJsonString(text, i);
        i = next;
        if (FORBIDDEN_KEYS.has(key.toLowerCase())) {
          throw new Error(`Forbidden geographic/privacy key "${escapeSegment(key)}" rejected.`);
        }
        if (top.keys.has(key)) {
          throw new Error(`Duplicate JSON key "${escapeSegment(key)}" is not allowed.`);
        }
        top.keys.add(key);
        i = skipWs(text, i);
        if (i >= n || text.charCodeAt(i) !== 0x3a) {
          throw new Error("Invalid JSON: expected ':' after object key.");
        }
        i += 1;
        top.state = "comma_or_end";
        parseValue();
        continue;
      }
      if (top.state === "comma_or_end") {
        const c = text.charCodeAt(i);
        if (c === 0x2c) {
          i += 1;
          top.state = "key";
        } else if (c === 0x7d) {
          stack.pop();
          i += 1;
        } else {
          throw new Error("Invalid JSON: expected ',' or '}' in object.");
        }
      }
    } else {
      if (top.state === "value_or_end") {
        if (text.charCodeAt(i) === 0x5d) {
          stack.pop();
          i += 1;
          continue;
        }
        top.state = "value";
      }
      if (top.state === "value") {
        if (stack.length > maxDepth) {
          throw new Error(`JSON nesting depth exceeds limit (${maxDepth}).`);
        }
        top.state = "comma_or_end";
        parseValue();
        continue;
      }
      if (top.state === "comma_or_end") {
        const c = text.charCodeAt(i);
        if (c === 0x2c) {
          i += 1;
          top.state = "value";
        } else if (c === 0x5d) {
          stack.pop();
          i += 1;
        } else {
          throw new Error("Invalid JSON: expected ',' or ']' in array.");
        }
      }
    }
  }

  i = skipWs(text, i);
  if (i !== n) {
    throw new Error("Invalid JSON: unexpected trailing tokens.");
  }
}

export function parseStrictAuditText(text) {
  if (typeof text !== "string" || !text.trim()) {
    throw new Error("Audit file is empty.");
  }
  if (
    text.length > MAX_AUDIT_FILE_BYTES ||
    (text.length > MAX_AUDIT_FILE_BYTES / 4 && new TextEncoder().encode(text).byteLength > MAX_AUDIT_FILE_BYTES)
  ) {
    throw new Error("Audit JSON text exceeds the 16 MB limit.");
  }
  scanStrictJson(text, MAX_JSON_DEPTH);
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    throw new Error(`Invalid JSON: ${err?.message || "parse failed"}`);
  }
  checkTreeSafety(parsed, "root");
  return parsed;
}

function assertExactKeys(obj, allowedSet, expectedCount, label) {
  const keys = Object.keys(obj);
  if (keys.length !== expectedCount) {
    throw new Error(`${label} has missing or unexpected keys.`);
  }
  for (const key of keys) {
    if (!allowedSet.has(key)) {
      throw new Error(`${label} has unexpected key "${escapeSegment(key)}".`);
    }
  }
}

function copyNonNegIntMap(raw, label) {
  if (!isPlainObject(raw)) {
    throw new Error(`${label} must be an object.`);
  }
  const out = Object.create(null);
  for (const key of Object.keys(raw)) {
    if (!key) throw new Error(`${label} keys must be non-empty strings.`);
    const val = raw[key];
    if (!isNonNegInt(val)) {
      throw new Error(`${label}["${escapeSegment(key)}"] must be a non-negative integer.`);
    }
    out[key] = val;
  }
  return out;
}

function validateAudit(obj) {
  const keys = Object.keys(obj);
  const hasDecisions = Object.hasOwn(obj, "decisions");
  const expectedCount = hasDecisions ? AUDIT_BASE_KEYS.length + 1 : AUDIT_BASE_KEYS.length;
  if (keys.length !== expectedCount) {
    throw new Error("Safety audit has missing or unexpected top-level keys.");
  }
  for (const key of keys) {
    if (!AUDIT_BASE_SET.has(key) && key !== "decisions") {
      throw new Error(`Safety audit has unexpected key "${escapeSegment(key)}".`);
    }
  }
  if (typeof obj.synthetic !== "boolean") throw new Error("audit.synthetic must be a boolean.");
  if (obj.flight_ready !== false) throw new Error("audit.flight_ready must be false.");
  if (typeof obj.record_decisions !== "boolean") throw new Error("audit.record_decisions must be a boolean.");
  if (!isSafeInt(obj.max_decision_log) || obj.max_decision_log < 1 || obj.max_decision_log > 1_000_000) {
    throw new Error("audit.max_decision_log must be an integer in 1..1000000.");
  }
  for (const tk of AUDIT_TOTAL_KEYS) {
    if (!isNonNegInt(obj[tk])) throw new Error(`audit.${tk} must be a non-negative integer.`);
  }
  if (obj.record_decisions === false && obj.total_decisions !== 0) {
    throw new Error("audit record_decisions=false contradicts total_decisions > 0.");
  }
  if (obj.clamped_decisions + obj.passed_decisions !== obj.total_decisions) {
    throw new Error("audit clamped_decisions + passed_decisions != total_decisions.");
  }
  if (obj.retained_decisions + obj.dropped_decisions !== obj.total_decisions) {
    throw new Error("audit retained_decisions + dropped_decisions != total_decisions.");
  }
  if (obj.retained_decisions > obj.max_decision_log) {
    throw new Error("audit retained_decisions exceeds max_decision_log.");
  }
  if (obj.dropped_decisions > 0 && obj.retained_decisions !== obj.max_decision_log) {
    throw new Error("audit dropped_decisions > 0 requires retained_decisions == max_decision_log.");
  }
  if (obj.kill_latched_decisions > obj.clamped_decisions) {
    throw new Error("audit kill_latched_decisions exceeds clamped_decisions.");
  }

  const reasonCounts = copyNonNegIntMap(obj.reason_counts, "audit.reason_counts");

  const esc = obj.escalation;
  if (!isPlainObject(esc)) throw new Error("audit.escalation must be an object.");
  assertExactKeys(esc, AUDIT_ESCALATION_SET, AUDIT_ESCALATION_KEYS.length, "audit.escalation");
  for (const bk of ["kill_latched", "rtl_requested", "land_requested", "escalation_confirmed", "escalation_exhausted"]) {
    if (typeof esc[bk] !== "boolean") throw new Error(`audit.escalation.${bk} must be a boolean.`);
  }
  if (esc.kill_cause !== null && typeof esc.kill_cause !== "string") {
    throw new Error("audit.escalation.kill_cause must be a string or null.");
  }
  if (!isNonNegInt(esc.escalation_attempts)) {
    throw new Error("audit.escalation.escalation_attempts must be a non-negative integer.");
  }
  if (esc.escalation_last_ack_result !== null && !isSafeInt(esc.escalation_last_ack_result)) {
    throw new Error("audit.escalation.escalation_last_ack_result must be an integer or null.");
  }

  let decisions;
  let escalatedDecisions = 0;
  let escalatedExact = false;

  if (hasDecisions) {
    if (!Array.isArray(obj.decisions)) throw new Error("audit.decisions must be an array.");
    if (obj.decisions.length !== obj.retained_decisions) {
      throw new Error(`audit.decisions length (${obj.decisions.length}) != retained_decisions (${obj.retained_decisions}).`);
    }
    decisions = [];
    let prevSeq = 0;
    for (let i = 0; i < obj.decisions.length; i += 1) {
      const item = obj.decisions[i];
      const pfx = `audit.decisions[${i}]`;
      if (!isPlainObject(item)) throw new Error(`${pfx} must be an object.`);
      assertExactKeys(item, AUDIT_DECISION_SET, AUDIT_DECISION_KEYS.length, pfx);
      if (!isSafeInt(item.seq) || item.seq < 1 || item.seq > obj.total_decisions) {
        throw new Error(`${pfx}.seq out of range.`);
      }
      if (item.seq <= prevSeq) throw new Error(`${pfx}.seq must be strictly increasing.`);
      prevSeq = item.seq;
      if (!isFiniteOrNull(item.timestamp_s)) throw new Error(`${pfx}.timestamp_s must be finite or null.`);
      if (!isFiniteOrNull(item.altitude_m)) throw new Error(`${pfx}.altitude_m must be finite or null.`);

      if (!isPlainObject(item.pose_en_m)) throw new Error(`${pfx}.pose_en_m must be an object.`);
      assertExactKeys(item.pose_en_m, new Set(POSE_EN_KEYS), POSE_EN_KEYS.length, `${pfx}.pose_en_m`);
      for (const pk of POSE_EN_KEYS) {
        if (!isFiniteOrNull(item.pose_en_m[pk])) throw new Error(`${pfx}.pose_en_m.${pk} must be finite or null.`);
      }
      for (const ck of ["raw_command", "safe_command"]) {
        if (!isPlainObject(item[ck])) throw new Error(`${pfx}.${ck} must be an object.`);
        assertExactKeys(item[ck], new Set(CMD_KEYS), CMD_KEYS.length, `${pfx}.${ck}`);
        for (const axis of CMD_KEYS) {
          if (!isFiniteOrNull(item[ck][axis])) throw new Error(`${pfx}.${ck}.${axis} must be finite or null.`);
        }
      }
      if (typeof item.clamped !== "boolean") throw new Error(`${pfx}.clamped must be a boolean.`);
      if (typeof item.kill_latched !== "boolean") throw new Error(`${pfx}.kill_latched must be a boolean.`);
      if (!Array.isArray(item.reasons) || !item.reasons.every((r) => typeof r === "string" && r.length > 0)) {
        throw new Error(`${pfx}.reasons must be an array of non-empty strings.`);
      }
      const isEscalated = item.kill_latched || item.reasons.some((r) => ESCALATION_REASONS.has(r));
      if (isEscalated) escalatedDecisions += 1;
      decisions.push({
        seq: item.seq,
        timestamp_s: item.timestamp_s,
        pose_en_m: {
          east_m: item.pose_en_m.east_m,
          north_m: item.pose_en_m.north_m,
          heading_deg: item.pose_en_m.heading_deg,
        },
        altitude_m: item.altitude_m,
        raw_command: { yaw: item.raw_command.yaw, forward: item.raw_command.forward, climb: item.raw_command.climb },
        safe_command: { yaw: item.safe_command.yaw, forward: item.safe_command.forward, climb: item.safe_command.climb },
        clamped: item.clamped,
        kill_latched: item.kill_latched,
        reasons: [...item.reasons],
        escalated: isEscalated,
      });
    }
    escalatedExact = obj.dropped_decisions === 0;
  } else {
    let maxEscReason = 0;
    for (const reason of ESCALATION_REASONS) {
      const c = reasonCounts[reason] || 0;
      if (c > maxEscReason) maxEscReason = c;
    }
    escalatedDecisions = Math.min(obj.clamped_decisions, obj.kill_latched_decisions + maxEscReason);
    escalatedExact = false;
  }

  const normalized = {
    schema: AUDIT_SCHEMA,
    synthetic: obj.synthetic,
    flight_ready: false,
    record_decisions: obj.record_decisions,
    max_decision_log: obj.max_decision_log,
    total_decisions: obj.total_decisions,
    retained_decisions: obj.retained_decisions,
    dropped_decisions: obj.dropped_decisions,
    clamped_decisions: obj.clamped_decisions,
    passed_decisions: obj.passed_decisions,
    kill_latched_decisions: obj.kill_latched_decisions,
    reason_counts: reasonCounts,
    escalation: {
      kill_latched: esc.kill_latched,
      kill_cause: esc.kill_cause,
      rtl_requested: esc.rtl_requested,
      land_requested: esc.land_requested,
      escalation_attempts: esc.escalation_attempts,
      escalation_confirmed: esc.escalation_confirmed,
      escalation_exhausted: esc.escalation_exhausted,
      escalation_last_ack_result: esc.escalation_last_ack_result,
    },
  };
  if (hasDecisions) normalized.decisions = decisions;

  return {
    kind: "audit",
    schema: AUDIT_SCHEMA,
    data: normalized,
    escalatedDecisions,
    escalatedExact,
  };
}

function validateBoundsPair(raw, label) {
  if (raw === null || raw === undefined) return null;
  if (!isPlainObject(raw) || typeof raw.min !== "number" || typeof raw.max !== "number" ||
      !Number.isFinite(raw.min) || !Number.isFinite(raw.max) || raw.min > raw.max) {
    throw new Error(`${label} must be {min, max} finite numbers with min <= max, or null.`);
  }
  return { min: raw.min, max: raw.max };
}

function validateInspect(obj) {
  if (typeof obj.synthetic !== "boolean") throw new Error("inspect.synthetic must be a boolean.");
  if (obj.flight_ready !== false) throw new Error("inspect.flight_ready must be false.");
  if (!isPlainObject(obj.capture_metadata)) throw new Error("inspect.capture_metadata must be an object.");
  if (!isPlainObject(obj.wire_summary)) throw new Error("inspect.wire_summary must be an object.");
  if (!isPlainObject(obj.adapter_diagnostics)) throw new Error("inspect.adapter_diagnostics must be an object.");
  if (!isPlainObject(obj.telemetry_bounds)) throw new Error("inspect.telemetry_bounds must be an object.");
  if (!isPlainObject(obj.privacy)) throw new Error("inspect.privacy must be an object.");
  if (obj.privacy.audit_output_geo_free !== true) {
    throw new Error("inspect.privacy.audit_output_geo_free must be true.");
  }
  if (typeof obj.privacy.contains_global_position_frames !== "boolean" ||
      !isNonNegInt(obj.privacy.stripped_global_position_frames) ||
      !isNonNegInt(obj.privacy.redacted_metadata_geo_keys)) {
    throw new Error("inspect.privacy has invalid fields.");
  }

  const ws = obj.wire_summary;
  for (const k of [
    "frame_count", "inbound_count", "outbound_count",
    "mavlink_v2_packets", "mavlink_v1_packets",
    "signed_packets", "unsigned_packets", "malformed_packets",
  ]) {
    if (!isNonNegInt(ws[k])) throw new Error(`inspect.wire_summary.${k} must be a non-negative integer.`);
  }
  if (ws.inbound_count + ws.outbound_count !== ws.frame_count) {
    throw new Error("inspect.wire_summary inbound_count + outbound_count != frame_count.");
  }
  if (ws.mavlink_v2_packets + ws.mavlink_v1_packets !== ws.signed_packets + ws.unsigned_packets) {
    throw new Error("inspect.wire_summary v2 + v1 packet count != signed + unsigned packet count.");
  }
  if (!isFiniteOrNull(ws.first_t_s) || !isFiniteOrNull(ws.last_t_s) ||
      typeof ws.duration_s !== "number" || !Number.isFinite(ws.duration_s) || ws.duration_s < 0) {
    throw new Error("inspect.wire_summary timestamps must be finite.");
  }
  if (!isPlainObject(ws.known_msgids)) throw new Error("inspect.wire_summary.known_msgids must be an object.");
  const knownMsgids = Object.create(null);
  for (const name of Object.keys(ws.known_msgids)) {
    const entry = ws.known_msgids[name];
    if (!isPlainObject(entry) || !isNonNegInt(entry.msgid) || !isNonNegInt(entry.count)) {
      throw new Error(`inspect.wire_summary.known_msgids["${escapeSegment(name)}"] is invalid.`);
    }
    knownMsgids[name] = { msgid: entry.msgid, count: entry.count };
  }
  const unknownMsgids = copyNonNegIntMap(ws.unknown_msgids, "inspect.wire_summary.unknown_msgids");

  const diag = obj.adapter_diagnostics;
  for (const k of [
    "frames_decoded", "frames_signed_verified", "frames_filtered", "frames_dropped_stale",
    "frames_duplicate", "frames_seq_restarts", "framing_error_count", "signature_error_count",
    "unknown_msgid_count", "wire_seq_gap_count", "wire_seq_gap_frames",
    "statustext_incomplete_dropped", "heartbeat_count",
  ]) {
    if (!isNonNegInt(diag[k])) throw new Error(`inspect.adapter_diagnostics.${k} must be a non-negative integer.`);
  }
  if (typeof diag.manual_kill_latched !== "boolean") {
    throw new Error("inspect.adapter_diagnostics.manual_kill_latched must be a boolean.");
  }
  if (diag.manual_kill_cause !== null && typeof diag.manual_kill_cause !== "string") {
    throw new Error("inspect.adapter_diagnostics.manual_kill_cause must be a string or null.");
  }
  let apState = null;
  if (diag.autopilot_state !== null) {
    const ap = diag.autopilot_state;
    if (!isPlainObject(ap) || typeof ap.armed !== "boolean" || typeof ap.guided_ready !== "boolean" ||
        !isNonNegInt(ap.base_mode) || !isNonNegInt(ap.custom_mode) || !isNonNegInt(ap.system_status)) {
      throw new Error("inspect.adapter_diagnostics.autopilot_state is invalid.");
    }
    apState = {
      armed: ap.armed,
      base_mode: ap.base_mode,
      custom_mode: ap.custom_mode,
      guided_ready: ap.guided_ready,
      system_status: ap.system_status,
    };
  }

  let av = null;
  if (obj.autopilot_version !== null && obj.autopilot_version !== undefined) {
    const rawAv = obj.autopilot_version;
    if (!isPlainObject(rawAv) || typeof rawAv.fw_version !== "string" ||
        !isNonNegInt(rawAv.fw_type) || typeof rawAv.flight_custom_version_hex !== "string" ||
        typeof rawAv.capabilities !== "number" || !Number.isInteger(rawAv.capabilities) || rawAv.capabilities < 0) {
      throw new Error("inspect.autopilot_version is invalid.");
    }
    av = {
      fw_version: rawAv.fw_version,
      fw_type: rawAv.fw_type,
      flight_custom_version_hex: rawAv.flight_custom_version_hex,
      capabilities: rawAv.capabilities,
    };
  }

  if (!isPlainObject(obj.parameters)) throw new Error("inspect.parameters must be an object.");
  const params = Object.create(null);
  for (const name of Object.keys(obj.parameters)) {
    const p = obj.parameters[name];
    if (!isPlainObject(p) || typeof p.value !== "number" || !Number.isFinite(p.value) ||
        !isNonNegInt(p.type) || !isSafeInt(p.index) || !isNonNegInt(p.count)) {
      throw new Error(`inspect.parameters["${escapeSegment(name)}"] is invalid.`);
    }
    params[name] = { value: p.value, type: p.type, index: p.index, count: p.count };
  }

  if (!Array.isArray(obj.statustexts) || typeof obj.statustexts_truncated !== "boolean") {
    throw new Error("inspect.statustexts must be an array with boolean statustexts_truncated.");
  }
  const statustexts = obj.statustexts.map((s, idx) => {
    if (!isPlainObject(s) || typeof s.t_s !== "number" || !Number.isFinite(s.t_s) ||
        !isNonNegInt(s.severity) || typeof s.text !== "string" || !isNonNegInt(s.chunk_count)) {
      throw new Error(`inspect.statustexts[${idx}] is invalid.`);
    }
    return { t_s: s.t_s, severity: s.severity, text: s.text, chunk_count: s.chunk_count };
  });

  const optFinite = (val, name) => {
    if (val === null || val === undefined) return null;
    if (typeof val !== "number" || !Number.isFinite(val)) {
      throw new Error(`inspect.telemetry_bounds.${name} must be a finite number or null.`);
    }
    return val;
  };
  const optFiniteNonNeg = (val, name) => {
    if (val === null || val === undefined) return null;
    if (typeof val !== "number" || !Number.isFinite(val) || val < 0) {
      throw new Error(`inspect.telemetry_bounds.${name} must be a finite non-negative number or null.`);
    }
    return val;
  };
  const optNonNegInt = (val, name) => {
    if (val === null || val === undefined) return null;
    if (!isNonNegInt(val)) {
      throw new Error(`inspect.telemetry_bounds.${name} must be a non-negative integer or null.`);
    }
    return val;
  };
  const reqNonNegInt = (val, name) => {
    if (!isNonNegInt(val)) {
      throw new Error(`inspect.telemetry_bounds.${name} must be a non-negative integer.`);
    }
    return val;
  };

  const tb = obj.telemetry_bounds;
  for (const key of TELEMETRY_BOUNDS_KEYS) {
    if (!Object.hasOwn(tb, key)) {
      throw new Error(`inspect.telemetry_bounds missing required key "${key}".`);
    }
  }
  const bounds = {
    altitude_m: validateBoundsPair(tb.altitude_m, "telemetry_bounds.altitude_m"),
    groundspeed_mps: validateBoundsPair(tb.groundspeed_mps, "telemetry_bounds.groundspeed_mps"),
    airspeed_mps: validateBoundsPair(tb.airspeed_mps, "telemetry_bounds.airspeed_mps"),
    battery_voltage_v: validateBoundsPair(tb.battery_voltage_v, "telemetry_bounds.battery_voltage_v"),
    battery_remaining_pct: validateBoundsPair(tb.battery_remaining_pct, "telemetry_bounds.battery_remaining_pct"),
    board_voltage_v: validateBoundsPair(tb.board_voltage_v, "telemetry_bounds.board_voltage_v"),
    max_vibration_mps2: optFinite(tb.max_vibration_mps2, "max_vibration_mps2"),
    max_tilt_deg: optFinite(tb.max_tilt_deg, "max_tilt_deg"),
    min_gps_satellites: optNonNegInt(tb.min_gps_satellites, "min_gps_satellites"),
    max_gps_hdop: optFinite(tb.max_gps_hdop, "max_gps_hdop"),
    max_gps_h_acc_m: optFinite(tb.max_gps_h_acc_m, "max_gps_h_acc_m"),
    max_ekf_variance: optFinite(tb.max_ekf_variance, "max_ekf_variance"),
    ekf_unhealthy_samples: reqNonNegInt(tb.ekf_unhealthy_samples, "ekf_unhealthy_samples"),
    fence_breach_samples: reqNonNegInt(tb.fence_breach_samples, "fence_breach_samples"),
    max_servo_raw_us: optNonNegInt(tb.max_servo_raw_us, "max_servo_raw_us"),
    nav_max_xtrack_error_m: optFinite(tb.nav_max_xtrack_error_m, "nav_max_xtrack_error_m"),
    system_time_max_rollback_ms: optNonNegInt(tb.system_time_max_rollback_ms, "system_time_max_rollback_ms"),
    system_time_rollback_count: reqNonNegInt(tb.system_time_rollback_count, "system_time_rollback_count"),
  };
  // Wave 18-19 optional 34/35-message telemetry_bounds keys (validated strictly when present;
  // omitted on Wave 15-17 18-key inspect JSONs for backward compatibility).
  if (Object.hasOwn(tb, "imu_max_accel_g")) {
    bounds.imu_max_accel_g = optFiniteNonNeg(tb.imu_max_accel_g, "imu_max_accel_g");
  }
  if (Object.hasOwn(tb, "baro_pressure_hpa")) {
    bounds.baro_pressure_hpa = validateBoundsPair(tb.baro_pressure_hpa, "telemetry_bounds.baro_pressure_hpa");
  }
  if (Object.hasOwn(tb, "ahrs_max_error_rp")) {
    bounds.ahrs_max_error_rp = optFiniteNonNeg(tb.ahrs_max_error_rp, "ahrs_max_error_rp");
  }
  if (Object.hasOwn(tb, "attitude_target_max_thrust")) {
    bounds.attitude_target_max_thrust = optFinite(tb.attitude_target_max_thrust, "attitude_target_max_thrust");
  }
  if (Object.hasOwn(tb, "max_attitude_tracking_error_deg")) {
    const val = tb.max_attitude_tracking_error_deg;
    if (val === null || val === undefined) {
      bounds.max_attitude_tracking_error_deg = null;
    } else if (typeof val !== "number" || !Number.isFinite(val) || val < 0 || val > 180) {
      throw new Error(
        "inspect.telemetry_bounds.max_attitude_tracking_error_deg must be a finite number in 0..180 or null.",
      );
    } else {
      bounds.max_attitude_tracking_error_deg = val;
    }
  }
  // Wave 21 optional 39-message redundancy & ESC telemetry_bounds keys (validated strictly when
  // present; omitted on Wave 15-20 inspect JSONs for backward compatibility).
  if (Object.hasOwn(tb, "max_imu_disagreement_g")) {
    bounds.max_imu_disagreement_g = optFiniteNonNeg(tb.max_imu_disagreement_g, "max_imu_disagreement_g");
  }
  if (Object.hasOwn(tb, "max_baro_discrepancy_hpa")) {
    bounds.max_baro_discrepancy_hpa = optFiniteNonNeg(tb.max_baro_discrepancy_hpa, "max_baro_discrepancy_hpa");
  }
  if (Object.hasOwn(tb, "max_esc_rpm")) {
    bounds.max_esc_rpm = optNonNegInt(tb.max_esc_rpm, "max_esc_rpm");
  }
  if (Object.hasOwn(tb, "max_esc_rpm_imbalance_pct")) {
    const val = tb.max_esc_rpm_imbalance_pct;
    if (val === null || val === undefined) {
      bounds.max_esc_rpm_imbalance_pct = null;
    } else if (typeof val !== "number" || !Number.isFinite(val) || val < 0 || val > 100) {
      throw new Error(
        "inspect.telemetry_bounds.max_esc_rpm_imbalance_pct must be a finite number in 0..100 or null.",
      );
    } else {
      bounds.max_esc_rpm_imbalance_pct = val;
    }
  }
  if (Object.hasOwn(tb, "max_esc_temp_c")) {
    bounds.max_esc_temp_c = optNonNegInt(tb.max_esc_temp_c, "max_esc_temp_c");
  }
  if (Object.hasOwn(tb, "rc_max_stick_deflection_us")) {
    bounds.rc_max_stick_deflection_us = optNonNegInt(tb.rc_max_stick_deflection_us, "rc_max_stick_deflection_us");
  }
  if (Object.hasOwn(tb, "sys_status_unhealthy_samples")) {
    bounds.sys_status_unhealthy_samples = reqNonNegInt(tb.sys_status_unhealthy_samples, "sys_status_unhealthy_samples");
  }

  const cleanMeta = Object.create(null);
  for (const key of Object.keys(obj.capture_metadata)) {
    cleanMeta[key] = obj.capture_metadata[key];
  }

  return {
    kind: "inspect",
    schema: INSPECT_SCHEMA,
    data: {
      schema: INSPECT_SCHEMA,
      synthetic: obj.synthetic,
      flight_ready: false,
      capture_metadata: cleanMeta,
      wire_summary: {
        frame_count: ws.frame_count,
        inbound_count: ws.inbound_count,
        outbound_count: ws.outbound_count,
        first_t_s: ws.first_t_s,
        last_t_s: ws.last_t_s,
        duration_s: ws.duration_s,
        mavlink_v2_packets: ws.mavlink_v2_packets,
        mavlink_v1_packets: ws.mavlink_v1_packets,
        signed_packets: ws.signed_packets,
        unsigned_packets: ws.unsigned_packets,
        malformed_packets: ws.malformed_packets,
        known_msgids: knownMsgids,
        unknown_msgids: unknownMsgids,
      },
      adapter_diagnostics: {
        frames_decoded: diag.frames_decoded,
        frames_signed_verified: diag.frames_signed_verified,
        frames_filtered: diag.frames_filtered,
        frames_dropped_stale: diag.frames_dropped_stale,
        frames_duplicate: diag.frames_duplicate,
        frames_seq_restarts: diag.frames_seq_restarts,
        framing_error_count: diag.framing_error_count,
        signature_error_count: diag.signature_error_count,
        unknown_msgid_count: diag.unknown_msgid_count,
        wire_seq_gap_count: diag.wire_seq_gap_count,
        wire_seq_gap_frames: diag.wire_seq_gap_frames,
        statustext_incomplete_dropped: diag.statustext_incomplete_dropped,
        heartbeat_count: diag.heartbeat_count,
        manual_kill_latched: diag.manual_kill_latched,
        manual_kill_cause: diag.manual_kill_cause,
        autopilot_state: apState,
      },
      autopilot_version: av,
      parameters: params,
      statustexts,
      statustexts_truncated: obj.statustexts_truncated,
      telemetry_bounds: bounds,
      privacy: {
        contains_global_position_frames: obj.privacy.contains_global_position_frames,
        stripped_global_position_frames: obj.privacy.stripped_global_position_frames,
        redacted_metadata_geo_keys: obj.privacy.redacted_metadata_geo_keys,
        audit_output_geo_free: true,
      },
    },
  };
}

function validateDeltaRow(raw, label) {
  if (!isPlainObject(raw)) {
    throw new Error(`${label} must be an object with before, after, delta.`);
  }
  assertExactKeys(raw, DELTA_ROW_SET, 3, label);
  if (!isNonNegInt(raw.before) || !isNonNegInt(raw.after) || !isSafeInt(raw.delta)) {
    throw new Error(`${label} must have integer before, after, delta.`);
  }
  if (raw.after - raw.before !== raw.delta) {
    throw new Error(`${label} delta (${raw.delta}) != after - before (${raw.after - raw.before}).`);
  }
  return { before: raw.before, after: raw.after, delta: raw.delta };
}

function validateEscalationValue(key, val, label) {
  if (key === "kill_cause") {
    if (val !== null && typeof val !== "string") throw new Error(`${label} must be a string or null.`);
    return;
  }
  if (key === "escalation_attempts") {
    if (!isNonNegInt(val)) throw new Error(`${label} must be a non-negative integer.`);
    return;
  }
  if (key === "escalation_last_ack_result") {
    if (val !== null && !isSafeInt(val)) throw new Error(`${label} must be an integer or null.`);
    return;
  }
  if (typeof val !== "boolean") throw new Error(`${label} must be a boolean.`);
}

function snapsEqual(a, b) {
  if (a === null || b === null) return a === b;
  return (
    a.seq === b.seq &&
    a.timestamp_s === b.timestamp_s &&
    a.clamped === b.clamped &&
    a.kill_latched === b.kill_latched &&
    a.reasons.length === b.reasons.length &&
    a.reasons.every((r, i) => r === b.reasons[i]) &&
    CMD_KEYS.every((k) => a.safe_command[k] === b.safe_command[k])
  );
}

function validateDiff(obj) {
  assertExactKeys(obj, DIFF_ROOT_SET, DIFF_ROOT_KEYS.length, "diff");
  if (typeof obj.synthetic !== "boolean") throw new Error("diff.synthetic must be a boolean.");
  if (obj.flight_ready !== false) throw new Error("diff.flight_ready must be false.");
  if (typeof obj.identical !== "boolean") throw new Error("diff.identical must be a boolean.");
  if (typeof obj.float_tol !== "number" || !Number.isFinite(obj.float_tol) || obj.float_tol < 0) {
    throw new Error("diff.float_tol must be a finite non-negative number.");
  }
  if (!isPlainObject(obj.totals_delta)) throw new Error("diff.totals_delta must be an object.");
  assertExactKeys(obj.totals_delta, AUDIT_TOTAL_SET, AUDIT_TOTAL_KEYS.length, "diff.totals_delta");
  const totalsDelta = Object.create(null);
  for (const key of AUDIT_TOTAL_KEYS) {
    totalsDelta[key] = validateDeltaRow(obj.totals_delta[key], `diff.totals_delta.${key}`);
  }
  if (!isPlainObject(obj.reason_count_deltas)) throw new Error("diff.reason_count_deltas must be an object.");
  const reasonDeltas = Object.create(null);
  const expectedAdded = [];
  const expectedRemoved = [];
  for (const key of Object.keys(obj.reason_count_deltas).sort()) {
    const row = validateDeltaRow(obj.reason_count_deltas[key], `diff.reason_count_deltas["${escapeSegment(key)}"]`);
    reasonDeltas[key] = row;
    if (row.before === 0 && row.after > 0) expectedAdded.push(key);
    else if (row.before > 0 && row.after === 0) expectedRemoved.push(key);
  }
  if (!Array.isArray(obj.added_reasons) || !obj.added_reasons.every((r) => typeof r === "string")) {
    throw new Error("diff.added_reasons must be an array of strings.");
  }
  if (!Array.isArray(obj.removed_reasons) || !obj.removed_reasons.every((r) => typeof r === "string")) {
    throw new Error("diff.removed_reasons must be an array of strings.");
  }
  if (
    obj.added_reasons.length !== expectedAdded.length ||
    obj.added_reasons.some((r, i) => r !== expectedAdded[i])
  ) {
    throw new Error("diff.added_reasons does not match reason_count_deltas.");
  }
  if (
    obj.removed_reasons.length !== expectedRemoved.length ||
    obj.removed_reasons.some((r, i) => r !== expectedRemoved[i])
  ) {
    throw new Error("diff.removed_reasons does not match reason_count_deltas.");
  }

  if (!isPlainObject(obj.escalation_changes)) throw new Error("diff.escalation_changes must be an object.");
  const escChanges = Object.create(null);
  const beforeAfterSet = new Set(["before", "after"]);
  for (const key of Object.keys(obj.escalation_changes)) {
    if (!AUDIT_ESCALATION_SET.has(key)) {
      throw new Error(`diff.escalation_changes has unexpected key "${escapeSegment(key)}".`);
    }
    const ch = obj.escalation_changes[key];
    if (!isPlainObject(ch)) throw new Error(`diff.escalation_changes["${key}"] must be an object.`);
    assertExactKeys(ch, beforeAfterSet, 2, `diff.escalation_changes["${key}"]`);
    validateEscalationValue(key, ch.before, `diff.escalation_changes["${key}"].before`);
    validateEscalationValue(key, ch.after, `diff.escalation_changes["${key}"].after`);
    if (ch.before === ch.after) {
      throw new Error(`diff.escalation_changes["${key}"] before equals after.`);
    }
    escChanges[key] = { before: ch.before, after: ch.after };
  }

  let rdc = null;
  if (obj.record_decisions_change !== null) {
    if (!isPlainObject(obj.record_decisions_change)) {
      throw new Error("diff.record_decisions_change must be null or {before: bool, after: bool}.");
    }
    assertExactKeys(obj.record_decisions_change, beforeAfterSet, 2, "diff.record_decisions_change");
    if (
      typeof obj.record_decisions_change.before !== "boolean" ||
      typeof obj.record_decisions_change.after !== "boolean" ||
      obj.record_decisions_change.before === obj.record_decisions_change.after
    ) {
      throw new Error("diff.record_decisions_change must have differing boolean before/after.");
    }
    rdc = { before: obj.record_decisions_change.before, after: obj.record_decisions_change.after };
  }

  const dc = obj.decision_comparison;
  if (!isPlainObject(dc)) throw new Error("diff.decision_comparison must be an object.");
  assertExactKeys(dc, DIFF_DC_SET, DIFF_DC_KEYS.length, "diff.decision_comparison");
  if (
    !DIFF_STATUS_SET.has(dc.status) ||
    !isNonNegInt(dc.compared_steps) ||
    !isNonNegInt(dc.matching_steps) ||
    !isNonNegInt(dc.divergent_steps) ||
    !Array.isArray(dc.divergences) ||
    typeof dc.divergences_truncated !== "boolean"
  ) {
    throw new Error("diff.decision_comparison is invalid.");
  }

  const validateSnap = (snap, label) => {
    if (snap === null) return null;
    if (
      !isPlainObject(snap) ||
      !isSafeInt(snap.seq) || snap.seq < 1 ||
      !isFiniteOrNull(snap.timestamp_s) ||
      typeof snap.clamped !== "boolean" ||
      typeof snap.kill_latched !== "boolean" ||
      !Array.isArray(snap.reasons) || !snap.reasons.every((r) => typeof r === "string") ||
      !isPlainObject(snap.safe_command) || !CMD_KEYS.every((k) => isFiniteOrNull(snap.safe_command[k]))
    ) {
      throw new Error(`${label} snapshot is invalid.`);
    }
    return {
      seq: snap.seq,
      timestamp_s: snap.timestamp_s,
      clamped: snap.clamped,
      kill_latched: snap.kill_latched,
      reasons: [...snap.reasons],
      safe_command: { yaw: snap.safe_command.yaw, forward: snap.safe_command.forward, climb: snap.safe_command.climb },
    };
  };

  if (dc.status === "both_present") {
    if (!isNonNegInt(dc.before_count) || !isNonNegInt(dc.after_count)) {
      throw new Error("diff.decision_comparison both_present requires non-negative integer counts.");
    }
    if (dc.compared_steps !== Math.min(dc.before_count, dc.after_count)) {
      throw new Error("diff.decision_comparison.compared_steps != min(before_count, after_count).");
    }
    if (dc.matching_steps > dc.compared_steps) {
      throw new Error("diff.decision_comparison.matching_steps exceeds compared_steps.");
    }
    if (dc.matching_steps + dc.divergent_steps !== Math.max(dc.before_count, dc.after_count)) {
      throw new Error("diff.decision_comparison matching_steps + divergent_steps != max(before_count, after_count).");
    }
  } else if (dc.status === "neither_present") {
    if (
      dc.before_count !== null || dc.after_count !== null ||
      dc.compared_steps !== 0 || dc.matching_steps !== 0 || dc.divergent_steps !== 0 ||
      dc.divergences.length !== 0 || dc.divergences_truncated !== false
    ) {
      throw new Error("diff.decision_comparison neither_present must have null/zero counts and empty divergences.");
    }
  } else {
    const hasB = isNonNegInt(dc.before_count);
    const hasA = isNonNegInt(dc.after_count);
    if (
      !((hasB && dc.after_count === null) || (dc.before_count === null && hasA)) ||
      dc.compared_steps !== 0 || dc.matching_steps !== 0 || dc.divergent_steps !== 0 ||
      dc.divergences.length !== 0 || dc.divergences_truncated !== false
    ) {
      throw new Error("diff.decision_comparison presence_mismatch has invalid counts or divergences.");
    }
  }

  const validateDivergence = (d, pfx) => {
    if (
      !isPlainObject(d) ||
      !isNonNegInt(d.index) ||
      !DIFF_KIND_SET.has(d.kind) ||
      !Array.isArray(d.fields) || d.fields.length === 0 || !d.fields.every((f) => typeof f === "string" && f.length > 0) ||
      !Object.hasOwn(d, "before") ||
      !Object.hasOwn(d, "after")
    ) {
      throw new Error(`${pfx} is invalid.`);
    }
    const before = validateSnap(d.before, `${pfx}.before`);
    const after = validateSnap(d.after, `${pfx}.after`);
    if (d.kind === "mismatch") {
      if (before === null || after === null) {
        throw new Error(`${pfx} mismatch requires non-null before and after snapshots.`);
      }
      if (d.index >= dc.compared_steps) {
        throw new Error(`${pfx}.index must be < compared_steps for mismatch.`);
      }
    } else {
      const maxCount = Math.max(dc.before_count, dc.after_count);
      if (d.index < dc.compared_steps || d.index >= maxCount) {
        throw new Error(`${pfx}.index must be in [compared_steps, max(before_count, after_count)) for length_mismatch.`);
      }
      if ((before !== null) === (after !== null)) {
        throw new Error(`${pfx} length_mismatch requires exactly one non-null snapshot.`);
      }
      if ((before !== null) !== (dc.before_count > dc.after_count)) {
        throw new Error(`${pfx} length_mismatch non-null snapshot does not match the longer side.`);
      }
    }
    return {
      index: d.index,
      kind: d.kind,
      fields: [...d.fields],
      before,
      after,
    };
  };

  const divergences = dc.divergences.map((d, idx) =>
    validateDivergence(d, `diff.decision_comparison.divergences[${idx}]`),
  );

  if (dc.divergences_truncated) {
    if (divergences.length === 0 || divergences.length >= dc.divergent_steps) {
      throw new Error("diff.decision_comparison.divergences_truncated requires 0 < divergences.length < divergent_steps.");
    }
  } else if (divergences.length !== dc.divergent_steps) {
    throw new Error("diff.decision_comparison divergences.length != divergent_steps.");
  }

  if (divergences.length === 0) {
    if (dc.first_divergence !== null) {
      throw new Error("diff.decision_comparison.first_divergence must be null when divergences is empty.");
    }
  } else {
    const firstDiv = validateDivergence(dc.first_divergence, "diff.decision_comparison.first_divergence");
    const d0 = divergences[0];
    if (
      firstDiv.index !== d0.index ||
      firstDiv.kind !== d0.kind ||
      firstDiv.fields.length !== d0.fields.length ||
      firstDiv.fields.some((f, i) => f !== d0.fields[i]) ||
      !snapsEqual(firstDiv.before, d0.before) ||
      !snapsEqual(firstDiv.after, d0.after)
    ) {
      throw new Error("diff.decision_comparison.first_divergence does not match divergences[0].");
    }
  }

  const expectedIdentical =
    rdc === null &&
    AUDIT_TOTAL_KEYS.every((k) => totalsDelta[k].delta === 0) &&
    Object.keys(reasonDeltas).every((k) => reasonDeltas[k].delta === 0) &&
    Object.keys(escChanges).length === 0 &&
    dc.status !== "presence_mismatch" &&
    dc.divergent_steps === 0 &&
    dc.before_count === dc.after_count;
  if (obj.identical !== expectedIdentical) {
    throw new Error(`diff.identical (${obj.identical}) contradicts diff deltas/divergences (${expectedIdentical}).`);
  }

  return {
    kind: "diff",
    schema: DIFF_SCHEMA,
    data: {
      schema: DIFF_SCHEMA,
      synthetic: obj.synthetic,
      flight_ready: false,
      float_tol: obj.float_tol,
      identical: obj.identical,
      record_decisions_change: rdc,
      totals_delta: totalsDelta,
      reason_count_deltas: reasonDeltas,
      added_reasons: [...obj.added_reasons],
      removed_reasons: [...obj.removed_reasons],
      escalation_changes: escChanges,
      decision_comparison: {
        status: dc.status,
        before_count: dc.before_count,
        after_count: dc.after_count,
        compared_steps: dc.compared_steps,
        matching_steps: dc.matching_steps,
        divergent_steps: dc.divergent_steps,
        first_divergence: divergences.length > 0 ? divergences[0] : null,
        divergences,
        divergences_truncated: dc.divergences_truncated,
      },
      client_side_compare: false,
    },
  };
}

function validateGate(obj) {
  assertExactKeys(obj, GATE_ROOT_SET, GATE_ROOT_KEYS.length, "gate");
  if (typeof obj.synthetic !== "boolean") throw new Error("gate.synthetic must be a boolean.");
  if (obj.flight_ready !== false) throw new Error("gate.flight_ready must be false.");
  if (typeof obj.passed !== "boolean") throw new Error("gate.passed must be a boolean.");
  if (!isNonNegInt(obj.total_cases) || !isNonNegInt(obj.passed_cases) || !isNonNegInt(obj.failed_cases)) {
    throw new Error("gate case totals must be non-negative integers.");
  }
  if (obj.total_cases < 1 || obj.total_cases > MAX_GATE_CASES) {
    throw new Error(`gate.total_cases must be in 1..${MAX_GATE_CASES}.`);
  }
  if (obj.passed_cases + obj.failed_cases !== obj.total_cases) {
    throw new Error("gate passed_cases + failed_cases != total_cases.");
  }
  if (obj.passed !== (obj.failed_cases === 0)) {
    throw new Error("gate passed flag contradicts failed_cases.");
  }
  if (!Array.isArray(obj.cases) || obj.cases.length !== obj.total_cases) {
    throw new Error("gate.cases length must equal total_cases.");
  }
  const seenIds = new Set();
  let actualPassed = 0;
  let actualFailed = 0;
  const cases = obj.cases.map((c, idx) => {
    const pfx = `gate.cases[${idx}]`;
    if (!isPlainObject(c)) throw new Error(`${pfx} must be an object.`);
    assertExactKeys(c, GATE_CASE_SET, GATE_CASE_KEYS.length, pfx);
    if (typeof c.id !== "string" || !c.id) {
      throw new Error(`${pfx}.id must be a non-empty string.`);
    }
    if (seenIds.has(c.id)) {
      throw new Error(`gate duplicate case id "${escapeSegment(c.id)}".`);
    }
    seenIds.add(c.id);
    if (typeof c.passed !== "boolean") throw new Error(`${pfx}.passed must be a boolean.`);
    if (!Array.isArray(c.failures) || !c.failures.every((f) => typeof f === "string")) {
      throw new Error(`${pfx}.failures must be an array of strings.`);
    }
    if (c.passed !== (c.failures.length === 0)) {
      throw new Error(`${pfx}.passed contradicts failures length.`);
    }
    if (c.passed) actualPassed += 1;
    else actualFailed += 1;
    for (const k of [
      "framing_errors", "signature_errors", "unknown_msgid_count",
      "total_decisions", "passed_decisions", "clamped_decisions", "escalated_decisions",
    ]) {
      if (!isNonNegInt(c[k])) throw new Error(`${pfx}.${k} must be a non-negative integer.`);
    }
    if (c.passed_decisions + c.clamped_decisions !== c.total_decisions) {
      throw new Error(`${pfx} passed_decisions + clamped_decisions != total_decisions.`);
    }
    if (c.escalated_decisions > c.clamped_decisions) {
      throw new Error(`${pfx} escalated_decisions exceeds clamped_decisions.`);
    }
    if (c.baseline_identical !== null && typeof c.baseline_identical !== "boolean") {
      throw new Error(`${pfx}.baseline_identical must be a boolean or null.`);
    }
    if (c.baseline_identical === false && c.passed === true) {
      throw new Error(`${pfx}.passed cannot be true when baseline_identical is false.`);
    }
    return {
      id: c.id,
      passed: c.passed,
      failures: [...c.failures],
      framing_errors: c.framing_errors,
      signature_errors: c.signature_errors,
      unknown_msgid_count: c.unknown_msgid_count,
      total_decisions: c.total_decisions,
      passed_decisions: c.passed_decisions,
      clamped_decisions: c.clamped_decisions,
      escalated_decisions: c.escalated_decisions,
      reason_counts: copyNonNegIntMap(c.reason_counts, `${pfx}.reason_counts`),
      baseline_identical: c.baseline_identical,
    };
  });
  if (actualPassed !== obj.passed_cases || actualFailed !== obj.failed_cases) {
    throw new Error("gate passed_cases/failed_cases do not match cases[i].passed outcomes.");
  }
  if (obj.passed !== (actualFailed === 0)) {
    throw new Error("gate.passed contradicts actual case pass/fail counts.");
  }
  return {
    kind: "gate",
    schema: GATE_SCHEMA,
    data: {
      schema: GATE_SCHEMA,
      synthetic: obj.synthetic,
      flight_ready: false,
      passed: obj.passed,
      total_cases: obj.total_cases,
      passed_cases: obj.passed_cases,
      failed_cases: obj.failed_cases,
      cases,
    },
  };
}

export function classifyAuditPayload(obj) {
  checkTreeSafety(obj, "root");
  const schema = obj.schema;
  if (schema === AUDIT_SCHEMA) return validateAudit(obj);
  if (schema === INSPECT_SCHEMA) return validateInspect(obj);
  if (schema === DIFF_SCHEMA) return validateDiff(obj);
  if (schema === GATE_SCHEMA) return validateGate(obj);
  throw new Error(
    `Unsupported schema "${escapeSegment(schema)}". Expected ${AUDIT_SCHEMA}, ${INSPECT_SCHEMA}, ${DIFF_SCHEMA}, or ${GATE_SCHEMA}.`,
  );
}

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
