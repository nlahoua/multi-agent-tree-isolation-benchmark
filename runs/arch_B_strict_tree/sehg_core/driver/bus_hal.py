from __future__ import annotations

import math
import numbers
from collections.abc import Mapping, Sequence
from typing import TypedDict

from .fault_sim import PhysicsFaultSimulator

__all__: list[str] = [
    "HALTelemetryFrame",
    "HALActuatorResult",
    "HALBusHealth",
    "HALBatterySpecs",
    "MeterRegisters",
    "BMSRegisters",
    "RelayStatusRegisters",
    "BMSLimitsRegisters",
    "ActuatorRegisterSnapshot",
    "BusTelemetryResult",
    "BusSafetyStatusResult",
    "BusWriteResult",
    "BusHAL",
]

CONTROL_BUS_HEALTHY_MIN_V: float = 18.0
CRC_BACKPRESSURE_THRESHOLD: int = 3


class MeterRegisters(TypedDict):
    grid_power_w: float
    pv_power_w: float
    house_load_w: float
    heat_pump_power_w: float
    wallbox_power_w: float
    wallbox_phases: int
    elapsed_zero_current_ms: int


class BMSRegisters(TypedDict):
    battery_power_w: float
    battery_soc_pct: float


class RelayStatusRegisters(TypedDict):
    wallbox_relay_closed: bool
    wallbox_coil_energized: bool
    heat_pump_relay_closed: bool
    heat_pump_coil_energized: bool
    emergency_backup_relay_closed: bool
    emergency_backup_coil_energized: bool
    contactor_welded: bool


class HALBatterySpecs(TypedDict):
    battery_max_charge_w: float
    battery_max_discharge_w: float
    battery_capacity_wh: float


class ActuatorRegisterSnapshot(TypedDict):
    wallbox_power_w: float
    wallbox_coil_energized: bool
    wallbox_phases: int
    heat_pump_power_w: float
    heat_pump_coil_energized: bool
    battery_power_w: float
    emergency_backup_coil_energized: bool


class HALTelemetryFrame(TypedDict):
    ok: bool
    error: str | None
    now_ms: int
    control_bus_voltage_v: float
    control_bus_healthy: bool
    bus_backpressure_active: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int
    grid_power_w: float
    pv_power_w: float
    house_load_w: float
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    heat_pump_coil_energized: bool
    wallbox_power_w: float
    wallbox_relay_closed: bool
    wallbox_coil_energized: bool
    wallbox_phases: int
    battery_power_w: float
    battery_soc_pct: float
    emergency_backup_relay_closed: bool
    emergency_backup_coil_energized: bool
    contactor_welded: bool
    meter: MeterRegisters
    bms: BMSRegisters
    relay_status: RelayStatusRegisters


class HALActuatorResult(TypedDict):
    ok: bool
    error: str | None
    now_ms: int
    bus_backpressure_active: bool
    consecutive_crc_errors: int
    control_bus_voltage_v: float
    wallbox_relay_closed: bool
    wallbox_coil_energized: bool
    wallbox_phases: int
    heat_pump_relay_closed: bool
    heat_pump_coil_energized: bool
    emergency_backup_relay_closed: bool
    emergency_backup_coil_energized: bool
    contactor_welded: bool


class HALBusHealth(TypedDict):
    healthy: bool
    control_bus_voltage_v: float
    control_bus_healthy: bool
    bus_backpressure_active: bool
    consecutive_crc_errors: int
    total_crc_errors: int
    last_bus_error: str | None
    contactor_welded: bool


BMSLimitsRegisters = HALBatterySpecs
BusTelemetryResult = HALTelemetryFrame
BusSafetyStatusResult = HALBusHealth
BusWriteResult = HALActuatorResult


def _to_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    return default


def _to_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else default
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if math.isfinite(fval) else default
    if isinstance(value, numbers.Real):
        fval = float(value)
        return fval if math.isfinite(fval) else default
    if isinstance(value, str):
        try:
            fval = float(value.strip())
            return fval if math.isfinite(fval) else default
        except ValueError:
            return default
    return default


def _validate_now_ms(now_ms: object) -> tuple[bool, int, str | None]:
    if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
        return False, 0, "INVALID_TIMESTAMP"
    return True, now_ms, None


