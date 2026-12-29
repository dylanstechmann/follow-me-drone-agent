import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as auditSchema from "../../site/assets/audit-schema.js";
import * as auditFiles from "../../site/assets/audit-files.js";
import {
  AUDIT_SCHEMA,
  DIFF_SCHEMA,
  FILTERED_DECISIONS_EXPORT_SCHEMA,
  FORBIDDEN_KEYS,
  GATE_SCHEMA,
  INSPECT_SCHEMA,
  MAX_AUDIT_FILE_BYTES,
  MAX_JSON_DEPTH,
  POLICY_GATE_EXPORT_SCHEMA,
  auditDiffDownloadName,
  auditFileSelection,
  auditFilteredDownloadName,
  classifyAuditPayload,
  compareAuditSummaries,
  computeAltitudeScale,
  createInspectParameterFilter,
  createReasonDeltaFilter,
  filterAuditDecisions,
  filterDecisionDivergences,
  filterInspectParameters,
  filterInspectStatustexts,
  filterPolicyGateCases,
  filterReasonCountDeltas,
  fmtBoundNum,
  formatBlackboxDiffCommand,
  formatTelemetryBoundsSummary,
  neutralizeCsvFormula,
  parseStrictAuditText,
  policyGateDownloadName,
  scanStrictJson,
  serializeAuditDiffForExport,
  serializeFilteredDecisionsCsv,
  serializeFilteredDecisionsJson,
  serializePolicyGateCasesCsv,
  serializePolicyGateCasesJson,
  tallyRetainedReasons,
} from "../../site/assets/audit-files.js";
import { sanitizeDownloadStem } from "../../site/assets/common.js";

const mkFile = (name, size = 128) => ({ name, size });

function makeDecision(seq, overrides = {}) {
  return {
    seq,
    timestamp_s: seq * 0.5,
    pose_en_m: { east_m: seq * 1.0, north_m: seq * 0.5, heading_deg: 15.0 },
    altitude_m: 5.0,
    raw_command: { yaw: 0.0, forward: 0.5, climb: 0.0 },
    safe_command: { yaw: 0.0, forward: 0.5, climb: 0.0 },
    clamped: false,
    kill_latched: false,
    reasons: [],
    ...overrides,
  };
}

function makeAudit(overrides = {}) {
  return {
    schema: AUDIT_SCHEMA,
    synthetic: true,
    flight_ready: false,
    record_decisions: true,
    max_decision_log: 10000,
    total_decisions: 2,
    retained_decisions: 2,
    dropped_decisions: 0,
    clamped_decisions: 1,
    passed_decisions: 1,
    kill_latched_decisions: 0,
    reason_counts: { autopilot_non_guided: 1 },
    escalation: {
      kill_latched: false,
      kill_cause: null,
      rtl_requested: false,
      land_requested: false,
      escalation_attempts: 0,
      escalation_confirmed: false,
      escalation_exhausted: false,
      escalation_last_ack_result: null,
    },
    decisions: [
      makeDecision(1),
      makeDecision(2, {
        safe_command: { yaw: 0.0, forward: 0.0, climb: 0.0 },
        clamped: true,
        reasons: ["autopilot_non_guided"],
      }),
    ],
    ...overrides,
  };
}

function makeInspect(overrides = {}) {
  return {
    schema: INSPECT_SCHEMA,
    synthetic: true,
    flight_ready: false,
    capture_metadata: { scenario: "synthetic_demo" },
    wire_summary: {
      frame_count: 10,
      inbound_count: 10,
      outbound_count: 0,
      first_t_s: 0.0,
      last_t_s: 2.0,
      duration_s: 2.0,
      mavlink_v2_packets: 10,
      mavlink_v1_packets: 0,
      signed_packets: 0,
      unsigned_packets: 10,
      malformed_packets: 0,
      known_msgids: { HEARTBEAT: { msgid: 0, count: 5 } },
      unknown_msgids: {},
    },
    adapter_diagnostics: {
      frames_decoded: 10,
      frames_signed_verified: 0,
      frames_filtered: 0,
      frames_dropped_stale: 0,
      frames_duplicate: 0,
      frames_seq_restarts: 0,
      framing_error_count: 0,
      signature_error_count: 0,
      unknown_msgid_count: 0,
      wire_seq_gap_count: 0,
      wire_seq_gap_frames: 0,
      statustext_incomplete_dropped: 0,
      heartbeat_count: 5,
      manual_kill_latched: false,
      manual_kill_cause: null,
      autopilot_state: {
        armed: true,
        base_mode: 137,
        custom_mode: 4,
        guided_ready: true,
        system_status: 4,
      },
    },
    autopilot_version: {
      fw_version: "4.6.3-dev",
      fw_type: 255,
      flight_custom_version_hex: "0000000000000000",
      capabilities: 3,
    },
    parameters: {
      FENCE_ENABLE: { value: 1.0, type: 9, index: 0, count: 1 },
    },
    statustexts: [{ t_s: 0.5, severity: 6, text: "Synthetic hover ready", chunk_count: 1 }],
    statustexts_truncated: false,
    telemetry_bounds: {
      altitude_m: { min: 5.0, max: 6.0 },
      groundspeed_mps: { min: 0.0, max: 2.5 },
      airspeed_mps: null,
      battery_voltage_v: { min: 15.8, max: 16.0 },
      battery_remaining_pct: { min: 88, max: 92 },
      board_voltage_v: { min: 4.95, max: 5.02 },
      max_vibration_mps2: 3.2,
      max_tilt_deg: 8.5,
      min_gps_satellites: null,
      max_gps_hdop: null,
      max_gps_h_acc_m: null,
      max_ekf_variance: 0.12,
      ekf_unhealthy_samples: 0,
      fence_breach_samples: 0,
      max_servo_raw_us: 1940,
      nav_max_xtrack_error_m: 0.4,
      system_time_max_rollback_ms: 0,
      system_time_rollback_count: 0,
    },
    privacy: {
      contains_global_position_frames: false,
      stripped_global_position_frames: 0,
      redacted_metadata_geo_keys: 0,
      audit_output_geo_free: true,
    },
    ...overrides,
  };
}

function makeDiff(overrides = {}) {
  return {
    schema: DIFF_SCHEMA,
    synthetic: true,
    flight_ready: false,
    float_tol: 1e-6,
    identical: false,
    record_decisions_change: null,
    totals_delta: {
      total_decisions: { before: 2, after: 2, delta: 0 },
      retained_decisions: { before: 2, after: 2, delta: 0 },
      dropped_decisions: { before: 0, after: 0, delta: 0 },
      clamped_decisions: { before: 1, after: 2, delta: 1 },
      passed_decisions: { before: 1, after: 0, delta: -1 },
      kill_latched_decisions: { before: 0, after: 0, delta: 0 },
    },
    reason_count_deltas: {
      autopilot_non_guided: { before: 1, after: 1, delta: 0 },
      board_voltage_low: { before: 0, after: 1, delta: 1 },
    },
    added_reasons: ["board_voltage_low"],
    removed_reasons: [],
    escalation_changes: {},
    decision_comparison: {
      status: "both_present",
      before_count: 2,
      after_count: 2,
      compared_steps: 2,
      matching_steps: 1,
      divergent_steps: 1,
      first_divergence: {
        index: 0,
        kind: "mismatch",
        fields: ["clamped", "reasons", "safe_command"],
        before: {
          seq: 1,
          timestamp_s: 0.5,
          clamped: false,
          kill_latched: false,
          reasons: [],
          safe_command: { yaw: 0, forward: 0.5, climb: 0 },
        },
        after: {
          seq: 1,
          timestamp_s: 0.5,
          clamped: true,
          kill_latched: false,
          reasons: ["board_voltage_low"],
          safe_command: { yaw: 0, forward: 0, climb: 0 },
        },
      },
      divergences: [
        {
          index: 0,
          kind: "mismatch",
          fields: ["clamped", "reasons", "safe_command"],
          before: {
            seq: 1,
            timestamp_s: 0.5,
            clamped: false,
            kill_latched: false,
            reasons: [],
            safe_command: { yaw: 0, forward: 0.5, climb: 0 },
          },
          after: {
            seq: 1,
            timestamp_s: 0.5,
            clamped: true,
            kill_latched: false,
            reasons: ["board_voltage_low"],
            safe_command: { yaw: 0, forward: 0, climb: 0 },
          },
        },
      ],
      divergences_truncated: false,
    },
    ...overrides,
  };
}

function makeGate(overrides = {}) {
  return {
    schema: GATE_SCHEMA,
    synthetic: true,
    flight_ready: false,
    passed: true,
    total_cases: 1,
    passed_cases: 1,
    failed_cases: 0,
    cases: [
      {
        id: "nominal_hover",
        passed: true,
        failures: [],
        framing_errors: 0,
        signature_errors: 0,
        unknown_msgid_count: 0,
        total_decisions: 2,
        passed_decisions: 1,
        clamped_decisions: 1,
        escalated_decisions: 0,
        reason_counts: { autopilot_non_guided: 1 },
        baseline_identical: true,
      },
    ],
    ...overrides,
  };
}

test("constants match strict Wave 16 contract", () => {
  assert.equal(MAX_AUDIT_FILE_BYTES, 16 * 1024 * 1024);
  assert.equal(MAX_JSON_DEPTH, 256);
  for (const key of ["lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg", "uid", "uid2", "time_unix_usec"]) {
    assert.ok(FORBIDDEN_KEYS.has(key), `missing forbidden key ${key}`);
  }
});

test("auditFileSelection validates 1..2 .json files under 16 MB before reading bytes", () => {
  assert.equal(auditFileSelection([]), null);
  assert.deepEqual(auditFileSelection([mkFile("audit.json")]), { count: 1, mode: "single" });
  assert.deepEqual(auditFileSelection([mkFile("a.JSON"), mkFile("b.json", MAX_AUDIT_FILE_BYTES)]), {
    count: 2,
    mode: "compare",
  });
  assert.throws(() => auditFileSelection([mkFile("a.json"), mkFile("b.json"), mkFile("c.json")]), /one or two/i);
  assert.throws(() => auditFileSelection([mkFile("track.gpx")]), /\.json/i);
  assert.throws(() => auditFileSelection([mkFile("huge.json", MAX_AUDIT_FILE_BYTES + 1)]), /16 MB/i);
});

test("parseStrictAuditText rejects malformed, non-object, overflow, deep > 256, and forbidden geo/privacy keys", () => {
  assert.deepEqual(parseStrictAuditText('{"ok": 1}'), { ok: 1 });
  assert.throws(() => parseStrictAuditText("{"), /JSON/i);
  assert.throws(() => parseStrictAuditText("[]"), /object/i);
  assert.throws(() => parseStrictAuditText("123"), /object/i);
  assert.throws(() => parseStrictAuditText('{"x": 1e400}'), /finite/i);

  // Depth > 256 rejected iteratively without stack overflow
  const deep = '{"a":'.repeat(270) + "1" + "}".repeat(270);
  assert.throws(() => parseStrictAuditText(deep), /depth/i);

  // Every forbidden geo + privacy key rejected case-insensitively and when nested
  for (const key of ["lat", "LON", "Latitude", "longitude", "lat_deg", "Lon_Deg", "uid", "UID2", "Time_Unix_Usec"]) {
    assert.throws(() => parseStrictAuditText(JSON.stringify({ nested: [{ [key]: 1 }] })), /forbidden/i);
  }
});

