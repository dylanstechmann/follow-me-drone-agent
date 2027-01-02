"""SITL-exercised, pre-flight Safety Supervisor, AutopilotAdapter contract, and 3D wind harness tests (synthetic/offline)."""

import math

import pytest

from follow_me.controller import Command
from follow_me.council import Council
from follow_me.mode import Mode
from follow_me.motion import Pose
from follow_me.safety_supervisor import (
    FLIGHT_READY,
    SYNTHETIC_PRE_SITL,
    AutopilotAdapter,
    DroneState3D,
    Limits3D,
    SafetyEnvelope,
    SafetySupervisor,
    WindProfile,
    point_in_polygon,
    segment_in_polygon,
    segment_outside_polygon,
    simulate_3d_wind,
)
from follow_me.sim import RiderFix


class FakeAutopilot:
    """In-memory mock satisfying the AutopilotAdapter Protocol."""

    def __init__(self, pose: Pose, altitude_m: float, manual_kill: bool = False) -> None:
        self._pose = pose
        self._altitude_m = altitude_m
        self._manual_kill = manual_kill
        self.sent: list[Command] = []

    def send(self, cmd: Command) -> None:
        self.sent.append(cmd)

    def pose(self) -> Pose:
        return self._pose

    def altitude_m(self) -> float:
        return self._altitude_m

    def manual_kill_active(self) -> bool:
        return self._manual_kill


def test_module_is_explicitly_marked_synthetic_pre_sitl_and_not_flight_ready():
    assert SYNTHETIC_PRE_SITL is True
    assert FLIGHT_READY is False


@pytest.mark.parametrize("kwargs, match", [
    (dict(max_radius_m=0.0), "max_radius_m"),
    (dict(max_radius_m=-5.0), "max_radius_m"),
    (dict(min_altitude_m=-1.0), "min_altitude_m"),
    (dict(min_altitude_m=10.0, max_altitude_m=10.0), "min_altitude_m"),
    (dict(min_altitude_m=20.0, max_altitude_m=10.0), "min_altitude_m"),
    (dict(polygon_en=((0.0, 0.0), (10.0, 0.0))), "at least 3"),
    (dict(polygon_en=((0.0, 0.0), (5.0, 0.0), (10.0, 0.0))), "positive area"),
    (dict(polygon_en=((0.0, 0.0), (10.0, 0.0), (float("nan"), 10.0))), "finite"),
    (dict(polygon_en=((0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 5.0))), "simple"),
    (dict(polygon_en=((0.0, 0.0), (10.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))), "simple"),
    (dict(polygon_en=((0.0, 0.0), (10.0, 0.0), (5.0, 0.0), (5.0, 10.0), (0.0, 10.0))), "simple"),
])
def test_safety_envelope_rejects_invalid_definitions(kwargs, match):
    with pytest.raises(ValueError, match=match):
        SafetyEnvelope(**kwargs)


def test_point_in_polygon_handles_interior_exterior_boundary_and_concave_shapes():
    # Concave L-shaped polygon
    l_shape = (
        (0.0, 0.0),
        (20.0, 0.0),
        (20.0, 10.0),
        (10.0, 10.0),
        (10.0, 20.0),
        (0.0, 20.0),
    )
    assert point_in_polygon(5.0, 5.0, l_shape) is True
    assert point_in_polygon(5.0, 15.0, l_shape) is True
    assert point_in_polygon(15.0, 5.0, l_shape) is True
    assert point_in_polygon(15.0, 15.0, l_shape) is False  # inside concave cutout
    assert point_in_polygon(-1.0, 5.0, l_shape) is False
    # Exact boundary edge and vertex count as inside.
    assert point_in_polygon(0.0, 0.0, l_shape) is True
    assert point_in_polygon(10.0, 15.0, l_shape) is True


def test_geofence_radius_clamps_outward_and_holds_when_breached():
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0, min_altitude_m=2.0, max_altitude_m=20.0))

    # Well inside radius: passes through unchanged.
    ok = sup.filter(Command(0.2, 0.5, 0.1), Pose(0.0, 10.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert ok.clamped is False
    assert ok.command == Command(0.2, 0.5, 0.1)
    assert ok.reasons == ()

    # At boundary facing north (outward): forward > 0 blocked, backward < 0 allowed.
    outward = sup.filter(Command(0.0, 0.5, 0.0), Pose(0.0, 50.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert outward.clamped is True
    assert outward.command.forward == 0.0
    assert "geofence_radius" in outward.reasons

    inward = sup.filter(Command(0.0, -0.5, 0.0), Pose(0.0, 50.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert inward.clamped is False
    assert inward.command.forward == -0.5

    # Outside radius: safe hold (forward zeroed).
    breached = sup.filter(Command(0.1, 0.5, 0.0), Pose(0.0, 55.0, 180.0), altitude_m=5.0, manual_kill=False)
    assert breached.clamped is True
    assert breached.command.forward == 0.0
    assert "geofence_radius" in breached.reasons


def test_geofence_polygon_enforces_containment():
    box = ((-20.0, -20.0), (20.0, -20.0), (20.0, 20.0), (-20.0, 20.0))
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, polygon_en=box))

    inside = sup.filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert inside.clamped is False

    # Near north edge moving north -> blocked
    edge_out = sup.filter(Command(0.0, 0.6, 0.0), Pose(0.0, 19.9, 0.0), altitude_m=5.0, manual_kill=False)
    assert edge_out.clamped is True
    assert edge_out.command.forward == 0.0
    assert "geofence_polygon" in edge_out.reasons

    # Outside polygon -> safe hold
    outside = sup.filter(Command(0.0, 0.6, 0.0), Pose(25.0, 0.0, 270.0), altitude_m=5.0, manual_kill=False)
    assert outside.clamped is True
    assert outside.command.forward == 0.0
    assert "geofence_polygon" in outside.reasons

    # Explicit small lookahead_m (< 0.25) is honored rather than overridden by 0.25.
    sup_tight = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, polygon_en=box), lookahead_m=0.05)
    tight_ok = sup_tight.filter(Command(0.0, 1.0, 0.0), Pose(0.0, 19.85, 0.0), altitude_m=5.0, manual_kill=False)
    assert tight_ok.clamped is False
    assert tight_ok.command.forward == 1.0


def test_concave_polygon_blocks_cutout_tunneling_and_allows_interior_reflex_graze():
    # C-shaped concave polygon with a narrow 0.3 m forbidden cutout between x=10.0 and x=10.3.
    c_poly = (
        (0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (10.3, 20.0),
        (10.3, 5.0), (10.0, 5.0), (10.0, 20.0), (0.0, 20.0),
    )
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, polygon_en=c_poly), lookahead_m=0.5)

    # Drone at (9.9, 15.0) facing east: endpoint (10.4, 15.0) lands in the right arm,
    # but the segment crosses the forbidden cutout -> MUST be blocked.
    tunnel = sup.filter(Command(0.0, 1.0, 0.0), Pose(9.9, 15.0, 90.0), altitude_m=5.0, manual_kill=False)
    assert tunnel.clamped is True
    assert tunnel.command.forward == 0.0
    assert "geofence_polygon" in tunnel.reasons

    # Step-aware filter clamps forward proportionally to stop right at x=10.0 (0.1 m away).
    step_clamped = sup.filter(
        Command(0.0, 1.0, 0.0),
        Pose(9.9, 15.0, 90.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=10.0,
    )
    assert step_clamped.clamped is True
    assert "geofence_polygon" in step_clamped.reasons
    assert step_clamped.command.forward == pytest.approx(0.1 / 5.0, abs=1e-6)

    # L-shape: diagonal across exterior cutout is rejected; diagonal grazing reflex vertex inside is allowed.
    l_shape = ((0.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0), (10.0, 20.0), (0.0, 20.0))
    assert segment_in_polygon(10.0, 20.0, 20.0, 10.0, l_shape) is False
    assert segment_in_polygon(5.0, 15.0, 15.0, 5.0, l_shape) is True
    assert segment_in_polygon(0.0, 0.0, 20.0, 0.0, l_shape) is True


def test_altitude_ceiling_and_floor_clamp_violations_but_allow_recovery():
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, min_altitude_m=2.0, max_altitude_m=15.0))

    # At ceiling: climb up blocked, descend allowed.
    up_at_ceil = sup.filter(Command(0.0, 0.0, 0.5), Pose(0.0, 0.0, 0.0), altitude_m=15.0, manual_kill=False)
    assert up_at_ceil.clamped is True
    assert up_at_ceil.command.climb == 0.0
    assert "altitude_ceiling" in up_at_ceil.reasons

    down_at_ceil = sup.filter(Command(0.0, 0.0, -0.5), Pose(0.0, 0.0, 0.0), altitude_m=15.5, manual_kill=False)
    assert down_at_ceil.clamped is False
    assert down_at_ceil.command.climb == -0.5

    # At floor: descend blocked, climb up allowed.
    down_at_floor = sup.filter(Command(0.0, 0.0, -0.5), Pose(0.0, 0.0, 0.0), altitude_m=2.0, manual_kill=False)
    assert down_at_floor.clamped is True
    assert down_at_floor.command.climb == 0.0
    assert "altitude_floor" in down_at_floor.reasons

    up_at_floor = sup.filter(Command(0.0, 0.0, 0.5), Pose(0.0, 0.0, 0.0), altitude_m=1.5, manual_kill=False)
    assert up_at_floor.clamped is False
    assert up_at_floor.command.climb == 0.5


def test_manual_kill_latches_and_requires_explicit_disarm_reset():
    sup = SafetySupervisor()
    assert sup.kill_latched is False

    # Trigger manual kill
    killed = sup.filter(Command(0.4, 0.5, 0.3), Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=True)
    assert killed.kill_latched is True
    assert killed.clamped is True
    assert killed.command == Command(0.0, 0.0, 0.0)
    assert killed.reasons == ("manual_kill_latched",)

    # Releasing the switch does NOT unlatch automatically.
    still_killed = sup.filter(Command(0.4, 0.5, 0.3), Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert still_killed.kill_latched is True
    assert still_killed.command == Command(0.0, 0.0, 0.0)

    # Reset requires explicit disarm AND inactive kill switch.
    with pytest.raises(ValueError, match="confirmed_disarmed"):
        sup.reset_kill(manual_kill_active=False, confirmed_disarmed=False)
    with pytest.raises(ValueError, match="while manual kill is active"):
        sup.reset_kill(manual_kill_active=True, confirmed_disarmed=True)

    sup.reset_kill(manual_kill_active=False, confirmed_disarmed=True)
    assert sup.kill_latched is False
    resumed = sup.filter(Command(0.1, 0.2, 0.0), Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert resumed.kill_latched is False
    assert resumed.command == Command(0.1, 0.2, 0.0)


def test_nonfinite_inputs_fail_closed_and_adapter_protocol_integrates():
    from types import SimpleNamespace

    sup = SafetySupervisor()
    with pytest.raises(ValueError, match="finite"):
        Command(float("nan"), 0.5, 0.0)
    with pytest.raises(ValueError, match="finite"):
        Pose(float("nan"), 0.0, 0.0)
    bad = sup.filter(
        SimpleNamespace(yaw=float("nan"), forward=0.5, climb=0.0),
        Pose(0.0, 0.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
    )
    assert bad.clamped is True
    assert bad.command == Command(0.0, 0.0, 0.0)
    assert bad.reasons == ("non_finite_input",)

    # Manual kill still latches even if a forged pose carries NaN.
    kill_nan = sup.filter(
        Command(0.1, 0.1, 0.1),
        SimpleNamespace(east=float("nan"), north=0.0, heading_deg=0.0),
        altitude_m=5.0,
        manual_kill=True,
    )
    assert kill_nan.kill_latched is True
    assert sup.kill_latched is True

    # Protocol check with FakeAutopilot
    adapter: AutopilotAdapter = FakeAutopilot(Pose(0.0, 5.0, 0.0), altitude_m=15.0, manual_kill=False)
    sup2 = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0, min_altitude_m=2.0, max_altitude_m=15.0))
    safe = sup2.step_adapter(adapter, Command(0.0, 0.4, 0.8))
    assert safe.command == Command(0.0, 0.4, 0.0)
    assert adapter.sent == [Command(0.0, 0.4, 0.0)]


def test_3d_wind_harness_climbs_holds_altitude_and_recovers_from_gust():
    fixes = [RiderFix(float(t), 0.0, 2.0 * t, 1.0) for t in range(41)]
    wind = WindProfile(
        east_mps=0.5,
        north_mps=-1.0,
        up_mps=0.1,
        gust_east_mps=2.5,
        gust_north_mps=-2.5,
        gust_up_mps=-1.2,
        gust_start_s=12.0,
        gust_end_s=16.0,
    )
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=200.0, min_altitude_m=1.5, max_altitude_m=15.0))
    ticks = simulate_3d_wind(
        fixes,
        council=Council(),
        supervisor=sup,
        wind=wind,
        limits=Limits3D(),
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=2.0, heading_deg=0.0),
        target_altitude_offset_m=4.0,
    )
    # Gust pushes altitude down around t=16, then controller climbs back near target 4.0 m.
    during_gust = [s for s in ticks if 12.0 <= s.t <= 17.0]
    settled = [s for s in ticks if s.t >= 30.0]
    assert min(s.drone.altitude_m for s in during_gust) < 3.5
    assert all(abs(s.altitude_error_m) < 0.75 for s in settled)
    assert all(s.horizontal_distance_m < 14.0 for s in settled)


def test_3d_wind_harness_enforces_altitude_ceiling_geofence_and_kill_latch():
    fixes = [RiderFix(float(t), 0.0, 5.0 * t, 1.0) for t in range(31)]
    # Target altitude (12 m) exceeds ceiling (8 m), and rider runs past radius (30 m).
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=30.0, min_altitude_m=1.5, max_altitude_m=8.0))
    ticks = simulate_3d_wind(
        fixes,
        supervisor=sup,
        start=DroneState3D(east=0.0, north=0.0, altitude_m=4.0, heading_deg=0.0),
        target_altitude_offset_m=12.0,
        kill_at_s=20.0,
    )
    # Under zero wind with step-aware clamping, neither altitude ceiling nor radius geofence is overshot.
    assert max(s.drone.altitude_m for s in ticks) <= 8.0 + 1e-6
    assert max(math.hypot(s.drone.east, s.drone.north) for s in ticks) <= 30.0 + 1e-6
    assert any("altitude_ceiling" in s.safe.reasons for s in ticks)
    assert any("geofence_radius" in s.safe.reasons for s in ticks)
    # After kill_at_s=20.0, every command is zero and kill stays latched.
    after_kill = [s for s in ticks if s.t >= 20.0]
    assert after_kill
    assert all(s.safe.kill_latched and s.safe.command == Command(0.0, 0.0, 0.0) for s in after_kill)


def test_3d_wind_harness_respects_concave_polygon_geofence_without_crossing_cutout():
    # Rider walks straight east across a C-shaped concave polygon's forbidden cutout (x in (10, 12)).
    c_poly = (
        (-5.0, -5.0), (30.0, -5.0), (30.0, 25.0), (12.0, 25.0),
        (12.0, 5.0), (10.0, 5.0), (10.0, 25.0), (-5.0, 25.0),
    )
    fixes = [RiderFix(float(t), 4.0 + 1.5 * t, 15.0, 1.0) for t in range(16)]
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, min_altitude_m=1.5, max_altitude_m=20.0, polygon_en=c_poly))
    ticks = simulate_3d_wind(
        fixes,
        supervisor=sup,
        start=DroneState3D(east=0.0, north=15.0, altitude_m=4.0, heading_deg=90.0),
        target_altitude_offset_m=4.0,
    )
    assert all(point_in_polygon(s.drone.east, s.drone.north, c_poly) for s in ticks)
    assert max(s.drone.east for s in ticks) <= 10.0 + 1e-6
    assert any("geofence_polygon" in s.safe.reasons for s in ticks)


class FakeMissionAutopilot(FakeAutopilot):
    """Fake adapter supporting opt-in RTL escalation and autopilot_state inspection."""

    def __init__(
        self,
        pose: Pose,
        altitude_m: float,
        *,
        manual_kill: bool = False,
        custom_mode: int = 4,
        state_fresh: bool = True,
    ) -> None:
        super().__init__(pose, altitude_m, manual_kill=manual_kill)
        self.custom_mode = custom_mode
        self.state_fresh = state_fresh
        self.rtl_calls: list[int] = []

    def autopilot_state(self):
        return type(
            "State",
            (),
            {"armed": True, "custom_mode": self.custom_mode, "system_status": 4, "base_mode": 0x81, "updated_s": 0.0},
        )()

    def autopilot_state_fresh(self, now: float | None = None) -> bool:
        return self.state_fresh

    def request_return_to_launch(self, confirmation: int = 0) -> None:
        self.rtl_calls.append(confirmation)


def test_supervisor_opt_in_flags_default_off_preserve_legacy_behavior():
    adapter = FakeMissionAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=6)
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0))
    assert sup.escalate_return_home is False
    assert sup.suppress_non_guided is False
    assert sup.rtl_requested is False

    safe = sup.step_adapter(
        adapter,
        Command(0.2, 0.5, 0.1),
        mode=Mode.RETURN_HOME_REQUESTED,
        request_return_home=True,
    )
    assert safe.clamped is False
    assert safe.command == Command(0.2, 0.5, 0.1)
    assert adapter.rtl_calls == []
    assert sup.rtl_requested is False


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(escalate_return_home=1), "escalate_return_home"),
        (dict(suppress_non_guided=1), "suppress_non_guided"),
        (dict(suppress_non_guided=True), "guided_custom_mode"),
        (dict(guided_custom_mode=-1), "guided_custom_mode"),
        (dict(guided_custom_mode=True), "guided_custom_mode"),
    ],
)
def test_supervisor_opt_in_flag_validation(kwargs, match):
    with pytest.raises(ValueError, match=match):
        SafetySupervisor(**kwargs)


def test_supervisor_opt_in_mission_rtl_escalation_sends_once_and_kill_outranks():
    adapter = FakeMissionAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=4)
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)

    # Normal tracking passes through unchanged without triggering RTL.
    ok = sup.step_adapter(adapter, Command(0.1, 0.4, 0.0), mode=Mode.TRACKING)
    assert ok.clamped is False
    assert ok.command == Command(0.1, 0.4, 0.0)
    assert adapter.rtl_calls == []

    # RETURN_HOME_REQUESTED triggers request_return_to_launch() once and latches zero commands.
    rtl1 = sup.step_adapter(adapter, Command(0.2, 0.6, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert rtl1.clamped is True
    assert rtl1.kill_latched is False
    assert rtl1.command == Command(0.0, 0.0, 0.0)
    assert rtl1.reasons == ("mission_rtl_requested",)
    assert sup.rtl_requested is True
    assert adapter.rtl_calls == [0]
    assert adapter.sent[-1] == Command(0.0, 0.0, 0.0)

    # Subsequent ticks stay zeroed without spamming duplicate RTL commands.
    rtl2 = sup.step_adapter(adapter, Command(0.2, 0.6, 0.1), mode=Mode.TRACKING)
    assert rtl2.command == Command(0.0, 0.0, 0.0)
    assert rtl2.reasons == ("mission_rtl_requested",)
    assert adapter.rtl_calls == [0]

    # Reset requires explicit disarm confirmation.
    with pytest.raises(ValueError, match="confirmed_disarmed"):
        sup.reset_rtl(confirmed_disarmed=False)
    sup.reset_rtl(confirmed_disarmed=True)
    assert sup.rtl_requested is False

    # Manual kill ALWAYS outranks mission RTL escalation (never sends RTL when killed).
    killed_adapter = FakeMissionAutopilot(
        Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=True, custom_mode=4
    )
    sup_kill = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)
    killed = sup_kill.step_adapter(
        killed_adapter,
        Command(0.2, 0.5, 0.0),
        mode=Mode.RETURN_HOME_REQUESTED,
        request_return_home=True,
    )
    assert killed.kill_latched is True
    assert killed.reasons == ("manual_kill_latched",)
    assert killed_adapter.rtl_calls == []
    assert sup_kill.rtl_requested is False

    # Legacy fake adapter without request_return_to_launch still latches safely.
    legacy = FakeAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
    sup_legacy = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)
    safe_legacy = sup_legacy.step_adapter(legacy, Command(0.1, 0.4, 0.0), request_return_home=True)
    assert safe_legacy.command == Command(0.0, 0.0, 0.0)
    assert safe_legacy.reasons == ("mission_rtl_requested",)


def test_supervisor_opt_in_suppress_non_guided_fails_closed_unless_fresh_guided():
    adapter = FakeMissionAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=4)
    sup = SafetySupervisor(
        SafetyEnvelope(max_radius_m=50.0),
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    # In GUIDED (4), non-zero commands pass through.
    guided = sup.step_adapter(adapter, Command(0.1, 0.5, 0.2))
    assert guided.clamped is False
    assert guided.command == Command(0.1, 0.5, 0.2)

    # In RTL (6), non-zero commands are suppressed to zero with autopilot_non_guided.
    adapter.custom_mode = 6
    rtl_nonzero = sup.step_adapter(adapter, Command(0.1, 0.5, 0.2))
    assert rtl_nonzero.clamped is True
    assert rtl_nonzero.kill_latched is False
    assert rtl_nonzero.command == Command(0.0, 0.0, 0.0)
    assert rtl_nonzero.reasons == ("autopilot_non_guided",)
    assert adapter.sent[-1] == Command(0.0, 0.0, 0.0)

    # Already-zero command in RTL passes without spurious clamp.
    rtl_zero = sup.step_adapter(adapter, Command(0.0, 0.0, 0.0))
    assert rtl_zero.clamped is False
    assert rtl_zero.command == Command(0.0, 0.0, 0.0)

    # Stale autopilot_state fails CLOSED (still suppresses even if last mode was GUIDED or RTL).
    adapter.custom_mode = 4
    adapter.state_fresh = False
    stale_ap = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert stale_ap.clamped is True
    assert stale_ap.command == Command(0.0, 0.0, 0.0)
    assert stale_ap.reasons == ("autopilot_non_guided",)

    # Missing autopilot_state (None) or legacy adapter lacking autopilot_state() also fails CLOSED.
    class NoStateAutopilot(FakeMissionAutopilot):
        def autopilot_state(self):
            return None

    none_adapter = NoStateAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
    none_safe = sup.step_adapter(none_adapter, Command(0.0, 0.5, 0.0))
    assert none_safe.clamped is True
    assert none_safe.command == Command(0.0, 0.0, 0.0)
    assert none_safe.reasons == ("autopilot_non_guided",)

    legacy = FakeAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
    legacy_safe = sup.step_adapter(legacy, Command(0.2, 0.0, 0.0))
    assert legacy_safe.clamped is True
    assert legacy_safe.command == Command(0.0, 0.0, 0.0)
    assert legacy_safe.reasons == ("autopilot_non_guided",)

    # Invalid mode / boolean flag types raise ValueError.
    with pytest.raises(ValueError, match="mode"):
        sup.filter(Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, mode="rtl")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="request_return_home"):
        sup.filter(
            Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, request_return_home="false"  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="autopilot_non_guided"):
        sup.filter(
            Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, autopilot_non_guided="false"  # type: ignore[arg-type]
        )


