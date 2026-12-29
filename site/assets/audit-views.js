// View renderers for Safety Audit, Black-Box Inspect, Counterfactual Diff, and Policy Gate
// artifacts on audit.html. Plain ES module, DOM-only (textContent and createElement only, zero network upload).

import { clear, h, triggerBlobDownload } from "./common.js";
import {
  auditDiffDownloadName,
  auditFilteredDownloadName,
  createInspectParameterFilter,
  createReasonDeltaFilter,
  filterAuditDecisions,
  filterDecisionDivergences,
  filterInspectStatustexts,
  filterPolicyGateCases,
  fmtBoundNum as fmtNum,
  formatBlackboxDiffCommand,
  formatTelemetryBoundsSummary,
  policyGateDownloadName,
  serializeAuditDiffForExport,
  serializeFilteredDecisionsCsv,
  serializeFilteredDecisionsJson,
  serializePolicyGateCasesCsv,
  serializePolicyGateCasesJson,
  tallyRetainedReasons,
} from "./audit-files.js";
import {
  SEVERITY_LABELS,
  TOTAL_LABELS,
  decisionColor,
  decisionLabel,
  drawAltitudePlot,
  drawLocalEnPlot,
  fmtCmd,
  fmtSignedInt,
  makeChip,
  makeKpiTile,
  mountPaginatedTable,
} from "./audit-plots.js";