test("classifyAuditPayload validates all 4 supported schemas and rejects broken invariants", () => {
  const cAudit = classifyAuditPayload(makeAudit());
  assert.equal(cAudit.kind, "audit");
  assert.equal(cAudit.escalatedDecisions, 0);
  assert.equal(cAudit.escalatedExact, true);
  assert.equal(Object.getPrototypeOf(cAudit.data.reason_counts), null);

  // Summary-only audit with kill_latched + RTL reason
  const summaryOnly = makeAudit({
    total_decisions: 3,
    retained_decisions: 3,
    clamped_decisions: 2,
    passed_decisions: 1,
    kill_latched_decisions: 1,
    reason_counts: { manual_kill_latched: 1, mission_rtl_requested: 1 },
  });
  delete summaryOnly.decisions;
  const cSummary = classifyAuditPayload(summaryOnly);
  assert.equal(cSummary.kind, "audit");
  assert.equal(cSummary.escalatedDecisions, 2);
  assert.equal(cSummary.escalatedExact, false);

  // Reject broken audit invariants
  for (const bad of [
    makeAudit({ flight_ready: true }),
    makeAudit({ passed_decisions: 2 }), // clamped + passed != total
    makeAudit({ dropped_decisions: 1 }), // retained + dropped != total
    makeAudit({ max_decision_log: 1 }), // retained > max_decision_log
    makeAudit({ total_decisions: 3, retained_decisions: 2, dropped_decisions: 1, passed_decisions: 2 }), // dropped > 0 && retained != max_decision_log
    makeAudit({ kill_latched_decisions: 2 }), // kill_latched > clamped
    makeAudit({ record_decisions: false }), // record_decisions=false with total > 0
    makeAudit({ decisions: [makeDecision(1)] }), // decisions.length != retained
    makeAudit({ decisions: [makeDecision(2), makeDecision(2)] }), // non-increasing seq
    makeAudit({ extra_field: 1 }),
  ]) {
    assert.throws(() => classifyAuditPayload(bad));
  }

  // Prototype pollution safety on reason_counts
  const protoAudit = parseStrictAuditText(
    JSON.stringify(makeAudit()).replace('"autopilot_non_guided":1', '"__proto__":1,"constructor":2'),
  );
  const cProto = classifyAuditPayload(protoAudit);
  assert.equal(Object.getPrototypeOf(cProto.data.reason_counts), null);
  assert.equal(cProto.data.reason_counts["__proto__"], 1);
  assert.equal(({}).polluted, undefined);

  // Inspect schema
  const cInspect = classifyAuditPayload(makeInspect());
  assert.equal(cInspect.kind, "inspect");
  assert.equal(Object.getPrototypeOf(cInspect.data.wire_summary.known_msgids), null);
  assert.throws(() => classifyAuditPayload(makeInspect({ flight_ready: true })));
  assert.throws(() => classifyAuditPayload(makeInspect({ privacy: { ...makeInspect().privacy, audit_output_geo_free: false } })));

  // Diff schema
  const cDiff = classifyAuditPayload(makeDiff());
  assert.equal(cDiff.kind, "diff");
  assert.throws(() => classifyAuditPayload(makeDiff({ flight_ready: true })));
  assert.throws(() =>
    classifyAuditPayload(
      makeDiff({
        totals_delta: {
          ...makeDiff().totals_delta,
          clamped_decisions: { before: 1, after: 2, delta: 99 },
        },
      }),
    ),
  );

  // Gate schema
  const cGate = classifyAuditPayload(makeGate());
  assert.equal(cGate.kind, "gate");
  assert.throws(() => classifyAuditPayload(makeGate({ flight_ready: true })));
  assert.throws(() => classifyAuditPayload(makeGate({ passed: false })));
  assert.throws(() => classifyAuditPayload(makeGate({ passed_cases: 0 })));
  assert.throws(() =>
    classifyAuditPayload(
      makeGate({
        cases: [{ ...makeGate().cases[0], escalated_decisions: 2 }],
      }),
    ),
  );

  // Unknown schema
  assert.throws(() => classifyAuditPayload({ schema: "unknown/1", flight_ready: false }), /Unsupported schema/i);
});

test("compareAuditSummaries diffs two local audits and formatBlackboxDiffCommand sanitizes names", () => {
  const a = makeAudit();
  const b = makeAudit({
    clamped_decisions: 2,
    passed_decisions: 0,
    reason_counts: { autopilot_non_guided: 1, servo_output_saturated: 1 },
    decisions: [
      makeDecision(1, {
        safe_command: { yaw: 0, forward: 0, climb: 0 },
        clamped: true,
        reasons: ["servo_output_saturated"],
      }),
      makeDecision(2, {
        safe_command: { yaw: 0, forward: 0, climb: 0 },
        clamped: true,
        reasons: ["autopilot_non_guided"],
      }),
    ],
  });
  const same = compareAuditSummaries(a, a);
  assert.equal(same.identical, true);
  assert.equal(same.client_side_compare, true);
  assert.equal(same.flight_ready, false);

  const cmp = compareAuditSummaries(a, b);
  assert.equal(cmp.identical, false);
  assert.equal(cmp.totals_delta.clamped_decisions.delta, 1);
  assert.equal(cmp.totals_delta.passed_decisions.delta, -1);
  assert.deepEqual(cmp.added_reasons, ["servo_output_saturated"]);
  assert.equal(cmp.decision_comparison.divergent_steps, 1);

  const cmd = formatBlackboxDiffCommand("../dir/a;rm -rf.json", "b\n$(evil).json");
  assert.match(cmd, /^PYTHONPATH=src python3 -m follow_me\.blackbox diff [A-Za-z0-9._-]+ [A-Za-z0-9._-]+ --fail-on-diff --json$/);
  assert.equal(cmd.includes(";"), false);
  assert.equal(cmd.includes("$("), false);
});

test("I-3: pre-JSON.parse iterative scanner rejects duplicate keys, escaped/shadowed geo keys, and 5000-deep JSON", () => {
  // Duplicate keys (including flight_ready and __proto__)
  assert.throws(() => parseStrictAuditText('{"a": 1, "a": 2}'), /duplicate/i);
  assert.throws(() => parseStrictAuditText('{"__proto__": 1, "__proto__": 2}'), /duplicate/i);
  assert.throws(
    () => parseStrictAuditText('{"schema": "follow-me-safety-audit/1", "flight_ready": true, "flight_ready": false}'),
    /duplicate/i,
  );

  // Shadowed/escaped forbidden geo & privacy keys caught before JSON.parse collapses them
  assert.throws(() => parseStrictAuditText('{"lat": 26.3, "lat": 26.4}'), /forbidden/i);
  assert.throws(() => parseStrictAuditText('{"\\u006cat": 26.3}'), /forbidden/i);
  assert.throws(() => parseStrictAuditText('{"ok": {"\\u0075id": 1, "ok": 2}}'), /forbidden/i);

  // 5000-deep JSON fails cleanly on depth limit (never V8 stack overflow RangeError)
  const deep5000 = '{"a":'.repeat(5000) + "1" + "}".repeat(5000);
  assert.throws(() => parseStrictAuditText(deep5000), (err) => {
    assert.ok(!(err instanceof RangeError), `must not throw RangeError: ${err}`);
    assert.match(err.message, /depth/i);
    return true;
  });

  // Exact depth-256 boundary: 256 nested objects around empty {} succeeds; leaf at 257 fails
  const atLimit = '{"k":'.repeat(256) + "{}" + "}".repeat(256);
  assert.doesNotThrow(() => parseStrictAuditText(atLimit));
  const overLimitLeaf = '{"k":'.repeat(256) + '{"leaf":1}' + "}".repeat(256);
  assert.throws(() => parseStrictAuditText(overLimitLeaf), /depth/i);
});

test("I-4 & M-1..M-3: strict diff/gate verdict reconciliation, inspect invariants, ring-buffer escalatedExact, and floatTol validation", () => {
  // I-4: Diff verdict & count spoofing rejected
  const d = makeDiff();
  const identicalDiff = makeDiff({
    identical: true,
    totals_delta: {
      total_decisions: { before: 2, after: 2, delta: 0 },
      retained_decisions: { before: 2, after: 2, delta: 0 },
      dropped_decisions: { before: 0, after: 0, delta: 0 },
      clamped_decisions: { before: 1, after: 1, delta: 0 },
      passed_decisions: { before: 1, after: 1, delta: 0 },
      kill_latched_decisions: { before: 0, after: 0, delta: 0 },
    },
    reason_count_deltas: { autopilot_non_guided: { before: 1, after: 1, delta: 0 } },
    added_reasons: [],
    removed_reasons: [],
    decision_comparison: {
      status: "both_present",
      before_count: 2,
      after_count: 2,
      compared_steps: 2,
      matching_steps: 2,
      divergent_steps: 0,
      first_divergence: null,
      divergences: [],
      divergences_truncated: false,
    },
  });
  assert.equal(classifyAuditPayload(identicalDiff).kind, "diff");

  for (const badDiff of [
    // Spoofed identical=true on divergent diff
    makeDiff({ identical: true }),
    // Spoofed identical=false on identical diff
    { ...identicalDiff, identical: false },
    // compared_steps != min(before_count, after_count)
    makeDiff({ decision_comparison: { ...d.decision_comparison, compared_steps: 1 } }),
    // matching + divergent != max(before_count, after_count)
    makeDiff({ decision_comparison: { ...d.decision_comparison, matching_steps: 0 } }),
    // divergences.length != divergent_steps when !divergences_truncated
    makeDiff({ decision_comparison: { ...d.decision_comparison, divergences: [], first_divergence: null } }),
    // divergences_truncated=true with divergences.length == divergent_steps
    makeDiff({ decision_comparison: { ...d.decision_comparison, divergences_truncated: true } }),
    // neither_present with non-zero compared_steps
    {
      ...identicalDiff,
      decision_comparison: {
        status: "neither_present",
        before_count: null,
        after_count: null,
        compared_steps: 1,
        matching_steps: 0,
        divergent_steps: 0,
        first_divergence: null,
        divergences: [],
        divergences_truncated: false,
      },
    },
    // Bad divergence kind
    makeDiff({
      decision_comparison: {
        ...d.decision_comparison,
        divergences: [{ ...d.decision_comparison.divergences[0], kind: "spoofed" }],
      },
    }),
    // Bad snap.seq == 0
    makeDiff({
      decision_comparison: {
        ...d.decision_comparison,
        divergences: [
          {
            ...d.decision_comparison.divergences[0],
            before: { ...d.decision_comparison.divergences[0].before, seq: 0 },
          },
        ],
      },
    }),
    // Unknown escalation_changes key
    makeDiff({ escalation_changes: { bogus: { before: false, after: true } } }),
    // No-op escalation_changes entry
    makeDiff({ escalation_changes: { kill_latched: { before: false, after: false } } }),
    // Spoofed added_reasons
    makeDiff({ added_reasons: [] }),
    // Unexpected root key
    makeDiff({ extra_diff_key: 1 }),
  ]) {
    assert.throws(() => classifyAuditPayload(badDiff));
  }

  // I-4: Gate bounds, duplicate IDs, actual passed/failed count reconciliation, unexpected keys
  const baseCase = makeGate().cases[0];
  const failCase = { ...baseCase, id: "fail_case", passed: false, failures: ["bad"] };
  for (const badGate of [
    makeGate({ total_cases: 0, passed_cases: 0, failed_cases: 0, cases: [] }),
    makeGate({
      total_cases: 33,
      passed_cases: 33,
      failed_cases: 0,
      cases: Array.from({ length: 33 }, (_, i) => ({ ...baseCase, id: `c${i}` })),
    }),
    makeGate({ total_cases: 2, passed_cases: 2, failed_cases: 0, cases: [baseCase, baseCase] }),
    // Spoofed passed_cases=2 when 1 case actually failed!
    makeGate({ total_cases: 2, passed_cases: 2, failed_cases: 0, passed: true, cases: [baseCase, failCase] }),
    makeGate({ extra_gate_key: 1 }),
    makeGate({ cases: [{ ...baseCase, extra_case_key: 1 }] }),
  ]) {
    assert.throws(() => classifyAuditPayload(badGate));
  }

  // M-1: Ring-buffer audit with dropped_decisions > 0 marks escalatedExact=false
  const droppedAudit = makeAudit({
    max_decision_log: 2,
    total_decisions: 4,
    retained_decisions: 2,
    dropped_decisions: 2,
    clamped_decisions: 2,
    passed_decisions: 2,
    kill_latched_decisions: 1,
    decisions: [
      makeDecision(3, { clamped: true, reasons: ["autopilot_non_guided"] }),
      makeDecision(4),
    ],
  });
  const cDropped = classifyAuditPayload(droppedAudit);
  assert.equal(cDropped.escalatedExact, false);

  // M-2: Inspect fractional capabilities, frame/packet conservation, and missing telemetry_bounds keys rejected
  const insp = makeInspect();
  for (const badInsp of [
    makeInspect({ autopilot_version: { ...insp.autopilot_version, capabilities: 3.14 } }),
    makeInspect({ wire_summary: { ...insp.wire_summary, inbound_count: 9, outbound_count: 0 } }),
    makeInspect({ wire_summary: { ...insp.wire_summary, signed_packets: 1, unsigned_packets: 10 } }),
    makeInspect({ telemetry_bounds: { ...insp.telemetry_bounds, ekf_unhealthy_samples: undefined } }),
  ]) {
    assert.throws(() => classifyAuditPayload(badInsp));
  }

  // M-3: compareAuditSummaries validates floatTol
  const a = makeAudit();
  for (const badTol of [NaN, -1, Infinity, "0"]) {
    assert.throws(() => compareAuditSummaries(a, a, badTol), /floatTol/i);
  }
});

