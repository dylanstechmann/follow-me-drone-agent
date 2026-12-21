import assert from "node:assert/strict";
import { test } from "node:test";
import {
  createOpenScadLoader,
  handlePartsMessage,
  validatePartsPayload,
} from "../../site/assets/parts-worker.js";

test("validatePartsPayload validates source and overrides, blocks prototype pollution, and closes getter TOCTOU", () => {
  assert.deepEqual(
    validatePartsPayload({ source: "cube([10, 10, 10]);" }),
    { source: "cube([10, 10, 10]);", overrides: {} },
  );
  assert.deepEqual(
    validatePartsPayload({
      source: "cube([w, 10, 10]);",
      overrides: { w: 12.5, hollow: true, label: "test" },
    }),
    { source: "cube([w, 10, 10]);", overrides: { w: 12.5, hollow: true, label: "test" } },
  );

  const protoPollute = JSON.parse('{"__proto__": 1}');
  for (const bad of [
    null,
    [],
    "bad",
    {},
    { source: "" },
    { source: "   " },
    { source: 123 },
    { source: "cube(1);", overrides: "bad" },
    { source: "cube(1);", overrides: [] },
    { source: "cube(1);", overrides: new Date() },
    { source: "cube(1);", overrides: { width: NaN } },
    { source: "cube(1);", overrides: { width: Infinity } },
    { source: "cube(1);", overrides: { width: -Infinity } },
    { source: "cube(1);", overrides: { width: new Number(10) } },
    { source: "cube(1);", overrides: { width: { nested: 1 } } },
    { source: "cube(1);", overrides: { width: [1] } },
    { source: "cube(1);", overrides: { width: () => 1 } },
    { source: "cube(1);", overrides: { width: null } },
    { source: "cube(1);", overrides: { width: undefined } },
    { source: "cube(1);", overrides: protoPollute },
    { source: "cube(1);", overrides: { constructor: 1 } },
    { source: "cube(1);", overrides: { prototype: 1 } },
    { source: "cube(1);", overrides: { "bad-key": 1 } },
    { source: "cube(1);", overrides: { "123bad": 1 } },
  ]) {
    assert.throws(() => validatePartsPayload(bad), /parts|override|source/i, JSON.stringify(bad));
  }

  // Single-read copy closes getter TOCTOU traps on both source and overrides.
  let sourceReads = 0;
  let widthReads = 0;
  const overridesTrap = {
    get wall_mm() {
      widthReads += 1;
      return widthReads === 1 ? 2.4 : NaN;
    },
  };
  const trap = {
    get source() {
      sourceReads += 1;
      return sourceReads === 1 ? "cube(wall_mm);" : "";
    },
    overrides: overridesTrap,
  };
  const clean = validatePartsPayload(trap);
  assert.equal(sourceReads, 1);
  assert.equal(widthReads, 1);
  assert.deepEqual(clean, { source: "cube(wall_mm);", overrides: { wall_mm: 2.4 } });
});

test("createOpenScadLoader retries after boot failure and preserves cached factory across render errors", async () => {
  let boots = 0;
  const factory = async () => ({ ok: true });
  const loader = createOpenScadLoader(async () => {
    boots += 1;
    if (boots === 1) throw new Error("wasm fetch failed");
    return factory;
  });

  await assert.rejects(() => loader(), /wasm fetch failed/);
  assert.equal(boots, 1);

  assert.equal(await loader(), factory);
  assert.equal(await loader(), factory);
  assert.equal(boots, 2);

  // Post-boot render failure must not discard cached OpenSCAD loader.
  const posted = [];
  let renderCalls = 0;
  const deps = {
    load: loader,
    render: async (fn, source, overrides) => {
      assert.equal(fn, factory);
      renderCalls += 1;
      if (renderCalls === 1) throw new Error("syntax error in custom override");
      assert.equal(source, "cube(w);");
      assert.deepEqual(overrides, { w: 10 });
      return { bytes: new Uint8Array([1, 2, 3, 4]), warnings: ["WARNING: demo"] };
    },
    postMessage: (msg, transfer) => posted.push({ msg, transfer }),
    now: () => 25,
  };

  await handlePartsMessage({ data: { id: 1, source: "cube(w);", overrides: { w: 10 } } }, deps);
  assert.deepEqual(posted[0].msg, { id: 1, error: "syntax error in custom override" });
  assert.equal(boots, 2);

  await handlePartsMessage({ data: { id: 2, source: "cube(w);", overrides: { w: 10 } } }, deps);
  assert.equal(boots, 2);
  assert.equal(posted[1].msg.id, 2);
  assert.deepEqual(posted[1].msg.warnings, ["WARNING: demo"]);
  assert.equal(posted[1].msg.ms, 0);
  assert.ok(posted[1].msg.buffer instanceof ArrayBuffer);
  assert.deepEqual(Array.from(new Uint8Array(posted[1].msg.buffer)), [1, 2, 3, 4]);
  assert.deepEqual(posted[1].transfer, [posted[1].msg.buffer]);
});

test("handlePartsMessage ignores non-objects and rejects invalid payloads before calling load()", async () => {
  const posted = [];
  let loads = 0;
  const deps = {
    load: async () => {
      loads += 1;
      return async () => ({});
    },
    render: async () => ({ bytes: new Uint8Array([9, 8]), warnings: [] }),
    postMessage: (msg, transfer) => posted.push({ msg, transfer }),
    now: () => 0,
  };

  for (const badEvent of [null, undefined, { data: null }, { data: "bad" }]) {
    await handlePartsMessage(badEvent, deps);
  }
  assert.equal(loads, 0);
  assert.equal(posted.length, 0);

  await handlePartsMessage({ data: { id: 7, source: "", overrides: {} } }, deps);
  await handlePartsMessage({ data: { id: 8, source: "cube(1);", overrides: { w: NaN } } }, deps);
  assert.equal(loads, 0);
  assert.equal(posted.length, 2);
  assert.equal(posted[0].msg.id, 7);
  assert.match(posted[0].msg.error, /source/i);
  assert.equal(posted[1].msg.id, 8);
  assert.match(posted[1].msg.error, /override/i);
});
