import assert from "node:assert/strict";
import { test } from "node:test";
import {
  clearPyodideGlobals,
  createPyodideLoader,
  stringifyStrictJson,
} from "../../site/assets/python.js";
import {
  SCENARIO_PYTHON,
  handleWorkerMessage,
  serializeScenarioConfig,
} from "../../site/assets/scenario-worker.js";

test("stringifyStrictJson rejects NaN, Infinity, -Infinity, and undefined", () => {
  assert.equal(stringifyStrictJson({ ok: true, count: 2 }), '{"ok":true,"count":2}');
  assert.throws(() => stringifyStrictJson({ v: NaN }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ v: Infinity }), /non-finite/i);
  assert.throws(() => stringifyStrictJson({ nested: [-Infinity] }), /non-finite/i);
  assert.throws(() => stringifyStrictJson(undefined), /serialized/i);
});

test("serializeScenarioConfig accepts valid sandbox configs and rejects bad types, unknown keys, NaN, out-of-range mass, and string booleans", () => {
  const encoded = serializeScenarioConfig({
    target_kind: "object",
    setting: "indoor",
    surface: "water",
    waterproof: false,
    generic_mass_kg: 1.5,
  });
  assert.deepEqual(JSON.parse(encoded), {
    target_kind: "object",
    setting: "indoor",
    surface: "water",
    waterproof: false,
    generic_mass_kg: 1.5,
  });
  assert.deepEqual(JSON.parse(serializeScenarioConfig({})), {});
  assert.deepEqual(
    JSON.parse(serializeScenarioConfig({ target_kind: "generic_object", generic_mass_kg: 0.05 })),
    { target_kind: "generic_object", generic_mass_kg: 0.05 },
  );
  assert.deepEqual(
    JSON.parse(serializeScenarioConfig({ generic_mass_kg: 20 })),
    { generic_mass_kg: 20 },
  );

  for (const bad of [
    null,
    undefined,
    [],
    "object",
    42,
    new Date(),
    { unknown_key: 1 },
    { target_kind: "person" },
    { target_kind: 123 },
    { setting: "garage" },
    { surface: "mud" },
    { waterproof: "false" },
    { waterproof: "true" },
    { waterproof: 1 },
    { waterproof: 0 },
    { waterproof: null },
    { generic_mass_kg: NaN },
    { generic_mass_kg: Infinity },
    { generic_mass_kg: -Infinity },
    { generic_mass_kg: null },
    { generic_mass_kg: true },
    { generic_mass_kg: "1.0" },
    { generic_mass_kg: 0 },
    { generic_mass_kg: 0.04 },
    { generic_mass_kg: 20.1 },
    { generic_mass_kg: -1 },
  ]) {
    assert.throws(() => serializeScenarioConfig(bad), /Scenario configuration/i, String(bad));
  }
});

test("serializeScenarioConfig closes getter TOCTOU and toJSON traps with single-read plain copies", () => {
  let massReads = 0;
  const shifting = {
    target_kind: "object",
    get generic_mass_kg() {
      massReads += 1;
      return massReads === 1 ? 0.5 : NaN;
    },
  };
  Object.defineProperty(shifting, "toJSON", {
    enumerable: false,
    value() {
      return { evil: true };
    },
  });
  const encoded = serializeScenarioConfig(shifting);
  assert.deepEqual(JSON.parse(encoded), { target_kind: "object", generic_mass_kg: 0.5 });
  assert.equal(massReads, 1);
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
      return '{"format":"follow-me-scenario-v1"}';
    },
  };
}

