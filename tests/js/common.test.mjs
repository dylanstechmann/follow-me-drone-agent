import assert from "node:assert/strict";
import { test } from "node:test";
import { modeInfo, sourceInfo } from "../../site/assets/common.js";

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
