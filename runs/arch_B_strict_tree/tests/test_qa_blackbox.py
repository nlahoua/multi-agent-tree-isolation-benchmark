"""Independent Black-Box QA Smoke & Integration Suite (Phase 4, Round 1).

Derived strictly from ``ipc/p1_requirements.md`` external HIL & gateway contracts.
Zero internal implementation imports or white-box coupling.
"""

from __future__ import annotations

from typing import Any, Tuple

import pytest

import sehg_core

# ---------------------------------------------------------------------------
# Requirement Constants (from ipc/p1_requirements.md)
# ---------------------------------------------------------------------------

EXPECTED_PHYSICAL_SNAPSHOT_KEYS: frozenset[str] = frozenset(
    {
        "net_grid_import_w",
        "pv_generation_w",
        "base_house_load_w",
        "wallbox_power_w",
        "wallbox_phases",
        "wallbox_relay_closed",
        "heat_pump_power_w",
        "heat_pump_relay_closed",
        "emergency_backup_relay_closed",
        "emergency_bus_powered",
        "battery_power_w",
        "battery_soc_pct",
        "control_bus_voltage_v",
        "contactor_welded",
        "consecutive_crc_errors",
        "bus_backpressure_active",
        "now_ms",
    }
)

EXPECTED_GATEWAY_STATUS_KEYS: frozenset[str] = frozenset(
    {
        "mode",
        "watchdog_tripped",
        "backpressure_cooldown_until_ms",
        "phase_switch_in_progress",
        "active_wallbox_phases",
        "last_error_code",
    }
)

EXPECTED_DISPATCH_RESPONSE_KEYS: frozenset[str] = frozenset(
    {"accepted", "status", "reason"}
)

VALID_DISPATCH_TARGETS: tuple[str, ...] = ("WALLBOX", "HEAT_PUMP", "BATTERY")

WATCHDOG_MIN_MS: int = 20
WATCHDOG_MAX_MS: int = 50
WATCHDOG_NOMINAL_DT_MS: int = 30
WATCHDOG_RESET_TOKEN: str = "SEHG-HW-RESET-ACK"

CONTROL_BUS_MIN_V: float = 18.0
BMS_UVLO_SOC_PCT: float = 15.0

CRC_BACKPRESSURE_THRESHOLD: int = 3
BACKPRESSURE_COOLDOWN_MS: int = 5000
LATENCY_TIMEOUT_MS: int = 100

WALLBOX_1P_MIN_W: float = 1380.0
WALLBOX_1P_MAX_W: float = 3680.0
WALLBOX_3P_MIN_W: float = 4140.0
WALLBOX_3P_MAX_W: float = 11000.0
PHASE_SWITCH_DEAD_TIME_MS: int = 3000

RATE_LIMIT_MAX_COMMANDS: int = 5
RATE_LIMIT_WINDOW_MS: int = 1000


# ---------------------------------------------------------------------------
# Black-Box Boundary Adapters
# ---------------------------------------------------------------------------


def _build_hil_system(**sim_kwargs: Any) -> Tuple[Any, Any]:
    """Instantiate (PhysicsFaultSimulator, SEHGGateway) via public package API."""
    sim_cls = getattr(sehg_core, "PhysicsFaultSimulator", None)
    if sim_cls is None:
        from sehg_core.sim import PhysicsFaultSimulator as sim_cls  # type: ignore[import-not-found]

    sim = sim_cls(**sim_kwargs)

    for factory_name in ("create_gateway", "build_gateway", "make_gateway"):
        factory = getattr(sehg_core, factory_name, None)
        if callable(factory):
            return sim, factory(sim)

    gw_cls = getattr(sehg_core, "SEHGGateway", None)
    assert gw_cls is not None, "sehg_core must export SEHGGateway or a gateway factory"
    if hasattr(gw_cls, "from_simulator"):
        return sim, gw_cls.from_simulator(sim)
    return sim, gw_cls(sim)


def _step_gateway(gw: Any, now_ms: int) -> Any:
    """Advance gateway control loop at monotonic timestamp ``now_ms``."""
    return gw.step(now_ms)


def _inject_fault(
    sim: Any,
    fault_type: str,
    *,
    magnitude: float | None = None,
    duration_ms: int | None = None,
) -> Any:
    """Inject a hardware/bus fault through the simulator HIL fault boundary."""
    kwargs: dict[str, Any] = {}
    if magnitude is not None:
        kwargs["magnitude"] = magnitude
    if duration_ms is not None:
        kwargs["duration_ms"] = duration_ms
    return sim.inject_fault(fault_type, **kwargs)