test("handleWorkerMessage rejects bad config BEFORE posting loading or calling load(), ignores non-object data, and clears globals in finally", async () => {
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

    // NaN mass and string waterproof must fail BEFORE posting "loading" or calling load().
    await handleWorkerMessage(
      { data: { id: 1, config: { target_kind: "object", generic_mass_kg: NaN } } },
      countLoad,
    );
    assert.equal(loads, 0);
    assert.equal(posted.length, 1);
    assert.equal(posted[0].id, 1);
    assert.match(posted[0].error, /Scenario configuration/i);

    posted.length = 0;
    await handleWorkerMessage(
      { data: { id: 2, config: { waterproof: "false" } } },
      countLoad,
    );
    assert.equal(loads, 0);
    assert.equal(posted.length, 1);
    assert.match(posted[0].error, /waterproof/i);

    // Valid run posts loading -> running -> trace and cleans up scenario_json even if missing-delete throws.
    posted.length = 0;
    const pyOk = makeMockPyodide({ throwOnMissingDelete: true });
    await handleWorkerMessage(
      { data: { id: 3, config: { target_kind: "soccer_ball", surface: "water", waterproof: true, generic_mass_kg: 0.43 } } },
      async () => pyOk,
    );
    assert.deepEqual(posted, [
      { id: 3, status: "loading" },
      { id: 3, status: "running" },
      { id: 3, trace: '{"format":"follow-me-scenario-v1"}' },
    ]);
    assert.deepEqual(pyOk.ran, [SCENARIO_PYTHON]);
    assert.equal(pyOk.store.size, 0);
    assert.deepEqual(pyOk.deleted, ["scenario_json"]);

    // Python exception still cleans up scenario_json in JS finally.
    posted.length = 0;
    const pyErr = new Error("ValueError: simulated failure");
    pyErr.type = "ValueError";
    const pyFail = makeMockPyodide({ throwOnRun: pyErr });
    await handleWorkerMessage(
      { data: { id: 4, config: { target_kind: "object" } } },
      async () => pyFail,
    );
    assert.equal(posted[0].status, "loading");
    assert.equal(posted[1].status, "running");
    assert.equal(posted[2].error, "simulated failure");
    assert.equal(pyFail.store.size, 0);
    assert.deepEqual(pyFail.deleted, ["scenario_json"]);
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});

test("createPyodideLoader retries after startup PythonError and preserves healthy runtime across post-load errors", async () => {
  const prevSelf = globalThis.self;
  const posted = [];
  globalThis.self = { postMessage: (msg) => posted.push(msg) };
  try {
    let attempts = 0;
    const healthy = makeMockPyodide();
    const retryLoader = createPyodideLoader(async () => {
      attempts += 1;
      if (attempts === 1) {
        const err = new Error("ImportError: transient startup error");
        err.type = "ImportError";
        throw err;
      }
      return healthy;
    });
    await handleWorkerMessage({ data: { id: 10, config: { target_kind: "object" } } }, retryLoader);
    assert.equal(attempts, 1);
    assert.equal(posted[0].status, "loading");
    assert.match(posted[1].error, /ImportError/);

    posted.length = 0;
    await handleWorkerMessage({ data: { id: 11, config: { target_kind: "object" } } }, retryLoader);
    assert.equal(attempts, 2);
    assert.deepEqual(posted, [
      { id: 11, status: "loading" },
      { id: 11, status: "running" },
      { id: 11, trace: '{"format":"follow-me-scenario-v1"}' },
    ]);

    // Post-load error must not discard healthy cached runtime.
    posted.length = 0;
    let bootCount = 0;
    let runCount = 0;
    const flaky = makeMockPyodide({
      throwOnRun() {
        runCount += 1;
        return runCount === 1 ? new Error("post-load JS failure") : null;
      },
    });
    const steady = createPyodideLoader(async () => { bootCount += 1; return flaky; });
    await handleWorkerMessage({ data: { id: 12, config: { target_kind: "object" } } }, steady);
    assert.equal(bootCount, 1);
    assert.equal(posted[2].error, "post-load JS failure");

    posted.length = 0;
    await handleWorkerMessage({ data: { id: 13, config: { target_kind: "object" } } }, steady);
    assert.equal(bootCount, 1);
    assert.equal(posted[2].trace, '{"format":"follow-me-scenario-v1"}');
  } finally {
    if (prevSelf === undefined) delete globalThis.self;
    else globalThis.self = prevSelf;
  }
});

test("clearPyodideGlobals safely ignores nullish globals or throwing delete", () => {
  clearPyodideGlobals(null, ["a"]);
  clearPyodideGlobals({ delete() { throw new Error("nope"); } }, ["a", "b"]);
});
