// Zero-upload offline Safety-Audit & Black-Box Inspector UI.
// Plain ES module, DOM-only (textContent, createElement, and createElementNS only).

import {
  ImportRace,
  clear,
  fetchJSON,
  fixed,
  h,
  initPage,
  makeTooltip,
  svg,
  triggerBlobDownload,
} from "./common.js";
import {
  auditDiffDownloadName,
  auditFileSelection,
  classifyAuditPayload,
  compareAuditSummaries,
  computeAltitudeScale,
  filterAuditDecisions,
  filterDecisionDivergences,
  filterInspectParameters,
  filterInspectStatustexts,
  filterPolicyGateCases,
  filterReasonCountDeltas,
  fmtBoundNum as fmtNum,
  formatBlackboxDiffCommand,
  formatTelemetryBoundsSummary,
  parseStrictAuditText,
  serializeAuditDiffForExport,
  tallyRetainedReasons,
} from "./audit-files.js";

const EXAMPLES = {
  baseline: {
    file: "data/audit-example-baseline.json",
    btnId: "btn-ex-baseline",
    label: "Synthetic Safety Audit (nominal hover -> pilot LOITER -> motor spike -> recovery)",
  },
  inspect: {
    file: "data/audit-example-inspect.json",
    btnId: "btn-ex-inspect",
    label: "Synthetic Black-Box Inspect (39-message-capable capture, 27 message types)",
  },
  diff: {
    file: "data/audit-example-diff.json",
    btnId: "btn-ex-diff",
    label: "Synthetic Counterfactual Diff (baseline vs tighter servo & board-voltage thresholds)",
  },
  gate: {
    file: "data/audit-example-gate.json",
    btnId: "btn-ex-gate",
    label: "Synthetic Policy Gate (4 cases: baseline parity + sensor, stick, thrust, tracking, IMU, redundancy & ESC gates)",
  },
};

const PAGE_SIZE = 100;
const MAX_PLOT_CIRCLES = 600;
const MAX_POLYLINE_POINTS = 2000;

function downsampleArray(arr, maxCount) {
  if (arr.length <= maxCount) return arr.slice();
  if (maxCount <= 0) return [];
  if (maxCount === 1) return [arr[0]];
  const out = [];
  const step = (arr.length - 1) / (maxCount - 1);
  let lastIdx = -1;
  for (let k = 0; k < maxCount; k += 1) {
    const idx = k === maxCount - 1 ? arr.length - 1 : Math.round(k * step);
    if (idx !== lastIdx) {
      out.push(arr[idx]);
      lastIdx = idx;
    }
  }
  return out;
}

function downsampleIndices(length, maxCount) {
  if (length <= maxCount) {
    const all = [];
    for (let i = 0; i < length; i += 1) all.push(i);
    return all;
  }
  if (maxCount <= 0) return [];
  if (maxCount === 1) return [0];
  const out = [];
  const step = (length - 1) / (maxCount - 1);
  let lastIdx = -1;
  for (let k = 0; k < maxCount; k += 1) {
    const idx = k === maxCount - 1 ? length - 1 : Math.round(k * step);
    if (idx !== lastIdx) {
      out.push(idx);
      lastIdx = idx;
    }
  }
  return out;
}

function decisionStateKey(dec) {
  if (dec.kill_latched) return 3;
  if (dec.escalated) return 2;
  if (dec.clamped) return 1;
  return 0;
}

function selectBoundedPlotIndices(valid, maxCircles = MAX_PLOT_CIRCLES) {
  const n = valid.length;
  if (n <= maxCircles) return downsampleIndices(n, n);

  // Always prioritize endpoints and state transitions, capping even transitions
  // if a pathological log alternates state on every step.
  const transitions = [];
  for (let i = 0; i < n; i += 1) {
    if (i === 0 || i === n - 1 || decisionStateKey(valid[i]) !== decisionStateKey(valid[i - 1])) {
      transitions.push(i);
    }
  }
  if (transitions.length >= maxCircles) {
    return downsampleArray(transitions, maxCircles);
  }

  const chosen = new Set(transitions);
  const remaining = maxCircles - chosen.size;
  const highlighted = [];
  const nominal = [];
  for (let i = 0; i < n; i += 1) {
    if (chosen.has(i)) continue;
    if (valid[i].clamped || valid[i].escalated) {
      highlighted.push(i);
    } else {
      nominal.push(i);
    }
  }

  if (highlighted.length > 0) {
    const maxHighlightBudget = nominal.length > 0 ? Math.max(1, Math.floor(remaining * 0.75)) : remaining;
    const hBudget = Math.min(highlighted.length, maxHighlightBudget);
    for (const idx of downsampleArray(highlighted, hBudget)) chosen.add(idx);
    const nBudget = Math.min(nominal.length, remaining - hBudget);
    for (const idx of downsampleArray(nominal, nBudget)) chosen.add(idx);
  } else {
    for (const idx of downsampleArray(nominal, remaining)) chosen.add(idx);
  }

  return Array.from(chosen).sort((a, b) => a - b);
}