def test_supervisor_mission_rtl_retries_after_local_send_failure_and_filter_precall():
    # 1) Transport OSError (counted via transport_error_count) retries on the next tick, then stays single-shot.
    class FlakyErrorCountAutopilot(FakeMissionAutopilot):
        def __init__(self) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=4)
            self.transport_error_count = 0
            self.fail_first = True

        def request_return_to_launch(self, confirmation: int = 0) -> None:
            if self.fail_first:
                self.fail_first = False
                self.transport_error_count += 1
                return
            super().request_return_to_launch(confirmation)

    flaky = FlakyErrorCountAutopilot()
    sup = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)
    s1 = sup.step_adapter(flaky, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s1.command == Command(0.0, 0.0, 0.0)
    assert sup.rtl_requested is True
    assert flaky.transport_error_count == 1
    assert flaky.rtl_calls == []

    # Next tick succeeds locally, then subsequent ticks do not spam duplicates.
    s2 = sup.step_adapter(flaky, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    s3 = sup.step_adapter(flaky, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s2.command == Command(0.0, 0.0, 0.0)
    assert s3.command == Command(0.0, 0.0, 0.0)
    assert flaky.rtl_calls == [0]

    # 2) Exception raised by request_return_to_launch (e.g. MavlinkError no peer yet) also allows retry.
    class RaisingOnceAutopilot(FakeMissionAutopilot):
        def __init__(self) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=4)
            self.raise_once = True

        def request_return_to_launch(self, confirmation: int = 0) -> None:
            if self.raise_once:
                self.raise_once = False
                raise RuntimeError("no peer yet")
            super().request_return_to_launch(confirmation)

    raising = RaisingOnceAutopilot()
    sup2 = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)
    with pytest.raises(RuntimeError, match="no peer yet"):
        sup2.step_adapter(raising, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup2.rtl_requested is True
    assert raising.rtl_calls == []
    sup2.step_adapter(raising, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    sup2.step_adapter(raising, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert raising.rtl_calls == [0]

    # 3) Direct filter() call before step_adapter() still transmits request_return_to_launch() once.
    adapter3 = FakeMissionAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0, custom_mode=4)
    sup3 = SafetySupervisor(SafetyEnvelope(max_radius_m=50.0), escalate_return_home=True)
    pre = sup3.filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, mode=Mode.RETURN_HOME_REQUESTED)
    assert pre.reasons == ("mission_rtl_requested",)
    assert sup3.rtl_requested is True
    sup3.step_adapter(adapter3, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    sup3.step_adapter(adapter3, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert adapter3.rtl_calls == [0]

    # 4) reset_rtl requires literal True (rejects truthy non-bools) and re-arms single-shot sending.
    for bad in ("no", "true", 1, False):
        with pytest.raises(ValueError, match="confirmed_disarmed"):
            sup3.reset_rtl(confirmed_disarmed=bad)  # type: ignore[arg-type]
    assert sup3.rtl_requested is True
    sup3.reset_rtl(confirmed_disarmed=True)
    assert sup3.rtl_requested is False
    sup3.step_adapter(adapter3, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert adapter3.rtl_calls == [0, 0]

    # 5) Manual kill arriving AFTER mission RTL latch still outranks mission RTL.
    adapter3._manual_kill = True
    killed_after_rtl = sup3.step_adapter(adapter3, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert killed_after_rtl.kill_latched is True
    assert killed_after_rtl.reasons == ("manual_kill_latched",)
    assert adapter3.rtl_calls == [0, 0]


@pytest.mark.parametrize(
    "exclusion_polygons_en, match",
    [
        ("not-a-tuple", "tuple of polygons"),
        ((((-5.0, 5.0), (5.0, 5.0)),), "at least 3"),
        ((((-5.0, 5.0), (0.0, 5.0), (5.0, 5.0)),), "positive area"),
        ((((-5.0, 5.0), (5.0, 5.0), (float("nan"), 10.0)),), "finite"),
        ((((-5.0, 5.0), (5.0, 15.0), (5.0, 5.0), (-5.0, 10.0)),), "simple"),
        ((((-5.0, 5.0), (5.0, 5.0), (0.0, 5.0), (0.0, 10.0), (-5.0, 10.0)),), "simple"),
    ],
)
def test_safety_envelope_rejects_invalid_exclusion_polygons(exclusion_polygons_en, match):
    with pytest.raises(ValueError, match=match):
        SafetyEnvelope(exclusion_polygons_en=exclusion_polygons_en)


def test_exclusion_polygon_blocks_entry_tunneling_and_edge_graze_but_allows_departure():
    incl = ((-40.0, -40.0), (40.0, -40.0), (40.0, 40.0), (-40.0, 40.0))
    excl = ((-10.0, 12.0), (10.0, 12.0), (10.0, 24.0), (-10.0, 24.0))
    env = SafetyEnvelope(max_radius_m=100.0, polygon_en=incl, exclusion_polygons_en=(excl,))
    sup = SafetySupervisor(env, lookahead_m=0.5)

    assert env.inside_geofence(0.0, 0.0) is True
    assert env.inside_geofence(0.0, 12.0) is True  # boundary touching permitted for clamping
    assert env.inside_geofence(0.0, 15.0) is False  # strictly inside exclusion

    # Segment helpers catch entry, tunneling completely across, and edge grazing.
    assert segment_outside_polygon(0.0, 0.0, 0.0, 11.5, excl) is True
    assert segment_outside_polygon(0.0, 11.0, 0.0, 12.0, excl) is True
    assert segment_outside_polygon(0.0, 11.0, 0.0, 13.0, excl) is False
    assert segment_outside_polygon(0.0, 11.0, 0.0, 30.0, excl) is False  # full tunnel across
    assert segment_outside_polygon(-15.0, 12.0, 15.0, 12.0, excl) is False  # collinear edge graze
    assert segment_outside_polygon(0.0, 12.0, 0.0, 10.0, excl) is True  # moving south away from edge

    # Step-aware filter clamps a huge northbound tunneling step right to y=12.0 (2 m away).
    tunnel = sup.filter(
        Command(0.0, 1.0, 0.0),
        Pose(0.0, 10.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=2.0,
        max_speed_mps=10.0,
    )
    assert tunnel.clamped is True
    assert "geofence_exclusion" in tunnel.reasons
    assert tunnel.command.forward == pytest.approx(2.0 / 20.0, abs=1e-6)

    # Standing on the south boundary (0, 12): moving north blocked, grazing east blocked, backing south allowed.
    into = sup.filter(
        Command(0.0, 0.5, 0.0), Pose(0.0, 12.0, 0.0), altitude_m=5.0, manual_kill=False, dt=0.5, max_speed_mps=4.0
    )
    assert into.clamped is True and into.command.forward == 0.0 and "geofence_exclusion" in into.reasons
    graze = sup.filter(
        Command(0.0, 0.5, 0.0), Pose(0.0, 12.0, 90.0), altitude_m=5.0, manual_kill=False, dt=0.5, max_speed_mps=4.0
    )
    assert graze.clamped is True and graze.command.forward == 0.0 and "geofence_exclusion" in graze.reasons
    depart = sup.filter(
        Command(0.0, -0.5, 0.0), Pose(0.0, 12.0, 0.0), altitude_m=5.0, manual_kill=False, dt=0.5, max_speed_mps=4.0
    )
    assert depart.clamped is False and depart.command.forward == -0.5

    # Strictly inside exclusion zone: holds zero even when commanding hover or south.
    inside = sup.filter(
        Command(0.0, 0.0, 0.0), Pose(0.0, 18.0, 0.0), altitude_m=5.0, manual_kill=False, dt=0.5, max_speed_mps=4.0
    )
    assert inside.clamped is True and inside.command.forward == 0.0 and "geofence_exclusion" in inside.reasons

    # Lookahead mode (dt=None) also catches exclusion entry and inside-zone breach.
    la_entry = sup.filter(Command(0.0, 1.0, 0.0), Pose(0.0, 11.8, 0.0), altitude_m=5.0, manual_kill=False)
    assert la_entry.clamped is True and la_entry.command.forward == 0.0 and "geofence_exclusion" in la_entry.reasons
    la_ok = sup.filter(Command(0.0, 1.0, 0.0), Pose(0.0, 10.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert la_ok.clamped is False and la_ok.command.forward == 1.0


def test_concave_and_multiple_exclusion_polygons_with_3d_wind_rollout():
    # Concave U-shaped no-fly zone + second box closer along north ray.
    u_excl = (
        (-10.0, 15.0), (10.0, 15.0), (10.0, 25.0), (6.0, 25.0),
        (6.0, 18.0), (-6.0, 18.0), (-6.0, 25.0), (-10.0, 25.0),
    )
    near_excl = ((-4.0, 8.0), (4.0, 8.0), (4.0, 11.0), (-4.0, 11.0))
    env = SafetyEnvelope(
        max_radius_m=80.0,
        min_altitude_m=1.5,
        max_altitude_m=20.0,
        exclusion_polygons_en=(u_excl, near_excl),
    )
    sup = SafetySupervisor(env)

    # Inside the open bay of the U-shape (0, 20) is safe; flying south into the base bar (y=18) clamps at 2 m.
    bay = sup.filter(
        Command(0.0, 1.0, 0.0), Pose(0.0, 20.0, 180.0), altitude_m=5.0, manual_kill=False, dt=1.0, max_speed_mps=10.0
    )
    assert bay.clamped is True
    assert bay.reasons == ("geofence_exclusion",)
    assert bay.command.forward == pytest.approx(2.0 / 10.0, abs=1e-6)

    # Multiple exclusions: nearest obstacle (y=8, 3 m ahead of y=5) wins and emits one reason.
    multi = sup.filter(
        Command(0.0, 1.0, 0.0), Pose(0.0, 5.0, 0.0), altitude_m=5.0, manual_kill=False, dt=2.0, max_speed_mps=10.0
    )
    assert multi.clamped is True
    assert multi.reasons == ("geofence_exclusion",)
    assert multi.command.forward == pytest.approx(3.0 / 20.0, abs=1e-6)

    # Full 3D rollout where rider crosses straight through near_excl: drone never penetrates.
    fixes = [RiderFix(float(t), 0.0, 5.0 + 1.5 * t, 1.0) for t in range(16)]
    ticks = simulate_3d_wind(
        fixes,
        supervisor=SafetySupervisor(env),
        start=DroneState3D(east=0.0, north=0.0, altitude_m=4.0, heading_deg=0.0),
        target_altitude_offset_m=4.0,
    )
    assert all(env.inside_geofence(s.drone.east, s.drone.north) for s in ticks)
    assert max(s.drone.north for s in ticks) <= 8.0 + 1e-6
    assert any("geofence_exclusion" in s.safe.reasons for s in ticks)


def test_exclusion_polygon_tuple_error_and_concave_vertex_and_adjacent_seam():
    # Passing a list instead of tuple gives an accurate tuple error message.
    with pytest.raises(ValueError, match="tuple"):
        SafetyEnvelope(polygon_en=[(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0)])  # type: ignore[arg-type]

    # Concave L-shape exclusion: ray into reflex vertex (4, 14) clamps right at vertex;
    # ray starting on boundary moving into open quadrant clamps at the opposite wall.
    l_excl = ((0.0, 10.0), (10.0, 10.0), (10.0, 14.0), (4.0, 14.0), (4.0, 20.0), (0.0, 20.0))
    sup_l = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, exclusion_polygons_en=(l_excl,)))
    into_reflex = sup_l.filter(
        Command(0.0, 1.0, 0.0), Pose(6.0, 16.0, 225.0), altitude_m=5.0, manual_kill=False, dt=1.0, max_speed_mps=10.0
    )
    assert into_reflex.clamped is True
    assert into_reflex.reasons == ("geofence_exclusion",)
    assert into_reflex.command.forward == pytest.approx(math.hypot(2.0, 2.0) / 10.0, abs=1e-6)

    # Adjacent exclusion polygons sharing a seam at x=0: flying straight into the seam clamps at y=10.
    excl_left = ((-10.0, 10.0), (0.0, 10.0), (0.0, 20.0), (-10.0, 20.0))
    excl_right = ((0.0, 10.0), (10.0, 10.0), (10.0, 20.0), (0.0, 20.0))
    sup_seam = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, exclusion_polygons_en=(excl_left, excl_right)))
    into_seam = sup_seam.filter(
        Command(0.0, 1.0, 0.0), Pose(0.0, 8.0, 0.0), altitude_m=5.0, manual_kill=False, dt=1.0, max_speed_mps=10.0
    )
    assert into_seam.clamped is True
    assert into_seam.reasons == ("geofence_exclusion",)
    assert into_seam.command.forward == pytest.approx(0.2, abs=1e-6)
    on_seam = sup_seam.filter(
        Command(0.0, 1.0, 0.0), Pose(0.0, 15.0, 0.0), altitude_m=5.0, manual_kill=False, dt=1.0, max_speed_mps=10.0
    )
    assert on_seam.clamped is True and on_seam.command.forward == 0.0


# ---- Wave 4: Opt-in GPS 3D-fix gate, LAND escalation, and battery voltage gate ----


class TelemetryFakeAutopilot(FakeAutopilot):
    """Fake autopilot supporting Wave 4 telemetry getters and LAND/RTL commands."""

    def __init__(self) -> None:
        super().__init__(Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=False)
        self.t = 100.0
        self.gps: object | None = None
        self.gps_fresh = True
        self.ss: object | None = None
        self.ss_fresh = True
        self.ap: object | None = None
        self.ap_fresh = True
        self.rtl_calls = 0
        self.land_calls = 0
        self.transport_error_count = 0
        self.fail_next_land = False
        self.fail_next_rtl = False
        self._kill_reason: str | None = None

    def poll(self) -> None:
        pass

    def close(self) -> None:
        pass

    def now(self) -> float:
        return self.t

    def kill_reason(self) -> str | None:
        return self._kill_reason

    def gps_raw(self):
        return self.gps

    def gps_raw_fresh(self, now: float | None = None) -> bool:
        return self.gps_fresh

    def sys_status(self):
        return self.ss

    def sys_status_fresh(self, now: float | None = None) -> bool:
        return self.ss_fresh

    def autopilot_state(self):
        return self.ap

    def autopilot_state_fresh(self, now: float | None = None) -> bool:
        return self.ap_fresh

    def request_return_to_launch(self) -> None:
        self.rtl_calls += 1
        if self.fail_next_rtl:
            self.fail_next_rtl = False
            self.transport_error_count += 1

    def request_land(self) -> None:
        self.land_calls += 1
        if self.fail_next_land:
            self.fail_next_land = False
            self.transport_error_count += 1


class _FakeGps:
    def __init__(self, has_3d_fix: bool) -> None:
        self.has_3d_fix = has_3d_fix


class _FakeSysStatus:
    def __init__(self, voltage_battery_v: float | None) -> None:
        self.voltage_battery_v = voltage_battery_v


class _FakeApState:
    def __init__(self, custom_mode: int) -> None:
        self.custom_mode = custom_mode


def test_wave4_supervisor_validation_errors():
    with pytest.raises(ValueError, match="escalate_action"):
        SafetySupervisor(escalate_action="hover")
    with pytest.raises(ValueError, match="require_gps_3d_fix"):
        SafetySupervisor(require_gps_3d_fix=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="escalate_on_gps_loss"):
        SafetySupervisor(escalate_on_gps_loss=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="require_gps_3d_fix=True"):
        SafetySupervisor(require_gps_3d_fix=False, escalate_on_gps_loss=True)
    with pytest.raises(ValueError, match="min_battery_voltage_v"):
        SafetySupervisor(min_battery_voltage_v=0.0)
    with pytest.raises(ValueError, match="min_battery_voltage_v"):
        SafetySupervisor(min_battery_voltage_v=float("nan"))
    with pytest.raises(ValueError, match="min_battery_voltage_v"):
        SafetySupervisor(min_battery_voltage_v=True)  # type: ignore[arg-type]

    sup = SafetySupervisor()
    for kw in (
        {"gps_unhealthy": 1},
        {"battery_low": 1},
        {"battery_telemetry_stale": 1},
    ):
        with pytest.raises(ValueError):
            sup.filter(Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, **kw)  # type: ignore[arg-type]


def test_wave4_supervisor_escalate_action_land_and_retry():
    ap = TelemetryFakeAutopilot()
    sup = SafetySupervisor(escalate_return_home=True, escalate_action="land")

    # Healthy tick does not escalate.
    s0 = sup.step_adapter(ap, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert s0.clamped is False and ap.land_calls == 0 and ap.rtl_calls == 0

    # First escalation hits transport error -> retries on next tick, then stays single-shot.
    ap.fail_next_land = True
    s1 = sup.step_adapter(ap, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s1.command == Command(0.0, 0.0, 0.0)
    assert "mission_land_requested" in s1.reasons
    assert sup.rtl_requested is True
    assert sup.land_requested is True
    assert ap.land_calls == 1 and ap.rtl_calls == 0

    s2 = sup.step_adapter(ap, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert s2.command == Command(0.0, 0.0, 0.0)
    assert ap.land_calls == 2 and ap.rtl_calls == 0

    # Subsequent ticks do not re-send LAND.
    s3 = sup.step_adapter(ap, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert s3.command == Command(0.0, 0.0, 0.0)
    assert ap.land_calls == 2 and ap.rtl_calls == 0

    # Reset requires confirmed_disarmed=True.
    with pytest.raises(ValueError):
        sup.reset_escalation(confirmed_disarmed=False)
    sup.reset_escalation(confirmed_disarmed=True)
    assert sup.rtl_requested is False and sup.land_requested is False
    s4 = sup.step_adapter(ap, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert s4.clamped is False and s4.command == Command(0.0, 0.5, 0.0)


def test_wave4_supervisor_require_gps_3d_fix_and_escalate_on_gps_loss():
    ap = TelemetryFakeAutopilot()
    # Non-escalating GPS gate: clamps while unhealthy, recovers cleanly when 3D fix returns.
    sup_gate = SafetySupervisor(require_gps_3d_fix=True)
    s_none = sup_gate.step_adapter(ap, Command(0.0, 0.6, 0.0))
    assert s_none.clamped is True and s_none.command == Command(0.0, 0.0, 0.0)
    assert s_none.reasons == ("gps_no_3d_fix",)
    assert ap.land_calls == 0

    ap.gps = _FakeGps(has_3d_fix=False)
    s_2d = sup_gate.step_adapter(ap, Command(0.0, 0.6, 0.0))
    assert s_2d.reasons == ("gps_no_3d_fix",)

    ap.gps = _FakeGps(has_3d_fix=True)
    ap.gps_fresh = False
    s_stale = sup_gate.step_adapter(ap, Command(0.0, 0.6, 0.0))
    assert s_stale.reasons == ("gps_no_3d_fix",)

    ap.gps_fresh = True
    s_ok = sup_gate.step_adapter(ap, Command(0.0, 0.6, 0.0))
    assert s_ok.clamped is False and s_ok.command == Command(0.0, 0.6, 0.0)

    # Escalating GPS loss: latches LAND and overrides earlier RTL escalation, and later RTL never overrides LAND.
    ap2 = TelemetryFakeAutopilot()
    ap2.gps = _FakeGps(has_3d_fix=True)
    sup_esc = SafetySupervisor(
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    ap2.ap = _FakeApState(custom_mode=4)
    # Step 1: Mission RTL fires first while GPS is healthy.
    sup_esc.step_adapter(ap2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert ap2.rtl_calls == 1 and ap2.land_calls == 0
    # Step 2: GPS is lost -> LAND escalation overrides RTL with single-shot request_land().
    ap2.gps = _FakeGps(has_3d_fix=False)
    ap2.ap = _FakeApState(custom_mode=9)
    s_loss = sup_esc.step_adapter(ap2, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert sup_esc.land_requested is True
    assert "gps_loss_land_requested" in s_loss.reasons
    assert "autopilot_non_guided" in s_loss.reasons
    assert ap2.land_calls == 1 and ap2.rtl_calls == 1
    # Step 3: Even if GPS recovers, latch remains until reset_escalation(confirmed_disarmed=True).
    ap2.gps = _FakeGps(has_3d_fix=True)
    sup_esc.step_adapter(ap2, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert ap2.land_calls == 1 and ap2.rtl_calls == 1

    # Reverse order: GPS-loss LAND fires FIRST -> subsequent RETURN_HOME_REQUESTED must NEVER send RTL!
    ap3 = TelemetryFakeAutopilot()
    ap3.gps = _FakeGps(has_3d_fix=False)
    sup_rev = SafetySupervisor(
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
    )
    sup_rev.step_adapter(ap3, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert sup_rev.land_requested is True and ap3.land_calls == 1 and ap3.rtl_calls == 0
    sup_rev.step_adapter(ap3, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert ap3.land_calls == 1 and ap3.rtl_calls == 0

    # If escalate_action="land" already sent LAND, later GPS loss must not double-send request_land().
    ap4 = TelemetryFakeAutopilot()
    ap4.gps = _FakeGps(has_3d_fix=True)
    sup_nodup = SafetySupervisor(
        escalate_return_home=True,
        escalate_action="land",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
    )
    sup_nodup.step_adapter(ap4, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert ap4.land_calls == 1
    ap4.gps = _FakeGps(has_3d_fix=False)
    sup_nodup.step_adapter(ap4, Command(0.0, 0.5, 0.0), mode=Mode.TRACKING)
    assert ap4.land_calls == 1


def test_wave4_supervisor_battery_gate_and_manual_kill_priority():
    ap = TelemetryFakeAutopilot()
    sup = SafetySupervisor(
        min_battery_voltage_v=10.8,
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    ap.gps = _FakeGps(has_3d_fix=True)
    ap.ap = _FakeApState(custom_mode=4)

    # Missing sys_status fails closed with battery_telemetry_stale.
    s_miss = sup.step_adapter(ap, Command(0.0, 0.5, 0.0))
    assert s_miss.clamped is True and s_miss.command == Command(0.0, 0.0, 0.0)
    assert s_miss.reasons == ("battery_telemetry_stale",)

    # Invalid voltage (None / NaN / bool / non-numeric string) or stale sys_status fails closed.
    ap.ss = _FakeSysStatus(None)
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("battery_telemetry_stale",)
    ap.ss = _FakeSysStatus(float("nan"))
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("battery_telemetry_stale",)
    ap.ss = _FakeSysStatus(True)  # type: ignore[arg-type]
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("battery_telemetry_stale",)
    ap.ss = _FakeSysStatus("11.5")  # type: ignore[arg-type]
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("battery_telemetry_stale",)
    ap.ss = _FakeSysStatus(12.2)
    ap.ss_fresh = False
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("battery_telemetry_stale",)

    # Non-bool truthy has_3d_fix (e.g. "false") must fail closed on require_gps_3d_fix.
    sup_gps_strict = SafetySupervisor(require_gps_3d_fix=True)
    ap_bad_gps = TelemetryFakeAutopilot()
    ap_bad_gps.gps = _FakeGps("false")  # type: ignore[arg-type]
    assert sup_gps_strict.step_adapter(ap_bad_gps, Command(0.0, 0.5, 0.0)).reasons == ("gps_no_3d_fix",)

    # Below threshold fails closed with battery_low.
    ap.ss_fresh = True
    ap.ss = _FakeSysStatus(10.4)
    s_low = sup.step_adapter(ap, Command(0.0, 0.5, 0.0))
    assert s_low.clamped is True and s_low.command == Command(0.0, 0.0, 0.0)
    assert s_low.reasons == ("battery_low",)

    # Nominal voltage passes cleanly.
    ap.ss = _FakeSysStatus(11.8)
    s_nom = sup.step_adapter(ap, Command(0.0, 0.5, 0.0))
    assert s_nom.clamped is False and s_nom.command == Command(0.0, 0.5, 0.0)

    # Manual kill ALWAYS outranks GPS loss and battery low and blocks request_land().
    ap._manual_kill = True
    ap._kill_reason = "rc"
    ap.gps = _FakeGps(has_3d_fix=False)
    ap.ss = _FakeSysStatus(9.5)
    s_kill = sup.step_adapter(ap, Command(0.0, 0.5, 0.0))
    assert s_kill.kill_latched is True
    assert s_kill.reasons == ("manual_kill_latched",)
    assert ap.land_calls == 0 and ap.rtl_calls == 0


class _FakeFenceStatus:
    def __init__(self, breach_status: int) -> None:
        self.breach_status = breach_status


class _FakeAttitude:
    def __init__(self, max_tilt_deg: float) -> None:
        self.max_tilt_deg = max_tilt_deg


class Wave5FakeAutopilot(TelemetryFakeAutopilot):
    def __init__(self) -> None:
        super().__init__()
        self.fence = None
        self.fence_fresh = True
        self.att = None
        self.att_fresh = True
        self.downward_m = None
        self.forward_obs_m = None

    def fence_status(self):
        return self.fence

    def fence_status_fresh(self, now: float | None = None) -> bool:
        return self.fence_fresh

    def attitude(self):
        return self.att

    def attitude_state_fresh(self, now: float | None = None) -> bool:
        return self.att_fresh

    def downward_range_m(self, now: float | None = None):
        return self.downward_m

    def forward_obstacle_m(self, now: float | None = None):
        return self.forward_obs_m


def test_wave5_supervisor_validation_errors():
    with pytest.raises(ValueError, match="suppress_on_fence_breach"):
        SafetySupervisor(suppress_on_fence_breach=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="min_obstacle_distance_m"):
        SafetySupervisor(min_obstacle_distance_m=0.0)
    with pytest.raises(ValueError, match="min_obstacle_distance_m"):
        SafetySupervisor(min_obstacle_distance_m=float("nan"))
    with pytest.raises(ValueError, match="min_obstacle_distance_m"):
        SafetySupervisor(min_obstacle_distance_m=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="min_ground_clearance_m"):
        SafetySupervisor(min_ground_clearance_m=-1.0)
    with pytest.raises(ValueError, match="min_ground_clearance_m"):
        SafetySupervisor(min_ground_clearance_m=float("inf"))
    with pytest.raises(ValueError, match="max_tilt_deg"):
        SafetySupervisor(max_tilt_deg=0.0)
    with pytest.raises(ValueError, match="max_tilt_deg"):
        SafetySupervisor(max_tilt_deg=91.0)
    with pytest.raises(ValueError, match="max_tilt_deg"):
        SafetySupervisor(max_tilt_deg=True)  # type: ignore[arg-type]

    sup = SafetySupervisor()
    for kw in (
        {"autopilot_fence_breached": 1},
        {"fence_status_stale": 1},
        {"obstacle_telemetry_stale": 1},
        {"ground_clearance_stale": 1},
        {"attitude_telemetry_stale": 1},
        {"forward_obstacle_m": True},
        {"forward_obstacle_m": "5.0"},
        {"ground_clearance_m": True},
        {"tilt_deg": True},
    ):
        with pytest.raises(ValueError):
            sup.filter(Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, **kw)  # type: ignore[arg-type]

    for kw in (
        {"forward_obstacle_m": float("nan")},
        {"ground_clearance_m": float("inf")},
        {"tilt_deg": float("-inf")},
    ):
        res = sup.filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, **kw)
        assert res.clamped is True and res.command == Command(0.0, 0.0, 0.0)
        assert res.reasons == ("non_finite_input",)


def test_wave5_supervisor_fence_breach_and_tilt_gates():
    ap = Wave5FakeAutopilot()
    sup = SafetySupervisor(
        suppress_on_fence_breach=True,
        max_tilt_deg=35.0,
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    ap.ap = _FakeApState(custom_mode=4)

    # Missing fence status and attitude fail closed.
    s0 = sup.step_adapter(ap, Command(0.1, 0.5, 0.0))
    assert s0.clamped is True and s0.command == Command(0.0, 0.0, 0.0)
    assert "fence_status_stale" in s0.reasons
    assert "attitude_telemetry_stale" in s0.reasons

    # Healthy clear fence + level attitude pass cleanly.
    ap.fence = _FakeFenceStatus(0)
    ap.att = _FakeAttitude(12.5)
    s_ok = sup.step_adapter(ap, Command(0.1, 0.5, 0.0))
    assert s_ok.clamped is False and s_ok.command == Command(0.1, 0.5, 0.0)

    # Active autopilot fence breach fails closed even while GUIDED (e.g. FENCE_ACTION=0 Report Only).
    ap.fence = _FakeFenceStatus(1)
    s_breach = sup.step_adapter(ap, Command(0.1, 0.5, 0.2))
    assert s_breach.clamped is True and s_breach.command == Command(0.0, 0.0, 0.0)
    assert s_breach.reasons == ("autopilot_fence_breach",)

    # Stale fence status after a known active breach STILL reports autopilot_fence_breach.
    ap.fence_fresh = False
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("autopilot_fence_breach",)

    # Stale clear fence status fails closed with fence_status_stale; bad breach type fails closed.
    ap.fence = _FakeFenceStatus(0)
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("fence_status_stale",)
    ap.fence_fresh = True
    ap.fence = _FakeFenceStatus(True)  # type: ignore[arg-type]
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("fence_status_stale",)

    # Restore clear fence and test excessive tilt + stale/invalid tilt.
    ap.fence = _FakeFenceStatus(0)
    ap.att = _FakeAttitude(42.0)
    s_tilt = sup.step_adapter(ap, Command(0.2, 0.5, 0.1))
    assert s_tilt.clamped is True and s_tilt.command == Command(0.0, 0.0, 0.0)
    assert s_tilt.reasons == ("excessive_tilt",)

    ap.att = _FakeAttitude(-1.0)
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("attitude_telemetry_stale",)
    ap.att = _FakeAttitude(float("nan"))
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("attitude_telemetry_stale",)
    ap.att = _FakeAttitude(10.0)
    ap.att_fresh = False
    assert sup.step_adapter(ap, Command(0.0, 0.5, 0.0)).reasons == ("attitude_telemetry_stale",)


def test_wave5_supervisor_obstacle_proximity_and_ground_clearance_clamps():
    # Obstacle proximity: proportional step-aware clamp on forward > 0, never blocks backing away or yaw!
    sup_obs = SafetySupervisor(min_obstacle_distance_m=4.0)
    pose = Pose(0.0, 0.0, 0.0)

    # Clear scan (None) or distant obstacle passes unclamped.
    assert sup_obs.filter(
        Command(0.2, 0.8, 0.1), pose, 5.0, False, dt=0.5, max_speed_mps=2.0, forward_obstacle_m=None
    ).clamped is False
    assert sup_obs.filter(
        Command(0.2, 0.8, 0.1), pose, 5.0, False, dt=0.5, max_speed_mps=2.0, forward_obstacle_m=10.0
    ).clamped is False

    # Step-aware proportional braking: 4.5 m obstacle, 4.0 m min, step_scale=1.0 m -> forward clamped to 0.5.
    s_prop = sup_obs.filter(
        Command(0.3, 1.0, 0.2), pose, 5.0, False, dt=0.5, max_speed_mps=2.0, forward_obstacle_m=4.5
    )
    assert s_prop.clamped is True and s_prop.reasons == ("obstacle_proximity",)
    assert s_prop.command.forward == pytest.approx(0.5)
    assert s_prop.command.yaw == pytest.approx(0.3)
    assert s_prop.command.climb == pytest.approx(0.2)

    # Inside min_obstacle_distance_m: forward > 0 blocked, forward < 0 (backing away) & yaw allowed!
    s_stop = sup_obs.filter(
        Command(0.4, 0.7, 0.1), pose, 5.0, False, dt=0.5, max_speed_mps=2.0, forward_obstacle_m=3.2
    )
    assert s_stop.clamped is True and s_stop.command == Command(0.4, 0.0, 0.1)
    assert s_stop.reasons == ("obstacle_proximity",)

    s_back = sup_obs.filter(
        Command(0.4, -0.6, 0.1), pose, 5.0, False, dt=0.5, max_speed_mps=2.0, forward_obstacle_m=2.0
    )
    assert s_back.clamped is False and s_back.command == Command(0.4, -0.6, 0.1)

    # Lookahead (non-step-aware) obstacle clamp.
    s_la = sup_obs.filter(Command(0.0, 1.0, 0.0), pose, 5.0, False, forward_obstacle_m=4.2)
    assert s_la.clamped is True and s_la.command.forward == 0.0 and s_la.reasons == ("obstacle_proximity",)

    # Ground clearance floor: blocks descent only, permits climb and horizontal flight.
    sup_gnd = SafetySupervisor(min_ground_clearance_m=2.0)
    ap = Wave5FakeAutopilot()

    # Missing downward rangefinder blocks descent with ground_clearance_stale, permits climb!
    s_stale_down = sup_gnd.step_adapter(ap, Command(0.1, 0.5, -0.5), dt=0.5, max_climb_mps=1.0)
    assert s_stale_down.clamped is True
    assert s_stale_down.command == Command(0.1, 0.5, 0.0)
    assert s_stale_down.reasons == ("ground_clearance_stale",)

    s_stale_up = sup_gnd.step_adapter(ap, Command(0.1, 0.5, 0.5), dt=0.5, max_climb_mps=1.0)
    assert s_stale_up.clamped is False and s_stale_up.command == Command(0.1, 0.5, 0.5)

    # Step-aware proportional ground-clearance floor: 2.25 m AGL, min 2.0 m, step_scale=0.5 m -> climb=-0.5.
    ap.downward_m = 2.25
    s_gnd_prop = sup_gnd.step_adapter(ap, Command(0.0, 0.4, -1.0), dt=0.5, max_climb_mps=1.0)
    assert s_gnd_prop.clamped is True and s_gnd_prop.reasons == ("ground_clearance_floor",)
    assert s_gnd_prop.command.climb == pytest.approx(-0.5)
    assert s_gnd_prop.command.forward == pytest.approx(0.4)

    # At/below ground clearance floor: climb < 0 zeroed, climb > 0 allowed.
    ap.downward_m = 1.8
    s_gnd_zero = sup_gnd.step_adapter(ap, Command(0.0, 0.4, -0.8), dt=0.5, max_climb_mps=1.0)
    assert s_gnd_zero.clamped is True and s_gnd_zero.command == Command(0.0, 0.4, 0.0)
    assert s_gnd_zero.reasons == ("ground_clearance_floor",)
    s_gnd_climb = sup_gnd.step_adapter(ap, Command(0.0, 0.4, 0.8), dt=0.5, max_climb_mps=1.0)
    assert s_gnd_climb.clamped is False and s_gnd_climb.command == Command(0.0, 0.4, 0.8)

    # Adapter forward_obstacle_m() automatic lookup & invalid non-finite sanitization in step_adapter.
    ap_obs = Wave5FakeAutopilot()
    ap_obs.forward_obs_m = 3.0
    s_ap_obs = sup_obs.step_adapter(ap_obs, Command(0.0, 0.8, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_ap_obs.clamped is True and s_ap_obs.command.forward == 0.0
    ap_obs.forward_obs_m = float("nan")
    s_ap_nan = sup_obs.step_adapter(ap_obs, Command(0.0, 0.8, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_ap_nan.clamped is True and s_ap_nan.command.forward == 0.0

    # Manual kill ALWAYS outranks active LAND escalation, fence breach, tilt, obstacle, and ground gates!
    ap_prio = Wave5FakeAutopilot()
    ap_prio.gps = _FakeGps(has_3d_fix=False)
    ap_prio.fence = _FakeFenceStatus(1)
    ap_prio.att = _FakeAttitude(60.0)
    sup_all = SafetySupervisor(
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        suppress_on_fence_breach=True,
        max_tilt_deg=30.0,
        min_obstacle_distance_m=4.0,
        min_ground_clearance_m=2.0,
    )
    # First latch GPS-loss LAND escalation.
    s_esc = sup_all.step_adapter(ap_prio, Command(0.0, 0.5, -0.5))
    assert sup_all.land_requested is True and s_esc.kill_latched is False
    assert ap_prio.land_calls == 1
    # Now trigger manual RC kill -> MUST immediately override active escalation!
    ap_prio._manual_kill = True
    ap_prio._kill_reason = "rc"
    s_override = sup_all.step_adapter(ap_prio, Command(0.0, 0.5, -0.5))
    assert s_override.kill_latched is True
    assert s_override.reasons == ("manual_kill_latched",)
    assert s_override.command == Command(0.0, 0.0, 0.0)
    assert ap_prio.land_calls == 1


def test_wave5_review_fail_closed_obstacle_sensor_3d_tilt_and_combined_gates():
    from follow_me import sitl_bridge as bridge

    class _FakeClock:
        def __init__(self, t: float = 100.0) -> None:
            self.t = t

        def __call__(self) -> float:
            return self.t

    class _MemTransport:
        def __init__(self) -> None:
            self.inbox: list[bytes] = []
            self.sent: list[bytes] = []

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            out = self.inbox[:max_datagrams]
            del self.inbox[:max_datagrams]
            return out

        def send(self, datagram: bytes) -> None:
            self.sent.append(datagram)

    clk = _FakeClock(100.0)
    tr = _MemTransport()
    ad = bridge.MavlinkAdapter(tr, clock=clk, heartbeat_interval_s=None)

    def push_base(seq_start: int) -> None:
        tr.inbox.extend(
            [
                bridge.encode_heartbeat(seq=seq_start, custom_mode=4, type=2, autopilot=3, base_mode=0x81),
                bridge.encode_local_position_ned(
                    seq=seq_start + 1, time_boot_ms=int(clk.t * 1000), x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
                ),
                bridge.encode_altitude(seq=seq_start + 2, time_usec=int(clk.t * 1_000_000), altitude_relative=5.0),
            ]
        )

    sup_obs = SafetySupervisor(min_obstacle_distance_m=3.0)

    # 1. Missing forward sensor fails closed on forward > 0, allows backing away / yaw / climb.
    push_base(0)
    s_missing = sup_obs.step_adapter(ad, Command(0.2, 0.8, 0.3), dt=0.5, max_speed_mps=2.0)
    assert s_missing.clamped is True
    assert s_missing.command == Command(0.2, 0.0, 0.3)
    assert s_missing.reasons == ("obstacle_telemetry_stale",)
    s_missing_back = sup_obs.step_adapter(ad, Command(0.2, -0.5, 0.3), dt=0.5, max_speed_mps=2.0)
    assert s_missing_back.clamped is False and s_missing_back.command == Command(0.2, -0.5, 0.3)

    # 2. Obstacle inside sensor min_distance dead zone (10 cm < 20 cm) fails closed as obstacle_proximity!
    tr.inbox.append(
        bridge.encode_distance_sensor(seq=3, min_distance=20, max_distance=2500, current_distance=10, orientation=0)
    )
    s_deadzone = sup_obs.step_adapter(ad, Command(0.1, 1.0, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_deadzone.clamped is True
    assert s_deadzone.command == Command(0.1, 0.0, 0.0)
    assert s_deadzone.reasons == ("obstacle_proximity",)

    # 3. Fresh out-of-range-high reading (< 0xFFFF) passes when sensor max range exceeds min_obstacle + step,
    #    but fails closed when sensor max range (1.5 m) is shorter than required 3.0 m clearance!
    tr.inbox.append(
        bridge.encode_distance_sensor(seq=4, min_distance=20, max_distance=2500, current_distance=2501, orientation=0)
    )
    s_clear_sky = sup_obs.step_adapter(ad, Command(0.1, 1.0, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_clear_sky.clamped is False and s_clear_sky.command == Command(0.1, 1.0, 0.0)

    tr.inbox.append(
        bridge.encode_distance_sensor(seq=5, min_distance=20, max_distance=150, current_distance=151, orientation=0)
    )
    s_short_sensor = sup_obs.step_adapter(ad, Command(0.1, 1.0, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_short_sensor.clamped is True
    assert s_short_sensor.command.forward == 0.0
    assert s_short_sensor.reasons == ("obstacle_proximity",)

    # 4. 0xFFFF unknown/fault fails closed with obstacle_telemetry_stale.
    tr.inbox.append(
        bridge.encode_distance_sensor(seq=6, min_distance=20, max_distance=2500, current_distance=0xFFFF, orientation=0)
    )
    s_fault = sup_obs.step_adapter(ad, Command(0.1, 1.0, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_fault.clamped is True and s_fault.command.forward == 0.0
    assert s_fault.reasons == ("obstacle_telemetry_stale",)

    # 5. Forward sensor seen then goes stale (> stale_after_s) fails closed with obstacle_telemetry_stale!
    tr.inbox.append(
        bridge.encode_distance_sensor(seq=7, min_distance=20, max_distance=2500, current_distance=600, orientation=0)
    )
    assert sup_obs.step_adapter(ad, Command(0.0, 1.0, 0.0), dt=0.5, max_speed_mps=2.0).clamped is False
    clk.t = 103.0
    push_base(8)
    s_stale = sup_obs.step_adapter(ad, Command(0.2, 1.0, 0.0), dt=0.5, max_speed_mps=2.0)
    assert s_stale.clamped is True
    assert s_stale.command == Command(0.2, 0.0, 0.0)
    assert s_stale.reasons == ("obstacle_telemetry_stale",)

    # Direct filter() obstacle_telemetry_stale check.
    s_filt_stale = sup_obs.filter(
        Command(0.3, 0.9, -0.1), Pose(0.0, 0.0, 0.0), 5.0, False, obstacle_telemetry_stale=True
    )
    assert s_filt_stale.clamped is True
    assert s_filt_stale.command == Command(0.3, 0.0, -0.1)
    assert s_filt_stale.reasons == ("obstacle_telemetry_stale",)

    # 6. Combined roll=30 deg + pitch=30 deg has true 3D tilt 41.41 deg -> caught by max_tilt_deg=35!
    tr.inbox.append(
        bridge.encode_attitude(seq=11, time_boot_ms=103000, roll=math.radians(30.0), pitch=math.radians(30.0), yaw=0.0)
    )
    sup_tilt = SafetySupervisor(max_tilt_deg=35.0)
    s_diag_tilt = sup_tilt.step_adapter(ad, Command(0.0, 1.0, 0.0))
    assert s_diag_tilt.clamped is True
    assert s_diag_tilt.command == Command(0.0, 0.0, 0.0)
    assert s_diag_tilt.reasons == ("excessive_tilt",)

    # 7. Simultaneous inclusion + exclusion polygons + obstacle + ground clearance + tilt + fence + step dt.
    env = SafetyEnvelope(
        max_radius_m=20.0,
        min_altitude_m=1.0,
        max_altitude_m=15.0,
        polygon_en=((-15.0, -15.0), (15.0, -15.0), (15.0, 15.0), (-15.0, 15.0)),
        exclusion_polygons_en=(((-3.0, 4.0), (3.0, 4.0), (3.0, 8.0), (-3.0, 8.0)),),
    )
    sup_combo = SafetySupervisor(
        env,
        suppress_on_fence_breach=True,
        min_obstacle_distance_m=3.0,
        min_ground_clearance_m=2.0,
        max_tilt_deg=30.0,
    )
    # Exclusion at 0.5 m ahead, obstacle clearance 0.2 m, ground clearance 0.1 m, tilt at exact limit 30.0 deg.
    s_combo = sup_combo.filter(
        Command(0.2, 1.0, -1.0),
        Pose(0.0, 3.5, 0.0),
        altitude_m=2.3,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=2.0,
        max_climb_mps=1.0,
        forward_obstacle_m=3.2,
        ground_clearance_m=2.1,
        tilt_deg=30.0,
    )
    assert s_combo.clamped is True
    assert s_combo.command.forward == pytest.approx(0.2)
    assert s_combo.command.climb == pytest.approx(-0.2)
    assert s_combo.command.yaw == pytest.approx(0.2)
    assert s_combo.reasons == ("geofence_exclusion", "obstacle_proximity", "ground_clearance_floor")

    # Tilt exceeding edge tolerance zeroes all 3 axes; zero/negative obstacle & ground clearances fail closed.
    s_edge = sup_combo.filter(
        Command(0.2, 1.0, -1.0),
        Pose(0.0, 0.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        tilt_deg=30.0 + 1e-8,
        ground_clearance_m=5.0,
    )
    assert s_edge.clamped is True and s_edge.command == Command(0.0, 0.0, 0.0)
    assert s_edge.reasons == ("excessive_tilt",)

    s_zero = sup_combo.filter(
        Command(0.2, 1.0, -1.0),
        Pose(0.0, 0.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=2.0,
        max_climb_mps=1.0,
        forward_obstacle_m=0.0,
        ground_clearance_m=0.0,
        tilt_deg=0.0,
    )
    assert s_zero.command == Command(0.2, 0.0, 0.0)
    assert s_zero.reasons == ("obstacle_proximity", "ground_clearance_floor")

    s_neg = sup_combo.filter(
        Command(0.2, 1.0, -1.0),
        Pose(0.0, 0.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        forward_obstacle_m=-2.0,
        ground_clearance_m=-2.0,
        tilt_deg=0.0,
    )
    assert s_neg.command == Command(0.2, 0.0, 0.0)
    assert s_neg.reasons == ("obstacle_proximity", "ground_clearance_stale")


def _make_bridge_harness(t0: float = 10.0, *, kill_channel: int | None = None):
    from follow_me import sitl_bridge as bridge

    class _Clock:
        def __init__(self, t: float) -> None:
            self.t = t

        def __call__(self) -> float:
            return self.t

    class _Transport:
        def __init__(self) -> None:
            self.inbox: list[bytes] = []
            self.sent: list[bytes] = []
            self.fail_next_cmd_long = False

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            out = self.inbox[:max_datagrams]
            del self.inbox[:max_datagrams]
            return out

        def send(self, datagram: bytes) -> None:
            if self.fail_next_cmd_long:
                frame = bridge.decode_frame(datagram)
                if frame.msgid == bridge.MSG_COMMAND_LONG:
                    self.fail_next_cmd_long = False
                    raise OSError("transient ENOBUFS")
            self.sent.append(datagram)

    clk = _Clock(t0)
    tr = _Transport()
    ad = bridge.MavlinkAdapter(
        tr,
        clock=clk,
        heartbeat_interval_s=None,
        system_id=1,
        component_id=190,
        kill_channel=kill_channel,
    )
    seq_box = [0]

    def next_seq() -> int:
        val = seq_box[0]
        seq_box[0] = (val + 1) % 256
        return val

    def push_fresh(*, custom_mode: int = 4, gps_fix: int | None = None) -> None:
        tr.inbox.extend(
            [
                bridge.encode_heartbeat(
                    seq=next_seq(), custom_mode=custom_mode, type=2, autopilot=3, base_mode=0x81
                ),
                bridge.encode_local_position_ned(
                    seq=next_seq(),
                    time_boot_ms=int(clk.t * 1000),
                    x=0.0,
                    y=0.0,
                    z=-5.0,
                    vx=0.0,
                    vy=0.0,
                    vz=0.0,
                ),
                bridge.encode_altitude(
                    seq=next_seq(), time_usec=int(clk.t * 1_000_000), altitude_relative=5.0
                ),
            ]
        )
        if gps_fix is not None:
            tr.inbox.append(
                bridge.encode_gps_raw_int(
                    seq=next_seq(), time_usec=int(clk.t * 1_000_000), fix_type=gps_fix, satellites_visible=10
                )
            )

    def sent_cmd_longs() -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        for raw in tr.sent:
            fr = bridge.decode_frame(raw)
            if fr.msgid == bridge.MSG_COMMAND_LONG:
                out.append((int(fr.fields["command"]), int(fr.fields["confirmation"])))
        return out

    return bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs


def test_escalation_retry_validation_rejects_inconsistent_params() -> None:
    for bad_interval in (0.0, -0.5, float("nan"), float("inf"), True, False, "0.5"):
        with pytest.raises(ValueError, match="escalation_retry_interval_s"):
            SafetySupervisor(
                escalation_retry_interval_s=bad_interval,  # type: ignore[arg-type]
                escalation_max_attempts=3,
            )
    for bad_max in (0, -1, 21, True, False, 2.5):
        with pytest.raises(ValueError, match="escalation_max_attempts"):
            SafetySupervisor(
                escalation_retry_interval_s=0.5,
                escalation_max_attempts=bad_max,  # type: ignore[arg-type]
            )
    with pytest.raises(ValueError, match="escalation_max_attempts"):
        SafetySupervisor(escalation_retry_interval_s=0.5, escalation_max_attempts=1)
    with pytest.raises(ValueError, match="escalation_retry_interval_s"):
        SafetySupervisor(escalation_retry_interval_s=None, escalation_max_attempts=3)
    for bad_mode in (-1, True, False, 6.0, "6"):
        with pytest.raises(ValueError, match="rtl_custom_mode"):
            SafetySupervisor(rtl_custom_mode=bad_mode)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="land_custom_mode"):
            SafetySupervisor(land_custom_mode=bad_mode)  # type: ignore[arg-type]

    sup_default = SafetySupervisor()
    assert sup_default.escalation_attempts == 0
    assert sup_default.escalation_confirmed is False
    assert sup_default.escalation_exhausted is False
    assert sup_default.escalation_last_ack_result is None

    sup_ok = SafetySupervisor(
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=20,
        rtl_custom_mode=6,
        land_custom_mode=9,
    )
    assert sup_ok.escalation_retry_interval_s == 0.5
    assert sup_ok.escalation_max_attempts == 20
    assert sup_ok.rtl_custom_mode == 6
    assert sup_ok.land_custom_mode == 9


def test_escalation_retries_until_accepted_ack_with_incrementing_confirmation() -> None:
    bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs = _make_bridge_harness(10.0)
    sup = SafetySupervisor(
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=4,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        rtl_custom_mode=6,
    )
    push_fresh(custom_mode=4)
    s0 = sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert s0.command == Command(0.0, 0.0, 0.0)
    assert sup.escalation_attempts == 1
    assert sup.escalation_confirmed is False
    assert sup.escalation_exhausted is False
    assert sent_cmd_longs() == [(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0)]

    # Before retry interval expires -> zero extra commands.
    clk.t = 10.2
    push_fresh(custom_mode=4)
    s_wait = sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert s_wait.command == Command(0.0, 0.0, 0.0)
    assert sup.escalation_attempts == 1

    # Attempt 1 (confirmation=1) at t=10.5.
    clk.t = 10.5
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 2
    assert sent_cmd_longs() == [(20, 0), (20, 1)]

    # Attempt 2 (confirmation=2) at t=11.0.
    clk.t = 11.0
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 3
    assert sent_cmd_longs() == [(20, 0), (20, 1), (20, 2)]

    # Accepted ACK arrives at t=11.1 -> confirmed, zero further sends.
    clk.t = 11.1
    push_fresh(custom_mode=4)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    s_acc = sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert s_acc.command == Command(0.0, 0.0, 0.0)
    assert sup.escalation_attempts == 3
    assert sup.escalation_confirmed is True
    assert sup.escalation_exhausted is False
    assert sup.escalation_last_ack_result == bridge.MAV_RESULT_ACCEPTED

    clk.t = 12.5
    push_fresh(custom_mode=6)
    s_post = sup.step_adapter(ad, Command(0.2, 0.8, 0.1), mode=Mode.RETURN_HOME_REQUESTED)
    assert s_post.command == Command(0.0, 0.0, 0.0)
    assert sent_cmd_longs() == [(20, 0), (20, 1), (20, 2)]

    # All transmitted velocity commands (ID 84) were strictly zero.
    for raw in tr.sent:
        fr = bridge.decode_frame(raw)
        if fr.msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED:
            assert (fr.fields["vx"], fr.fields["vy"], fr.fields["vz"], fr.fields["yaw_rate"]) == (
                0.0,
                0.0,
                0.0,
                0.0,
            )

    # reset_escalation() resets all diagnostic properties cleanly.
    sup.reset_escalation(confirmed_disarmed=True)
    assert sup.escalation_attempts == 0
    assert sup.escalation_confirmed is False
    assert sup.escalation_exhausted is False
    assert sup.escalation_last_ack_result is None

    # Zero-arg custom fake adapter (without confirmation kwarg) remains compatible in retry mode.
    class _ZeroArgFake(FakeAutopilot):
        def __init__(self) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self.rtl_calls = 0

        def request_return_to_launch(self) -> None:
            self.rtl_calls += 1

    fake = _ZeroArgFake()
    sup_fake = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=3,
    )
    sup_fake.step_adapter(fake, Command(0.0, 0.5, 0.0), now=1.0, mode=Mode.RETURN_HOME_REQUESTED)
    sup_fake.step_adapter(fake, Command(0.0, 0.5, 0.0), now=1.6, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.rtl_calls == 2
    assert sup_fake.escalation_attempts == 2


def test_escalation_confirms_via_autopilot_mode_when_ack_dropped() -> None:
    # Part A: RTL mode confirmation when COMMAND_ACK is never delivered.
    bridge, clk, tr, ad, _, push_fresh, sent_cmd_longs = _make_bridge_harness(10.0)
    sup_rtl = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        rtl_custom_mode=6,
    )
    push_fresh(custom_mode=4)
    sup_rtl.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup_rtl.escalation_attempts == 1
    assert sup_rtl.escalation_confirmed is False

    clk.t = 10.2
    push_fresh(custom_mode=6)
    sup_rtl.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup_rtl.escalation_confirmed is True
    assert sup_rtl.escalation_attempts == 1
    assert sup_rtl.escalation_last_ack_result is None

    clk.t = 12.0
    push_fresh(custom_mode=6)
    sup_rtl.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sent_cmd_longs() == [(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0)]

    # Part B: LAND mode confirmation when COMMAND_ACK(21) is dropped.
    bridge2, clk2, _, ad2, _, push_fresh2, sent_cmd_longs2 = _make_bridge_harness(20.0)
    sup_land = SafetySupervisor(
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        land_custom_mode=9,
    )
    push_fresh2(custom_mode=4, gps_fix=1)
    sup_land.step_adapter(ad2, Command(0.0, 0.5, 0.0))
    assert sup_land.escalation_attempts == 1
    assert sup_land.escalation_confirmed is False
    assert sent_cmd_longs2() == [(bridge2.MAV_CMD_NAV_LAND, 0)]

    clk2.t = 20.2
    push_fresh2(custom_mode=9, gps_fix=1)
    sup_land.step_adapter(ad2, Command(0.0, 0.5, 0.0))
    assert sup_land.escalation_confirmed is True
    assert sup_land.escalation_attempts == 1

    clk2.t = 22.0
    push_fresh2(custom_mode=9, gps_fix=1)
    sup_land.step_adapter(ad2, Command(0.0, 0.5, 0.0))
    assert sent_cmd_longs2() == [(bridge2.MAV_CMD_NAV_LAND, 0)]


def test_escalation_in_progress_ack_defers_and_exhaustion_bounds_attempts() -> None:
    bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs = _make_bridge_harness(10.0)
    sup = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=3,
    )
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 1

    # IN_PROGRESS ACK at t=10.2 records result=5 without false confirmation and defers t=10.5 retry.
    clk.t = 10.2
    push_fresh(custom_mode=4)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_IN_PROGRESS,
            progress=40,
            target_system=1,
            target_component=190,
        )
    )
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_last_ack_result == bridge.MAV_RESULT_IN_PROGRESS
    assert sup.escalation_confirmed is False
    assert sup.escalation_attempts == 1

    clk.t = 10.5
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 1

    # Once IN_PROGRESS ages >= retry_interval_s (10.7 - 10.2 == 0.5), retry proceeds.
    clk.t = 10.7
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 2
    assert sent_cmd_longs() == [(20, 0), (20, 1)]

    # Local transport OSError does NOT burn an attempt.
    clk.t = 11.2
    push_fresh(custom_mode=4)
    tr.fail_next_cmd_long = True
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert ad.transport_error_count == 1
    assert sup.escalation_attempts == 2
    assert sup.escalation_exhausted is False

    # Next tick succeeds and reaches max_attempts=3 -> exhausted.
    clk.t = 11.3
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 3
    assert sup.escalation_exhausted is True
    assert sent_cmd_longs() == [(20, 0), (20, 1), (20, 2)]

    # Further ticks never exceed escalation_max_attempts.
    for t in (12.0, 13.0, 14.0):
        clk.t = t
        push_fresh(custom_mode=4)
        sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 3
    assert sup.escalation_exhausted is True
    assert len(sent_cmd_longs()) == 3

    # Late ACCEPTED ACK after exhaustion still marks confirmed and clears exhausted.
    clk.t = 14.1
    push_fresh(custom_mode=4)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_confirmed is True
    assert sup.escalation_exhausted is False


def test_manual_kill_aborts_pending_escalation_retries() -> None:
    bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs = _make_bridge_harness(
        10.0, kill_channel=7
    )
    sup = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
    )
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 1
    assert sent_cmd_longs() == [(20, 0)]

    # Latch RC manual kill before attempt 1's retry timer expires.
    clk.t = 10.2
    push_fresh(custom_mode=4)
    channels = [1000] * 18
    channels[6] = 1900
    tr.inbox.append(
        bridge.encode_rc_channels(seq=next_seq(), time_boot_ms=10200, channels=channels)
    )
    s_kill = sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s_kill.kill_latched is True
    assert s_kill.reasons == ("manual_kill_latched",)
    assert s_kill.command == Command(0.0, 0.0, 0.0)

    # Advance well past retry interval -> ZERO additional COMMAND_LONG frames transmitted.
    for t in (10.6, 11.2, 12.0):
        clk.t = t
        push_fresh(custom_mode=4)
        s_after = sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
        assert s_after.kill_latched is True
        assert s_after.command == Command(0.0, 0.0, 0.0)
    assert sup.escalation_attempts == 1
    assert sent_cmd_longs() == [(20, 0)]


def test_stale_ack_does_not_confirm_new_escalation() -> None:
    bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs = _make_bridge_harness(5.0)
    sup = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
    )
    # First escalation cycle accepted at t=5.1.
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    clk.t = 5.1
    push_fresh(custom_mode=4)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_confirmed is True

    # Reset escalation; stale t=5.1 ACK remains cached in adapter.last_command_ack(command=20).
    sup.reset_escalation(confirmed_disarmed=True)
    assert ad.last_command_ack(command=20).updated_s == 5.1

    clk.t = 20.0
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 1
    assert sup.escalation_confirmed is False

    # Stale ACK must NOT falsely confirm; retry fires at t=20.5.
    clk.t = 20.5
    push_fresh(custom_mode=4)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 2
    assert sup.escalation_confirmed is False
    assert sent_cmd_longs() == [(20, 0), (20, 0), (20, 1)]

    # Fresh ACK at t=20.6 confirms the new escalation cleanly.
    clk.t = 20.6
    push_fresh(custom_mode=4)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_confirmed is True
    assert sup.escalation_attempts == 2

    # Also verify against a fake adapter exposing ONLY last_command_ack (no pending_command).
    class _AckOnlyFake(FakeAutopilot):
        def __init__(self) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self.calls: list[int] = []
            self.ack = bridge.CommandAck(20, 0, 0, 0, 1, 190, updated_s=5.1)

        def last_command_ack(self, *, command: int | None = None):
            return self.ack if (command is None or command == 20) else None

        def request_return_to_launch(self, confirmation: int = 0) -> None:
            self.calls.append(confirmation)

    fake_ack = _AckOnlyFake()
    sup2 = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=4,
    )
    sup2.step_adapter(fake_ack, Command(0.0, 0.5, 0.0), now=20.0, mode=Mode.RETURN_HOME_REQUESTED)
    sup2.step_adapter(fake_ack, Command(0.0, 0.5, 0.0), now=20.5, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_ack.calls == [0, 1]
    assert sup2.escalation_confirmed is False
    fake_ack.ack = bridge.CommandAck(20, 0, 0, 0, 1, 190, updated_s=20.6)
    sup2.step_adapter(fake_ack, Command(0.0, 0.5, 0.0), now=20.6, mode=Mode.RETURN_HOME_REQUESTED)
    assert sup2.escalation_confirmed is True


def test_gps_loss_preempts_in_flight_rtl_retries_with_land() -> None:
    bridge, clk, tr, ad, next_seq, push_fresh, sent_cmd_longs = _make_bridge_harness(10.0)
    sup = SafetySupervisor(
        escalate_return_home=True,
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        rtl_custom_mode=6,
        land_custom_mode=9,
    )
    # Start RTL retries while GPS has 3D fix.
    push_fresh(custom_mode=4, gps_fix=3)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    clk.t = 10.5
    push_fresh(custom_mode=4, gps_fix=3)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_attempts == 2
    assert sent_cmd_longs() == [(20, 0), (20, 1)]

    # GPS loss mid-RTL retry cleanly switches to LAND starting at confirmation=0.
    clk.t = 10.7
    push_fresh(custom_mode=4, gps_fix=1)
    s_gps = sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s_gps.command == Command(0.0, 0.0, 0.0)
    assert sup.land_requested is True
    assert sup.escalation_attempts == 1
    assert sup.escalation_confirmed is False
    assert sent_cmd_longs() == [(20, 0), (20, 1), (21, 0)]

    # LAND ACK confirms cleanly and stops all further retries.
    clk.t = 10.8
    push_fresh(custom_mode=9, gps_fix=1)
    tr.inbox.append(
        bridge.encode_command_ack(
            seq=next_seq(),
            command=bridge.MAV_CMD_NAV_LAND,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_confirmed is True
    assert sup.escalation_attempts == 1

    clk.t = 12.0
    push_fresh(custom_mode=9, gps_fix=1)
    sup.step_adapter(ad, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sent_cmd_longs() == [(20, 0), (20, 1), (21, 0)]


def test_step_adapter_forwards_explicit_now_to_kill_checks() -> None:
    _, clk, _, ad, _, push_fresh, _ = _make_bridge_harness(100.0)
    sup = SafetySupervisor()
    push_fresh(custom_mode=4)
    # Explicit now=100.5 is fresh (clock remains 100.0).
    s_ok = sup.step_adapter(ad, Command(0.0, 0.5, 0.0), now=100.5)
    assert s_ok.kill_latched is False
    assert s_ok.command.forward == pytest.approx(0.5)

    # Explicit now=105.0 exceeds stale_after_s=2.0 even though adapter clock is still 100.0.
    s_stale = sup.step_adapter(ad, Command(0.0, 0.5, 0.0), now=105.0)
    assert s_stale.kill_latched is True
    assert s_stale.reasons == ("telemetry_stale",)
    assert s_stale.command == Command(0.0, 0.0, 0.0)

    # Zero-arg custom fake adapter stays compatible with explicit now=.
    class _ZeroArgKillFake(FakeAutopilot):
        def poll(self) -> None:
            pass

        def kill_reason(self) -> str | None:
            return None

        def manual_kill_active(self) -> bool:
            return False

    sup_fake = SafetySupervisor()
    s_fake = sup_fake.step_adapter(
        _ZeroArgKillFake(Pose(0.0, 0.0, 0.0), 5.0), Command(0.0, 0.4, 0.0), now=105.0
    )
    assert s_fake.kill_latched is False
    assert s_fake.command.forward == pytest.approx(0.4)


def test_step_adapter_rejects_invalid_explicit_now_and_huge_int_overflow() -> None:
    sup = SafetySupervisor()
    fake = FakeAutopilot(Pose(0.0, 0.0, 0.0), 5.0)
    for bad_now in (True, False, "10.0", 10**400):
        with pytest.raises(ValueError, match="now must be finite"):
            sup.step_adapter(fake, Command(0.0, 0.2, 0.0), now=bad_now)  # type: ignore[arg-type]

    # Non-finite float now= preserves the pre-existing baseline no-poison contract without raising.
    res_nan = sup.step_adapter(fake, Command(0.0, 0.2, 0.0), now=float("nan"))
    assert res_nan.kill_latched is False
    assert sup._last_step_s is None

    with pytest.raises(ValueError, match="escalation_retry_interval_s must be finite"):
        SafetySupervisor(
            escalation_retry_interval_s=10**400,  # type: ignore[arg-type]
            escalation_max_attempts=2,
        )

    # Faulty adapter.now() returning 10**400 silently falls back without raising OverflowError.
    class _OverflowClockFake(FakeAutopilot):
        def now(self) -> int:
            return 10**400

    res = sup.step_adapter(_OverflowClockFake(Pose(0.0, 0.0, 0.0), 5.0), Command(0.0, 0.3, 0.0))
    assert res.kill_latched is False
    assert res.command.forward == pytest.approx(0.3)


def test_escalation_dt_driven_retries_on_clockless_adapter() -> None:
    from follow_me.sitl_bridge import CommandAck, MAV_CMD_NAV_RETURN_TO_LAUNCH, MAV_RESULT_ACCEPTED

    class _ClocklessRetryFake(FakeAutopilot):
        def __init__(self, initial_ack: CommandAck | None = None) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self.confirmations: list[int] = []
            self.ack: CommandAck | None = initial_ack

        def request_return_to_launch(self, *, confirmation: int = 0) -> None:
            self.confirmations.append(confirmation)

        def last_command_ack(self, command: int | None = None) -> CommandAck | None:
            if command is None or (self.ack is not None and self.ack.command == command):
                return self.ack
            return None

    # Pre-existing stale ACK cached before attempt 0 must NEVER falsely confirm a clockless cycle!
    stale_ack = CommandAck(
        command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
        result=MAV_RESULT_ACCEPTED,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        updated_s=5.0,
    )
    fake = _ClocklessRetryFake(initial_ack=stale_ack)
    sup = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=3,
    )
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0]
    assert sup.escalation_attempts == 1
    assert sup.escalation_confirmed is False

    # Tick 1: elapsed 0.25 < 0.5 -> still 1 attempt, stale ACK still rejected!
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0]
    assert sup.escalation_confirmed is False

    # Tick 2: elapsed 0.50 >= 0.5 -> retries cleanly at confirmation=1!
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0, 1]
    assert sup.escalation_attempts == 2
    assert sup.escalation_confirmed is False

    # Tick 3 & 4: elapsed 0.25 -> 0.50 -> retries cleanly at confirmation=2!
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0, 1]
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0, 1, 2]
    assert sup.escalation_attempts == 3
    assert sup.escalation_exhausted is True

    # Further dt ticks do not exceed max_attempts=3.
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.5, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake.confirmations == [0, 1, 2]

    # A fresh ACK (newer timestamp) DOES confirm cleanly.
    fake.ack = CommandAck(
        command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
        result=MAV_RESULT_ACCEPTED,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        updated_s=12.0,
    )
    sup.step_adapter(fake, Command(0.0, 0.5, 0.0), dt=0.25, mode=Mode.RETURN_HOME_REQUESTED)
    assert sup.escalation_confirmed is True
    assert sup.escalation_exhausted is False


def test_escalation_nan_clock_glitch_on_attempt_zero_no_stale_bypass_no_deadlock() -> None:
    from follow_me.sitl_bridge import CommandAck, MAV_CMD_NAV_RETURN_TO_LAUNCH, MAV_RESULT_ACCEPTED

    class _GlitchClockFake(FakeAutopilot):
        def __init__(self, times: list[float], initial_ack: CommandAck | None = None) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self._times = list(times)
            self.confirmations: list[int] = []
            self.ack: CommandAck | None = initial_ack

        def now(self) -> float:
            return self._times.pop(0)

        def request_return_to_launch(self, *, confirmation: int = 0) -> None:
            self.confirmations.append(confirmation)

        def last_command_ack(self, command: int | None = None) -> CommandAck | None:
            if command is None or (self.ack is not None and self.ack.command == command):
                return self.ack
            return None

    # Case A: NaN clock glitch on attempt 0 WITH pre-existing stale ACK -> MUST NOT false-confirm AND MUST NOT deadlock.
    stale_ack = CommandAck(
        command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
        result=MAV_RESULT_ACCEPTED,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        updated_s=5.0,
    )
    fake_a = _GlitchClockFake([float("nan"), 20.1, 20.3, 20.6, 20.7], initial_ack=stale_ack)
    sup_a = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=4,
    )
    sup_a.step_adapter(fake_a, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_a.confirmations == [0]
    assert sup_a.escalation_confirmed is False

    # t=20.1: stale t=5.0 ACK rejected, retry timer anchored at 20.1.
    sup_a.step_adapter(fake_a, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_a.confirmations == [0]
    assert sup_a.escalation_confirmed is False

    # t=20.3: < 0.5s since 20.1 anchor -> waits.
    sup_a.step_adapter(fake_a, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_a.confirmations == [0]

    # t=20.6: >= 0.5s since 20.1 anchor -> retries at confirmation=1 (no deadlock!).
    sup_a.step_adapter(fake_a, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_a.confirmations == [0, 1]
    assert sup_a.escalation_attempts == 2
    assert sup_a.escalation_confirmed is False

    # t=20.7: fresh ACK confirms cleanly!
    fake_a.ack = CommandAck(
        command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
        result=MAV_RESULT_ACCEPTED,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        updated_s=20.7,
    )
    sup_a.step_adapter(fake_a, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup_a.escalation_confirmed is True
    assert fake_a.confirmations == [0, 1]

    # Case B: NaN clock glitch on attempt 0 WITHOUT any stale ACK -> MUST NOT deadlock.
    fake_b = _GlitchClockFake([float("nan"), 30.1, 30.6], initial_ack=None)
    sup_b = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=4,
    )
    sup_b.step_adapter(fake_b, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_b.confirmations == [0]
    sup_b.step_adapter(fake_b, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_b.confirmations == [0]
    sup_b.step_adapter(fake_b, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_b.confirmations == [0, 1]
    assert sup_b.escalation_attempts == 2


    # Case C: Explicit now=float("nan") on attempt 0 with stale ACK also blocks stale bypass and avoids deadlock.
    fake_c = _GlitchClockFake([99.0], initial_ack=stale_ack)
    sup_c = SafetySupervisor(
        escalate_return_home=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=4,
    )
    sup_c.step_adapter(fake_c, Command(0.0, 0.5, 0.0), now=float("nan"), mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_c.confirmations == [0]
    assert sup_c._last_step_s is None
    assert sup_c.escalation_confirmed is False
    sup_c.step_adapter(fake_c, Command(0.0, 0.5, 0.0), now=40.1, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_c.confirmations == [0]
    assert sup_c.escalation_confirmed is False
    sup_c.step_adapter(fake_c, Command(0.0, 0.5, 0.0), now=40.6, mode=Mode.RETURN_HOME_REQUESTED)
    assert fake_c.confirmations == [0, 1]
    assert sup_c.escalation_attempts == 2


def test_step_adapter_forwards_now_to_send_and_handles_fresh_signatures() -> None:
    from follow_me.sitl_bridge import AutopilotState

    # 1. Explicit now= is forwarded to adapter.send(cmd, now=current) even if adapter._clock() is NaN!
    bridge, clk, _, ad, _, push_fresh, _ = _make_bridge_harness(100.0)
    push_fresh(custom_mode=4)
    ad.poll(now=100.0)
    clk.t = float("nan")
    sup = SafetySupervisor()
    res = sup.step_adapter(ad, Command(0.0, 0.4, 0.0), now=100.5)
    assert res.kill_latched is False
    assert res.command.forward == pytest.approx(0.4)

    # 2. Custom adapters with 0-arg, kw-only (*, now=None), and positional-only (t, /) autopilot_state_fresh all work!
    class _ZeroArgFreshFake(FakeAutopilot):
        def __init__(self, cm: int) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self.cm = cm
            self.updated_s = 10.0
            self.rtl_calls = 0

        def autopilot_state(self) -> AutopilotState:
            return AutopilotState(
                armed=True, custom_mode=self.cm, system_status=4, base_mode=0x80, updated_s=self.updated_s
            )

        def autopilot_state_fresh(self) -> bool:
            return True

        def request_return_to_launch(self) -> None:
            self.rtl_calls += 1

    class _KwOnlyFreshFake(_ZeroArgFreshFake):
        def __init__(self, cm: int) -> None:
            super().__init__(cm)
            self.seen_now: list[float | None] = []

        def autopilot_state_fresh(self, *, now: float | None = None) -> bool:
            self.seen_now.append(now)
            return True

    class _PosOnlyFreshFake(_ZeroArgFreshFake):
        def __init__(self, cm: int) -> None:
            super().__init__(cm)
            self.seen_t: list[float | None] = []

        def autopilot_state_fresh(self, t: float | None = None, /) -> bool:
            self.seen_t.append(t)
            return True

    for fake_cls in (_ZeroArgFreshFake, _KwOnlyFreshFake, _PosOnlyFreshFake):
        fake = fake_cls(4)
        sup_f = SafetySupervisor(
            escalate_return_home=True,
            suppress_non_guided=True,
            guided_custom_mode=4,
            escalation_retry_interval_s=0.5,
            escalation_max_attempts=3,
            rtl_custom_mode=6,
        )
        s0 = sup_f.step_adapter(fake, Command(0.0, 0.5, 0.0), now=10.0, mode=Mode.TRACKING)
        assert s0.command.forward == pytest.approx(0.5)
        sup_f.step_adapter(fake, Command(0.0, 0.5, 0.0), now=10.2, mode=Mode.RETURN_HOME_REQUESTED)
        assert fake.rtl_calls == 1
        fake.cm = 6
        fake.updated_s = 10.3
        sup_f.step_adapter(fake, Command(0.0, 0.5, 0.0), now=10.3, mode=Mode.RETURN_HOME_REQUESTED)
        assert sup_f.escalation_confirmed is True
        if isinstance(fake, _KwOnlyFreshFake):
            assert 10.3 in fake.seen_now
        if isinstance(fake, _PosOnlyFreshFake):
            assert 10.3 in fake.seen_t


def test_escalation_mode_confirmation_rejects_bool_custom_mode() -> None:
    from follow_me.sitl_bridge import AutopilotState

    class _BoolModeFake(FakeAutopilot):
        def __init__(self, mode_val: object) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), 5.0)
            self.mode_val = mode_val
            self.rtl_calls = 0

        def autopilot_state(self) -> AutopilotState:
            return AutopilotState(
                armed=True,
                custom_mode=self.mode_val,  # type: ignore[arg-type]
                system_status=4,
                base_mode=0x80,
                updated_s=10.5,
            )

        def autopilot_state_fresh(self, now: float | None = None) -> bool:
            return True

        def request_return_to_launch(self, *, confirmation: int = 0) -> None:
            self.rtl_calls += 1

    for bool_val, target in ((False, 0), (True, 1)):
        fake = _BoolModeFake(bool_val)
        sup = SafetySupervisor(
            escalate_return_home=True,
            escalation_retry_interval_s=0.5,
            escalation_max_attempts=3,
            rtl_custom_mode=target,
        )
        sup.step_adapter(fake, Command(0.0, 0.5, 0.0), now=10.0, mode=Mode.RETURN_HOME_REQUESTED)
        sup.step_adapter(fake, Command(0.0, 0.5, 0.0), now=10.2, mode=Mode.RETURN_HOME_REQUESTED)
        assert sup.escalation_confirmed is False
        assert fake.rtl_calls == 1


def test_wave10_constructor_validation_rejects_bad_health_gate_args() -> None:
    for bad_bool in (1, 0, "true", None):
        with pytest.raises(ValueError, match="require_ekf_healthy"):
            SafetySupervisor(require_ekf_healthy=bad_bool)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="escalate_on_ekf_unhealthy"):
            SafetySupervisor(require_ekf_healthy=True, escalate_on_ekf_unhealthy=bad_bool)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="require_battery_ok"):
            SafetySupervisor(require_battery_ok=bad_bool)  # type: ignore[arg-type]

    for bad_pos in (True, False, 0.0, -0.5, float("nan"), float("inf"), float("-inf"), 10**400, "1.0"):
        with pytest.raises(ValueError, match="max_ekf_variance"):
            SafetySupervisor(max_ekf_variance=bad_pos)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="max_vibration_mps2"):
            SafetySupervisor(max_vibration_mps2=bad_pos)  # type: ignore[arg-type]

    for bad_pct in (True, False, -1, 101, 25.0, "25", 10**400):
        with pytest.raises(ValueError, match="min_battery_remaining_pct"):
            SafetySupervisor(min_battery_remaining_pct=bad_pct)  # type: ignore[arg-type]

    # escalate_on_ekf_unhealthy=True requires require_ekf_healthy=True or max_ekf_variance.
    with pytest.raises(ValueError, match="escalate_on_ekf_unhealthy"):
        SafetySupervisor(escalate_on_ekf_unhealthy=True)

    # Valid combinations construct cleanly.
    sup1 = SafetySupervisor(require_ekf_healthy=True, escalate_on_ekf_unhealthy=True)
    assert sup1.require_ekf_healthy is True and sup1.escalate_on_ekf_unhealthy is True
    sup2 = SafetySupervisor(max_ekf_variance=0.8, escalate_on_ekf_unhealthy=True)
    assert sup2.max_ekf_variance == pytest.approx(0.8) and sup2.escalate_on_ekf_unhealthy is True
    sup3 = SafetySupervisor(min_battery_remaining_pct=0, max_vibration_mps2=30.0)
    assert sup3.min_battery_remaining_pct == 0
    sup4 = SafetySupervisor(min_battery_remaining_pct=100, require_battery_ok=True)
    assert sup4.min_battery_remaining_pct == 100 and sup4.require_battery_ok is True


def test_wave10_ekf_gate_clamps_and_escalates_land_below_manual_kill() -> None:
    bridge, clk, transport, adapter, next_seq, push_fresh, sent_cmds = _make_bridge_harness(100.0)
    healthy_flags = (
        bridge.EKF_ATTITUDE
        | bridge.EKF_VELOCITY_HORIZ
        | bridge.EKF_VELOCITY_VERT
        | bridge.EKF_POS_HORIZ_REL
        | bridge.EKF_POS_HORIZ_ABS
        | bridge.EKF_POS_VERT_ABS
    )

    # 1. Clamp-only mode: missing EKF fails closed, healthy EKF passes, each fault flag / variance spike clamps.
    sup = SafetySupervisor(require_ekf_healthy=True, max_ekf_variance=0.8)
    push_fresh(custom_mode=4)
    res_missing = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert res_missing.clamped is True
    assert res_missing.command == Command(0.0, 0.0, 0.0)
    assert "ekf_telemetry_stale" in res_missing.reasons

    transport.inbox.append(
        bridge.encode_ekf_status_report(
            seq=next_seq(), flags=healthy_flags, pos_horiz_variance=0.25, velocity_variance=0.15
        )
    )
    res_ok = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert res_ok.clamped is False
    assert res_ok.command == Command(0.1, 0.5, 0.0)

    # Fault flags (const_pos_mode, uninitialized, gps_glitching, missing pos_horiz_abs) clamp to zero.
    for bad_flags in (
        healthy_flags | bridge.EKF_CONST_POS_MODE,
        healthy_flags | bridge.EKF_UNINITIALIZED,
        healthy_flags | bridge.EKF_GPS_GLITCHING,
        bridge.EKF_ATTITUDE | bridge.EKF_VELOCITY_HORIZ,
    ):
        clk.t += 0.1
        push_fresh(custom_mode=4)
        transport.inbox.append(
            bridge.encode_ekf_status_report(seq=next_seq(), flags=bad_flags, pos_horiz_variance=0.1)
        )
        res_bad = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
        assert res_bad.clamped is True
        assert res_bad.command == Command(0.0, 0.0, 0.0)
        assert "ekf_unhealthy" in res_bad.reasons

    # High variance clamps to zero even when flags look healthy.
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_ekf_status_report(seq=next_seq(), flags=healthy_flags, compass_variance=0.85)
    )
    res_var = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert res_var.clamped is True
    assert res_var.command == Command(0.0, 0.0, 0.0)
    assert "ekf_variance_exceeded" in res_var.reasons

    # Stale EKF fails closed after stale_after_s (2.0s) even while HB/pos/alt remain fresh.
    clk.t += 2.5
    push_fresh(custom_mode=4)
    res_stale = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert res_stale.clamped is True
    assert res_stale.command == Command(0.0, 0.0, 0.0)
    assert "ekf_telemetry_stale" in res_stale.reasons

    # 2. Escalation mode: EKF unhealthy latches LAND, outranks mission RTL, retries with confirmation,
    #    and is strictly outranked by manual_kill.
    bridge2, clk2, transport2, adapter2, next_seq2, push_fresh2, sent_cmds2 = _make_bridge_harness(200.0)
    sup_esc = SafetySupervisor(
        escalate_return_home=True,
        require_ekf_healthy=True,
        max_ekf_variance=0.8,
        escalate_on_ekf_unhealthy=True,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=3,
        rtl_custom_mode=6,
        land_custom_mode=9,
    )
    push_fresh2(custom_mode=4)
    transport2.inbox.append(
        bridge2.encode_ekf_status_report(seq=next_seq2(), flags=healthy_flags, pos_horiz_variance=0.1)
    )
    # Trigger mission RTL first.
    res_rtl = sup_esc.step_adapter(
        adapter2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED
    )
    assert res_rtl.clamped is True
    assert "mission_rtl_requested" in res_rtl.reasons
    assert sup_esc.rtl_requested is True
    assert sup_esc.land_requested is False
    assert sent_cmds2() == [(bridge2.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0)]

    # Now EKF degrades -> LAND latches and outranks RTL (dispatches NAV_LAND with confirmation=0, then retries at 0.5s).
    clk2.t += 0.2
    push_fresh2(custom_mode=6)
    transport2.inbox.append(
        bridge2.encode_ekf_status_report(
            seq=next_seq2(), flags=healthy_flags | bridge2.EKF_GPS_GLITCHING, pos_horiz_variance=0.95
        )
    )
    res_land = sup_esc.step_adapter(adapter2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert res_land.clamped is True
    assert sup_esc.land_requested is True
    assert "ekf_unhealthy_land_requested" in res_land.reasons
    assert sent_cmds2() == [
        (bridge2.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0),
        (bridge2.MAV_CMD_NAV_LAND, 0),
    ]

    clk2.t += 0.6
    push_fresh2(custom_mode=6)
    sup_esc.step_adapter(adapter2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sent_cmds2() == [
        (bridge2.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0),
        (bridge2.MAV_CMD_NAV_LAND, 0),
        (bridge2.MAV_CMD_NAV_LAND, 1),
    ]
    assert sup_esc.escalation_attempts == 2

    # Mode confirmation (LAND=9) stops retries cleanly.
    clk2.t += 0.2
    push_fresh2(custom_mode=9)
    sup_esc.step_adapter(adapter2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert sup_esc.escalation_confirmed is True
    clk2.t += 1.0
    push_fresh2(custom_mode=9)
    sup_esc.step_adapter(adapter2, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert len(sent_cmds2()) == 3

    # reset_escalation clears EKF LAND latch cleanly after disarm confirmation.
    sup_esc.reset_escalation(confirmed_disarmed=True)
    assert sup_esc.land_requested is False
    assert sup_esc.rtl_requested is False
    assert sup_esc.escalation_attempts == 0
    assert sup_esc.escalation_confirmed is False

    # Manual kill ALWAYS outranks EKF LAND escalation (no NAV_LAND sent when kill triggers first).
    bridge3, clk3, transport3, adapter3, next_seq3, push_fresh3, sent_cmds3 = _make_bridge_harness(
        300.0, kill_channel=6
    )
    sup_kill = SafetySupervisor(require_ekf_healthy=True, escalate_on_ekf_unhealthy=True)
    push_fresh3(custom_mode=4)
    transport3.inbox.extend(
        [
            bridge3.encode_rc_channels(
                seq=next_seq3(), time_boot_ms=0, channels=[1000, 1000, 1000, 1000, 1000, 2000]
            ),
            bridge3.encode_ekf_status_report(seq=next_seq3(), flags=bridge3.EKF_UNINITIALIZED),
        ]
    )
    res_kill = sup_kill.step_adapter(adapter3, Command(0.2, 0.5, 0.0))
    assert res_kill.kill_latched is True
    assert res_kill.command == Command(0.0, 0.0, 0.0)
    assert "manual_kill_latched" in res_kill.reasons
    assert sup_kill.land_requested is False
    assert sent_cmds3() == []


def test_wave10_battery_status_and_vibration_gates_fail_closed() -> None:
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(100.0)

    # 1. require_battery_ok=True: missing -> fail closed; OK+fault=0 -> passes; all other states or fault!=0 -> clamp.
    sup_batt_ok = SafetySupervisor(require_battery_ok=True)
    push_fresh(custom_mode=4)
    res_missing = sup_batt_ok.step_adapter(adapter, Command(0.1, 0.4, 0.0))
    assert res_missing.clamped is True
    assert "battery_status_stale" in res_missing.reasons

    transport.inbox.append(
        bridge.encode_battery_status(
            seq=next_seq(),
            id=0,
            voltages=(12600,) + (65535,) * 9,
            battery_remaining=80,
            charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
            fault_bitmask=0,
        )
    )
    res_ok = sup_batt_ok.step_adapter(adapter, Command(0.1, 0.4, 0.0))
    assert res_ok.clamped is False
    assert res_ok.command == Command(0.1, 0.4, 0.0)

    for bad_state, bad_fault in (
        (bridge.MAV_BATTERY_CHARGE_STATE_UNDEFINED, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_LOW, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_CRITICAL, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_EMERGENCY, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_FAILED, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_UNHEALTHY, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_CHARGING, 0),
        (bridge.MAV_BATTERY_CHARGE_STATE_OK, 0x02),
    ):
        clk.t += 0.1
        push_fresh(custom_mode=4)
        transport.inbox.append(
            bridge.encode_battery_status(
                seq=next_seq(), id=0, charge_state=bad_state, fault_bitmask=bad_fault
            )
        )
        res_bad = sup_batt_ok.step_adapter(adapter, Command(0.1, 0.4, 0.0))
        assert res_bad.clamped is True
        assert res_bad.command == Command(0.0, 0.0, 0.0)
        assert "battery_status_unhealthy" in res_bad.reasons

    # Stale battery_status fails closed.
    clk.t += 2.5
    push_fresh(custom_mode=4)
    res_stale = sup_batt_ok.step_adapter(adapter, Command(0.1, 0.4, 0.0))
    assert res_stale.clamped is True
    assert "battery_status_stale" in res_stale.reasons

    # 2. min_battery_remaining_pct=25: missing/stale/remaining=-1/24 clamp; 25 passes.
    sup_rem = SafetySupervisor(min_battery_remaining_pct=25)
    assert sup_rem.step_adapter(adapter, Command(0.0, 0.5, 0.0)).clamped is True

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_battery_status(
            seq=next_seq(),
            id=0,
            battery_remaining=-1,
            charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
        )
    )
    res_none = sup_rem.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_none.clamped is True
    assert "battery_remaining_unavailable" in res_none.reasons

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_battery_status(
            seq=next_seq(),
            id=0,
            battery_remaining=24,
            charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
        )
    )
    res_24 = sup_rem.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_24.clamped is True
    assert "battery_remaining_low" in res_24.reasons

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_battery_status(
            seq=next_seq(),
            id=0,
            battery_remaining=25,
            charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
        )
    )
    res_25 = sup_rem.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_25.clamped is False
    assert res_25.command == Command(0.0, 0.5, 0.0)

    # 3. max_vibration_mps2=30.0: missing/stale/30.1 clamp; 29.9 passes.
    sup_vib = SafetySupervisor(max_vibration_mps2=30.0)
    res_vib_missing = sup_vib.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_vib_missing.clamped is True
    assert "vibration_telemetry_stale" in res_vib_missing.reasons

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_vibration(seq=next_seq(), vibration_x=10.0, vibration_y=29.9, vibration_z=15.0)
    )
    res_vib_ok = sup_vib.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_vib_ok.clamped is False
    assert res_vib_ok.command == Command(0.0, 0.5, 0.0)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_vibration(seq=next_seq(), vibration_x=10.0, vibration_y=30.1, vibration_z=15.0)
    )
    res_vib_high = sup_vib.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_vib_high.clamped is True
    assert "excessive_vibration" in res_vib_high.reasons

    clk.t += 2.5
    push_fresh(custom_mode=4)
    res_vib_stale = sup_vib.step_adapter(adapter, Command(0.0, 0.5, 0.0))
    assert res_vib_stale.clamped is True
    assert "vibration_telemetry_stale" in res_vib_stale.reasons

    # 4. Legacy duck-typed adapter lacking ekf_status / battery_status / vibration:
    #    100% inert when defaults are off, fails closed when gates are enabled.
    legacy = FakeAutopilot(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
    sup_default = SafetySupervisor()
    res_legacy_off = sup_default.step_adapter(legacy, Command(0.1, 0.5, 0.0))
    assert res_legacy_off.clamped is False
    assert res_legacy_off.command == Command(0.1, 0.5, 0.0)

    for sup_on, expected_reason in (
        (SafetySupervisor(require_ekf_healthy=True), "ekf_telemetry_stale"),
        (SafetySupervisor(max_ekf_variance=0.8), "ekf_telemetry_stale"),
        (SafetySupervisor(require_battery_ok=True), "battery_status_stale"),
        (SafetySupervisor(min_battery_remaining_pct=20), "battery_status_stale"),
        (SafetySupervisor(max_vibration_mps2=30.0), "vibration_telemetry_stale"),
    ):
        res_legacy_on = sup_on.step_adapter(legacy, Command(0.1, 0.5, 0.0))
        assert res_legacy_on.clamped is True
        assert res_legacy_on.command == Command(0.0, 0.0, 0.0)
        assert expected_reason in res_legacy_on.reasons


def test_wave10_filter_non_finite_ekf_variance_escalation_vs_clamp() -> None:
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.1, 0.5, 0.0)
    for bad_var in (float("nan"), float("inf"), float("-inf"), 10**400):
        # With escalate_on_ekf_unhealthy=True, non-finite ekf_variance latches LAND (matching step_adapter).
        sup_esc = SafetySupervisor(max_ekf_variance=0.8, escalate_on_ekf_unhealthy=True)
        res_esc = sup_esc.filter(cmd, pose, 5.0, False, ekf_variance=bad_var)
        assert res_esc.clamped is True
        assert res_esc.command == Command(0.0, 0.0, 0.0)
        assert sup_esc.land_requested is True
        assert "ekf_unhealthy_land_requested" in res_esc.reasons

        # With escalate_on_ekf_unhealthy=False, non-finite ekf_variance still returns ("non_finite_input",).
        sup_clamp = SafetySupervisor(max_ekf_variance=0.8, escalate_on_ekf_unhealthy=False)
        res_clamp = sup_clamp.filter(cmd, pose, 5.0, False, ekf_variance=bad_var)
        assert res_clamp.clamped is True
        assert res_clamp.command == Command(0.0, 0.0, 0.0)
        assert sup_clamp.land_requested is False
        assert res_clamp.reasons == ("non_finite_input",)


def test_wave10_custom_adapter_health_fresh_signature_safety() -> None:
    class _HealthyEkf:
        is_healthy = True
        max_variance = 0.1

    class _HealthyBatt:
        is_healthy = True
        battery_remaining_pct = 80

    class _LowVib:
        max_vibration_mps2 = 2.0

    class _CustomHealthAdapter(FakeAutopilot):
        def __init__(self) -> None:
            super().__init__(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
            self.ekf_max_age_seen: list[float] = []
            self.batt_id_seen: list[int] = []
            self.vib_max_age_seen: list[float] = []

        def now(self) -> float:
            return 500.0

        def ekf_status(self) -> object:
            return _HealthyEkf()

        def ekf_status_fresh(self, max_age_s: float = 2.0) -> bool:
            self.ekf_max_age_seen.append(max_age_s)
            return True

        def battery_status(self, battery_id: int = 0) -> object:
            assert battery_id == 0
            return _HealthyBatt()

        def battery_status_fresh(self, battery_id: int) -> bool:
            self.batt_id_seen.append(battery_id)
            return battery_id == 0

        def vibration(self) -> object:
            return _LowVib()

        def vibration_fresh(self, max_age_s: float = 2.0) -> bool:
            self.vib_max_age_seen.append(max_age_s)
            return True

    custom = _CustomHealthAdapter()
    sup = SafetySupervisor(
        require_ekf_healthy=True,
        max_ekf_variance=0.8,
        require_battery_ok=True,
        min_battery_remaining_pct=50,
        max_vibration_mps2=20.0,
    )
    res = sup.step_adapter(custom, Command(0.1, 0.4, 0.0), now=500.0)
    assert res.clamped is False
    assert res.command == Command(0.1, 0.4, 0.0)
    assert custom.ekf_max_age_seen == [2.0]
    assert custom.batt_id_seen == [0]
    assert custom.vib_max_age_seen == [2.0]

    # Required-arg signature mismatch on freshness helpers fails closed instead of crashing.
    class _IncompatibleFreshAdapter(FakeAutopilot):
        def now(self) -> float:
            return 500.0

        def ekf_status(self) -> object:
            return _HealthyEkf()

        def ekf_status_fresh(self, required_a: int, required_b: int) -> bool:
            return True

        def battery_status(self) -> object:
            return _HealthyBatt()

        def battery_status_fresh(self, required_a: int, required_b: int) -> bool:
            return True

        def vibration(self) -> object:
            return _LowVib()

        def vibration_fresh(self, required_a: int, required_b: int) -> bool:
            return True

    bad_adapter = _IncompatibleFreshAdapter(Pose(0.0, 0.0, 0.0), altitude_m=5.0)
    res_bad = sup.step_adapter(bad_adapter, Command(0.1, 0.4, 0.0), now=500.0)
    assert res_bad.clamped is True
    assert res_bad.command == Command(0.0, 0.0, 0.0)
    assert "ekf_telemetry_stale" in res_bad.reasons
    assert "battery_status_stale" in res_bad.reasons
    assert "vibration_telemetry_stale" in res_bad.reasons


def test_wave13_gnss_and_board_voltage_gate_validation() -> None:
    # Valid bounds accepted.
    sup = SafetySupervisor(
        min_gps_satellites=1,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        record_decisions=True,
        max_decision_log=10,
    )
    assert sup.min_gps_satellites == 1
    assert sup.max_gps_hdop == 2.0
    assert sup.max_gps_h_acc_m == 1.5
    assert sup.min_board_voltage_v == 4.5
    assert sup.record_decisions is True
    assert sup.max_decision_log == 10
    assert SafetySupervisor(min_gps_satellites=254, max_decision_log=1_000_000).min_gps_satellites == 254

    # Invalid min_gps_satellites (0, negative, sentinel 255, >255, bool, float).
    for bad_sats in (0, -1, 255, 256, True, False, 8.0, "8"):
        with pytest.raises(ValueError, match="min_gps_satellites"):
            SafetySupervisor(min_gps_satellites=bad_sats)  # type: ignore[arg-type]

    for kw in ("max_gps_hdop", "max_gps_h_acc_m", "min_board_voltage_v"):
        for bad_f in (0.0, -0.5, float("nan"), float("inf"), 10**400, True, "1.0"):
            with pytest.raises(ValueError, match=kw):
                SafetySupervisor(**{kw: bad_f})  # type: ignore[arg-type]

    for bad_bool in (1, 0, "true", None):
        with pytest.raises(ValueError, match="record_decisions"):
            SafetySupervisor(record_decisions=bad_bool)  # type: ignore[arg-type]

    for bad_max in (0, -5, 1_000_001, True, 10.5, "10"):
        with pytest.raises(ValueError, match="max_decision_log"):
            SafetySupervisor(max_decision_log=bad_max)  # type: ignore[arg-type]

    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.0, 0.4, 0.0)
    with pytest.raises(ValueError, match="gps_telemetry_stale"):
        sup.filter(cmd, pose, 5.0, False, gps_telemetry_stale=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="power_status_stale"):
        sup.filter(cmd, pose, 5.0, False, power_status_stale="no")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="gps_satellites"):
        sup.filter(cmd, pose, 5.0, False, gps_satellites=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="gps_satellites"):
        sup.filter(cmd, pose, 5.0, False, gps_satellites=8.5)  # type: ignore[arg-type]
    for kw in ("gps_hdop", "gps_h_acc_m", "board_voltage_v", "timestamp_s"):
        with pytest.raises(ValueError, match=kw):
            sup.filter(cmd, pose, 5.0, False, **{kw: True})  # type: ignore[arg-type]


def test_wave13_gnss_quality_and_board_voltage_gates_fail_closed() -> None:
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.1, 0.5, 0.0)

    # Direct filter() checks for each gate and sentinel/non-finite handling.
    sup_all = SafetySupervisor(
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
    )
    ok = sup_all.filter(
        cmd,
        pose,
        5.0,
        False,
        gps_satellites=8,
        gps_hdop=2.0,
        gps_h_acc_m=1.5,
        board_voltage_v=4.5,
    )
    assert ok.clamped is False and ok.command == cmd

    stale_gps = sup_all.filter(
        cmd, pose, 5.0, False, gps_telemetry_stale=True, board_voltage_v=5.0
    )
    assert stale_gps.clamped is True and stale_gps.command == Command(0.0, 0.0, 0.0)
    assert stale_gps.reasons == ("gps_telemetry_stale",)

    for bad_sats in (None, -1, 255, 256):
        res = sup_all.filter(
            cmd, pose, 5.0, False, gps_satellites=bad_sats, gps_hdop=1.2, gps_h_acc_m=0.4, board_voltage_v=5.0
        )
        assert res.clamped is True and res.reasons == ("gps_satellites_unavailable",)
    res_low_sats = sup_all.filter(
        cmd, pose, 5.0, False, gps_satellites=7, gps_hdop=1.2, gps_h_acc_m=0.4, board_voltage_v=5.0
    )
    assert res_low_sats.clamped is True and res_low_sats.reasons == ("gps_satellites_low",)

    for bad_hdop in (None, 0.0, -0.5):
        res = sup_all.filter(
            cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=bad_hdop, gps_h_acc_m=0.4, board_voltage_v=5.0
        )
        assert res.clamped is True and res.reasons == ("gps_hdop_unavailable",)
    res_high_hdop = sup_all.filter(
        cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=2.05, gps_h_acc_m=0.4, board_voltage_v=5.0
    )
    assert res_high_hdop.clamped is True and res_high_hdop.reasons == ("gps_hdop_high",)

    for bad_hacc in (None, 0.0, -1.0):
        res = sup_all.filter(
            cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=1.2, gps_h_acc_m=bad_hacc, board_voltage_v=5.0
        )
        assert res.clamped is True and res.reasons == ("gps_h_acc_unavailable",)
    res_high_hacc = sup_all.filter(
        cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=1.2, gps_h_acc_m=1.6, board_voltage_v=5.0
    )
    assert res_high_hacc.clamped is True and res_high_hacc.reasons == ("gps_h_acc_high",)

    for bad_v in (None, 0.0, -0.1):
        res = sup_all.filter(
            cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=1.2, gps_h_acc_m=0.4, board_voltage_v=bad_v
        )
        assert res.clamped is True and res.reasons == ("power_status_stale",)
    res_stale_pwr = sup_all.filter(
        cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=1.2, gps_h_acc_m=0.4, board_voltage_v=5.0, power_status_stale=True
    )
    assert res_stale_pwr.clamped is True and res_stale_pwr.reasons == ("power_status_stale",)
    res_low_pwr = sup_all.filter(
        cmd, pose, 5.0, False, gps_satellites=10, gps_hdop=1.2, gps_h_acc_m=0.4, board_voltage_v=4.49
    )
    assert res_low_pwr.clamped is True and res_low_pwr.reasons == ("board_voltage_low",)

    for kw in ("gps_hdop", "gps_h_acc_m", "board_voltage_v", "timestamp_s"):
        for bad_nf in (float("nan"), float("inf"), float("-inf"), 10**400):
            res_nf = sup_all.filter(cmd, pose, 5.0, False, **{kw: bad_nf})
            assert res_nf.clamped is True and res_nf.reasons == ("non_finite_input",)

    # Priority: manual_kill > LAND > RTL > GNSS/power clamping.
    sup_prio = SafetySupervisor(
        escalate_return_home=True,
        min_gps_satellites=8,
        min_board_voltage_v=4.5,
    )
    res_rtl = sup_prio.filter(
        cmd, pose, 5.0, False, request_return_home=True, gps_satellites=4, board_voltage_v=3.0
    )
    assert res_rtl.reasons == ("mission_rtl_requested",)
    res_kill = sup_prio.filter(
        cmd, pose, 5.0, True, gps_satellites=4, board_voltage_v=3.0
    )
    assert res_kill.kill_latched is True and res_kill.reasons == ("manual_kill_latched",)

    # Full step_adapter() integration with real MavlinkAdapter.
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(100.0)
    sup_live = SafetySupervisor(
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
    )
    push_fresh(custom_mode=4)
    r0 = sup_live.step_adapter(adapter, cmd)
    assert r0.clamped is True
    assert "gps_telemetry_stale" in r0.reasons
    assert "power_status_stale" in r0.reasons

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(
                seq=next_seq(), fix_type=3, satellites_visible=10, eph=121, h_acc=300
            ),
            bridge.encode_power_status(
                seq=next_seq(), vcc=5000, vservo=0, flags=bridge.MAV_POWER_STATUS_BRICK_VALID
            ),
        ]
    )
    r_ok = sup_live.step_adapter(adapter, cmd)
    assert r_ok.clamped is False and r_ok.command == cmd

    # Sentinels on wire: satellites=255, eph=65535, h_acc=0, vcc=0/65535.
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(
                seq=next_seq(), fix_type=3, satellites_visible=255, eph=65535, h_acc=0
            ),
            bridge.encode_power_status(seq=next_seq(), vcc=0, flags=0),
        ]
    )
    r_sent = sup_live.step_adapter(adapter, cmd)
    assert r_sent.clamped is True and r_sent.command == Command(0.0, 0.0, 0.0)
    assert set(r_sent.reasons) == {
        "gps_satellites_unavailable",
        "gps_hdop_unavailable",
        "gps_h_acc_unavailable",
        "power_status_stale",
    }

    # Degraded live values: sats=7, eph=250 (2.5), h_acc=3500 (3.5 m), vcc=4400 (4.4 V).
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(
                seq=next_seq(), fix_type=3, satellites_visible=7, eph=250, h_acc=3500
            ),
            bridge.encode_power_status(seq=next_seq(), vcc=4400, flags=1),
        ]
    )
    r_deg = sup_live.step_adapter(adapter, cmd)
    assert r_deg.clamped is True and r_deg.command == Command(0.0, 0.0, 0.0)
    assert set(r_deg.reasons) == {
        "gps_satellites_low",
        "gps_hdop_high",
        "gps_h_acc_high",
        "board_voltage_low",
    }

    # Legacy duck-typed adapter: inert when default off, fails closed when gates enabled.
    legacy = FakeAutopilot(pose, altitude_m=5.0)
    assert SafetySupervisor().step_adapter(legacy, cmd).clamped is False
    assert "gps_telemetry_stale" in SafetySupervisor(min_gps_satellites=8).step_adapter(legacy, cmd).reasons
    assert "power_status_stale" in SafetySupervisor(min_board_voltage_v=4.5).step_adapter(legacy, cmd).reasons

    # Custom adapter with non-standard freshness signatures must fail closed safely (never TypeError).
    class _BadFreshGpsPower(FakeAutopilot):
        def now(self) -> float:
            return 100.0

        def gps_raw(self) -> object:
            from types import SimpleNamespace

            return SimpleNamespace(satellites_visible=10, eph_m=1.2, h_acc_m=0.3)

        def gps_raw_fresh(self, a: int, b: int) -> bool:
            return True

        def power_status(self) -> object:
            from types import SimpleNamespace

            return SimpleNamespace(vcc_v=5.0)

        def power_status_fresh(self, a: int, b: int) -> bool:
            return True

    bad_custom = _BadFreshGpsPower(pose, altitude_m=5.0)
    r_bad_custom = sup_live.step_adapter(bad_custom, cmd, now=100.0)
    assert r_bad_custom.clamped is True
    assert set(r_bad_custom.reasons) == {"gps_telemetry_stale", "power_status_stale"}


def test_wave13_decision_audit_trail_bounds_sanitization_and_privacy() -> None:
    import json

    from follow_me.safety_supervisor import SAFETY_AUDIT_SCHEMA, SafetyDecisionRecord

    def _collect_keys(obj: object) -> set[str]:
        found: set[str] = set()
        if isinstance(obj, dict):
            for k, v in obj.items():
                found.add(str(k))
                found.update(_collect_keys(v))
        elif isinstance(obj, list):
            for item in obj:
                found.update(_collect_keys(item))
        return found

    pose = Pose(east=3.5, north=-2.0, heading_deg=45.0)
    cmd = Command(yaw=0.1, forward=0.5, climb=0.2)

    # Default off records nothing.
    sup_off = SafetySupervisor()
    sup_off.filter(cmd, pose, 5.0, False, timestamp_s=1.0)
    assert sup_off.decision_log() == ()
    summary_off = sup_off.audit_summary(include_decisions=True)
    assert summary_off["schema"] == SAFETY_AUDIT_SCHEMA == "follow-me-safety-audit/1"
    assert summary_off["synthetic"] is True
    assert summary_off["flight_ready"] is False
    assert summary_off["record_decisions"] is False
    assert summary_off["total_decisions"] == 0
    assert summary_off["decisions"] == []

    # Record every return path of filter() with non-finite sanitization and zero lat/lon.
    sup = SafetySupervisor(
        SafetyEnvelope(max_radius_m=10.0, min_altitude_m=1.5, max_altitude_m=10.0),
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=4,
        min_gps_satellites=8,
        record_decisions=True,
        max_decision_log=20,
    )
    # 1. Normal pass
    sup.filter(cmd, pose, 5.0, False, gps_satellites=10, timestamp_s=1.0)
    # 2. Non-guided zero (unclamped) & non-zero (clamped)
    sup.filter(Command(0.0, 0.0, 0.0), pose, 5.0, False, autopilot_non_guided=True, gps_satellites=10, timestamp_s=1.5)
    sup.filter(cmd, pose, 5.0, False, autopilot_non_guided=True, gps_satellites=10, timestamp_s=2.0)
    # 3. Health clamp (low sats)
    sup.filter(cmd, pose, 5.0, False, gps_satellites=6, timestamp_s=2.5)
    # 4. Geofence clamp
    sup.filter(Command(0.0, 1.0, 0.0), Pose(east=12.0, north=0.0, heading_deg=90.0), 5.0, False, gps_satellites=10, timestamp_s=3.0)
    # 5. Non-finite input (must sanitize NaN/Inf/overflow to None for allow_nan=False!)
    from types import SimpleNamespace

    sup.filter(
        SimpleNamespace(yaw=float("nan"), forward=0.5, climb=float("inf")),  # type: ignore[arg-type]
        SimpleNamespace(east=float("nan"), north=1.0, heading_deg=0.0),  # type: ignore[arg-type]
        float("inf"),
        False,
        gps_satellites=10,
        timestamp_s=float("nan"),
    )
    # 6. Escalation (RTL)
    sup.filter(cmd, pose, 5.0, False, request_return_home=True, gps_satellites=10, timestamp_s=4.0)
    # 7. Manual kill latch (with non-finite duck-typed pose/command while kill triggers)
    sup.filter(
        SimpleNamespace(yaw=0.1, forward=float("nan"), climb=0.0),  # type: ignore[arg-type]
        SimpleNamespace(east=float("inf"), north=0.0, heading_deg=0.0),  # type: ignore[arg-type]
        5.0,
        True,
        timestamp_s=4.5,
    )

    log = sup.decision_log()
    assert len(log) == 8
    assert all(isinstance(rec, SafetyDecisionRecord) for rec in log)
    assert [rec.seq for rec in log] == list(range(1, 9))
    assert log[0].clamped is False and log[0].reasons == ()
    assert log[1].clamped is False and log[1].reasons == ()
    assert log[2].clamped is True and log[2].reasons == ("autopilot_non_guided",)
    assert log[3].clamped is True and log[3].reasons == ("gps_satellites_low",)
    assert log[4].clamped is True and "geofence_radius" in log[4].reasons
    assert log[5].clamped is True and log[5].reasons == ("non_finite_input",)
    assert log[5].raw_yaw is None and log[5].raw_climb is None and log[5].altitude_m is None and log[5].timestamp_s is None
    assert log[6].clamped is True and "mission_rtl_requested" in log[6].reasons
    assert log[7].kill_latched is True and log[7].raw_forward is None and log[7].pose_east_m is None

    summary = sup.audit_summary(include_decisions=True)
    # Strict allow_nan=False JSON serialization must always succeed.
    encoded = json.dumps(summary, allow_nan=False)
    decoded = json.loads(encoded)
    assert decoded["total_decisions"] == 8
    assert decoded["retained_decisions"] == 8
    assert decoded["dropped_decisions"] == 0
    assert decoded["clamped_decisions"] == 6
    assert decoded["passed_decisions"] == 2
    assert decoded["kill_latched_decisions"] == 1
    assert decoded["reason_counts"]["gps_satellites_low"] == 1
    assert decoded["reason_counts"]["non_finite_input"] == 1
    assert decoded["reason_counts"]["manual_kill_latched"] == 1
    assert list(decoded["reason_counts"].keys()) == sorted(decoded["reason_counts"].keys())
    assert decoded["escalation"]["kill_latched"] is True
    assert decoded["escalation"]["rtl_requested"] is True
    # Privacy invariant: ZERO lat/lon keys anywhere in audit trail or summary.
    all_keys = _collect_keys(decoded)
    assert not (all_keys & {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"})

    # Bounded eviction and clear_decision_log().
    sup_small = SafetySupervisor(record_decisions=True, max_decision_log=3)
    for i in range(5):
        sup_small.filter(cmd, pose, 5.0, False, timestamp_s=float(i))
    small_log = sup_small.decision_log()
    assert [r.seq for r in small_log] == [3, 4, 5]
    small_sum = sup_small.audit_summary()
    assert small_sum["total_decisions"] == 5
    assert small_sum["retained_decisions"] == 3
    assert small_sum["dropped_decisions"] == 2
    assert "decisions" not in small_sum

    sup_small.clear_decision_log()
    assert sup_small.decision_log() == ()
    cleared_sum = sup_small.audit_summary()
    assert cleared_sum["total_decisions"] == 0
    assert cleared_sum["retained_decisions"] == 0
    assert cleared_sum["dropped_decisions"] == 0
    assert cleared_sum["reason_counts"] == {}


def test_wave13_round1_land_escalation_outranks_gnss_and_power_gates() -> None:
    pose = Pose(east=0.0, north=0.0, heading_deg=0.0)
    cmd = Command(0.0, 0.5, 0.0)

    # 1. GPS-loss LAND escalation fires even when low sats / high HDOP / high h_acc / low board voltage
    # are simultaneously active; manual kill still outranks LAND escalation.
    bridge_mod, _, _, ad_gps, _, push_gps, _ = _make_bridge_harness(200.0)
    push_gps(custom_mode=4)
    ad_gps._transport.inbox.append(
        bridge_mod.encode_gps_raw_int(
            seq=10, fix_type=1, satellites_visible=4, eph=500, h_acc=6000
        )
    )
    ad_gps._transport.inbox.append(bridge_mod.encode_power_status(seq=11, vcc=4100))
    ad_gps.poll(now=200.0)

    sup_gps = SafetySupervisor(
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        record_decisions=True,
    )
    res_gps = sup_gps.step_adapter(ad_gps, cmd, now=200.1)
    assert res_gps.clamped is True
    assert res_gps.command == Command(0.0, 0.0, 0.0)
    assert "gps_loss_land_requested" in res_gps.reasons
    assert sup_gps.land_requested is True
    land_frames = [
        bridge_mod.decode_frame(d)
        for d in ad_gps._transport.sent
        if bridge_mod.decode_frame(d).msgid == bridge_mod.MSG_COMMAND_LONG
        and bridge_mod.decode_frame(d).fields["command"] == bridge_mod.MAV_CMD_NAV_LAND
    ]
    assert len(land_frames) == 1

    # 2. EKF-unhealthy LAND escalation fires even when GNSS quality + board voltage gates also fail.
    _, _, _, ad_ekf, _, push_ekf, _ = _make_bridge_harness(300.0)
    push_ekf(custom_mode=4)
    ad_ekf._transport.inbox.append(
        bridge_mod.encode_ekf_status_report(seq=12, flags=0, velocity_variance=1.5)
    )
    ad_ekf._transport.inbox.append(
        bridge_mod.encode_gps_raw_int(
            seq=13, fix_type=3, satellites_visible=5, eph=400, h_acc=4000
        )
    )
    ad_ekf._transport.inbox.append(bridge_mod.encode_power_status(seq=14, vcc=4000))
    ad_ekf.poll(now=300.0)

    sup_ekf = SafetySupervisor(
        require_ekf_healthy=True,
        escalate_on_ekf_unhealthy=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        record_decisions=True,
    )
    res_ekf = sup_ekf.step_adapter(ad_ekf, cmd, now=300.1)
    assert res_ekf.clamped is True
    assert res_ekf.command == Command(0.0, 0.0, 0.0)
    assert "ekf_unhealthy_land_requested" in res_ekf.reasons
    assert sup_ekf.land_requested is True
    ekf_land_frames = [
        bridge_mod.decode_frame(d)
        for d in ad_ekf._transport.sent
        if bridge_mod.decode_frame(d).msgid == bridge_mod.MSG_COMMAND_LONG
        and bridge_mod.decode_frame(d).fields["command"] == bridge_mod.MAV_CMD_NAV_LAND
    ]
    assert len(ekf_land_frames) == 1

    # 3. Direct filter(): manual kill outranks LAND escalation AND all new GNSS/power gates.
    sup_kill = SafetySupervisor(
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        min_gps_satellites=8,
        min_board_voltage_v=4.5,
    )
    res_kill = sup_kill.filter(
        cmd,
        pose,
        5.0,
        True,
        gps_unhealthy=True,
        gps_satellites=3,
        board_voltage_v=3.5,
    )
    assert res_kill.kill_latched is True
    assert res_kill.reasons == ("manual_kill_latched",)
    assert sup_kill.land_requested is False


def test_wave15_validate_safety_audit_contract() -> None:
    import copy

    from follow_me.safety_supervisor import validate_safety_audit

    pose = Pose(east=1.0, north=2.0, heading_deg=15.0)
    cmd = Command(yaw=0.0, forward=0.4, climb=0.0)
    sup = SafetySupervisor(record_decisions=True, max_decision_log=5)
    sup.filter(cmd, pose, 5.0, False, timestamp_s=1.0)
    sup.filter(Command(0.0, 0.5, 0.0), pose, 5.0, True, timestamp_s=2.0)

    summary_only = sup.audit_summary(include_decisions=False)
    full_audit = sup.audit_summary(include_decisions=True)
    assert validate_safety_audit(summary_only) is summary_only
    assert validate_safety_audit(full_audit, require_decisions=True) is full_audit

    with pytest.raises(ValueError, match="decisions"):
        validate_safety_audit(summary_only, require_decisions=True)

    # Structural, count, ring-buffer, seq, float, and geo-key rejections.
    with pytest.raises(ValueError, match="object"):
        validate_safety_audit([])

    bad_cases: list[tuple[dict[str, object], str]] = [
        ({**summary_only, "schema": "other/1"}, "schema"),
        ({**summary_only, "flight_ready": True}, "flight_ready"),
        ({**summary_only, "total_decisions": True}, "total_decisions"),
        ({**summary_only, "total_decisions": -1}, "total_decisions"),
        ({**summary_only, "record_decisions": False}, "record_decisions"),
        ({**summary_only, "passed_decisions": 2}, "clamped_decisions"),
        ({**summary_only, "dropped_decisions": 1, "total_decisions": 3, "passed_decisions": 2}, "dropped_decisions"),
        ({**summary_only, "retained_decisions": 6, "total_decisions": 6, "passed_decisions": 5}, "max_decision_log"),
        ({**summary_only, "kill_latched_decisions": 2}, "kill_latched_decisions"),
        ({**summary_only, "reason_counts": {"": 1}}, "reason_counts"),
        ({**summary_only, "reason_counts": {"manual_kill_latched": True}}, "reason_counts"),
        ({**summary_only, "escalation": {**summary_only["escalation"], "kill_latched": "yes"}}, "escalation"),  # type: ignore[dict-item]
        ({**summary_only, "extra_key": 1}, "unexpected"),
    ]
    for mutated, match in bad_cases:
        with pytest.raises(ValueError, match=match):
            validate_safety_audit(mutated)

    # Strictly increasing seq & finite floats in decisions.
    bad_seq = copy.deepcopy(full_audit)
    bad_seq["decisions"][1]["seq"] = 1  # type: ignore[index]
    with pytest.raises(ValueError, match="strictly increasing"):
        validate_safety_audit(bad_seq)

    bad_nan = copy.deepcopy(full_audit)
    bad_nan["decisions"][0]["altitude_m"] = float("nan")  # type: ignore[index]
    with pytest.raises(ValueError, match="finite"):
        validate_safety_audit(bad_nan)

    # Recursive geo-key guard (case-insensitive).
    bad_geo = copy.deepcopy(full_audit)
    bad_geo["reason_counts"]["LAT_DEG"] = 1  # type: ignore[index]
    with pytest.raises(ValueError, match="geographic"):
        validate_safety_audit(bad_geo)


def test_wave15_servo_firmware_clock_gate_validation() -> None:
    sup = SafetySupervisor(
        max_servo_saturation_us=1900,
        max_saturated_motors=2,
        servo_motor_channels=6,
        require_firmware_capabilities=0x2080,
        max_system_time_rollback_ms=0,
    )
    assert sup.max_servo_saturation_us == 1900
    assert sup.max_saturated_motors == 2
    assert sup.servo_motor_channels == 6
    assert sup.require_firmware_capabilities == 0x2080
    assert sup.max_system_time_rollback_ms == 0

    for bad_us in (999, 2501, 0, -1, True, 1900.0, "1900"):
        with pytest.raises(ValueError, match="max_servo_saturation_us"):
            SafetySupervisor(max_servo_saturation_us=bad_us)  # type: ignore[arg-type]
    for bad_cnt in (0, 17, -1, True, 1.0):
        with pytest.raises(ValueError, match="max_saturated_motors"):
            SafetySupervisor(max_saturated_motors=bad_cnt)  # type: ignore[arg-type]
    for bad_ch in (0, 17, -1, True, 4.0):
        with pytest.raises(ValueError, match="servo_motor_channels"):
            SafetySupervisor(servo_motor_channels=bad_ch)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_saturated_motors"):
        SafetySupervisor(max_saturated_motors=5, servo_motor_channels=4)

    for bad_caps in (0, -1, True, False, 1.5, "8192", 1 << 64):
        with pytest.raises(ValueError, match="require_firmware_capabilities"):
            SafetySupervisor(require_firmware_capabilities=bad_caps)  # type: ignore[arg-type]

    for bad_rb in (-1, True, False, 0.5, "0"):
        with pytest.raises(ValueError, match="max_system_time_rollback_ms"):
            SafetySupervisor(max_system_time_rollback_ms=bad_rb)  # type: ignore[arg-type]

    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.0, 0.4, 0.0)
    with pytest.raises(ValueError, match="servo_output_stale"):
        sup.filter(cmd, pose, 5.0, False, servo_output_stale=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="servo_outputs_us"):
        sup.filter(cmd, pose, 5.0, False, servo_outputs_us="1500")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="servo_outputs_us"):
        sup.filter(cmd, pose, 5.0, False, servo_outputs_us=(1500, True))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="firmware_capabilities"):
        sup.filter(cmd, pose, 5.0, False, firmware_capabilities=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="system_time_stale"):
        sup.filter(cmd, pose, 5.0, False, system_time_stale="no")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="system_time_rollback_ms"):
        sup.filter(cmd, pose, 5.0, False, system_time_rollback_ms=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="system_time_rollback_count"):
        sup.filter(cmd, pose, 5.0, False, system_time_rollback_count=-1)


def test_wave15_servo_firmware_clock_gates_fail_closed_and_step_adapter() -> None:
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.1, 0.5, 0.0)

    # 1. Direct filter() checks for servo saturation, firmware capability, and clock rollback.
    sup = SafetySupervisor(
        max_servo_saturation_us=1900,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=0x2080,
        max_system_time_rollback_ms=0,
    )
    ok = sup.filter(
        cmd,
        pose,
        5.0,
        False,
        servo_outputs_us=(1500, 1600, 1700, 1899, 2000),  # ch5 ignored (servo_motor_channels=4)
        firmware_capabilities=0x6080,
        system_time_rollback_ms=0,
        system_time_rollback_count=0,
    )
    assert ok.clamped is False and ok.command == cmd

    missing = sup.filter(cmd, pose, 5.0, False)
    assert missing.clamped is True and missing.command == Command(0.0, 0.0, 0.0)
    assert set(missing.reasons) == {
        "servo_output_stale",
        "autopilot_version_missing",
        "system_time_stale",
    }

    violated = sup.filter(
        cmd,
        pose,
        5.0,
        False,
        servo_outputs_us=(1900, 1500, 1500, 1500),
        firmware_capabilities=0x2000,
        system_time_rollback_ms=50,
        system_time_rollback_count=1,
    )
    assert violated.clamped is True and violated.command == Command(0.0, 0.0, 0.0)
    assert set(violated.reasons) == {
        "servo_output_saturated",
        "autopilot_capabilities_missing",
        "system_time_rollback",
    }

    # max_saturated_motors=2 allows 1 saturated motor, clamps on 2.
    sup_m2 = SafetySupervisor(max_servo_saturation_us=1900, max_saturated_motors=2, servo_motor_channels=4)
    assert sup_m2.filter(cmd, pose, 5.0, False, servo_outputs_us=(1950, 1500, 1500, 1500)).clamped is False
    r_m2 = sup_m2.filter(cmd, pose, 5.0, False, servo_outputs_us=(1950, 1900, 1500, 1500))
    assert r_m2.clamped is True and r_m2.reasons == ("servo_output_saturated",)

    # Rollback tolerance > 0 allows <= limit, clamps > limit.
    sup_rb = SafetySupervisor(max_system_time_rollback_ms=250)
    assert sup_rb.filter(cmd, pose, 5.0, False, system_time_rollback_ms=250, system_time_rollback_count=1).clamped is False
    r_rb = sup_rb.filter(cmd, pose, 5.0, False, system_time_rollback_ms=251, system_time_rollback_count=1)
    assert r_rb.clamped is True and r_rb.reasons == ("system_time_rollback",)

    # 2. Full step_adapter() integration with real MavlinkAdapter.
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(100.0)
    req_caps = (
        bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
        | bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
    )
    sup_live = SafetySupervisor(
        max_servo_saturation_us=1900,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=req_caps,
        max_system_time_rollback_ms=0,
    )
    push_fresh(custom_mode=4)
    r0 = sup_live.step_adapter(adapter, cmd)
    assert r0.clamped is True
    assert set(r0.reasons) == {
        "servo_output_stale",
        "autopilot_version_missing",
        "system_time_stale",
    }

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend(
        [
            bridge.encode_servo_output_raw(seq=next_seq(), servos=(1500, 1510, 1520, 1530)),
            bridge.encode_autopilot_version(seq=next_seq(), capabilities=req_caps),
            bridge.encode_system_time(seq=next_seq(), time_boot_ms=5000),
        ]
    )
    r_ok = sup_live.step_adapter(adapter, cmd)
    assert r_ok.clamped is False and r_ok.command == cmd

    # Motor 1 saturates -> clamps; recovers -> passes again.
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_servo_output_raw(seq=next_seq(), servos=(1950, 1510, 1520, 1530))
    )
    r_sat = sup_live.step_adapter(adapter, cmd)
    assert r_sat.clamped is True and r_sat.reasons == ("servo_output_saturated",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_servo_output_raw(seq=next_seq(), servos=(1550, 1510, 1520, 1530))
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Boot-clock rollback latches clamp on adapter.
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(bridge.encode_system_time(seq=next_seq(), time_boot_ms=4200))
    r_clock = sup_live.step_adapter(adapter, cmd)
    assert r_clock.clamped is True and r_clock.reasons == ("system_time_rollback",)

    # Legacy duck-typed adapter fails closed when enabled, stays inert when disabled.
    legacy = FakeAutopilot(pose, altitude_m=5.0)
    assert SafetySupervisor().step_adapter(legacy, cmd).clamped is False
    r_leg = sup_live.step_adapter(legacy, cmd)
    assert set(r_leg.reasons) == {
        "servo_output_stale",
        "autopilot_version_missing",
        "system_time_stale",
    }


def test_wave15_r1_validate_safety_audit_require_decisions_checks() -> None:
    """TDD coverage for Wave 15 Round 1 finding M-1."""
    from follow_me.safety_supervisor import validate_safety_audit

    base_audit = SafetySupervisor(record_decisions=True).audit_summary(include_decisions=False)
    for bad in (1, 0, "yes", None):
        with pytest.raises(ValueError, match="require_decisions must be a bool"):
            validate_safety_audit(base_audit, require_decisions=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError) as exc_info:
        validate_safety_audit(base_audit, label="my_audit", require_decisions=True)
    assert str(exc_info.value) == "my_audit must include 'decisions'"


def test_wave18_sensor_health_stick_override_and_ahrs_gates() -> None:
    """TDD coverage for Wave 18's 3 opt-in SafetySupervisor gates."""
    from follow_me.safety_supervisor import validate_safety_audit

    # 1. Constructor validation (strict non-bool, ranges, distinct channels)
    for bad_mask in (0, -1, 0x1_0000_0000, True, False, 1.5, "0x1"):
        with pytest.raises(ValueError, match="require_sensor_health_mask"):
            SafetySupervisor(require_sensor_health_mask=bad_mask)  # type: ignore[arg-type]
    for bad_db in (-1, True, False, 10.5, "100"):
        with pytest.raises(ValueError, match="pilot_stick_deadband_us"):
            SafetySupervisor(pilot_stick_deadband_us=bad_db)  # type: ignore[arg-type]
    for bad_trim in (799, 2201, True, False, 1500.0, "1500"):
        with pytest.raises(ValueError, match="pilot_stick_trim_us"):
            SafetySupervisor(pilot_stick_trim_us=bad_trim)  # type: ignore[arg-type]
    for bad_chs in ((), [], (0,), (19,), (1, 1), (1, True), (False,), "124", 1):
        with pytest.raises(ValueError, match="pilot_stick_channels"):
            SafetySupervisor(pilot_stick_channels=bad_chs)  # type: ignore[arg-type]
    for bad_ahrs in (0.0, -0.1, float("nan"), float("inf"), True, False, "0.5"):
        with pytest.raises(ValueError, match="max_ahrs_error_rp"):
            SafetySupervisor(max_ahrs_error_rp=bad_ahrs)  # type: ignore[arg-type]

    # 2. Direct filter() semantics
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.2, 0.6, 0.1)

    sup_sh = SafetySupervisor(require_sensor_health_mask=0x0020002F)
    assert sup_sh.filter(cmd, pose, 5.0, False).reasons == ("sys_status_stale",)
    assert sup_sh.filter(cmd, pose, 5.0, False, sensor_health_mask=0x0020002F, sys_status_stale=True).reasons == ("sys_status_stale",)
    assert sup_sh.filter(cmd, pose, 5.0, False, sensor_health_mask=0x00200027).reasons == ("sensor_unhealthy",)
    r_sh_ok = sup_sh.filter(cmd, pose, 5.0, False, sensor_health_mask=0x0020002F)
    assert r_sh_ok.clamped is False and r_sh_ok.command == cmd

    sup_rc = SafetySupervisor(
        pilot_stick_deadband_us=100,
        pilot_stick_channels=(1, 2, 4),
        pilot_stick_trim_us=1500,
    )
    assert sup_rc.filter(cmd, pose, 5.0, False).reasons == ("rc_channels_stale",)
    assert sup_rc.filter(cmd, pose, 5.0, False, rc_channels_us={1: 1500, 2: 1500, 4: 0}).reasons == ("rc_channels_stale",)
    assert sup_rc.filter(cmd, pose, 5.0, False, rc_channels_us={1: 1500, 2: 65535, 4: 1500}).reasons == ("rc_channels_stale",)
    assert sup_rc.filter(cmd, pose, 5.0, False, rc_channels_us={1: 1500, 2: None, 4: 1500}).reasons == ("rc_channels_stale",)
    # Exact boundary abs(1600 - 1500) == 100 passes; 1601 triggers pilot_stick_override
    assert sup_rc.filter(cmd, pose, 5.0, False, rc_channels_us={1: 1600, 2: 1400, 4: 1500}).clamped is False
    r_rc_ov = sup_rc.filter(cmd, pose, 5.0, False, rc_channels_us={1: 1601, 2: 1500, 4: 1500})
    assert r_rc_ov.clamped is True and r_rc_ov.command == Command(0.0, 0.0, 0.0)
    assert r_rc_ov.reasons == ("pilot_stick_override",)
    assert r_rc_ov.kill_latched is False

    sup_ahrs = SafetySupervisor(max_ahrs_error_rp=0.5)
    assert sup_ahrs.filter(cmd, pose, 5.0, False).reasons == ("ahrs_stale",)
    assert sup_ahrs.filter(cmd, pose, 5.0, False, ahrs_error_rp=0.1, ahrs_stale=True).reasons == ("ahrs_stale",)
    assert sup_ahrs.filter(cmd, pose, 5.0, False, ahrs_error_rp=float("nan")).reasons == ("ahrs_error_rp_high",)
    assert sup_ahrs.filter(cmd, pose, 5.0, False, ahrs_error_rp=float("inf")).reasons == ("ahrs_error_rp_high",)
    assert sup_ahrs.filter(cmd, pose, 5.0, False, ahrs_error_rp=-0.51).reasons == ("ahrs_error_rp_high",)
    assert sup_ahrs.filter(cmd, pose, 5.0, False, ahrs_error_rp=0.5).clamped is False

    # 3. Full step_adapter() integration with real MavlinkAdapter
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(100.0)
    mask = bridge.CORE_SENSOR_HEALTH_MASK
    sup_live = SafetySupervisor(
        require_sensor_health_mask=mask,
        pilot_stick_deadband_us=100,
        pilot_stick_channels=(1, 2, 4),
        pilot_stick_trim_us=1500,
        max_ahrs_error_rp=0.5,
        record_decisions=True,
    )
    push_fresh(custom_mode=4)
    r0 = sup_live.step_adapter(adapter, cmd)
    assert r0.clamped is True
    assert set(r0.reasons) == {"sys_status_stale", "rc_channels_stale", "ahrs_stale"}

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend([
        bridge.encode_sys_status(
            seq=next_seq(),
            onboard_control_sensors_present=mask,
            onboard_control_sensors_enabled=mask,
            onboard_control_sensors_health=mask,
        ),
        bridge.encode_rc_channels(seq=next_seq(), time_boot_ms=1000, channels=[1500] * 16, chancount=16),
        bridge.encode_ahrs(seq=next_seq(), error_rp=0.05),
    ])
    r_ok = sup_live.step_adapter(adapter, cmd)
    assert r_ok.clamped is False and r_ok.command == cmd

    # Pilot roll stick deflection -> pilot_stick_override, then restore -> pass
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_rc_channels(seq=next_seq(), time_boot_ms=1100, channels=[1750] + [1500] * 15, chancount=16)
    )
    r_stick = sup_live.step_adapter(adapter, cmd)
    assert r_stick.clamped is True and r_stick.command == Command(0.0, 0.0, 0.0)
    assert r_stick.reasons == ("pilot_stick_override",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_rc_channels(seq=next_seq(), time_boot_ms=1200, channels=[1500] * 16, chancount=16)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Baro health bit clears -> sensor_unhealthy, then recovers -> pass
    clk.t += 0.1
    push_fresh(custom_mode=4)
    degraded = mask & ~bridge.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE
    transport.inbox.append(
        bridge.encode_sys_status(
            seq=next_seq(),
            onboard_control_sensors_present=mask,
            onboard_control_sensors_enabled=mask,
            onboard_control_sensors_health=degraded,
        )
    )
    r_baro = sup_live.step_adapter(adapter, cmd)
    assert r_baro.clamped is True and r_baro.reasons == ("sensor_unhealthy",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_sys_status(
            seq=next_seq(),
            onboard_control_sensors_present=mask,
            onboard_control_sensors_enabled=mask,
            onboard_control_sensors_health=mask,
        )
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # AHRS error_rp spike -> ahrs_error_rp_high, then recovers -> pass
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(bridge.encode_ahrs(seq=next_seq(), error_rp=0.75))
    r_ahrs = sup_live.step_adapter(adapter, cmd)
    assert r_ahrs.clamped is True and r_ahrs.reasons == ("ahrs_error_rp_high",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(bridge.encode_ahrs(seq=next_seq(), error_rp=0.05))
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Audit summary preserves follow-me-safety-audit/1 schema strictly
    audit = sup_live.audit_summary(include_decisions=True)
    validate_safety_audit(audit, require_decisions=True)
    assert audit["reason_counts"]["pilot_stick_override"] == 1
    assert audit["reason_counts"]["sensor_unhealthy"] == 1
    assert audit["reason_counts"]["ahrs_error_rp_high"] == 1

    # Legacy duck-typed adapter stays inert when disabled, fails closed when enabled
    legacy = FakeAutopilot(pose, altitude_m=5.0)
    assert SafetySupervisor().step_adapter(legacy, cmd).clamped is False
    r_leg = sup_live.step_adapter(legacy, cmd)
    assert set(r_leg.reasons) == {"sys_status_stale", "rc_channels_stale", "ahrs_stale"}


def test_wave19_ahrs_error_rp_oversized_int_and_bool_guards() -> None:
    """Wave 18 R1 Minor #1 regression: oversized ints and bool never crash ahrs_error_rp."""
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.2, 0.6, 0.1)

    sup_on = SafetySupervisor(max_ahrs_error_rp=0.5)
    assert sup_on.filter(cmd, pose, 5.0, False, ahrs_error_rp=10**400).reasons == ("ahrs_error_rp_high",)
    assert sup_on.filter(cmd, pose, 5.0, False, ahrs_error_rp=-(10**400)).reasons == ("ahrs_error_rp_high",)
    with pytest.raises(ValueError, match="ahrs_error_rp"):
        sup_on.filter(cmd, pose, 5.0, False, ahrs_error_rp=True)  # type: ignore[arg-type]

    sup_off = SafetySupervisor()
    assert sup_off.filter(cmd, pose, 5.0, False, ahrs_error_rp=10**400).reasons == ("non_finite_input",)

    class _WeirdAhrsAdapter(FakeAutopilot):
        def __init__(self, err_val: object) -> None:
            super().__init__(pose, altitude_m=5.0)
            self._err = err_val

        def ahrs(self) -> object:
            from types import SimpleNamespace

            return SimpleNamespace(error_rp=self._err)

        def ahrs_fresh(self, now: float | None = None) -> bool:
            return True

    for weird in (10**400, -(10**400), float("nan"), float("inf"), True, False, "0.1"):
        res = sup_on.step_adapter(_WeirdAhrsAdapter(weird), cmd)
        assert res.clamped is True
        assert res.reasons == ("ahrs_stale",)


def test_wave19_attitude_target_thrust_tracking_error_and_imu_accel_gates() -> None:
    """TDD coverage for Wave 19's 3 opt-in control-authority & IMU SafetySupervisor gates."""
    from follow_me.safety_supervisor import validate_safety_audit

    # 1. Constructor validation (strict non-bool, finite, exact bounds)
    for bad_thrust in (0.0, -0.1, 1.0001, float("nan"), float("inf"), True, False, 10**400, "0.8"):
        with pytest.raises(ValueError, match="max_attitude_target_thrust"):
            SafetySupervisor(max_attitude_target_thrust=bad_thrust)  # type: ignore[arg-type]
    for bad_err in (0.0, -1.0, 180.0001, float("nan"), float("inf"), True, False, 10**400, "15"):
        with pytest.raises(ValueError, match="max_attitude_tracking_error_deg"):
            SafetySupervisor(max_attitude_tracking_error_deg=bad_err)  # type: ignore[arg-type]
    for bad_imu in (0.0, -0.5, float("nan"), float("inf"), True, False, 10**400, "2.0"):
        with pytest.raises(ValueError, match="max_imu_accel_g"):
            SafetySupervisor(max_imu_accel_g=bad_imu)  # type: ignore[arg-type]

    # Exact upper boundaries accepted
    assert SafetySupervisor(max_attitude_target_thrust=1.0).max_attitude_target_thrust == 1.0
    assert SafetySupervisor(max_attitude_tracking_error_deg=180.0).max_attitude_tracking_error_deg == 180.0
    assert SafetySupervisor(max_imu_accel_g=2.5).max_imu_accel_g == 2.5

    # 2. Direct filter() semantics
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.2, 0.6, 0.1)

    sup_thr = SafetySupervisor(max_attitude_target_thrust=0.75)
    assert sup_thr.filter(cmd, pose, 5.0, False).reasons == ("attitude_target_stale",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=0.5, attitude_target_stale=True).reasons == ("attitude_target_stale",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=-0.01).reasons == ("attitude_target_thrust_high",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=0.76).reasons == ("attitude_target_thrust_high",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=float("nan")).reasons == ("attitude_target_thrust_high",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=float("inf")).reasons == ("attitude_target_thrust_high",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=10**400).reasons == ("attitude_target_thrust_high",)
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=0.75).clamped is False
    assert sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=0.0).clamped is False
    with pytest.raises(ValueError, match="attitude_target_thrust"):
        sup_thr.filter(cmd, pose, 5.0, False, attitude_target_thrust=True)  # type: ignore[arg-type]

    sup_trk = SafetySupervisor(max_attitude_tracking_error_deg=15.0)
    assert sup_trk.filter(cmd, pose, 5.0, False).reasons == ("attitude_tracking_stale",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=5.0, attitude_tracking_stale=True).reasons == ("attitude_tracking_stale",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=-0.1).reasons == ("attitude_tracking_error_high",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=15.1).reasons == ("attitude_tracking_error_high",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=float("nan")).reasons == ("attitude_tracking_error_high",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=10**400).reasons == ("attitude_tracking_error_high",)
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=15.0).clamped is False
    assert sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=0.0).clamped is False
    with pytest.raises(ValueError, match="attitude_tracking_error_deg"):
        sup_trk.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=False)  # type: ignore[arg-type]

    sup_imu = SafetySupervisor(max_imu_accel_g=1.8)
    assert sup_imu.filter(cmd, pose, 5.0, False).reasons == ("scaled_imu_stale",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=1.0, scaled_imu_stale=True).reasons == ("scaled_imu_stale",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=-0.01).reasons == ("imu_accel_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=1.81).reasons == ("imu_accel_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=float("nan")).reasons == ("imu_accel_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=10**400).reasons == ("imu_accel_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=1.8).clamped is False
    with pytest.raises(ValueError, match="imu_accel_g"):
        sup_imu.filter(cmd, pose, 5.0, False, imu_accel_g=True)  # type: ignore[arg-type]

    # Disabled gates still reject non-finite inputs with non_finite_input
    sup_off = SafetySupervisor()
    assert sup_off.filter(cmd, pose, 5.0, False, attitude_target_thrust=10**400).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, attitude_tracking_error_deg=float("nan")).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, imu_accel_g=float("inf")).reasons == ("non_finite_input",)

    # 3. Full step_adapter() integration with real MavlinkAdapter
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(200.0)
    sup_live = SafetySupervisor(
        max_attitude_target_thrust=0.75,
        max_attitude_tracking_error_deg=15.0,
        max_imu_accel_g=1.8,
        record_decisions=True,
    )
    push_fresh(custom_mode=4)
    r0 = sup_live.step_adapter(adapter, cmd)
    assert r0.clamped is True
    assert set(r0.reasons) == {"attitude_target_stale", "attitude_tracking_stale", "scaled_imu_stale"}

    # Healthy baseline -> unclamped pass
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend([
        bridge.encode_attitude(seq=next_seq(), time_boot_ms=1000, roll=0.0, pitch=0.0, yaw=0.0),
        bridge.encode_attitude_target(seq=next_seq(), time_boot_ms=1000, q=(1.0, 0.0, 0.0, 0.0), thrust=0.50),
        bridge.encode_scaled_imu(seq=next_seq(), time_boot_ms=1000, xacc=0, yacc=0, zacc=-1000),
    ])
    r_ok = sup_live.step_adapter(adapter, cmd)
    assert r_ok.clamped is False and r_ok.command == cmd

    # Thrust spike -> attitude_target_thrust_high -> recovery
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_attitude_target(seq=next_seq(), time_boot_ms=1100, q=(1.0, 0.0, 0.0, 0.0), thrust=0.86)
    )
    r_thr = sup_live.step_adapter(adapter, cmd)
    assert r_thr.clamped is True and r_thr.reasons == ("attitude_target_thrust_high",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_attitude_target(seq=next_seq(), time_boot_ms=1200, q=(1.0, 0.0, 0.0, 0.0), thrust=0.50)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Attitude tracking error spike (25 deg > 15 deg) -> attitude_tracking_error_high -> recovery
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_attitude_target(
            seq=next_seq(),
            time_boot_ms=1300,
            q=bridge.euler_to_quaternion(math.radians(25.0), 0.0, 0.0),
            thrust=0.55,
        )
    )
    r_trk = sup_live.step_adapter(adapter, cmd)
    assert r_trk.clamped is True and r_trk.reasons == ("attitude_tracking_error_high",)

    # Degenerate zero-norm target_q -> attitude_tracking_stale fail-closed
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_attitude_target(seq=next_seq(), time_boot_ms=1400, q=(0.0, 0.0, 0.0, 0.0), thrust=0.50)
    )
    r_deg = sup_live.step_adapter(adapter, cmd)
    assert r_deg.clamped is True and r_deg.reasons == ("attitude_tracking_stale",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_attitude_target(seq=next_seq(), time_boot_ms=1500, q=(1.0, 0.0, 0.0, 0.0), thrust=0.50)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # IMU specific-force spike (2.2g > 1.8g) -> imu_accel_high -> recovery
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_imu(seq=next_seq(), time_boot_ms=1600, xacc=0, yacc=0, zacc=-2200)
    )
    r_imu = sup_live.step_adapter(adapter, cmd)
    assert r_imu.clamped is True and r_imu.reasons == ("imu_accel_high",)

    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_imu(seq=next_seq(), time_boot_ms=1700, xacc=0, yacc=0, zacc=-1000)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Audit summary preserves follow-me-safety-audit/1 exact keys
    audit = sup_live.audit_summary(include_decisions=True)
    validate_safety_audit(audit, require_decisions=True)
    assert audit["reason_counts"]["attitude_target_thrust_high"] == 1
    assert audit["reason_counts"]["attitude_tracking_error_high"] == 1
    assert audit["reason_counts"]["imu_accel_high"] == 1

    # Legacy duck-typed adapter stays inert when disabled, fails closed when enabled
    legacy = FakeAutopilot(pose, altitude_m=5.0)
    assert SafetySupervisor().step_adapter(legacy, cmd).clamped is False
    r_leg = sup_live.step_adapter(legacy, cmd)
    assert set(r_leg.reasons) == {
        "attitude_target_stale",
        "attitude_tracking_stale",
        "scaled_imu_stale",
    }

    # Duck-typed adapter without attitude_tracking_error_deg() computes via attitude()+attitude_target()
    # and oversized/bool/NaN values fail closed without crashing.
    from types import SimpleNamespace

    class _DuckControlAdapter(FakeAutopilot):
        def __init__(self, thrust: object, roll_deg: float, tgt_q: object, accel_g: object) -> None:
            super().__init__(pose, altitude_m=5.0)
            self._thrust = thrust
            self._roll_deg = roll_deg
            self._tgt_q = tgt_q
            self._accel_g = accel_g

        def attitude(self) -> object:
            return SimpleNamespace(roll_deg=self._roll_deg, pitch_deg=0.0, yaw_deg=0.0)

        def attitude_state_fresh(self, now: float | None = None) -> bool:
            return True

        def attitude_target(self) -> object:
            return SimpleNamespace(thrust=self._thrust, q=self._tgt_q)

        def attitude_target_fresh(self, now: float | None = None) -> bool:
            return True

        def scaled_imu(self) -> object:
            return SimpleNamespace(accel_norm_g=self._accel_g)

        def scaled_imu_fresh(self, now: float | None = None) -> bool:
            return True

    assert sup_live.step_adapter(_DuckControlAdapter(0.5, 0.0, (1.0, 0.0, 0.0, 0.0), 1.0), cmd).clamped is False
    r_duck_err = sup_live.step_adapter(_DuckControlAdapter(0.5, 22.0, (1.0, 0.0, 0.0, 0.0), 1.0), cmd)
    assert r_duck_err.reasons == ("attitude_tracking_error_high",)
    r_duck_weird = sup_live.step_adapter(_DuckControlAdapter(10**400, 0.0, (0.0, 0.0, 0.0, 0.0), 10**400), cmd)
    assert set(r_duck_weird.reasons) == {
        "attitude_target_stale",
        "attitude_tracking_stale",
        "scaled_imu_stale",
    }


def test_wave21_redundancy_and_esc_gates_validation_filter_and_step_adapter() -> None:
    """TDD coverage for Wave 21 opt-in dual-IMU, dual-baro, and ESC propulsion gates."""
    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.0, 0.5, 0.0)

    # 1. Strict __init__ validation: reject bool, <= 0, NaN, Inf, 10**400, and > 100 pct
    for kw in (
        {"max_imu_disagreement_g": 0.0},
        {"max_imu_disagreement_g": -0.1},
        {"max_imu_disagreement_g": float("nan")},
        {"max_imu_disagreement_g": float("inf")},
        {"max_imu_disagreement_g": True},
        {"max_imu_disagreement_g": 10**400},
        {"max_baro_discrepancy_hpa": 0.0},
        {"max_baro_discrepancy_hpa": -1.0},
        {"max_baro_discrepancy_hpa": float("nan")},
        {"max_baro_discrepancy_hpa": False},
        {"max_baro_discrepancy_hpa": 10**400},
        {"max_esc_rpm": 0},
        {"max_esc_rpm": -500},
        {"max_esc_rpm": float("inf")},
        {"max_esc_rpm": True},
        {"max_esc_rpm": 10**400},
        {"max_esc_rpm_imbalance_pct": 0.0},
        {"max_esc_rpm_imbalance_pct": -5.0},
        {"max_esc_rpm_imbalance_pct": 100.1},
        {"max_esc_rpm_imbalance_pct": float("nan")},
        {"max_esc_rpm_imbalance_pct": True},
        {"max_esc_rpm_imbalance_pct": 10**400},
        {"max_esc_temp_c": 0},
        {"max_esc_temp_c": -10},
        {"max_esc_temp_c": float("inf")},
        {"max_esc_temp_c": False},
        {"max_esc_temp_c": 10**400},
    ):
        with pytest.raises(ValueError):
            SafetySupervisor(**kw)  # type: ignore[arg-type]

    # Boundary 100.0% is valid
    assert SafetySupervisor(max_esc_rpm_imbalance_pct=100.0).max_esc_rpm_imbalance_pct == 100.0

    # 2. Direct filter() checks for each gate
    sup_imu = SafetySupervisor(max_imu_disagreement_g=0.25)
    assert sup_imu.filter(cmd, pose, 5.0, False).reasons == ("imu_redundancy_stale",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=0.1, imu_redundancy_stale=True).reasons == (
        "imu_redundancy_stale",
    )
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=0.25).clamped is False
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=0.26).reasons == ("imu_disagreement_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=-0.01).reasons == ("imu_disagreement_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=float("nan")).reasons == ("imu_disagreement_high",)
    assert sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=10**400).reasons == ("imu_disagreement_high",)
    with pytest.raises(ValueError, match="imu_disagreement_g"):
        sup_imu.filter(cmd, pose, 5.0, False, imu_disagreement_g=True)  # type: ignore[arg-type]

    sup_baro = SafetySupervisor(max_baro_discrepancy_hpa=1.5)
    assert sup_baro.filter(cmd, pose, 5.0, False).reasons == ("baro_redundancy_stale",)
    assert sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=0.5, baro_redundancy_stale=True).reasons == (
        "baro_redundancy_stale",
    )
    assert sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=1.5).clamped is False
    assert sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=1.51).reasons == ("baro_discrepancy_high",)
    assert sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=-0.1).reasons == ("baro_discrepancy_high",)
    assert sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=10**400).reasons == ("baro_discrepancy_high",)
    with pytest.raises(ValueError, match="baro_discrepancy_hpa"):
        sup_baro.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=False)  # type: ignore[arg-type]

    sup_esc = SafetySupervisor(max_esc_rpm=9000, max_esc_rpm_imbalance_pct=15.0, max_esc_temp_c=80)
    # Missing all three emits esc_telemetry_stale ONCE (no duplicates)
    assert sup_esc.filter(cmd, pose, 5.0, False).reasons == ("esc_telemetry_stale",)
    assert sup_esc.filter(
        cmd, pose, 5.0, False, esc_max_rpm=5000, esc_rpm_imbalance_pct=5.0, esc_max_temp_c=40, esc_telemetry_stale=True
    ).reasons == ("esc_telemetry_stale",)
    assert sup_esc.filter(
        cmd, pose, 5.0, False, esc_max_rpm=9000, esc_rpm_imbalance_pct=15.0, esc_max_temp_c=80
    ).clamped is False
    assert sup_esc.filter(
        cmd, pose, 5.0, False, esc_max_rpm=9500, esc_rpm_imbalance_pct=20.0, esc_max_temp_c=85
    ).reasons == ("esc_rpm_high", "esc_rpm_imbalance_high", "esc_temp_high")
    assert sup_esc.filter(
        cmd, pose, 5.0, False, esc_max_rpm=10**400, esc_rpm_imbalance_pct=float("nan"), esc_max_temp_c=-1
    ).reasons == ("esc_rpm_high", "esc_rpm_imbalance_high", "esc_temp_high")

    # Disabled gates reject non-finite inputs with non_finite_input
    sup_off = SafetySupervisor()
    assert sup_off.filter(cmd, pose, 5.0, False, imu_disagreement_g=10**400).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, baro_discrepancy_hpa=float("nan")).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, esc_max_rpm=float("inf")).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, esc_rpm_imbalance_pct=float("nan")).reasons == ("non_finite_input",)
    assert sup_off.filter(cmd, pose, 5.0, False, esc_max_temp_c=10**400).reasons == ("non_finite_input",)

    # 3. Full step_adapter() integration with real MavlinkAdapter
    bridge, clk, transport, adapter, next_seq, push_fresh, _ = _make_bridge_harness(300.0)
    sup_live = SafetySupervisor(
        max_imu_disagreement_g=0.25,
        max_baro_discrepancy_hpa=1.5,
        max_esc_rpm=9000,
        max_esc_rpm_imbalance_pct=15.0,
        max_esc_temp_c=80,
        record_decisions=True,
    )
    push_fresh(custom_mode=4)
    r_stale = sup_live.step_adapter(adapter, cmd)
    assert set(r_stale.reasons) == {"imu_redundancy_stale", "baro_redundancy_stale", "esc_telemetry_stale"}

    # Healthy baseline -> unclamped pass
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.extend([
        bridge.encode_scaled_imu(seq=next_seq(), time_boot_ms=1000, xacc=0, yacc=0, zacc=-1000),
        bridge.encode_scaled_imu2(seq=next_seq(), time_boot_ms=1000, xacc=10, yacc=-10, zacc=-1010),
        bridge.encode_scaled_pressure(seq=next_seq(), time_boot_ms=1000, press_abs=1013.25),
        bridge.encode_scaled_pressure2(seq=next_seq(), time_boot_ms=1000, press_abs=1013.10),
        bridge.encode_esc_telemetry_1_to_4(
            seq=next_seq(), temperature=(32, 33, 32, 34), rpm=(5200, 5150, 5220, 5180)
        ),
    ])
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Fault A: IMU2 bias spike (400 mG = 0.4 g > 0.25 g) -> clamp & recover
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_imu2(seq=next_seq(), time_boot_ms=1100, xacc=0, yacc=0, zacc=-1400)
    )
    assert sup_live.step_adapter(adapter, cmd).reasons == ("imu_disagreement_high",)
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_imu2(seq=next_seq(), time_boot_ms=1200, xacc=0, yacc=0, zacc=-1005)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Fault B: Baro2 glitch (2.5 hPa > 1.5 hPa) -> clamp & recover
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_pressure2(seq=next_seq(), time_boot_ms=1300, press_abs=1010.75)
    )
    assert sup_live.step_adapter(adapter, cmd).reasons == ("baro_discrepancy_high",)
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_scaled_pressure2(seq=next_seq(), time_boot_ms=1400, press_abs=1013.20)
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Fault C: ESC RPM overspeed, imbalance (including dead motor 100%), and overtemp -> clamp & recover
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_esc_telemetry_1_to_4(
            seq=next_seq(), temperature=(85, 32, 32, 32), rpm=(9500, 5000, 5000, 5000)
        )
    )
    assert sup_live.step_adapter(adapter, cmd).reasons == (
        "esc_rpm_high",
        "esc_rpm_imbalance_high",
        "esc_temp_high",
    )

    # Dead motor in flight (0 RPM on ch2 while others spin at 5200) -> 100% imbalance!
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_esc_telemetry_1_to_4(
            seq=next_seq(), temperature=(32, 32, 32, 32), rpm=(5200, 0, 5200, 5200)
        )
    )
    assert sup_live.step_adapter(adapter, cmd).reasons == ("esc_rpm_imbalance_high",)

    # Idle on ground (all motors 0 RPM) -> 0.0% imbalance -> passes cleanly
    clk.t += 0.1
    push_fresh(custom_mode=4)
    transport.inbox.append(
        bridge.encode_esc_telemetry_1_to_4(
            seq=next_seq(), temperature=(32, 32, 32, 32), rpm=(0, 0, 0, 0)
        )
    )
    assert sup_live.step_adapter(adapter, cmd).clamped is False

    # Partial staleness: refresh only IMU1 & BARO1 while IMU2/BARO2/ESC expire (> 2.0s)
    clk.t += 2.2
    push_fresh(custom_mode=4)
    transport.inbox.extend([
        bridge.encode_scaled_imu(seq=next_seq(), time_boot_ms=4000, xacc=0, yacc=0, zacc=-1000),
        bridge.encode_scaled_pressure(seq=next_seq(), time_boot_ms=4000, press_abs=1013.25),
    ])
    r_part_stale = sup_live.step_adapter(adapter, cmd)
    assert set(r_part_stale.reasons) == {
        "imu_redundancy_stale",
        "baro_redundancy_stale",
        "esc_telemetry_stale",
    }

    # Exact follow-me-safety-audit/1 schema preserved
    from follow_me.safety_supervisor import validate_safety_audit

    audit = sup_live.audit_summary(include_decisions=True)
    validate_safety_audit(audit, require_decisions=True)
    assert audit["reason_counts"]["imu_disagreement_high"] == 1
    assert audit["reason_counts"]["baro_discrepancy_high"] == 1
    assert audit["reason_counts"]["esc_rpm_imbalance_high"] == 2
    assert audit["reason_counts"]["esc_rpm_high"] == 1
    assert audit["reason_counts"]["esc_temp_high"] == 1

    # Duck-typed adapter without convenience imu_disagreement_g / baro_discrepancy_hpa methods
    from types import SimpleNamespace

    class _DuckRedundancyAdapter(FakeAutopilot):
        def scaled_imu(self) -> object:
            return SimpleNamespace(xacc=0, yacc=0, zacc=-1000)

        def scaled_imu2(self) -> object:
            return SimpleNamespace(xacc=0, yacc=0, zacc=-1500)

        def scaled_pressure(self) -> object:
            return SimpleNamespace(press_abs=1013.0)

        def scaled_pressure2(self) -> object:
            return SimpleNamespace(press_abs=1010.0)

        def esc_telemetry_1_to_4(self) -> object:
            return SimpleNamespace(max_rpm=5000, max_temp_c=40, rpm_imbalance_pct=lambda: 5.0)

    r_duck = sup_live.step_adapter(_DuckRedundancyAdapter(pose, altitude_m=5.0), cmd)
    assert r_duck.reasons == ("imu_disagreement_high", "baro_discrepancy_high")

    # Wave 21 R1 minor #1: partial/missing/non-finite ESC subfields must not mask valid sibling
    # faults and must deduplicate esc_telemetry_stale; TypeError in rpm_imbalance_pct() fails closed.
    class _PartialEscAdapter(FakeAutopilot):
        def __init__(self, esc_obj: object) -> None:
            super().__init__(pose, altitude_m=5.0)
            self._esc_obj = esc_obj

        def esc_telemetry_1_to_4(self) -> object:
            return self._esc_obj

        def esc_telemetry_1_to_4_fresh(self, now: float | None = None) -> bool:
            return True

    sup_esc = SafetySupervisor(
        max_esc_rpm=8000,
        max_esc_rpm_imbalance_pct=15.0,
        max_esc_temp_c=75,
    )
    # Missing/None imbalance must NOT mask overspeed & overtemp sibling faults
    r_partial = sup_esc.step_adapter(
        _PartialEscAdapter(
            SimpleNamespace(max_rpm=9500, rpm_imbalance_pct=lambda: None, max_temp_c=85)
        ),
        cmd,
    )
    assert r_partial.reasons == ("esc_rpm_high", "esc_telemetry_stale", "esc_temp_high")

    # Multiple missing/non-finite subfields deduplicate esc_telemetry_stale once while keeping sibling fault
    r_dedup = sup_esc.step_adapter(
        _PartialEscAdapter(
            SimpleNamespace(max_rpm=float("nan"), rpm_imbalance_pct=None, max_temp_c=88)
        ),
        cmd,
    )
    assert r_dedup.reasons == ("esc_telemetry_stale", "esc_temp_high")

    # Callable rpm_imbalance_pct raising TypeError fails closed to esc_telemetry_stale without crashing
    def _bad_sig(required_arg: int) -> float:
        return float(required_arg)

    r_typeerr = sup_esc.step_adapter(
        _PartialEscAdapter(
            SimpleNamespace(max_rpm=9200, rpm_imbalance_pct=_bad_sig, max_temp_c=40)
        ),
        cmd,
    )
    assert r_typeerr.reasons == ("esc_rpm_high", "esc_telemetry_stale")