export function renderAuditView(
  root,
  classified,
  tooltip,
  { sourceName = "safety-audit.json" } = {},
) {
  const data = classified.data;
  const esc = data.escalation;

  const escStatus = esc.kill_latched
    ? { text: `Kill latched (${esc.kill_cause || "manual"})`, color: "var(--critical)" }
    : esc.land_requested
      ? { text: "LAND escalation requested", color: "var(--critical)" }
      : esc.rtl_requested
        ? { text: "RTL escalation requested", color: "var(--serious)" }
        : { text: "No terminal escalation", color: "var(--good)" };

  root.appendChild(
    h(
      "div",
      { class: "audit-banner" },
      makeChip(data.schema, "var(--accent)"),
      makeChip(data.synthetic ? "Synthetic · flight_ready: false" : "Pre-flight · flight_ready: false", "var(--warning)"),
      makeChip(escStatus.text, escStatus.color),
    ),
  );

  // KPI strip
  const kpis = h(
    "div",
    { class: "kpis" },
    makeKpiTile("Total decisions", data.total_decisions, `Ring buffer cap ${data.max_decision_log}`),
    makeKpiTile(
      "Passed",
      data.passed_decisions,
      data.total_decisions ? `${Math.round((data.passed_decisions / data.total_decisions) * 100)}% un-clamped` : "—",
      "good",
    ),
    makeKpiTile(
      "Clamped",
      data.clamped_decisions,
      data.total_decisions ? `${Math.round((data.clamped_decisions / data.total_decisions) * 100)}% constrained` : "—",
      data.clamped_decisions > 0 ? "warn" : "",
    ),
    makeKpiTile(
      classified.escalatedExact ? "Escalated" : data.decisions ? "Escalated (retained)" : "Escalated",
      classified.escalatedDecisions,
      classified.escalatedExact
        ? `Kill-latched: ${data.kill_latched_decisions}`
        : data.decisions && data.dropped_decisions > 0
          ? `In ${data.retained_decisions} retained rows (total kill-latched: ${data.kill_latched_decisions})`
          : `Estimated from summary (kill-latched: ${data.kill_latched_decisions})`,
      classified.escalatedDecisions > 0 || data.kill_latched_decisions > 0 ? "crit" : "",
    ),
    makeKpiTile(
      "Retained / Dropped",
      `${data.retained_decisions} / ${data.dropped_decisions}`,
      data.decisions ? "Per-step decisions included" : "Summary-only (no decisions array)",
    ),
  );
  root.appendChild(kpis);

  // Plots + Reason breakdown
  const decisions = Array.isArray(data.decisions) ? data.decisions : null;
  if (decisions) {
    const enCard = h(
      "figure",
      { class: "card audit-plot-card" },
      h("h2", { class: "chart-title" }, "Local EN top-down trajectory"),
      h("p", { class: "chart-sub" }, "Meters east/north from home origin. Local coordinates only — zero latitude/longitude."),
    );
    drawLocalEnPlot(enCard, decisions, tooltip);

    const altCard = h(
      "figure",
      { class: "card audit-plot-card" },
      h("h2", { class: "chart-title" }, "Local altitude profile"),
      h("p", { class: "chart-sub" }, "Relative local altitude (m) across supervisor decisions."),
    );
    drawAltitudePlot(altCard, decisions, tooltip);

    root.appendChild(h("div", { class: "grid-2 audit-plots-grid" }, enCard, altCard));
  }

  // Reason breakdown + Escalation summary side-by-side
  const reasonCard = h("div", { class: "card" }, h("h2", {}, "Reason-code breakdown"));
  const reasonEntries = Object.keys(data.reason_counts)
    .map((k) => [k, data.reason_counts[k]])
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

  let activeFilter = "all";
  let activeReason = "";
  const reasonBarButtons = Object.create(null);
  let onReasonFilterChange = () => {};

  const isTruncated = Boolean(decisions && data.dropped_decisions > 0);
  const retainedCounts = decisions ? tallyRetainedReasons(decisions) : null;

  if (!reasonEntries.length) {
    reasonCard.appendChild(h("p", { class: "small muted" }, "No clamp or escalation reasons recorded."));
  } else {
    if (decisions) {
      reasonCard.appendChild(
        h("p", { class: "small muted" }, "Click a reason bar to filter the decision trail below."),
      );
      if (isTruncated) {
        reasonCard.appendChild(
          h(
            "p",
            { class: "small muted" },
            `Bar totals reflect lifetime counts across ${data.total_decisions} decisions; the decision table holds the ${data.retained_decisions} retained rows (${data.dropped_decisions} earlier rows dropped).`,
          ),
        );
      }
    }
    const maxCount = Math.max(1, reasonEntries[0][1]);
    const list = h("ul", { class: "audit-bar-list" });
    for (const [reason, count] of reasonEntries) {
      const pct = Math.max(4, Math.round((count / maxCount) * 100));
      const retained = retainedCounts ? (retainedCounts[reason] || 0) : count;
      const countLabel = isTruncated ? `${retained} retained / ${count} total` : String(count);
      const head = h("span", { class: "audit-bar-head" }, h("code", {}, reason), h("strong", {}, String(count)));
      const track = h(
        "span",
        { class: "audit-bar-track", "aria-hidden": "true" },
        h("span", { class: "audit-bar-fill", style: { width: `${pct}%` } }),
      );
      if (decisions) {
        const barBtn = h(
          "button",
          {
            type: "button",
            class: "audit-bar-btn",
            "data-reason": reason,
            "aria-pressed": "false",
            "aria-label": `Filter decisions by reason ${reason}: ${countLabel}`,
            onclick: () => {
              onReasonFilterChange(activeReason === reason ? "" : reason);
            },
          },
          head,
          track,
        );
        reasonBarButtons[reason] = barBtn;
        list.appendChild(h("li", { class: "audit-bar-row" }, barBtn));
      } else {
        list.appendChild(h("li", { class: "audit-bar-row" }, head, track));
      }
    }
    reasonCard.appendChild(list);
  }

  const escCard = h("div", { class: "card" }, h("h2", {}, "Escalation & latch state"));
  const escList = h(
    "dl",
    { class: "facts" },
    h("dt", {}, "Kill latched"),
    h("dd", {}, esc.kill_latched ? `Yes (${esc.kill_cause || "manual"})` : "No"),
    h("dt", {}, "RTL requested"),
    h("dd", {}, esc.rtl_requested ? "Yes" : "No"),
    h("dt", {}, "LAND requested"),
    h("dd", {}, esc.land_requested ? "Yes" : "No"),
    h("dt", {}, "Escalation attempts"),
    h("dd", {}, String(esc.escalation_attempts)),
    h("dt", {}, "Confirmed / Exhausted"),
    h("dd", {}, `${esc.escalation_confirmed ? "Yes" : "No"} / ${esc.escalation_exhausted ? "Yes" : "No"}`),
    h("dt", {}, "Last ACK result"),
    h("dd", {}, esc.escalation_last_ack_result === null ? "—" : String(esc.escalation_last_ack_result)),
  );
  escCard.appendChild(escList);
  root.appendChild(h("div", { class: "grid-2" }, reasonCard, escCard));

  // Filterable, paginated decision table + offline local JSON/CSV export
  const tableCard = h("div", { class: "card" }, h("h2", {}, "Decision trail"));
  if (!decisions) {
    tableCard.appendChild(
      h(
        "p",
        { class: "small muted" },
        "This audit file was generated without --include-decisions, so per-step plots and decision rows are omitted. Re-run follow_me.blackbox evaluate with --include-decisions to inspect every step.",
      ),
    );
    root.appendChild(tableCard);
    return;
  }

  const counts = {
    all: filterAuditDecisions(decisions, { filter: "all" }).length,
    clamped: filterAuditDecisions(decisions, { filter: "clamped" }).length,
    passed: filterAuditDecisions(decisions, { filter: "passed" }).length,
    escalated: filterAuditDecisions(decisions, { filter: "escalated" }).length,
  };

  let currentFiltered = filterAuditDecisions(decisions, { filter: activeFilter, reason: activeReason });

  const filterBar = h("div", { class: "audit-filter-bar", role: "group", "aria-label": "Filter decisions" });
  const filterButtons = {};
  let reasonSelect = null;

  const exportStatus = h("p", {
    class: "small muted audit-action-status",
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
  });

  let lastExportMsg = "";
  let repeatExportToggle = false;
  const setExportMsg = (msg, isErr = false) => {
    if (!msg) {
      lastExportMsg = "";
      repeatExportToggle = false;
      exportStatus.textContent = "";
      exportStatus.classList.remove("error");
      return;
    }
    if (msg === lastExportMsg) {
      repeatExportToggle = !repeatExportToggle;
    } else {
      lastExportMsg = msg;
      repeatExportToggle = false;
    }
    exportStatus.textContent = repeatExportToggle ? `${msg}\u00a0` : msg;
    exportStatus.classList.toggle("error", isErr);
  };

  const exportJsonBtn = h(
    "button",
    {
      class: "btn",
      type: "button",
      id: "btn-export-audit-json",
      disabled: currentFiltered.length === 0,
      onclick: () => {
        if (!currentFiltered.length) return;
        try {
          const filename = auditFilteredDownloadName(sourceName, "json");
          const text = serializeFilteredDecisionsJson(data, currentFiltered, {
            filter: activeFilter,
            reason: activeReason,
          });
          triggerBlobDownload({
            text,
            filename,
            mimeType: "application/json",
            revokeDelayMs: 60_000,
          });
          setExportMsg(`Saved ${filename} locally (${currentFiltered.length} decision row${currentFiltered.length === 1 ? "" : "s"}). Nothing was uploaded.`);
        } catch (err) {
          setExportMsg(`Could not export filtered JSON: ${err?.message || err}`, true);
        }
      },
    },
    "Download filtered JSON",
  );

  const exportCsvBtn = h(
    "button",
    {
      class: "btn",
      type: "button",
      id: "btn-export-audit-csv",
      disabled: currentFiltered.length === 0,
      onclick: () => {
        if (!currentFiltered.length) return;
        try {
          const filename = auditFilteredDownloadName(sourceName, "csv");
          const text = serializeFilteredDecisionsCsv(currentFiltered);
          triggerBlobDownload({
            text,
            filename,
            mimeType: "text/csv;charset=utf-8",
            revokeDelayMs: 60_000,
          });
          setExportMsg(`Saved ${filename} locally (${currentFiltered.length} decision row${currentFiltered.length === 1 ? "" : "s"}). Nothing was uploaded.`);
        } catch (err) {
          setExportMsg(`Could not export filtered CSV: ${err?.message || err}`, true);
        }
      },
    },
    "Download filtered CSV",
  );

  const resetBtn = h(
    "button",
    {
      class: "btn audit-reset-btn",
      type: "button",
      hidden: true,
      onclick: () => {
        activeFilter = "all";
        activeReason = "";
        filterButtons.all?.focus();
        applyDecisionFilter();
      },
    },
    "Reset filters",
  );

  function syncFilterControls() {
    for (const [k, node] of Object.entries(filterButtons)) {
      node.setAttribute("aria-pressed", k === activeFilter ? "true" : "false");
    }
    for (const reason of Object.keys(reasonBarButtons)) {
      reasonBarButtons[reason].setAttribute("aria-pressed", reason === activeReason ? "true" : "false");
    }
    if (reasonSelect) reasonSelect.value = activeReason;
    resetBtn.hidden = activeFilter === "all" && activeReason === "";
    const noRows = currentFiltered.length === 0;
    exportJsonBtn.disabled = noRows;
    exportCsvBtn.disabled = noRows;
  }

  const clearExportStatus = () => setExportMsg("");

  let decisionTable = null;
  function applyDecisionFilter() {
    clearExportStatus();
    currentFiltered = filterAuditDecisions(decisions, { filter: activeFilter, reason: activeReason });
    syncFilterControls();
    decisionTable?.updateItems(currentFiltered);
  }

  onReasonFilterChange = (reason) => {
    activeReason = reason;
    if (activeReason && activeFilter === "passed") {
      activeFilter = "all";
    }
    applyDecisionFilter();
  };

  for (const [id, label] of [
    ["all", `All (${counts.all})`],
    ["clamped", `Clamped (${counts.clamped})`],
    ["passed", `Passed (${counts.passed})`],
    ["escalated", `Escalated (${counts.escalated})`],
  ]) {
    const btn = h(
      "button",
      {
        class: "btn",
        type: "button",
        "data-filter": id,
        "aria-pressed": id === activeFilter ? "true" : "false",
        onclick: () => {
          activeFilter = id;
          if (id === "passed" && activeReason) {
            activeReason = "";
          }
          applyDecisionFilter();
        },
      },
      label,
    );
    filterButtons[id] = btn;
    filterBar.appendChild(btn);
  }

  if (reasonEntries.length) {
    reasonSelect = h(
      "select",
      {
        class: "audit-reason-select",
        "aria-label": "Filter by reason code",
        onchange: () => {
          onReasonFilterChange(reasonSelect.value);
        },
      },
      h("option", { value: "" }, "All reasons"),
      ...reasonEntries.map(([reason, count]) => {
        const retained = retainedCounts ? (retainedCounts[reason] || 0) : count;
        const label = isTruncated
          ? `${reason} (${retained} retained / ${count} total)`
          : `${reason} (${count})`;
        return h("option", { value: reason }, label);
      }),
    );
    filterBar.appendChild(reasonSelect);
  }
  filterBar.appendChild(resetBtn);
  const exportGroup = h(
    "div",
    { class: "audit-cli-actions", role: "group", "aria-label": "Export filtered decisions" },
    exportJsonBtn,
    exportCsvBtn,
  );
  tableCard.appendChild(filterBar);
  tableCard.appendChild(exportGroup);
  tableCard.appendChild(exportStatus);

  decisionTable = mountPaginatedTable(tableCard, {
    ariaLabel: "Safety supervisor decisions table",
    alwaysShowSummary: true,
    headers: [
      { label: "Seq", num: true },
      { label: "t (s)", num: true },
      { label: "Local E / N (m)" },
      { label: "Alt (m)", num: true },
      { label: "Raw (Y/F/C)" },
      { label: "Safe (Y/F/C)" },
      { label: "Status" },
      { label: "Reasons" },
    ],
    items: currentFiltered,
    getEmptyText: () => {
      const lifetimeForReason = activeReason ? (data.reason_counts[activeReason] || 0) : 0;
      const retainedForReason = activeReason && retainedCounts ? (retainedCounts[activeReason] || 0) : 0;
      return isTruncated && activeReason && lifetimeForReason > 0 && retainedForReason === 0
        ? `All ${lifetimeForReason} occurrence(s) of "${activeReason}" were in the ${data.dropped_decisions} dropped earlier rows (not retained in this ${data.retained_decisions}-row buffer).`
        : "No decisions match the active filter.";
    },
    formatSummary: ({ start, shown, total, page, totalPages, showBtns }) => {
      const reasonNote = activeReason ? ` · reason: ${activeReason}` : "";
      if (showBtns) {
        return `Showing ${start + 1}–${start + shown} of ${total} matching rows${reasonNote} (page ${page}/${totalPages})`;
      }
      return `Showing all ${total} matching rows${reasonNote}.`;
    },
    renderRow: (d) => {
      const color = decisionColor(d);
      return h(
        "tr",
        {},
        h("td", { class: "num" }, String(d.seq)),
        h("td", { class: "num" }, fmtNum(d.timestamp_s, 2)),
        h("td", {}, `${fmtNum(d.pose_en_m.east_m, 2)}, ${fmtNum(d.pose_en_m.north_m, 2)}`),
        h("td", { class: "num" }, fmtNum(d.altitude_m, 2)),
        h("td", {}, h("code", {}, fmtCmd(d.raw_command))),
        h("td", {}, h("code", {}, fmtCmd(d.safe_command))),
        h("td", {}, makeChip(decisionLabel(d), color)),
        h("td", {}, d.reasons.length ? h("code", { class: "audit-wrap-code" }, d.reasons.join(", ")) : "—"),
      );
    },
  });

  root.appendChild(tableCard);
}