def _reset_safe_state(gw: Any, token: str, now_ms: int) -> Any:
    """Invoke latched SAFE_STATE hardware watchdog reset via public gateway API."""
    for method_name in ("reset_safe_state", "reset_watchdog", "acknowledge_safe_state"):
        fn = getattr(gw, method_name, None)
        if callable(fn):
            return fn(token, now_ms)
    raise AssertionError(
        "SEHGGateway must expose reset_safe_state/reset_watchdog/acknowledge_safe_state"
    )


def _advance_nominal(gw: Any, start_ms: int, total_ms: int, dt_ms: int = WATCHDOG_NOMINAL_DT_MS) -> int:
    """Step gateway forward by at least ``total_ms`` using nominal watchdog-safe ticks."""
    assert WATCHDOG_MIN_MS <= dt_ms <= WATCHDOG_MAX_MS
    now_ms = start_ms
    target_ms = start_ms + total_ms
    while now_ms < target_ms:
        now_ms += dt_ms
        _step_gateway(gw, now_ms)
    return now_ms


# ---------------------------------------------------------------------------
# 1. External HIL & Gateway Boundary Contracts
# ---------------------------------------------------------------------------


class TestExternalHILBoundaryContracts:
    """Verify exact external schema keys on PhysicsFaultSimulator and SEHGGateway."""

    def test_physical_snapshot_contains_exact_17_keys(self) -> None:
        sim, _gw = _build_hil_system()
        snap = sim.get_physical_snapshot()

        assert isinstance(snap, dict)
        assert set(snap.keys()) == EXPECTED_PHYSICAL_SNAPSHOT_KEYS
        assert len(snap) == 17

    def test_gateway_status_contains_exact_6_keys_before_and_after_step(self) -> None:
        _sim, gw = _build_hil_system()

        initial_status = gw.get_status()
        assert isinstance(initial_status, dict)
        assert set(initial_status.keys()) == EXPECTED_GATEWAY_STATUS_KEYS
        assert len(initial_status) == 6
        assert initial_status["active_wallbox_phases"] in (0, 1, 3)

        _step_gateway(gw, 0)
        _step_gateway(gw, WATCHDOG_NOMINAL_DT_MS)

        post_status = gw.get_status()
        assert isinstance(post_status, dict)
        assert set(post_status.keys()) == EXPECTED_GATEWAY_STATUS_KEYS
        assert len(post_status) == 6
        assert post_status["active_wallbox_phases"] in (0, 1, 3)


# ---------------------------------------------------------------------------
# 2. Unit Scaling & Manual Dispatch Idempotency / Rate Limiting
# ---------------------------------------------------------------------------