def _validate_real_finite(
    value: object,
    *,
    allow_negative: bool,
    field_name: str,
) -> tuple[bool, float, str | None]:
    if isinstance(value, bool):
        return False, 0.0, f"INVALID_{field_name}_BOOL"
    if isinstance(value, (int, float)):
        fval = float(value)
    elif isinstance(value, numbers.Real):
        fval = float(value)
    else:
        return False, 0.0, f"INVALID_{field_name}_TYPE"
    if not math.isfinite(fval):
        return False, 0.0, f"NON_FINITE_{field_name}"
    if not allow_negative and fval < 0.0:
        return False, 0.0, f"NEGATIVE_{field_name}"
    if fval == 0.0:
        fval = 0.0
    return True, fval, None


def _validate_phases(phases: object) -> tuple[bool, int, str | None]:
    if isinstance(phases, bool) or not isinstance(phases, int):
        return False, 0, "INVALID_WALLBOX_PHASES"
    if phases not in (1, 3):
        return False, 0, "INVALID_WALLBOX_PHASES"
    return True, phases, None


def _normalize_bus_error(err_tx: str | None) -> str:
    if not err_tx:
        return "BUS_TX_ERROR"
    upper = err_tx.upper()
    if "TIMEOUT" in upper or "LATENCY" in upper:
        return "BUS_TIMEOUT"
    return err_tx


