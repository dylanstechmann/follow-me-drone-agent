import assert from "node:assert/strict";
import { test } from "node:test";
import { askWorker, createPyodideLoader, stringifyStrictJson } from "../../site/assets/python.js";
import {
  SETUP_PYTHON,
  STEP_PYTHON,
  handleWorkerMessage,
  serializeSetupPayload,
  serializeStepPayload,
} from "../../site/assets/follow-worker.js";

test("serializeSetupPayload validates hfov and aspect and closes getter TOCTOU and toJSON traps", () => {
  assert.deepEqual(
    JSON.parse(serializeSetupPayload({ kind: "setup", hfov: 70, aspect: 4 / 3 })),
    { hfov: 70, aspect: 4 / 3 },
  );
  for (const bad of [
    null,
    [],
    "bad",
    { hfov: 5, aspect: 1.5 },
    { hfov: 175, aspect: 1.5 },
    { hfov: NaN, aspect: 1.5 },
    { hfov: Infinity, aspect: 1.5 },
    { hfov: "70", aspect: 1.5 },
    { hfov: true, aspect: 1.5 },
    { hfov: 70, aspect: 0 },
    { hfov: 70, aspect: -1 },
    { hfov: 70, aspect: NaN },
    { hfov: 70, aspect: Infinity },
    { hfov: 70, aspect: 1e-20 },
    { hfov: 70, aspect: 1e-309 },
    { hfov: 70, aspect: 1e308 },
    { hfov: 70, aspect: "1.33" },
  ]) {
    assert.throws(() => serializeSetupPayload(bad), /setup/i, String(bad));
  }

  let reads = 0;
  const trap = {
    aspect: 4 / 3,
    get hfov() {
      reads += 1;
      return reads === 1 ? 70 : NaN;
    },
  };
  Object.defineProperty(trap, "toJSON", { enumerable: false, value: () => ({ evil: true }) });
  assert.deepEqual(JSON.parse(serializeSetupPayload(trap)), { hfov: 70, aspect: 4 / 3 });
  assert.equal(reads, 1);
});

test("serializeStepPayload validates now and box, allows null/zero-height box, and closes getter TOCTOU and toJSON traps", () => {
  assert.deepEqual(JSON.parse(serializeStepPayload({ now: 1.25, box: null })), { now: 1.25, box: null });
  assert.deepEqual(
    JSON.parse(serializeStepPayload({ now: 2.0, box: { cx: 0.5, cy: 0.5, height: 0.0 } })),
    { now: 2.0, box: { cx: 0.5, cy: 0.5, height: 0 } },
  );
  for (const bad of [
    null,
    [],
    { now: NaN, box: null },
    { now: Infinity, box: null },
    { now: "1.0", box: null },
    { now: true, box: null },
    { now: 1.0, box: "bad" },
    { now: 1.0, box: [] },
    { now: 1.0, box: new Date() },
    { now: 1.0, box: { cx: NaN, cy: 0.5, height: 0.3 } },
    { now: 1.0, box: { cx: 0.5, cy: Infinity, height: 0.3 } },
    { now: 1.0, box: { cx: 0.5, cy: 0.5, height: NaN } },
    { now: 1.0, box: { cx: 0.5, cy: 0.5, height: -0.1 } },
    { now: 1.0, box: { cx: 0.5, cy: 0.5, height: "0.3" } },
    { now: 1.0, box: { cx: 0.5, cy: 0.5 } },
  ]) {
    assert.throws(() => serializeStepPayload(bad), /frame/i, String(bad));
  }

  let heightReads = 0;
  const boxTrap = {
    cx: 0.5,
    cy: 0.5,
    get height() {
      heightReads += 1;
      return heightReads === 1 ? 0.35 : NaN;
    },
  };
  Object.defineProperty(boxTrap, "toJSON", { enumerable: false, value: () => ({ evil: true }) });
  assert.deepEqual(
    JSON.parse(serializeStepPayload({ now: 3.0, box: boxTrap })),
    { now: 3.0, box: { cx: 0.5, cy: 0.5, height: 0.35 } },
  );
  assert.equal(heightReads, 1);
});

function makeMockPyodide({ throwOnRun = null, throwOnMissingDelete = false } = {}) {
  const store = new Map();
  const deleted = [];
  const ran = [];
  return {
    store,
    deleted,
    ran,
    globals: {
      set(k, v) { store.set(k, v); },
      delete(k) {
        deleted.push(k);
        if (!store.has(k) && throwOnMissingDelete) throw new Error(`missing key ${k}`);
        return store.delete(k);
      },
    },
    runPython(code) {
      ran.push(code);
      const err = typeof throwOnRun === "function" ? throwOnRun() : throwOnRun;
      if (err) throw err;
      return '{"mode":"tracking"}';
    },
  };
}

