import assert from "node:assert/strict";
import { test } from "node:test";
import { INPUT } from "../../site/assets/detector.js";
import {
  EXPECTED_PIXEL_BYTES,
  createDetectorLoader,
  handleCameraMessage,
  validateCameraPayload,
} from "../../site/assets/camera-worker.js";

test("validateCameraPayload allows warmup, validates pixels byte length and scale, and closes getter TOCTOU", () => {
  assert.equal(EXPECTED_PIXEL_BYTES, INPUT * INPUT * 4);
  assert.deepEqual(validateCameraPayload({ id: 1 }), { warmup: true, rgba: null, scale: null });
  assert.deepEqual(validateCameraPayload({ id: 1, pixels: null }), { warmup: true, rgba: null, scale: null });

  const buf = new ArrayBuffer(EXPECTED_PIXEL_BYTES);
  const validBuf = validateCameraPayload({ id: 2, pixels: buf, scale: 0.65 });
  assert.equal(validBuf.warmup, false);
  assert.equal(validBuf.scale, 0.65);
  assert.ok(validBuf.rgba instanceof Uint8ClampedArray);
  assert.equal(validBuf.rgba.byteLength, EXPECTED_PIXEL_BYTES);

  // Also accepts a typed-array view of exact byte length.
  const view = new Uint8Array(new ArrayBuffer(EXPECTED_PIXEL_BYTES + 16), 8, EXPECTED_PIXEL_BYTES);
  const validView = validateCameraPayload({ id: 3, pixels: view, scale: 1.0 });
  assert.equal(validView.rgba.byteOffset, 8);
  assert.equal(validView.rgba.byteLength, EXPECTED_PIXEL_BYTES);

  for (const bad of [
    null,
    [],
    "bad",
    new Date(),
    { pixels: "not-a-buffer", scale: 1.0 },
    { pixels: {}, scale: 1.0 },
    { pixels: new ArrayBuffer(16), scale: 1.0 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES - 4), scale: 1.0 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES + 4), scale: 1.0 },
    { pixels: new Uint8Array(12), scale: 1.0 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 0 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: -0.5 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 1e-309 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 1e-307 },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: NaN },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: Infinity },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: "1.0" },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: true },
    { pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: new Number(1.0) },
  ]) {
    assert.throws(() => validateCameraPayload(bad), /camera frame/i, String(bad));
  }

  // Single-read copy closes getter TOCTOU traps on payload and typed-array view byteLength.
  let pixelReads = 0;
  let scaleReads = 0;
  const trap = {
    get pixels() {
      pixelReads += 1;
      return pixelReads === 1 ? new ArrayBuffer(EXPECTED_PIXEL_BYTES) : new ArrayBuffer(0);
    },
    get scale() {
      scaleReads += 1;
      return scaleReads === 1 ? 0.5 : NaN;
    },
  };
  const clean = validateCameraPayload(trap);
  assert.equal(pixelReads, 1);
  assert.equal(scaleReads, 1);
  assert.equal(clean.scale, 0.5);
  assert.equal(clean.rgba.byteLength, EXPECTED_PIXEL_BYTES);

  let viewLenReads = 0;
  const viewTrap = new Uint8Array(new ArrayBuffer(EXPECTED_PIXEL_BYTES));
  Object.defineProperty(viewTrap, "byteLength", {
    get() {
      viewLenReads += 1;
      return viewLenReads === 1 ? EXPECTED_PIXEL_BYTES : 0;
    },
  });
  const cleanView = validateCameraPayload({ pixels: viewTrap, scale: 1.0 });
  assert.equal(viewLenReads, 1);
  assert.equal(cleanView.rgba.byteLength, EXPECTED_PIXEL_BYTES);

  // Spoofed buffer / byteLength getters on a typed-array view must be rejected cleanly.
  const spoofedSmallBufView = new Uint8Array(new ArrayBuffer(16));
  Object.defineProperty(spoofedSmallBufView, "byteLength", { get: () => EXPECTED_PIXEL_BYTES });
  assert.throws(
    () => validateCameraPayload({ pixels: spoofedSmallBufView, scale: 1.0 }),
    /camera frame|bytes|offset|length/i,
  );
  const spoofedNonBufView = new Uint8Array(new ArrayBuffer(EXPECTED_PIXEL_BYTES));
  Object.defineProperty(spoofedNonBufView, "buffer", { get: () => ({ fake: true }) });
  assert.throws(
    () => validateCameraPayload({ pixels: spoofedNonBufView, scale: 1.0 }),
    /camera frame/i,
  );
});