function mountPaginatedTable(
  card,
  {
    ariaLabel,
    headers,
    items,
    renderRow,
    emptyText,
    getEmptyText = null,
    alwaysShowSummary = false,
    formatSummary = null,
    pageSize = PAGE_SIZE,
  },
) {
  const wrap = h("div", {
    class: "table-wrap audit-table-wrap",
    tabindex: "0",
    role: "region",
    "aria-label": ariaLabel,
  });
  const tbody = h("tbody");
  const headCells = headers.map((col) =>
    h("th", { scope: "col", class: col.num ? "num" : undefined }, col.label),
  );
  wrap.appendChild(
    h(
      "table",
      { class: "compact audit-table" },
      h("thead", {}, h("tr", {}, ...headCells)),
      tbody,
    ),
  );
  card.appendChild(wrap);

  const summarySpan = h("span", { role: "status", "aria-live": "off" });
  const prevBtn = h(
    "button",
    { class: "btn", type: "button", "aria-label": `Previous page of ${ariaLabel}` },
    "Prev",
  );
  const nextBtn = h(
    "button",
    { class: "btn", type: "button", "aria-label": `Next page of ${ariaLabel}` },
    "Next",
  );
  const btnWrap = h("div", { class: "audit-page-btns", hidden: true }, prevBtn, nextBtn);
  const pageBar = h(
    "div",
    { class: "audit-page-bar small muted", hidden: !alwaysShowSummary },
    summarySpan,
    btnWrap,
  );
  card.appendChild(pageBar);

  let currentItems = Array.isArray(items) ? items : [];
  let pageIdx = 0;

  prevBtn.addEventListener("click", () => {
    if (pageIdx <= 0) return;
    const wasActive = document.activeElement === prevBtn;
    pageIdx -= 1;
    wrap.scrollTop = 0;
    renderPage(true);
    if (wasActive && prevBtn.disabled && !nextBtn.disabled) {
      nextBtn.focus();
    }
  });

  nextBtn.addEventListener("click", () => {
    const totalPages = Math.max(1, Math.ceil(currentItems.length / pageSize));
    if (pageIdx >= totalPages - 1) return;
    const wasActive = document.activeElement === nextBtn;
    pageIdx += 1;
    wrap.scrollTop = 0;
    renderPage(true);
    if (wasActive && nextBtn.disabled && !prevBtn.disabled) {
      prevBtn.focus();
    }
  });

  function renderPage(announce = false) {
    clear(tbody);
    const totalPages = Math.max(1, Math.ceil(currentItems.length / pageSize));
    if (pageIdx >= totalPages) pageIdx = totalPages - 1;
    if (pageIdx < 0) pageIdx = 0;

    if (announce) {
      summarySpan.setAttribute("aria-live", "polite");
    }

    if (!currentItems.length) {
      const msg = typeof getEmptyText === "function" ? getEmptyText() : emptyText;
      tbody.appendChild(h("tr", {}, h("td", { colspan: String(headers.length), class: "muted" }, msg)));
      btnWrap.hidden = true;
      pageBar.hidden = !alwaysShowSummary;
      prevBtn.disabled = true;
      nextBtn.disabled = true;
      summarySpan.textContent = typeof formatSummary === "function"
        ? formatSummary({ start: 0, shown: 0, total: 0, page: 1, totalPages: 1, showBtns: false })
        : "Showing 0 matching rows.";
      return;
    }

    const start = pageIdx * pageSize;
    const slice = currentItems.slice(start, start + pageSize);
    for (const item of slice) {
      tbody.appendChild(renderRow(item));
    }

    const showBtns = currentItems.length > pageSize;
    btnWrap.hidden = !showBtns;
    pageBar.hidden = !alwaysShowSummary && !showBtns;
    summarySpan.textContent = typeof formatSummary === "function"
      ? formatSummary({
          start,
          shown: slice.length,
          total: currentItems.length,
          page: pageIdx + 1,
          totalPages,
          showBtns,
        })
      : showBtns
        ? `Showing ${start + 1}–${start + slice.length} of ${currentItems.length} rows (page ${pageIdx + 1}/${totalPages})`
        : `Showing all ${currentItems.length} matching rows.`;
    prevBtn.disabled = pageIdx === 0;
    nextBtn.disabled = pageIdx >= totalPages - 1;
  }

  renderPage(false);
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => {
      if (summarySpan.isConnected) {
        summarySpan.setAttribute("aria-live", "polite");
      }
    });
  }

  return {
    updateItems(nextItems, { announce = true } = {}) {
      currentItems = Array.isArray(nextItems) ? nextItems : [];
      pageIdx = 0;
      wrap.scrollTop = 0;
      renderPage(announce);
    },
  };
}