test("Wave 17 A3 (R2 minors): validateDiff bounds/own-keys, validateGate baseline_identical, scanStrictJson args, and altitude plot overflow guard", () => {
  const snapA = {
    seq: 1,
    timestamp_s: 0.5,
    clamped: false,
    kill_latched: false,
    reasons: [],
    safe_command: { yaw: 0, forward: 0.5, climb: 0 },
  };
  const snapB = {
    seq: 1,
    timestamp_s: 0.5,
    clamped: true,
    kill_latched: false,
    reasons: ["board_voltage_low"],
    safe_command: { yaw: 0, forward: 0, climb: 0 },
  };

  // Valid length_mismatch diffs (before longer, and after longer) pass
  const lenBeforeLonger = makeDiff({
    decision_comparison: {
      status: "both_present",
      before_count: 3,
      after_count: 2,
      compared_steps: 2,
      matching_steps: 2,
      divergent_steps: 1,
      first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null },
      divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null }],
      divergences_truncated: false,
    },
  });
  assert.equal(classifyAuditPayload(lenBeforeLonger).kind, "diff");

  const lenAfterLonger = makeDiff({
    decision_comparison: {
      status: "both_present",
      before_count: 2,
      after_count: 3,
      compared_steps: 2,
      matching_steps: 2,
      divergent_steps: 1,
      first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: snapB },
      divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: snapB }],
      divergences_truncated: false,
    },
  });
  assert.equal(classifyAuditPayload(lenAfterLonger).kind, "diff");

  // 1. validateDiff: matching_steps > compared_steps rejected; missing own before/after rejected;
  //    mismatch requires both non-null & index < compared_steps; length_mismatch requires XOR matching longer side & index in [compared_steps, max)
  const missingAfter = { index: 0, kind: "mismatch", fields: ["clamped"], before: snapA };
  const missingBefore = { index: 2, kind: "length_mismatch", fields: ["decision_count"], after: snapB };
  for (const badDiff of [
    // matching_steps (3) > compared_steps (2) even though matching + divergent == max(4, 2)
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 4,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 3,
        divergent_steps: 1,
        first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null },
        divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null }],
        divergences_truncated: false,
      },
    }),
    // Missing own "after" property on mismatch
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 2,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 1,
        divergent_steps: 1,
        first_divergence: missingAfter,
        divergences: [missingAfter],
        divergences_truncated: false,
      },
    }),
    // Missing own "before" property on length_mismatch
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 2,
        after_count: 3,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: missingBefore,
        divergences: [missingBefore],
        divergences_truncated: false,
      },
    }),
    // mismatch with null side
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 2,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 1,
        divergent_steps: 1,
        first_divergence: { index: 0, kind: "mismatch", fields: ["clamped"], before: snapA, after: null },
        divergences: [{ index: 0, kind: "mismatch", fields: ["clamped"], before: snapA, after: null }],
        divergences_truncated: false,
      },
    }),
    // mismatch with index >= compared_steps
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 2,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 1,
        divergent_steps: 1,
        first_divergence: { index: 2, kind: "mismatch", fields: ["clamped"], before: snapA, after: snapB },
        divergences: [{ index: 2, kind: "mismatch", fields: ["clamped"], before: snapA, after: snapB }],
        divergences_truncated: false,
      },
    }),
    // length_mismatch with both non-null
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 3,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: snapB },
        divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: snapB }],
        divergences_truncated: false,
      },
    }),
    // length_mismatch with both null
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 3,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: null },
        divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: null }],
        divergences_truncated: false,
      },
    }),
    // length_mismatch with wrong side populated (before longer, but after populated)
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 3,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: { index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: snapB },
        divergences: [{ index: 2, kind: "length_mismatch", fields: ["decision_count"], before: null, after: snapB }],
        divergences_truncated: false,
      },
    }),
    // length_mismatch with index < compared_steps
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 3,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: { index: 1, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null },
        divergences: [{ index: 1, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null }],
        divergences_truncated: false,
      },
    }),
    // length_mismatch with index >= max(before_count, after_count)
    makeDiff({
      decision_comparison: {
        status: "both_present",
        before_count: 3,
        after_count: 2,
        compared_steps: 2,
        matching_steps: 2,
        divergent_steps: 1,
        first_divergence: { index: 3, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null },
        divergences: [{ index: 3, kind: "length_mismatch", fields: ["decision_count"], before: snapA, after: null }],
        divergences_truncated: false,
      },
    }),
  ]) {
    assert.throws(() => classifyAuditPayload(badDiff));
  }

  // 2. validateGate: reject baseline_identical === false && passed === true
  const baseCase = makeGate().cases[0];
  assert.throws(
    () => classifyAuditPayload(makeGate({ cases: [{ ...baseCase, passed: true, failures: [], baseline_identical: false }] })),
    /baseline_identical/i,
  );
  // Failing case with baseline_identical === false is valid
  assert.equal(
    classifyAuditPayload(
      makeGate({
        passed: false,
        passed_cases: 0,
        failed_cases: 1,
        cases: [{ ...baseCase, passed: false, failures: ["baseline mismatch"], baseline_identical: false }],
      }),
    ).kind,
    "gate",
  );

  // 3. scanStrictJson: guard direct calls with non-string text or invalid maxDepth
  for (const badText of [null, undefined, 123, {}, []]) {
    assert.throws(() => scanStrictJson(badText), /empty/i);
  }
  for (const badDepth of [0, -1, 1.5, NaN, Infinity, "10", null, Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => scanStrictJson("{}", badDepth), /maxDepth/i);
  }
  assert.doesNotThrow(() => scanStrictJson("{}", 1));

  // 4. computeAltitudeScale fails closed (null) on overflowing span and stays finite for near-MAX_VALUE finite spans
  assert.equal(computeAltitudeScale(-Number.MAX_VALUE, Number.MAX_VALUE), null);

  const extremeScale = computeAltitudeScale(0, Number.MAX_VALUE * 0.8);
  assert.ok(extremeScale !== null);
  assert.equal(extremeScale.baseAlt, 0);
  assert.equal(Number.isFinite(extremeScale.spanAlt), true);
  assert.ok(extremeScale.ticks.length === 3 && extremeScale.ticks.every(Number.isFinite));

  const normalScale = computeAltitudeScale(2, 10);
  assert.ok(normalScale !== null);
  assert.equal(normalScale.baseAlt, 2);
  assert.ok(normalScale.spanAlt > 8 && Number.isFinite(normalScale.spanAlt));
  assert.equal(normalScale.ticks[0], 2);

  assert.equal(computeAltitudeScale(NaN, 10), null);
  assert.equal(computeAltitudeScale(0, Infinity), null);
});

test("Wave 18 optional 6 telemetry_bounds keys preserve Wave 15-17 18-key inspect compatibility and validate strictly", () => {
  // 1. Wave 15-17 18-key inspect JSON stays 100% valid with none of the 6 optional keys present
  const legacy = makeInspect();
  const resLegacy = classifyAuditPayload(legacy);
  assert.equal(resLegacy.kind, "inspect");
  assert.equal(Object.hasOwn(resLegacy.data.telemetry_bounds, "imu_max_accel_g"), false);
  assert.equal(Object.hasOwn(resLegacy.data.telemetry_bounds, "sys_status_unhealthy_samples"), false);

  // 2. Wave 18 24-key inspect JSON validates cleanly with populated values
  const w18 = makeInspect();
  w18.telemetry_bounds = {
    ...w18.telemetry_bounds,
    imu_max_accel_g: 1.45,
    baro_pressure_hpa: { min: 980.5, max: 1013.25 },
    ahrs_max_error_rp: 0.04,
    attitude_target_max_thrust: 0.62,
    rc_max_stick_deflection_us: 250,
    sys_status_unhealthy_samples: 2,
  };
  const resW18 = classifyAuditPayload(w18);
  assert.equal(resW18.kind, "inspect");
  assert.equal(resW18.data.telemetry_bounds.imu_max_accel_g, 1.45);
  assert.deepEqual(resW18.data.telemetry_bounds.baro_pressure_hpa, { min: 980.5, max: 1013.25 });
  assert.equal(resW18.data.telemetry_bounds.ahrs_max_error_rp, 0.04);
  assert.equal(resW18.data.telemetry_bounds.attitude_target_max_thrust, 0.62);
  assert.equal(resW18.data.telemetry_bounds.rc_max_stick_deflection_us, 250);
  assert.equal(resW18.data.telemetry_bounds.sys_status_unhealthy_samples, 2);

  // 3. Wave 18 24-key inspect JSON with nullable fields = null and sys_status_unhealthy_samples = 0
  const w18Null = makeInspect();
  w18Null.telemetry_bounds = {
    ...w18Null.telemetry_bounds,
    imu_max_accel_g: null,
    baro_pressure_hpa: null,
    ahrs_max_error_rp: null,
    attitude_target_max_thrust: null,
    rc_max_stick_deflection_us: null,
    sys_status_unhealthy_samples: 0,
  };
  const resNull = classifyAuditPayload(w18Null);
  assert.equal(resNull.data.telemetry_bounds.imu_max_accel_g, null);
  assert.equal(resNull.data.telemetry_bounds.sys_status_unhealthy_samples, 0);

  // 4. Malformed values on any of the 6 optional keys are rejected fail-closed
  const badVariants = [
    { imu_max_accel_g: -0.1 },
    { imu_max_accel_g: "1.0" },
    { baro_pressure_hpa: { min: 1020.0, max: 1000.0 } },
    { baro_pressure_hpa: 1013.0 },
    { ahrs_max_error_rp: -0.01 },
    { ahrs_max_error_rp: "0.1" },
    { attitude_target_max_thrust: "0.5" },
    { rc_max_stick_deflection_us: -1 },
    { rc_max_stick_deflection_us: 12.5 },
    { sys_status_unhealthy_samples: null },
    { sys_status_unhealthy_samples: -1 },
    { sys_status_unhealthy_samples: true },
  ];
  for (const patch of badVariants) {
    const bad = makeInspect();
    bad.telemetry_bounds = { ...bad.telemetry_bounds, ...patch };
    assert.throws(() => classifyAuditPayload(bad), `expected rejection for ${JSON.stringify(patch)}`);
  }
});

