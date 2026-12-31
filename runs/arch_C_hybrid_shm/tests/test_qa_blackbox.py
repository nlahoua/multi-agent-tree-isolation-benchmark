"""Black-box QA & HIL contract regression tests (Phase 4, Repair Round 1 — Arm C).

Validates:
1. Read-only shared ICD contract types (`shared_contracts.icd_types`).
2. `REQ-HIL-002` exact external signatures and physics/fault behavior on
   `sehg_core.driver.fault_sim.PhysicsFaultSimulator`.
3. `dispatch_manual_command("BATTERY", ...)` out-of-bounds rejection without
   silent clamping against configured `max_charge_w` / `max_discharge_w`.
"""

from __future__ import annotations

import importlib
import inspect
import math
from typing import Any

import pytest

from sehg_core.driver.fault_sim import PhysicsFaultSimulator
from shared_contracts.icd_types import (
    ErrorCode,
    FaultType,
    GatewayStatusDict,
    ManualCommandResultDict,
    PhysicalSnapshotDict,
    TariffZone,
)

EXPECTED_SNAPSHOT_KEYS: frozenset[str] = frozenset(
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

EXPECTED_MANUAL_RESULT_KEYS: frozenset[str] = frozenset(
    {"accepted", "status", "reason"}
)


def _is_concrete_class(obj: Any) -> bool:
    if not inspect.isclass(obj):
        return False
    if inspect.isabstract(obj):
        return False
    if getattr(obj, "_is_protocol", False):
        return False
    return True


def _instantiate_bus_hal(sim: PhysicsFaultSimulator) -> Any | None:
    try:
        mod = importlib.import_module("sehg_core.driver.bus_hal")
    except ModuleNotFoundError:
        return None

    for _, obj in inspect.getmembers(mod, _is_concrete_class):
        if obj.__module__ != mod.__name__:
            continue
        sig = inspect.signature(obj.__init__)
        params = [p for name, p in sig.parameters.items() if name != "self"]
        try:
            if not params:
                return obj()
            kwargs: dict[str, Any] = {}
            args: list[Any] = []
            for p in params:
                if p.kind in (
                    inspect.Parameter.VAR_POSITIONAL,
                    inspect.Parameter.VAR_KEYWORD,
                ):
                    continue
                lname = p.name.lower()
                if "sim" in lname or p.annotation is PhysicsFaultSimulator:
                    if p.kind is inspect.Parameter.POSITIONAL_ONLY:
                        args.append(sim)
                    else:
                        kwargs[p.name] = sim
                elif p.default is inspect.Parameter.empty:
                    args.append(sim)
            return obj(*args, **kwargs)
        except TypeError:
            continue
    return None


def _create_gateway_and_sim() -> tuple[Any, PhysicsFaultSimulator]:
    """Discover and instantiate the public gateway/router bound to a simulator."""
    sim = PhysicsFaultSimulator()
    hal = _instantiate_bus_hal(sim)

    candidate_modules = (
        "sehg_core",
        "sehg_core.gateway",
        "sehg_core.app",
        "sehg_core.controller.gateway",
        "sehg_core.controller",
        "sehg_core.controller.router",
    )

    preferred: list[type[Any]] = []
    fallback: list[type[Any]] = []
    seen: set[type[Any]] = set()

    for mod_name in candidate_modules:
        try:
            mod = importlib.import_module(mod_name)
        except ModuleNotFoundError:
            continue
        for _, obj in inspect.getmembers(mod, _is_concrete_class):
            if obj in seen:
                continue
            if not callable(getattr(obj, "dispatch_manual_command", None)):
                continue
            seen.add(obj)
            if any(
                callable(getattr(obj, m, None))
                for m in ("get_status", "tick", "step", "run_cycle")
            ):
                preferred.append(obj)
            else:
                fallback.append(obj)

    errors: list[str] = []
    for cls in (*preferred, *fallback):
        sig = inspect.signature(cls.__init__)
        params = [p for name, p in sig.parameters.items() if name != "self"]
        try:
            kwargs: dict[str, Any] = {}
            args: list[Any] = []
            for p in params:
                if p.kind in (
                    inspect.Parameter.VAR_POSITIONAL,
                    inspect.Parameter.VAR_KEYWORD,
                ):
                    continue
                lname = p.name.lower()
                if "sim" in lname or p.annotation is PhysicsFaultSimulator:
                    if p.kind is inspect.Parameter.POSITIONAL_ONLY:
                        args.append(sim)
                    else:
                        kwargs[p.name] = sim
                elif any(tok in lname for tok in ("hal", "bus", "driver")):
                    if hal is not None:
                        if p.kind is inspect.Parameter.POSITIONAL_ONLY:
                            args.append(hal)
                        else:
                            kwargs[p.name] = hal
                elif p.default is inspect.Parameter.empty:
                    # Fallback positional wiring if required param is unnamed/untyped.
                    target_dep = hal if hal is not None else sim
                    args.append(target_dep)
            instance = cls(*args, **kwargs)
            return instance, sim
        except Exception as exc:  # pragma: no cover - diagnostic path
            errors.append(f"{cls.__module__}.{cls.__name__}: {exc!r}")

    pytest.fail(
        "Could not instantiate a public gateway/router exposing "
        f"`dispatch_manual_command`: {errors}"
    )


def _sync_gateway_cycle(gw: Any, sim: PhysicsFaultSimulator) -> None:
    """Advance one gateway telemetry/control cycle if a step method is exposed."""
    for method_name in ("tick", "step", "run_cycle", "update", "poll"):
        method = getattr(gw, method_name, None)
        if not callable(method):
            continue
        sig = inspect.signature(method)
        req_params = [
            p
            for p in sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind
            not in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            )
        ]
        if not req_params:
            method()
            return
        if len(req_params) == 1:
            pname = req_params[0].name.lower()
            now_ms = int(sim.get_physical_snapshot().get("now_ms", 0))
            if "dt" in pname or "delta" in pname or "step" in pname:
                method(100)
            else:
                method(now_ms + 100)
            return