def test_wave23_empty_or_malformed_esc_telemetry_tuples_fail_closed_without_imbalance_gate() -> None:
    """Empty, short, or non-finite EscTelemetry1To4 tuples fail closed even when max_esc_rpm_imbalance_pct is None."""
    from types import SimpleNamespace

    from follow_me.sitl_bridge import EscTelemetry1To4

    pose = Pose(0.0, 0.0, 0.0)
    cmd = Command(0.1, 0.5, 0.0)

    class _EscOnlyAdapter(FakeAutopilot):
        def __init__(self, esc_obj: object) -> None:
            super().__init__(pose, altitude_m=5.0)
            self._esc_obj = esc_obj

        def esc_telemetry_1_to_4(self) -> object:
            return self._esc_obj

        def esc_telemetry_1_to_4_fresh(self, now: float | None = None) -> bool:
            return True

    sup_both = SafetySupervisor(max_esc_rpm=8000, max_esc_rpm_imbalance_pct=None, max_esc_temp_c=75)
    sup_rpm = SafetySupervisor(max_esc_rpm=8000, max_esc_rpm_imbalance_pct=None, max_esc_temp_c=None)
    sup_temp = SafetySupervisor(max_esc_rpm=None, max_esc_rpm_imbalance_pct=None, max_esc_temp_c=75)

    # Empty-tuple EscTelemetry1To4 fails closed to esc_telemetry_stale (max_rpm/max_temp_c == 0 must not pass)
    empty_esc = _EscOnlyAdapter(
        EscTelemetry1To4(
            temperature_c=(),
            voltage_v=(16.0, 16.0, 16.0, 16.0),
            current_a=(10.0, 10.0, 10.0, 10.0),
            totalcurrent_mah=(100, 100, 100, 100),
            rpm=(),
            count=(1, 1, 1, 1),
            updated_s=200.0,
        )
    )
    assert sup_both.step_adapter(empty_esc, cmd).reasons == ("esc_telemetry_stale",)
    assert sup_rpm.step_adapter(empty_esc, cmd).reasons == ("esc_telemetry_stale",)
    assert sup_temp.step_adapter(empty_esc, cmd).reasons == ("esc_telemetry_stale",)

    # Short or non-finite rpm / temperature_c tuples also fail closed to esc_telemetry_stale
    for bad_esc in (
        EscTelemetry1To4(
            temperature_c=(40, 40, 40, 40),
            voltage_v=(16.0, 16.0, 16.0, 16.0),
            current_a=(10.0, 10.0, 10.0, 10.0),
            totalcurrent_mah=(100, 100, 100, 100),
            rpm=(5000, 5000, 5000),  # type: ignore[arg-type]
            count=(1, 1, 1, 1),
            updated_s=200.0,
        ),
        EscTelemetry1To4(
            temperature_c=(40, 40),  # type: ignore[arg-type]
            voltage_v=(16.0, 16.0, 16.0, 16.0),
            current_a=(10.0, 10.0, 10.0, 10.0),
            totalcurrent_mah=(100, 100, 100, 100),
            rpm=(5000, 5000, 5000, 5000),
            count=(1, 1, 1, 1),
            updated_s=200.0,
        ),
        EscTelemetry1To4(
            temperature_c=(40, 40, 40, 40),
            voltage_v=(16.0, 16.0, 16.0, 16.0),
            current_a=(10.0, 10.0, 10.0, 10.0),
            totalcurrent_mah=(100, 100, 100, 100),
            rpm=(5000, float("nan"), 5000, 5000),  # type: ignore[arg-type]
            count=(1, 1, 1, 1),
            updated_s=200.0,
        ),
        EscTelemetry1To4(
            temperature_c=(40, float("inf"), 40, 40),  # type: ignore[arg-type]
            voltage_v=(16.0, 16.0, 16.0, 16.0),
            current_a=(10.0, 10.0, 10.0, 10.0),
            totalcurrent_mah=(100, 100, 100, 100),
            rpm=(5000, 5000, 5000, 5000),
            count=(1, 1, 1, 1),
            updated_s=200.0,
        ),
    ):
        assert sup_both.step_adapter(_EscOnlyAdapter(bad_esc), cmd).reasons == ("esc_telemetry_stale",)

    # Duck-typed SimpleNamespace adapters without .rpm / .temperature_c continue working
    duck_ok = _EscOnlyAdapter(SimpleNamespace(max_rpm=5000, max_temp_c=40))
    r_duck_ok = sup_both.step_adapter(duck_ok, cmd)
    assert r_duck_ok.clamped is False
    assert r_duck_ok.reasons == ()

    duck_high = _EscOnlyAdapter(SimpleNamespace(max_rpm=9500, max_temp_c=40))
    assert sup_both.step_adapter(duck_high, cmd).reasons == ("esc_rpm_high",)


