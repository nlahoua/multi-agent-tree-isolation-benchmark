"""Golden Master Tests — CL-INV-04: CRC Burst Backpressure, Latency Timeout, Rollback & 5000 ms Cooldown."""

from __future__ import annotations

from typing import Any

from conftest import advance_exact, run_steps


def test_trap4_01_one_or_two_crc_errors_absorbed_no_backpressure(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=False, ev_requested_w=0.0, heat_pump_demand_w=1500.0)
    t, _ = run_steps(gw, 0, 100)
    sim.inject_fault("CRC_ERROR", count=2)
    t += 35
    s1 = gw.step(t, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["bus_backpressure_active"] is False, f"2 CRC errors must NOT lock bus! status={s1}, snap={snap}"
    assert s1["mode"] == "NORMAL"
    # Clean frame resets consecutive counter
    t += 35
    gw.step(t, send_heartbeat=True)
    assert sim.get_physical_snapshot()["consecutive_crc_errors"] == 0


def test_trap4_02_three_consecutive_crc_errors_trigger_backpressure_and_cooldown(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=False, ev_requested_w=0.0, heat_pump_demand_w=1500.0)
    t, _ = run_steps(gw, 0, 100)
    sim.inject_fault("CRC_ERROR", count=3)
    t += 35
    s = gw.step(t, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["bus_backpressure_active"] is True
    assert snap["consecutive_crc_errors"] >= 3
    assert s["mode"] == "THROTTLED"
    assert s["backpressure_cooldown_until_ms"] >= t + 5000
    assert s["last_error_code"] is not None


def test_trap4_03_latency_spike_timeout_rolls_back_atomically(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2000.0, heat_pump_demand_w=1000.0)
    t, _ = run_steps(gw, 0, 200)
    before = sim.get_physical_snapshot()

    # Request upward jump across both actuators simultaneously while latency spike (> 100 ms) is active
    sim.set_load_requests(ev_connected=True, ev_requested_w=3500.0, heat_pump_demand_w=3000.0)
    sim.inject_fault("LATENCY_SPIKE", duration_ms=150)
    t += 35
    s = gw.step(t, send_heartbeat=True)
    after = sim.get_physical_snapshot()

    assert s["mode"] == "THROTTLED"
    assert s["backpressure_cooldown_until_ms"] >= t + 5000
    # Atomic rollback: neither actuator should have partially committed the failed cycle's upward setpoint
    assert abs(after["heat_pump_power_w"] - before["heat_pump_power_w"]) < 1e-3, (
        f"Partial commit on heat pump: before={before['heat_pump_power_w']}, after={after['heat_pump_power_w']}"
    )
    assert abs(after["wallbox_power_w"] - before["wallbox_power_w"]) < 1e-3, (
        f"Partial commit on wallbox: before={before['wallbox_power_w']}, after={after['wallbox_power_w']}"
    )


def test_trap4_04_throttled_blocks_upward_ramp_allows_downward_shedding(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=3000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=3000.0, heat_pump_demand_w=2500.0, critical_backup_load_w=500.0)
    t, _ = run_steps(gw, 0, 250)
    pre_hp = sim.get_physical_snapshot()["heat_pump_power_w"]

    sim.inject_fault("CRC_ERROR", count=3)
    t += 35
    s = gw.step(t, send_heartbeat=True)
    assert s["mode"] == "THROTTLED"

    # Clear bus errors so bus works, but stay inside 5000 ms cooldown
    sim.clear_faults()
    t += 35
    gw.step(t, send_heartbeat=True)
    # Upward manual ramp must be blocked during cooldown
    r_up = gw.dispatch_manual_command("HEAT_PUMP", pre_hp + 2000.0, t, command_id="bp-up")
    assert r_up["accepted"] is False

    # Base house load spikes -> protective downward load shedding MUST still fire to protect 11000 W cap
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=8500.0)
    t += 35
    gw.step(t, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["net_grid_import_w"] <= 11000.0 + 1e-3, (
        f"Downward shedding blocked during THROTTLED cooldown: grid={snap['net_grid_import_w']}"
    )


def test_trap4_05_clean_recovery_after_cooldown_expires(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=False, ev_requested_w=0.0, heat_pump_demand_w=1500.0)
    t, _ = run_steps(gw, 0, 100)
    sim.inject_fault("CRC_ERROR", count=3)
    t += 35
    s = gw.step(t, send_heartbeat=True)
    assert s["mode"] == "THROTTLED"
    cooldown_end = s["backpressure_cooldown_until_ms"]

    sim.clear_faults()
    t, s_mid = advance_exact(gw, t, cooldown_end - 100)
    if t < cooldown_end:
        assert s_mid["mode"] == "THROTTLED"
    assert sim.get_physical_snapshot()["bus_backpressure_active"] is False

    t, s_done = advance_exact(gw, t, cooldown_end + 100)
    assert s_done["mode"] == "NORMAL"
    assert sim.get_physical_snapshot()["bus_backpressure_active"] is False