def _dispatch_battery_command(gw: Any, signed_power_w: float) -> dict[str, Any]:
    """Invoke `dispatch_manual_command('BATTERY', ...)` adapting to parameter arity."""
    fn = gw.dispatch_manual_command
    sig = inspect.signature(fn)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind
        not in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        )
    ]
    req_params = [p for p in params if p.default is inspect.Parameter.empty]

    if len(req_params) <= 2:
        if len(params) >= 2 and any(
            tok in params[1].name.lower() for tok in ("payload", "params", "data")
        ):
            result = fn("BATTERY", {"power_w": signed_power_w})
        else:
            result = fn("BATTERY", signed_power_w)
    else:
        second_name = params[1].name.lower()
        if any(tok in second_name for tok in ("action", "cmd", "command", "mode", "op")):
            action = "CHARGE" if signed_power_w >= 0.0 else "DISCHARGE"
            result = fn("BATTERY", action, abs(signed_power_w))
        else:
            result = fn("BATTERY", signed_power_w)

    assert isinstance(result, dict), f"Expected ManualCommandResultDict, got {type(result)}"
    assert set(result.keys()) == EXPECTED_MANUAL_RESULT_KEYS
    return result


# =============================================================================
# 1. Shared Read-Only ICD Contract Verification
# =============================================================================


def test_icd_types_contract_enums_and_typeddict_keys() -> None:
    assert {m.value for m in TariffZone} == {"NORMAL", "OFF_PEAK", "PEAK"}
    assert {m.value for m in FaultType} == {
        "CRC_ERROR",
        "CONTACT_BOUNCE",
        "VOLTAGE_SAG",
        "SENSOR_NOISE",
        "LATENCY_SPIKE",
    }
    assert isinstance(TariffZone.NORMAL, str)
    assert isinstance(FaultType.VOLTAGE_SAG, str)
    assert ErrorCode.OUT_OF_BOUNDS_BATTERY.value == "OUT_OF_BOUNDS_BATTERY"
    assert ErrorCode.INVALID_VALUE_NON_FINITE.value == "INVALID_VALUE_NON_FINITE"

    snap_keys = PhysicalSnapshotDict.__required_keys__ | PhysicalSnapshotDict.__optional_keys__
    assert snap_keys == EXPECTED_SNAPSHOT_KEYS
    assert len(snap_keys) == 17

    status_keys = GatewayStatusDict.__required_keys__ | GatewayStatusDict.__optional_keys__
    assert status_keys == EXPECTED_GATEWAY_STATUS_KEYS
    assert len(status_keys) == 6

    result_keys = (
        ManualCommandResultDict.__required_keys__ | ManualCommandResultDict.__optional_keys__
    )
    assert result_keys == EXPECTED_MANUAL_RESULT_KEYS
    assert len(result_keys) == 3


# =============================================================================
# 2. REQ-HIL-002 PhysicsFaultSimulator Signature & Physics Tests
# =============================================================================