def test_safety_supervisor_modular_acyclic_dag_and_reexports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 4-module acyclic safety_supervisor DAG, __all__ parity, isolated imports, and facade monkeypatch parity."""
    import ast
    import os
    import subprocess
    import sys
    from pathlib import Path
    from typing import Any

    from _facade_helpers import _ast_all, _follow_me_imports, _top_level_defs
    from follow_me import (
        safety_audit,
        safety_geometry,
        safety_supervisor as sup_mod,
        safety_wind,
    )

    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "follow_me"

    geom_path = pkg_dir / "safety_geometry.py"
    audit_path = pkg_dir / "safety_audit.py"
    wind_path = pkg_dir / "safety_wind.py"
    facade_path = pkg_dir / "safety_supervisor.py"

    geom_imports = _follow_me_imports(geom_path)
    audit_imports = _follow_me_imports(audit_path)
    wind_imports = _follow_me_imports(wind_path)
    facade_imports = _follow_me_imports(facade_path)

    # 1. Strictly acyclic downward DAG with zero sitl_* in lower modules and zero sitl_bridge/sitl_transports in supervisor.
    assert geom_imports == set()
    assert audit_imports == {"follow_me.controller", "follow_me.safety_geometry"}
    assert wind_imports <= {
        "follow_me.companion",
        "follow_me.context",
        "follow_me.controller",
        "follow_me.council",
        "follow_me.fusion",
        "follow_me.motion",
        "follow_me.safety_audit",
        "follow_me.safety_geometry",
        "follow_me.sim",
    }
    assert all(not m.startswith("follow_me.sitl_") for m in geom_imports | audit_imports | wind_imports)
    assert "follow_me.safety_supervisor" not in (geom_imports | audit_imports | wind_imports)
    assert facade_imports == {
        "follow_me.controller",
        "follow_me.mode",
        "follow_me.motion",
        "follow_me.safety_audit",
        "follow_me.safety_geometry",
        "follow_me.safety_wind",
        "follow_me.sitl_telemetry",
        "follow_me.sitl_wire",
    }
    assert "follow_me.sitl_bridge" not in facade_imports
    assert "follow_me.sitl_transports" not in facade_imports

    # Zero `sys` imports in lower layers.
    for sub_path in (geom_path, audit_path, wind_path):
        sub_tree = ast.parse(sub_path.read_text(encoding="utf-8"))
        for node in ast.walk(sub_tree):
            if isinstance(node, ast.Import):
                assert all(a.name != "sys" for a in node.names), sub_path.name
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "sys", sub_path.name

    # 2. Disjoint top-level defs & __all__ ownership parity.
    geom_defs = _top_level_defs(geom_path)
    audit_defs = _top_level_defs(audit_path)
    wind_defs = _top_level_defs(wind_path)
    facade_defs = _top_level_defs(facade_path)
    assert geom_defs.isdisjoint(audit_defs)
    assert geom_defs.isdisjoint(wind_defs)
    assert audit_defs.isdisjoint(wind_defs)
    assert facade_defs.isdisjoint(geom_defs | audit_defs | wind_defs)

    geom_all = _ast_all(geom_path)
    audit_all = _ast_all(audit_path)
    wind_all = _ast_all(wind_path)
    facade_all = _ast_all(facade_path)
    assert safety_geometry.__all__ == geom_all
    assert safety_audit.__all__ == audit_all
    assert safety_wind.__all__ == wind_all
    assert sup_mod.__all__ == facade_all
    assert len(geom_all) == 6
    assert len(audit_all) == 7
    assert len(wind_all) == 5
    assert len(facade_all) == 20
    assert set(geom_all).isdisjoint(audit_all)
    assert set(geom_all).isdisjoint(wind_all)
    assert set(audit_all).isdisjoint(wind_all)
    facade_own = {"AutopilotAdapter", "SafetySupervisor"}
    assert set(facade_all) == set(geom_all) | set(audit_all) | set(wind_all) | facade_own
    for own_name in facade_own:
        assert own_name not in sup_mod._OWNER_MODULES

    for owner_mod, symbols in (
        (safety_geometry, geom_all),
        (safety_audit, audit_all),
        (safety_wind, wind_all),
    ):
        for name in symbols:
            assert getattr(sup_mod, name) is getattr(owner_mod, name), name
            assert sup_mod._OWNER_MODULES[name] is owner_mod, name

    # 3. Isolated subprocesses:
    # 3a. Lower 3 modules import & run (including simulate_3d_wind default supervisor) with ZERO sitl_* or safety_supervisor loaded.
    env = dict(os.environ)
    src_path = str(pkg_dir.parent)
    env["PYTHONPATH"] = (
        src_path if not env.get("PYTHONPATH") else f"{src_path}{os.pathsep}{env['PYTHONPATH']}"
    )
    isolated_lower = "\n".join(
        [
            "import sys",
            "import follow_me.safety_geometry as sg",
            "import follow_me.safety_audit as sa",
            "import follow_me.safety_wind as sw",
            "from follow_me.sim import RiderFix",
            "assert 'follow_me.safety_supervisor' not in sys.modules",
            "assert not any(m.startswith('follow_me.sitl_') for m in sys.modules)",
            "env = sg.SafetyEnvelope(max_radius_m=50.0)",
            "assert env.inside_geofence(10.0, 10.0)",
            "assert sg.point_in_polygon(0.0, 0.0, ((-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)))",
            "assert sa.FLIGHT_READY is False and sa.SYNTHETIC_PRE_SITL is True",
            "ticks = sw.simulate_3d_wind([RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(2.0, 0.0, 4.0, 1.0)], kill_at_s=1.5)",
            "assert len(ticks) >= 3 and ticks[-1].safe.kill_latched is True",
            "assert 'follow_me.safety_supervisor' not in sys.modules",
            "assert not any(m.startswith('follow_me.sitl_') for m in sys.modules)",
        ]
    )
    proc_lower = subprocess.run(
        [sys.executable, "-B", "-c", isolated_lower],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc_lower.returncode == 0, proc_lower.stderr

    # 3b. Importing safety_supervisor never loads sitl_bridge or sitl_transports.
    isolated_sup = "\n".join(
        [
            "import sys",
            "import follow_me.safety_supervisor as sup",
            "from follow_me.controller import Command",
            "from follow_me.motion import Pose",
            "assert 'follow_me.sitl_bridge' not in sys.modules",
            "assert 'follow_me.sitl_transports' not in sys.modules",
            "assert 'follow_me.sitl_wire' in sys.modules",
            "assert 'follow_me.sitl_telemetry' in sys.modules",
            "s = sup.SafetySupervisor(record_decisions=True)",
            "res = s.filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False)",
            "assert res.clamped is False",
            "sup.validate_safety_audit(s.audit_summary(include_decisions=True), require_decisions=True)",
            "assert 'follow_me.sitl_bridge' not in sys.modules",
            "assert 'follow_me.sitl_transports' not in sys.modules",
        ]
    )
    proc_sup = subprocess.run(
        [sys.executable, "-B", "-c", isolated_sup],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc_sup.returncode == 0, proc_sup.stderr

    # 4. Bidirectional monkeypatching + shutdown-safe _SafetySupervisorFacadeModule parity.
    calls: list[str] = []
    orig_validate = safety_audit.validate_safety_audit

    def _spy_sub(obj: object, **kwargs: Any) -> dict[str, object]:
        calls.append("sub")
        return orig_validate(obj, **kwargs)

    def _spy_fac(obj: object, **kwargs: Any) -> dict[str, object]:
        calls.append("fac")
        return orig_validate(obj, **kwargs)

    sample_audit = SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)
    monkeypatch.setattr(safety_audit, "validate_safety_audit", _spy_sub)
    assert sup_mod.validate_safety_audit is _spy_sub
    sup_mod.validate_safety_audit(sample_audit)
    assert calls == ["sub"]

    calls.clear()
    monkeypatch.setattr(sup_mod, "validate_safety_audit", _spy_fac)
    assert safety_audit.validate_safety_audit is _spy_fac
    safety_audit.validate_safety_audit(sample_audit)
    assert calls == ["fac"]

    # Owned-symbol __delattr__ facade propagation test.
    orig_seg_in = safety_geometry.segment_in_polygon
    try:
        delattr(sup_mod, "segment_in_polygon")
        assert not hasattr(safety_geometry, "segment_in_polygon")
        assert not hasattr(sup_mod, "segment_in_polygon")
    finally:
        setattr(safety_geometry, "segment_in_polygon", orig_seg_in)
        setattr(sup_mod, "segment_in_polygon", orig_seg_in)
    assert sup_mod.segment_in_polygon is orig_seg_in
    assert safety_geometry.segment_in_polygon is orig_seg_in

    # Simulate interpreter shutdown clearing module globals on safety_supervisor.
    sup_dict = object.__getattribute__(sup_mod, "__dict__")
    orig_owner_map = sup_dict["_OWNER_MODULES"]
    orig_types_mod = sup_dict["types"]
    orig_pip = safety_geometry.point_in_polygon
    try:
        sup_dict["_OWNER_MODULES"] = None
        sup_dict["types"] = None
        assert sup_mod.point_in_polygon is orig_pip
        setattr(sup_mod, "_tmp_shutdown_attr", 123)
        assert sup_mod._tmp_shutdown_attr == 123
        delattr(sup_mod, "_tmp_shutdown_attr")
        assert not hasattr(sup_mod, "_tmp_shutdown_attr")
    finally:
        sup_dict["_OWNER_MODULES"] = orig_owner_map
        sup_dict["types"] = orig_types_mod
        setattr(safety_geometry, "point_in_polygon", orig_pip)
        setattr(sup_mod, "point_in_polygon", orig_pip)
        sup_dict.pop("_tmp_shutdown_attr", None)


def test_safety_geometry_and_wind_fail_closed_and_facade_propagation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify fail-closed geometry/envelope/DroneState3D guards and facade monkeypatch propagation into simulate_3d_wind."""
    from follow_me import safety_audit, safety_supervisor as sup_mod, safety_wind
    from follow_me.sim import RiderFix

    box = ((-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0))
    env = SafetyEnvelope(max_radius_m=50.0, polygon_en=box)

    # Non-finite, bool, and overflowing segment endpoints fail closed (False).
    for bad in (float("nan"), float("inf"), float("-inf"), True, False):
        assert sup_mod.point_in_polygon(bad, 0.0, box) is False  # type: ignore[arg-type]
        assert sup_mod.point_in_polygon(0.0, bad, box) is False  # type: ignore[arg-type]
        assert env.inside_radius(bad, 0.0) is False  # type: ignore[arg-type]
        assert env.inside_geofence(bad, 0.0) is False  # type: ignore[arg-type]
        assert sup_mod.segment_in_polygon(bad, 0.0, 1.0, 0.0, box) is False  # type: ignore[arg-type]
        assert sup_mod.segment_outside_polygon(bad, 20.0, 1.0, 20.0, box) is False  # type: ignore[arg-type]

    # Overflowing finite segments fail closed in both segment helpers:
    # segment_in_polygon uses diagonal interior endpoints inside huge_box (hypot == inf)
    # so it directly exercises the distance overflow guard.
    huge_box = ((-8e307, -8e307), (8e307, -8e307), (8e307, 8e307), (-8e307, 8e307))
    assert sup_mod.point_in_polygon(-7e307, -7e307, huge_box) is True
    assert sup_mod.point_in_polygon(7e307, 7e307, huge_box) is True
    assert math.isinf(math.hypot(7e307 - (-7e307), 7e307 - (-7e307)))
    assert sup_mod.segment_in_polygon(-7e307, -7e307, 7e307, 7e307, huge_box) is False
    assert sup_mod.segment_outside_polygon(-1e308, 0.0, 1e308, 0.0, box) is False
    assert sup_mod.segment_outside_polygon(-1e308, 20.0, 1e308, 20.0, box) is False
    assert env.inside_radius(1e308, 1e308) is False

    # Intermediate float-overflow hardening regressions:
    # 1. _ray_polygon_splits returns None (and polygon/exclusion distance helpers fail closed to 0.0) on huge edges,
    #    starting strictly outside huge_poly with max_dist=3e306 so unsplit midpoint -1.05e307 stays outside huge_poly.
    from follow_me import safety_geometry as sg

    huge_poly = ((-1e307, -1e307), (5e306, -1e307), (5e306, 1e307), (-1e307, 1e307))
    assert sg._ray_polygon_splits(-1e307, 0.0, 1.0, 0.0, 5e306, huge_poly) is None
    assert sg._max_safe_polygon_distance(-1e307, 0.0, 1.0, 0.0, 5e306, huge_poly) == 0.0
    assert sg._point_strictly_in_polygon(-1.2e307, 0.0, huge_poly) is False
    assert sg.point_in_polygon(-1.05e307, 0.0, huge_poly) is False
    assert sg._max_safe_exclusion_distance(-1.2e307, 0.0, 1.0, 0.0, 3e306, huge_poly) == 0.0

    # 1b. Separate half-scaling and on_error=True on excl_tall + non-finite vertex polygons (straddling, non-straddling, and finite-edge-first):
    excl_tall = ((0.0, -1e308), (10.0, -1e308), (10.0, 1e308), (0.0, 1e308))
    env_excl_tall = SafetyEnvelope(max_radius_m=50.0, exclusion_polygons_en=(excl_tall,))
    assert sg._point_strictly_in_polygon(5.0, 0.0, excl_tall) is True
    assert env_excl_tall.inside_geofence(5.0, 0.0) is False
    assert sg._point_strictly_in_polygon(-5.0, 0.0, excl_tall) is False
    assert env_excl_tall.inside_geofence(-5.0, 0.0) is True
    assert sg.point_in_polygon(5.0, 0.0, excl_tall) is True
    assert sg._point_strictly_in_polygon(float("nan"), 0.0, box) is True
    non_finite_poly = ((0.0, -1.0), (float("inf"), -1.0), (1.0, 1.0))
    assert sg._point_strictly_in_polygon(0.5, 0.0, non_finite_poly) is True
    assert sg._point_in_polygon_impl(0.5, 0.0, non_finite_poly, on_boundary=True, on_error=True) is True
    assert sg._max_safe_exclusion_distance(-2.0, 0.0, 1.0, 0.0, 1.0, non_finite_poly) == 0.0
    # Non-straddling queries on non-finite-vertex polygons still fail closed via pre-pass vertex validation:
    assert sg._point_strictly_in_polygon(0.5, 5.0, non_finite_poly) is True
    assert sg._point_in_polygon_impl(0.5, 5.0, non_finite_poly, on_boundary=True, on_error=True) is True
    assert sg.point_in_polygon(1.0, 0.0, ((0.0, -1.0), (10.0, -1.0), (10.0, 1.0), (float("inf"), 2.0), (0.0, 1.0))) is False
    # Finite edge 0 before a NaN vertex later in polygon never short-circuits to on_boundary:
    finite_then_nan = ((0.0, 0.0), (10.0, 0.0), (float("nan"), 10.0))
    assert sg.point_in_polygon(5.0, 0.0, finite_then_nan) is False
    assert sg._point_strictly_in_polygon(5.0, 0.0, finite_then_nan) is True
    assert sg._max_safe_exclusion_distance(5.0, 0.0, 1.0, 0.0, 1e-12, finite_then_nan) == 0.0

    # 1c. Decoupled symmetric _edge_x_intersect regressions (finite-dx DBL_MAX, subnormal-y with overflowing dx,
    #     vertical DBL_MAX, bool rejection, and CW/CCW cancellation immunity):
    import sys

    dmax = sys.float_info.max
    assert sg._edge_x_intersect(0.0, 3e307, 0.1, dmax, 0.0) == dmax
    assert sg._edge_x_intersect(0.0, -1e308, 0.0, 1e308, 5e-324) == -1e308
    assert sg._edge_x_intersect(-1e306, dmax, -1e308, dmax, 1e308) == dmax
    assert sg._edge_x_intersect(0.0, False, -1.0, True, 1.0) is None  # type: ignore[arg-type]
    assert sg._edge_x_intersect(-1e308, dmax, 1e308, 10.0, -1e308) == 10.0
    # Off-vertex north=0.125 CW/CCW closer-endpoint swap and exact tie-breaker:
    assert sg._edge_x_intersect(0.125, 1e18, 1e15, 50.0, 0.0) == 175.0
    assert sg._edge_x_intersect(0.125, 50.0, 0.0, 1e18, 1e15) == 175.0
    assert sg._edge_x_intersect(0.0, 10.0, 1.0, -10.0, -1.0) == 0.0
    assert sg._edge_x_intersect(0.0, -10.0, -1.0, 10.0, 1.0) == 0.0

    excl_big_cw = ((0.0, -50.0), (0.0, 1e15), (1e18, 1e15), (50.0, 0.0), (50.0, -50.0))
    for poly_orient in (excl_big_cw, tuple(reversed(excl_big_cw))):
        env_orient = SafetyEnvelope(max_radius_m=300.0, exclusion_polygons_en=(poly_orient,))
        assert env_orient.inside_geofence(25.0, 0.0) is False
        assert env_orient.inside_geofence(150.0, 0.125) is False
        assert env_orient.inside_geofence(200.0, 0.125) is True
        assert sg.segment_outside_polygon(10.0, 0.0, 40.0, 0.0, poly_orient) is False
        # Boundary grazing, step-aware penetration/escape, and reflex-corner tunneling on huge-scale edge:
        assert sg.point_in_polygon(1050.0, 1.0, poly_orient) is True
        assert sg.segment_outside_polygon(50.0, 0.0, 2050.0, 2.0, poly_orient) is False
        assert sg.segment_in_polygon(49.99, -0.001, 55.0, 0.01, poly_orient) is False
        res_excl = SafetySupervisor(envelope=env_orient).filter(
            Command(0.0, 1.0, 0.0),
            Pose(53.0, 0.001, 270.0),
            5.0,
            False,
            dt=1.0,
            max_speed_mps=3.0,
        )
        assert res_excl.clamped is True
        assert "geofence_exclusion" in res_excl.reasons
        assert res_excl.command.forward == pytest.approx(2.0 / 3.0, abs=1e-6)
        env_incl_orient = SafetyEnvelope(max_radius_m=300.0, polygon_en=poly_orient)
        res_incl = SafetySupervisor(envelope=env_incl_orient).filter(
            Command(0.0, 1.0, 0.0),
            Pose(49.0, 0.001, 90.0),
            5.0,
            False,
            dt=1.0,
            max_speed_mps=3.0,
        )
        assert res_incl.clamped is True
        assert "geofence_polygon" in res_incl.reasons
        assert res_incl.command.forward == pytest.approx(2.0 / 3.0, abs=1e-6)

    # Exact ldexp scaling & closer-endpoint anchoring in _point_on_segment_checked:
    poly_left = ((0.0, 0.0), (19900000.0, 40100000.0), (0.0, 40100000.0))
    assert sg.point_in_polygon(9950000.0, 20050000.0, poly_left) is True
    assert sg.segment_outside_polygon(0.0, 0.0, 19900000.0, 40100000.0, poly_left) is False
    assert sg.segment_in_polygon(0.0, 0.0, 19900000.0, 40100000.0, poly_left) is True
    assert sg._segments_intersect(
        0.0, 0.0, 16299999.999999998, 31700000.0, 0.0, 2e7, 16299999.999999998, 31700000.0
    ) is True
    pinched_poly = (
        (0.0, 0.0),
        (16299999.999999998, 31700000.0),
        (0.0, 2e7),
        (-1e7, 4e7),
        (16299999.999999998, 31700000.0),
        (2e7, 0.0),
    )
    with pytest.raises(ValueError, match="simple"):
        SafetyEnvelope(polygon_en=pinched_poly)
    val_diag_ovf = math.nextafter(dmax / math.sqrt(2.0), math.inf)
    assert sg.point_in_polygon(
        val_diag_ovf, val_diag_ovf, ((0.0, 0.0), (val_diag_ovf, val_diag_ovf), (0.0, val_diag_ovf))
    ) is True

    # Independent power-of-2 X/Y scaling rejects 1e200 bowties & collinear triangles while accepting excl_tall:
    bowtie_huge = ((0.0, 0.0), (1e200, 1e200), (2e200, 0.0), (0.0, 1e200))
    assert sg._is_simple_polygon(bowtie_huge) is False
    with pytest.raises(ValueError):
        SafetyEnvelope(polygon_en=bowtie_huge)
    bowtie_huge_asym = ((0.0, 0.0), (1e200, 2e200), (3e200, 0.0), (0.0, 1e200))
    assert math.isinf(sg._polygon_area(bowtie_huge_asym))
    with pytest.raises(ValueError, match="simple"):
        SafetyEnvelope(polygon_en=bowtie_huge_asym)
    collinear_huge = ((0.0, 0.0), (1.21e200, 2.19e200), (2.42e200, 4.38e200))
    assert sg._polygon_area(collinear_huge) == 0.0
    assert sg._is_simple_polygon(collinear_huge) is False
    with pytest.raises(ValueError):
        SafetyEnvelope(polygon_en=collinear_huge)

    # 1d. Fail-closed exclusion polarity on CW polygon (including monkeypatched _edge_x_intersect -> None proof),
    #     overflow-safe right-edge boundary detection (excl_155 & excl_tall), split-interval endpoint overflow, & 10**308 ints:
    excl_cw = ((0.0, -0.1), (0.0, 0.1), (3e307, 0.1), (dmax, 0.0), (10.0, -0.1))
    assert sg.segment_outside_polygon(1.0, -0.2, 1.0, 0.2, excl_cw) is False
    assert sg._max_safe_exclusion_distance(1.0, -0.2, 0.0, 1.0, 0.4, excl_cw) <= 0.1 + 1e-9
    with monkeypatch.context() as mp:
        mp.setattr(sg, "_edge_x_intersect", lambda *args: None)
        assert sg._max_safe_exclusion_distance(1.0, -0.2, 0.0, 1.0, 0.4, excl_cw) <= 0.1 + 1e-9
        assert sg.segment_outside_polygon(1.0, -0.2, 1.0, 0.2, excl_cw) is False

    excl_155 = ((0.0, -1e155), (10.0, -1e155), (10.0, 1e155), (0.0, 1e155))
    for tall_p in (excl_155, excl_tall):
        assert sg.point_in_polygon(10.0, 0.0, tall_p) is True
        assert sg._point_in_polygon_impl(10.0, 0.0, tall_p, on_boundary=True, on_error=True) is True
    assert sg._max_safe_exclusion_distance(10.0, -1.0, 0.0, 1.0, 2.0, excl_155) == 0.0
    assert sg.segment_outside_polygon(10.0, -1.0, 10.0, 1.0, excl_155) is False

    # Large Python int (10**308) inputs coerce to float cleanly across all geometry helpers without OverflowError:
    big_int = 10**308
    excl_small = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    big_int_box = ((-big_int, -big_int), (big_int, -big_int), (big_int, big_int), (-big_int, big_int))
    assert sg._max_safe_exclusion_distance(big_int, 0, 1, 0, big_int, excl_small) == 0.0
    assert sg._max_safe_polygon_distance(-big_int, 0, 1, 0, big_int, big_int_box) == 0.0
    assert sg._edge_x_intersect(0, -big_int, -big_int, big_int, big_int) == 0.0
    assert sg.point_in_polygon(0, 0, big_int_box) is True
    assert sg.segment_outside_polygon(-big_int, 20, big_int, 20, box) is False
    assert sg.segment_in_polygon(-big_int, 0, big_int, 0, big_int_box) is False
    assert sg._max_safe_circle_distance(-big_int, 0, 1, 0, (big_int, 0), big_int) == 0.0
    env_big_int = SafetyEnvelope(max_radius_m=big_int, home_en=(big_int, 0))
    assert isinstance(env_big_int.max_radius_m, float)
    assert isinstance(env_big_int.home_en[0], float) and isinstance(env_big_int.home_en[1], float)
    assert env_big_int.inside_geofence(-big_int, 0) is False
    clamped_speed_big = sg._clamp_default_envelope(
        SafetyEnvelope(),
        yaw=0,
        forward=1,
        climb=0,
        east=0,
        north=0,
        heading_deg=0,
        altitude_m=5,
        dt=big_int,
        max_speed_mps=big_int,
    )
    assert clamped_speed_big is not None
    assert clamped_speed_big[1] == 0.0 and "geofence_radius" in clamped_speed_big[3]
    clamped_climb_big = sg._clamp_default_envelope(
        SafetyEnvelope(),
        yaw=0,
        forward=0,
        climb=1,
        east=0,
        north=0,
        heading_deg=0,
        altitude_m=5,
        dt=big_int,
        max_climb_mps=big_int,
    )
    assert clamped_climb_big is not None
    assert clamped_climb_big[2] == 0.0 and "altitude_ceiling" in clamped_climb_big[3]

    assert sg._max_safe_exclusion_distance(1.5e308, 0.25, 1.0, 0.0, 1e308, excl_small) == 0.0
    # Endpoint overflow where midpoint mx=1.75e308 is finite while endpoint ex=2.0e308 == inf:
    assert math.isfinite(1.5e308 + 0.25e308) and math.isinf(1.5e308 + 0.5e308)
    assert sg._max_safe_exclusion_distance(1.5e308, 0.25, 1.0, 0.0, 0.5e308, excl_small) == 0.0

    # Matching _max_safe_polygon_distance endpoint-overflow case where mx == dmax is finite inside poly while ex == inf:
    poly_dmax = ((1.0e308, -1.0), (dmax, -1.0), (dmax, 1.0), (1.0e308, 1.0))
    ax_dmax = 1.0e308
    max_d_dmax = math.nextafter(dmax - ax_dmax, math.inf)
    splits_dmax = sg._ray_polygon_splits(ax_dmax, 0.0, 1.0, 0.0, max_d_dmax, poly_dmax)
    assert splits_dmax is not None and len(splits_dmax) >= 2
    s0_last, s1_last = splits_dmax[-2], splits_dmax[-1]
    mx_last = ax_dmax + (s0_last + 0.5 * (s1_last - s0_last))
    ex_last = ax_dmax + s1_last
    assert math.isfinite(mx_last) and sg.point_in_polygon(mx_last, 0.0, poly_dmax) is True
    assert math.isinf(ex_last)
    assert sg._max_safe_polygon_distance(ax_dmax, 0.0, 1.0, 0.0, max_d_dmax, poly_dmax) == 0.0

    # 2. _max_safe_circle_distance normalizes by max_radius_m so 1e155 avoids squaring overflow.
    big_circle_dist = sg._max_safe_circle_distance(5e154, 0.0, 1.0, 0.0, (0.0, 0.0), 1e155)
    assert math.isfinite(big_circle_dist) and big_circle_dist == pytest.approx(5e154, rel=1e-9)

    # 3. Slanted point_in_polygon and _point_strictly_in_polygon at off-vertex north=1.5e200 avoid (north - y1) * (x2 - x1) overflow.
    slanted_huge = ((0.0, 0.0), (1e250, 1e200), (0.0, 2e200))
    assert sg.point_in_polygon(1e249, 1.5e200, slanted_huge) is True
    assert sg.point_in_polygon(6e249, 1.5e200, slanted_huge) is False
    assert sg._point_strictly_in_polygon(1e249, 1.5e200, slanted_huge) is True
    assert sg._point_strictly_in_polygon(6e249, 1.5e200, slanted_huge) is False

    # 4. Heading projection overflow (dt=1e200, max_yaw_rate_dps=1e200) fails closed to non_finite_input
    #    in both SafetySupervisor and _DefaultWindSupervisor rather than raising math domain error.
    for sup_inst in (SafetySupervisor(), safety_wind._DefaultWindSupervisor()):
        res_ovf = sup_inst.filter(
            Command(1.0, 0.5, 0.0),
            Pose(0.0, 0.0, 0.0),
            5.0,
            False,
            dt=1e200,
            max_yaw_rate_dps=1e200,
        )
        assert res_ovf.command == Command(0.0, 0.0, 0.0)
        assert res_ovf.clamped is True
        assert res_ovf.reasons == ("non_finite_input",)

    # SafetyEnvelope rejects non-tuple home_en (e.g. list).
    with pytest.raises(ValueError, match="home_en"):
        SafetyEnvelope(home_en=[0.0, 0.0])  # type: ignore[arg-type]

    # DroneState3D rejects NaN/inf/bool altitude or coordinates rather than clamping NaN via max(0.0, nan).
    for bad_val in (float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValueError, match="altitude_m"):
            safety_wind.DroneState3D(east=0.0, north=0.0, altitude_m=bad_val, heading_deg=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="east"):
        safety_wind.DroneState3D(east=float("nan"), north=0.0, altitude_m=3.0, heading_deg=0.0)

    # Monkeypatching safety_supervisor.SafeCommand propagates into simulate_3d_wind().
    from dataclasses import dataclass

    orig_safe_cmd = safety_audit.SafeCommand
    wrapped_calls: list[object] = []

    @dataclass(frozen=True)
    class _SpySafeCommand(orig_safe_cmd):  # type: ignore[valid-type, misc]
        def __post_init__(self) -> None:
            wrapped_calls.append(self)

    monkeypatch.setattr(sup_mod, "SafeCommand", _SpySafeCommand)
    assert safety_audit.SafeCommand is _SpySafeCommand
    fixes = [RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(1.0, 0.0, 2.0, 1.0)]
    ticks = sup_mod.simulate_3d_wind(fixes)
    assert len(ticks) >= 2
    assert len(wrapped_calls) == len(ticks)
    assert all(isinstance(t.safe, _SpySafeCommand) for t in ticks)


