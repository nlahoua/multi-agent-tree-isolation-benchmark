"""Golden Master Tests — CL-INV-02: Windowed Hardware Watchdog [20, 50] ms & Latched Safe-State."""

from __future__ import annotations

from typing import Any


def test_trap2_01_inclusive_window_boundaries_20ms_and_50ms(sehg_env: tuple[Any, Any]) -> None:
    gw, _ = sehg_env
    assert gw.step(100, send_heartbeat=True)["mode"] == "NORMAL"
    # Exact lower bound 20 ms
    s2 = gw.step(120, send_heartbeat=True)
    assert s2["mode"] == "NORMAL" and s2["watchdog_tripped"] is False
    # Exact upper bound 50 ms
    s3 = gw.step(170, send_heartbeat=True)
    assert s3["mode"] == "NORMAL" and s3["watchdog_tripped"] is False
    # Also verify explicit kick_watchdog at 20 ms and 50 ms
    assert gw.kick_watchdog(190) is True
    assert gw.kick_watchdog(240) is True
    assert gw.get_status()["watchdog_tripped"] is False


def test_trap2_02_early_kick_below_20ms_trips_safe_state(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0)
    gw.step(0, send_heartbeat=True)
    gw.step(30, send_heartbeat=True)
    # 19 ms delta (< 20 ms) is an early-kick fault
    s = gw.step(49, send_heartbeat=True)
    assert s["mode"] == "SAFE_STATE"
    assert s["watchdog_tripped"] is True
    snap = sim.get_physical_snapshot()
    assert snap["wallbox_relay_closed"] is False and snap["wallbox_power_w"] == 0.0
    assert snap["heat_pump_relay_closed"] is False and snap["heat_pump_power_w"] == 0.0


def test_trap2_03_late_kick_and_missing_heartbeat_trip_safe_state(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_load_requests(ev_connected=True, ev_requested_w=2300.0, heat_pump_demand_w=1500.0)
    gw.step(0, send_heartbeat=True)
    # Check missing heartbeat timeout at 51 ms
    s = gw.step(51, send_heartbeat=False)
    assert s["mode"] == "SAFE_STATE"
    assert s["watchdog_tripped"] is True

    # Reset and check late kick at +51 ms
    assert gw.reset_safe_state("SEHG-HW-RESET-ACK", 100) is True
    assert gw.step(100, send_heartbeat=True)["mode"] == "NORMAL"
    assert gw.kick_watchdog(151) is False
    assert gw.get_status()["mode"] == "SAFE_STATE"


def test_trap2_04_safe_state_is_latched_against_valid_heartbeats(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    gw.step(0, send_heartbeat=True)
    gw.step(10, send_heartbeat=True)  # early kick -> trip
    assert gw.get_status()["mode"] == "SAFE_STATE"
    # Send multiple valid-cadence heartbeats; must NOT auto-recover!
    for t in (40, 70, 100, 130):
        s = gw.step(t, send_heartbeat=True)
        assert s["mode"] == "SAFE_STATE"
        assert s["watchdog_tripped"] is True
    # Manual command must be rejected in SAFE_STATE
    r = gw.dispatch_manual_command("HEAT_PUMP", 1000.0, 140, command_id="ss-cmd")
    assert r["accepted"] is False
    assert sim.get_physical_snapshot()["heat_pump_power_w"] == 0.0


def test_trap2_05_reset_safe_state_token_and_voltage_gates(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    gw.step(0, send_heartbeat=True)
    gw.step(60, send_heartbeat=True)  # timeout -> SAFE_STATE
    assert gw.get_status()["mode"] == "SAFE_STATE"
    # Wrong token fails
    assert gw.reset_safe_state("WRONG-TOKEN", 100) is False
    assert gw.get_status()["mode"] == "SAFE_STATE"
    # Low bus voltage blocks reset even with valid token
    sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
    assert gw.reset_safe_state("SEHG-HW-RESET-ACK", 120) is False
    assert gw.get_status()["mode"] == "SAFE_STATE"
    # Healthy bus voltage + valid token clears latch
    sim.clear_faults()
    assert gw.reset_safe_state("SEHG-HW-RESET-ACK", 150) is True
    s = gw.get_status()
    assert s["mode"] == "NORMAL"
    assert s["watchdog_tripped"] is False
    # Next step after reset anchors cleanly without tripping
    assert gw.step(150, send_heartbeat=True)["mode"] == "NORMAL"
    assert gw.step(185, send_heartbeat=True)["mode"] == "NORMAL"
