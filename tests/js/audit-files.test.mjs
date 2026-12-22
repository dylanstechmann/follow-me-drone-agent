import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AUDIT_SCHEMA,
  DIFF_SCHEMA,
  FORBIDDEN_KEYS,
  GATE_SCHEMA,
  INSPECT_SCHEMA,
  MAX_AUDIT_FILE_BYTES,
  MAX_JSON_DEPTH,
  auditFileSelection,
  classifyAuditPayload,
  compareAuditSummaries,
  formatBlackboxDiffCommand,
  parseStrictAuditText,
} from "../../site/assets/audit-files.js";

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