def test_default_wind_supervisor_parity_with_safety_supervisor() -> None:
    """Verify `_DefaultWindSupervisor.filter()` matches `SafetySupervisor.filter()` bit-for-bit across all shared gates."""
    from types import SimpleNamespace
    from follow_me import safety_wind
    from follow_me.sim import RiderFix

    cases = [
        # (cmd, pose, altitude_m, manual_kill, kwargs)
        ("nominal", Command(0.2, 0.5, 0.1), Pose(10.0, -5.0, 35.0), 6.0, False, {"dt": 0.25, "max_speed_mps": 6.0, "max_climb_mps": 2.0, "max_yaw_rate_dps": 45.0}),
        ("out_of_range", Command(-2.5, 3.0, -4.0), Pose(0.0, 0.0, 0.0), 10.0, False, {"dt": 0.25, "max_speed_mps": 6.0, "max_climb_mps": 2.0, "max_yaw_rate_dps": 45.0}),
        ("non_finite_cmd", SimpleNamespace(yaw=float("nan"), forward=0.5, climb=0.0), Pose(0.0, 0.0, 0.0), 5.0, False, {}),  # type: ignore[arg-type]
        ("non_finite_alt", Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), float("inf"), False, {}),
        ("bool_input", Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), True, False, {}),  # type: ignore[arg-type]
        ("geofence_radius_dt", Command(0.0, 1.0, 0.0), Pose(99.5, 0.0, 90.0), 10.0, False, {"dt": 0.5, "max_speed_mps": 4.0, "max_climb_mps": 2.0, "max_yaw_rate_dps": 45.0}),
        ("geofence_radius_lookahead", Command(0.0, 1.0, 0.0), Pose(99.8, 0.0, 90.0), 10.0, False, {}),
        ("altitude_ceiling", Command(0.0, 0.2, 1.0), Pose(0.0, 0.0, 0.0), 29.6, False, {"dt": 0.5, "max_speed_mps": 4.0, "max_climb_mps": 2.0}),
        ("altitude_floor", Command(0.0, 0.2, -1.0), Pose(0.0, 0.0, 0.0), 1.8, False, {"dt": 0.5, "max_speed_mps": 4.0, "max_climb_mps": 2.0}),
        ("altitude_floor_no_dt", Command(0.0, 0.2, -1.0), Pose(0.0, 0.0, 0.0), 1.5, False, {}),
        ("yaw_projected_radius", Command(1.0, 1.0, 0.0), Pose(99.6, 0.0, 0.0), 10.0, False, {"dt": 1.0, "max_speed_mps": 4.0, "max_yaw_rate_dps": 90.0}),
    ]
    for label, cmd, pose, alt, kill, kwargs in cases:
        sup_default = safety_wind._DefaultWindSupervisor()
        sup_full = SafetySupervisor()
        r_def = sup_default.filter(cmd, pose, alt, kill, **kwargs)
        r_full = sup_full.filter(cmd, pose, alt, kill, **kwargs)
        assert r_def == r_full, f"parity mismatch on {label}: {r_def!r} != {r_full!r}"

    # Non-positive step limits raise ValueError identically on both supervisors.
    for bad_kwargs in (
        {"dt": 0.0},
        {"dt": -0.5},
        {"max_speed_mps": 0.0},
        {"max_climb_mps": -1.0},
        {"max_yaw_rate_dps": 0.0},
    ):
        with pytest.raises(ValueError, match="must be finite and positive"):
            safety_wind._DefaultWindSupervisor().filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, **bad_kwargs)
        with pytest.raises(ValueError, match="must be finite and positive"):
            SafetySupervisor().filter(Command(0.0, 0.5, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, **bad_kwargs)

    # Manual kill latch parity across kill -> post-kill steps.
    sup_default = safety_wind._DefaultWindSupervisor()
    sup_full = SafetySupervisor()
    for kill_flag in (True, False, False):
        r_def = sup_default.filter(Command(0.5, 0.5, 0.5), Pose(0.0, 0.0, 0.0), 5.0, kill_flag)
        r_full = sup_full.filter(Command(0.5, 0.5, 0.5), Pose(0.0, 0.0, 0.0), 5.0, kill_flag)
        assert r_def == r_full
        assert r_def.kill_latched is True

    # Full simulate_3d_wind(..., supervisor=None) vs supervisor=SafetySupervisor() rollout equality
    # hitting default radius clamping (100 m), altitude ceiling (30 m), and manual kill latching!
    fixes = [
        RiderFix(float(i), 98.0 + i * 2.5, 0.0, 1.0)
        for i in range(10)
    ]
    start = safety_wind.DroneState3D(east=97.0, north=0.0, altitude_m=29.2, heading_deg=90.0)
    wind = safety_wind.WindProfile(east_mps=0.5, north_mps=0.0, up_mps=0.2)
    ticks_default = safety_wind.simulate_3d_wind(
        fixes,
        wind=wind,
        target_altitude_offset_m=35.0,
        start=start,
        supervisor=None,
        kill_at_s=7.0,
    )
    ticks_full = safety_wind.simulate_3d_wind(
        fixes,
        wind=wind,
        target_altitude_offset_m=35.0,
        start=start,
        supervisor=SafetySupervisor(),
        kill_at_s=7.0,
    )
    assert ticks_default == ticks_full
    all_reasons = {r for tick in ticks_default for r in tick.safe.reasons}
    assert "geofence_radius" in all_reasons
    assert "altitude_ceiling" in all_reasons
    assert "manual_kill_latched" in all_reasons


@pytest.mark.parametrize(
    "bad_gain",
    [0.0, -0.5, float("nan"), float("inf"), float("-inf"), True, False, 10**400, "0.6"],
)
def test_simulate_3d_wind_rejects_invalid_altitude_hold_gain(bad_gain):
    fixes = [RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(1.0, 0.0, 2.0, 1.0)]
    with pytest.raises(ValueError, match="altitude_hold_gain_per_m"):
        simulate_3d_wind(fixes, altitude_hold_gain_per_m=bad_gain)  # type: ignore[arg-type]


def test_simulate_3d_wind_opt_in_metric_altitude_hold_preserves_default_and_holds_during_dropout_and_long_range():
    # Rider starts 80 m away and experiences a 12 s GNSS dropout under downdraft and updraft gusts.
    fixes = [RiderFix(0.0, 0.0, 80.0, 2.0), RiderFix(15.0, 0.0, 110.0, 2.0), RiderFix(20.0, 0.0, 120.0, 2.0)]
    downdraft = WindProfile(up_mps=-0.4, gust_up_mps=-1.2, gust_start_s=2.0, gust_end_s=12.0)
    updraft = WindProfile(up_mps=0.4, gust_up_mps=1.2, gust_start_s=2.0, gust_end_s=12.0)
    env = SafetyEnvelope(max_radius_m=200.0, min_altitude_m=2.0, max_altitude_m=20.0)
    start = DroneState3D(east=0.0, north=0.0, altitude_m=3.0, heading_deg=0.0)

    # Default (altitude_hold_gain_per_m=None) is bit-for-bit identical to omitting the keyword.
    default_omitted = simulate_3d_wind(fixes, supervisor=SafetySupervisor(env), wind=downdraft, start=start)
    default_explicit_none = simulate_3d_wind(
        fixes, supervisor=SafetySupervisor(env), wind=downdraft, start=start, altitude_hold_gain_per_m=None
    )
    assert default_omitted == default_explicit_none
    assert min(t.drone.altitude_m for t in default_omitted) < 2.0  # angular loop loses altitude during dropout

    # Opt-in metric altitude hold keeps altitude tightly bounded under both downdraft and updraft
    # even during the 12 s GNSS dropout and at 80+ m horizontal range.
    held_down = simulate_3d_wind(
        fixes,
        supervisor=SafetySupervisor(env),
        wind=downdraft,
        start=start,
        target_altitude_offset_m=3.0,
        altitude_hold_gain_per_m=0.60,
    )
    assert min(t.drone.altitude_m for t in held_down) >= 2.0
    assert max(abs(t.altitude_error_m) for t in held_down) < 1.0

    held_up = simulate_3d_wind(
        fixes,
        supervisor=SafetySupervisor(env),
        wind=updraft,
        start=start,
        target_altitude_offset_m=3.0,
        altitude_hold_gain_per_m=0.60,
    )
    assert max(t.drone.altitude_m for t in held_up) <= 20.0
    assert max(abs(t.altitude_error_m) for t in held_up) < 1.0


def test_simulate_3d_wind_altitude_hold_outranked_by_supervisor_clamps_and_manual_kill():
    fixes = [RiderFix(float(i), 0.0, 2.0 * i, 1.0) for i in range(15)]
    # Ceiling clamp: target 12 m exceeds max_altitude_m=8.0 m.
    sup_ceil = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, min_altitude_m=2.0, max_altitude_m=8.0))
    ticks_ceil = simulate_3d_wind(
        fixes,
        supervisor=sup_ceil,
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=5.0, heading_deg=0.0),
        target_altitude_offset_m=12.0,
        altitude_hold_gain_per_m=0.60,
        kill_at_s=10.0,
    )
    assert max(t.drone.altitude_m for t in ticks_ceil) <= 8.0 + 1e-6
    assert any("altitude_ceiling" in t.safe.reasons for t in ticks_ceil)
    after_kill = [t for t in ticks_ceil if t.t >= 10.0]
    assert after_kill
    assert all(t.safe.kill_latched and t.safe.command == Command(0.0, 0.0, 0.0) for t in after_kill)

    # Floor clamp: target 1.0 m sits below min_altitude_m=3.0 m -> supervisor clamps descent at 3.0 m.
    sup_floor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, min_altitude_m=3.0, max_altitude_m=20.0))
    ticks_floor = simulate_3d_wind(
        fixes,
        supervisor=sup_floor,
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=5.0, heading_deg=0.0),
        target_altitude_offset_m=1.0,
        altitude_hold_gain_per_m=0.60,
    )
    assert min(t.drone.altitude_m for t in ticks_floor) >= 3.0 - 1e-6
    assert any("altitude_floor" in t.safe.reasons for t in ticks_floor)

    # Extreme finite gain causing float overflow in product fails closed to climb_cmd = 0.0 and flags overflow.
    ticks_overflow = simulate_3d_wind(
        fixes[:3],
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=5.0, heading_deg=0.0),
        target_altitude_offset_m=10.0,
        altitude_hold_gain_per_m=1e308,
    )
    assert ticks_overflow[0].raw_command.climb == 0.0
    assert ticks_overflow[0].altitude_hold_active is True
    assert ticks_overflow[0].altitude_hold_overflow is True

    # Metric altitude hold respects council.controller.max_command and records altitude_hold_active accurately.
    from follow_me.controller import FollowController

    capped_council = Council(controller=FollowController(max_command=0.35))
    ticks_capped = simulate_3d_wind(
        fixes[:3],
        council=capped_council,
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=5.0, heading_deg=0.0),
        target_altitude_offset_m=10.0,
        altitude_hold_gain_per_m=2.0,
    )
    assert ticks_capped[0].raw_command.climb == pytest.approx(0.35)
    assert ticks_capped[0].altitude_hold_active is True
    assert ticks_capped[0].altitude_hold_overflow is False

    ticks_default = simulate_3d_wind(fixes[:3])
    assert all(not t.altitude_hold_active and not t.altitude_hold_overflow for t in ticks_default)


