// Shared SVG plot renderers, KPI/chip builders, and accessible paginated table helper
// for the offline audit inspector. Plain ES module, DOM-only (textContent, createElement, and createElementNS only).

import { clear, fixed, h, svg } from "./common.js";
import { computeAltitudeScale, fmtBoundNum as fmtNum } from "./audit-files.js";

export const PAGE_SIZE = 100;
export const MAX_PLOT_CIRCLES = 600;
export const MAX_POLYLINE_POINTS = 2000;
export const MAX_KEYBOARD_MARKERS = 24;

export const SEVERITY_LABELS = {
  0: "EMERG",
  1: "ALERT",
  2: "CRIT",
  3: "ERR",
  4: "WARN",
  5: "NOTICE",
  6: "INFO",
  7: "DEBUG",
};

export const TOTAL_LABELS = {
  total_decisions: "Total decisions",
  passed_decisions: "Passed",
  clamped_decisions: "Clamped",
  kill_latched_decisions: "Kill latched",
  retained_decisions: "Retained",
  dropped_decisions: "Dropped",
};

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

function selectPrioritizedIndices(valid, candidateIndices = null, maxCount = MAX_PLOT_CIRCLES) {
  const candidates = candidateIndices ?? downsampleIndices(valid.length, valid.length);
  const n = candidates.length;
  if (n <= maxCount) return candidates.slice();
  if (maxCount <= 0) return [];

  // Always prioritize endpoints and state transitions, capping even transitions
  // if a pathological log alternates state on every step.
  const transitions = [];
  for (let pos = 0; pos < n; pos += 1) {
    const idx = candidates[pos];
    if (
      pos === 0 ||
      pos === n - 1 ||
      decisionStateKey(valid[idx]) !== decisionStateKey(valid[candidates[pos - 1]])
    ) {
      transitions.push(idx);
    }
  }
  if (transitions.length >= maxCount) {
    return downsampleArray(transitions, maxCount);
  }

  const chosen = new Set(transitions);
  const remaining = maxCount - chosen.size;
  const highlighted = [];
  const nominal = [];
  for (const idx of candidates) {
    if (chosen.has(idx)) continue;
    if (valid[idx].clamped || valid[idx].escalated) {
      highlighted.push(idx);
    } else {
      nominal.push(idx);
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

export function fmtSignedInt(val) {
  if (val > 0) return `+${val}`;
  if (val < 0) return `−${Math.abs(val)}`;
  return "0";
}

export function fmtCmd(cmd) {
  if (!cmd) return "—";
  return `${fmtNum(cmd.yaw, 2)} / ${fmtNum(cmd.forward, 2)} / ${fmtNum(cmd.climb, 2)}`;
}

export function makeKpiTile(label, value, sub = "", tone = "") {
  return h(
    "div",
    { class: `card tile${tone ? ` audit-tile-${tone}` : ""}` },
    h("p", { class: "label" }, label),
    h("p", { class: "value" }, String(value)),
    sub ? h("p", { class: "sub" }, sub) : null,
  );
}

export function makeChip(text, dotColor = null) {
  return h(
    "span",
    { class: "chip" },
    dotColor ? h("span", { class: "dot", style: { background: dotColor }, "aria-hidden": "true" }) : null,
    text,
  );
}

export function decisionColor(dec) {
  if (dec.escalated) return "var(--critical)";
  if (dec.clamped) return "var(--warning)";
  return "var(--good)";
}

export function decisionLabel(dec) {
  if (dec.kill_latched) return "Kill latched";
  if (dec.escalated) return "Escalated";
  if (dec.clamped) return "Clamped";
  return "Passed";
}

export function mountPaginatedTable(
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

function bindMarkerInteraction(dot, tooltip, { title, rows, focusable, focusMarkers = null }) {
  const showAtMarker = () => {
    const rect = dot.getBoundingClientRect();
    tooltip.show(title, rows, rect.left + rect.width / 2, rect.top + rect.height / 2, dot);
  };

  dot.addEventListener("pointerenter", (ev) => {
    tooltip.show(title, rows, ev.clientX, ev.clientY, focusable ? dot : null);
  });
  dot.addEventListener("pointerleave", () => {
    if (document.activeElement !== dot) {
      tooltip.hide();
    }
  });

  if (focusable) {
    const setActiveTabStop = () => {
      if (!Array.isArray(focusMarkers) || focusMarkers.length === 0) return;
      for (const marker of focusMarkers) {
        marker.setAttribute("tabindex", marker === dot ? "0" : "-1");
      }
    };

    dot.addEventListener("focus", () => {
      setActiveTabStop();
      showAtMarker();
    });
    dot.addEventListener("blur", () => tooltip.hide());
    dot.addEventListener("click", () => {
      setActiveTabStop();
      showAtMarker();
    });
    dot.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        if (tooltip.element && !tooltip.element.hidden) {
          ev.preventDefault();
          tooltip.hide();
        }
        return;
      }
      if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        showAtMarker();
      } else if (
        Array.isArray(focusMarkers) &&
        focusMarkers.length > 1 &&
        (ev.key === "ArrowRight" || ev.key === "ArrowLeft" || ev.key === "Home" || ev.key === "End")
      ) {
        const curIdx = focusMarkers.indexOf(dot);
        if (curIdx < 0) return;
        let nextIdx = curIdx;
        if (ev.key === "ArrowRight") nextIdx = Math.min(focusMarkers.length - 1, curIdx + 1);
        else if (ev.key === "ArrowLeft") nextIdx = Math.max(0, curIdx - 1);
        else if (ev.key === "Home") nextIdx = 0;
        else if (ev.key === "End") nextIdx = focusMarkers.length - 1;
        ev.preventDefault();
        if (nextIdx !== curIdx) {
          focusMarkers[nextIdx].setAttribute("tabindex", "0");
          dot.setAttribute("tabindex", "-1");
          focusMarkers[nextIdx].focus();
        }
      }
    });
  }
}