const SEVERITY_LABELS = {
  0: "EMERG",
  1: "ALERT",
  2: "CRIT",
  3: "ERR",
  4: "WARN",
  5: "NOTICE",
  6: "INFO",
  7: "DEBUG",
};

const TOTAL_LABELS = {
  total_decisions: "Total decisions",
  passed_decisions: "Passed",
  clamped_decisions: "Clamped",
  kill_latched_decisions: "Kill latched",
  retained_decisions: "Retained",
  dropped_decisions: "Dropped",
};

function fmtSignedInt(val) {
  if (val > 0) return `+${val}`;
  if (val < 0) return `−${Math.abs(val)}`;
  return "0";
}

function fmtCmd(cmd) {
  if (!cmd) return "—";
  return `${fmtNum(cmd.yaw, 2)} / ${fmtNum(cmd.forward, 2)} / ${fmtNum(cmd.climb, 2)}`;
}

function makeKpiTile(label, value, sub = "", tone = "") {
  return h(
    "div",
    { class: `card tile${tone ? ` audit-tile-${tone}` : ""}` },
    h("p", { class: "label" }, label),
    h("p", { class: "value" }, String(value)),
    sub ? h("p", { class: "sub" }, sub) : null,
  );
}

function makeChip(text, dotColor = null) {
  return h(
    "span",
    { class: "chip" },
    dotColor ? h("span", { class: "dot", style: { background: dotColor }, "aria-hidden": "true" }) : null,
    text,
  );
}

function decisionColor(dec) {
  if (dec.escalated) return "var(--critical)";
  if (dec.clamped) return "var(--warning)";
  return "var(--good)";
}

function decisionLabel(dec) {
  if (dec.kill_latched) return "Kill latched";
  if (dec.escalated) return "Escalated";
  if (dec.clamped) return "Clamped";
  return "Passed";
}