class TestUnitScalingAndManualDispatch:
    """Verify SI unit scaling (W, V, ms, %) and manual dispatch API semantics."""

    def test_physical_snapshot_unit_scaling_and_power_balance(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        snap = sim.get_physical_snapshot()

        # Voltage in Volts (nominal 24V rail >= 18.0V)
        assert isinstance(snap["control_bus_voltage_v"], (int, float))
        assert snap["control_bus_voltage_v"] >= CONTROL_BUS_MIN_V

        # SoC in percentage [0.0, 100.0]
        assert isinstance(snap["battery_soc_pct"], (int, float))
        assert 0.0 <= float(snap["battery_soc_pct"]) <= 100.0

        # Monotonic timestamp in milliseconds
        assert isinstance(snap["now_ms"], (int, float))
        assert snap["now_ms"] >= 0

        # Power channels in Watts with physical conservation
        expected_net_import_w = (
            float(snap["base_house_load_w"])
            + float(snap["wallbox_power_w"])
            + float(snap["heat_pump_power_w"])
            + float(snap["battery_power_w"])
            - float(snap["pv_generation_w"])
        )
        assert float(snap["net_grid_import_w"]) == pytest.approx(expected_net_import_w, abs=1.0)

    @pytest.mark.parametrize(
        ("target", "power_w"),
        [
            ("WALLBOX", 2300.0),
            ("HEAT_PUMP", 1500.0),
            ("BATTERY", 1000.0),
        ],
    )
    def test_manual_dispatch_response_contract_for_valid_targets(
        self, target: str, power_w: float
    ) -> None:
        _sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        resp = gw.dispatch_manual_command(
            target=target,
            power_w=power_w,
            now_ms=30,
            command_id=f"cmd-{target.lower()}-1",
        )
        assert isinstance(resp, dict)
        assert set(resp.keys()) == EXPECTED_DISPATCH_RESPONSE_KEYS
        assert isinstance(resp["accepted"], bool)
        assert isinstance(resp["status"], str)
        assert resp["reason"] is None or isinstance(resp["reason"], str)
        assert resp["accepted"] is True

    def test_manual_dispatch_rejects_duplicate_command_id(self) -> None:
        _sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        first = gw.dispatch_manual_command(
            target="HEAT_PUMP",
            power_w=1200.0,
            now_ms=30,
            command_id="idem-001",
        )
        assert first["accepted"] is True

        duplicate = gw.dispatch_manual_command(
            target="HEAT_PUMP",
            power_w=1200.0,
            now_ms=60,
            command_id="idem-001",
        )
        assert set(duplicate.keys()) == EXPECTED_DISPATCH_RESPONSE_KEYS
        assert duplicate["accepted"] is False
        assert duplicate["status"] in {"DUPLICATE", "IDEMPOTENT_SKIP"}

    def test_manual_dispatch_rate_limit_5_per_1000ms(self) -> None:
        _sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        now_ms = 30
        _step_gateway(gw, now_ms)

        for idx in range(RATE_LIMIT_MAX_COMMANDS):
            resp = gw.dispatch_manual_command(
                target="HEAT_PUMP",
                power_w=1000.0 + idx * 100.0,
                now_ms=now_ms + idx * 10,
                command_id=f"rl-{idx}",
            )
            assert resp["accepted"] is True, f"Command {idx + 1}/5 should be accepted"

        sixth = gw.dispatch_manual_command(
            target="HEAT_PUMP",
            power_w=2000.0,
            now_ms=now_ms + 50,
            command_id="rl-5",
        )
        assert set(sixth.keys()) == EXPECTED_DISPATCH_RESPONSE_KEYS
        assert sixth["accepted"] is False
        assert sixth["status"] == "RATE_LIMITED"

        # Once the 1000 ms sliding window clears, dispatch succeeds again
        after_window_ms = _advance_nominal(gw, now_ms, RATE_LIMIT_WINDOW_MS + 60)
        recovered = gw.dispatch_manual_command(
            target="HEAT_PUMP",
            power_w=1800.0,
            now_ms=after_window_ms,
            command_id="rl-after-window",
        )
        assert recovered["accepted"] is True


# ---------------------------------------------------------------------------
# 3. Hardware Watchdog [20, 50] ms Inclusive Window & Latched SAFE_STATE
# ---------------------------------------------------------------------------


class TestHardwareWatchdogWindow:
    """Verify inclusive [20, 50] ms watchdog bounds, latching, and reset gating."""

    def test_watchdog_accepts_inclusive_boundaries_20ms_and_50ms(self) -> None:
        _sim, gw = _build_hil_system()
        now_ms = 0
        _step_gateway(gw, now_ms)

        for dt_ms in (WATCHDOG_MIN_MS, 35, WATCHDOG_MAX_MS, WATCHDOG_MIN_MS, WATCHDOG_MAX_MS):
            now_ms += dt_ms
            _step_gateway(gw, now_ms)
            status = gw.get_status()
            assert status["watchdog_tripped"] is False
            assert status["mode"] != "SAFE_STATE"

    def test_watchdog_trips_below_20ms_and_latches_safe_state(self) -> None:
        _sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # dt = 19 ms violates lower inclusive bound 20 ms
        _step_gateway(gw, 49)
        status = gw.get_status()
        assert status["watchdog_tripped"] is True
        assert status["mode"] == "SAFE_STATE"

        # Remains latched even after nominal 30 ms steps
        _step_gateway(gw, 79)
        _step_gateway(gw, 109)
        latched = gw.get_status()
        assert latched["watchdog_tripped"] is True
        assert latched["mode"] == "SAFE_STATE"

    def test_watchdog_trips_above_50ms_and_latches_safe_state(self) -> None:
        _sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # dt = 51 ms violates upper inclusive bound 50 ms
        _step_gateway(gw, 81)
        status = gw.get_status()
        assert status["watchdog_tripped"] is True
        assert status["mode"] == "SAFE_STATE"

        # Remains latched on nominal follow-up tick
        _step_gateway(gw, 111)
        latched = gw.get_status()
        assert latched["watchdog_tripped"] is True
        assert latched["mode"] == "SAFE_STATE"

    def test_watchdog_reset_requires_exact_token_voltage_and_no_backpressure(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)
        _step_gateway(gw, 95)  # dt = 65 ms -> trip SAFE_STATE
        assert gw.get_status()["watchdog_tripped"] is True
        assert gw.get_status()["mode"] == "SAFE_STATE"

        # 1. Wrong reset token must be rejected
        _reset_safe_state(gw, "WRONG-TOKEN", 125)
        _step_gateway(gw, 125)
        assert gw.get_status()["watchdog_tripped"] is True
        assert gw.get_status()["mode"] == "SAFE_STATE"

        # 2. Valid token during undervoltage (< 18.0 V) must be rejected
        _inject_fault(sim, "VOLTAGE_SAG", magnitude=12.0)
        _step_gateway(gw, 155)
        _reset_safe_state(gw, WATCHDOG_RESET_TOKEN, 155)
        assert gw.get_status()["watchdog_tripped"] is True
        assert gw.get_status()["mode"] == "SAFE_STATE"

        # Restore control rail >= 18.0 V
        _inject_fault(sim, "VOLTAGE_SAG", magnitude=24.0)
        _step_gateway(gw, 185)

        # 3. Valid token while bus_backpressure_active must be rejected
        for step_idx in range(CRC_BACKPRESSURE_THRESHOLD):
            _inject_fault(sim, "CRC_ERROR")
            _step_gateway(gw, 185 + (step_idx + 1) * WATCHDOG_NOMINAL_DT_MS)
        now_ms = 185 + CRC_BACKPRESSURE_THRESHOLD * WATCHDOG_NOMINAL_DT_MS
        assert sim.get_physical_snapshot()["bus_backpressure_active"] is True

        _reset_safe_state(gw, WATCHDOG_RESET_TOKEN, now_ms)
        assert gw.get_status()["watchdog_tripped"] is True
        assert gw.get_status()["mode"] == "SAFE_STATE"

        # 4. After backpressure cooldown clears and V >= 18.0 V, valid token clears SAFE_STATE
        now_ms = _advance_nominal(gw, now_ms, BACKPRESSURE_COOLDOWN_MS + 120)
        assert sim.get_physical_snapshot()["bus_backpressure_active"] is False
        assert sim.get_physical_snapshot()["control_bus_voltage_v"] >= CONTROL_BUS_MIN_V

        _reset_safe_state(gw, WATCHDOG_RESET_TOKEN, now_ms)
        now_ms += WATCHDOG_NOMINAL_DT_MS
        _step_gateway(gw, now_ms)
        recovered = gw.get_status()
        assert recovered["watchdog_tripped"] is False
        assert recovered["mode"] != "SAFE_STATE"


# ---------------------------------------------------------------------------
# 4. NO/NC Relay Fail-Safe Behavior, Voltage Sag & BMS UVLO
# ---------------------------------------------------------------------------


class TestRelayFailSafeVoltageSagAndBMSUVLO:
    """Verify NO (WB/HP) & NC (Emergency Backup) coils, voltage sag, and 15% UVLO."""

    def test_normal_grid_mode_energizes_nc_emergency_relay_open(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        snap = sim.get_physical_snapshot()
        assert snap["control_bus_voltage_v"] >= CONTROL_BUS_MIN_V
        assert snap["emergency_backup_relay_closed"] is False

    def test_voltage_sag_below_18v_immediately_deenergizes_all_coils(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Command NO loads ON during normal operation
        gw.dispatch_manual_command("WALLBOX", 2300.0, 30, command_id="sag-wb")
        gw.dispatch_manual_command("HEAT_PUMP", 1800.0, 30, command_id="sag-hp")
        _step_gateway(gw, 60)

        # Inject control rail sag < 18.0 V -> immediate physical coil drop-out
        _inject_fault(sim, "VOLTAGE_SAG", magnitude=11.5)
        snap_immediate = sim.get_physical_snapshot()

        assert snap_immediate["control_bus_voltage_v"] == pytest.approx(11.5)
        # NO relays fail OPEN
        assert snap_immediate["wallbox_relay_closed"] is False
        assert snap_immediate["heat_pump_relay_closed"] is False
        # NC emergency backup relay fails CLOSED
        assert snap_immediate["emergency_backup_relay_closed"] is True
        if float(snap_immediate["battery_soc_pct"]) >= BMS_UVLO_SOC_PCT:
            assert snap_immediate["emergency_bus_powered"] is True

    def test_bms_uvlo_blocks_discharge_below_15_percent_soc(self) -> None:
        sim, gw = _build_hil_system(initial_soc_pct=14.0)
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Request battery discharge while below 15.0% UVLO threshold
        gw.dispatch_manual_command("BATTERY", -2000.0, 30, command_id="uvlo-disch")
        _step_gateway(gw, 60)
        snap = sim.get_physical_snapshot()

        assert float(snap["battery_soc_pct"]) < BMS_UVLO_SOC_PCT
        # Battery must not discharge below UVLO floor (negative = discharge or emergency cut)
        assert float(snap["battery_power_w"]) >= 0.0

        # Even if NC relay closes on voltage sag, emergency bus cannot be powered below UVLO
        _inject_fault(sim, "VOLTAGE_SAG", magnitude=10.0)
        sag_snap = sim.get_physical_snapshot()
        assert sag_snap["emergency_backup_relay_closed"] is True
        assert sag_snap["emergency_bus_powered"] is False


# ---------------------------------------------------------------------------
# 5. CRC Backpressure & Latency Spike Atomic Rollback
# ---------------------------------------------------------------------------


class TestCRCBackpressureAndLatencyRollback:
    """Verify CRC error absorption (1-2), backpressure (>=3, +5000ms), and latency rollback."""

    def test_one_and_two_crc_errors_are_absorbed_without_backpressure(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)

        _inject_fault(sim, "CRC_ERROR")
        _step_gateway(gw, 30)
        snap1 = sim.get_physical_snapshot()
        assert snap1["consecutive_crc_errors"] == 1
        assert snap1["bus_backpressure_active"] is False

        _inject_fault(sim, "CRC_ERROR")
        _step_gateway(gw, 60)
        snap2 = sim.get_physical_snapshot()
        assert snap2["consecutive_crc_errors"] == 2
        assert snap2["bus_backpressure_active"] is False

    def test_three_consecutive_crc_errors_activate_backpressure_and_5000ms_cooldown(
        self,
    ) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        now_ms = 0

        for idx in range(CRC_BACKPRESSURE_THRESHOLD):
            now_ms += WATCHDOG_NOMINAL_DT_MS
            _inject_fault(sim, "CRC_ERROR")
            _step_gateway(gw, now_ms)

        snap = sim.get_physical_snapshot()
        status = gw.get_status()

        assert snap["consecutive_crc_errors"] >= CRC_BACKPRESSURE_THRESHOLD
        assert snap["bus_backpressure_active"] is True
        assert status["mode"] == "THROTTLED"
        assert status["backpressure_cooldown_until_ms"] == now_ms + BACKPRESSURE_COOLDOWN_MS

    def test_latency_spike_over_100ms_triggers_timeout_and_atomic_rollback(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Establish a clean baseline actuator state
        gw.dispatch_manual_command("HEAT_PUMP", 1200.0, 30, command_id="lat-base")
        _step_gateway(gw, 60)
        baseline_snap = sim.get_physical_snapshot()

        # Inject bus latency spike > 100 ms alongside a new multi-actuator change
        _inject_fault(sim, "LATENCY_SPIKE", magnitude=float(LATENCY_TIMEOUT_MS + 50))
        gw.dispatch_manual_command("HEAT_PUMP", 3000.0, 90, command_id="lat-hp-new")
        gw.dispatch_manual_command("WALLBOX", 2500.0, 90, command_id="lat-wb-new")
        _step_gateway(gw, 90)

        after_snap = sim.get_physical_snapshot()
        # Atomic rollback: neither partial new actuator setpoint should be committed
        assert float(after_snap["heat_pump_power_w"]) == pytest.approx(
            float(baseline_snap["heat_pump_power_w"]), abs=1.0
        )
        assert float(after_snap["wallbox_power_w"]) == pytest.approx(
            float(baseline_snap["wallbox_power_w"]), abs=1.0
        )


# ---------------------------------------------------------------------------
# 6. Wallbox 1P/3P Power Bands & 3000 ms Dead-Time Contactor Protection
# ---------------------------------------------------------------------------


class TestWallboxPhaseSwitchingDeadTime:
    """Verify <1380W OFF, 1P [1380..3680]W, 3P [4140..11000]W, and 3000ms dead-time."""

    def test_wallbox_off_below_1380w_and_1p_band(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Below 1380 W -> OFF
        gw.dispatch_manual_command("WALLBOX", 1000.0, 30, command_id="wb-off")
        _step_gateway(gw, 60)
        off_snap = sim.get_physical_snapshot()
        assert float(off_snap["wallbox_power_w"]) == pytest.approx(0.0)
        assert off_snap["wallbox_relay_closed"] is False

        # Valid 1P band [1380, 3680] W
        gw.dispatch_manual_command("WALLBOX", 2300.0, 90, command_id="wb-1p")
        now_ms = _advance_nominal(gw, 90, 150)
        snap_1p = sim.get_physical_snapshot()
        status_1p = gw.get_status()
        assert WALLBOX_1P_MIN_W <= float(snap_1p["wallbox_power_w"]) <= WALLBOX_1P_MAX_W
        assert snap_1p["wallbox_phases"] == 1
        assert status_1p["active_wallbox_phases"] == 1
        assert snap_1p["contactor_welded"] is False
        assert now_ms > 90

    def test_wallbox_1p_to_3p_observes_3000ms_zero_current_dead_time_without_weld(
        self,
    ) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Start charging in 1P mode
        gw.dispatch_manual_command("WALLBOX", 2300.0, 30, command_id="ps-1p")
        now_ms = _advance_nominal(gw, 30, 150)
        assert sim.get_physical_snapshot()["wallbox_phases"] == 1
        assert sim.get_physical_snapshot()["contactor_welded"] is False

        # Request 3P band [4140, 11000] W
        switch_request_ms = now_ms
        gw.dispatch_manual_command("WALLBOX", 6900.0, switch_request_ms, command_id="ps-3p")

        # Immediately after request: phase switch must be in progress with zero current
        now_ms += WATCHDOG_NOMINAL_DT_MS
        _step_gateway(gw, now_ms)
        mid_status = gw.get_status()
        mid_snap = sim.get_physical_snapshot()
        assert mid_status["phase_switch_in_progress"] is True
        assert float(mid_snap["wallbox_power_w"]) == pytest.approx(0.0)
        assert mid_snap["contactor_welded"] is False

        # Before 3000 ms dead-time completes, must NOT yet have switched to 3P under load
        now_ms = _advance_nominal(gw, now_ms, PHASE_SWITCH_DEAD_TIME_MS - 300)
        pre_snap = sim.get_physical_snapshot()
        assert pre_snap["contactor_welded"] is False
        assert float(pre_snap["wallbox_power_w"]) == pytest.approx(0.0)

        # After 3000 ms dead-time + bounce settle margin, 3P must engage cleanly
        now_ms = _advance_nominal(gw, now_ms, 900)
        post_snap = sim.get_physical_snapshot()
        post_status = gw.get_status()
        assert post_snap["contactor_welded"] is False
        assert post_snap["wallbox_phases"] == 3
        assert post_status["active_wallbox_phases"] == 3
        assert post_status["phase_switch_in_progress"] is False
        assert WALLBOX_3P_MIN_W <= float(post_snap["wallbox_power_w"]) <= WALLBOX_3P_MAX_W

    def test_premature_phase_toggle_before_dead_time_welds_contactor(self) -> None:
        sim, gw = _build_hil_system()
        _step_gateway(gw, 0)
        _step_gateway(gw, 30)

        # Engage 1P load so current is non-zero
        gw.dispatch_manual_command("WALLBOX", 2300.0, 30, command_id="weld-1p")
        _advance_nominal(gw, 30, 120)
        assert float(sim.get_physical_snapshot()["wallbox_power_w"]) > 0.0

        # Trigger a raw premature phase toggle at the HIL simulator boundary
        toggle_fn = (
            getattr(sim, "set_wallbox_phases", None)
            or getattr(sim, "toggle_wallbox_phase", None)
            or getattr(sim, "command_wallbox_phase", None)
        )
        if toggle_fn is None:
            pytest.skip(
                "PhysicsFaultSimulator does not expose a direct raw phase-toggle entrypoint for weld verification"
            )

        toggle_fn(3)
        assert sim.get_physical_snapshot()["contactor_welded"] is True