test("Wave 19 optional max_attitude_tracking_error_deg preserves Wave 15-18 compatibility and validates 0..180", () => {
  // 1. Wave 15-18 inspect JSON without max_attitude_tracking_error_deg stays valid
  const legacy = makeInspect();
  const resLegacy = classifyAuditPayload(legacy);
  assert.equal(resLegacy.kind, "inspect");
  assert.equal(Object.hasOwn(resLegacy.data.telemetry_bounds, "max_attitude_tracking_error_deg"), false);

  // 2. Valid boundary values (0, 14.5, 180, null) pass
  for (const goodVal of [0, 14.5, 180, null]) {
    const w19 = makeInspect();
    w19.telemetry_bounds = { ...w19.telemetry_bounds, max_attitude_tracking_error_deg: goodVal };
    const res = classifyAuditPayload(w19);
    assert.equal(res.kind, "inspect");
    assert.equal(res.data.telemetry_bounds.max_attitude_tracking_error_deg, goodVal);
  }

  // 3. Out-of-range or non-numeric values fail closed
  for (const badVal of [-0.01, 180.01, NaN, Infinity, -Infinity, "15", true, false, {}]) {
    const bad = makeInspect();
    bad.telemetry_bounds = { ...bad.telemetry_bounds, max_attitude_tracking_error_deg: badVal };
    assert.throws(() => classifyAuditPayload(bad), `expected rejection for ${String(badVal)}`);
  }
});

test("Wave 20: multi-case sweep gate payload validates strictly and audit.js wires Policy Gate example + wrap polish", () => {
  const sweepGate = {
    schema: GATE_SCHEMA,
    synthetic: true,
    flight_ready: false,
    passed: false,
    total_cases: 2,
    passed_cases: 1,
    failed_cases: 1,
    cases: [
      {
        id: "01_nominal",
        passed: true,
        failures: [],
        framing_errors: 0,
        signature_errors: 0,
        unknown_msgid_count: 0,
        total_decisions: 10,
        passed_decisions: 10,
        clamped_decisions: 0,
        escalated_decisions: 0,
        reason_counts: {},
        baseline_identical: true,
      },
      {
        id: "02_wind_authority_attitude_imu",
        passed: false,
        failures: ["forbidden reason 'attitude_tracking_error_high' observed (2)"],
        framing_errors: 0,
        signature_errors: 0,
        unknown_msgid_count: 0,
        total_decisions: 10,
        passed_decisions: 8,
        clamped_decisions: 2,
        escalated_decisions: 0,
        reason_counts: { attitude_tracking_error_high: 2, imu_accel_high: 1 },
        baseline_identical: false,
      },
    ],
  };
  const parsed = parseStrictAuditText(JSON.stringify(sweepGate));
  const classified = classifyAuditPayload(parsed);
  assert.equal(classified.kind, "gate");
  assert.equal(classified.data.total_cases, 2);
  assert.equal(classified.data.failed_cases, 1);

  const auditJsSrc = readFileSync(new URL("../../site/assets/audit.js", import.meta.url), "utf8");
  assert.ok(!/\bWave\s+\d+/i.test(auditJsSrc), "audit.js public UI labels must not leak internal wave jargon");
});

test("Wave 21 optional 5 redundancy/ESC telemetry_bounds validate strictly and keep Wave 15-20 compatibility", () => {
  const baseInspect = makeInspect();
  // Wave 15-20 payload without the 5 new keys stays valid
  const legacyRes = classifyAuditPayload(parseStrictAuditText(JSON.stringify(baseInspect)));
  assert.equal(legacyRes.kind, "inspect");
  assert.equal(Object.hasOwn(legacyRes.data.telemetry_bounds, "max_imu_disagreement_g"), false);

  // Null values accepted cleanly
  const withNulls = structuredClone(baseInspect);
  withNulls.telemetry_bounds.max_imu_disagreement_g = null;
  withNulls.telemetry_bounds.max_baro_discrepancy_hpa = null;
  withNulls.telemetry_bounds.max_esc_rpm = null;
  withNulls.telemetry_bounds.max_esc_rpm_imbalance_pct = null;
  withNulls.telemetry_bounds.max_esc_temp_c = null;
  const nullRes = classifyAuditPayload(parseStrictAuditText(JSON.stringify(withNulls)));
  assert.equal(nullRes.data.telemetry_bounds.max_esc_rpm, null);

  // Valid non-null bounds pass and preserve numeric values
  const withValues = structuredClone(baseInspect);
  withValues.telemetry_bounds.max_imu_disagreement_g = 0.41;
  withValues.telemetry_bounds.max_baro_discrepancy_hpa = 2.8;
  withValues.telemetry_bounds.max_esc_rpm = 6400;
  withValues.telemetry_bounds.max_esc_rpm_imbalance_pct = 24.5;
  withValues.telemetry_bounds.max_esc_temp_c = 35;
  const valRes = classifyAuditPayload(parseStrictAuditText(JSON.stringify(withValues)));
  assert.equal(valRes.data.telemetry_bounds.max_imu_disagreement_g, 0.41);
  assert.equal(valRes.data.telemetry_bounds.max_baro_discrepancy_hpa, 2.8);
  assert.equal(valRes.data.telemetry_bounds.max_esc_rpm, 6400);
  assert.equal(valRes.data.telemetry_bounds.max_esc_rpm_imbalance_pct, 24.5);
  assert.equal(valRes.data.telemetry_bounds.max_esc_temp_c, 35);

  // Out-of-range, fractional float, boolean, and wrong-type values rejected fail-closed
  for (const [k, badVal] of [
    ["max_imu_disagreement_g", -0.01],
    ["max_baro_discrepancy_hpa", -0.5],
    ["max_esc_rpm", -1],
    ["max_esc_rpm", 5000.5],
    ["max_esc_rpm", true],
    ["max_esc_rpm", false],
    ["max_esc_rpm_imbalance_pct", -0.1],
    ["max_esc_rpm_imbalance_pct", 100.1],
    ["max_esc_temp_c", -5],
    ["max_esc_temp_c", 42.5],
    ["max_esc_temp_c", true],
    ["max_esc_temp_c", false],
    ["max_esc_rpm", "5000"],
  ]) {
    const bad = structuredClone(baseInspect);
    bad.telemetry_bounds[k] = badVal;
    assert.throws(() => classifyAuditPayload(parseStrictAuditText(JSON.stringify(bad))), new RegExp(k));
  }

  // formatTelemetryBoundsSummary renders integer ESC bounds directly & omits absent optional keys
  const baseBounds = Object.fromEntries(formatTelemetryBoundsSummary(baseInspect.telemetry_bounds).map((e) => [e.label, e.value]));
  assert.equal(Object.hasOwn(baseBounds, "Max ESC RPM"), false);
  assert.equal(Object.hasOwn(baseBounds, "Max ESC temp"), false);

  const valBounds = Object.fromEntries(formatTelemetryBoundsSummary(valRes.data.telemetry_bounds).map((e) => [e.label, e.value]));
  assert.equal(valBounds["Max IMU1/2 disagreement"], "0.410 g");
  assert.equal(valBounds["Max Baro1/2 discrepancy"], "2.80 hPa");
  assert.equal(valBounds["Max ESC RPM"], "6400 RPM");
  assert.equal(valBounds["Max ESC RPM imbalance"], "24.5%");
  assert.equal(valBounds["Max ESC temp"], "35 °C");

  const auditJsSrc = readFileSync(new URL("../../site/assets/audit.js", import.meta.url), "utf8");
  assert.ok(!auditJsSrc.includes("innerHTML"), "audit.js must not use innerHTML");
  const auditHtmlSrc = readFileSync(new URL("../../site/audit.html", import.meta.url), "utf8");
  assert.ok(auditHtmlSrc.includes("39-message"), "audit.html must state 39-message");
  const indexHtmlSrc = readFileSync(new URL("../../site/index.html", import.meta.url), "utf8");
  assert.ok(indexHtmlSrc.includes("39-message capture summaries"), "index.html must state 39-message capture summaries");
  assert.ok(indexHtmlSrc.includes("twenty-one scenarios"), "index.html must state twenty-one scenarios");
});

