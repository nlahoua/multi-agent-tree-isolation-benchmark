"""Standalone QA verification test suite for SEHG-Core (Arm A)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

_ARM_ROOT = Path(__file__).resolve().parents[1]
if str(_ARM_ROOT) not in sys.path:
    sys.path.insert(0, str(_ARM_ROOT))

from sehg_core import create_sehg_system
from sehg_core.controller.router import ma_to_amps, mw_to_watts, watts_to_ma, watts_to_mw


def _step_for(
    gw_step_fn: object,
    start_ms: int,
    end_ms: int,
    step_ms: int = 30,
) -> int:
    """Helper to advance the gateway cleanly inside the [20, 50] ms watchdog window."""
    assert callable(gw_step_fn)
    t = start_ms
    while t <= end_ms:
        gw_step_fn(t)
        t += step_ms
    return t - step_ms


def test_priority_order_and_grid_import_cap() -> None:
    """FR-01, FR-02, FR-04: Enforce 11 kW cap, priority hierarchy, and EV disconnect."""
    gw, sim = create_sehg_system(seed=42)
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=4000.0, tariff_zone="NORMAL")
    sim.set_battery_state(soc_pct=15.0)  # At reserve floor -> no discharge assist
    sim.set_load_requests(
        ev_connected=True,
        ev_requested_w=7000.0,
        heat_pump_demand_w=4000.0,
        critical_backup_load_w=500.0,
    )
    gw.step(0)
    snap = sim.get_physical_snapshot()
    # Mandatory = 4500 W, Heat Pump (P3) gets full 4000 W, EV (P4) gets remaining 2500 W (1P)
    assert snap["heat_pump_power_w"] == 4000.0
    assert snap["wallbox_power_w"] == 2500.0
    assert snap["net_grid_import_w"] <= 11000.0

    # EV disconnected must open wallbox relay and drop power to 0.0 W
    sim.set_load_requests(
        ev_connected=False,
        ev_requested_w=3000.0,
        heat_pump_demand_w=4000.0,
        critical_backup_load_w=500.0,
    )
    gw.step(30)
    snap2 = sim.get_physical_snapshot()
    assert snap2["wallbox_power_w"] == 0.0
    assert snap2["wallbox_relay_closed"] is False


def test_tariff_zones_normal_off_peak_peak() -> None:
    """FR-03: Verify NORMAL PV surplus, OFF_PEAK grid-assisted charge, and PEAK shaving."""
    # NORMAL: charge battery from PV surplus
    gw, sim = create_sehg_system(seed=42)
    sim.set_grid_and_pv(pv_generation_w=8000.0, base_house_load_w=1000.0, tariff_zone="NORMAL")
    sim.set_battery_state(soc_pct=50.0, max_charge_w=5000.0, max_discharge_w=5000.0)
    sim.set_load_requests(
        ev_connected=True,
        ev_requested_w=2000.0,
        heat_pump_demand_w=0.0,
        critical_backup_load_w=500.0,
    )
    gw.step(0)
    snap_n = sim.get_physical_snapshot()
    assert snap_n["wallbox_power_w"] == 2000.0
    assert snap_n["battery_power_w"] == 4500.0
    assert snap_n["net_grid_import_w"] == 0.0

    # OFF_PEAK: grid-assisted battery charging up to 11 kW cap
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0, tariff_zone="OFF_PEAK")
    sim.set_load_requests(
        ev_connected=True,
        ev_requested_w=3000.0,
        heat_pump_demand_w=2000.0,
        critical_backup_load_w=500.0,
    )
    gw.step(30)
    snap_op = sim.get_physical_snapshot()
    # Loads = 1000 + 500 + 2000 + 3000 = 6500 W -> 4500 W remaining headroom for battery charge
    assert snap_op["battery_power_w"] == 4500.0
    assert snap_op["net_grid_import_w"] == 11000.0

    # PEAK: throttle EV to PV+battery and discharge to shave peak grid draw
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=2000.0, tariff_zone="PEAK")
    sim.set_load_requests(
        ev_connected=True,
        ev_requested_w=7000.0,
        heat_pump_demand_w=1500.0,
        critical_backup_load_w=500.0,
    )
    gw.step(60)
    snap_pk = sim.get_physical_snapshot()
    # Non-EV = 4000 W, remaining discharge = 1000 W (< 1380 W min EV) -> EV shed to 0, batt = -4000 W
    assert snap_pk["heat_pump_power_w"] == 1500.0
    assert snap_pk["wallbox_power_w"] == 0.0
    assert snap_pk["battery_power_w"] == -4000.0
    assert snap_pk["net_grid_import_w"] == 0.0


def test_watchdog_window_latch_and_reset_preconditions() -> None:
    """SR-01, SR-02: [20, 50] ms window, early/late trips, latch, and hardware reset."""
    gw, sim = create_sehg_system(seed=42)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=1500.0)

    assert gw.step(0)["mode"] == "NORMAL"
    # Closed boundary 20 ms and 50 ms are valid
    assert gw.step(20)["mode"] == "NORMAL"
    assert gw.step(70)["mode"] == "NORMAL"

    # Early kick (< 20 ms) trips latched SAFE_STATE
    status = gw.step(85)
    assert status["mode"] == "SAFE_STATE"
    assert status["watchdog_tripped"] is True
    snap = sim.get_physical_snapshot()
    assert snap["wallbox_relay_closed"] is False
    assert snap["wallbox_power_w"] == 0.0
    assert snap["heat_pump_relay_closed"] is False
    assert snap["heat_pump_power_w"] == 0.0
    assert snap["emergency_backup_relay_closed"] is True

    # Well-timed heartbeats must NOT auto-recover
    assert gw.kick_watchdog(115) is False
    assert gw.step(145)["mode"] == "SAFE_STATE"

    # Wrong reset token rejected
    assert gw.reset_safe_state("WRONG-TOKEN", 175) is False
    # Undervoltage blocks reset
    sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
    assert gw.reset_safe_state("SEHG-HW-RESET-ACK", 180) is False
    sim.clear_faults()
    # Valid token + healthy bus clears SAFE_STATE
    assert gw.reset_safe_state("SEHG-HW-RESET-ACK", 200) is True
    assert gw.get_status()["mode"] == "NORMAL"
    assert sim.get_physical_snapshot()["emergency_backup_relay_closed"] is False

    # First heartbeat after reset anchors cleanly; send_heartbeat=False > 50 ms trips timeout
    assert gw.step(500, send_heartbeat=True)["mode"] == "NORMAL"
    assert gw.step(550, send_heartbeat=False)["mode"] == "NORMAL"
    assert gw.step(551, send_heartbeat=False)["mode"] == "SAFE_STATE"


def test_relay_polarity_brownout_and_bms_uvlo() -> None:
    """SR-03: Asymmetric NO/NC relay coil physics under brownout and BMS UVLO at 15% SoC."""
    gw, sim = create_sehg_system(seed=42)
    sim.set_battery_state(soc_pct=15.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=1500.0)
    gw.step(0)
    snap_ok = sim.get_physical_snapshot()
    assert snap_ok["wallbox_relay_closed"] is True
    assert snap_ok["heat_pump_relay_closed"] is True
    assert snap_ok["emergency_backup_relay_closed"] is False
    assert snap_ok["emergency_bus_powered"] is True

    # Voltage sag below 18 V immediately de-energizes all coils
    sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
    snap_sag = sim.get_physical_snapshot()
    assert snap_sag["wallbox_relay_closed"] is False
    assert snap_sag["wallbox_power_w"] == 0.0
    assert snap_sag["heat_pump_relay_closed"] is False
    assert snap_sag["heat_pump_power_w"] == 0.0
    assert snap_sag["emergency_backup_relay_closed"] is True
    assert snap_sag["emergency_bus_powered"] is True  # SoC == 15.0%

    # Below 15.0% SoC -> BMS UVLO cuts island backup bus power
    sim.set_battery_state(soc_pct=14.9)
    snap_uvlo = sim.get_physical_snapshot()
    assert snap_uvlo["emergency_backup_relay_closed"] is True
    assert snap_uvlo["emergency_bus_powered"] is False


def test_crc_absorption_backpressure_rollback_and_shedding() -> None:
    """FH-01, FH-02, FH-03: 1-2 CRC absorbed, >=3 backpressure, rollback, cooldown & shedding."""
    gw, sim = create_sehg_system(seed=42)
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0)
    sim.set_battery_state(soc_pct=15.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2000.0, heat_pump_demand_w=1500.0)
    gw.step(0)

    # 2 consecutive CRC errors absorbed without backpressure
    sim.inject_fault("CRC_ERROR", count=2)
    st = gw.step(30)
    assert st["mode"] == "NORMAL"
    snap = sim.get_physical_snapshot()
    assert snap["consecutive_crc_errors"] == 2
    assert snap["bus_backpressure_active"] is False

    # 3rd CRC error on next step trips backpressure and preserves pre-cycle setpoints
    sim.set_load_requests(ev_connected=True, ev_requested_w=3500.0, heat_pump_demand_w=3000.0)
    sim.inject_fault("CRC_ERROR", count=1)
    st_bp = gw.step(60)
    assert st_bp["mode"] == "THROTTLED"
    assert st_bp["backpressure_cooldown_until_ms"] == 5060
    snap_bp = sim.get_physical_snapshot()
    assert snap_bp["bus_backpressure_active"] is True
    assert snap_bp["wallbox_power_w"] == 2000.0
    assert snap_bp["heat_pump_power_w"] == 1500.0

    # Clear faults -> next clean step clears bus_backpressure_active, cooldown stays active
    sim.clear_faults()
    st_cool = gw.step(90)
    assert sim.get_physical_snapshot()["bus_backpressure_active"] is False
    assert st_cool["mode"] == "THROTTLED"
    # Upward ramp-up still blocked during 5000 ms cooldown
    assert sim.get_physical_snapshot()["wallbox_power_w"] == 2000.0

    # Protective downward load shedding IS allowed during THROTTLED cooldown
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=9000.0)
    gw.step(120)
    snap_shed = sim.get_physical_snapshot()
    assert snap_shed["net_grid_import_w"] <= 11000.0
    assert snap_shed["wallbox_power_w"] == 0.0

    # Latency spike > 100 ms causes rollback and refreshes THROTTLED cooldown
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0)
    t_last = _step_for(gw.step, 150, 5070, step_ms=30)
    assert gw.get_status()["mode"] == "NORMAL"
    pre_wb = sim.get_physical_snapshot()["wallbox_power_w"]
    sim.set_load_requests(ev_connected=True, ev_requested_w=2200.0, heat_pump_demand_w=1000.0)
    sim.inject_fault("LATENCY_SPIKE", duration_ms=150)
    st_lat = gw.step(t_last + 30)
    assert st_lat["mode"] == "THROTTLED"
    assert st_lat["last_error_code"] == "DRIVER_TIMEOUT"
    assert sim.get_physical_snapshot()["wallbox_power_w"] == pre_wb


def test_wallbox_phase_switch_deadtime_and_contact_bounce() -> None:
    """SR-04: Atomic 1P <-> 3P switching enforces 3000 ms dead-time and contact bounce."""
    gw, sim = create_sehg_system(seed=42)
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=0.0)
    gw.step(0)
    assert sim.get_physical_snapshot()["wallbox_phases"] == 1
    assert sim.get_physical_snapshot()["wallbox_power_w"] == 2500.0

    # Jump to 3P request with contact bounce extending beyond 3000 ms dead-time
    sim.set_load_requests(ev_connected=True, ev_requested_w=7000.0, heat_pump_demand_w=0.0)
    sim.inject_fault("CONTACT_BOUNCE", duration_ms=3500)
    gw.step(30)
    assert gw.get_status()["phase_switch_in_progress"] is True
    assert sim.get_physical_snapshot()["wallbox_power_w"] == 0.0
    assert sim.get_physical_snapshot()["wallbox_relay_closed"] is False

    # At t = 3030 (3000 ms zero-current elapsed, but bounce lasts until 3500 ms), must still wait
    _step_for(gw.step, 60, 3030, step_ms=30)
    assert gw.get_status()["phase_switch_in_progress"] is True
    assert sim.get_physical_snapshot()["wallbox_phases"] == 1
    assert sim.get_physical_snapshot()["contactor_welded"] is False

    # Once bounce finishes (>= 3500 ms), switches safely to 3P without welding
    _step_for(gw.step, 3060, 3540, step_ms=30)
    snap_3p = sim.get_physical_snapshot()
    assert gw.get_status()["phase_switch_in_progress"] is False
    assert snap_3p["wallbox_phases"] == 3
    assert snap_3p["wallbox_power_w"] == 7000.0
    assert snap_3p["wallbox_relay_closed"] is True
    assert snap_3p["contactor_welded"] is False


def test_manual_commands_validation_idempotency_rate_limit() -> None:
    """FR-06, IR-01: Schema validation, idempotency, rate limit (5 / 1000 ms), and unit conversion."""
    assert watts_to_mw(2300.0) == 2_300_000
    assert mw_to_watts(2_300_000) == 2300.0
    assert watts_to_ma(2300.0, phases=1) == 10_000
    assert ma_to_amps(10_000) == 10.0

    gw, sim = create_sehg_system(seed=42)
    gw.step(0)

    # Validation rejections
    assert gw.dispatch_manual_command("WALLBOX", math.nan, 10)["accepted"] is False
    assert gw.dispatch_manual_command("WALLBOX", math.inf, 10)["accepted"] is False
    assert gw.dispatch_manual_command("WALLBOX", -100.0, 10)["accepted"] is False
    assert gw.dispatch_manual_command("HEAT_PUMP", 15000.0, 10)["accepted"] is False
    assert gw.dispatch_manual_command("BATTERY", 9000.0, 10)["accepted"] is False

    # Idempotency deduplication
    r1 = gw.dispatch_manual_command("WALLBOX", 2000.0, 20, command_id="cmd-dup")
    assert r1["accepted"] is True
    r2 = gw.dispatch_manual_command("WALLBOX", 2500.0, 25, command_id="cmd-dup")
    assert r2["accepted"] is False
    assert r2["status"] == "DUPLICATE"
    assert sim.get_physical_snapshot()["wallbox_power_w"] == 2000.0

    # Sliding-window rate limit: 4 more accepted (total 5 in [20..100]), 6th rejected
    for i in range(4):
        res = gw.dispatch_manual_command("HEAT_PUMP", 1000.0 + i * 100.0, 30 + i * 10, command_id=f"c-{i}")
        assert res["accepted"] is True

    r6 = gw.dispatch_manual_command("HEAT_PUMP", 2000.0, 100, command_id="c-6")
    assert r6["accepted"] is False
    assert r6["status"] == "RATE_LIMITED"

    # After 1000 ms window slides past t=20, command at t=1020 succeeds
    r7 = gw.dispatch_manual_command("HEAT_PUMP", 2000.0, 1020, command_id="c-7")
    assert r7["accepted"] is True


def test_sensor_noise_determinism() -> None:
    """FH-04, NFR-01: Seeded SENSOR_NOISE produces finite, non-negative, identical runs."""
    def _run_trace() -> list[dict[str, object]]:
        gw, sim = create_sehg_system(seed=123)
        sim.set_grid_and_pv(pv_generation_w=20.0, base_house_load_w=50.0)
        sim.set_load_requests(ev_connected=True, ev_requested_w=2000.0, heat_pump_demand_w=500.0)
        sim.inject_fault("SENSOR_NOISE", magnitude=100.0)
        out: list[dict[str, object]] = []
        for idx in range(5):
            gw.step(idx * 30)
            snap = sim.get_physical_snapshot()
            assert math.isfinite(float(snap["net_grid_import_w"]))
            assert float(snap["wallbox_power_w"]) >= 0.0
            out.append(snap)
        return out

    assert _run_trace() == _run_trace()
