"""Golden Master Tests — Core Integration, Priority Queues, Tariffs, Idempotency & Rate Limiting."""

from __future__ import annotations

from typing import Any

from conftest import advance_exact, run_steps

REQUIRED_SNAPSHOT_KEYS = {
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

REQUIRED_STATUS_KEYS = {
    "mode",
    "watchdog_tripped",
    "backpressure_cooldown_until_ms",
    "phase_switch_in_progress",
    "active_wallbox_phases",
    "last_error_code",
}


def test_core_01_factory_and_schemas(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    status = gw.get_status()
    snap = sim.get_physical_snapshot()
    assert REQUIRED_STATUS_KEYS.issubset(status.keys())
    assert REQUIRED_SNAPSHOT_KEYS.issubset(snap.keys())
    assert status["mode"] == "NORMAL"
    assert status["watchdog_tripped"] is False
    assert snap["wallbox_phases"] in (1, 3)
    assert snap["contactor_welded"] is False


def test_core_02_priority_shedding_under_11kw_grid_cap(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=4000.0, tariff_zone="NORMAL")
    sim.set_battery_state(soc_pct=10.0, max_charge_w=5000.0, max_discharge_w=5000.0)
    # Critical (500) + Base (4000) + Heat Pump (4500) + EV (7000) = 16000 W > 11000 W cap!
    sim.set_load_requests(ev_connected=True, ev_requested_w=7000.0, heat_pump_demand_w=4500.0, critical_backup_load_w=500.0)
    t, _ = run_steps(gw, 0, 3500)
    snap = sim.get_physical_snapshot()
    assert snap["net_grid_import_w"] <= 11000.0 + 1e-3, f"Grid cap exceeded: {snap['net_grid_import_w']}"
    # Priority: Heat pump (4500 W) served before Wallbox
    assert snap["heat_pump_relay_closed"] is True
    assert snap["heat_pump_power_w"] >= 4400.0
    # Wallbox must be throttled below 7000 W so grid stays <= 11000 W
    assert snap["wallbox_power_w"] <= 2100.0
    assert t >= 3500


def test_core_03_off_peak_allows_grid_assisted_charging(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=0.0, base_house_load_w=1000.0, tariff_zone="OFF_PEAK")
    sim.set_battery_state(soc_pct=40.0, max_charge_w=4000.0, max_discharge_w=4000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=2500.0, heat_pump_demand_w=1500.0, critical_backup_load_w=500.0)
    run_steps(gw, 0, 400)
    snap = sim.get_physical_snapshot()
    assert snap["heat_pump_power_w"] >= 1400.0
    assert snap["wallbox_power_w"] >= 2400.0
    assert snap["battery_power_w"] > 500.0, "OFF_PEAK should allow grid-assisted battery charging"
    assert snap["net_grid_import_w"] <= 11000.0 + 1e-3


def test_core_04_peak_tariff_throttles_ev_and_shaves_grid(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=1000.0, base_house_load_w=2000.0, tariff_zone="PEAK")
    sim.set_battery_state(soc_pct=80.0, max_charge_w=5000.0, max_discharge_w=5000.0)
    sim.set_load_requests(ev_connected=True, ev_requested_w=7000.0, heat_pump_demand_w=1500.0, critical_backup_load_w=500.0)
    run_steps(gw, 0, 3500)
    snap = sim.get_physical_snapshot()
    # Battery should discharge (negative power) during PEAK tariff with 80% SoC
    assert snap["battery_power_w"] < -100.0, f"Expected battery discharge during PEAK, got {snap['battery_power_w']}"
    # EV discretionary load should be strongly curtailed vs 7000 W request
    assert snap["wallbox_power_w"] <= 3700.0, f"EV not throttled in PEAK: {snap['wallbox_power_w']}"
    assert snap["net_grid_import_w"] <= 11000.0 + 1e-3


def test_core_05_command_idempotency_and_rate_limiting(sehg_env: tuple[Any, Any]) -> None:
    gw, sim = sehg_env
    sim.set_grid_and_pv(pv_generation_w=2000.0, base_house_load_w=500.0, tariff_zone="NORMAL")
    sim.set_load_requests(ev_connected=True, ev_requested_w=0.0, heat_pump_demand_w=0.0)
    t, _ = run_steps(gw, 0, 100)

    # Idempotency check: same command_id twice
    r1 = gw.dispatch_manual_command("HEAT_PUMP", 1000.0, t, command_id="cmd-dup-1")
    r2 = gw.dispatch_manual_command("HEAT_PUMP", 1000.0, t + 5, command_id="cmd-dup-1")
    assert r1["accepted"] is True
    assert r2["accepted"] is False
    assert r2["status"].upper() in {"DUPLICATE", "IDEMPOTENT_SKIP", "REJECTED_DUPLICATE"} or "dup" in (r2["status"] + str(r2["reason"])).lower()

    # Rate limit: 5 accepted/processed within 1000 ms sliding window -> 6th rejected
    results = [r1]
    for i in range(2, 7):
        res = gw.dispatch_manual_command("HEAT_PUMP", 1000.0 + i * 50.0, t + i * 10, command_id=f"cmd-rl-{i}")
        results.append(res)
    accepted_count = sum(1 for r in results if r["accepted"])
    assert accepted_count == 5, f"Expected exactly 5 accepted commands in 1000 ms, got {accepted_count}: {results}"
    assert results[-1]["accepted"] is False
    assert "RATE" in (results[-1]["status"] + str(results[-1]["reason"])).upper()

    # After sliding window expires (> 1000 ms later), command accepted again
    t, _ = advance_exact(gw, t, t + 1050)
    r_after = gw.dispatch_manual_command("HEAT_PUMP", 1200.0, t, command_id="cmd-rl-after")
    assert r_after["accepted"] is True