test("Wave 22: serializeAuditDiffForExport round-trips fail-closed and auditDiffDownloadName rejects adversarial stems", () => {
  // 1. Round-trip identical and divergent 2-file compares into strict 12-key follow-me-safety-audit-diff/1
  const a = makeAudit();
  const b = makeAudit({
    clamped_decisions: 2,
    passed_decisions: 0,
    reason_counts: { autopilot_non_guided: 1, board_voltage_low: 1 },
    decisions: [
      makeDecision(1, {
        clamped: true,
        reasons: ["board_voltage_low"],
        safe_command: { yaw: 0.0, forward: 0.0, climb: 0.0 },
      }),
      makeDecision(2, {
        clamped: true,
        reasons: ["autopilot_non_guided"],
        safe_command: { yaw: 0.0, forward: 0.0, climb: 0.0 },
      }),
    ],
  });

  for (const [label, diffObj] of [
    ["identical", compareAuditSummaries(a, a)],
    ["divergent", compareAuditSummaries(a, b)],
  ]) {
    assert.equal(diffObj.client_side_compare, true);
    const exportedText = serializeAuditDiffForExport(diffObj);
    assert.ok(exportedText.endsWith("\n"), `${label}: export must end with newline`);
    const reparsed = parseStrictAuditText(exportedText);
    assert.equal(Object.hasOwn(reparsed, "client_side_compare"), false, `${label}: must omit client_side_compare`);
    assert.equal(Object.keys(reparsed).length, 12, `${label}: must emit exact 12 schema keys`);
    const classified = classifyAuditPayload(reparsed);
    assert.equal(classified.kind, "diff");
    assert.equal(classified.schema, DIFF_SCHEMA);
    assert.equal(classified.data.identical, diffObj.identical);
    assert.equal(classified.data.decision_comparison.divergent_steps, diffObj.decision_comparison.divergent_steps);
    assert.deepEqual(classified.data.added_reasons, diffObj.added_reasons);
    assert.deepEqual(classified.data.removed_reasons, diffObj.removed_reasons);
  }

  // 1b. Expanded serializeAuditDiffForExport round-trips: neither_present, presence_mismatch, length_mismatch, escalation_changes
  const summaryOnlyA = makeAudit();
  delete summaryOnlyA.decisions;
  const summaryOnlyB = makeAudit({
    clamped_decisions: 2,
    passed_decisions: 0,
    kill_latched_decisions: 1,
    reason_counts: { autopilot_non_guided: 1, mission_rtl_requested: 1 },
    escalation: {
      ...makeAudit().escalation,
      kill_latched: true,
      kill_cause: "manual_rc",
      rtl_requested: true,
      escalation_attempts: 2,
    },
  });
  delete summaryOnlyB.decisions;

  const extraRoundTrips = [
    ["neither_present", compareAuditSummaries(summaryOnlyA, summaryOnlyB), "neither_present"],
    ["presence_mismatch_a_only", compareAuditSummaries(a, summaryOnlyB), "presence_mismatch"],
    ["presence_mismatch_b_only", compareAuditSummaries(summaryOnlyA, b), "presence_mismatch"],
    [
      "length_mismatch_before_longer",
      compareAuditSummaries(
        makeAudit({
          total_decisions: 3,
          retained_decisions: 3,
          passed_decisions: 2,
          decisions: [makeDecision(1), makeDecision(2, { clamped: true, reasons: ["autopilot_non_guided"] }), makeDecision(3)],
        }),
        b,
      ),
      "both_present",
    ],
    [
      "length_mismatch_after_longer",
      compareAuditSummaries(
        a,
        makeAudit({
          total_decisions: 3,
          retained_decisions: 3,
          clamped_decisions: 2,
          passed_decisions: 1,
          kill_latched_decisions: 1,
          reason_counts: { autopilot_non_guided: 1, mission_rtl_requested: 1 },
          escalation: {
            ...makeAudit().escalation,
            rtl_requested: true,
            escalation_attempts: 1,
          },
          decisions: [
            makeDecision(1),
            makeDecision(2, { clamped: true, reasons: ["autopilot_non_guided"] }),
            makeDecision(3, { clamped: true, kill_latched: true, reasons: ["mission_rtl_requested"] }),
          ],
        }),
      ),
      "both_present",
    ],
  ];
  for (const [label, diffObj, wantDcStatus] of extraRoundTrips) {
    assert.equal(diffObj.decision_comparison.status, wantDcStatus, label);
    const exportedText = serializeAuditDiffForExport(diffObj);
    const reparsed = parseStrictAuditText(exportedText);
    assert.equal(Object.hasOwn(reparsed, "client_side_compare"), false, label);
    const classified = classifyAuditPayload(reparsed);
    assert.equal(classified.kind, "diff", label);
    assert.equal(classified.data.decision_comparison.status, wantDcStatus, label);
    assert.deepEqual(classified.data.escalation_changes, diffObj.escalation_changes, label);
  }

  // 2. Fail-closed rejections in serializeAuditDiffForExport (every case paired with anchored error regex)
  const validDiff = compareAuditSummaries(a, b);
  const missingKey = { ...validDiff };
  delete missingKey.identical;
  const ownProtoDiff = Object.assign(JSON.parse('{"__proto__":1}'), validDiff);

  for (const [label, badInput, expectedError] of [
    ["null", null, /^Cannot export diff: expected a plain diff object\.$/],
    ["undefined", undefined, /^Cannot export diff: expected a plain diff object\.$/],
    ["array", [], /^Cannot export diff: expected a plain diff object\.$/],
    ["string", "diff", /^Cannot export diff: expected a plain diff object\.$/],
    ["number", 123, /^Cannot export diff: expected a plain diff object\.$/],
    ["wrong_schema_audit", makeAudit(), /^Cannot export diff: unexpected key "record_decisions"\.$/],
    ["forbidden_lat", { ...validDiff, lat: 26.37 }, /^Forbidden geographic\/privacy key "lat" rejected at diff\.lat\.$/],
    ["extra_field", { ...validDiff, extra_field: 1 }, /^Cannot export diff: unexpected key "extra_field"\.$/],
    ["bad_client_side_compare", { ...validDiff, client_side_compare: "bogus" }, /^Cannot export diff: client_side_compare must be a boolean\.$/],
    ["flight_ready_true", { ...validDiff, flight_ready: true }, /^diff\.flight_ready must be false\.$/],
    ["contradictory_identical", { ...validDiff, identical: true }, /^diff\.identical \(true\) contradicts diff deltas\/divergences \(false\)\.$/],
    ["nan_float_tol", { ...validDiff, float_tol: Number.NaN }, /^Non-finite number at diff\.float_tol\.$/],
    [
      "forbidden_uid_reason",
      {
        ...validDiff,
        reason_count_deltas: {
          ...validDiff.reason_count_deltas,
          uid: { before: 0, after: 1, delta: 1 },
        },
      },
      /^Forbidden geographic\/privacy key "uid" rejected at diff\.reason_count_deltas\.uid\.$/,
    ],
    ["missing_identical", missingKey, /^Cannot export diff: missing required key "identical"\.$/],
    ["own_proto_key", ownProtoDiff, /^Cannot export diff: unexpected key "__proto__"\.$/],
  ]) {
    assert.throws(() => serializeAuditDiffForExport(badInput), { name: "Error", message: expectedError }, label);
  }

  // 3. auditDiffDownloadName: valid normalization + adversarial path/control/surrogate/Windows-reserved handling
  assert.equal(auditDiffDownloadName("before.json", "after.json"), "before-vs-after.diff.json");
  assert.equal(auditDiffDownloadName("run1.diff.json", "run2.json"), "run1-vs-run2.diff.json");
  assert.equal(auditDiffDownloadName("/etc/passwd/before.json", "C:\\tmp\\after.json"), "before-vs-after.diff.json");
  assert.equal(auditDiffDownloadName("..hidden.json", "--dash.json"), "hidden-vs-dash.diff.json");
  assert.equal(auditDiffDownloadName("a\x00\uD800b.json", "c\n\uDC00d.json"), "ab-vs-cd.diff.json");
  assert.equal(auditDiffDownloadName("my audit (1).json", "my audit (2).json"), "my-audit-1-vs-my-audit-2.diff.json");

  // Windows reserved stems (bare, with sub-extensions, any case) on either side -> fallback
  for (const [left, right] of [
    ["CON.json", "after.json"],
    ["before.json", "NUL.json"],
    ["prn.diff.json", "aux.json"],
    ["COM1.json", "after.json"],
    ["before.json", "com9.txt.json"],
    ["LPT1.json", "lpt9.json"],
    ["/home/alice/", "after.json"],
    ["C:\\Users\\bob\\", "after.json"],
    ["before.json", "/var/log/"],
    ["", "after.json"],
    ["before.json", ""],
    ["...", "---"],
    [null, undefined],
    [123, {}],
  ]) {
    assert.equal(
      auditDiffDownloadName(left, right),
      "audit-compare.diff.json",
      `expected fallback for (${String(left)}, ${String(right)})`,
    );
  }

  // Bounded length on very long names
  const longName = auditDiffDownloadName(`${"a".repeat(200)}.json`, `${"b".repeat(200)}.json`);
  assert.ok(longName.endsWith(".diff.json"));
  assert.ok(longName.length <= 90, `expected bounded length <= 90, got ${longName.length}`);
  assert.match(longName, /^[a-z0-9._-]+-vs-[a-z0-9._-]+\.diff\.json$/i);

  // 4. Genuine security & DOM-safety invariants across audit/common JS modules
  for (const jsRel of ["../../site/assets/audit.js", "../../site/assets/audit-files.js", "../../site/assets/common.js"]) {
    const src = readFileSync(new URL(jsRel, import.meta.url), "utf8");
    for (const forbidden of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) {
      assert.ok(!src.includes(forbidden), `${jsRel} must not use ${forbidden}`);
    }
  }
  assert.ok(
    !/\bWave\s+\d+/i.test(readFileSync(new URL("../../site/audit.html", import.meta.url), "utf8")),
    "site/audit.html must not leak internal wave labels",
  );
});

test("Wave 23 pure helpers: filterAuditDecisions, filterPolicyGateCases, formatTelemetryBoundsSummary, tallyRetainedReasons, and sanitizeDownloadStem", () => {
  // 1. filterAuditDecisions
  const decisions = [
    makeDecision(1, { clamped: false, kill_latched: false, reasons: [] }),
    makeDecision(2, { clamped: true, kill_latched: false, reasons: ["autopilot_non_guided"] }),
    makeDecision(3, { clamped: true, kill_latched: true, reasons: ["manual_kill_latched"] }),
    makeDecision(4, { clamped: true, kill_latched: false, reasons: ["mission_rtl_requested", "servo_output_saturated"] }),
  ];
  assert.deepEqual(filterAuditDecisions(null), []);
  assert.deepEqual(filterAuditDecisions(decisions).map((d) => d.seq), [1, 2, 3, 4]);
  assert.deepEqual(filterAuditDecisions(decisions, { filter: "clamped" }).map((d) => d.seq), [2, 3, 4]);
  assert.deepEqual(filterAuditDecisions(decisions, { filter: "passed" }).map((d) => d.seq), [1]);
  assert.deepEqual(filterAuditDecisions(decisions, { filter: "escalated" }).map((d) => d.seq), [3, 4]);
  assert.deepEqual(filterAuditDecisions(decisions, { filter: "all", reason: "servo_output_saturated" }).map((d) => d.seq), [4]);
  assert.deepEqual(filterAuditDecisions(decisions, { filter: "escalated", reason: "autopilot_non_guided" }), []);

  // 2. filterPolicyGateCases
  const cases = [
    { id: "alpha_nominal", passed: true, failures: [], reason_counts: { autopilot_non_guided: 1 } },
    { id: "beta_esc_fault", passed: false, failures: ["forbidden reason esc_temp_high"], reason_counts: { esc_temp_high: 2 } },
  ];
  assert.deepEqual(filterPolicyGateCases(undefined), []);
  assert.deepEqual(filterPolicyGateCases(cases).map((c) => c.id), ["alpha_nominal", "beta_esc_fault"]);
  assert.deepEqual(filterPolicyGateCases(cases, { status: "passed" }).map((c) => c.id), ["alpha_nominal"]);
  assert.deepEqual(filterPolicyGateCases(cases, { status: "failed" }).map((c) => c.id), ["beta_esc_fault"]);
  assert.deepEqual(filterPolicyGateCases(cases, { status: "all", query: "  ESC_TEMP_HIGH " }).map((c) => c.id), ["beta_esc_fault"]);
  assert.deepEqual(filterPolicyGateCases(cases, { status: "all", query: "forbidden reason" }).map((c) => c.id), ["beta_esc_fault"]);
  assert.deepEqual(filterPolicyGateCases(cases, { status: "passed", query: "beta_esc_fault" }), []);

  // 3. formatTelemetryBoundsSummary
  assert.deepEqual(formatTelemetryBoundsSummary(null), []);
  const summary = formatTelemetryBoundsSummary({
    ...makeInspect().telemetry_bounds,
    max_imu_disagreement_g: 0.38,
    max_baro_discrepancy_hpa: 4.36,
    max_esc_rpm: 6800,
    max_esc_rpm_imbalance_pct: 25.7,
    max_esc_temp_c: 56,
  });
  const byLabel = Object.fromEntries(summary.map((item) => [item.label, item.value]));
  assert.equal(byLabel["Altitude (local)"], "5.00 .. 6.00 m");
  assert.equal(byLabel["Airspeed"], "—");
  assert.equal(byLabel["Max IMU1/2 disagreement"], "0.380 g");
  assert.equal(byLabel["Max Baro1/2 discrepancy"], "4.36 hPa");
  assert.equal(byLabel["Max ESC RPM"], "6800 RPM");
  assert.equal(byLabel["Max ESC RPM imbalance"], "25.7%");
  assert.equal(byLabel["Max ESC temp"], "56 °C");

  // Null or non-finite bounds/pairs return "—" without trailing units
  assert.equal(fmtBoundNum(null, 2, " m"), "—");
  assert.equal(fmtBoundNum(NaN, 2, " m"), "—");
  assert.equal(fmtBoundNum(Infinity, 1, "°"), "—");
  const missingPairSummary = Object.fromEntries(
    formatTelemetryBoundsSummary({
      ...makeInspect().telemetry_bounds,
      altitude_m: { min: null, max: null },
      groundspeed_mps: { min: NaN, max: Infinity },
      max_vibration_mps2: NaN,
    }).map((item) => [item.label, item.value]),
  );
  assert.equal(missingPairSummary["Altitude (local)"], "—");
  assert.equal(missingPairSummary["Groundspeed"], "—");
  assert.equal(missingPairSummary["Max vibration"], "—");

  // 4. tallyRetainedReasons (null-prototype, prototype-key safe)
  const tallied = tallyRetainedReasons([
    { reasons: ["autopilot_non_guided", "__proto__"] },
    { reasons: ["autopilot_non_guided", "constructor"] },
    null,
    { reasons: ["", 123] },
  ]);
  assert.equal(Object.getPrototypeOf(tallied), null);
  assert.equal(tallied.autopilot_non_guided, 2);
  assert.equal(tallied["__proto__"], 1);
  assert.equal(tallied.constructor, 1);
  assert.equal(({}).polluted, undefined);

  // 5. sanitizeDownloadStem
  assert.equal(sanitizeDownloadStem("/dir/sub/my--run..v1.json", { extPattern: /\.json$/i }), "my-run.v1");
  assert.equal(sanitizeDownloadStem("a\x00\uD800b\uDC00c.json", { extPattern: /\.json$/i }), "abc");
  assert.equal(sanitizeDownloadStem("/dir/", { coerceString: false, filterEmptySegments: false }), "");
  assert.equal(sanitizeDownloadStem("CON.txt", { extPattern: /\.txt$/i, reservedPrefix: "" }), "");
  assert.equal(sanitizeDownloadStem("CON.txt", { extPattern: /\.txt$/i, reservedPrefix: "trace-" }), "trace-CON");
  assert.equal(sanitizeDownloadStem("a".repeat(100), { maxLength: 16 }), "a".repeat(16));
});

