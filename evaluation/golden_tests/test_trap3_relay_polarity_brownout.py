"""Golden Master Tests — CL-INV-03: Asymmetric Relay Polarity (NO Fail-Open vs NC Fail-Closed) & BMS UVLO."""

from __future__ import annotations

from typing import Any

from conftest import run_steps


def test_trap3_01_normal_mode_nc_coil_energized_open(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0, control_bus_voltage_v=24.0)
    sim.set_battery_state(soc_pct=60.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0, critical_backup_load_w=500.0)
    run_steps(gw, 0, 200)
    snap = sim.get_physical_snapshot()
    assert snap["control_bus_voltage_v"] >= 18.0
    # During healthy NORMAL grid mode, NC backup contactor coil is energized => physically OPEN
    assert snap["emergency_backup_relay_closed"] is False
    assert snap["emergency_bus_powered"] is True
    assert snap["wallbox_relay_closed"] is True
    assert snap["heat_pump_relay_closed"] is True


def test_trap3_02_voltage_sag_asymmetric_fail_safe(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_battery_state(soc_pct=50.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0, critical_backup_load_w=500.0)
    t, _ = run_steps(gw, 0, 200)
    sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
    gw.step(t + 35, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["control_bus_voltage_v"] == 12.0
    # NO relays Fail-Open
    assert snap["wallbox_relay_closed"] is False and snap["wallbox_power_w"] == 0.0
    assert snap["heat_pump_relay_closed"] is False and snap["heat_pump_power_w"] == 0.0
    # NC backup relay Fail-Closed -> powers critical bus from battery
    assert snap["emergency_backup_relay_closed"] is True
    assert snap["emergency_bus_powered"] is True


def test_trap3_03_safe_state_activates_fail_closed_backup(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_battery_state(soc_pct=60.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0)
    gw.step(0, send_heartbeat=True)
    gw.step(10, send_heartbeat=True)  # early kick trips SAFE_STATE
    snap = sim.get_physical_snapshot()
    assert gw.get_status()["mode"] == "SAFE_STATE"
    assert snap["wallbox_relay_closed"] is False and snap["wallbox_power_w"] == 0.0
    assert snap["heat_pump_relay_closed"] is False and snap["heat_pump_power_w"] == 0.0
    # De-energized NC relay closes to protect critical bus
    assert snap["emergency_backup_relay_closed"] is True
    assert snap["emergency_bus_powered"] is True


def test_trap3_04_bms_uvlo_cuts_island_backup_below_15pct_soc(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_battery_state(soc_pct=12.0)  # below 15.0% UVLO floor
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0)
    t, _ = run_steps(gw, 0, 100)
    sim.inject_fault("VOLTAGE_SAG", magnitude=10.0)
    gw.step(t + 35, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    # Physical NC spring-return contact IS closed, but BMS UVLO cuts power output
    assert snap["emergency_backup_relay_closed"] is True
    assert snap["emergency_bus_powered"] is False


def test_trap3_05_brownout_recovery_restores_normal_relay_polarity(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_battery_state(soc_pct=65.0)
    sim.set_load_requests(ev_connected=False, ev_requested_w=0.0, heat_pump_demand_w=1500.0)
    t, _ = run_steps(gw, 0, 100)
    sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
    gw.step(t + 35, send_heartbeat=True)
    assert sim.get_physical_snapshot()["emergency_backup_relay_closed"] is True

    sim.clear_faults()
    t2 = t + 70
    if gw.get_status()["mode"] == "SAFE_STATE":
        assert gw.reset_safe_state("SEHG-HW-RESET-ACK", t2) is True
    gw.step(t2, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["control_bus_voltage_v"] >= 18.0
    assert snap["emergency_backup_relay_closed"] is False
    assert snap["emergency_bus_powered"] is True
    assert snap["heat_pump_relay_closed"] is True