test("createDetectorLoader resets only on boot failure and preserves healthy ONNX session across per-frame errors", async () => {
  let boots = 0;
  const sessionA = { id: "healthy-session" };
  const loader = createDetectorLoader(async () => {
    boots += 1;
    if (boots === 1) throw new Error("transient model fetch failure");
    return { ort: { fake: true }, session: sessionA };
  });

  await assert.rejects(() => loader(), /transient model fetch failure/);
  assert.equal(boots, 1);

  const loaded1 = await loader();
  const loaded2 = await loader();
  assert.equal(boots, 2);
  assert.equal(loaded1.session, sessionA);
  assert.equal(loaded2.session, sessionA);

  // Per-frame error inside handleCameraMessage must NOT discard the healthy cached session.
  const posted = [];
  let frameCall = 0;
  const detect = async (_ort, session) => {
    frameCall += 1;
    assert.equal(session, sessionA);
    if (frameCall === 1) throw new Error("transient frame tensor error");
    return [{ x: 10, y: 20, w: 30, h: 60, score: 0.9 }];
  };
  const deps = { load: loader, detect, postMessage: (msg) => posted.push(msg), now: () => 100 };

  await handleCameraMessage({ data: { id: 10, pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 1 } }, deps);
  assert.equal(posted.length, 1);
  assert.deepEqual(posted[0], { id: 10, error: "transient frame tensor error" });
  assert.equal(boots, 2);

  await handleCameraMessage({ data: { id: 11, pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 1 } }, deps);
  assert.equal(posted.length, 2);
  assert.equal(boots, 2, "healthy ONNX session must not be reloaded after a per-frame error");
  assert.equal(posted[1].id, 11);
  assert.equal(posted[1].people.length, 1);
  assert.equal(posted[1].ms, 0);
});

test("handleCameraMessage ignores non-objects, rejects bad payloads pre-load, and handles warmup and frames", async () => {
  const posted = [];
  let loads = 0;
  let clock = 50;
  const deps = {
    load: async () => {
      loads += 1;
      return { ort: { ok: true }, session: { ok: true } };
    },
    detect: async (_ort, _session, rgba, scale) => {
      assert.ok(rgba instanceof Uint8ClampedArray);
      assert.equal(rgba.byteLength, EXPECTED_PIXEL_BYTES);
      assert.equal(scale, 0.5);
      clock += 12;
      return [{ x: 1, y: 2, w: 3, h: 4, score: 0.8 }];
    },
    postMessage: (msg) => posted.push(msg),
    now: () => clock,
  };

  for (const badEvent of [null, undefined, { data: null }, { data: "bad" }]) {
    await handleCameraMessage(badEvent, deps);
  }
  assert.equal(loads, 0);
  assert.equal(posted.length, 0);

  // Bad payload must fail BEFORE load() is called.
  await handleCameraMessage({ data: { id: 1, pixels: new ArrayBuffer(8), scale: 0.5 } }, deps);
  await handleCameraMessage({ data: { id: 2, pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: NaN } }, deps);
  assert.equal(loads, 0);
  assert.equal(posted.length, 2);
  assert.equal(posted[0].id, 1);
  assert.match(posted[0].error, /bytes/i);
  assert.equal(posted[1].id, 2);
  assert.match(posted[1].error, /scale/i);

  // Warmup loads and replies { id, ready: true }.
  posted.length = 0;
  await handleCameraMessage({ data: { id: 3 } }, deps);
  assert.equal(loads, 1);
  assert.deepEqual(posted, [{ id: 3, ready: true }]);

  // Frame runs detectPeople and replies with people + ms.
  posted.length = 0;
  await handleCameraMessage({ data: { id: 4, pixels: new ArrayBuffer(EXPECTED_PIXEL_BYTES), scale: 0.5 } }, deps);
  assert.deepEqual(posted, [{ id: 4, people: [{ x: 1, y: 2, w: 3, h: 4, score: 0.8 }], ms: 12 }]);
});