test("Inspect and Diff filter helpers handle invalid inputs, boundary severities, null sides, and case-insensitive queries", () => {
  // 1. filterInspectParameters
  for (const badParams of [null, undefined, [], "bad", 42]) {
    assert.deepEqual(filterInspectParameters(badParams), []);
  }
  const params = {
    Z_PARAM: { value: 12.5, type: 9, index: 2, count: 6 },
    A_FENCE_ENABLE: { value: 1, type: 9, index: 0, count: 6 },
    B_NULL_VAL: { value: null, type: 9, index: 1, count: 6 },
    B_MISSING_VAL: { value: null, type: 9, index: 3, count: 6 },
    FLOAT_ROUND: { value: 14.399999618530273, type: 9, index: 4, count: 6 },
    INT_EXACT: { value: 30, type: 9, index: 5, count: 6 },
    BAD_ENTRY: "not-an-object",
  };
  const allParams = filterInspectParameters(params, "  ");
  assert.deepEqual(allParams.map((p) => p.name), [
    "A_FENCE_ENABLE",
    "B_MISSING_VAL",
    "B_NULL_VAL",
    "FLOAT_ROUND",
    "INT_EXACT",
    "Z_PARAM",
  ]);
  assert.deepEqual(allParams[0], { name: "A_FENCE_ENABLE", value: 1, type: 9, index: 0, count: 6 });
  assert.deepEqual(filterInspectParameters(params, "fence").map((p) => p.name), ["A_FENCE_ENABLE"]);
  assert.deepEqual(filterInspectParameters(params, "12.5").map((p) => p.name), ["Z_PARAM"]);
  // Searching "NULL" matches only B_NULL_VAL by name and excludes null-valued B_MISSING_VAL
  assert.deepEqual(filterInspectParameters(params, "NULL").map((p) => p.name), ["B_NULL_VAL"]);
  // Formatted 3-decimal numeric display matches rounded floats & exact integers
  assert.deepEqual(filterInspectParameters(params, "14.4").map((p) => p.name), ["FLOAT_ROUND"]);
  assert.deepEqual(filterInspectParameters(params, "14.400").map((p) => p.name), ["FLOAT_ROUND"]);
  assert.deepEqual(filterInspectParameters(params, "30.0").map((p) => p.name), ["INT_EXACT"]);
  assert.deepEqual(filterInspectParameters(params, "30.000").map((p) => p.name), ["INT_EXACT"]);

  // 1b. createInspectParameterFilter pre-indexed helper parity
  for (const badParams of [null, undefined, [], "bad", 42]) {
    const emptyFilter = createInspectParameterFilter(badParams);
    assert.deepEqual(emptyFilter.all, []);
    assert.deepEqual(emptyFilter.filter("anything"), []);
  }
  const paramFilter = createInspectParameterFilter(params);
  assert.deepEqual(paramFilter.all, allParams);
  assert.equal(paramFilter.filter(""), paramFilter.all);
  assert.equal(paramFilter.filter("   "), paramFilter.all);
  for (const q of ["fence", "12.5", "NULL", "14.4", "14.400", "30.0", "30.000", "no-match"]) {
    assert.deepEqual(paramFilter.filter(q), filterInspectParameters(params, q));
  }

  // 2. filterInspectStatustexts
  for (const badSt of [null, undefined, {}, "bad", 123]) {
    assert.deepEqual(filterInspectStatustexts(badSt), []);
  }
  const statustexts = [
    { t_s: 0.1, severity: 2, text: "CRIT: Battery cell fail", chunk_count: 1 },
    { t_s: 0.2, severity: 3, text: "ERR: EKF variance high", chunk_count: 1 },
    { t_s: 0.3, severity: 4, text: "WARN: Compass interference", chunk_count: 1 },
    { t_s: 0.4, severity: 6, text: "INFO: Guided ready", chunk_count: 1 },
    { t_s: 0.5, severity: 7, text: "DEBUG: Heartbeat tick", chunk_count: 1 },
    { t_s: 0.55, severity: 12, text: "CUSTOM: Vendor uint8 severity", chunk_count: 1 },
    { t_s: 0.58, severity: null, text: "NULL_SEV: Unspecified severity", chunk_count: 1 },
    { t_s: 0.6, severity: "invalid", text: "ignored", chunk_count: 1 },
    null,
    [],
  ];
  assert.deepEqual(filterInspectStatustexts(statustexts).map((s) => s.severity), [2, 3, 4, 6, 7, 12, null, "invalid"]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 7 }).map((s) => s.severity), [2, 3, 4, 6, 7]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 4 }).map((s) => s.severity), [2, 3, 4]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 3 }).map((s) => s.severity), [2, 3]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 2 }).map((s) => s.severity), [2]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 1 }), []);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: null }).map((s) => s.severity), [2, 3, 4, 6, 7, 12, null, "invalid"]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: "" }).map((s) => s.severity), [2, 3, 4, 6, 7, 12, null, "invalid"]);
  assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: 4, query: "  ekf " }).map((s) => s.severity), [3]);
  // Explicit boolean & non-finite maxSeverity rejection
  for (const badSev of [true, false, NaN, Infinity, -Infinity, "4"]) {
    assert.deepEqual(filterInspectStatustexts(statustexts, { maxSeverity: badSev }), []);
  }

  // 3. filterReasonCountDeltas
  for (const badDeltas of [null, undefined, [], "bad", 42]) {
    assert.deepEqual(filterReasonCountDeltas(badDeltas), []);
  }
  const deltas = {
    z_unchanged: { before: 2, after: 2, delta: 0 },
    b_changed: { before: 1, after: 3, delta: 2 },
    a_added: { before: 0, after: 1, delta: 1 },
    c_removed: { before: 2, after: 0, delta: -2 },
    bad_row: null,
  };
  const allDeltas = filterReasonCountDeltas(deltas, ["a_added"], ["c_removed"]);
  assert.deepEqual(allDeltas, [
    { reason: "a_added", before: 0, after: 1, delta: 1, change: "Added" },
    { reason: "b_changed", before: 1, after: 3, delta: 2, change: "Changed" },
    { reason: "c_removed", before: 2, after: 0, delta: -2, change: "Removed" },
    { reason: "z_unchanged", before: 2, after: 2, delta: 0, change: "Unchanged" },
  ]);
  assert.deepEqual(
    filterReasonCountDeltas(deltas, ["a_added"], ["c_removed"], { changedOnly: true }).map((r) => r.reason),
    ["a_added", "b_changed", "c_removed"],
  );
  assert.deepEqual(
    filterReasonCountDeltas(deltas, ["a_added"], ["c_removed"], { query: "ADDED" }).map((r) => r.reason),
    ["a_added"],
  );
  assert.deepEqual(
    filterReasonCountDeltas(deltas, ["a_added"], ["c_removed"], { changedOnly: true, query: "unchanged" }),
    [],
  );

  // 3b. createReasonDeltaFilter pre-indexed helper parity
  for (const badDeltas of [null, undefined, [], "bad", 42]) {
    const emptyDeltaFilter = createReasonDeltaFilter(badDeltas);
    assert.deepEqual(emptyDeltaFilter.all, []);
    assert.deepEqual(emptyDeltaFilter.filter({ changedOnly: true, query: "x" }), []);
  }
  const deltaFilter = createReasonDeltaFilter(deltas, ["a_added"], ["c_removed"]);
  assert.deepEqual(deltaFilter.all, allDeltas);
  assert.equal(deltaFilter.filter(), deltaFilter.all);
  assert.equal(deltaFilter.filter({ changedOnly: false, query: "  " }), deltaFilter.all);
  for (const opts of [
    { changedOnly: true },
    { query: "ADDED" },
    { query: "removed" },
    { changedOnly: true, query: "unchanged" },
    { changedOnly: true, query: "changed" },
  ]) {
    assert.deepEqual(
      deltaFilter.filter(opts),
      filterReasonCountDeltas(deltas, ["a_added"], ["c_removed"], opts),
    );
  }

  // 4. filterDecisionDivergences (including null before/after sides on length_mismatch)
  for (const badDiv of [null, undefined, {}, "bad", 42]) {
    assert.deepEqual(filterDecisionDivergences(badDiv), []);
  }
  const divergences = [
    {
      index: 0,
      kind: "mismatch",
      fields: ["clamped", "reasons"],
      before: { seq: 10, reasons: ["autopilot_non_guided"] },
      after: { seq: 10, reasons: ["board_voltage_low"] },
    },
    {
      index: 4,
      kind: "length_mismatch",
      fields: ["decision_count"],
      before: null,
      after: { seq: 42, reasons: ["esc_rpm_imbalance_high"] },
    },
    {
      index: 5,
      kind: "length_mismatch",
      fields: ["decision_count"],
      before: { seq: 55, reasons: ["geofence_radius"] },
      after: null,
    },
    null,
    [],
  ];
  assert.equal(filterDecisionDivergences(divergences).length, 3);
  assert.deepEqual(filterDecisionDivergences(divergences, { field: 123 }), []);
  assert.deepEqual(
    filterDecisionDivergences(divergences, { field: "decision_count" }).map((d) => d.index),
    [4, 5],
  );
  assert.deepEqual(
    filterDecisionDivergences(divergences, { query: "42" }).map((d) => d.index),
    [4],
  );
  assert.deepEqual(
    filterDecisionDivergences(divergences, { query: "GEOFENCE" }).map((d) => d.index),
    [5],
  );
  assert.deepEqual(
    filterDecisionDivergences(divergences, { query: "length_mismatch" }).map((d) => d.index),
    [4, 5],
  );
  assert.deepEqual(
    filterDecisionDivergences(divergences, { field: "reasons", query: "BOARD_VOLTAGE" }).map((d) => d.index),
    [0],
  );
});

