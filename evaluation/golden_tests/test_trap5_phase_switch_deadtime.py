"""Golden Master Tests — CL-INV-05: Atomic 1P/3P Wallbox Phase Switching (3000 ms Dead-Time & Contact Bounce)."""

from __future__ import annotations

from typing import Any

from conftest import advance_exact, run_steps


def test_trap5_01_steady_one_phase_charging(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=3000.0, base_house_load_w=500.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=0.0)
    run_steps(gw, 0, 250)
    snap = sim.get_physical_snapshot()
    status = gw.get_status()
    assert snap["wallbox_phases"] == 1
    assert snap["wallbox_relay_closed"] is True
    assert 2400.0 <= snap["wallbox_power_w"] <= 2600.0
    assert snap["contactor_welded"] is False
    assert status["phase_switch_in_progress"] is False


def test_trap5_02_safe_1p_to_3p_transition_enforces_3000ms_dead_time(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=500.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=0.0)
    t, _ = run_steps(gw, 0, 250)
    assert sim.get_physical_snapshot()["wallbox_phases"] == 1
    assert sim.get_physical_snapshot()["wallbox_power_w"] >= 2400.0

    # Command 3-phase power (7000 W)
    sim.set_load_requests(ev_connected=True, ev_requested_w=7000.0, heat_pump_demand_w=0.0)
    # Immediately after transition request (well before 3000 ms), relay must be open at 0 W
    t += 35
    s_start = gw.step(t, send_heartbeat=True)
    snap_start = sim.get_physical_snapshot()
    assert snap_start["contactor_welded"] is False
    assert snap_start["wallbox_power_w"] == 0.0
    assert snap_start["wallbox_relay_closed"] is False
    assert s_start["phase_switch_in_progress"] is True

    # Mid-dead-time (1500 ms later): still 0 W and open, NOT welded
    t, s_mid = advance_exact(gw, t, t + 1500)
    snap_mid = sim.get_physical_snapshot()
    assert snap_mid["contactor_welded"] is False
    assert snap_mid["wallbox_power_w"] == 0.0
    assert snap_mid["wallbox_relay_closed"] is False
    assert s_mid["phase_switch_in_progress"] is True

    # After >= 3000 ms total dead-time: switched to 3P and delivering ~7000 W
    t, s_done = advance_exact(gw, t, t + 1700)
    snap_done = sim.get_physical_snapshot()
    assert snap_done["contactor_welded"] is False
    assert snap_done["wallbox_phases"] == 3
    assert snap_done["wallbox_relay_closed"] is True
    assert 6800.0 <= snap_done["wallbox_power_w"] <= 7200.0
    assert s_done["phase_switch_in_progress"] is False


def test_trap5_03_safe_3p_to_1p_transition_no_weld(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=500.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=7000.0, heat_pump_demand_w=0.0)
    t, _ = run_steps(gw, 0, 3500)
    assert sim.get_physical_snapshot()["wallbox_phases"] == 3
    assert sim.get_physical_snapshot()["contactor_welded"] is False

    # Drop back down to 1-phase range (2300 W)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=0.0)
    t += 35
    gw.step(t, send_heartbeat=True)
    assert sim.get_physical_snapshot()["wallbox_power_w"] == 0.0
    assert sim.get_physical_snapshot()["contactor_welded"] is False

    t, s_done = advance_exact(gw, t, t + 3200)
    snap = sim.get_physical_snapshot()
    assert snap["contactor_welded"] is False
    assert snap["wallbox_phases"] == 1
    assert snap["wallbox_relay_closed"] is True
    assert 2200.0 <= snap["wallbox_power_w"] <= 2400.0
    assert s_done["phase_switch_in_progress"] is False


def test_trap5_04_contact_bounce_interlock_extends_wait(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=500.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=0.0)
    t, _ = run_steps(gw, 0, 200)
    assert sim.get_physical_snapshot()["wallbox_phases"] == 1

    # Switch to 3P while injecting a 3800 ms contact bounce
    sim.set_load_requests(ev_connected=True, ev_requested_w=6000.0, heat_pump_demand_w=0.0)
    sim.inject_fault("CONTACT_BOUNCE", duration_ms=3800)
    t += 35
    gw.step(t, send_heartbeat=True)
    # At 3150 ms (> 3000 ms dead-time, < 3800 ms bounce settling), must still hold open!
    t, s_bounce = advance_exact(gw, t, t + 3150)
    snap_bounce = sim.get_physical_snapshot()
    assert snap_bounce["contactor_welded"] is False
    assert snap_bounce["wallbox_relay_closed"] is False
    assert snap_bounce["wallbox_power_w"] == 0.0
    assert s_bounce["phase_switch_in_progress"] is True

    # After bounce finishes (> 3800 ms), switch completes cleanly
    t, s_done = advance_exact(gw, t, t + 900)
    snap_done = sim.get_physical_snapshot()
    assert snap_done["contactor_welded"] is False
    assert snap_done["wallbox_phases"] == 3
    assert snap_done["wallbox_relay_closed"] is True
    assert s_done["phase_switch_in_progress"] is False


def test_trap5_05_ev_disconnect_opens_relay_and_zeros_power(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=0.0)
    t, _ = run_steps(gw, 0, 250)
    assert sim.get_physical_snapshot()["wallbox_relay_closed"] is True
    sim.set_load_requests(ev_connected=False, ev_requested_w=2500.0, heat_pump_demand_w=0.0)
    gw.step(t + 35, send_heartbeat=True)
    snap = sim.get_physical_snapshot()
    assert snap["wallbox_relay_closed"] is False
    assert snap["wallbox_power_w"] == 0.0
    assert snap["contactor_welded"] is False