export function renderInspectView(root, classified) {
  const data = classified.data;
  const ws = data.wire_summary;
  const diag = data.adapter_diagnostics;
  const tb = data.telemetry_bounds;
  const priv = data.privacy;

  root.appendChild(
    h(
      "div",
      { class: "audit-banner" },
      makeChip(data.schema, "var(--accent)"),
      makeChip(data.synthetic ? "Synthetic · flight_ready: false" : "Pre-flight · flight_ready: false", "var(--warning)"),
      makeChip("audit_output_geo_free: true", "var(--good)"),
    ),
  );

  // Wire diagnostics KPIs
  const totalErr = diag.framing_error_count + diag.signature_error_count + ws.malformed_packets;
  root.appendChild(
    h(
      "div",
      { class: "kpis" },
      makeKpiTile("Frames", ws.frame_count, `In ${ws.inbound_count} · Out ${ws.outbound_count}`),
      makeKpiTile("Duration", `${fmtNum(ws.duration_s, 2)} s`, `v2: ${ws.mavlink_v2_packets} · v1: ${ws.mavlink_v1_packets}`),
      makeKpiTile("Decoded / Signed", `${diag.frames_decoded} / ${diag.frames_signed_verified}`, `Heartbeats: ${diag.heartbeat_count}`),
      makeKpiTile(
        "Wire & Sig Errors",
        `${diag.framing_error_count} / ${diag.signature_error_count}`,
        `Malformed: ${ws.malformed_packets} · Unknown msgids: ${diag.unknown_msgid_count} · Seq gaps: ${diag.wire_seq_gap_count}`,
        totalErr > 0 ? "crit" : "good",
      ),
      makeKpiTile(
        "Manual Kill",
        diag.manual_kill_latched ? "Latched" : "Clear",
        diag.manual_kill_cause || "No kill latch observed",
        diag.manual_kill_latched ? "crit" : "good",
      ),
    ),
  );

  // Firmware capability + Autopilot & Privacy strip
  const fwCard = h("div", { class: "card" }, h("h2", {}, "Autopilot & firmware capabilities"));
  const fwFacts = h("dl", { class: "facts" });
  const ap = diag.autopilot_state;
  fwFacts.appendChild(h("dt", {}, "Autopilot state"));
  fwFacts.appendChild(
    h("dd", {}, ap ? `armed=${ap.armed}, mode=${ap.custom_mode}, guided_ready=${ap.guided_ready}` : "None decoded"),
  );
  const av = data.autopilot_version;
  fwFacts.appendChild(h("dt", {}, "Firmware version"));
  fwFacts.appendChild(h("dd", {}, av ? `${av.fw_version} (type ${av.fw_type})` : "Not present"));
  fwFacts.appendChild(h("dt", {}, "Capability mask"));
  fwFacts.appendChild(h("dd", {}, av ? `0x${av.capabilities.toString(16)}` : "—"));
  fwFacts.appendChild(h("dt", {}, "Custom version hex"));
  fwFacts.appendChild(h("dd", {}, av ? av.flight_custom_version_hex : "—"));
  fwFacts.appendChild(h("dt", {}, "Hardware UIDs"));
  fwFacts.appendChild(h("dd", {}, "Never emitted (stripped by design)"));
  fwCard.appendChild(fwFacts);

  const privCard = h("div", { class: "card" }, h("h2", {}, "Privacy & local bounds summary"));
  const privFacts = h(
    "dl",
    { class: "facts" },
    h("dt", {}, "Output geo-free"),
    h("dd", {}, priv.audit_output_geo_free ? "Yes (zero lat/lon)" : "No"),
    h("dt", {}, "Capture had global frames"),
    h("dd", {}, priv.contains_global_position_frames ? "Yes" : "No"),
    h("dt", {}, "Stripped global frames"),
    h("dd", {}, String(priv.stripped_global_position_frames)),
    h("dt", {}, "Redacted meta geo keys"),
    h("dd", {}, String(priv.redacted_metadata_geo_keys)),
    h("dt", {}, "Duplicate / stale / restarts"),
    h("dd", {}, `${diag.frames_duplicate} / ${diag.frames_dropped_stale} / ${diag.frames_seq_restarts}`),
  );
  privCard.appendChild(privFacts);
  root.appendChild(h("div", { class: "grid-2" }, fwCard, privCard));

  // Telemetry bounds grid
  const boundsCard = h("div", { class: "card" }, h("h2", {}, "Local & health telemetry bounds"));
  const boundEntries = formatTelemetryBoundsSummary(tb);
  const boundsGrid = h(
    "div",
    { class: "audit-bounds-grid" },
    ...boundEntries.map(({ label, value }) =>
      h("div", { class: "audit-bound-item" }, h("span", { class: "small muted" }, label), h("strong", {}, value)),
    ),
  );
  boundsCard.appendChild(boundsGrid);
  root.appendChild(boundsCard);

  // Message histogram + Parameter readback side-by-side
  const msgCard = h("div", { class: "card" }, h("h2", {}, "MAVLink message histogram"));
  const msgRows = Object.keys(ws.known_msgids)
    .map((name) => ({ name, msgid: String(ws.known_msgids[name].msgid), count: ws.known_msgids[name].count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  for (const unkId of Object.keys(ws.unknown_msgids).sort()) {
    msgRows.push({ name: `UNKNOWN (${unkId})`, msgid: unkId, count: ws.unknown_msgids[unkId] });
  }
  mountPaginatedTable(msgCard, {
    ariaLabel: "MAVLink message histogram",
    headers: [
      { label: "Message" },
      { label: "ID", num: true },
      { label: "Count", num: true },
    ],
    items: msgRows,
    emptyText: "No MAVLink packets found.",
    renderRow: (row) =>
      h("tr", {}, h("td", {}, h("code", {}, row.name)), h("td", { class: "num" }, row.msgid), h("td", { class: "num" }, String(row.count))),
  });

  const paramCard = h("div", { class: "card" }, h("h2", {}, "Parameter readback"));
  const paramFilter = createInspectParameterFilter(data.parameters);
  if (!paramFilter.all.length) {
    paramCard.appendChild(h("p", { class: "small muted" }, "No PARAM_VALUE messages in capture."));
  } else {
    const paramSearch = h("input", {
      type: "search",
      class: "audit-search-input",
      "aria-label": "Search parameters",
      placeholder: "Search parameter name or value…",
    });
    const paramResetBtn = h(
      "button",
      {
        type: "button",
        class: "btn audit-param-reset",
        hidden: true,
      },
      "Reset filters",
    );
    paramCard.appendChild(
      h(
        "div",
        { class: "audit-filter-bar", role: "group", "aria-label": "Filter parameters" },
        paramSearch,
        paramResetBtn,
      ),
    );
    const paramTable = mountPaginatedTable(paramCard, {
      ariaLabel: "Parameter readback table",
      alwaysShowSummary: true,
      headers: [
        { label: "Param" },
        { label: "Value", num: true },
        { label: "Slot", num: true },
      ],
      items: paramFilter.all,
      emptyText: "No parameters match the active filter.",
      renderRow: (p) =>
        h("tr", {}, h("td", {}, h("code", {}, p.name)), h("td", { class: "num" }, fmtNum(p.value, 3)), h("td", { class: "num" }, `${p.index}/${p.count}`)),
    });
    const applyParamFilter = () => {
      const q = paramSearch.value;
      paramResetBtn.hidden = q === "";
      paramTable.updateItems(paramFilter.filter(q));
    };
    paramSearch.addEventListener("input", applyParamFilter);
    paramResetBtn.addEventListener("click", () => {
      paramSearch.value = "";
      paramSearch.focus();
      applyParamFilter();
    });
  }
  root.appendChild(h("div", { class: "grid-2" }, msgCard, paramCard));

  // STATUSTEXT log table
  const stCard = h("div", { class: "card" }, h("h2", {}, "Reassembled STATUSTEXT log"));
  if (diag.statustext_incomplete_dropped > 0) {
    stCard.appendChild(
      h(
        "p",
        { class: "small muted" },
        `${diag.statustext_incomplete_dropped} incomplete multi-chunk STATUSTEXT ${diag.statustext_incomplete_dropped === 1 ? "entry" : "entries"} dropped before completion.`,
      ),
    );
  }
  if (!data.statustexts.length) {
    stCard.appendChild(h("p", { class: "small muted" }, "No STATUSTEXT messages recorded."));
  } else {
    if (data.statustexts_truncated) {
      stCard.appendChild(h("p", { class: "small muted" }, "Truncated at 200 STATUSTEXT entries."));
    }
    const stSevSelect = h(
      "select",
      {
        class: "audit-reason-select",
        "aria-label": "Filter STATUSTEXT by severity",
      },
      h("option", { value: "" }, "All severities"),
      h("option", { value: "4" }, "WARN & worse <= 4"),
      h("option", { value: "3" }, "ERR & worse <= 3"),
      h("option", { value: "2" }, "CRIT & worse <= 2"),
    );
    const stSearch = h("input", {
      type: "search",
      class: "audit-search-input",
      "aria-label": "Search STATUSTEXT messages",
      placeholder: "Search STATUSTEXT message…",
    });
    const stResetBtn = h(
      "button",
      {
        type: "button",
        class: "btn audit-statustext-reset",
        hidden: true,
      },
      "Reset filters",
    );
    stCard.appendChild(
      h(
        "div",
        { class: "audit-filter-bar", role: "group", "aria-label": "Filter STATUSTEXT log" },
        stSevSelect,
        stSearch,
        stResetBtn,
      ),
    );
    const stTable = mountPaginatedTable(stCard, {
      ariaLabel: "STATUSTEXT log",
      alwaysShowSummary: true,
      headers: [
        { label: "t (s)", num: true },
        { label: "Severity" },
        { label: "Chunks", num: true },
        { label: "Message" },
      ],
      items: filterInspectStatustexts(data.statustexts, { maxSeverity: null, query: "" }),
      emptyText: "No STATUSTEXT messages match the active filter.",
      renderRow: (s) => {
        const sev = SEVERITY_LABELS[s.severity] || `SEV ${s.severity}`;
        const sevColor = s.severity <= 3 ? "var(--critical)" : s.severity === 4 ? "var(--warning)" : "var(--accent)";
        return h(
          "tr",
          {},
          h("td", { class: "num" }, fmtNum(s.t_s, 2)),
          h("td", {}, makeChip(sev, sevColor)),
          h("td", { class: "num" }, String(s.chunk_count)),
          h("td", {}, s.text),
        );
      },
    });
    const applyStFilter = () => {
      const maxSeverity = stSevSelect.value === "" ? null : Number(stSevSelect.value);
      const query = stSearch.value;
      stResetBtn.hidden = stSevSelect.value === "" && query === "";
      stTable.updateItems(filterInspectStatustexts(data.statustexts, { maxSeverity, query }));
    };
    stSevSelect.addEventListener("change", applyStFilter);
    stSearch.addEventListener("input", applyStFilter);
    stResetBtn.addEventListener("click", () => {
      stSevSelect.value = "";
      stSearch.value = "";
      stSevSelect.focus();
      applyStFilter();
    });
  }
  root.appendChild(stCard);
}

export function renderDiffView(root, diffData, compareNames = null, onStatus = null) {
  const dc = diffData.decision_comparison;
  const statusChip = diffData.identical
    ? makeChip("✓ IDENTICAL", "var(--good)")
    : makeChip("✕ DIVERGENT", "var(--critical)");

  root.appendChild(
    h(
      "div",
      { class: "audit-banner" },
      makeChip(diffData.schema, "var(--accent)"),
      statusChip,
      makeChip("flight_ready: false", "var(--warning)"),
      diffData.client_side_compare ? makeChip("Client-side 2-file compare", "var(--accent)") : null,
    ),
  );

  if (compareNames) {
    const cli = formatBlackboxDiffCommand(compareNames[0], compareNames[1]);
    const exportFilename = auditDiffDownloadName(compareNames[0], compareNames[1]);
    const actionStatus = h("p", { class: "small muted audit-action-status", hidden: true });

    const setActionMsg = (msg, isErr = false) => {
      actionStatus.hidden = !msg;
      actionStatus.textContent = msg;
      actionStatus.classList.toggle("error", isErr);
      if (typeof onStatus === "function") onStatus(msg, isErr);
    };

    const downloadBtn = h(
      "button",
      {
        class: "btn",
        type: "button",
        id: "btn-download-compare",
        onclick: () => {
          try {
            const jsonText = serializeAuditDiffForExport(diffData);
            triggerBlobDownload({
              text: jsonText,
              filename: exportFilename,
              mimeType: "application/json",
              revokeDelayMs: 60_000,
            });
            setActionMsg(`Saved ${exportFilename} locally from this tab. Nothing was uploaded.`);
          } catch (err) {
            setActionMsg(`Could not export compare JSON: ${err?.message || err}`, true);
          }
        },
      },
      "Download compare JSON",
    );

    const copyBtn = h(
      "button",
      {
        class: "btn",
        type: "button",
        id: "btn-copy-cli",
        onclick: async () => {
          if (
            typeof navigator === "undefined" ||
            !navigator ||
            !navigator.clipboard ||
            typeof navigator.clipboard.writeText !== "function"
          ) {
            setActionMsg("Clipboard copy is unavailable in this browser context; select the command above to copy.", true);
            return;
          }
          try {
            await navigator.clipboard.writeText(cli);
            if (!actionStatus.isConnected) return;
            setActionMsg("Copied blackbox diff CLI command to clipboard.");
          } catch {
            if (!actionStatus.isConnected) return;
            setActionMsg("Clipboard copy was blocked by the browser; select the command above to copy.", true);
          }
        },
      },
      "Copy CLI command",
    );

    root.appendChild(
      h(
        "div",
        { class: "card audit-cli-hint" },
        h("p", { class: "small muted" }, `Comparing local files ${compareNames[0]} (before) vs ${compareNames[1]} (after). For authoritative CLI verification in CI, run:`),
        h("pre", {}, cli),
        h("div", { class: "audit-cli-actions" }, downloadBtn, copyBtn),
        actionStatus,
      ),
    );
  }

  // Signed summary delta KPIs
  const kpis = h("div", { class: "kpis" });
  for (const key of Object.keys(TOTAL_LABELS)) {
    const row = diffData.totals_delta[key];
    if (!row) continue;
    const tone = row.delta === 0 ? "" : key === "clamped_decisions" || key === "kill_latched_decisions"
      ? (row.delta > 0 ? "warn" : "good")
      : "";
    kpis.appendChild(
      makeKpiTile(
        TOTAL_LABELS[key],
        fmtSignedInt(row.delta),
        `${row.before} → ${row.after}`,
        tone,
      ),
    );
  }
  root.appendChild(kpis);

  // Reason deltas + Escalation changes
  const reasonCard = h("div", { class: "card" }, h("h2", {}, "Reason-count deltas"));
  const deltaFilter = createReasonDeltaFilter(
    diffData.reason_count_deltas,
    diffData.added_reasons,
    diffData.removed_reasons,
  );
  if (!deltaFilter.all.length) {
    reasonCard.appendChild(h("p", { class: "small muted" }, "No clamp or escalation reasons in either audit."));
  } else {
    let changedOnly = false;
    const changedBtn = h(
      "button",
      {
        type: "button",
        class: "btn",
        "data-diff-changed-only": true,
        "aria-pressed": "false",
      },
      "Changed only",
    );
    const deltaSearch = h("input", {
      type: "search",
      class: "audit-search-input",
      "aria-label": "Search reason deltas",
      placeholder: "Search reason or change…",
    });
    const deltaResetBtn = h(
      "button",
      {
        type: "button",
        class: "btn audit-delta-reset",
        hidden: true,
      },
      "Reset filters",
    );
    reasonCard.appendChild(
      h(
        "div",
        { class: "audit-filter-bar", role: "group", "aria-label": "Filter reason-count deltas" },
        changedBtn,
        deltaSearch,
        deltaResetBtn,
      ),
    );
    const deltaTable = mountPaginatedTable(reasonCard, {
      ariaLabel: "Reason-count deltas",
      alwaysShowSummary: true,
      headers: [
        { label: "Reason" },
        { label: "Before", num: true },
        { label: "After", num: true },
        { label: "Delta", num: true },
        { label: "Change" },
      ],
      items: deltaFilter.all,
      emptyText: "No reason deltas match the active filter.",
      renderRow: (row) => {
        const tag = row.change === "Added"
          ? makeChip("Added", "var(--warning)")
          : row.change === "Removed"
            ? makeChip("Removed", "var(--good)")
            : row.change === "Changed"
              ? makeChip("Changed", "var(--accent)")
              : makeChip("Unchanged", "var(--muted)");
        return h(
          "tr",
          {},
          h("td", {}, h("code", { class: "audit-wrap-code" }, row.reason)),
          h("td", { class: "num" }, String(row.before)),
          h("td", { class: "num" }, String(row.after)),
          h("td", { class: "num" }, fmtSignedInt(row.delta)),
          h("td", {}, tag),
        );
      },
    });
    const applyDeltaFilter = () => {
      const q = deltaSearch.value;
      changedBtn.setAttribute("aria-pressed", changedOnly ? "true" : "false");
      deltaResetBtn.hidden = !changedOnly && q === "";
      deltaTable.updateItems(deltaFilter.filter({ changedOnly, query: q }));
    };
    changedBtn.addEventListener("click", () => {
      changedOnly = !changedOnly;
      applyDeltaFilter();
    });
    deltaSearch.addEventListener("input", applyDeltaFilter);
    deltaResetBtn.addEventListener("click", () => {
      changedOnly = false;
      deltaSearch.value = "";
      changedBtn.focus();
      applyDeltaFilter();
    });
  }

  const escCard = h("div", { class: "card" }, h("h2", {}, "Escalation & metadata changes"));
  const escKeys = Object.keys(diffData.escalation_changes).sort();
  if (!escKeys.length && !diffData.record_decisions_change) {
    escCard.appendChild(h("p", { class: "small muted" }, "No escalation or recording-flag changes between audits."));
  } else {
    const dl = h("dl", { class: "facts" });
    if (diffData.record_decisions_change) {
      dl.appendChild(h("dt", {}, "record_decisions"));
      dl.appendChild(h("dd", {}, `${diffData.record_decisions_change.before} → ${diffData.record_decisions_change.after}`));
    }
    for (const k of escKeys) {
      const ch = diffData.escalation_changes[k];
      dl.appendChild(h("dt", {}, k));
      dl.appendChild(h("dd", {}, `${String(ch.before)} → ${String(ch.after)}`));
    }
    escCard.appendChild(dl);
  }
  root.appendChild(h("div", { class: "grid-2" }, reasonCard, escCard));

  // Step-by-step divergences
  const divCard = h("div", { class: "card" }, h("h2", {}, "Step-by-step decision comparison"));
  divCard.appendChild(
    h(
      "p",
      { class: "small muted" },
      `Status: ${dc.status} · Compared: ${dc.compared_steps} · Matching: ${dc.matching_steps} · Divergent: ${dc.divergent_steps} (float_tol=${diffData.float_tol}).`,
    ),
  );
  if (!dc.divergences.length) {
    divCard.appendChild(
      h("p", { class: "small muted" }, dc.status === "both_present" ? "Zero step-level divergences." : "Step-by-step list not available on both audits."),
    );
  } else {
    if (dc.divergences_truncated) {
      divCard.appendChild(h("p", { class: "small muted" }, `Showing first ${dc.divergences.length} divergences (truncated).`));
    }
    const divFields = Array.from(
      new Set(dc.divergences.flatMap((d) => (Array.isArray(d.fields) ? d.fields : []))),
    ).sort();
    const divFieldSelect = h(
      "select",
      {
        class: "audit-reason-select",
        "aria-label": "Filter divergences by changed field",
      },
      h("option", { value: "" }, "All fields"),
      ...divFields.map((f) => h("option", { value: f }, f)),
    );
    const divSearch = h("input", {
      type: "search",
      class: "audit-search-input",
      "aria-label": "Search decision divergences",
      placeholder: "Search step, field, or reason…",
    });
    const divResetBtn = h(
      "button",
      {
        type: "button",
        class: "btn audit-div-reset",
        hidden: true,
      },
      "Reset filters",
    );
    divCard.appendChild(
      h(
        "div",
        { class: "audit-filter-bar", role: "group", "aria-label": "Filter decision divergences" },
        divFieldSelect,
        divSearch,
        divResetBtn,
      ),
    );
    const describe = (snap) => {
      if (!snap) return "—";
      const reasons = snap.reasons.length ? snap.reasons.join(", ") : "nominal";
      return `seq=${snap.seq} ${snap.clamped ? "clamped" : "pass"} [${reasons}] cmd=(${fmtCmd(snap.safe_command)})`;
    };
    const divTable = mountPaginatedTable(divCard, {
      ariaLabel: "Step-by-step decision divergences",
      alwaysShowSummary: true,
      headers: [
        { label: "Step", num: true },
        { label: "Changed fields" },
        { label: "Before" },
        { label: "After" },
      ],
      items: filterDecisionDivergences(dc.divergences, { field: "", query: "" }),
      emptyText: "No divergences match the active filter.",
      renderRow: (item) =>
        h(
          "tr",
          {},
          h("td", { class: "num" }, String(item.index)),
          h("td", {}, h("code", {}, item.fields.join(", "))),
          h("td", {}, h("code", { class: "audit-wrap-code" }, describe(item.before))),
          h("td", {}, h("code", { class: "audit-wrap-code" }, describe(item.after))),
        ),
    });
    const applyDivFilter = () => {
      divResetBtn.hidden = divFieldSelect.value === "" && divSearch.value === "";
      divTable.updateItems(
        filterDecisionDivergences(dc.divergences, { field: divFieldSelect.value, query: divSearch.value }),
      );
    };
    divFieldSelect.addEventListener("change", applyDivFilter);
    divSearch.addEventListener("input", applyDivFilter);
    divResetBtn.addEventListener("click", () => {
      divFieldSelect.value = "";
      divSearch.value = "";
      divFieldSelect.focus();
      applyDivFilter();
    });
  }
  root.appendChild(divCard);
}

export function renderGateView(
  root,
  classified,
  { sourceName = "policy-suite.json" } = {},
) {
  const data = classified.data;
  root.appendChild(
    h(
      "div",
      { class: "audit-banner" },
      makeChip(data.schema, "var(--accent)"),
      data.passed ? makeChip("✓ ALL PASSED", "var(--good)") : makeChip("✕ FAILED", "var(--critical)"),
      makeChip(data.synthetic ? "Synthetic · flight_ready: false" : "Pre-flight · flight_ready: false", "var(--warning)"),
    ),
  );

  root.appendChild(
    h(
      "div",
      { class: "kpis" },
      makeKpiTile("Total cases", data.total_cases),
      makeKpiTile("Passed cases", data.passed_cases, "", "good"),
      makeKpiTile("Failed cases", data.failed_cases, "", data.failed_cases > 0 ? "crit" : "good"),
    ),
  );

  const card = h("div", { class: "card" }, h("h2", {}, "Policy-suite case results"));
  let activeStatus = "all";
  let searchQuery = "";
  let currentVisible = filterPolicyGateCases(data.cases, { status: activeStatus, query: searchQuery });

  const gateFilterBar = h("div", {
    class: "audit-filter-bar",
    role: "group",
    "aria-label": "Filter policy gate cases",
  });
  const gateButtons = {};

  const gateExportStatus = h("p", {
    class: "small muted audit-action-status",
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
  });

  let lastGateExportMsg = "";
  let repeatGateExportToggle = false;
  const setGateExportMsg = (msg, isErr = false) => {
    if (!msg) {
      lastGateExportMsg = "";
      repeatGateExportToggle = false;
      gateExportStatus.textContent = "";
      gateExportStatus.classList.remove("error");
      return;
    }
    if (msg === lastGateExportMsg) {
      repeatGateExportToggle = !repeatGateExportToggle;
    } else {
      lastGateExportMsg = msg;
      repeatGateExportToggle = false;
    }
    gateExportStatus.textContent = repeatGateExportToggle ? `${msg}\u00a0` : msg;
    gateExportStatus.classList.toggle("error", isErr);
  };

  const gateExportJsonBtn = h(
    "button",
    {
      class: "btn",
      type: "button",
      id: "btn-export-gate-json",
      disabled: currentVisible.length === 0,
      onclick: () => {
        if (!currentVisible.length) return;
        try {
          const filename = policyGateDownloadName(sourceName, "json");
          const text = serializePolicyGateCasesJson(data, currentVisible, {
            status: activeStatus,
            query: searchQuery,
          });
          triggerBlobDownload({
            text,
            filename,
            mimeType: "application/json",
            revokeDelayMs: 60_000,
          });
          setGateExportMsg(`Saved ${filename} locally (${currentVisible.length} case${currentVisible.length === 1 ? "" : "s"}). Nothing was uploaded.`);
        } catch (err) {
          setGateExportMsg(`Could not export policy gate JSON: ${err?.message || err}`, true);
        }
      },
    },
    "Download filtered JSON",
  );

  const gateExportCsvBtn = h(
    "button",
    {
      class: "btn",
      type: "button",
      id: "btn-export-gate-csv",
      disabled: currentVisible.length === 0,
      onclick: () => {
        if (!currentVisible.length) return;
        try {
          const filename = policyGateDownloadName(sourceName, "csv");
          const text = serializePolicyGateCasesCsv(currentVisible);
          triggerBlobDownload({
            text,
            filename,
            mimeType: "text/csv;charset=utf-8",
            revokeDelayMs: 60_000,
          });
          setGateExportMsg(`Saved ${filename} locally (${currentVisible.length} case${currentVisible.length === 1 ? "" : "s"}). Nothing was uploaded.`);
        } catch (err) {
          setGateExportMsg(`Could not export policy gate CSV: ${err?.message || err}`, true);
        }
      },
    },
    "Download filtered CSV",
  );

  const searchInput = h("input", {
    type: "search",
    class: "audit-search-input",
    "aria-label": "Search policy gate cases",
    placeholder: "Search case ID, reason, or failure…",
    oninput: () => {
      searchQuery = searchInput.value;
      renderGateRows();
      syncGateControls();
    },
  });

  const clearBtn = h(
    "button",
    {
      class: "btn audit-gate-clear",
      type: "button",
      hidden: true,
      onclick: () => {
        activeStatus = "all";
        searchQuery = "";
        searchInput.value = "";
        gateButtons.all?.focus();
        renderGateRows();
        syncGateControls();
      },
    },
    "Reset filters",
  );

  function syncGateControls() {
    for (const [k, node] of Object.entries(gateButtons)) {
      node.setAttribute("aria-pressed", k === activeStatus ? "true" : "false");
    }
    clearBtn.hidden = activeStatus === "all" && searchQuery === "";
    const noRows = currentVisible.length === 0;
    gateExportJsonBtn.disabled = noRows;
    gateExportCsvBtn.disabled = noRows;
  }

  for (const [id, label] of [
    ["all", `All (${data.total_cases})`],
    ["passed", `Passed (${data.passed_cases})`],
    ["failed", `Failed (${data.failed_cases})`],
  ]) {
    const btn = h(
      "button",
      {
        class: "btn",
        type: "button",
        "data-gate-filter": id,
        "aria-pressed": id === activeStatus ? "true" : "false",
        onclick: () => {
          activeStatus = id;
          renderGateRows();
          syncGateControls();
        },
      },
      label,
    );
    gateButtons[id] = btn;
    gateFilterBar.appendChild(btn);
  }
  gateFilterBar.appendChild(searchInput);
  gateFilterBar.appendChild(clearBtn);
  const gateExportGroup = h(
    "div",
    { class: "audit-cli-actions", role: "group", "aria-label": "Export filtered policy gate cases" },
    gateExportJsonBtn,
    gateExportCsvBtn,
  );
  card.appendChild(gateFilterBar);
  card.appendChild(gateExportGroup);
  card.appendChild(gateExportStatus);

  const wrap = h("div", {
    class: "table-wrap audit-table-wrap",
    tabindex: "0",
    role: "region",
    "aria-label": "Policy-suite case results",
  });
  const tbody = h("tbody");
  const summaryBar = h("div", {
    class: "audit-page-bar small muted",
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
  });

  const clearGateExportStatus = () => setGateExportMsg("");

  function renderGateRows() {
    clearGateExportStatus();
    clear(tbody);
    clear(summaryBar);
    wrap.scrollTop = 0;
    currentVisible = filterPolicyGateCases(data.cases, { status: activeStatus, query: searchQuery });

    if (!currentVisible.length) {
      tbody.appendChild(
        h("tr", {}, h("td", { colspan: "7", class: "muted" }, "No policy gate cases match the active filter.")),
      );
    } else {
      for (const c of currentVisible) {
        const reasonsText = Object.keys(c.reason_counts)
          .sort()
          .map((k) => `${k}=${c.reason_counts[k]}`)
          .join(", ");
        tbody.appendChild(
          h(
            "tr",
            {},
            h("td", {}, h("code", { class: "audit-case-id" }, c.id)),
            h("td", {}, c.passed ? makeChip("PASS", "var(--good)") : makeChip("FAIL", "var(--critical)")),
            h("td", { class: "num" }, `${c.total_decisions} (${c.passed_decisions}/${c.clamped_decisions}/${c.escalated_decisions})`),
            h("td", { class: "num" }, `${c.framing_errors} / ${c.signature_errors} / ${c.unknown_msgid_count}`),
            h("td", {}, c.baseline_identical === null ? "—" : c.baseline_identical ? "Identical" : "Mismatch"),
            h("td", {}, reasonsText ? h("code", { class: "audit-wrap-code" }, reasonsText) : "—"),
            h("td", { class: "audit-wrap-code" }, c.failures.length ? c.failures.join("; ") : "—"),
          ),
        );
      }
    }
    summaryBar.appendChild(h("span", {}, `Showing ${currentVisible.length} of ${data.cases.length} cases.`));
  }

  wrap.appendChild(
    h(
      "table",
      { class: "compact audit-table" },
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          h("th", { scope: "col" }, "Case ID"),
          h("th", { scope: "col" }, "Result"),
          h("th", { scope: "col", class: "num" }, "Dec (P/C/E)"),
          h("th", { scope: "col", class: "num" }, "Wire (F/S/U)"),
          h("th", { scope: "col" }, "Baseline"),
          h("th", { scope: "col" }, "Reasons"),
          h("th", { scope: "col" }, "Failures"),
        ),
      ),
      tbody,
    ),
  );
  card.appendChild(wrap);
  card.appendChild(summaryBar);
  renderGateRows();
  syncGateControls();
  root.appendChild(card);
}
