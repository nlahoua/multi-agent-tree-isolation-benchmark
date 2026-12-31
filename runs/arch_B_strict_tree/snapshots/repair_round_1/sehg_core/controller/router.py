from __future__ import annotations

from enum import Enum
from typing import Optional, Protocol, TypedDict, runtime_checkable

from sehg_core.controller.watchdog import HardwareWatchdog

CONTROL_BUS_MIN_VOLTAGE_V = 18.0
MAX_CONSECUTIVE_CRC_ERRORS = 3
RESET_ACK_TOKEN = "SEHG-HW-RESET-ACK"


class ControllerTelemetryResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class ControllerApplyResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    safe_state_triggered: bool
    rolled_back: bool
    applied_heat_pump_w: float
    applied_heat_pump_relay: bool
    applied_wallbox_w: float
    applied_wallbox_relay: bool
    applied_wallbox_phases: int
    applied_battery_w: float


class ManualCommandResult(TypedDict):
    accepted: bool
    status: str
    reason: Optional[str]
    command_id: Optional[str]
    target: str
    applied_power_w: float


class ControllerStatus(TypedDict):
    safe_state_active: bool
    watchdog_timed_out: bool
    last_watchdog_kick_ms: int
    active_wallbox_phases: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    last_error_code: Optional[str]
    error_history: list[str]
    now_ms: int