export function drawLocalEnPlot(container, decisions, tooltip) {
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
    role: "group",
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

  // Strictly bounded circle nodes (<= 600) with roving-tabindex keyboard markers (<= 24).
  const dotIndices = selectPrioritizedIndices(valid, null, MAX_PLOT_CIRCLES);
  const focusSet = new Set(selectPrioritizedIndices(valid, dotIndices, MAX_KEYBOARD_MARKERS));
  const focusMarkers = [];
  for (const i of dotIndices) {
    const d = valid[i];
    const x = sx(d.pose_en_m.east_m);
    const y = sy(d.pose_en_m.north_m);
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    const color = decisionColor(d);
    const focusable = focusSet.has(i);
    const timeText = d.timestamp_s !== null ? `${fixed(d.timestamp_s, 1)} s` : "t=—";
    const statusText = decisionLabel(d);
    const reasonText = d.reasons.length ? d.reasons.join(", ") : "nominal";
    const attrs = {
      cx: fixed(x, 1),
      cy: fixed(y, 1),
      r: d.escalated ? 5.5 : d.clamped ? 4.8 : 3.8,
      fill: color,
      stroke: "var(--surface)",
      "stroke-width": 1.2,
    };
    if (focusable) {
      attrs.class = "audit-marker";
      attrs.tabindex = focusMarkers.length === 0 ? "0" : "-1";
      attrs.role = "button";
      attrs["aria-label"] = `Seq #${d.seq}, ${timeText}, ${statusText}, ${fixed(d.pose_en_m.east_m, 2)} E, ${fixed(d.pose_en_m.north_m, 2)} N m, alt ${fmtNum(d.altitude_m, 2, " m")}, ${reasonText}`;
    }
    const dot = svg("circle", attrs, rootSvg);
    if (focusable) focusMarkers.push(dot);
    bindMarkerInteraction(dot, tooltip, {
      title: `Seq #${d.seq} (${timeText})`,
      rows: [
        { value: statusText, label: reasonText, color },
        { value: `${fixed(d.pose_en_m.east_m, 2)} E, ${fixed(d.pose_en_m.north_m, 2)} N`, label: "m" },
        { value: fmtNum(d.altitude_m, 2, " m"), label: "alt" },
      ],
      focusable,
      focusMarkers,
    });
  }
  if (focusMarkers.length > 0) {
    const markerHint = focusMarkers.length === 1
      ? focusMarkers.length < valid.length
        ? `1 marker focusable; all ${valid.length} retained decisions appear in the table below`
        : "1 marker focusable"
      : focusMarkers.length < valid.length
        ? `${focusMarkers.length} key markers focusable with Arrow, Home, and End keys; all ${valid.length} retained decisions appear in the table below`
        : `${focusMarkers.length} markers focusable with Arrow, Home, and End keys`;
    rootSvg.setAttribute(
      "aria-label",
      `Top-down local East-North trajectory of safety supervisor decisions (${markerHint})`,
    );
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

export function drawAltitudePlot(container, decisions, tooltip) {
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
    role: "group",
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

  const dotIndices = selectPrioritizedIndices(valid, null, MAX_PLOT_CIRCLES);
  const focusSet = new Set(selectPrioritizedIndices(valid, dotIndices, MAX_KEYBOARD_MARKERS));
  const focusMarkers = [];
  for (const i of dotIndices) {
    const d = valid[i];
    const px = sxAt(i);
    const py = sy(d.altitude_m);
    if (!Number.isFinite(px) || !Number.isFinite(py)) continue;
    const color = decisionColor(d);
    const focusable = focusSet.has(i);
    const xText = useTime ? `${fixed(xVals[i], 1)} s` : `step ${xVals[i]}`;
    const statusText = decisionLabel(d);
    const reasonText = d.reasons.join(", ") || "nominal";
    const attrs = {
      cx: fixed(px, 1),
      cy: fixed(py, 1),
      r: d.escalated ? 5 : d.clamped ? 4.4 : 3.4,
      fill: color,
      stroke: "var(--surface)",
      "stroke-width": 1.1,
    };
    if (focusable) {
      attrs.class = "audit-marker";
      attrs.tabindex = focusMarkers.length === 0 ? "0" : "-1";
      attrs.role = "button";
      attrs["aria-label"] = `Seq #${d.seq}, ${xText}, alt ${fixed(d.altitude_m, 2)} m, ${statusText}, ${reasonText}`;
    }
    const dot = svg("circle", attrs, rootSvg);
    if (focusable) focusMarkers.push(dot);
    bindMarkerInteraction(dot, tooltip, {
      title: `Seq #${d.seq} (${xText})`,
      rows: [
        { value: `${fixed(d.altitude_m, 2)} m`, label: "local altitude" },
        { value: statusText, label: reasonText, color },
      ],
      focusable,
      focusMarkers,
    });
  }
  if (focusMarkers.length > 0) {
    const markerHint = focusMarkers.length === 1
      ? focusMarkers.length < valid.length
        ? `1 marker focusable; all ${valid.length} retained decisions appear in the table below`
        : "1 marker focusable"
      : focusMarkers.length < valid.length
        ? `${focusMarkers.length} key markers focusable with Arrow, Home, and End keys; all ${valid.length} retained decisions appear in the table below`
        : `${focusMarkers.length} markers focusable with Arrow, Home, and End keys`;
    rootSvg.setAttribute(
      "aria-label",
      `Local altitude profile across safety supervisor decisions (${markerHint})`,
    );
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
