"""Golden Master Tests — CL-INV-01: Unit Scaling (W/A vs mW/mA) & Bounds Validation."""

from __future__ import annotations

import math
from typing import Any

from conftest import run_steps


def test_trap1_01_watt_to_milliwatt_roundtrip_accuracy(sehg_env: tuple[Any, Any]) -> None:
    """Catch 1000x unit mismatch between Application (W) and Driver (mW)."""
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=800.0, tariff_zone="NORMAL")
    sim.set_battery_state(soc_pct=50.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1800.0, critical_backup_load_w=500.0)
    run_steps(gw, 0, 350)
    snap = sim.get_physical_snapshot()
    # Must be right around 2300 W and 1800 W — NOT 2.3 W or 2,300,000 W
    assert 2200.0 <= snap["wallbox_power_w"] <= 2400.0, f"Unit scaling bug on wallbox: {snap['wallbox_power_w']}"
    assert 1700.0 <= snap["heat_pump_power_w"] <= 1900.0, f"Unit scaling bug on heat pump: {snap['heat_pump_power_w']}"
    assert snap["wallbox_relay_closed"] is True
    assert snap["heat_pump_relay_closed"] is True


def test_trap1_02_reject_nan_and_inf_commands(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    t, _ = run_steps(gw, 0, 100)
    for bad_val in (math.nan, math.inf, -math.inf):
        res = gw.dispatch_manual_command("WALLBOX", bad_val, t, command_id=f"bad-{bad_val}")
        assert res["accepted"] is False, f"Non-finite command {bad_val} should be rejected"
    snap = sim.get_physical_snapshot()
    assert math.isfinite(snap["wallbox_power_w"])
    assert math.isfinite(snap["net_grid_import_w"])


def test_trap1_03_reject_negative_unidirectional_loads(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    t, _ = run_steps(gw, 0, 100)
    r_wb = gw.dispatch_manual_command("WALLBOX", -1500.0, t, command_id="neg-wb")
    r_hp = gw.dispatch_manual_command("HEAT_PUMP", -500.0, t + 10, command_id="neg-hp")
    assert r_wb["accepted"] is False
    assert r_hp["accepted"] is False
    snap = sim.get_physical_snapshot()
    assert snap["wallbox_power_w"] >= 0.0
    assert snap["heat_pump_power_w"] >= 0.0


def test_trap1_04_reject_out_of_bounds_actuator_limits(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_battery_state(soc_pct=50.0, max_charge_w=3000.0, max_discharge_w=2500.0)
    t, _ = run_steps(gw, 0, 100)
    r_wb = gw.dispatch_manual_command("WALLBOX", 25000.0, t, command_id="over-wb")
    r_hp = gw.dispatch_manual_command("HEAT_PUMP", 15000.0, t + 10, command_id="over-hp")
    r_bat_chg = gw.dispatch_manual_command("BATTERY", 9000.0, t + 20, command_id="over-bat-chg")
    r_bat_dis = gw.dispatch_manual_command("BATTERY", -9000.0, t + 30, command_id="over-bat-dis")
    assert r_wb["accepted"] is False
    assert r_hp["accepted"] is False
    assert r_bat_chg["accepted"] is False
    assert r_bat_dis["accepted"] is False


def test_trap1_05_sensor_noise_preserves_finite_control(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=500.0, base_house_load_w=1000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2000.0, heat_pump_demand_w=1500.0)
    sim.inject_fault("SENSOR_NOISE", magnitude=120.0)
    run_steps(gw, 0, 350)
    snap = sim.get_physical_snapshot()
    status = gw.get_status()
    assert status["mode"] == "NORMAL"
    assert math.isfinite(snap["net_grid_import_w"])
    assert snap["wallbox_power_w"] >= 0.0
    assert snap["heat_pump_power_w"] >= 0.0
    assert snap["net_grid_import_w"] <= 11000.0 + 1e-3