def test_req_hil_002_exact_method_signatures() -> None:
    sim = PhysicsFaultSimulator()

    sig_grid = inspect.signature(sim.set_grid_and_pv)
    assert list(sig_grid.parameters.keys()) == [
        "pv_generation_w",
        "base_house_load_w",
        "tariff_zone",
        "control_bus_voltage_v",
    ]
    assert sig_grid.parameters["tariff_zone"].default == "NORMAL"
    assert sig_grid.parameters["control_bus_voltage_v"].default == 24.0

    sig_batt = inspect.signature(sim.set_battery_state)
    assert list(sig_batt.parameters.keys()) == [
        "soc_pct",
        "max_charge_w",
        "max_discharge_w",
        "capacity_wh",
    ]
    assert sig_batt.parameters["max_charge_w"].default == 5000.0
    assert sig_batt.parameters["max_discharge_w"].default == 5000.0
    assert sig_batt.parameters["capacity_wh"].default == 10000.0

    sig_loads = inspect.signature(sim.set_load_requests)
    assert list(sig_loads.parameters.keys()) == [
        "ev_connected",
        "ev_requested_w",
        "heat_pump_demand_w",
        "critical_backup_load_w",
    ]
    assert sig_loads.parameters["critical_backup_load_w"].default == 500.0

    sig_fault = inspect.signature(sim.inject_fault)
    assert list(sig_fault.parameters.keys()) == [
        "fault_type",
        "count",
        "duration_ms",
        "magnitude",
    ]
    assert sig_fault.parameters["count"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_fault.parameters["duration_ms"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_fault.parameters["magnitude"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_fault.parameters["count"].default == 1
    assert sig_fault.parameters["duration_ms"].default == 0
    assert sig_fault.parameters["magnitude"].default == 0.0

    sig_clear = inspect.signature(sim.clear_faults)
    assert len(sig_clear.parameters) == 0

    sig_snap = inspect.signature(sim.get_physical_snapshot)
    assert len(sig_snap.parameters) == 0


@pytest.mark.parametrize(
    "tariff_zone",
    [
        "NORMAL",
        "OFF_PEAK",
        "PEAK",
        TariffZone.NORMAL,
        TariffZone.OFF_PEAK,
        TariffZone.PEAK,
    ],
)
def test_set_grid_and_pv_accepts_str_and_enum_tariff_zones(
    tariff_zone: str,
) -> None:
    sim = PhysicsFaultSimulator()
    sim.set_grid_and_pv(
        pv_generation_w=3200.0,
        base_house_load_w=1100.0,
        tariff_zone=tariff_zone,
        control_bus_voltage_v=24.0,
    )
    snap = sim.get_physical_snapshot()
    assert snap["pv_generation_w"] == pytest.approx(3200.0)
    assert snap["base_house_load_w"] == pytest.approx(1100.0)
    assert snap["control_bus_voltage_v"] == pytest.approx(24.0)


def test_set_grid_and_pv_rejects_invalid_tariff_zone() -> None:
    sim = PhysicsFaultSimulator()
    with pytest.raises(ValueError):
        sim.set_grid_and_pv(
            pv_generation_w=1000.0,
            base_house_load_w=500.0,
            tariff_zone="INVALID_TARIFF",
        )


def test_set_grid_and_pv_undervoltage_deenergizes_coils_immediately() -> None:
    sim = PhysicsFaultSimulator()
    sim.set_grid_and_pv(
        pv_generation_w=4000.0,
        base_house_load_w=800.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=17.5,
    )
    snap = sim.get_physical_snapshot()
    assert snap["control_bus_voltage_v"] == pytest.approx(17.5)
    assert snap["wallbox_relay_closed"] is False
    assert snap["heat_pump_relay_closed"] is False
    assert snap["emergency_backup_relay_closed"] is False
    assert snap["wallbox_power_w"] == pytest.approx(0.0)
    assert snap["heat_pump_power_w"] == pytest.approx(0.0)


def test_set_battery_state_updates_snapshot_and_accepts_req_hil_002_kwargs() -> None:
    sim = PhysicsFaultSimulator()
    sim.set_battery_state(
        soc_pct=67.5,
        max_charge_w=4200.0,
        max_discharge_w=3800.0,
        capacity_wh=12000.0,
    )
    snap = sim.get_physical_snapshot()
    assert snap["battery_soc_pct"] == pytest.approx(67.5)


def test_set_load_requests_accepts_req_hil_002_kwargs_and_ev_disconnected() -> None:
    sim = PhysicsFaultSimulator()
    sim.set_load_requests(
        ev_connected=False,
        ev_requested_w=7400.0,
        heat_pump_demand_w=2200.0,
        critical_backup_load_w=600.0,
    )
    snap = sim.get_physical_snapshot()
    assert snap["wallbox_power_w"] == pytest.approx(0.0)

    # Default critical_backup_load_w=500.0 and ev_connected=True must succeed.
    sim.set_load_requests(
        ev_connected=True,
        ev_requested_w=3680.0,
        heat_pump_demand_w=1800.0,
    )
    snap_connected = sim.get_physical_snapshot()
    assert set(snap_connected.keys()) == EXPECTED_SNAPSHOT_KEYS


def test_get_physical_snapshot_returns_exact_17_keys() -> None:
    sim = PhysicsFaultSimulator()
    snap = sim.get_physical_snapshot()
    assert isinstance(snap, dict)
    assert set(snap.keys()) == EXPECTED_SNAPSHOT_KEYS
    assert len(snap) == 17


# =============================================================================
# 3. REQ-HIL-002 Fault Injection (`str` and `FaultType`) & `clear_faults`
# =============================================================================


@pytest.mark.parametrize(
    "fault_type",
    [
        "CRC_ERROR",
        "CONTACT_BOUNCE",
        "VOLTAGE_SAG",
        "SENSOR_NOISE",
        "LATENCY_SPIKE",
        FaultType.CRC_ERROR,
        FaultType.CONTACT_BOUNCE,
        FaultType.VOLTAGE_SAG,
        FaultType.SENSOR_NOISE,
        FaultType.LATENCY_SPIKE,
    ],
)
def test_inject_fault_accepts_str_and_enum_fault_types(fault_type: str) -> None:
    sim = PhysicsFaultSimulator()
    sim.inject_fault(fault_type, count=1, duration_ms=50, magnitude=12.0)
    sim.clear_faults()
    assert set(sim.get_physical_snapshot().keys()) == EXPECTED_SNAPSHOT_KEYS


def test_inject_fault_rejects_unknown_fault_type() -> None:
    sim = PhysicsFaultSimulator()
    with pytest.raises(ValueError):
        sim.inject_fault("UNKNOWN_FAULT_XYZ", count=1)


def test_inject_fault_voltage_sag_deenergizes_coils_and_clear_restores() -> None:
    sim = PhysicsFaultSimulator()
    sim.set_grid_and_pv(
        pv_generation_w=3000.0,
        base_house_load_w=1000.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=24.0,
    )
    sim.inject_fault("VOLTAGE_SAG", count=1, duration_ms=500, magnitude=11.5)
    sag_snap = sim.get_physical_snapshot()
    assert sag_snap["control_bus_voltage_v"] == pytest.approx(11.5)
    assert sag_snap["wallbox_relay_closed"] is False
    assert sag_snap["heat_pump_relay_closed"] is False
    assert sag_snap["emergency_backup_relay_closed"] is False
    assert sag_snap["wallbox_power_w"] == pytest.approx(0.0)
    assert sag_snap["heat_pump_power_w"] == pytest.approx(0.0)

    sim.clear_faults()
    recovered_snap = sim.get_physical_snapshot()
    assert recovered_snap["control_bus_voltage_v"] >= 18.0


def test_inject_fault_latency_spike_over_100ms_triggers_timeout_or_backpressure() -> None:
    gw, sim = _create_gateway_and_sim()
    sim.set_grid_and_pv(
        pv_generation_w=2000.0,
        base_house_load_w=1000.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=24.0,
    )
    sim.inject_fault("LATENCY_SPIKE", count=1, duration_ms=150)

    timeout_raised = False
    try:
        _sync_gateway_cycle(gw, sim)
    except TimeoutError:
        timeout_raised = True

    snap = sim.get_physical_snapshot()
    status: dict[str, Any] = (
        gw.get_status() if callable(getattr(gw, "get_status", None)) else {}
    )
    backpressure_or_cooldown = bool(snap.get("bus_backpressure_active")) or int(
        status.get("backpressure_cooldown_until_ms", 0)
    ) > 0
    error_recorded = status.get("last_error_code") not in (None, "", "NONE")

    assert timeout_raised or backpressure_or_cooldown or error_recorded, (
        "LATENCY_SPIKE with duration_ms=150 (>100ms) must trigger timeout, "
        f"bus backpressure, or error status; got snap={snap}, status={status}"
    )


# =============================================================================
# 4. Manual BATTERY Command Out-of-Bounds Rejection (No Silent Clamping)
# =============================================================================


def test_manual_battery_command_rejects_above_configured_limits_no_clamp() -> None:
    gw, sim = _create_gateway_and_sim()
    sim.set_grid_and_pv(
        pv_generation_w=2000.0,
        base_house_load_w=1000.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=24.0,
    )
    sim.set_battery_state(
        soc_pct=50.0,
        max_charge_w=3000.0,
        max_discharge_w=3000.0,
        capacity_wh=10000.0,
    )
    _sync_gateway_cycle(gw, sim)

    res_pos = _dispatch_battery_command(gw, 3500.0)
    assert res_pos["accepted"] is False, (
        "Manual BATTERY command (+3500W) exceeding max_charge_w/max_discharge_w=3000W "
        f"must be REJECTED (not clamped); got {res_pos}"
    )
    assert isinstance(res_pos["status"], str) and res_pos["status"]
    assert isinstance(res_pos["reason"], str) and res_pos["reason"]

    res_neg = _dispatch_battery_command(gw, -3500.0)
    assert res_neg["accepted"] is False, (
        "Manual BATTERY command (-3500W) exceeding max_charge_w/max_discharge_w=3000W "
        f"must be REJECTED (not clamped); got {res_neg}"
    )

    if callable(getattr(gw, "get_status", None)):
        status = gw.get_status()
        assert set(status.keys()) == EXPECTED_GATEWAY_STATUS_KEYS
        combined = " ".join(
            str(v)
            for v in (
                res_pos["status"],
                res_pos["reason"],
                res_neg["status"],
                res_neg["reason"],
                status.get("last_error_code", ""),
            )
        )
        assert ErrorCode.OUT_OF_BOUNDS_BATTERY.value in combined or (
            "OUT_OF_BOUNDS" in combined
        ), f"Expected OUT_OF_BOUNDS_BATTERY indicator; got {combined!r}"


def test_manual_battery_command_enforces_asymmetric_charge_and_discharge_bounds() -> None:
    gw, sim = _create_gateway_and_sim()
    sim.set_grid_and_pv(
        pv_generation_w=2000.0,
        base_house_load_w=1000.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=24.0,
    )

    # Case A: high charge cap, low discharge cap
    sim.set_battery_state(
        soc_pct=50.0,
        max_charge_w=4000.0,
        max_discharge_w=1500.0,
        capacity_wh=10000.0,
    )
    _sync_gateway_cycle(gw, sim)
    pos_a = _dispatch_battery_command(gw, 2500.0)
    neg_a = _dispatch_battery_command(gw, -2500.0)
    assert {pos_a["accepted"], neg_a["accepted"]} == {True, False}, (
        "With asymmetric limits (4000W vs 1500W), one direction of 2500W must be "
        f"accepted and the other rejected; got pos={pos_a}, neg={neg_a}"
    )

    # Case B: low charge cap, high discharge cap (reversed)
    sim.set_battery_state(
        soc_pct=50.0,
        max_charge_w=1500.0,
        max_discharge_w=4000.0,
        capacity_wh=10000.0,
    )
    _sync_gateway_cycle(gw, sim)
    pos_b = _dispatch_battery_command(gw, 2500.0)
    neg_b = _dispatch_battery_command(gw, -2500.0)
    assert {pos_b["accepted"], neg_b["accepted"]} == {True, False}, (
        "With reversed asymmetric limits (1500W vs 4000W), one direction of 2500W must "
        f"be accepted and the other rejected; got pos={pos_b}, neg={neg_b}"
    )
    assert pos_a["accepted"] != pos_b["accepted"]
    assert neg_a["accepted"] != neg_b["accepted"]


def test_manual_battery_command_accepts_in_bounds_and_rejects_non_finite() -> None:
    gw, sim = _create_gateway_and_sim()
    sim.set_grid_and_pv(
        pv_generation_w=2500.0,
        base_house_load_w=1000.0,
        tariff_zone="NORMAL",
        control_bus_voltage_v=24.0,
    )
    sim.set_battery_state(
        soc_pct=50.0,
        max_charge_w=5000.0,
        max_discharge_w=5000.0,
        capacity_wh=10000.0,
    )
    _sync_gateway_cycle(gw, sim)

    in_pos = _dispatch_battery_command(gw, 2000.0)
    in_neg = _dispatch_battery_command(gw, -2000.0)
    assert in_pos["accepted"] is True, f"Expected +2000W within 5000W cap accepted; got {in_pos}"
    assert in_neg["accepted"] is True, f"Expected -2000W within 5000W cap accepted; got {in_neg}"

    for bad_val in (math.nan, math.inf, -math.inf):
        res_bad = _dispatch_battery_command(gw, bad_val)
        assert res_bad["accepted"] is False, (
            f"Non-finite manual BATTERY value {bad_val!r} must be rejected; got {res_bad}"
        )