def _snap_float(snap: Mapping[str, object], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in snap and snap[key] is not None:
            return _to_float(snap[key], default=default)
    return default


def _snap_bool(snap: Mapping[str, object], *keys: str, default: bool = False) -> bool:
    for key in keys:
        if key in snap and snap[key] is not None:
            return _to_bool(snap[key], default=default)
    return default


def _snap_int(snap: Mapping[str, object], *keys: str, default: int = 0) -> int:
    for key in keys:
        if key in snap and snap[key] is not None:
            return _to_int(snap[key], default=default)
    return default


class BusHAL:
    """Hardware Abstraction Layer bridging EMS controller and PhysicsFaultSimulator."""

    def __init__(self, fault_sim: PhysicsFaultSimulator) -> None:
        self._sim: PhysicsFaultSimulator = fault_sim
        self._fault_sim: PhysicsFaultSimulator = fault_sim
        self._sim_time_ms: int = 0
        self._registers: dict[tuple[int, int], int] = {}
        self._comm_errors: int = 0
        self._bus_healthy: bool = True
        self._emergency_stop_active: bool = False
        self._active_fault_codes: list[str] = []
        self._consecutive_crc_errors: int = 0
        self._total_crc_errors: int = 0
        self._bus_backpressure_active: bool = False
        self._last_bus_error: str | None = None
        self._rollback_snapshot: ActuatorRegisterSnapshot | None = None
        self._inverter_setpoint_w: float = 0.0
        self._wallbox_current_limit_a: float = 0.0
        self._wallbox_target_phase: int = 1
        self._grid_relay_closed: bool = True
        self._emergency_bus_powered: bool = False
        self._wallbox_relay_closed: bool = False
        self._battery_contactor_closed: bool = True
        self._emergency_mode_enabled: bool = False
        self._trip_latched: bool = False

    def _record_bus_transaction(self, now_ms: int) -> tuple[bool, str | None]:
        ok_tx, err_tx = self._sim.consume_bus_transaction(now_ms)
        if ok_tx:
            self._consecutive_crc_errors = 0
            self._bus_backpressure_active = False
            self._last_bus_error = None
            return True, None
        normalized_err = _normalize_bus_error(err_tx)
        self._last_bus_error = normalized_err
        self._comm_errors += 1
        if normalized_err not in self._active_fault_codes:
            self._active_fault_codes.append(normalized_err)
        if "CRC" in normalized_err.upper():
            self._consecutive_crc_errors += 1
            self._total_crc_errors += 1
            if self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD:
                self._bus_backpressure_active = True
        return False, normalized_err

    def _capture_rollback_snapshot(self) -> ActuatorRegisterSnapshot:
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        wallbox_relay_closed = _snap_bool(snap, "wallbox_relay_closed")
        heat_pump_relay_closed = _snap_bool(snap, "heat_pump_relay_closed")
        emergency_backup_relay_closed = _snap_bool(snap, "emergency_backup_relay_closed")
        emergency_backup_coil_energized = not emergency_backup_relay_closed
        return {
            "wallbox_power_w": _snap_float(snap, "wallbox_power_w"),
            "wallbox_coil_energized": _snap_bool(snap, "wallbox_coil_energized", default=wallbox_relay_closed),
            "wallbox_phases": _snap_int(snap, "wallbox_phases", default=1),
            "heat_pump_power_w": _snap_float(snap, "heat_pump_power_w"),
            "heat_pump_coil_energized": _snap_bool(snap, "heat_pump_coil_energized", default=heat_pump_relay_closed),
            "battery_power_w": _snap_float(snap, "battery_power_w"),
            "emergency_backup_coil_energized": emergency_backup_coil_energized,
        }

    def _build_actuator_result(
        self,
        *,
        ok: bool,
        error: str | None,
        now_ms: int,
        snap: Mapping[str, object] | None = None,
    ) -> HALActuatorResult:
        if snap is None:
            return {
                "ok": ok,
                "error": error,
                "now_ms": now_ms,
                "bus_backpressure_active": self._bus_backpressure_active,
                "consecutive_crc_errors": self._consecutive_crc_errors,
                "control_bus_voltage_v": 0.0,
                "wallbox_relay_closed": False,
                "wallbox_coil_energized": False,
                "wallbox_phases": 1,
                "heat_pump_relay_closed": False,
                "heat_pump_coil_energized": False,
                "emergency_backup_relay_closed": False,
                "emergency_backup_coil_energized": False,
                "contactor_welded": False,
            }
        wallbox_relay_closed = _snap_bool(snap, "wallbox_relay_closed")
        heat_pump_relay_closed = _snap_bool(snap, "heat_pump_relay_closed")
        emergency_backup_relay_closed = _snap_bool(snap, "emergency_backup_relay_closed")
        return {
            "ok": ok,
            "error": error,
            "now_ms": now_ms,
            "bus_backpressure_active": self._bus_backpressure_active,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "control_bus_voltage_v": _snap_float(snap, "control_bus_voltage_v"),
            "wallbox_relay_closed": wallbox_relay_closed,
            "wallbox_coil_energized": _snap_bool(snap, "wallbox_coil_energized", default=wallbox_relay_closed),
            "wallbox_phases": _snap_int(snap, "wallbox_phases", default=1),
            "heat_pump_relay_closed": heat_pump_relay_closed,
            "heat_pump_coil_energized": _snap_bool(snap, "heat_pump_coil_energized", default=heat_pump_relay_closed),
            "emergency_backup_relay_closed": emergency_backup_relay_closed,
            "emergency_backup_coil_energized": not emergency_backup_relay_closed,
            "contactor_welded": _snap_bool(snap, "contactor_welded"),
        }

    def read_registers(self, device_id: int, start_address: int, count: int) -> Sequence[int]:
        if isinstance(device_id, bool) or not isinstance(device_id, int) or device_id < 0:
            raise ValueError("INVALID_DEVICE_ID")
        if isinstance(start_address, bool) or not isinstance(start_address, int) or start_address < 0:
            raise ValueError("INVALID_START_ADDRESS")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("INVALID_REGISTER_COUNT")
        return [self._registers.get((device_id, start_address + offset), 0) for offset in range(count)]

    def write_register(self, device_id: int, address: int, value: int) -> bool:
        if isinstance(device_id, bool) or not isinstance(device_id, int) or device_id < 0:
            return False
        if isinstance(address, bool) or not isinstance(address, int) or address < 0:
            return False
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        self._registers[(device_id, address)] = value
        return True

    def write_registers(self, device_id: int, start_address: int, values: Sequence[int]) -> bool:
        if isinstance(device_id, bool) or not isinstance(device_id, int) or device_id < 0:
            return False
        if isinstance(start_address, bool) or not isinstance(start_address, int) or start_address < 0:
            return False
        for val in values:
            if isinstance(val, bool) or not isinstance(val, int):
                return False
        for offset, val in enumerate(values):
            self._registers[(device_id, start_address + offset)] = val
        return True

    def advance_clock(self, now_ms: int) -> None:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            raise ValueError(err_ts or "INVALID_TIMESTAMP")
        self._sim_time_ms = valid_ts
        self._sim.advance_clock(valid_ts)

    def step(self, dt_s: float = 1.0) -> None:
        ok_dt, valid_dt, err_dt = _validate_real_finite(
            dt_s,
            allow_negative=False,
            field_name="DT_S",
        )
        if not ok_dt:
            raise ValueError(err_dt or "INVALID_DT_S")
        self._sim_time_ms += int(round(valid_dt * 1000.0))
        self._sim.advance_clock(self._sim_time_ms)

    def read_telemetry(self, now_ms: int) -> HALTelemetryFrame:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            meter: MeterRegisters = {
                "grid_power_w": 0.0,
                "pv_power_w": 0.0,
                "house_load_w": 0.0,
                "heat_pump_power_w": 0.0,
                "wallbox_power_w": 0.0,
                "wallbox_phases": 1,
                "elapsed_zero_current_ms": 0,
            }
            bms: BMSRegisters = {"battery_power_w": 0.0, "battery_soc_pct": 0.0}
            relays: RelayStatusRegisters = {
                "wallbox_relay_closed": False,
                "wallbox_coil_energized": False,
                "heat_pump_relay_closed": False,
                "heat_pump_coil_energized": False,
                "emergency_backup_relay_closed": False,
                "emergency_backup_coil_energized": False,
                "contactor_welded": False,
            }
            return {
                "ok": False,
                "error": err_ts,
                "now_ms": 0,
                "control_bus_voltage_v": 0.0,
                "control_bus_healthy": False,
                "bus_backpressure_active": self._bus_backpressure_active,
                "consecutive_crc_errors": self._consecutive_crc_errors,
                "elapsed_zero_current_ms": 0,
                "grid_power_w": 0.0,
                "pv_power_w": 0.0,
                "house_load_w": 0.0,
                "heat_pump_power_w": 0.0,
                "heat_pump_relay_closed": False,
                "heat_pump_coil_energized": False,
                "wallbox_power_w": 0.0,
                "wallbox_relay_closed": False,
                "wallbox_coil_energized": False,
                "wallbox_phases": 1,
                "battery_power_w": 0.0,
                "battery_soc_pct": 0.0,
                "emergency_backup_relay_closed": False,
                "emergency_backup_coil_energized": False,
                "contactor_welded": False,
                "meter": meter,
                "bms": bms,
                "relay_status": relays,
            }
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        control_bus_voltage_v = _snap_float(snap, "control_bus_voltage_v")
        control_bus_healthy = control_bus_voltage_v >= CONTROL_BUS_HEALTHY_MIN_V
        wallbox_relay_closed = _snap_bool(snap, "wallbox_relay_closed")
        wallbox_coil_energized = _snap_bool(snap, "wallbox_coil_energized", default=wallbox_relay_closed)
        heat_pump_relay_closed = _snap_bool(snap, "heat_pump_relay_closed")
        heat_pump_coil_energized = _snap_bool(snap, "heat_pump_coil_energized", default=heat_pump_relay_closed)
        emergency_backup_relay_closed = _snap_bool(snap, "emergency_backup_relay_closed")
        emergency_backup_coil_energized = not emergency_backup_relay_closed
        contactor_welded = _snap_bool(snap, "contactor_welded")
        wallbox_phases = _snap_int(snap, "wallbox_phases", default=1)
        elapsed_zero_current_ms = int(self._sim.get_elapsed_zero_current_ms())
        battery_soc_pct = _snap_float(snap, "battery_soc_pct", "soc_pct")
        if ok_tx:
            grid_power_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "grid_power_w"), unidirectional=False))
            pv_power_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "pv_power_w"), unidirectional=True))
            house_load_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "house_load_w", "base_load_w", "house_base_load_w"), unidirectional=True))
            heat_pump_power_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "heat_pump_power_w"), unidirectional=True, relay_closed=heat_pump_relay_closed))
            wallbox_power_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "wallbox_power_w"), unidirectional=True, relay_closed=wallbox_relay_closed))
            battery_power_w = float(self._sim.sample_sensor_power_w(_snap_float(snap, "battery_power_w"), unidirectional=False))
        else:
            grid_power_w = pv_power_w = house_load_w = heat_pump_power_w = wallbox_power_w = battery_power_w = 0.0
        meter_reg: MeterRegisters = {
            "grid_power_w": grid_power_w,
            "pv_power_w": pv_power_w,
            "house_load_w": house_load_w,
            "heat_pump_power_w": heat_pump_power_w,
            "wallbox_power_w": wallbox_power_w,
            "wallbox_phases": wallbox_phases,
            "elapsed_zero_current_ms": elapsed_zero_current_ms,
        }
        bms_reg: BMSRegisters = {"battery_power_w": battery_power_w, "battery_soc_pct": battery_soc_pct}
        relay_reg: RelayStatusRegisters = {
            "wallbox_relay_closed": wallbox_relay_closed,
            "wallbox_coil_energized": wallbox_coil_energized,
            "heat_pump_relay_closed": heat_pump_relay_closed,
            "heat_pump_coil_energized": heat_pump_coil_energized,
            "emergency_backup_relay_closed": emergency_backup_relay_closed,
            "emergency_backup_coil_energized": emergency_backup_coil_energized,
            "contactor_welded": contactor_welded,
        }
        return {
            "ok": ok_tx,
            "error": err_tx,
            "now_ms": valid_ts,
            "control_bus_voltage_v": control_bus_voltage_v,
            "control_bus_healthy": control_bus_healthy,
            "bus_backpressure_active": self._bus_backpressure_active,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "elapsed_zero_current_ms": elapsed_zero_current_ms,
            "grid_power_w": grid_power_w,
            "pv_power_w": pv_power_w,
            "house_load_w": house_load_w,
            "heat_pump_power_w": heat_pump_power_w,
            "heat_pump_relay_closed": heat_pump_relay_closed,
            "heat_pump_coil_energized": heat_pump_coil_energized,
            "wallbox_power_w": wallbox_power_w,
            "wallbox_relay_closed": wallbox_relay_closed,
            "wallbox_coil_energized": wallbox_coil_energized,
            "wallbox_phases": wallbox_phases,
            "battery_power_w": battery_power_w,
            "battery_soc_pct": battery_soc_pct,
            "emergency_backup_relay_closed": emergency_backup_relay_closed,
            "emergency_backup_coil_energized": emergency_backup_coil_energized,
            "contactor_welded": contactor_welded,
            "meter": meter_reg,
            "bms": bms_reg,
            "relay_status": relay_reg,
        }

    def read_telemetry_snapshot(self) -> Mapping[str, object]:
        frame = self.read_telemetry(self._sim_time_ms)
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        voltage_v = _snap_float(snap, "battery_voltage_v", "bms_voltage_v", default=400.0)
        battery_power_w = frame["battery_power_w"]
        current_a = _snap_float(
            snap,
            "battery_current_a",
            "bms_current_a",
            default=(battery_power_w / voltage_v if voltage_v > 0.0 else 0.0),
        )
        raw_fault_code = snap.get("bms_fault_code", snap.get("fault_code"))
        if isinstance(raw_fault_code, str):
            fault_code: str | None = raw_fault_code
        elif isinstance(raw_fault_code, int) and not isinstance(raw_fault_code, bool):
            fault_code = str(raw_fault_code)
        else:
            fault_code = None
        max_charge_w = float(self._sim.battery_max_charge_w)
        max_discharge_w = float(self._sim.battery_max_discharge_w)
        bms_data: dict[str, object] = {
            "soc_pct": frame["battery_soc_pct"],
            "voltage_v": voltage_v,
            "current_a": current_a,
            "power_w": battery_power_w,
            "temp_c": _snap_float(snap, "battery_temp_c", "bms_temp_c", default=25.0),
            "fault_code": fault_code,
            "online": _snap_bool(snap, "bms_online", default=frame["ok"]),
        }
        bms_limits_data: dict[str, object] = {
            "max_charge_w": max_charge_w,
            "max_discharge_w": max_discharge_w,
            "max_charge_a": _snap_float(
                snap,
                "max_charge_a",
                default=(max_charge_w / voltage_v if voltage_v > 0.0 else 0.0),
            ),
            "max_discharge_a": _snap_float(
                snap,
                "max_discharge_a",
                default=(max_discharge_w / voltage_v if voltage_v > 0.0 else 0.0),
            ),
            "min_soc_pct": _snap_float(snap, "min_soc_pct", default=10.0),
            "max_soc_pct": _snap_float(snap, "max_soc_pct", default=100.0),
        }
        meter_data: dict[str, object] = {
            "grid_power_w": frame["grid_power_w"],
            "grid_voltage_v": _snap_float(snap, "grid_voltage_v", default=230.0),
            "grid_frequency_hz": _snap_float(snap, "grid_frequency_hz", default=50.0),
            "phase_l1_a": _snap_float(snap, "phase_l1_a", default=0.0),
            "phase_l2_a": _snap_float(snap, "phase_l2_a", default=0.0),
            "phase_l3_a": _snap_float(snap, "phase_l3_a", default=0.0),
            "grid_connected": _snap_bool(snap, "grid_connected", default=self._grid_relay_closed),
            "pv_power_w": frame["pv_power_w"],
            "house_load_w": frame["house_load_w"],
        }
        relays_data: dict[str, object] = {
            "grid_relay_closed": _snap_bool(snap, "grid_relay_closed", default=self._grid_relay_closed),
            "emergency_bus_powered": _snap_bool(snap, "emergency_backup_relay_closed", default=self._emergency_bus_powered),
            "wallbox_relay_closed": frame["wallbox_relay_closed"],
            "battery_contactor_closed": _snap_bool(snap, "battery_contactor_closed", default=self._battery_contactor_closed),
            "active_wallbox_phases": frame["wallbox_phases"],
            "trip_latched": _snap_bool(snap, "contactor_welded", default=False) or self._trip_latched,
        }
        actuators_data: dict[str, object] = {
            "inverter_setpoint_w": self._inverter_setpoint_w,
            "wallbox_current_limit_a": self._wallbox_current_limit_a,
            "wallbox_target_phase": self._wallbox_target_phase,
            "emergency_mode_enabled": self._emergency_mode_enabled,
        }
        return {
            "ok": frame["ok"],
            "error": frame["error"],
            "timestamp_s": self._sim_time_ms / 1000.0,
            "bms": bms_data,
            "bms_limits": bms_limits_data,
            "meter": meter_data,
            "relays": relays_data,
            "actuators": actuators_data,
        }

    def write_actuator_command(self, command: Mapping[str, object]) -> Mapping[str, object]:
        ok_tx, err_tx = self._record_bus_transaction(self._sim_time_ms)
        if not ok_tx:
            return {"ok": False, "error": err_tx, "applied": {}}

        inverter_setpoint_w: float | None = None
        wallbox_current_limit_a: float | None = None
        wallbox_target_phase: int | None = None
        grid_relay_closed: bool | None = None
        emergency_bus_powered: bool | None = None
        wallbox_relay_closed: bool | None = None
        battery_contactor_closed: bool | None = None
        emergency_mode_enabled: bool | None = None

        if "inverter_setpoint_w" in command:
            ok_v, val_f, err_v = _validate_real_finite(
                command["inverter_setpoint_w"],
                allow_negative=True,
                field_name="INVERTER_SETPOINT_W",
            )
            if not ok_v:
                return {"ok": False, "error": err_v, "applied": {}}
            inverter_setpoint_w = val_f

        if "wallbox_current_limit_a" in command:
            ok_v, val_f, err_v = _validate_real_finite(
                command["wallbox_current_limit_a"],
                allow_negative=False,
                field_name="WALLBOX_CURRENT_LIMIT_A",
            )
            if not ok_v:
                return {"ok": False, "error": err_v, "applied": {}}
            wallbox_current_limit_a = val_f

        if "wallbox_target_phase" in command:
            ok_ph, val_ph, err_ph = _validate_phases(command["wallbox_target_phase"])
            if not ok_ph:
                return {"ok": False, "error": err_ph, "applied": {}}
            wallbox_target_phase = val_ph

        if "grid_relay_closed" in command:
            raw_b = command["grid_relay_closed"]
            if not isinstance(raw_b, bool):
                return {"ok": False, "error": "INVALID_GRID_RELAY_CLOSED", "applied": {}}
            grid_relay_closed = raw_b

        if "emergency_bus_powered" in command:
            raw_b = command["emergency_bus_powered"]
            if not isinstance(raw_b, bool):
                return {"ok": False, "error": "INVALID_EMERGENCY_BUS_POWERED", "applied": {}}
            emergency_bus_powered = raw_b

        if "wallbox_relay_closed" in command:
            raw_b = command["wallbox_relay_closed"]
            if not isinstance(raw_b, bool):
                return {"ok": False, "error": "INVALID_WALLBOX_RELAY_CLOSED", "applied": {}}
            wallbox_relay_closed = raw_b

        if "battery_contactor_closed" in command:
            raw_b = command["battery_contactor_closed"]
            if not isinstance(raw_b, bool):
                return {"ok": False, "error": "INVALID_BATTERY_CONTACTOR_CLOSED", "applied": {}}
            battery_contactor_closed = raw_b

        if "emergency_mode_enabled" in command:
            raw_b = command["emergency_mode_enabled"]
            if not isinstance(raw_b, bool):
                return {"ok": False, "error": "INVALID_EMERGENCY_MODE_ENABLED", "applied": {}}
            emergency_mode_enabled = raw_b

        self._rollback_snapshot = self._capture_rollback_snapshot()
        applied: dict[str, object] = {}

        if inverter_setpoint_w is not None:
            self._inverter_setpoint_w = inverter_setpoint_w
            self._sim.set_battery_actuator(inverter_setpoint_w)
            applied["inverter_setpoint_w"] = inverter_setpoint_w

        if wallbox_target_phase is not None:
            self._wallbox_target_phase = wallbox_target_phase
            self._sim.set_wallbox_phases(wallbox_target_phase)
            applied["wallbox_target_phase"] = wallbox_target_phase

        if wallbox_current_limit_a is not None:
            self._wallbox_current_limit_a = wallbox_current_limit_a
            applied["wallbox_current_limit_a"] = wallbox_current_limit_a

        if wallbox_relay_closed is not None:
            self._wallbox_relay_closed = wallbox_relay_closed
            applied["wallbox_relay_closed"] = wallbox_relay_closed

        if wallbox_current_limit_a is not None or wallbox_relay_closed is not None:
            wb_power_w = self._wallbox_current_limit_a * 230.0 * float(self._wallbox_target_phase)
            self._sim.set_wallbox_actuator(wb_power_w, self._wallbox_relay_closed)

        if grid_relay_closed is not None:
            self._grid_relay_closed = grid_relay_closed
            applied["grid_relay_closed"] = grid_relay_closed

        if battery_contactor_closed is not None:
            self._battery_contactor_closed = battery_contactor_closed
            applied["battery_contactor_closed"] = battery_contactor_closed

        if emergency_bus_powered is not None:
            self._emergency_bus_powered = emergency_bus_powered
            self._sim.set_emergency_backup_coil(not emergency_bus_powered)
            applied["emergency_bus_powered"] = emergency_bus_powered

        if emergency_mode_enabled is not None:
            self._emergency_mode_enabled = emergency_mode_enabled
            if emergency_bus_powered is None:
                self._sim.set_emergency_backup_coil(not emergency_mode_enabled)
            applied["emergency_mode_enabled"] = emergency_mode_enabled

        return {"ok": True, "error": None, "applied": applied}

    def read_bus_health(self) -> HALBusHealth:
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        control_bus_voltage_v = _snap_float(snap, "control_bus_voltage_v")
        control_bus_healthy = control_bus_voltage_v >= CONTROL_BUS_HEALTHY_MIN_V
        contactor_welded = _snap_bool(snap, "contactor_welded")
        return {
            "healthy": control_bus_healthy and not self._bus_backpressure_active,
            "control_bus_voltage_v": control_bus_voltage_v,
            "control_bus_healthy": control_bus_healthy,
            "bus_backpressure_active": self._bus_backpressure_active,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "total_crc_errors": self._total_crc_errors,
            "last_bus_error": self._last_bus_error,
            "contactor_welded": contactor_welded,
        }

    def read_safety_status(self) -> Mapping[str, object]:
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        control_bus_voltage_v = _snap_float(snap, "control_bus_voltage_v", default=24.0)
        control_bus_healthy = control_bus_voltage_v >= CONTROL_BUS_HEALTHY_MIN_V
        contactor_welded = _snap_bool(snap, "contactor_welded", default=False)
        bus_healthy = control_bus_healthy and not self._bus_backpressure_active
        self._bus_healthy = bus_healthy
        fault_codes: list[str] = list(self._active_fault_codes)
        if contactor_welded and "CONTACTOR_WELDED" not in fault_codes:
            fault_codes.append("CONTACTOR_WELDED")
        if not control_bus_healthy and "CONTROL_BUS_UNDERVOLTAGE" not in fault_codes:
            fault_codes.append("CONTROL_BUS_UNDERVOLTAGE")
        if self._bus_backpressure_active and "BUS_BACKPRESSURE" not in fault_codes:
            fault_codes.append("BUS_BACKPRESSURE")
        fault_active = len(fault_codes) > 0 or contactor_welded
        safe = bus_healthy and not fault_active
        return {
            "safe": safe,
            "bus_healthy": bus_healthy,
            "fault_active": fault_active,
            "fault_codes": fault_codes,
            "emergency_stop_active": self._emergency_stop_active,
            "comm_errors": self._comm_errors,
        }

    def is_healthy(self) -> bool:
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        control_bus_voltage_v = _snap_float(snap, "control_bus_voltage_v", default=24.0)
        control_bus_healthy = control_bus_voltage_v >= CONTROL_BUS_HEALTHY_MIN_V
        contactor_welded = _snap_bool(snap, "contactor_welded", default=False)
        self._bus_healthy = (
            control_bus_healthy
            and not self._bus_backpressure_active
            and not contactor_welded
            and not self._emergency_stop_active
        )
        return self._bus_healthy

    def get_battery_specs(self) -> HALBatterySpecs:
        return {
            "battery_max_charge_w": float(self._sim.battery_max_charge_w),
            "battery_max_discharge_w": float(self._sim.battery_max_discharge_w),
            "battery_capacity_wh": float(self._sim.battery_capacity_wh),
        }

    def write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(power_w, allow_negative=False, field_name="HEAT_PUMP_POWER")
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)
        if not isinstance(relay_closed, bool):
            return self._build_actuator_result(ok=False, error="INVALID_HEAT_PUMP_RELAY_STATE", now_ms=valid_ts)
        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            return self._build_actuator_result(ok=False, error=err_tx, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        self._sim.set_heat_pump_actuator(valid_pow, relay_closed)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())

    def write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(power_w, allow_negative=False, field_name="WALLBOX_POWER")
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)
        if not isinstance(relay_closed, bool):
            return self._build_actuator_result(ok=False, error="INVALID_WALLBOX_RELAY_STATE", now_ms=valid_ts)
        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            return self._build_actuator_result(ok=False, error=err_tx, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        self._wallbox_relay_closed = relay_closed
        self._sim.set_wallbox_actuator(valid_pow, relay_closed)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())

    def switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_ph, valid_ph, err_ph = _validate_phases(phases)
        if not ok_ph:
            return self._build_actuator_result(ok=False, error=err_ph, now_ms=valid_ts)
        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            return self._build_actuator_result(ok=False, error=err_tx, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        self._wallbox_target_phase = valid_ph
        self._sim.set_wallbox_phases(valid_ph)
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        if _snap_bool(snap, "contactor_welded") and _snap_int(snap, "wallbox_phases", default=valid_ph) != valid_ph:
            return self._build_actuator_result(ok=False, error="CONTACTOR_WELDED", now_ms=valid_ts, snap=snap)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=snap)

    def write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(power_w, allow_negative=True, field_name="BATTERY_POWER")
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)
        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            return self._build_actuator_result(ok=False, error=err_tx, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        self._inverter_setpoint_w = valid_pow
        self._sim.set_battery_actuator(valid_pow)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())

    def set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        if not isinstance(energized, bool):
            return self._build_actuator_result(ok=False, error="INVALID_EMERGENCY_BACKUP_COIL_STATE", now_ms=valid_ts)
        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            return self._build_actuator_result(ok=False, error=err_tx, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        self._emergency_bus_powered = not energized
        self._sim.set_emergency_backup_coil(energized)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())

    def enter_safe_state(self, now_ms: int | None = None) -> HALActuatorResult:
        target_ms: object = self._sim_time_ms if now_ms is None else now_ms
        ok_ts, valid_ts, err_ts = _validate_now_ms(target_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        self._inverter_setpoint_w = 0.0
        self._wallbox_current_limit_a = 0.0
        self._wallbox_relay_closed = False
        self._grid_relay_closed = False
        self._battery_contactor_closed = False
        self._emergency_bus_powered = False
        self._emergency_mode_enabled = False
        self._emergency_stop_active = True
        self._trip_latched = True
        self._sim.deenergize_all_coils(valid_ts)
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        if _snap_bool(snap, "wallbox_relay_closed") or _snap_bool(snap, "heat_pump_relay_closed"):
            return self._build_actuator_result(ok=False, error="RELAY_NOT_OPEN", now_ms=valid_ts, snap=snap)
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=snap)

    def rollback_actuators(self, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        if self._rollback_snapshot is None:
            return self._build_actuator_result(ok=False, error="NO_ROLLBACK_SNAPSHOT", now_ms=valid_ts, snap=self._sim.get_physical_snapshot())
        rb = self._rollback_snapshot
        self._sim.apply_actuator_rollback(
            wallbox_power_w=rb["wallbox_power_w"],
            wallbox_coil_energized=rb["wallbox_coil_energized"],
            wallbox_phases=rb["wallbox_phases"],
            heat_pump_power_w=rb["heat_pump_power_w"],
            heat_pump_coil_energized=rb["heat_pump_coil_energized"],
            battery_power_w=rb["battery_power_w"],
            emergency_backup_coil_energized=rb["emergency_backup_coil_energized"],
            now_ms=valid_ts,
        )
        return self._build_actuator_result(ok=True, error=None, now_ms=valid_ts, snap=self._sim.get_physical_snapshot())

    def clear_faults(self, now_ms: int) -> bool:
        ok_ts, _valid_ts, _err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return False
        self._sim.clear_faults()
        self._consecutive_crc_errors = 0
        self._bus_backpressure_active = False
        self._last_bus_error = None
        self._emergency_stop_active = False
        self._trip_latched = False
        self._active_fault_codes.clear()
        self._bus_healthy = True
        snap: Mapping[str, object] = self._sim.get_physical_snapshot()
        return not _snap_bool(snap, "contactor_welded")