function drawLocalEnPlot(container, decisions, tooltip) {
  const valid = decisions.filter(
    (d) => d.pose_en_m && Number.isFinite(d.pose_en_m.east_m) && Number.isFinite(d.pose_en_m.north_m),
  );
  if (!valid.length) {
    container.appendChild(h("p", { class: "small muted" }, "No finite local EN positions recorded in decisions."));
    return;
  }

  let minE = 0;
  let maxE = 0;
  let minN = 0;
  let maxN = 0;
  for (const d of valid) {
    minE = Math.min(minE, d.pose_en_m.east_m);
    maxE = Math.max(maxE, d.pose_en_m.east_m);
    minN = Math.min(minN, d.pose_en_m.north_m);
    maxN = Math.max(maxN, d.pose_en_m.north_m);
  }
  const rawSpanE = maxE - minE;
  const rawSpanN = maxN - minN;
  if (!Number.isFinite(rawSpanE) || !Number.isFinite(rawSpanN)) {
    container.appendChild(
      h("p", { class: "small muted" }, "Local EN coordinates exceed finite plot range; inspect exact values in the decision table below."),
    );
    return;
  }

  const spanE = Math.max(4, rawSpanE);
  const spanN = Math.max(4, rawSpanN);
  const padE = spanE * 0.14;
  const padN = spanN * 0.14;
  const loE = minE - padE;
  const hiE = maxE + padE;
  const loN = minN - padN;
  const hiN = maxN + padN;
  const rangeE = hiE - loE;
  const rangeN = hiN - loN;

  const W = 420;
  const H = 280;
  const pad = { left: 46, right: 18, top: 18, bottom: 34 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  // Preserve equal aspect scale so local EN geometry is never distorted.
  const midE = loE + rangeE / 2;
  const midN = loN + rangeN / 2;
  const scale = Math.min(plotW / rangeE, plotH / rangeN);
  if (
    !Number.isFinite(rangeE) || rangeE <= 0 ||
    !Number.isFinite(rangeN) || rangeN <= 0 ||
    !Number.isFinite(midE) || !Number.isFinite(midN) ||
    !Number.isFinite(scale) || scale <= 0
  ) {
    container.appendChild(
      h("p", { class: "small muted" }, "Local EN coordinates exceed finite plot range; inspect exact values in the decision table below."),
    );
    return;
  }

  const cx = pad.left + plotW / 2;
  const cy = pad.top + plotH / 2;
  const sx = (e) => cx + (e - midE) * scale;
  const sy = (n) => cy - (n - midN) * scale;

  const rootSvg = svg("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "audit-svg",
    role: "img",
    "aria-label": "Top-down local East-North trajectory of safety supervisor decisions",
  });

  // Frame
  svg("rect", {
    x: pad.left,
    y: pad.top,
    width: plotW,
    height: plotH,
    fill: "var(--page)",
    stroke: "var(--grid)",
    rx: 6,
  }, rootSvg);

  // Home origin crosshair (0, 0)
  const hx = sx(0);
  const hy = sy(0);
  if (Number.isFinite(hx) && Number.isFinite(hy)) {
    if (hx >= pad.left && hx <= pad.left + plotW) {
      svg("line", {
        x1: hx, y1: pad.top, x2: hx, y2: pad.top + plotH,
        stroke: "var(--grid)", "stroke-dasharray": "4 4",
      }, rootSvg);
    }
    if (hy >= pad.top && hy <= pad.top + plotH) {
      svg("line", {
        x1: pad.left, y1: hy, x2: pad.left + plotW, y2: hy,
        stroke: "var(--grid)", "stroke-dasharray": "4 4",
      }, rootSvg);
    }
    svg("line", { x1: hx - 6, y1: hy, x2: hx + 6, y2: hy, stroke: "var(--ink-2)", "stroke-width": 1.5 }, rootSvg);
    svg("line", { x1: hx, y1: hy - 6, x2: hx, y2: hy + 6, stroke: "var(--ink-2)", "stroke-width": 1.5 }, rootSvg);
    const homeLbl = svg("text", { x: hx + 8, y: hy + 14, class: "halo", "stroke-width": 3 }, rootSvg);
    homeLbl.textContent = "Home (0,0)";
  }

  // Trajectory polyline (downsampled when > 2000 points)
  const polyIndices = downsampleIndices(valid.length, MAX_POLYLINE_POINTS);
  const pts = [];
  for (const idx of polyIndices) {
    const px = sx(valid[idx].pose_en_m.east_m);
    const py = sy(valid[idx].pose_en_m.north_m);
    if (Number.isFinite(px) && Number.isFinite(py)) {
      pts.push(`${fixed(px, 1)},${fixed(py, 1)}`);
    }
  }
  if (pts.length >= 2) {
    svg("polyline", {
      points: pts.join(" "),
      fill: "none",
      stroke: "var(--axis)",
      "stroke-width": 2,
      "stroke-linejoin": "round",
    }, rootSvg);
  }

  // Strictly bounded circle nodes (<= 600) while preserving endpoints & state transitions.
  const dotIndices = selectBoundedPlotIndices(valid, MAX_PLOT_CIRCLES);
  for (const i of dotIndices) {
    const d = valid[i];
    const x = sx(d.pose_en_m.east_m);
    const y = sy(d.pose_en_m.north_m);
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    const color = decisionColor(d);
    const dot = svg("circle", {
      cx: fixed(x, 1),
      cy: fixed(y, 1),
      r: d.escalated ? 5.5 : d.clamped ? 4.8 : 3.8,
      fill: color,
      stroke: "var(--surface)",
      "stroke-width": 1.2,
    }, rootSvg);
    dot.addEventListener("pointerenter", (ev) => {
      tooltip.show(
        `Seq #${d.seq} (${d.timestamp_s !== null ? `${fixed(d.timestamp_s, 1)} s` : "t=—"})`,
        [
          { value: decisionLabel(d), label: d.reasons.length ? d.reasons.join(", ") : "nominal", color },
          { value: `${fixed(d.pose_en_m.east_m, 2)} E, ${fixed(d.pose_en_m.north_m, 2)} N`, label: "m" },
          { value: fmtNum(d.altitude_m, 2, " m"), label: "alt" },
        ],
        ev.clientX,
        ev.clientY,
      );
    });
    dot.addEventListener("pointerleave", () => tooltip.hide());
  }

  // Axis captions
  const xAxisText = svg("text", { x: pad.left + plotW / 2, y: H - 8, "text-anchor": "middle" }, rootSvg);
  xAxisText.textContent = `East (m)  [${fixed(minE, 1)} .. ${fixed(maxE, 1)}]`;
  const yAxisText = svg("text", {
    x: 14,
    y: pad.top + plotH / 2,
    "text-anchor": "middle",
    transform: `rotate(-90 14 ${pad.top + plotH / 2})`,
  }, rootSvg);
  yAxisText.textContent = `North (m)  [${fixed(minN, 1)} .. ${fixed(maxN, 1)}]`;

  container.appendChild(rootSvg);
  container.appendChild(
    h(
      "ul",
      { class: "legend" },
      h("li", {}, h("span", { class: "key", style: { background: "var(--good)" }, "aria-hidden": "true" }), "Passed"),
      h("li", {}, h("span", { class: "key", style: { background: "var(--warning)" }, "aria-hidden": "true" }), "Clamped"),
      h("li", {}, h("span", { class: "key", style: { background: "var(--critical)" }, "aria-hidden": "true" }), "Escalated / Kill"),
    ),
  );
}

