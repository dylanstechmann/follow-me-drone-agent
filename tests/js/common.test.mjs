import assert from "node:assert/strict";
import { test } from "node:test";
import { modeInfo, sourceInfo, triggerBlobDownload } from "../../site/assets/common.js";

test("sourceInfo avoids Object.prototype collisions and labels range-only sources cleanly", () => {
  const ctor = sourceInfo("constructor");
  assert.equal(typeof ctor.label, "string");
  assert.equal(ctor.label, "constructor");
  assert.equal(ctor.other, true);

  const proto = sourceInfo("__proto__");
  assert.equal(typeof proto.label, "string");
  assert.notEqual(proto.label, "undefined");
  assert.ok(proto.label.length > 0);
  assert.equal(proto.other, true);

  const toStringInfo = sourceInfo("toString");
  assert.equal(toStringInfo.label, "toString");
  assert.equal(toStringInfo.other, true);

  const ble = sourceInfo("companion_ble");
  assert.equal(ble.label, "Companion BLE");
  assert.equal(ble.color, "var(--s-other)");

  const tof = sourceInfo("tof");
  assert.equal(tof.label, "ToF");
  assert.equal(tof.color, "var(--s-other)");
});

test("modeInfo avoids Object.prototype collisions", () => {
  assert.equal(modeInfo("constructor").label, "constructor");
  assert.equal(modeInfo("__proto__").label, "__proto__");
});

function withDownloadEnv({ clickThrows = false } = {}, fn) {
  const saved = {
    Blob: globalThis.Blob,
    URL: globalThis.URL,
    document: globalThis.document,
    window: globalThis.window,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
  };
  const revokedUrls = [];
  const createdLinks = [];
  const scheduledTimers = new Map();
  const pagehideListeners = [];
  let nextTimerId = 1;
  let nextBlobId = 1;

  globalThis.Blob = class FakeBlob {
    constructor(parts, options) {
      this.parts = parts;
      this.type = options?.type;
    }
  };
  globalThis.URL = {
    createObjectURL(blob) {
      return `blob:mock-${nextBlobId++}:${blob.type}`;
    },
    revokeObjectURL(url) {
      revokedUrls.push(url);
    },
  };
  const body = {
    appendChild(node) {
      node.parentNode = body;
      node.appended = true;
    },
  };
  globalThis.document = {
    body,
    createElement(tag) {
      const attrs = {};
      const node = {
        tagName: tag.toUpperCase(),
        attrs,
        parentNode: null,
        appended: false,
        removed: false,
        clicked: false,
        setAttribute(k, v) {
          attrs[k] = v;
        },
        click() {
          node.clicked = true;
          if (clickThrows) throw new Error("click blocked");
        },
        remove() {
          node.removed = true;
          node.parentNode = null;
        },
      };
      createdLinks.push(node);
      return node;
    },
  };
  globalThis.window = {
    addEventListener(type, listener, opts) {
      if (type === "pagehide") pagehideListeners.push({ listener, once: Boolean(opts?.once) });
    },
    removeEventListener(type, listener) {
      if (type === "pagehide") {
        for (let i = pagehideListeners.length - 1; i >= 0; i -= 1) {
          if (pagehideListeners[i].listener === listener) pagehideListeners.splice(i, 1);
        }
      }
    },
  };
  globalThis.setTimeout = (cb, delay) => {
    const id = nextTimerId++;
    scheduledTimers.set(id, { cb, delay, cleared: false });
    return id;
  };
  globalThis.clearTimeout = (id) => {
    const entry = scheduledTimers.get(id);
    if (entry) {
      entry.cleared = true;
      scheduledTimers.delete(id);
    }
  };

  try {
    return fn({
      revokedUrls,
      createdLinks,
      scheduledTimers,
      pagehideListeners,
      firePagehide() {
        const snapshot = pagehideListeners.slice();
        for (const item of snapshot) {
          if (item.once) {
            const idx = pagehideListeners.indexOf(item);
            if (idx !== -1) pagehideListeners.splice(idx, 1);
          }
          item.listener();
        }
      },
    });
  } finally {
    globalThis.Blob = saved.Blob;
    globalThis.URL = saved.URL;
    globalThis.document = saved.document;
    globalThis.window = saved.window;
    globalThis.setTimeout = saved.setTimeout;
    globalThis.clearTimeout = saved.clearTimeout;
  }
}

test("triggerBlobDownload validates inputs and missing browser APIs fail closed", () => {
  assert.throws(() => triggerBlobDownload(), /Download payload must be a string/);
  assert.throws(() => triggerBlobDownload({ text: 42, filename: "out.json" }), /Download payload must be a string/);
  assert.throws(() => triggerBlobDownload({ text: "{}", filename: "" }), /Download filename must be a non-empty string/);
  assert.throws(() => triggerBlobDownload({ text: "{}", filename: null }), /Download filename must be a non-empty string/);
  // In Node without Blob/URL/document stubs, fails cleanly with descriptive Error
  assert.throws(
    () => triggerBlobDownload({ text: "{}", filename: "out.json" }),
    /Local file download is not available in this browser environment/,
  );
});

test("triggerBlobDownload removes link and revokes objectUrl on click() throw", () => {
  withDownloadEnv({ clickThrows: true }, ({ revokedUrls, createdLinks, scheduledTimers, pagehideListeners }) => {
    assert.throws(() => triggerBlobDownload({ text: '{"ok":true}', filename: "audit.json" }), /click blocked/);
    assert.equal(createdLinks.length, 1);
    assert.equal(createdLinks[0].appended, true);
    assert.equal(createdLinks[0].clicked, true);
    assert.equal(createdLinks[0].removed, true);
    assert.equal(createdLinks[0].parentNode, null);
    assert.deepEqual(revokedUrls, ["blob:mock-1:application/json"]);
    assert.equal(scheduledTimers.size, 0);
    assert.equal(pagehideListeners.length, 0);
  });
});

test("triggerBlobDownload revokes objectUrl once via 60s timeout or early pagehide", () => {
  // Case A: 60_000 ms timer fires first -> revokes once and detaches pagehide
  withDownloadEnv({}, ({ revokedUrls, createdLinks, scheduledTimers, pagehideListeners, firePagehide }) => {
    triggerBlobDownload({ text: "{}", filename: "compare.diff.json" });
    assert.equal(createdLinks[0].attrs.download, "compare.diff.json");
    assert.equal(createdLinks[0].removed, true);
    assert.equal(scheduledTimers.size, 1);
    const timer = scheduledTimers.get(1);
    assert.equal(timer.delay, 60_000);
    assert.equal(pagehideListeners.length, 1);

    timer.cb();
    assert.deepEqual(revokedUrls, ["blob:mock-1:application/json"]);
    assert.equal(pagehideListeners.length, 0);

    firePagehide();
    assert.equal(revokedUrls.length, 1);
  });

  // Case B: pagehide fires early -> clears timer and revokes once
  withDownloadEnv({}, ({ revokedUrls, scheduledTimers, pagehideListeners, firePagehide }) => {
    triggerBlobDownload({ text: "{}", filename: "early.json" });
    const timer = scheduledTimers.get(1);
    assert.equal(timer.delay, 60_000);
    firePagehide();
    assert.deepEqual(revokedUrls, ["blob:mock-1:application/json"]);
    assert.equal(timer.cleared, true);
    assert.equal(scheduledTimers.size, 0);
    assert.equal(pagehideListeners.length, 0);

    // Even if the cleared timer callback were invoked, revocation remains idempotent (once)
    timer.cb();
    assert.equal(revokedUrls.length, 1);
  });
});
