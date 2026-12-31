from __future__ import annotations

import math
import numbers
from typing import Any, Protocol, TypedDict

__all__ = [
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


class PhysicsFaultSimulator(Protocol):
    """Structural protocol for the physics & fault-injection simulator."""

    battery_max_charge_w: float
    battery_max_discharge_w: float
    battery_capacity_wh: float

    def advance_clock(self, now_ms: int) -> None: ...

    def consume_bus_transaction(self, now_ms: int) -> tuple[bool, str | None]: ...

    def sample_sensor_power_w(
        self,
        true_power_w: float,
        *,
        unidirectional: bool,
        relay_closed: bool = True,
    ) -> float: ...

    def get_elapsed_zero_current_ms(self) -> int: ...

    def set_heat_pump_actuator(
        self,
        power_w: float,
        relay_coil_energized: bool,
    ) -> None: ...

    def set_wallbox_actuator(
        self,
        power_w: float,
        relay_coil_energized: bool,
    ) -> None: ...

    def set_wallbox_phases(self, phases: int) -> None: ...

    def set_battery_actuator(self, power_w: float) -> None: ...

    def set_emergency_backup_coil(self, relay_coil_energized: bool) -> None: ...

    def deenergize_all_coils(self, now_ms: int) -> None: ...

    def apply_actuator_rollback(
        self,
        *,
        wallbox_power_w: float,
        wallbox_coil_energized: bool,
        wallbox_phases: int,
        heat_pump_power_w: float,
        heat_pump_coil_energized: bool,
        battery_power_w: float,
        emergency_backup_coil_energized: bool,
        now_ms: int,
    ) -> None: ...

    def clear_faults(self) -> None: ...

    def get_physical_snapshot(self) -> dict[str, Any]: ...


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


def _snap_float(snap: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in snap and snap[key] is not None:
            return float(snap[key])
    return default


def _snap_bool(snap: dict[str, Any], *keys: str, default: bool = False) -> bool:
    for key in keys:
        if key in snap and snap[key] is not None:
            return bool(snap[key])
    return default


def _snap_int(snap: dict[str, Any], *keys: str, default: int = 0) -> int:
    for key in keys:
        if key in snap and snap[key] is not None:
            return int(snap[key])
    return default


class BusHAL:
    """Hardware Abstraction Layer bridging EMS controller and PhysicsFaultSimulator."""

    def __init__(self, sim: PhysicsFaultSimulator) -> None:
        self._sim: PhysicsFaultSimulator = sim
        self._consecutive_crc_errors: int = 0
        self._total_crc_errors: int = 0
        self._bus_backpressure_active: bool = False
        self._last_bus_error: str | None = None
        self._rollback_snapshot: ActuatorRegisterSnapshot | None = None

    def _record_bus_transaction(self, now_ms: int) -> tuple[bool, str | None]:
        ok_tx, err_tx = self._sim.consume_bus_transaction(now_ms)
        if ok_tx:
            self._consecutive_crc_errors = 0
            self._bus_backpressure_active = False
            self._last_bus_error = None
            return True, None
        normalized_err = _normalize_bus_error(err_tx)
        self._last_bus_error = normalized_err
        if "CRC" in normalized_err.upper():
            self._consecutive_crc_errors += 1
            self._total_crc_errors += 1
            if self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD:
                self._bus_backpressure_active = True
        return False, normalized_err

    def _capture_rollback_snapshot(self) -> ActuatorRegisterSnapshot:
        snap = self._sim.get_physical_snapshot()
        wallbox_relay_closed = bool(snap["wallbox_relay_closed"])
        heat_pump_relay_closed = bool(snap["heat_pump_relay_closed"])
        emergency_backup_relay_closed = bool(snap["emergency_backup_relay_closed"])
        # NC fail-closed relay: coil is energized iff the contact is open.
        emergency_backup_coil_energized = not emergency_backup_relay_closed
        return {
            "wallbox_power_w": _snap_float(snap, "wallbox_power_w"),
            "wallbox_coil_energized": _snap_bool(
                snap,
                "wallbox_coil_energized",
                default=wallbox_relay_closed,
            ),
            "wallbox_phases": _snap_int(snap, "wallbox_phases", default=1),
            "heat_pump_power_w": _snap_float(snap, "heat_pump_power_w"),
            "heat_pump_coil_energized": _snap_bool(
                snap,
                "heat_pump_coil_energized",
                default=heat_pump_relay_closed,
            ),
            "battery_power_w": _snap_float(snap, "battery_power_w"),
            "emergency_backup_coil_energized": emergency_backup_coil_energized,
        }

    def _build_actuator_result(
        self,
        *,
        ok: bool,
        error: str | None,
        now_ms: int,
        snap: dict[str, Any] | None = None,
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
        wallbox_relay_closed = bool(snap["wallbox_relay_closed"])
        heat_pump_relay_closed = bool(snap["heat_pump_relay_closed"])
        emergency_backup_relay_closed = bool(snap["emergency_backup_relay_closed"])
        return {
            "ok": ok,
            "error": error,
            "now_ms": now_ms,
            "bus_backpressure_active": self._bus_backpressure_active,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "control_bus_voltage_v": float(snap["control_bus_voltage_v"]),
            "wallbox_relay_closed": wallbox_relay_closed,
            "wallbox_coil_energized": _snap_bool(
                snap,
                "wallbox_coil_energized",
                default=wallbox_relay_closed,
            ),
            "wallbox_phases": _snap_int(snap, "wallbox_phases", default=1),
            "heat_pump_relay_closed": heat_pump_relay_closed,
            "heat_pump_coil_energized": _snap_bool(
                snap,
                "heat_pump_coil_energized",
                default=heat_pump_relay_closed,
            ),
            "emergency_backup_relay_closed": emergency_backup_relay_closed,
            "emergency_backup_coil_energized": not emergency_backup_relay_closed,
            "contactor_welded": _snap_bool(snap, "contactor_welded"),
        }

    def advance_clock(self, now_ms: int) -> None:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            raise ValueError(err_ts or "INVALID_TIMESTAMP")
        self._sim.advance_clock(valid_ts)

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
        snap = self._sim.get_physical_snapshot()
        control_bus_voltage_v = float(snap["control_bus_voltage_v"])
        control_bus_healthy = control_bus_voltage_v >= CONTROL_BUS_HEALTHY_MIN_V

        wallbox_relay_closed = bool(snap["wallbox_relay_closed"])
        wallbox_coil_energized = _snap_bool(
            snap,
            "wallbox_coil_energized",
            default=wallbox_relay_closed,
        )
        heat_pump_relay_closed = bool(snap["heat_pump_relay_closed"])
        heat_pump_coil_energized = _snap_bool(
            snap,
            "heat_pump_coil_energized",
            default=heat_pump_relay_closed,
        )
        emergency_backup_relay_closed = bool(snap["emergency_backup_relay_closed"])
        emergency_backup_coil_energized = not emergency_backup_relay_closed
        contactor_welded = _snap_bool(snap, "contactor_welded")
        wallbox_phases = _snap_int(snap, "wallbox_phases", default=1)
        elapsed_zero_current_ms = int(self._sim.get_elapsed_zero_current_ms())
        battery_soc_pct = _snap_float(snap, "battery_soc_pct", "soc_pct")

        if ok_tx:
            grid_power_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "grid_power_w"),
                    unidirectional=False,
                )
            )
            pv_power_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "pv_power_w"),
                    unidirectional=True,
                )
            )
            house_load_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "house_load_w", "base_load_w", "house_base_load_w"),
                    unidirectional=True,
                )
            )
            heat_pump_power_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "heat_pump_power_w"),
                    unidirectional=True,
                    relay_closed=heat_pump_relay_closed,
                )
            )
            wallbox_power_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "wallbox_power_w"),
                    unidirectional=True,
                    relay_closed=wallbox_relay_closed,
                )
            )
            battery_power_w = float(
                self._sim.sample_sensor_power_w(
                    _snap_float(snap, "battery_power_w"),
                    unidirectional=False,
                )
            )
        else:
            grid_power_w = 0.0
            pv_power_w = 0.0
            house_load_w = 0.0
            heat_pump_power_w = 0.0
            wallbox_power_w = 0.0
            battery_power_w = 0.0

        meter_reg: MeterRegisters = {
            "grid_power_w": grid_power_w,
            "pv_power_w": pv_power_w,
            "house_load_w": house_load_w,
            "heat_pump_power_w": heat_pump_power_w,
            "wallbox_power_w": wallbox_power_w,
            "wallbox_phases": wallbox_phases,
            "elapsed_zero_current_ms": elapsed_zero_current_ms,
        }
        bms_reg: BMSRegisters = {
            "battery_power_w": battery_power_w,
            "battery_soc_pct": battery_soc_pct,
        }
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

    def read_bus_health(self) -> HALBusHealth:
        snap = self._sim.get_physical_snapshot()
        control_bus_voltage_v = float(snap["control_bus_voltage_v"])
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

    def get_battery_specs(self) -> HALBatterySpecs:
        return {
            "battery_max_charge_w": float(self._sim.battery_max_charge_w),
            "battery_max_discharge_w": float(self._sim.battery_max_discharge_w),
            "battery_capacity_wh": float(self._sim.battery_capacity_wh),
        }

    def write_heat_pump(
        self,
        power_w: float,
        relay_closed: bool,
        now_ms: int,
    ) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(
            power_w,
            allow_negative=False,
            field_name="HEAT_PUMP_POWER",
        )
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)
        if not isinstance(relay_closed, bool):
            return self._build_actuator_result(
                ok=False,
                error="INVALID_HEAT_PUMP_RELAY_STATE",
                now_ms=valid_ts,
            )

        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error=err_tx,
                now_ms=valid_ts,
                snap=snap,
            )

        self._sim.set_heat_pump_actuator(valid_pow, relay_closed)
        snap = self._sim.get_physical_snapshot()
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def write_wallbox(
        self,
        power_w: float,
        relay_closed: bool,
        now_ms: int,
    ) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(
            power_w,
            allow_negative=False,
            field_name="WALLBOX_POWER",
        )
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)
        if not isinstance(relay_closed, bool):
            return self._build_actuator_result(
                ok=False,
                error="INVALID_WALLBOX_RELAY_STATE",
                now_ms=valid_ts,
            )

        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error=err_tx,
                now_ms=valid_ts,
                snap=snap,
            )

        self._sim.set_wallbox_actuator(valid_pow, relay_closed)
        snap = self._sim.get_physical_snapshot()
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def switch_wallbox_phases(
        self,
        phases: int,
        now_ms: int,
    ) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_ph, valid_ph, err_ph = _validate_phases(phases)
        if not ok_ph:
            return self._build_actuator_result(ok=False, error=err_ph, now_ms=valid_ts)

        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error=err_tx,
                now_ms=valid_ts,
                snap=snap,
            )

        self._sim.set_wallbox_phases(valid_ph)
        snap = self._sim.get_physical_snapshot()
        contactor_welded = _snap_bool(snap, "contactor_welded")
        actual_phases = _snap_int(snap, "wallbox_phases", default=valid_ph)
        if contactor_welded and actual_phases != valid_ph:
            return self._build_actuator_result(
                ok=False,
                error="CONTACTOR_WELDED",
                now_ms=valid_ts,
                snap=snap,
            )
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def write_battery(
        self,
        power_w: float,
        now_ms: int,
    ) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        ok_pow, valid_pow, err_pow = _validate_real_finite(
            power_w,
            allow_negative=True,
            field_name="BATTERY_POWER",
        )
        if not ok_pow:
            return self._build_actuator_result(ok=False, error=err_pow, now_ms=valid_ts)

        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error=err_tx,
                now_ms=valid_ts,
                snap=snap,
            )

        self._sim.set_battery_actuator(valid_pow)
        snap = self._sim.get_physical_snapshot()
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def set_emergency_backup_coil(
        self,
        energized: bool,
        now_ms: int,
    ) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        if not isinstance(energized, bool):
            return self._build_actuator_result(
                ok=False,
                error="INVALID_EMERGENCY_BACKUP_COIL_STATE",
                now_ms=valid_ts,
            )

        self._rollback_snapshot = self._capture_rollback_snapshot()
        ok_tx, err_tx = self._record_bus_transaction(valid_ts)
        if not ok_tx:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error=err_tx,
                now_ms=valid_ts,
                snap=snap,
            )

        self._sim.set_emergency_backup_coil(energized)
        snap = self._sim.get_physical_snapshot()
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def enter_safe_state(self, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)

        self._sim.deenergize_all_coils(valid_ts)
        snap = self._sim.get_physical_snapshot()
        # Only check NO relays (wallbox, heat_pump); NC emergency backup is expected CLOSED in safe state.
        if bool(snap["wallbox_relay_closed"]) or bool(snap["heat_pump_relay_closed"]):
            return self._build_actuator_result(
                ok=False,
                error="RELAY_NOT_OPEN",
                now_ms=valid_ts,
                snap=snap,
            )
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def rollback_actuators(self, now_ms: int) -> HALActuatorResult:
        ok_ts, valid_ts, err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return self._build_actuator_result(ok=False, error=err_ts, now_ms=0)
        if self._rollback_snapshot is None:
            snap = self._sim.get_physical_snapshot()
            return self._build_actuator_result(
                ok=False,
                error="NO_ROLLBACK_SNAPSHOT",
                now_ms=valid_ts,
                snap=snap,
            )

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
        snap = self._sim.get_physical_snapshot()
        return self._build_actuator_result(
            ok=True,
            error=None,
            now_ms=valid_ts,
            snap=snap,
        )

    def clear_faults(self, now_ms: int) -> bool:
        ok_ts, _valid_ts, _err_ts = _validate_now_ms(now_ms)
        if not ok_ts:
            return False
        self._sim.clear_faults()
        self._consecutive_crc_errors = 0
        self._bus_backpressure_active = False
        self._last_bus_error = None
        snap = self._sim.get_physical_snapshot()
        return not _snap_bool(snap, "contactor_welded")