function drawAltitudePlot(container, decisions, tooltip) {
  const valid = decisions.filter((d) => Number.isFinite(d.altitude_m));
  if (!valid.length) {
    container.appendChild(h("p", { class: "small muted" }, "No finite local altitude samples recorded."));
    return;
  }
  const useTime = valid.every((d) => Number.isFinite(d.timestamp_s));
  const xVals = valid.map((d, i) => (useTime ? d.timestamp_s : d.seq ?? i + 1));
  let minX = xVals[0];
  let maxX = xVals[0];
  let minAlt = 0;
  let peakAlt = 2;
  for (let i = 0; i < valid.length; i += 1) {
    if (xVals[i] < minX) minX = xVals[i];
    if (xVals[i] > maxX) maxX = xVals[i];
    if (valid[i].altitude_m < minAlt) minAlt = valid[i].altitude_m;
    if (valid[i].altitude_m > peakAlt) peakAlt = valid[i].altitude_m;
  }

  const altScale = computeAltitudeScale(minAlt, peakAlt);
  if (!altScale) {
    container.appendChild(
      h("p", { class: "small muted" }, "Local altitude values exceed finite plot range; inspect exact values in the decision table below."),
    );
    return;
  }
  const { baseAlt, spanAlt, ticks } = altScale;

  const rawSpanX = maxX - minX;
  const linearX = Number.isFinite(rawSpanX) && rawSpanX > 0;

  const W = 420;
  const H = 220;
  const pad = { left: 54, right: 18, top: 18, bottom: 34 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const sxAt = (i) => {
    if (linearX) {
      const px = pad.left + ((xVals[i] - minX) / rawSpanX) * plotW;
      if (Number.isFinite(px)) return px;
    }
    return valid.length <= 1 ? pad.left + plotW / 2 : pad.left + (i / (valid.length - 1)) * plotW;
  };
  const sy = (a) => pad.top + plotH - ((a - baseAlt) / spanAlt) * plotH;

  const rootSvg = svg("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "audit-svg",
    role: "img",
    "aria-label": "Local altitude profile across safety supervisor decisions",
  });

  svg("rect", {
    x: pad.left,
    y: pad.top,
    width: plotW,
    height: plotH,
    fill: "var(--page)",
    stroke: "var(--grid)",
    rx: 6,
  }, rootSvg);

  // Horizontal grid lines (3 ticks)
  for (const val of ticks) {
    const y = sy(val);
    if (!Number.isFinite(y)) continue;
    svg("line", { x1: pad.left, y1: y, x2: pad.left + plotW, y2: y, stroke: "var(--grid)" }, rootSvg);
    const lbl = svg("text", { x: pad.left - 6, y: y + 4, "text-anchor": "end" }, rootSvg);
    lbl.textContent = fixed(val, 1);
  }

  const polyIndices = downsampleIndices(valid.length, MAX_POLYLINE_POINTS);
  const pts = [];
  for (const idx of polyIndices) {
    const px = sxAt(idx);
    const py = sy(valid[idx].altitude_m);
    if (Number.isFinite(px) && Number.isFinite(py)) {
      pts.push(`${fixed(px, 1)},${fixed(py, 1)}`);
    }
  }
  if (pts.length >= 2) {
    svg("polyline", {
      points: pts.join(" "),
      fill: "none",
      stroke: "var(--accent)",
      "stroke-width": 2,
      "stroke-linejoin": "round",
    }, rootSvg);
  }

  const dotIndices = selectBoundedPlotIndices(valid, MAX_PLOT_CIRCLES);
  for (const i of dotIndices) {
    const d = valid[i];
    const px = sxAt(i);
    const py = sy(d.altitude_m);
    if (!Number.isFinite(px) || !Number.isFinite(py)) continue;
    const color = decisionColor(d);
    const dot = svg("circle", {
      cx: fixed(px, 1),
      cy: fixed(py, 1),
      r: d.escalated ? 5 : d.clamped ? 4.4 : 3.4,
      fill: color,
      stroke: "var(--surface)",
      "stroke-width": 1.1,
    }, rootSvg);
    dot.addEventListener("pointerenter", (ev) => {
      tooltip.show(
        `Seq #${d.seq} (${useTime ? `${fixed(xVals[i], 1)} s` : `step ${xVals[i]}`})`,
        [
          { value: `${fixed(d.altitude_m, 2)} m`, label: "local altitude" },
          { value: decisionLabel(d), label: d.reasons.join(", ") || "nominal", color },
        ],
        ev.clientX,
        ev.clientY,
      );
    });
    dot.addEventListener("pointerleave", () => tooltip.hide());
  }

  const xAxisText = svg("text", { x: pad.left + plotW / 2, y: H - 8, "text-anchor": "middle" }, rootSvg);
  xAxisText.textContent = useTime
    ? linearX
      ? `Time (s)  [${fixed(minX, 1)} .. ${fixed(maxX, 1)}]`
      : minX === maxX
        ? `Time (s)  [${fixed(minX, 1)} constant · ${valid.length} steps]`
        : `Decision index  [1 .. ${valid.length}]`
    : linearX
      ? `Decision sequence  [${minX} .. ${maxX}]`
      : `Decision index  [1 .. ${valid.length}]`;
  const yAxisText = svg("text", {
    x: 14,
    y: pad.top + plotH / 2,
    "text-anchor": "middle",
    transform: `rotate(-90 14 ${pad.top + plotH / 2})`,
  }, rootSvg);
  yAxisText.textContent = "Alt (m)";

  container.appendChild(rootSvg);
}