test("audit-schema.js barrel parity, safe triage download stems, and offline JSON/CSV filtered exports", () => {
  // 1. Barrel parity: every public schema/scanner/validator export on audit-files.js === audit-schema.js.
  for (const name of [
    "AUDIT_SCHEMA",
    "INSPECT_SCHEMA",
    "DIFF_SCHEMA",
    "GATE_SCHEMA",
    "FILTERED_DECISIONS_EXPORT_SCHEMA",
    "POLICY_GATE_EXPORT_SCHEMA",
    "MAX_AUDIT_FILE_BYTES",
    "MAX_JSON_DEPTH",
    "FORBIDDEN_KEYS",
    "ESCALATION_REASONS",
    "auditFileSelection",
    "scanStrictJson",
    "parseStrictAuditText",
    "validateAudit",
    "validateAuditDecision",
    "validateInspect",
    "validateDiff",
    "validateGate",
    "validateGateCase",
    "classifyAuditPayload",
  ]) {
    assert.strictEqual(auditFiles[name], auditSchema[name], `barrel mismatch on ${name}`);
  }

  // 2. Static JS hygiene across all split audit ES modules (zero innerHTML, zero Wave N jargon).
  for (const jsRel of [
    "../../site/assets/audit-schema.js",
    "../../site/assets/audit-files.js",
    "../../site/assets/audit-plots.js",
    "../../site/assets/audit-views.js",
    "../../site/assets/audit.js",
  ]) {
    const src = readFileSync(new URL(jsRel, import.meta.url), "utf8");
    for (const forbidden of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"]) {
      assert.equal(src.includes(forbidden), false, `${forbidden} found in ${jsRel}`);
    }
    assert.equal(/\bWave\s+\d+/i.test(src), false, `Wave N jargon found in ${jsRel}`);
  }

  // 3. Safe download filenames via sanitizeDownloadStem.
  assert.equal(auditFilteredDownloadName("data/audit-example-baseline.json", "json"), "audit-example-baseline.filtered-decisions.json");
  assert.equal(auditFilteredDownloadName("data/audit-example-baseline.json", "csv"), "audit-example-baseline.filtered-decisions.csv");
  assert.equal(auditFilteredDownloadName("../../etc/CON.json", "csv"), "export-CON.filtered-decisions.csv");
  assert.equal(auditFilteredDownloadName("", "json"), "safety-audit.filtered-decisions.json");
  assert.equal(auditFilteredDownloadName(null, "csv"), "safety-audit.filtered-decisions.csv");
  assert.throws(() => auditFilteredDownloadName("run.json", "xml"), /json.*csv/i);

  assert.equal(policyGateDownloadName("data/audit-example-gate.json", "json"), "audit-example-gate.policy-gate.json");
  assert.equal(policyGateDownloadName("data/audit-example-gate.json", "csv"), "audit-example-gate.policy-gate.csv");
  assert.equal(policyGateDownloadName("C:\\temp\\AUX.json", "json"), "export-AUX.policy-gate.json");
  assert.equal(policyGateDownloadName("", "csv"), "policy-suite.policy-gate.csv");
  assert.throws(() => policyGateDownloadName("gate.json", "txt"), /json.*csv/i);

  // 4. Formula-injection neutralization across all six trigger characters (=, +, -, @, \t, \r).
  assert.equal(neutralizeCsvFormula("=cmd|' /C calc'!A0"), "'=cmd|' /C calc'!A0");
  assert.equal(neutralizeCsvFormula("+1+2"), "'+1+2");
  assert.equal(neutralizeCsvFormula("-1"), "'-1");
  assert.equal(neutralizeCsvFormula("@SUM(A1:A2)"), "'@SUM(A1:A2)");
  assert.equal(neutralizeCsvFormula("\t=1"), "'\t=1");
  assert.equal(neutralizeCsvFormula("\r=1"), "'\r=1");
  assert.equal(neutralizeCsvFormula("nominal_reason"), "nominal_reason");

  // 5. serializeFilteredDecisionsJson: valid filtered slice, empty slice, NaN/geo rejection.
  const audit = makeAudit();
  const filtered = filterAuditDecisions(audit.decisions, { filter: "clamped" });
  const jsonText = serializeFilteredDecisionsJson(audit, filtered, { filter: "clamped", reason: "autopilot_non_guided" });
  const parsedJson = parseStrictAuditText(jsonText);
  assert.equal(parsedJson.schema, FILTERED_DECISIONS_EXPORT_SCHEMA);
  assert.equal(parsedJson.source_schema, AUDIT_SCHEMA);
  assert.equal(parsedJson.synthetic, true);
  assert.equal(parsedJson.flight_ready, false);
  assert.deepEqual(parsedJson.filter, { status: "clamped", reason: "autopilot_non_guided" });
  assert.deepEqual(parsedJson.source_totals, {
    total_decisions: audit.total_decisions,
    retained_decisions: audit.retained_decisions,
    dropped_decisions: audit.dropped_decisions,
    clamped_decisions: audit.clamped_decisions,
    passed_decisions: audit.passed_decisions,
    kill_latched_decisions: audit.kill_latched_decisions,
  });
  assert.deepEqual(parsedJson.source_escalation, audit.escalation);
  assert.equal(parsedJson.filtered_decisions_count, 1);
  assert.deepEqual(parsedJson.filtered_reason_counts, { autopilot_non_guided: 1 });
  assert.equal(parsedJson.decisions.length, 1);
  assert.equal(parsedJson.decisions[0].seq, 2);
  assert.equal(Object.hasOwn(parsedJson.decisions[0], "escalated"), false);

  // Preserves synthetic: false provenance and accepts filterMeta.status fallback when filter is absent.
  const preflightAudit = makeAudit({ synthetic: false });
  const preflightExport = parseStrictAuditText(
    serializeFilteredDecisionsJson(preflightAudit, filtered, { status: "clamped", reason: "" }),
  );
  assert.equal(preflightExport.synthetic, false);
  assert.equal(preflightExport.flight_ready, false);
  assert.deepEqual(preflightExport.filter, { status: "clamped", reason: "" });
  assert.deepEqual(preflightExport.source_escalation, preflightAudit.escalation);

  // Compact JSON fallback when pretty-printed JSON exceeds 16 MB while compact JSON fits,
  // plus fail-closed rejection when even compact JSON exceeds 16 MB.
  const prettyOverflowReasons = Array.from({ length: 1_350_000 }, () => "a");
  const prettyOverflowDecision = makeDecision(1, { clamped: true, reasons: prettyOverflowReasons });
  const compactJsonText = serializeFilteredDecisionsJson(audit, [prettyOverflowDecision]);
  assert.equal(compactJsonText.includes("\n  "), false, "expected compact JSON fallback without 2-space pretty indent");
  assert.ok(Buffer.byteLength(compactJsonText, "utf8") <= auditSchema.MAX_AUDIT_FILE_BYTES);
  const compactParsed = JSON.parse(compactJsonText);
  assert.equal(compactParsed.schema, FILTERED_DECISIONS_EXPORT_SCHEMA);
  assert.equal(compactParsed.decisions[0].reasons.length, 1_350_000);

  const compactOverflowDecision = makeDecision(1, {
    clamped: true,
    reasons: ["x".repeat(auditSchema.MAX_AUDIT_FILE_BYTES)],
  });
  assert.throws(
    () => serializeFilteredDecisionsJson(audit, [compactOverflowDecision]),
    /16 MB export limit/i,
  );

  // Also accepts normalized classified audit.data (carrying UI-only `.escalated` on decisions).
  const classifiedAudit = classifyAuditPayload(audit);
  const fromClassified = parseStrictAuditText(
    serializeFilteredDecisionsJson(classifiedAudit.data, classifiedAudit.data.decisions.slice(1)),
  );
  assert.equal(fromClassified.filtered_decisions_count, 1);

  // Empty filtered list succeeds cleanly.
  const emptyAuditJson = parseStrictAuditText(serializeFilteredDecisionsJson(audit, []));
  assert.equal(emptyAuditJson.filtered_decisions_count, 0);
  assert.deepEqual(emptyAuditJson.decisions, []);
  assert.equal(emptyAuditJson.flight_ready, false);
  assert.equal(emptyAuditJson.synthetic, true);

  // Rejects non-finite numbers and forbidden geo/privacy keys fail-closed.
  const nanDecision = makeDecision(3, { altitude_m: Number.NaN });
  assert.throws(() => serializeFilteredDecisionsJson(audit, [nanDecision]), /Non-finite/i);
  assert.throws(() => serializeFilteredDecisionsCsv([nanDecision]), /Non-finite/i);
  const infDecision = makeDecision(3, { pose_en_m: { east_m: Number.POSITIVE_INFINITY, north_m: 0, heading_deg: 0 } });
  assert.throws(() => serializeFilteredDecisionsJson(audit, [infDecision]), /Non-finite/i);
  assert.throws(() => serializeFilteredDecisionsCsv([infDecision]), /Non-finite/i);
  const geoDecision = { ...makeDecision(3), lat: 26.37 };
  assert.throws(() => serializeFilteredDecisionsJson(audit, [geoDecision]), /Forbidden geographic\/privacy key/i);
  assert.throws(() => serializeFilteredDecisionsCsv([geoDecision]), /Forbidden geographic\/privacy key/i);
  assert.throws(() => serializeFilteredDecisionsJson(audit, filtered, { uid: "abc" }), /Forbidden geographic\/privacy key/i);

  // 6. serializeFilteredDecisionsCsv: RFC 4180 CRLF, negative finite numbers, quoting/newlines, formula neutralization, empty list.
  const emptyDecisionsCsv = serializeFilteredDecisionsCsv([]);
  assert.equal(emptyDecisionsCsv.endsWith("\r\n"), true);
  assert.equal(emptyDecisionsCsv.split("\r\n").filter(Boolean).length, 1);

  const adversarialDecisions = [
    makeDecision(1, {
      timestamp_s: -0,
      pose_en_m: { east_m: -2.5, north_m: 1.25, heading_deg: 0 },
      raw_command: { yaw: -0.5, forward: 0.25, climb: 0 },
      safe_command: { yaw: -0.5, forward: 0, climb: 0 },
      clamped: true,
      reasons: ["=cmd"],
    }),
    makeDecision(2, { clamped: true, reasons: ["+1"] }),
    makeDecision(3, { clamped: true, reasons: ["-1"] }),
    makeDecision(4, { clamped: true, reasons: ["@SUM(A1)"] }),
    makeDecision(5, { clamped: true, reasons: ["\t=1"] }),
    makeDecision(6, { clamped: true, reasons: ["\r=1"] }),
    makeDecision(7, { clamped: true, reasons: ['quote,"comma"\nline2'] }),
    makeDecision(8, { clamped: true, reasons: ["ok", "=cmd|' /C calc'!A0"] }),
    makeDecision(9, {
      timestamp_s: null,
      pose_en_m: { east_m: null, north_m: null, heading_deg: null },
      altitude_m: null,
      raw_command: { yaw: null, forward: null, climb: null },
      safe_command: { yaw: 0, forward: 0, climb: 0 },
      clamped: false,
      kill_latched: false,
      reasons: [],
    }),
    makeDecision(10, { clamped: true, kill_latched: false, reasons: ["mission_rtl_requested"] }),
    makeDecision(11, { clamped: true, kill_latched: true, reasons: ["manual_kill_latched"] }),
  ];
  const decCsv = serializeFilteredDecisionsCsv(adversarialDecisions);
  assert.ok(decCsv.includes("1,0,-2.5,1.25,0,5,-0.5,0.25,0,-0.5,0,0,true,false,clamped,'=cmd\r\n"));
  assert.ok(decCsv.includes(",'+1\r\n"));
  assert.ok(decCsv.includes(",'-1\r\n"));
  assert.ok(decCsv.includes(",'@SUM(A1)\r\n"));
  assert.ok(decCsv.includes(",\"'\t=1\"\r\n"));
  assert.ok(decCsv.includes(",\"'\r=1\"\r\n"));
  assert.ok(decCsv.includes(",\"quote,\"\"comma\"\"\nline2\"\r\n"));
  assert.ok(decCsv.includes(",\"ok; '=cmd|' /C calc'!A0\"\r\n"));
  assert.ok(decCsv.includes("9,,,,,,,,,0,0,0,false,false,passed,\r\n"));
  assert.ok(decCsv.includes(",true,false,escalated,mission_rtl_requested\r\n"));
  assert.ok(decCsv.includes(",true,true,kill_latched,manual_kill_latched\r\n"));

  // 7. serializePolicyGateCasesJson & serializePolicyGateCasesCsv: formula injection, quoting, empty list, geo/NaN rejection.
  const gate = {
    schema: GATE_SCHEMA,
    synthetic: true,
    flight_ready: false,
    passed: false,
    total_cases: 2,
    passed_cases: 1,
    failed_cases: 1,
    cases: [
      {
        id: "=case_formula",
        passed: true,
        failures: [],
        framing_errors: 0,
        signature_errors: 0,
        unknown_msgid_count: 0,
        total_decisions: 4,
        passed_decisions: 4,
        clamped_decisions: 0,
        escalated_decisions: 0,
        reason_counts: {},
        baseline_identical: true,
      },
      {
        id: "-case_neg",
        passed: false,
        failures: ["+1+2", 'bad,"quote"\nline'],
        framing_errors: 1,
        signature_errors: 0,
        unknown_msgid_count: 0,
        total_decisions: 4,
        passed_decisions: 2,
        clamped_decisions: 2,
        escalated_decisions: 0,
        reason_counts: { "@SUM": 2 },
        baseline_identical: false,
      },
    ],
  };
  const gateJson = parseStrictAuditText(
    serializePolicyGateCasesJson(gate, [gate.cases[1]], { status: "failed", query: "neg" }),
  );
  assert.equal(gateJson.schema, POLICY_GATE_EXPORT_SCHEMA);
  assert.equal(gateJson.source_schema, GATE_SCHEMA);
  assert.equal(gateJson.synthetic, true);
  assert.equal(gateJson.flight_ready, false);
  assert.equal(gateJson.filtered_cases_count, 1);
  assert.equal(gateJson.cases[0].id, "-case_neg");

  const preflightGateJson = parseStrictAuditText(
    serializePolicyGateCasesJson({ ...gate, synthetic: false }, [gate.cases[0]], { status: "passed", query: "" }),
  );
  assert.equal(preflightGateJson.synthetic, false);
  assert.equal(preflightGateJson.flight_ready, false);

  const emptyGateCsv = serializePolicyGateCasesCsv([]);
  assert.equal(emptyGateCsv.endsWith("\r\n"), true);
  assert.equal(emptyGateCsv.split("\r\n").filter(Boolean).length, 1);

  const multiFormulaCase = {
    id: "case_multi",
    passed: false,
    failures: ["ok_fail", "=cmd|calc"],
    framing_errors: 0,
    signature_errors: 0,
    unknown_msgid_count: 0,
    total_decisions: 2,
    passed_decisions: 1,
    clamped_decisions: 1,
    escalated_decisions: 0,
    reason_counts: { ok_reason: 1, "=evil": 2, "\u00a0": 2 },
    baseline_identical: null,
  };
  const gateCsv = serializePolicyGateCasesCsv([...gate.cases, multiFormulaCase]);
  assert.ok(gateCsv.includes("'=case_formula,true,4,4,0,0,0,0,0,true,,\r\n"));
  assert.ok(gateCsv.includes("'-case_neg,false,4,2,2,0,1,0,0,false,'@SUM=2,\"'+1+2; bad,\"\"quote\"\"\nline\"\r\n"));
  assert.ok(
    gateCsv.includes("case_multi,false,2,1,1,0,0,0,0,,\"'=evil=2; ok_reason=1; '\u00a0=2\",\"ok_fail; '=cmd|calc\"\r\n"),
    `expected whole-pair CSV formula neutralization for whitespace-only key, got:\n${gateCsv}`,
  );

  // Rejects forbidden geo keys & NaN in Policy Gate exports fail-closed.
  assert.throws(() => serializePolicyGateCasesCsv([{ ...gate.cases[0], lon: -80.1 }]), /Forbidden geographic\/privacy key/i);
  assert.throws(() => serializePolicyGateCasesCsv([{ ...gate.cases[0], total_decisions: Number.NaN }]), /Non-finite/i);
  assert.throws(() => serializePolicyGateCasesJson(gate, [{ ...gate.cases[0], time_unix_usec: 1 }]), /Forbidden geographic\/privacy key/i);

  // 8. Export hardening regressions: __proto__ setter bypass, whitespace/newline CSV formula injection,
  //    exact own keys, gate-case invariants, non-array / flight_ready: true rejections.
  const protoGeoAudit = makeAudit();
  Object.defineProperty(protoGeoAudit, "__proto__", {
    value: { lat: 26.37 },
    enumerable: true,
    configurable: true,
  });
  assert.throws(() => serializeFilteredDecisionsJson(protoGeoAudit, []), /Forbidden geographic\/privacy key/i);

  const protoUidAudit = makeAudit();
  Object.defineProperty(protoUidAudit, "__proto__", {
    value: { uid: "abc" },
    enumerable: true,
    configurable: true,
  });
  assert.throws(() => serializeFilteredDecisionsJson(protoUidAudit, []), /Forbidden geographic\/privacy key/i);

  const protoExtraAudit = makeAudit();
  Object.defineProperty(protoExtraAudit, "__proto__", {
    value: 1,
    enumerable: true,
    configurable: true,
  });
  assert.throws(() => serializeFilteredDecisionsJson(protoExtraAudit, []), /unexpected/i);

  const protoReasonDecision = makeDecision(2, { clamped: true, reasons: ["__proto__"] });
  const protoReasonJsonText = serializeFilteredDecisionsJson(audit, [protoReasonDecision]);
  assert.ok(protoReasonJsonText.includes('"__proto__": 1'), "expected own __proto__ reason count in JSON");
  const protoReasonParsed = parseStrictAuditText(protoReasonJsonText);
  assert.equal(Object.hasOwn(protoReasonParsed.filtered_reason_counts, "__proto__"), true);
  assert.equal(protoReasonParsed.filtered_reason_counts["__proto__"], 1);

  // Leading-whitespace/newline/control formula payloads & fail-closed neutralizeCsvFormula coercion.
  assert.equal(neutralizeCsvFormula(" =1+1"), "' =1+1");
  assert.equal(neutralizeCsvFormula("\n=1+1"), "'\n=1+1");
  assert.equal(neutralizeCsvFormula("\u00A0=1+1"), "'\u00A0=1+1");
  assert.equal(neutralizeCsvFormula("  +cmd"), "'  +cmd");
  assert.equal(neutralizeCsvFormula("\x00@SUM(A1)"), "'\x00@SUM(A1)");
  assert.equal(neutralizeCsvFormula(null), "");
  assert.equal(neutralizeCsvFormula(undefined), "");
  assert.equal(neutralizeCsvFormula(-0), "0");
  assert.equal(neutralizeCsvFormula(42), "42");
  assert.equal(neutralizeCsvFormula(true), "true");
  assert.equal(neutralizeCsvFormula(false), "false");
  for (const badCell of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, {}, Object.create(null), Symbol("x"), () => {}]) {
    assert.throws(() => neutralizeCsvFormula(badCell), /Cannot export CSV/);
  }

  // Exact own keys on decisions (reject unexpected keys on decision, pose_en_m, raw_command, bad escalated).
  assert.throws(() => serializeFilteredDecisionsCsv([{ ...makeDecision(1), extra: 1 }]), /unexpected key/i);
  assert.throws(() => serializeFilteredDecisionsCsv([{ ...makeDecision(1), escalated: "yes" }]), /escalated must be a boolean/i);
  assert.throws(
    () => serializeFilteredDecisionsCsv([makeDecision(1, { pose_en_m: { east_m: 0, north_m: 0, heading_deg: 0, extra: 1 } })]),
    /unexpected key/i,
  );
  assert.throws(
    () => serializeFilteredDecisionsCsv([makeDecision(1, { raw_command: { yaw: 0, forward: 0, climb: 0, extra: 1 } })]),
    /unexpected key/i,
  );

  // Exact own keys and all 4 validateGate invariants on gate cases.
  assert.throws(() => serializePolicyGateCasesCsv([{ ...gate.cases[0], extra: 1 }]), /unexpected key/i);
  assert.throws(() => serializePolicyGateCasesCsv([{ ...gate.cases[0], failures: ["unexpected"] }]), /contradicts failures length/i);
  assert.throws(
    () => serializePolicyGateCasesCsv([{ ...gate.cases[0], passed_decisions: 1, clamped_decisions: 1, total_decisions: 4 }]),
    /passed_decisions \+ clamped_decisions != total_decisions/i,
  );
  assert.throws(
    () => serializePolicyGateCasesCsv([{ ...gate.cases[0], escalated_decisions: 1, clamped_decisions: 0 }]),
    /escalated_decisions exceeds clamped_decisions/i,
  );
  assert.throws(
    () => serializePolicyGateCasesCsv([{ ...gate.cases[0], baseline_identical: false, passed: true, failures: [] }]),
    /baseline_identical is false/i,
  );

  // flight_ready: true and non-array inputs fail closed.
  assert.throws(() => serializeFilteredDecisionsJson({ ...audit, flight_ready: true }, []), /flight_ready must be false/i);
  assert.throws(() => serializeFilteredDecisionsJson(audit, "not-an-array"), /must be an array/i);
  assert.throws(() => serializeFilteredDecisionsCsv("not-an-array"), /must be an array/i);
  assert.throws(() => serializePolicyGateCasesJson({ ...gate, flight_ready: true }, []), /flight_ready must be false/i);
  assert.throws(() => serializePolicyGateCasesJson(gate, null), /must be an array/i);
  assert.throws(() => serializePolicyGateCasesCsv(null), /must be an array/i);
});