test("handleWorkerMessage rejects unknown kind and bad payloads pre-load, runs setup/step, and cleans globals in finally", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    let loads = 0;
    const countLoad = async () => { loads += 1; return makeMockPyodide(); };

    for (const badEvent of [null, undefined, { data: null }, { data: "bad" }]) {
      await handleWorkerMessage(badEvent, countLoad);
    }
    assert.equal(loads, 0);
    assert.equal(posted.length, 0);

    // Unknown kind refused BEFORE load().
    await handleWorkerMessage({ data: { id: 1, kind: "bogus" } }, countLoad);
    assert.equal(loads, 0);
    assert.equal(posted.length, 1);
    assert.equal(posted[0].id, 1);
    assert.match(posted[0].error, /kind/i);

    // Bad setup and bad step refused BEFORE load().
    posted.length = 0;
    await handleWorkerMessage({ data: { id: 2, kind: "setup", hfov: 70, aspect: NaN } }, countLoad);
    await handleWorkerMessage({ data: { id: 3, kind: "step", now: 1.0, box: { cx: 0.5, cy: 0.5, height: -1 } } }, countLoad);
    assert.equal(loads, 0);
    assert.equal(posted.length, 2);
    assert.match(posted[0].error, /setup/i);
    assert.match(posted[1].error, /frame/i);

    // Valid setup and step execute expected Python and clean up globals in finally.
    posted.length = 0;
    const pyOk = makeMockPyodide({ throwOnMissingDelete: true });
    await handleWorkerMessage({ data: { id: 4, kind: "setup", hfov: 70, aspect: 4 / 3 } }, async () => pyOk);
    await handleWorkerMessage({ data: { id: 5, kind: "step", now: 1.0, box: { cx: 0.5, cy: 0.5, height: 0.3 } } }, async () => pyOk);
    assert.deepEqual(posted, [
      { id: 4, ok: true },
      { id: 5, tick: '{"mode":"tracking"}' },
    ]);
    assert.deepEqual(pyOk.ran, [SETUP_PYTHON, STEP_PYTHON]);
    assert.equal(pyOk.store.size, 0);
    assert.deepEqual(pyOk.deleted, [
      "setup_json", "s", "frame_json", "f",
      "setup_json", "s", "frame_json", "f",
    ]);

    // Throw during runPython still clears globals via JS finally.
    posted.length = 0;
    const pyFail = makeMockPyodide({ throwOnRun: Object.assign(new Error("ValueError: boom"), { type: "ValueError" }) });
    await handleWorkerMessage({ data: { id: 6, kind: "step", now: 1.0, box: null } }, async () => pyFail);
    assert.equal(posted[0].error, "boom");
    assert.equal(pyFail.store.size, 0);
    assert.deepEqual(pyFail.deleted, ["setup_json", "s", "frame_json", "f"]);
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});

test("follow-worker createPyodideLoader retries startup PythonError and keeps healthy runtime on post-load errors", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    let attempts = 0;
    const healthy = makeMockPyodide();
    const retryLoader = createPyodideLoader(async () => {
      attempts += 1;
      if (attempts === 1) {
        throw Object.assign(new Error("ImportError: transient"), { type: "ImportError" });
      }
      return healthy;
    });
    await handleWorkerMessage({ data: { id: 10, kind: "setup", hfov: 70, aspect: 1.5 } }, retryLoader);
    assert.equal(attempts, 1);
    assert.match(posted[0].error, /ImportError/);
    posted.length = 0;
    await handleWorkerMessage({ data: { id: 11, kind: "setup", hfov: 70, aspect: 1.5 } }, retryLoader);
    assert.equal(attempts, 2);
    assert.deepEqual(posted, [{ id: 11, ok: true }]);
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});

function makeMockWorker({ onPost } = {}) {
  const listeners = new Map();
  return {
    listeners,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    emit(type, event) {
      for (const fn of [...(listeners.get(type) || [])]) fn(event);
    },
    postMessage(msg, transfer) {
      if (onPost) onPost(msg, transfer, this);
    },
  };
}