function renderAuditView(root, classified, tooltip) {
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
      h("p", { class: "chart-title" }, "Local EN top-down trajectory"),
      h("p", { class: "chart-sub" }, "Meters east/north from home origin. Local coordinates only — zero latitude/longitude."),
    );
    drawLocalEnPlot(enCard, decisions, tooltip);

    const altCard = h(
      "figure",
      { class: "card audit-plot-card" },
      h("p", { class: "chart-title" }, "Local altitude profile"),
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

  // Filterable, paginated decision table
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

  const filterBar = h("div", { class: "audit-filter-bar", role: "group", "aria-label": "Filter decisions" });
  const filterButtons = {};
  let reasonSelect = null;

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
  }

  let decisionTable = null;
  function applyDecisionFilter() {
    syncFilterControls();
    decisionTable?.updateItems(filterAuditDecisions(decisions, { filter: activeFilter, reason: activeReason }));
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
  tableCard.appendChild(filterBar);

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
    items: filterAuditDecisions(decisions, { filter: activeFilter, reason: activeReason }),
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

function renderInspectView(root, classified) {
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
  const allParams = filterInspectParameters(data.parameters, "");
  if (!allParams.length) {
    paramCard.appendChild(h("p", { class: "small muted" }, "No PARAM_VALUE messages in capture."));
  } else {
    const indexedParams = allParams.map((entry) => ({
      entry,
      nameLower: entry.name.toLowerCase(),
      valLower: entry.value === null || entry.value === undefined ? "" : String(entry.value).toLowerCase(),
      fmtVal: typeof entry.value === "number" && Number.isFinite(entry.value) ? fixed(entry.value, 3) : "",
    }));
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
      items: allParams,
      emptyText: "No parameters match the active filter.",
      renderRow: (p) =>
        h("tr", {}, h("td", {}, h("code", {}, p.name)), h("td", { class: "num" }, fmtNum(p.value, 3)), h("td", { class: "num" }, `${p.index}/${p.count}`)),
    });
    const applyParamFilter = () => {
      const q = paramSearch.value;
      const needle = q.trim().toLowerCase();
      paramResetBtn.hidden = q === "";
      const filtered = !needle
        ? allParams
        : indexedParams
            .filter(
              (row) =>
                row.nameLower.includes(needle) ||
                row.valLower.includes(needle) ||
                row.fmtVal.includes(needle),
            )
            .map((row) => row.entry);
      paramTable.updateItems(filtered);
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

function renderDiffView(root, diffData, compareNames = null, onStatus = null) {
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
  const allDeltas = filterReasonCountDeltas(
    diffData.reason_count_deltas,
    diffData.added_reasons,
    diffData.removed_reasons,
    { changedOnly: false, query: "" },
  );
  if (!allDeltas.length) {
    reasonCard.appendChild(h("p", { class: "small muted" }, "No clamp or escalation reasons in either audit."));
  } else {
    const indexedDeltas = allDeltas.map((row) => ({
      row,
      reasonLower: row.reason.toLowerCase(),
      changeLower: row.change.toLowerCase(),
    }));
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
      items: allDeltas,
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
      const needle = q.trim().toLowerCase();
      changedBtn.setAttribute("aria-pressed", changedOnly ? "true" : "false");
      deltaResetBtn.hidden = !changedOnly && q === "";
      const filtered = !changedOnly && !needle
        ? allDeltas
        : indexedDeltas
            .filter(
              (item) =>
                (!changedOnly || item.row.change !== "Unchanged") &&
                (!needle || item.reasonLower.includes(needle) || item.changeLower.includes(needle)),
            )
            .map((item) => item.row);
      deltaTable.updateItems(filtered);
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

function renderGateView(root, classified) {
  const data = classified.data;
  root.appendChild(
    h(
      "div",
      { class: "audit-banner" },
      makeChip(data.schema, "var(--accent)"),
      data.passed ? makeChip("✓ ALL PASSED", "var(--good)") : makeChip("✕ FAILED", "var(--critical)"),
      makeChip("synthetic · flight_ready: false", "var(--warning)"),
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

  const gateFilterBar = h("div", {
    class: "audit-filter-bar",
    role: "group",
    "aria-label": "Filter policy gate cases",
  });
  const gateButtons = {};

  const searchInput = h("input", {
    type: "search",
    class: "audit-search-input",
    "aria-label": "Search policy gate cases",
    placeholder: "Search case ID, reason, or failure…",
    oninput: () => {
      searchQuery = searchInput.value;
      syncGateControls();
      renderGateRows();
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
        syncGateControls();
        renderGateRows();
      },
    },
    "Reset filters",
  );

  function syncGateControls() {
    for (const [k, node] of Object.entries(gateButtons)) {
      node.setAttribute("aria-pressed", k === activeStatus ? "true" : "false");
    }
    clearBtn.hidden = activeStatus === "all" && searchQuery === "";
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
          syncGateControls();
          renderGateRows();
        },
      },
      label,
    );
    gateButtons[id] = btn;
    gateFilterBar.appendChild(btn);
  }
  gateFilterBar.appendChild(searchInput);
  gateFilterBar.appendChild(clearBtn);
  card.appendChild(gateFilterBar);

  const wrap = h("div", {
    class: "table-wrap audit-table-wrap",
    tabindex: "0",
    role: "region",
    "aria-label": "Policy-suite case results",
  });
  const tbody = h("tbody");
  const summaryBar = h("div", { class: "audit-page-bar small muted" });

  function renderGateRows() {
    clear(tbody);
    clear(summaryBar);
    const visible = filterPolicyGateCases(data.cases, { status: activeStatus, query: searchQuery });

    if (!visible.length) {
      tbody.appendChild(
        h("tr", {}, h("td", { colspan: "7", class: "muted" }, "No policy gate cases match the active filter.")),
      );
    } else {
      for (const c of visible) {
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
    summaryBar.appendChild(h("span", {}, `Showing ${visible.length} of ${data.cases.length} cases.`));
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
  root.appendChild(card);
}

function main() {
  initPage();
  const tooltip = makeTooltip();
  const importRace = new ImportRace();

  const statusEl = document.getElementById("audit-status");
  const viewEl = document.getElementById("audit-view");
  const fileInput = document.getElementById("audit-file-input");
  const forgetBtn = document.getElementById("forget-audit");

  const exButtons = {
    baseline: document.getElementById("btn-ex-baseline"),
    inspect: document.getElementById("btn-ex-inspect"),
    diff: document.getElementById("btn-ex-diff"),
    gate: document.getElementById("btn-ex-gate"),
  };

  function setStatus(message, isError = false) {
    statusEl.textContent = message;
    statusEl.classList.toggle("error", isError);
  }

  function setExamplePressed(activeKey) {
    for (const [key, btn] of Object.entries(exButtons)) {
      if (btn) btn.setAttribute("aria-pressed", key === activeKey ? "true" : "false");
    }
  }

  function renderClassified(classified, compareNames = null) {
    tooltip.hide();
    clear(viewEl);
    if (classified.kind === "audit") {
      renderAuditView(viewEl, classified, tooltip);
    } else if (classified.kind === "inspect") {
      renderInspectView(viewEl, classified);
    } else if (classified.kind === "diff") {
      renderDiffView(viewEl, classified.data, compareNames, setStatus);
    } else if (classified.kind === "gate") {
      renderGateView(viewEl, classified);
    }
  }

  async function loadExample(key) {
    const spec = EXAMPLES[key];
    if (!spec) return;
    const gen = importRace.begin();
    forgetBtn.hidden = true;
    fileInput.value = "";
    setExamplePressed(key);
    setStatus(`Loading ${spec.label}…`);
    try {
      const raw = await fetchJSON(spec.file);
      if (!importRace.isCurrent(gen)) return;
      const classified = classifyAuditPayload(raw);
      renderClassified(classified);
      setStatus(`Showing prebuilt ${spec.label}.`);
    } catch (err) {
      if (!importRace.isCurrent(gen)) return;
      setStatus(`Could not load built-in example: ${err?.message || err}`, true);
    }
  }

  async function openLocalFiles(fileList) {
    let selection;
    try {
      selection = auditFileSelection(fileList);
    } catch (err) {
      importRace.forget();
      setStatus(err.message, true);
      fileInput.value = "";
      return;
    }
    if (!selection) return;

    const files = Array.from(fileList);
    const gen = importRace.begin();
    setStatus(`Validating ${files.map((f) => f.name).join(" and ")} locally…`);
    try {
      const texts = await Promise.all(files.map((f) => f.text()));
      if (!importRace.isCurrent(gen)) return;
      const parsed = texts.map((t) => parseStrictAuditText(t));

      if (files.length === 1) {
        const classified = classifyAuditPayload(parsed[0]);
        forgetBtn.hidden = false;
        setExamplePressed(null);
        renderClassified(classified);
        setStatus(`Loaded local file ${files[0].name} (${classified.schema}). Nothing was uploaded.`);
      } else {
        const compared = compareAuditSummaries(parsed[0], parsed[1]);
        forgetBtn.hidden = false;
        setExamplePressed(null);
        renderClassified({ kind: "diff", schema: compared.schema, data: compared }, [files[0].name, files[1].name]);
        setStatus(`Compared local files ${files[0].name} vs ${files[1].name}. Nothing was uploaded.`);
      }
    } catch (err) {
      if (!importRace.isCurrent(gen)) return;
      setStatus(`Rejected local file: ${err?.message || err}`, true);
    } finally {
      if (importRace.isCurrent(gen)) {
        fileInput.value = "";
      }
    }
  }

  for (const [key, btn] of Object.entries(exButtons)) {
    btn?.addEventListener("click", () => loadExample(key));
  }

  fileInput?.addEventListener("change", () => {
    if (fileInput.files?.length) openLocalFiles(fileInput.files);
  });

  forgetBtn?.addEventListener("click", () => {
    importRace.forget();
    tooltip.hide();
    clear(viewEl);
    fileInput.value = "";
    exButtons.baseline?.focus();
    forgetBtn.hidden = true;
    loadExample("baseline");
  });

  // Drag-and-drop support on the page / dropzone
  let dragDepth = 0;
  window.addEventListener("dragenter", (ev) => {
    ev.preventDefault();
    dragDepth += 1;
    document.body.classList.add("dragging");
  });
  window.addEventListener("dragover", (ev) => {
    ev.preventDefault();
  });
  window.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) document.body.classList.remove("dragging");
  });
  window.addEventListener("drop", (ev) => {
    ev.preventDefault();
    dragDepth = 0;
    document.body.classList.remove("dragging");
    if (ev.dataTransfer?.files?.length) openLocalFiles(ev.dataTransfer.files);
  });

  loadExample("baseline");
}

main();