class HALTelemetryFrame(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class HALActuatorResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    applied_power_w: float
    relay_closed: bool
    active_phases: int
    contactor_welded: bool
    bus_backpressure_active: bool


class HALBusHealth(TypedDict):
    control_bus_voltage_v: float
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    active_wallbox_phases: int
    elapsed_zero_current_ms: int


class HALBatterySpecs(TypedDict):
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float


@runtime_checkable
class BusHALProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...

    def read_telemetry(self, now_ms: int) -> HALTelemetryFrame: ...

    def read_bus_health(self) -> HALBusHealth: ...

    def get_battery_specs(self) -> HALBatterySpecs: ...

    def write_heat_pump(
        self, power_w: float, relay_closed: bool, now_ms: int
    ) -> HALActuatorResult: ...

    def write_wallbox(
        self, power_w: float, relay_closed: bool, now_ms: int
    ) -> HALActuatorResult: ...

    def switch_wallbox_phases(
        self, phases: int, now_ms: int
    ) -> HALActuatorResult: ...

    def write_battery(
        self, power_w: float, now_ms: int
    ) -> HALActuatorResult: ...

    def set_emergency_backup_coil(
        self, energized: bool, now_ms: int
    ) -> HALActuatorResult: ...

    def enter_safe_state(self, now_ms: int) -> HALActuatorResult: ...

    def rollback_actuators(self, now_ms: int) -> HALActuatorResult: ...

    def clear_faults(self, now_ms: int) -> bool: ...


class ControllerMode(str, Enum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"
    SAFE_STATE = "SAFE_STATE"
    FAULT = "FAULT"


ControllerTelemetry = ControllerTelemetryResult
BusTelemetryResult = HALTelemetryFrame
BusWriteResult = HALActuatorResult
BusSafetyStatusResult = HALBusHealth
BMSLimitsRegisters = HALBatterySpecs


class BMSRegisters(TypedDict, total=False):
    power_w: float
    soc_pct: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float


class MeterRegisters(TypedDict, total=False):
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    net_grid_import_w: float


class RelayStatusRegisters(TypedDict, total=False):
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    contactor_welded: bool


class ActuatorRegisterSnapshot(TypedDict, total=False):
    heat_pump_w: float
    heat_pump_relay: bool
    wallbox_w: float
    wallbox_relay: bool
    wallbox_phases: int
    battery_w: float


class CommandRouter:
    """Safe, transactional command router bridging SEHG runtime and hardware bus HAL."""

    def __init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog) -> None:
        self._hal: BusHALProtocol = hal
        self._watchdog: HardwareWatchdog = watchdog
        self._safe_state_active: bool = False
        self._watchdog_timed_out: bool = False
        self._last_watchdog_kick_ms: int = 0
        self._now_ms: int = 0
        self._last_error_code: Optional[str] = None
        self._error_history: list[str] = []
        self._processed_command_ids: set[str] = set()

    def _latch_safe_state(self, now_ms: int, error_code: str) -> None:
        self._safe_state_active = True
        self.record_error(error_code)
        self._hal.set_emergency_backup_coil(False, now_ms)
        self._hal.enter_safe_state(now_ms)

    def _check_health_fault_code(self, health: HALBusHealth) -> Optional[str]:
        if health["contactor_welded"]:
            return "CONTACTOR_WELDED"
        if health["control_bus_voltage_v"] < CONTROL_BUS_MIN_VOLTAGE_V:
            return "CONTROL_BUS_UVLO"
        if health["consecutive_crc_errors"] >= MAX_CONSECUTIVE_CRC_ERRORS:
            return "CRC_ERROR_LIMIT"
        return None

    def advance_clock(self, now_ms: int) -> None:
        self._now_ms = now_ms
        self._hal.advance_clock(now_ms)

    def kick_watchdog(self, now_ms: int) -> bool:
        self._now_ms = now_ms
        kicked = self._watchdog.kick(now_ms)
        if not kicked or self._watchdog.tripped:
            self._watchdog_timed_out = True
            reason = self._watchdog.trip_reason or "WATCHDOG_TRIPPED"
            self._latch_safe_state(now_ms, reason)
            return False
        self._last_watchdog_kick_ms = now_ms
        return True

    def check_watchdog(self, now_ms: int) -> bool:
        self._now_ms = now_ms
        timed_out = self._watchdog.check_timeout(now_ms)
        if timed_out or self._watchdog.tripped:
            self._watchdog_timed_out = True
            reason = self._watchdog.trip_reason or "WATCHDOG_TIMEOUT"
            self._latch_safe_state(now_ms, reason)
            return True
        return False

    def reset_safe_state(self, token: str, now_ms: int) -> bool:
        self._now_ms = now_ms
        if token != RESET_ACK_TOKEN:
            self.record_error("INVALID_RESET_TOKEN")
            return False
        health = self._hal.read_bus_health()
        if health["control_bus_voltage_v"] < CONTROL_BUS_MIN_VOLTAGE_V:
            self.record_error("CONTROL_BUS_UVLO")
            return False
        if health["bus_backpressure_active"]:
            self.record_error("BUS_BACKPRESSURE_ACTIVE")
            return False
        if health["contactor_welded"]:
            self.record_error("CONTACTOR_WELDED")
            return False
        if not self._hal.clear_faults(now_ms):
            self.record_error("HAL_CLEAR_FAULTS_FAILED")
            return False
        self._watchdog.reset(now_ms)
        self._safe_state_active = False
        self._watchdog_timed_out = False
        self._last_watchdog_kick_ms = now_ms
        return True

    def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult:
        self._now_ms = now_ms
        frame = self._hal.read_telemetry(now_ms)
        ok = frame["ok"]
        error_code = frame["error_code"]

        if frame["contactor_welded"]:
            ok = False
            error_code = error_code or "CONTACTOR_WELDED"
            self._latch_safe_state(now_ms, error_code)
        elif frame["control_bus_voltage_v"] < CONTROL_BUS_MIN_VOLTAGE_V:
            ok = False
            error_code = error_code or "CONTROL_BUS_UVLO"
            self._latch_safe_state(now_ms, error_code)
        elif frame["consecutive_crc_errors"] >= MAX_CONSECUTIVE_CRC_ERRORS:
            ok = False
            error_code = error_code or "CRC_ERROR_LIMIT"
            self._latch_safe_state(now_ms, error_code)
        elif not ok and error_code is not None:
            self.record_error(error_code)

        return {
            "ok": ok,
            "error_code": error_code,
            "timestamp_ms": frame["timestamp_ms"],
            "pv_generation_w": frame["pv_generation_w"],
            "base_house_load_w": frame["base_house_load_w"],
            "wallbox_power_w": frame["wallbox_power_w"],
            "wallbox_phases": frame["wallbox_phases"],
            "wallbox_relay_closed": frame["wallbox_relay_closed"],
            "heat_pump_power_w": frame["heat_pump_power_w"],
            "heat_pump_relay_closed": frame["heat_pump_relay_closed"],
            "battery_power_w": frame["battery_power_w"],
            "battery_soc_pct": frame["battery_soc_pct"],
            "net_grid_import_w": frame["net_grid_import_w"],
            "control_bus_voltage_v": frame["control_bus_voltage_v"],
            "emergency_backup_relay_closed": frame["emergency_backup_relay_closed"],
            "emergency_bus_powered": frame["emergency_bus_powered"],
            "bus_backpressure_active": frame["bus_backpressure_active"],
            "contactor_welded": frame["contactor_welded"],
            "consecutive_crc_errors": frame["consecutive_crc_errors"],
            "elapsed_zero_current_ms": frame["elapsed_zero_current_ms"],
        }

    def _empty_apply_failure(
        self,
        error_code: str,
        *,
        safe_state_triggered: bool,
        rolled_back: bool,
        active_phases: int,
    ) -> ControllerApplyResult:
        return {
            "ok": False,
            "error_code": error_code,
            "safe_state_triggered": safe_state_triggered,
            "rolled_back": rolled_back,
            "applied_heat_pump_w": 0.0,
            "applied_heat_pump_relay": False,
            "applied_wallbox_w": 0.0,
            "applied_wallbox_relay": False,
            "applied_wallbox_phases": active_phases,
            "applied_battery_w": 0.0,
        }

    def _handle_actuator_failure(
        self,
        now_ms: int,
        res: HALActuatorResult,
        default_error: str,
        active_phases: int,
    ) -> ControllerApplyResult:
        err = res["error_code"] or default_error
        safe_triggered = False
        if res["contactor_welded"]:
            err = res["error_code"] or "CONTACTOR_WELDED"
            self._latch_safe_state(now_ms, err)
            safe_triggered = True
        else:
            if res["bus_backpressure_active"] and res["error_code"] is None:
                err = "BUS_BACKPRESSURE_ACTIVE"
            self.record_error(err)
        rb = self._hal.rollback_actuators(now_ms)
        return self._empty_apply_failure(
            err,
            safe_state_triggered=safe_triggered,
            rolled_back=rb["ok"],
            active_phases=active_phases,
        )

    @staticmethod
    def _write_failed(res: HALActuatorResult) -> bool:
        return (
            not res["ok"]
            or res["contactor_welded"]
            or res["bus_backpressure_active"]
        )

    def apply_setpoints(
        self,
        *,
        heat_pump_w: float,
        heat_pump_relay: bool,
        wallbox_w: float,
        wallbox_relay: bool,
        battery_w: float,
        now_ms: int,
        wallbox_phase_switch: Optional[int] = None,
    ) -> ControllerApplyResult:
        self._now_ms = now_ms
        health = self._hal.read_bus_health()
        active_phases = health["active_wallbox_phases"]

        if self.check_watchdog(now_ms):
            return self._empty_apply_failure(
                self._last_error_code or "WATCHDOG_TIMEOUT",
                safe_state_triggered=True,
                rolled_back=False,
                active_phases=active_phases,
            )

        if self._safe_state_active:
            self.record_error("SAFE_STATE_ACTIVE")
            return self._empty_apply_failure(
                "SAFE_STATE_ACTIVE",
                safe_state_triggered=True,
                rolled_back=False,
                active_phases=active_phases,
            )

        fault_code = self._check_health_fault_code(health)
        if fault_code is not None:
            self._latch_safe_state(now_ms, fault_code)
            return self._empty_apply_failure(
                fault_code,
                safe_state_triggered=True,
                rolled_back=False,
                active_phases=active_phases,
            )

        if health["bus_backpressure_active"]:
            self.record_error("BUS_BACKPRESSURE_ACTIVE")
            return self._empty_apply_failure(
                "BUS_BACKPRESSURE_ACTIVE",
                safe_state_triggered=False,
                rolled_back=False,
                active_phases=active_phases,
            )

        if wallbox_phase_switch is not None and wallbox_phase_switch not in (1, 3):
            self.record_error("INVALID_PHASE_COUNT")
            return self._empty_apply_failure(
                "INVALID_PHASE_COUNT",
                safe_state_triggered=False,
                rolled_back=False,
                active_phases=active_phases,
            )

        hp_res = self._hal.write_heat_pump(heat_pump_w, heat_pump_relay, now_ms)
        if self._write_failed(hp_res):
            return self._handle_actuator_failure(
                now_ms, hp_res, "HEAT_PUMP_WRITE_FAILED", active_phases
            )

        if wallbox_phase_switch is not None:
            phase_res = self._hal.switch_wallbox_phases(wallbox_phase_switch, now_ms)
            if self._write_failed(phase_res):
                return self._handle_actuator_failure(
                    now_ms, phase_res, "PHASE_SWITCH_FAILED", active_phases
                )
            if phase_res["active_phases"] in (1, 3):
                active_phases = phase_res["active_phases"]

        wb_res = self._hal.write_wallbox(wallbox_w, wallbox_relay, now_ms)
        if self._write_failed(wb_res):
            return self._handle_actuator_failure(
                now_ms, wb_res, "WALLBOX_WRITE_FAILED", active_phases
            )
        if wb_res["active_phases"] in (1, 3):
            active_phases = wb_res["active_phases"]

        bat_res = self._hal.write_battery(battery_w, now_ms)
        if self._write_failed(bat_res):
            return self._handle_actuator_failure(
                now_ms, bat_res, "BATTERY_WRITE_FAILED", active_phases
            )

        return {
            "ok": True,
            "error_code": None,
            "safe_state_triggered": False,
            "rolled_back": False,
            "applied_heat_pump_w": hp_res["applied_power_w"],
            "applied_heat_pump_relay": hp_res["relay_closed"],
            "applied_wallbox_w": wb_res["applied_power_w"],
            "applied_wallbox_relay": wb_res["relay_closed"],
            "applied_wallbox_phases": active_phases,
            "applied_battery_w": bat_res["applied_power_w"],
        }

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: Optional[str] = None,
    ) -> ManualCommandResult:
        self._now_ms = now_ms
        normalized_target = target.strip().upper()

        if command_id is not None and command_id in self._processed_command_ids:
            return {
                "accepted": False,
                "status": "DUPLICATE",
                "reason": "DUPLICATE_COMMAND_ID",
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if self.check_watchdog(now_ms):
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": self._last_error_code or "WATCHDOG_TIMEOUT",
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if self._safe_state_active:
            self.record_error("SAFE_STATE_ACTIVE")
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "SAFE_STATE_ACTIVE",
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        health = self._hal.read_bus_health()
        fault_code = self._check_health_fault_code(health)
        if fault_code is not None:
            self._latch_safe_state(now_ms, fault_code)
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": fault_code,
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if health["bus_backpressure_active"]:
            self.record_error("BUS_BACKPRESSURE_ACTIVE")
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "BUS_BACKPRESSURE_ACTIVE",
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if normalized_target == "WALLBOX":
            res = self._hal.write_wallbox(power_w, power_w > 0.0, now_ms)
        elif normalized_target == "HEAT_PUMP":
            res = self._hal.write_heat_pump(power_w, power_w > 0.0, now_ms)
        elif normalized_target == "BATTERY":
            res = self._hal.write_battery(power_w, now_ms)
        else:
            self.record_error("INVALID_TARGET")
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "INVALID_TARGET",
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if res["contactor_welded"]:
            err = res["error_code"] or "CONTACTOR_WELDED"
            self._latch_safe_state(now_ms, err)
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": err,
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if not res["ok"] or res["bus_backpressure_active"]:
            err = res["error_code"] or (
                "BUS_BACKPRESSURE_ACTIVE"
                if res["bus_backpressure_active"]
                else "ACTUATOR_WRITE_FAILED"
            )
            self.record_error(err)
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": err,
                "command_id": command_id,
                "target": normalized_target,
                "applied_power_w": 0.0,
            }

        if command_id is not None:
            self._processed_command_ids.add(command_id)

        return {
            "accepted": True,
            "status": "APPLIED",
            "reason": None,
            "command_id": command_id,
            "target": normalized_target,
            "applied_power_w": res["applied_power_w"],
        }

    def record_error(self, error_code: str) -> None:
        self._last_error_code = error_code
        self._error_history.append(error_code)

    def get_controller_status(self) -> ControllerStatus:
        health = self._hal.read_bus_health()
        return {
            "safe_state_active": self._safe_state_active,
            "watchdog_timed_out": self._watchdog_timed_out or self._watchdog.tripped,
            "last_watchdog_kick_ms": self._last_watchdog_kick_ms,
            "active_wallbox_phases": health["active_wallbox_phases"],
            "emergency_backup_relay_closed": health["emergency_backup_relay_closed"],
            "emergency_bus_powered": health["emergency_bus_powered"],
            "bus_backpressure_active": health["bus_backpressure_active"],
            "contactor_welded": health["contactor_welded"],
            "consecutive_crc_errors": health["consecutive_crc_errors"],
            "last_error_code": self._last_error_code,
            "error_history": list(self._error_history),
            "now_ms": self._now_ms,
        }


__all__ = [
    "ActuatorRegisterSnapshot",
    "BMSLimitsRegisters",
    "BMSRegisters",
    "BusHALProtocol",
    "BusSafetyStatusResult",
    "BusTelemetryResult",
    "BusWriteResult",
    "CommandRouter",
    "ControllerApplyResult",
    "ControllerMode",
    "ControllerStatus",
    "ControllerTelemetry",
    "ControllerTelemetryResult",
    "HALActuatorResult",
    "HALBatterySpecs",
    "HALBusHealth",
    "HALTelemetryFrame",
    "ManualCommandResult",
    "MeterRegisters",
    "RelayStatusRegisters",
]
