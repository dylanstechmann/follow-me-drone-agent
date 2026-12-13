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
    sup = SafetySupervisor()
    bad = sup.filter(Command(float("nan"), 0.5, 0.0), Pose(0.0, 0.0, 0.0), altitude_m=5.0, manual_kill=False)
    assert bad.clamped is True
    assert bad.command == Command(0.0, 0.0, 0.0)
    assert bad.reasons == ("non_finite_input",)

    # Manual kill still latches even if pose has NaN.
    kill_nan = sup.filter(Command(0.1, 0.1, 0.1), Pose(float("nan"), 0.0, 0.0), altitude_m=5.0, manual_kill=True)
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


def test_supervisor_opt_in_suppress_non_guided_zeroes_only_when_fresh_non_guided():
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

    # Stale autopilot_state does not falsely suppress (freshness is still gated separately).
    adapter.state_fresh = False
    stale_ap = sup.step_adapter(adapter, Command(0.1, 0.5, 0.0))
    assert stale_ap.clamped is False
    assert stale_ap.command == Command(0.1, 0.5, 0.0)

    # Invalid mode type raises ValueError.
    with pytest.raises(ValueError, match="mode"):
        sup.filter(Command(0.0, 0.0, 0.0), Pose(0.0, 0.0, 0.0), 5.0, False, mode="rtl")  # type: ignore[arg-type]
