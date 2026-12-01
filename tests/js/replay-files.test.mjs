import assert from "node:assert/strict";
import { test } from "node:test";
import { replayFileKind, traceProblem } from "../../site/assets/replay-files.js";

const file = (name, size = 1) => ({ name, size });

test("routes complete local selections, including a trace without an extension", () => {
  assert.equal(replayFileKind([]), null);
  assert.equal(replayFileKind([file("example")]), "trace");
  assert.equal(replayFileKind([file("recording")], true), "recording");
  assert.equal(replayFileKind([file("one.GPX"), file("two.gpx")]), "recording");
});

test("reports ambiguous selections and oversized traces or recordings before parsing", () => {
  assert.throws(() => replayFileKind([file("a.json"), file("b.json")]), /one JSON/);
  assert.throws(() => replayFileKind([file("a.gpx"), file("b.json")]), /separately/);
  assert.throws(() => replayFileKind(["a", "b", "c"].map((x) => file(x + ".gpx"))), /one or two/);
  assert.throws(() => replayFileKind([file("a.json")], true), /trace picker/);
  for (const name of ["demo.json", "demo.gpx"]) {
    assert.throws(() => replayFileKind([file(name, 50_000_001)]), /50 MB/);
    assert.doesNotThrow(() => replayFileKind([file(name, 50_000_000)]));
  }
});

test("checks imported ticks before they replace the current offline replay", () => {
  const tick = { t: 0, mode: "hold", readings: [], command: { yaw: 0, forward: 0, climb: 0 } };
  const position = { x: 1, y: 2, variance: 0 };
  const trace = (second) => ({ format: "follow-me-trace/1", ticks: [tick, second] });
  assert.equal(traceProblem(trace({ ...tick, readings: [{ ...position, source: "fixture" }], estimate: position })), null);
  for (const [second, expected] of [
    [null, /Tick 2 needs a time/],
    [{ ...tick, t: Infinity }, /Tick 2 needs a time/],
    [{ ...tick, command: null }, /Tick 2 needs numeric/],
    [{ ...tick, readings: [null] }, /Tick 2, reading 1/],
    [{ ...tick, readings: [{ ...position, source: "fixture", variance: -1 }] }, /Tick 2, reading 1/],
    [{ ...tick, estimate: {} }, /Tick 2 has an invalid estimate/],
    [{ ...tick, attention: "wrong" }, /Tick 2 needs attention/],
  ]) {
    assert.match(traceProblem(trace(second)), expected);
  }
  assert.match(traceProblem({ ticks: [tick] }), /raw log/);
});

const simTick = (overrides = {}) => ({
  t: 0,
  mode: "tracking",
  readings: [],
  command: { yaw: 0, forward: 0, climb: 0 },
  world: { distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0] },
  ...overrides,
});

const simTrace = (overrides = {}) => ({
  format: "follow-me-trace/1",
  kind: "simulation",
  summary: {
    duration_s: 10,
    seconds_in_mode: { tracking: 10 },
    band_m: [3.79, 5.05],
    in_band_share: 1,
    too_close_share: 0,
    median_distance_m: 4.4,
    min_distance_m: 4.4,
    max_distance_m: 4.4,
    return_home_requested: false,
  },
  ticks: [simTick()],
  ...overrides,
});

const without = (object, key) => {
  const copy = { ...object };
  delete copy[key];
  return copy;
};

test("accepts a well-formed simulated follow trace", () => {
  assert.equal(traceProblem(simTrace()), null);
  const world = { distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0], second: [1, 2] };
  assert.equal(traceProblem(simTrace({ ticks: [simTick(), simTick({ world })] })), null);
  assert.equal(traceProblem(simTrace({ ticks: [simTick({ world: { ...world, second: null } })] })), null);
  assert.equal(traceProblem(simTrace({ summary: { ...simTrace().summary, in_band_share: undefined } })), null);
});

test("diagnoses a simulation summary the follow view cannot draw", () => {
  const summary = simTrace().summary;
  for (const [bad, expected] of [
    [{}, /Simulation summary needs a follow band/],
    [without(summary, "band_m"), /follow band/],
    [{ ...summary, band_m: [3.79] }, /follow band/],
    [{ ...summary, band_m: [3.79, Infinity] }, /follow band/],
    [{ ...summary, band_m: [5.05, 3.79] }, /follow band/],
    [without(summary, "seconds_in_mode"), /per-mode seconds/],
    [{ ...summary, seconds_in_mode: [] }, /per-mode seconds/],
    [{ ...summary, seconds_in_mode: { tracking: "10" } }, /per-mode seconds/],
    [{ ...summary, in_band_share: undefined, too_close_share: undefined }, /follow share/],
    [{ ...summary, too_close_share: "0" }, /follow share/],
  ]) {
    assert.match(traceProblem(simTrace({ summary: bad })), expected);
  }
});

test("diagnoses simulated ticks with incomplete worlds before the viewer draws them", () => {
  const world = () => ({ distance: 4.4, rider: [0, 0], drone: [0, 4.4, 0] });
  const worldTick = (bad) => simTrace({ ticks: [simTick({ world: bad })] });
  for (const [bad, expected] of [
    [{}, /Tick 1 has an incomplete simulated world/],
    [without(world(), "distance"), /incomplete simulated world/],
    [{ ...world(), distance: Infinity }, /incomplete simulated world/],
    [without(world(), "rider"), /rider position/],
    [{ ...world(), rider: [0] }, /rider position/],
    [{ ...world(), rider: [0, "north"] }, /rider position/],
    [without(world(), "drone"), /drone position/],
    [{ ...world(), drone: [0, 4.4] }, /drone position/],
    [{ ...world(), drone: [0, 4.4, NaN] }, /drone position/],
    [{ ...world(), second: [1] }, /second-phone position/],
    [{ ...world(), second: [1, Infinity] }, /second-phone position/],
    [{ ...world(), second: "1,2" }, /second-phone position/],
  ]) {
    assert.match(traceProblem(worldTick(bad)), expected);
  }
  assert.match(traceProblem(simTrace({ ticks: [simTick(), simTick({ world: {} })] })), /Tick 2 has an incomplete simulated world/);
});

test("leaves non-simulation traces on the existing tick checks", () => {
  const tick = { t: 0, mode: "hold", readings: [], command: { yaw: 0, forward: 0, climb: 0 } };
  assert.equal(traceProblem({ format: "follow-me-trace/1", ticks: [tick] }), null);
  assert.equal(traceProblem({ format: "follow-me-trace/1", ticks: [{ ...tick, world: {} }] }), null);
});