test("askWorker resolves matching replies, ignores non-object/other-id messages, and rejects on error, messageerror, and postMessage throw", async () => {
  // Normal resolution ignores null/wrong-id messages and cleans up listeners.
  let fatalCalls = 0;
  const okWorker = makeMockWorker({
    onPost(msg, _transfer, selfWorker) {
      queueMicrotask(() => {
        selfWorker.emit("message", { data: null });
        selfWorker.emit("message", { data: { id: msg.id + 999, ok: false } });
        selfWorker.emit("message", { data: { id: msg.id, ok: true } });
      });
    },
  });
  const reply = await askWorker(okWorker, { kind: "setup" }, [], { onFatal: () => { fatalCalls += 1; } });
  assert.equal(reply.ok, true);
  assert.equal(fatalCalls, 0);
  for (const set of okWorker.listeners.values()) assert.equal(set.size, 0);

  // Worker reply with error field rejects without calling onFatal.
  const errReplyWorker = makeMockWorker({
    onPost(msg, _transfer, selfWorker) {
      queueMicrotask(() => selfWorker.emit("message", { data: { id: msg.id, error: "bad fov" } }));
    },
  });
  await assert.rejects(
    () => askWorker(errReplyWorker, { kind: "setup" }, [], { onFatal: () => { fatalCalls += 1; } }),
    /bad fov/,
  );
  assert.equal(fatalCalls, 0);

  // Worker "error" event rejects and calls onFatal.
  const crashWorker = makeMockWorker({
    onPost(_msg, _transfer, selfWorker) {
      queueMicrotask(() => selfWorker.emit("error", { message: "script crash" }));
    },
  });
  await assert.rejects(
    () => askWorker(crashWorker, { kind: "step" }, [], { onFatal: () => { fatalCalls += 1; } }),
    /Worker failed: script crash/,
  );
  assert.equal(fatalCalls, 1);
  for (const set of crashWorker.listeners.values()) assert.equal(set.size, 0);

  // Worker "messageerror" event rejects and calls onFatal.
  const msgErrWorker = makeMockWorker({
    onPost(_msg, _transfer, selfWorker) {
      queueMicrotask(() => selfWorker.emit("messageerror", {}));
    },
  });
  await assert.rejects(
    () => askWorker(msgErrWorker, { kind: "step" }, [], { onFatal: () => { fatalCalls += 1; } }),
    /unreadable message/i,
  );
  assert.equal(fatalCalls, 2);

  // Synchronous postMessage throw rejects cleanly and calls onFatal.
  const throwWorker = makeMockWorker({
    onPost() {
      throw new Error("detached buffer");
    },
  });
  await assert.rejects(
    () => askWorker(throwWorker, { kind: "step" }, [], { onFatal: () => { fatalCalls += 1; } }),
    /detached buffer/,
  );
  assert.equal(fatalCalls, 3);
  for (const set of throwWorker.listeners.values()) assert.equal(set.size, 0);
});

test("stringifyStrictJson rejects boxed Number(NaN)/Number(Infinity) and askWorker handles id: 0, empty error, missing removeEventListener, multi-error, and throwing onFatal", async () => {
  assert.throws(() => stringifyStrictJson({ v: new Number(NaN) }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ v: new Number(Infinity) }), /non-finite/i);
  assert.throws(() => stringifyStrictJson([new Number(-Infinity)]), /non-finite/i);
  assert.equal(stringifyStrictJson({ v: new Number(3) }), '{"v":3}');
  assert.equal(stringifyStrictJson({ v: Object.assign(new Number(3), { valueOf: () => NaN }) }), '{"v":3}');

  // Missing removeEventListener rejects immediately.
  await assert.rejects(
    () => askWorker({ addEventListener() {}, postMessage() {} }, { kind: "setup" }),
    /Worker is unavailable/i,
  );

  // Explicit falsy id: 0 is preserved and resolved.
  const idZeroWorker = makeMockWorker({
    onPost(msg, _transfer, selfWorker) {
      assert.equal(msg.id, 0);
      queueMicrotask(() => selfWorker.emit("message", { data: { id: 0, ok: true } }));
    },
  });
  const reply0 = await askWorker(idZeroWorker, { id: 0, kind: "setup" });
  assert.deepEqual(reply0, { id: 0, ok: true });

  // Empty-string error property rejects rather than resolving.
  const emptyErrWorker = makeMockWorker({
    onPost(msg, _transfer, selfWorker) {
      queueMicrotask(() => selfWorker.emit("message", { data: { id: msg.id, error: "" } }));
    },
  });
  await assert.rejects(
    () => askWorker(emptyErrWorker, { kind: "setup" }),
    /Worker returned an error/i,
  );

  // Multiple error events invoke onFatal only once, and a throwing onFatal does not mask rejection.
  let multiFatalCalls = 0;
  const multiErrWorker = makeMockWorker({
    onPost(_msg, _transfer, selfWorker) {
      queueMicrotask(() => {
        selfWorker.emit("error", { message: "first crash" });
        selfWorker.emit("error", { message: "second crash" });
        selfWorker.emit("messageerror", {});
      });
    },
  });
  await assert.rejects(
    () => askWorker(multiErrWorker, { kind: "step" }, [], {
      onFatal() {
        multiFatalCalls += 1;
        throw new Error("onFatal threw");
      },
    }),
    /Worker failed: first crash/,
  );
  assert.equal(multiFatalCalls, 1);
});