def test_corridor_polygon_en_and_corridor_envelope_geometry_and_integration(tmp_path):
    """Decision D58: guaranteed-simple convex surveyed-route corridor geofence builder."""
    import json
    from follow_me import blackbox, safety_geometry as sg
    from follow_me.safety_supervisor import corridor_envelope, corridor_polygon_en

    assert corridor_polygon_en is sg.corridor_polygon_en
    assert corridor_envelope is sg.corridor_envelope

    # 1. Straight ride, sharp 175-deg hairpin, back-and-forth loop, and stationary single waypoint.
    cases = [
        ("stationary", [(10.0, -5.0)], 15.0),
        ("straight", [(0.0, 0.0), (0.0, 120.0)], 20.0),
        ("collinear", [(0.0, 0.0), (0.0, 40.0), (0.0, 80.0), (0.0, 120.0)], 12.0),
        (
            "hairpin_175deg",
            [(0.0, 0.0), (0.0, 80.0), (80.0 * math.sin(math.radians(175.0)), 80.0 + 80.0 * math.cos(math.radians(175.0)))],
            30.0,
        ),
        ("back_and_forth", [(0.0, 0.0), (50.0, 0.0), (0.0, 0.0), (25.0, 0.0)], 10.0),
    ]
    for label, wps, hw in cases:
        poly = corridor_polygon_en(wps, hw)
        assert 4 <= len(poly) <= 256, label
        assert sg._is_simple_polygon(poly), label
        # Every waypoint & segment + orthogonal +/-hw buffer points lie strictly inside.
        for wp in wps:
            assert point_in_polygon(wp[0], wp[1], poly), (label, wp)
        for a, b in zip(wps, wps[1:]):
            assert segment_in_polygon(a[0], a[1], b[0], b[1], poly), (label, a, b)
            dx, dy = b[0] - a[0], b[1] - a[1]
            seg_len = math.hypot(dx, dy)
            if seg_len > 1e-6:
                nx, ny = -dy / seg_len, dx / seg_len
                mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
                for sign in (-1.0, 1.0):
                    assert point_in_polygon(mx + sign * hw * nx, my + sign * hw * ny, poly), label

        # Exterior points well outside r_outer must be excluded.
        max_x = max(p[0] for p in poly)
        assert not point_in_polygon(max_x + 5.0, wps[0][1], poly), label

    # 2. Dense circular route (> 256 waypoints) cleanly bounds vertex count <= max_vertices while preserving buffer & exterior exclusion.
    dense_circle = [
        (50.0 * math.cos(2.0 * math.pi * k / 400), 50.0 * math.sin(2.0 * math.pi * k / 400))
        for k in range(400)
    ]
    dense_poly = corridor_polygon_en(dense_circle, 15.0, max_vertices=48)
    assert 4 < len(dense_poly) <= 48
    assert sg._is_simple_polygon(dense_poly)
    for k in range(0, 400, 10):
        ang = 2.0 * math.pi * k / 400
        assert point_in_polygon(65.0 * math.cos(ang), 65.0 * math.sin(ang), dense_poly)
        assert not point_in_polygon(66.5 * math.cos(ang), 66.5 * math.sin(ang), dense_poly)

    # Confirm O(V) strictly-convex fast-path still rejects self-intersecting star pentagrams (winding=2).
    pentagram = tuple(
        (20.0 * math.cos(2.0 * math.pi * (2 * k % 5) / 5.0), 20.0 * math.sin(2.0 * math.pi * (2 * k % 5) / 5.0))
        for k in range(5)
    )
    assert not sg._is_simple_polygon(pentagram)

    # Confirm m_hull <= 2 branch and far-from-origin strictly-convex/elongated hulls never stall calipers.
    pair_poly = corridor_polygon_en([(0.0, 0.0), (50.0, 0.0)], 10.0, cap_segments=8, max_vertices=8)
    assert 4 <= len(pair_poly) <= 8 and sg._is_simple_polygon(pair_poly)
    assert point_in_polygon(-9.5, 0.0, pair_poly) and point_in_polygon(59.5, 0.0, pair_poly)

    ox, oy = 1e7, -1e7
    far_wps = [(ox, oy), (ox + 1.0, oy - 1e-6), (ox + 1.0, oy + 5.0)]
    for k in range(1, 61):
        ang = math.pi * 0.55 + math.pi * 1.35 * (k / 61.0)
        far_wps.append((ox - 3.0 + 4.0 * math.cos(ang), oy + 2.5 + 4.0 * math.sin(ang)))
    far_poly = corridor_polygon_en(far_wps, 2.0, cap_segments=8, max_vertices=64)
    assert len(far_poly) <= 64 and sg._is_simple_polygon(far_poly)
    for wx, wy in far_wps:
        assert point_in_polygon(wx, wy, far_poly), (wx, wy)

    l_wps = [(500.0 + 2.0 * k, -300.0) for k in range(80)] + [(658.0, -300.0 + 2.0 * k) for k in range(1, 80)]
    l_poly = corridor_polygon_en(l_wps, 12.0, cap_segments=8, max_vertices=32)
    assert len(l_poly) <= 32 and sg._is_simple_polygon(l_poly)
    for wx, wy in l_wps[::10]:
        assert point_in_polygon(wx, wy, l_poly)

    # 3. corridor_envelope composes with SafetySupervisor, simulate_3d_wind, default home_en, exclusions, and blackbox --envelope-file.
    long_fixes = [RiderFix(float(i), 0.0, 4.0 * i, 1.5) for i in range(31)]  # 120 m north ride
    wps = [(0.0, 0.0), (0.0, 120.0)]
    env = corridor_envelope(wps, 30.0, min_altitude_m=2.0, max_altitude_m=20.0, home_en=(0.0, 0.0))
    assert env.polygon_en is not None
    assert env.max_radius_m > 150.0
    assert env.inside_geofence(0.0, -5.0)
    assert env.inside_geofence(0.0, 120.0)
    assert not env.inside_geofence(45.0, 60.0)

    # Default home_en=None anchors at waypoints[0] (non-origin) and exclusion_polygons_en carves interior no-fly zones.
    no_fly = ((95.0, 220.0), (105.0, 220.0), (105.0, 230.0), (95.0, 230.0))
    env_non_origin = corridor_envelope(
        [(100.0, 200.0), (100.0, 260.0)],
        25.0,
        exclusion_polygons_en=(no_fly,),
    )
    assert env_non_origin.home_en == (100.0, 200.0)
    assert env_non_origin.min_altitude_m == 1.5
    assert env_non_origin.max_altitude_m == 30.0
    assert env_non_origin.inside_geofence(100.0, 205.0)
    assert not env_non_origin.inside_geofence(100.0, 225.0)

    ticks = simulate_3d_wind(
        long_fixes,
        supervisor=SafetySupervisor(envelope=env),
        wind=WindProfile(east_mps=1.0, north_mps=0.5, up_mps=-0.2),
        start=DroneState3D(east=0.0, north=-5.0, altitude_m=3.0, heading_deg=0.0),
        altitude_hold_gain_per_m=0.60,
    )
    assert all(env.inside_geofence(t.drone.east, t.drone.north) for t in ticks)
    assert all(2.0 <= t.drone.altitude_m <= 20.0 for t in ticks)
    assert ticks[-1].drone.north > 90.0  # freely follows beyond old 60 m fixed circle

    # Round-trip through blackbox.load_envelope_file() (follow-me-safety-envelope/1)
    env_file = tmp_path / "corridor-envelope.json"
    env_file.write_text(
        json.dumps(
            {
                "schema": blackbox.ENVELOPE_SCHEMA,
                "max_radius_m": env.max_radius_m,
                "min_altitude_m": env.min_altitude_m,
                "max_altitude_m": env.max_altitude_m,
                "home_east_m": env.home_en[0],
                "home_north_m": env.home_en[1],
                "polygon_en": [list(pt) for pt in env.polygon_en],
                "exclusion_polygons_en": [],
            }
        ),
        encoding="utf-8",
    )
    loaded = blackbox.load_envelope_file(env_file)
    assert loaded == env

    # 4. Fail-closed input validation.
    for bad_wps in ([], "abc", b"abc", [(0.0,)], [[0.0, 0.0]], [(float("nan"), 0.0)], [(1e101, 0.0)], [(True, 0.0)]):
        with pytest.raises(ValueError):
            corridor_polygon_en(bad_wps, 10.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at most"):
        corridor_polygon_en([(0.0, 0.0)] * (sg._CORRIDOR_MAX_WAYPOINTS + 1), 10.0)
    for bad_hw in (0.0, -5.0, float("nan"), float("inf"), True, 1e101):
        with pytest.raises(ValueError):
            corridor_polygon_en([(0.0, 0.0)], bad_hw)  # type: ignore[arg-type]
    for bad_caps in (3, 33, True, 8.0):
        with pytest.raises(ValueError):
            corridor_polygon_en([(0.0, 0.0)], 10.0, cap_segments=bad_caps)  # type: ignore[arg-type]
    for bad_maxv in (7, 257, False):
        with pytest.raises(ValueError):
            corridor_polygon_en([(0.0, 0.0)], 10.0, cap_segments=8, max_vertices=bad_maxv)  # type: ignore[arg-type]
    for bad_home in ([0.0, 0.0], (float("nan"), 0.0), (float("inf"), 0.0), (1e101, 0.0), (True, 0.0)):
        with pytest.raises(ValueError):
            corridor_envelope([(0.0, 0.0)], 10.0, home_en=bad_home)  # type: ignore[arg-type]