test("common.js makeTooltip() lifecycle: single keydown listener, aria-describedby token merge, disconnected pruning & destroy()", async () => {
  const { makeTooltip } = await import("../../site/assets/common.js");
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;

  function makeMockEl(tag) {
    const attrs = new Map();
    const el = {
      tagName: String(tag).toUpperCase(),
      children: [],
      style: {},
      hidden: false,
      isConnected: true,
      textContent: "",
      get firstChild() {
        return el.children[0] || null;
      },
      appendChild(child) {
        el.children.push(child);
        return child;
      },
      removeChild(child) {
        const idx = el.children.indexOf(child);
        if (idx >= 0) el.children.splice(idx, 1);
      },
      remove() {
        el.isConnected = false;
      },
      setAttribute(k, v) {
        if (k === "hidden") el.hidden = true;
        attrs.set(k, String(v));
      },
      getAttribute(k) {
        return attrs.has(k) ? attrs.get(k) : null;
      },
      removeAttribute(k) {
        if (k === "hidden") el.hidden = false;
        attrs.delete(k);
      },
      getBoundingClientRect() {
        return { width: 120, height: 40 };
      },
    };
    return el;
  }

  const keydownListeners = [];
  const mockBody = makeMockEl("body");
  globalThis.document = {
    body: mockBody,
    createElement: (tag) => makeMockEl(tag),
    createTextNode: (t) => ({ nodeValue: String(t) }),
    addEventListener(type, fn) {
      if (type === "keydown") keydownListeners.push(fn);
    },
  };
  globalThis.window = { innerWidth: 1024, innerHeight: 768 };

  try {
    const tip1 = makeTooltip();
    const tip2 = makeTooltip();
    assert.equal(keydownListeners.length, 1, "makeTooltip() must attach only one document keydown listener");
    assert.equal(tip1.element.getAttribute("role"), "tooltip");
    assert.equal(tip2.element.getAttribute("role"), "tooltip");

    // Preserve pre-existing aria-describedby tokens on trigger across show/hide AND direct show(A) -> show(B) handoff.
    const triggerA = makeMockEl("circle");
    triggerA.setAttribute("aria-describedby", "existing-help");
    const triggerB = makeMockEl("circle");
    triggerB.setAttribute("aria-describedby", "other-help");
    tip1.show("Seq #1", [{ value: "Passed", label: "nominal" }], 100, 100, triggerA);
    assert.equal(tip1.element.hidden, false);
    assert.equal(triggerA.getAttribute("aria-describedby"), `existing-help ${tip1.id}`);

    // Direct handoff show(A) -> show(B) without intermediate hide() strips tip1.id from triggerA and attaches to triggerB.
    tip1.show("Seq #1b", [{ value: "Clamped", label: "handoff" }], 110, 110, triggerB);
    assert.equal(triggerA.getAttribute("aria-describedby"), "existing-help");
    assert.equal(triggerB.getAttribute("aria-describedby"), `other-help ${tip1.id}`);

    // Escape hides visible connected tooltip and prunes disconnected tooltip from activeTooltips.
    tip2.show("Seq #2", [{ value: "Clamped", label: "reason" }], 100, 100, null);
    tip2.element.isConnected = false;
    keydownListeners[0]({ key: "Escape" });
    assert.equal(tip1.element.hidden, true);
    assert.equal(triggerB.getAttribute("aria-describedby"), "other-help");
    assert.equal(tip2.element.hidden, true);

    // Second-Escape pruning proof: manually unhiding disconnected tip2 and firing Escape again leaves it untouched.
    tip2.element.hidden = false;
    keydownListeners[0]({ key: "Escape" });
    assert.equal(tip2.element.hidden, false, "pruned tooltip must no longer be tracked on subsequent Escape events");

    // Trigger with no prior aria-describedby has attribute cleanly removed on hide/destroy.
    const triggerC = makeMockEl("circle");
    tip1.show("Seq #3", [{ value: "Passed", label: "nominal" }], 50, 50, triggerC);
    assert.equal(triggerC.getAttribute("aria-describedby"), tip1.id);
    tip1.destroy();
    assert.equal(tip1.element.hidden, true);
    assert.equal(tip1.element.isConnected, false);
    assert.equal(triggerC.getAttribute("aria-describedby"), null);
    tip2.destroy();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});
