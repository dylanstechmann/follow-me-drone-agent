// Zero-upload offline Safety-Audit & Black-Box Inspector entrypoint.
// Plain ES module, DOM-only (textContent, createElement, and createElementNS only).

import {
  ImportRace,
  clear,
  fetchJSON,
  initPage,
  makeTooltip,
} from "./common.js";
import {
  auditFileSelection,
  classifyAuditPayload,
  compareAuditSummaries,
  parseStrictAuditText,
} from "./audit-files.js";
import {
  renderAuditView,
  renderDiffView,
  renderGateView,
  renderInspectView,
} from "./audit-views.js";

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

  let lastStatusMsg = "";
  let repeatStatusToggle = false;
  function setStatus(message, isError = false) {
    if (!message) {
      lastStatusMsg = "";
      repeatStatusToggle = false;
      statusEl.textContent = "";
      statusEl.classList.remove("error");
      return;
    }
    if (message === lastStatusMsg) {
      repeatStatusToggle = !repeatStatusToggle;
    } else {
      lastStatusMsg = message;
      repeatStatusToggle = false;
    }
    statusEl.textContent = repeatStatusToggle ? `${message}\u00a0` : message;
    statusEl.classList.toggle("error", isError);
  }

  function setExamplePressed(activeKey) {
    for (const [key, btn] of Object.entries(exButtons)) {
      if (btn) btn.setAttribute("aria-pressed", key === activeKey ? "true" : "false");
    }
  }

  function renderClassified(classified, { compareNames = null, sourceName = "" } = {}) {
    tooltip.hide();
    clear(viewEl);
    if (classified.kind === "audit") {
      renderAuditView(viewEl, classified, tooltip, {
        sourceName: sourceName || "safety-audit.json",
      });
    } else if (classified.kind === "inspect") {
      renderInspectView(viewEl, classified);
    } else if (classified.kind === "diff") {
      renderDiffView(viewEl, classified.data, compareNames, setStatus);
    } else if (classified.kind === "gate") {
      renderGateView(viewEl, classified, {
        sourceName: sourceName || "policy-suite.json",
      });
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
      renderClassified(classified, { sourceName: spec.file });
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
        renderClassified(classified, { sourceName: files[0].name });
        setStatus(`Loaded local file ${files[0].name} (${classified.schema}). Nothing was uploaded.`);
      } else {
        const compared = compareAuditSummaries(parsed[0], parsed[1]);
        forgetBtn.hidden = false;
        setExamplePressed(null);
        renderClassified(
          { kind: "diff", schema: compared.schema, data: compared },
          { compareNames: [files[0].name, files[1].name] },
        );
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
