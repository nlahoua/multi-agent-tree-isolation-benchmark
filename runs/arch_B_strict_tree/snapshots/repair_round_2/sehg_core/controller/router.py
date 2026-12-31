"""Safety-critical hardware command router for the SEHG controller.

Enforces watchdog polarity, safe-state latching and tokened recovery,
strict finite/bounds validation, asymmetric NO/NC relay semantics,
15.0% BMS UVLO discharge blocking, bus backpressure/timeout rollback with
5000 ms load-shedding cooldown, sliding-window manual rate limiting, and
atomic 1P/3P wallbox phase switching.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
import math
import numbers
from typing import Protocol, TypedDict

RESET_ACK_TOKEN: str = "SEHG-HW-RESET-ACK"
MIN_CONTROL_BUS_VOLTAGE_V: float = 18.0
MAX_LOAD_POWER_W: float = 11000.0
BMS_UVLO_SOC_PCT: float = 15.0
CRC_BACKPRESSURE_THRESHOLD: int = 3
LATENCY_TIMEOUT_MS: float = 100.0
THROTTLE_COOLDOWN_MS: int = 5000
PHASE_SWITCH_DEAD_TIME_MS: int = 3000
MANUAL_RATE_LIMIT_COUNT: int = 5
MANUAL_RATE_LIMIT_WINDOW_MS: int = 1000

_TIMEOUT_OR_BACKPRESSURE_CODES: frozenset[str] = frozenset(
    {
        "LATENCY_SPIKE",
        "TIMEOUT",
        "BUS_TIMEOUT",
        "BACKPRESSURE",
        "BUS_BACKPRESSURE",
        "CRC_BACKPRESSURE",
    }
)


class _HALTelemetryFrameBase(TypedDict, total=False):
    now_ms: int
    timestamp_ms: int
    pv_power_w: float
    grid_power_w: float
    load_power_w: float
    heat_pump_power_w: float
    wallbox_power_w: float
    wallbox_phases: int
    active_wallbox_phases: int
    wallbox_relay_closed: bool
    battery_power_w: float
    soc_pct: float
    battery_soc_pct: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    crc_error: bool
    latency_ms: float


class HALTelemetryFrame(_HALTelemetryFrameBase):
    """Telemetry frame returned by the bus HAL."""


class _HALActuatorResultRequired(TypedDict):
    ok: bool


class HALActuatorResult(_HALActuatorResultRequired, total=False):
    """Result returned by HAL actuator write and fault-control methods."""

    error_code: str | None
    latency_ms: float
    crc_error: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    bounce_ms: int
    active_phases: int
    applied_power_w: float
    detail: str


class _HALBusHealthRequired(TypedDict):
    control_bus_voltage_v: float
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int


class HALBusHealth(_HALBusHealthRequired, total=False):
    """Bus health snapshot returned by the HAL."""

    latency_ms: float
    crc_error: bool


class _HALBatterySpecsRequired(TypedDict):
    max_charge_w: float
    max_discharge_w: float


class HALBatterySpecs(_HALBatterySpecsRequired, total=False):
    """Battery electrical limits returned by the HAL."""

    min_soc_pct: float
    max_soc_pct: float
    capacity_wh: float


class ControllerTelemetryResult(TypedDict):
    """Normalized telemetry result returned by ``CommandRouter.read_telemetry``."""

    ok: bool
    now_ms: int
    pv_power_w: float
    grid_power_w: float
    load_power_w: float
    heat_pump_power_w: float
    wallbox_power_w: float
    wallbox_phases: int
    battery_power_w: float
    soc_pct: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    safe_state_active: bool
    error_code: str | None


class ControllerApplyResult(TypedDict):
    """Result returned by ``CommandRouter.apply_setpoints``."""

    ok: bool
    status: str
    error_code: str | None
    rolled_back: bool
    throttled: bool
    safe_state_active: bool
    now_ms: int


class ManualCommandResult(TypedDict):
    """Result returned by ``CommandRouter.dispatch_manual_command``."""

    accepted: bool
    status: str
    command_id: str
    target: str
    error_code: str | None
    now_ms: int


class ControllerStatus(TypedDict):
    """Full status snapshot returned by ``CommandRouter.get_controller_status``."""

    safe_state_active: bool
    watchdog_timed_out: bool
    last_watchdog_kick_ms: int
    active_wallbox_phases: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    last_error_code: str | None
    error_history: list[str]
    now_ms: int


class BusHALProtocol(Protocol):
    """Protocol defining the 12 hardware abstraction layer operations."""

    def advance_clock(self, delta_ms: int) -> int | None: ...

    def read_telemetry(self) -> HALTelemetryFrame: ...

    def read_bus_health(self) -> HALBusHealth: ...

    def get_battery_specs(self) -> HALBatterySpecs: ...

    def write_heat_pump(self, power_w: float, now_ms: int) -> HALActuatorResult: ...

    def write_wallbox(self, power_w: float, now_ms: int) -> HALActuatorResult: ...

    def switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult: ...

    def write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult: ...

    def set_emergency_backup_coil(
        self, energized: bool, now_ms: int
    ) -> HALActuatorResult: ...

    def enter_safe_state(self, now_ms: int) -> HALActuatorResult: ...

    def rollback_actuators(self, now_ms: int) -> HALActuatorResult: ...

    def clear_faults(self, now_ms: int) -> HALActuatorResult: ...


class WatchdogProtocol(Protocol):
    """Protocol matching ``sehg_core.controller.watchdog``."""

    @property
    def tripped(self) -> bool: ...

    @property
    def trip_reason(self) -> str | None: ...

    def kick(self, now_ms: int) -> bool: ...

    def check_timeout(self, now_ms: int) -> bool: ...

    def reset(self, now_ms: int) -> None: ...

    def reset_safe_state(
        self,
        token: str,
        now_ms: int,
        control_bus_voltage_v: float = ...,
        bus_backpressure_active: bool = ...,
    ) -> bool: ...

    def latch_fault(self, reason: str) -> None: ...


class _DefaultWatchdog:
    """Fallback software watchdog when none is injected."""

    def __init__(self, initial_now_ms: int = 0) -> None:
        self._last_kick_ms: int = initial_now_ms
        self._tripped: bool = False
        self._trip_reason: str | None = None

    @property
    def tripped(self) -> bool:
        return self._tripped

    @property
    def trip_reason(self) -> str | None:
        return self._trip_reason

    def kick(self, now_ms: int) -> bool:
        if self._tripped:
            return False
        dt_ms = now_ms - self._last_kick_ms
        if dt_ms < 20 or dt_ms > 50:
            self.latch_fault("WATCHDOG_WINDOW_VIOLATION")
            return False
        self._last_kick_ms = now_ms
        return True

    def check_timeout(self, now_ms: int) -> bool:
        if self._tripped:
            return True
        if (now_ms - self._last_kick_ms) > 50:
            self.latch_fault("WATCHDOG_TIMEOUT")
            return True
        return False

    def reset(self, now_ms: int) -> None:
        self._last_kick_ms = now_ms
        self._tripped = False
        self._trip_reason = None

    def reset_safe_state(
        self,
        token: str,
        now_ms: int,
        control_bus_voltage_v: float = 0.0,
        bus_backpressure_active: bool = False,
    ) -> bool:
        if token != RESET_ACK_TOKEN:
            return False
        if (
            not math.isfinite(control_bus_voltage_v)
            or control_bus_voltage_v < MIN_CONTROL_BUS_VOLTAGE_V
        ):
            return False
        if bus_backpressure_active:
            return False
        self.reset(now_ms)
        return True

    def latch_fault(self, reason: str) -> None:
        if not self._tripped:
            self._tripped = True
            self._trip_reason = reason


def _is_valid_ms(value: object) -> bool:
    """Return True only for non-bool, non-negative integer timestamps."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_real(value: object) -> bool:
    """Return True only for non-bool real numbers that are finite."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return False
    return math.isfinite(float(value))


def _normalize_target(raw_target: str) -> str:
    """Normalize target names across setpoint and manual command interfaces."""
    key = raw_target.strip().upper()
    aliases: dict[str, str] = {
        "HEAT_PUMP": "HEAT_PUMP",
        "HEAT_PUMP_W": "HEAT_PUMP",
        "HP": "HEAT_PUMP",
        "WALLBOX": "WALLBOX",
        "WALLBOX_W": "WALLBOX",
        "WB": "WALLBOX",
        "WALLBOX_PHASES": "WALLBOX_PHASES",
        "PHASES": "WALLBOX_PHASES",
        "BATTERY": "BATTERY",
        "BATTERY_W": "BATTERY",
        "BAT": "BATTERY",
        "EMERGENCY_BACKUP": "EMERGENCY_BACKUP",
        "EMERGENCY_BACKUP_CLOSED": "EMERGENCY_BACKUP",
        "BACKUP": "EMERGENCY_BACKUP",
    }
    return aliases.get(key, key)


class CommandRouter:
    """Validates and routes controller setpoints and manual commands to the HAL."""

    def __init__(
        self,
        hal: BusHALProtocol,
        watchdog: WatchdogProtocol | None = None,
        *,
        initial_now_ms: int = 0,
    ) -> None:
        if not _is_valid_ms(initial_now_ms):
            raise ValueError("initial_now_ms must be a non-negative integer")
        self._hal: BusHALProtocol = hal
        self._watchdog: WatchdogProtocol = (
            watchdog if watchdog is not None else _DefaultWatchdog(initial_now_ms)
        )
        self._now_ms: int = initial_now_ms
        self._last_watchdog_kick_ms: int = initial_now_ms
        self._safe_state_active: bool = False
        self._throttled_until_ms: int = 0

        self._current_heat_pump_w: float = 0.0
        self._current_wallbox_w: float = 0.0
        self._current_battery_w: float = 0.0
        self._active_wallbox_phases: int = 1
        self._wallbox_zero_since_ms: int | None = (
            initial_now_ms - PHASE_SWITCH_DEAD_TIME_MS
        )
        self._last_phase_switch_ms: int = initial_now_ms - PHASE_SWITCH_DEAD_TIME_MS

        # EMERGENCY_BACKUP uses an NC fail-closed relay: coil de-energized => closed.
        self._emergency_backup_relay_closed: bool = False
        self._emergency_bus_powered: bool = False

        self._bus_backpressure_active: bool = False
        self._contactor_welded: bool = False
        self._consecutive_crc_errors: int = 0

        self._last_error_code: str | None = None
        self._error_history: list[str] = []

        self._seen_command_ids: set[str] = set()
        self._manual_cmd_timestamps: deque[int] = deque()

    def _record_error(self, code: str) -> None:
        self._last_error_code = code
        self._error_history.append(code)

    def _enter_safe_state(self, now_ms: int, reason: str) -> None:
        self._safe_state_active = True
        self._record_error(reason)
        self._watchdog.latch_fault(reason)
        res = self._hal.enter_safe_state(now_ms)
        if res.get("contactor_welded", False):
            self._contactor_welded = True
        if self._current_wallbox_w > 0.0 or self._wallbox_zero_since_ms is None:
            self._wallbox_zero_since_ms = now_ms
        self._current_heat_pump_w = 0.0
        self._current_wallbox_w = 0.0
        self._current_battery_w = 0.0
        # NO fail-open WB/HP off; NC fail-closed EMERGENCY_BACKUP closes on de-energize.
        self._emergency_backup_relay_closed = True
        self._emergency_bus_powered = True

    def _sync_health(
        self, health: HALBusHealth, now_ms: int | None = None
    ) -> None:
        crc_errors = int(health["consecutive_crc_errors"])
        self._consecutive_crc_errors = crc_errors
        if health["contactor_welded"]:
            self._contactor_welded = True
        backpressure = (
            bool(health["bus_backpressure_active"])
            or crc_errors >= CRC_BACKPRESSURE_THRESHOLD
        )
        self._bus_backpressure_active = backpressure
        if backpressure and now_ms is not None:
            self._throttled_until_ms = max(
                self._throttled_until_ms, now_ms + THROTTLE_COOLDOWN_MS
            )

    def _is_throttled(self, now_ms: int) -> bool:
        return self._bus_backpressure_active or now_ms < self._throttled_until_ms

    def _validate_power_w(
        self,
        target: str,
        power_w: object,
        specs: HALBatterySpecs | None = None,
    ) -> tuple[bool, float, str | None]:
        """Strictly validate power values (finite, non-bool, unidirectional/bounds)."""
        if not _is_finite_real(power_w):
            if isinstance(power_w, bool):
                return (False, 0.0, "INVALID_POWER_BOOL")
            return (False, 0.0, "INVALID_POWER_NON_FINITE")

        val = float(power_w)
        norm = _normalize_target(target)

        if norm in ("HEAT_PUMP", "WALLBOX"):
            if val < 0.0:
                return (False, 0.0, "NEGATIVE_UNIDIRECTIONAL_POWER")
            if val > MAX_LOAD_POWER_W:
                return (False, 0.0, "POWER_EXCEEDS_MAX_LIMIT")
            return (True, val, None)

        if norm == "BATTERY":
            bat_specs = specs if specs is not None else self._hal.get_battery_specs()
            max_charge = float(bat_specs["max_charge_w"])
            max_discharge = float(bat_specs["max_discharge_w"])
            if val < -max_discharge or val > max_charge:
                return (False, 0.0, "BATTERY_POWER_OUT_OF_BOUNDS")
            return (True, val, None)

        return (False, 0.0, "UNKNOWN_POWER_TARGET")

    def _extract_soc_pct(self, telemetry: HALTelemetryFrame) -> float | None:
        raw_soc: object = telemetry.get("soc_pct")
        if raw_soc is None:
            raw_soc = telemetry.get("battery_soc_pct")
        if not _is_finite_real(raw_soc):
            return None
        return float(raw_soc)

    def _is_upward_ramp(self, target: str, power_w: float) -> bool:
        norm = _normalize_target(target)
        if norm == "HEAT_PUMP":
            return power_w > self._current_heat_pump_w
        if norm == "WALLBOX":
            return power_w > self._current_wallbox_w
        if norm == "BATTERY":
            return power_w > self._current_battery_w
        return False

    def _handle_actuator_failure(
        self,
        res: HALActuatorResult,
        now_ms: int,
        snapshot: tuple[float, float, float, int, bool, bool, int | None, int],
    ) -> tuple[str, bool]:
        (
            prev_hp,
            prev_wb,
            prev_bat,
            prev_phases,
            prev_backup_closed,
            prev_bus_powered,
            prev_wb_zero_since,
            prev_last_switch,
        ) = snapshot

        err_code = res.get("error_code") or "ACTUATOR_WRITE_FAILED"
        latency_ms = float(res.get("latency_ms", 0.0))
        crc_err = bool(res.get("crc_error", False))
        if crc_err:
            self._consecutive_crc_errors += 1

        if res.get("contactor_welded", False):
            self._contactor_welded = True
            self._enter_safe_state(now_ms, "CONTACTOR_WELDED")
            return ("CONTACTOR_WELDED", False)

        bounce_ms = int(res.get("bounce_ms", 0))
        if bounce_ms != 0:
            err_code = "CONTACTOR_BOUNCE"

        self._hal.rollback_actuators(now_ms)
        self._current_heat_pump_w = prev_hp
        self._current_wallbox_w = prev_wb
        self._current_battery_w = prev_bat
        self._active_wallbox_phases = prev_phases
        self._emergency_backup_relay_closed = prev_backup_closed
        self._emergency_bus_powered = prev_bus_powered
        self._wallbox_zero_since_ms = prev_wb_zero_since
        self._last_phase_switch_ms = prev_last_switch

        backpressure_or_timeout = (
            latency_ms > LATENCY_TIMEOUT_MS
            or bool(res.get("bus_backpressure_active", False))
            or self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD
            or err_code in _TIMEOUT_OR_BACKPRESSURE_CODES
        )
        if (
            bool(res.get("bus_backpressure_active", False))
            or self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD
        ):
            self._bus_backpressure_active = True

        if backpressure_or_timeout:
            self._throttled_until_ms = max(
                self._throttled_until_ms, now_ms + THROTTLE_COOLDOWN_MS
            )
            if latency_ms > LATENCY_TIMEOUT_MS and err_code == "ACTUATOR_WRITE_FAILED":
                err_code = "LATENCY_SPIKE"

        self._record_error(err_code)
        return (err_code, True)

    def _result_has_fault(self, res: HALActuatorResult) -> bool:
        if not res["ok"]:
            return True
        if res.get("contactor_welded", False):
            return True
        if int(res.get("bounce_ms", 0)) != 0:
            return True
        if float(res.get("latency_ms", 0.0)) > LATENCY_TIMEOUT_MS:
            return True
        return False

    def _check_phase_switch_preconditions(
        self,
        requested_phases: int,
        now_ms: int,
        telemetry: HALTelemetryFrame,
        pending_wallbox_w: float | None = None,
    ) -> str | None:
        if requested_phases not in (1, 3):
            return "INVALID_WALLBOX_PHASES"
        if self._contactor_welded:
            return "CONTACTOR_WELDED"
        if requested_phases == self._active_wallbox_phases:
            return None
        if self._is_throttled(now_ms):
            return "THROTTLED_PHASE_SWITCH_BLOCKED"
        if self._current_wallbox_w != 0.0:
            return "PHASE_SWITCH_NONZERO_LOAD"
        if pending_wallbox_w is not None and pending_wallbox_w != 0.0:
            return "PHASE_SWITCH_NONZERO_LOAD"
        telem_wb_w = telemetry.get("wallbox_power_w")
        if telem_wb_w is not None and float(telem_wb_w) != 0.0:
            return "PHASE_SWITCH_NONZERO_LOAD"
        if telemetry.get("wallbox_relay_closed", False):
            return "PHASE_SWITCH_RELAY_NOT_OPEN"
        if (
            self._wallbox_zero_since_ms is None
            or (now_ms - self._wallbox_zero_since_ms) < PHASE_SWITCH_DEAD_TIME_MS
            or (now_ms - self._last_phase_switch_ms) < PHASE_SWITCH_DEAD_TIME_MS
        ):
            return "PHASE_SWITCH_DEAD_TIME_VIOLATION"
        return None

    def kick_watchdog(self, now_ms: int) -> bool:
        """Kick the watchdog at ``now_ms``. Returns True if accepted, False on fault."""
        if not _is_valid_ms(now_ms):
            self._enter_safe_state(self._now_ms, "INVALID_TIMESTAMP")
            return False
        self._now_ms = max(self._now_ms, now_ms)
        accepted = self._watchdog.kick(now_ms)
        if accepted:
            self._last_watchdog_kick_ms = now_ms
            return True
        reason = self._watchdog.trip_reason or "WATCHDOG_KICK_VIOLATION"
        self._enter_safe_state(now_ms, reason)
        return False

    def check_watchdog(self, now_ms: int) -> bool:
        """Check watchdog timeout at ``now_ms``. Returns True if timed out/faulted."""
        if not _is_valid_ms(now_ms):
            self._enter_safe_state(self._now_ms, "INVALID_TIMESTAMP")
            return True
        self._now_ms = max(self._now_ms, now_ms)
        timed_out = self._watchdog.check_timeout(now_ms)
        if timed_out:
            reason = self._watchdog.trip_reason or "WATCHDOG_TIMEOUT"
            if not self._safe_state_active:
                self._enter_safe_state(now_ms, reason)
            return True
        return False

    def reset_safe_state(self, token: str, now_ms: int) -> bool:
        """Exit safe state only when ack token, >=18V bus, no backpressure, and unwelded hold."""
        if not _is_valid_ms(now_ms):
            self._record_error("INVALID_TIMESTAMP")
            return False
        self._now_ms = max(self._now_ms, now_ms)

        health = self._hal.read_bus_health()
        self._sync_health(health, now_ms)

        if not isinstance(token, str) or token != RESET_ACK_TOKEN:
            self._record_error("INVALID_RESET_TOKEN")
            return False

        bus_v = health["control_bus_voltage_v"]
        if not _is_finite_real(bus_v) or float(bus_v) < MIN_CONTROL_BUS_VOLTAGE_V:
            self._record_error("UNDERVOLTAGE_RESET_BLOCKED")
            return False

        if health["bus_backpressure_active"] or self._bus_backpressure_active:
            self._record_error("BACKPRESSURE_RESET_BLOCKED")
            return False

        if health["contactor_welded"] or self._contactor_welded:
            self._contactor_welded = True
            self._record_error("CONTACTOR_WELDED_RESET_BLOCKED")
            return False

        clear_res = self._hal.clear_faults(now_ms)
        if not clear_res["ok"]:
            self._record_error(clear_res.get("error_code") or "HAL_CLEAR_FAULTS_FAILED")
            return False

        wd_ok = self._watchdog.reset_safe_state(
            token,
            now_ms,
            control_bus_voltage_v=float(bus_v),
            bus_backpressure_active=bool(health["bus_backpressure_active"]),
        )
        if not wd_ok:
            self._record_error("WATCHDOG_RESET_REJECTED")
            return False

        self._safe_state_active = False
        self._throttled_until_ms = 0
        self._last_watchdog_kick_ms = now_ms
        self._last_error_code = None
        return True

    def read_telemetry(
        self, now_ms: int | None = None
    ) -> ControllerTelemetryResult:
        """Read HAL telemetry and bus health and update internal safety status."""
        if now_ms is not None:
            if not _is_valid_ms(now_ms):
                self._record_error("INVALID_TIMESTAMP")
                effective_now_ms = self._now_ms
            else:
                self._now_ms = max(self._now_ms, now_ms)
                effective_now_ms = now_ms
        else:
            effective_now_ms = self._now_ms

        frame = self._hal.read_telemetry()
        health = self._hal.read_bus_health()
        self._sync_health(health, effective_now_ms)

        if frame.get("crc_error", False):
            self._consecutive_crc_errors += 1
            if self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD:
                self._bus_backpressure_active = True
                self._throttled_until_ms = max(
                    self._throttled_until_ms, effective_now_ms + THROTTLE_COOLDOWN_MS
                )

        if "active_wallbox_phases" in frame:
            self._active_wallbox_phases = int(frame["active_wallbox_phases"])
        elif "wallbox_phases" in frame:
            self._active_wallbox_phases = int(frame["wallbox_phases"])

        if "emergency_backup_relay_closed" in frame:
            self._emergency_backup_relay_closed = bool(
                frame["emergency_backup_relay_closed"]
            )
        if "emergency_bus_powered" in frame:
            self._emergency_bus_powered = bool(frame["emergency_bus_powered"])

        soc_pct = self._extract_soc_pct(frame)
        ok = soc_pct is not None and not bool(frame.get("crc_error", False))
        error_code: str | None = None
        if frame.get("crc_error", False):
            error_code = "TELEMETRY_CRC_ERROR"
            self._record_error(error_code)
        elif soc_pct is None:
            error_code = "NON_FINITE_TELEMETRY_SOC"
            self._record_error(error_code)

        return {
            "ok": ok,
            "now_ms": int(frame.get("now_ms", effective_now_ms)),
            "pv_power_w": float(frame.get("pv_power_w", 0.0)),
            "grid_power_w": float(frame.get("grid_power_w", 0.0)),
            "load_power_w": float(frame.get("load_power_w", 0.0)),
            "heat_pump_power_w": float(
                frame.get("heat_pump_power_w", self._current_heat_pump_w)
            ),
            "wallbox_power_w": float(
                frame.get("wallbox_power_w", self._current_wallbox_w)
            ),
            "wallbox_phases": self._active_wallbox_phases,
            "battery_power_w": float(
                frame.get("battery_power_w", self._current_battery_w)
            ),
            "soc_pct": soc_pct if soc_pct is not None else 0.0,
            "control_bus_voltage_v": float(health["control_bus_voltage_v"]),
            "emergency_backup_relay_closed": self._emergency_backup_relay_closed,
            "emergency_bus_powered": self._emergency_bus_powered,
            "bus_backpressure_active": self._bus_backpressure_active,
            "safe_state_active": self._safe_state_active,
            "error_code": error_code,
        }

    def apply_setpoints(
        self,
        setpoints: Mapping[str, float | int | bool] | None = None,
        now_ms: int | None = None,
        *,
        heat_pump_w: float | None = None,
        wallbox_w: float | None = None,
        wallbox_phases: int | None = None,
        battery_w: float | None = None,
        emergency_backup_closed: bool | None = None,
    ) -> ControllerApplyResult:
        """Validate and atomically apply controller setpoints to HAL actuators."""
        if now_ms is None:
            effective_now_ms = self._now_ms
        elif not _is_valid_ms(now_ms):
            self._record_error("INVALID_TIMESTAMP")
            return {
                "ok": False,
                "status": "VALIDATION_ERROR",
                "error_code": "INVALID_TIMESTAMP",
                "rolled_back": False,
                "throttled": self._is_throttled(self._now_ms),
                "safe_state_active": self._safe_state_active,
                "now_ms": self._now_ms,
            }
        else:
            effective_now_ms = now_ms
            self._now_ms = max(self._now_ms, effective_now_ms)

        if self.check_watchdog(effective_now_ms) or self._safe_state_active:
            return {
                "ok": False,
                "status": "SAFE_STATE_ACTIVE",
                "error_code": self._watchdog.trip_reason or "SAFE_STATE_ACTIVE",
                "rolled_back": False,
                "throttled": self._is_throttled(effective_now_ms),
                "safe_state_active": True,
                "now_ms": effective_now_ms,
            }

        health = self._hal.read_bus_health()
        self._sync_health(health, effective_now_ms)
        telemetry = self._hal.read_telemetry()
        specs = self._hal.get_battery_specs()

        if self._contactor_welded:
            self._record_error("CONTACTOR_WELDED")
            return {
                "ok": False,
                "status": "REJECTED",
                "error_code": "CONTACTOR_WELDED",
                "rolled_back": False,
                "throttled": self._is_throttled(effective_now_ms),
                "safe_state_active": self._safe_state_active,
                "now_ms": effective_now_ms,
            }

        soc_pct = self._extract_soc_pct(telemetry)
        if soc_pct is None:
            self._record_error("NON_FINITE_TELEMETRY_SOC")
            return {
                "ok": False,
                "status": "VALIDATION_ERROR",
                "error_code": "NON_FINITE_TELEMETRY_SOC",
                "rolled_back": False,
                "throttled": self._is_throttled(effective_now_ms),
                "safe_state_active": self._safe_state_active,
                "now_ms": effective_now_ms,
            }

        normalized: dict[str, float | int | bool] = {}
        if setpoints is not None:
            for raw_k, raw_v in setpoints.items():
                norm_k = _normalize_target(raw_k)
                if norm_k not in (
                    "HEAT_PUMP",
                    "WALLBOX",
                    "WALLBOX_PHASES",
                    "BATTERY",
                    "EMERGENCY_BACKUP",
                ):
                    self._record_error("UNKNOWN_SETPOINT_TARGET")
                    return {
                        "ok": False,
                        "status": "VALIDATION_ERROR",
                        "error_code": "UNKNOWN_SETPOINT_TARGET",
                        "rolled_back": False,
                        "throttled": self._is_throttled(effective_now_ms),
                        "safe_state_active": self._safe_state_active,
                        "now_ms": effective_now_ms,
                    }
                normalized[norm_k] = raw_v

        if heat_pump_w is not None:
            normalized["HEAT_PUMP"] = heat_pump_w
        if wallbox_w is not None:
            normalized["WALLBOX"] = wallbox_w
        if wallbox_phases is not None:
            normalized["WALLBOX_PHASES"] = wallbox_phases
        if battery_w is not None:
            normalized["BATTERY"] = battery_w
        if emergency_backup_closed is not None:
            normalized["EMERGENCY_BACKUP"] = emergency_backup_closed

        throttled = self._is_throttled(effective_now_ms)
        validated_powers: dict[str, float] = {}

        for target in ("HEAT_PUMP", "WALLBOX", "BATTERY"):
            if target in normalized:
                valid, val, err = self._validate_power_w(
                    target, normalized[target], specs
                )
                if not valid:
                    assert err is not None
                    self._record_error(err)
                    return {
                        "ok": False,
                        "status": "VALIDATION_ERROR",
                        "error_code": err,
                        "rolled_back": False,
                        "throttled": throttled,
                        "safe_state_active": self._safe_state_active,
                        "now_ms": effective_now_ms,
                    }
                if target == "BATTERY" and val < 0.0 and soc_pct <= BMS_UVLO_SOC_PCT:
                    self._record_error("BMS_UVLO_DISCHARGE_BLOCKED")
                    return {
                        "ok": False,
                        "status": "BMS_UVLO",
                        "error_code": "BMS_UVLO_DISCHARGE_BLOCKED",
                        "rolled_back": False,
                        "throttled": throttled,
                        "safe_state_active": self._safe_state_active,
                        "now_ms": effective_now_ms,
                    }
                if throttled and self._is_upward_ramp(target, val):
                    self._record_error("THROTTLED_UPWARD_RAMP_BLOCKED")
                    return {
                        "ok": False,
                        "status": "THROTTLED",
                        "error_code": "THROTTLED_UPWARD_RAMP_BLOCKED",
                        "rolled_back": False,
                        "throttled": True,
                        "safe_state_active": self._safe_state_active,
                        "now_ms": effective_now_ms,
                    }
                validated_powers[target] = val

        req_phases: int | None = None
        if "WALLBOX_PHASES" in normalized:
            raw_phases = normalized["WALLBOX_PHASES"]
            if isinstance(raw_phases, bool) or not isinstance(raw_phases, int):
                self._record_error("INVALID_WALLBOX_PHASES")
                return {
                    "ok": False,
                    "status": "VALIDATION_ERROR",
                    "error_code": "INVALID_WALLBOX_PHASES",
                    "rolled_back": False,
                    "throttled": throttled,
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            phase_err = self._check_phase_switch_preconditions(
                raw_phases,
                effective_now_ms,
                telemetry,
                pending_wallbox_w=validated_powers.get("WALLBOX"),
            )
            if phase_err is not None:
                self._record_error(phase_err)
                return {
                    "ok": False,
                    "status": "THROTTLED" if throttled else "REJECTED",
                    "error_code": phase_err,
                    "rolled_back": False,
                    "throttled": throttled,
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            req_phases = raw_phases

        req_backup_closed: bool | None = None
        if "EMERGENCY_BACKUP" in normalized:
            raw_backup = normalized["EMERGENCY_BACKUP"]
            if not isinstance(raw_backup, bool):
                self._record_error("INVALID_BACKUP_RELAY_TYPE")
                return {
                    "ok": False,
                    "status": "VALIDATION_ERROR",
                    "error_code": "INVALID_BACKUP_RELAY_TYPE",
                    "rolled_back": False,
                    "throttled": throttled,
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            req_backup_closed = raw_backup

        snapshot = (
            self._current_heat_pump_w,
            self._current_wallbox_w,
            self._current_battery_w,
            self._active_wallbox_phases,
            self._emergency_backup_relay_closed,
            self._emergency_bus_powered,
            self._wallbox_zero_since_ms,
            self._last_phase_switch_ms,
        )

        if req_phases is not None and req_phases != self._active_wallbox_phases:
            res = self._hal.switch_wallbox_phases(req_phases, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "ok": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "error_code": err_code,
                    "rolled_back": rolled_back,
                    "throttled": self._is_throttled(effective_now_ms),
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            self._active_wallbox_phases = req_phases
            self._last_phase_switch_ms = effective_now_ms

        if "HEAT_PUMP" in validated_powers:
            hp_w = validated_powers["HEAT_PUMP"]
            res = self._hal.write_heat_pump(hp_w, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "ok": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "error_code": err_code,
                    "rolled_back": rolled_back,
                    "throttled": self._is_throttled(effective_now_ms),
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            self._current_heat_pump_w = hp_w

        if "WALLBOX" in validated_powers:
            wb_w = validated_powers["WALLBOX"]
            res = self._hal.write_wallbox(wb_w, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "ok": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "error_code": err_code,
                    "rolled_back": rolled_back,
                    "throttled": self._is_throttled(effective_now_ms),
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            if wb_w > 0.0:
                self._wallbox_zero_since_ms = None
            elif self._current_wallbox_w > 0.0 or self._wallbox_zero_since_ms is None:
                self._wallbox_zero_since_ms = effective_now_ms
            self._current_wallbox_w = wb_w

        if "BATTERY" in validated_powers:
            bat_w = validated_powers["BATTERY"]
            res = self._hal.write_battery(bat_w, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "ok": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "error_code": err_code,
                    "rolled_back": rolled_back,
                    "throttled": self._is_throttled(effective_now_ms),
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            self._current_battery_w = bat_w

        if req_backup_closed is not None:
            # NC relay: de-energized (False) => closed; energized (True) => open.
            coil_energized = not req_backup_closed
            res = self._hal.set_emergency_backup_coil(coil_energized, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "ok": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "error_code": err_code,
                    "rolled_back": rolled_back,
                    "throttled": self._is_throttled(effective_now_ms),
                    "safe_state_active": self._safe_state_active,
                    "now_ms": effective_now_ms,
                }
            self._emergency_backup_relay_closed = req_backup_closed
            self._emergency_bus_powered = req_backup_closed

        return {
            "ok": True,
            "status": "APPLIED",
            "error_code": None,
            "rolled_back": False,
            "throttled": self._is_throttled(effective_now_ms),
            "safe_state_active": self._safe_state_active,
            "now_ms": effective_now_ms,
        }

    def dispatch_manual_command(
        self,
        command_id: str,
        target: str,
        value: float | int | bool | None = None,
        now_ms: int | None = None,
        *,
        power_w: float | None = None,
        phases: int | None = None,
        closed: bool | None = None,
    ) -> ManualCommandResult:
        """Dispatch a single idempotent, rate-limited manual command to the HAL."""
        effective_now_ms = self._now_ms if now_ms is None else now_ms
        norm_target = _normalize_target(target) if isinstance(target, str) else ""

        if not isinstance(command_id, str) or not command_id.strip():
            self._record_error("INVALID_COMMAND_ID")
            return {
                "accepted": False,
                "status": "VALIDATION_ERROR",
                "command_id": str(command_id),
                "target": norm_target,
                "error_code": "INVALID_COMMAND_ID",
                "now_ms": effective_now_ms if _is_valid_ms(effective_now_ms) else self._now_ms,
            }

        # Duplicate check executes before rate limiting so duplicates never consume budget.
        if command_id in self._seen_command_ids:
            return {
                "accepted": False,
                "status": "DUPLICATE",
                "command_id": command_id,
                "target": norm_target,
                "error_code": "DUPLICATE_COMMAND_ID",
                "now_ms": effective_now_ms if _is_valid_ms(effective_now_ms) else self._now_ms,
            }

        if not _is_valid_ms(effective_now_ms):
            self._record_error("INVALID_TIMESTAMP")
            return {
                "accepted": False,
                "status": "VALIDATION_ERROR",
                "command_id": command_id,
                "target": norm_target,
                "error_code": "INVALID_TIMESTAMP",
                "now_ms": self._now_ms,
            }
        self._now_ms = max(self._now_ms, effective_now_ms)

        # Sliding-window rate limit: max 5 per 1000 ms (half-open now_ms - ts < 1000).
        while (
            self._manual_cmd_timestamps
            and (effective_now_ms - self._manual_cmd_timestamps[0])
            >= MANUAL_RATE_LIMIT_WINDOW_MS
        ):
            self._manual_cmd_timestamps.popleft()

        if len(self._manual_cmd_timestamps) >= MANUAL_RATE_LIMIT_COUNT:
            self._record_error("RATE_LIMITED")
            return {
                "accepted": False,
                "status": "RATE_LIMITED",
                "command_id": command_id,
                "target": norm_target,
                "error_code": "RATE_LIMITED",
                "now_ms": effective_now_ms,
            }

        self._manual_cmd_timestamps.append(effective_now_ms)
        self._seen_command_ids.add(command_id)

        if self.check_watchdog(effective_now_ms) or self._safe_state_active:
            return {
                "accepted": False,
                "status": "SAFE_STATE_ACTIVE",
                "command_id": command_id,
                "target": norm_target,
                "error_code": self._watchdog.trip_reason or "SAFE_STATE_ACTIVE",
                "now_ms": effective_now_ms,
            }

        resolved_value: object = value
        if resolved_value is None:
            if power_w is not None:
                resolved_value = power_w
            elif phases is not None:
                resolved_value = phases
            elif closed is not None:
                resolved_value = closed

        health = self._hal.read_bus_health()
        self._sync_health(health, effective_now_ms)
        telemetry = self._hal.read_telemetry()
        specs = self._hal.get_battery_specs()

        if self._contactor_welded:
            self._record_error("CONTACTOR_WELDED")
            return {
                "accepted": False,
                "status": "REJECTED",
                "command_id": command_id,
                "target": norm_target,
                "error_code": "CONTACTOR_WELDED",
                "now_ms": effective_now_ms,
            }

        throttled = self._is_throttled(effective_now_ms)
        snapshot = (
            self._current_heat_pump_w,
            self._current_wallbox_w,
            self._current_battery_w,
            self._active_wallbox_phases,
            self._emergency_backup_relay_closed,
            self._emergency_bus_powered,
            self._wallbox_zero_since_ms,
            self._last_phase_switch_ms,
        )

        if norm_target in ("HEAT_PUMP", "WALLBOX", "BATTERY"):
            valid, validated_w, err = self._validate_power_w(
                norm_target, resolved_value, specs
            )
            if not valid:
                assert err is not None
                self._record_error(err)
                return {
                    "accepted": False,
                    "status": "VALIDATION_ERROR",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": err,
                    "now_ms": effective_now_ms,
                }

            if norm_target == "BATTERY" and validated_w < 0.0:
                soc_pct = self._extract_soc_pct(telemetry)
                if soc_pct is None:
                    self._record_error("NON_FINITE_TELEMETRY_SOC")
                    return {
                        "accepted": False,
                        "status": "VALIDATION_ERROR",
                        "command_id": command_id,
                        "target": norm_target,
                        "error_code": "NON_FINITE_TELEMETRY_SOC",
                        "now_ms": effective_now_ms,
                    }
                if soc_pct <= BMS_UVLO_SOC_PCT:
                    self._record_error("BMS_UVLO_DISCHARGE_BLOCKED")
                    return {
                        "accepted": False,
                        "status": "BMS_UVLO",
                        "command_id": command_id,
                        "target": norm_target,
                        "error_code": "BMS_UVLO_DISCHARGE_BLOCKED",
                        "now_ms": effective_now_ms,
                    }

            if throttled and self._is_upward_ramp(norm_target, validated_w):
                self._record_error("THROTTLED_UPWARD_RAMP_BLOCKED")
                return {
                    "accepted": False,
                    "status": "THROTTLED",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": "THROTTLED_UPWARD_RAMP_BLOCKED",
                    "now_ms": effective_now_ms,
                }

            if norm_target == "HEAT_PUMP":
                res = self._hal.write_heat_pump(validated_w, effective_now_ms)
            elif norm_target == "WALLBOX":
                res = self._hal.write_wallbox(validated_w, effective_now_ms)
            else:
                res = self._hal.write_battery(validated_w, effective_now_ms)

            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "accepted": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": err_code,
                    "now_ms": effective_now_ms,
                }

            if norm_target == "HEAT_PUMP":
                self._current_heat_pump_w = validated_w
            elif norm_target == "WALLBOX":
                if validated_w > 0.0:
                    self._wallbox_zero_since_ms = None
                elif self._current_wallbox_w > 0.0 or self._wallbox_zero_since_ms is None:
                    self._wallbox_zero_since_ms = effective_now_ms
                self._current_wallbox_w = validated_w
            else:
                self._current_battery_w = validated_w

            return {
                "accepted": True,
                "status": "APPLIED",
                "command_id": command_id,
                "target": norm_target,
                "error_code": None,
                "now_ms": effective_now_ms,
            }

        if norm_target == "WALLBOX_PHASES":
            if isinstance(resolved_value, bool) or not isinstance(resolved_value, int):
                self._record_error("INVALID_WALLBOX_PHASES")
                return {
                    "accepted": False,
                    "status": "VALIDATION_ERROR",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": "INVALID_WALLBOX_PHASES",
                    "now_ms": effective_now_ms,
                }
            phase_err = self._check_phase_switch_preconditions(
                resolved_value, effective_now_ms, telemetry
            )
            if phase_err is not None:
                self._record_error(phase_err)
                return {
                    "accepted": False,
                    "status": "THROTTLED" if throttled else "REJECTED",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": phase_err,
                    "now_ms": effective_now_ms,
                }
            if resolved_value != self._active_wallbox_phases:
                res = self._hal.switch_wallbox_phases(resolved_value, effective_now_ms)
                if self._result_has_fault(res):
                    err_code, rolled_back = self._handle_actuator_failure(
                        res, effective_now_ms, snapshot
                    )
                    return {
                        "accepted": False,
                        "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                        "command_id": command_id,
                        "target": norm_target,
                        "error_code": err_code,
                        "now_ms": effective_now_ms,
                    }
                self._active_wallbox_phases = resolved_value
                self._last_phase_switch_ms = effective_now_ms

            return {
                "accepted": True,
                "status": "APPLIED",
                "command_id": command_id,
                "target": norm_target,
                "error_code": None,
                "now_ms": effective_now_ms,
            }

        if norm_target == "EMERGENCY_BACKUP":
            if not isinstance(resolved_value, bool):
                self._record_error("INVALID_BACKUP_RELAY_TYPE")
                return {
                    "accepted": False,
                    "status": "VALIDATION_ERROR",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": "INVALID_BACKUP_RELAY_TYPE",
                    "now_ms": effective_now_ms,
                }
            coil_energized = not resolved_value
            res = self._hal.set_emergency_backup_coil(coil_energized, effective_now_ms)
            if self._result_has_fault(res):
                err_code, rolled_back = self._handle_actuator_failure(
                    res, effective_now_ms, snapshot
                )
                return {
                    "accepted": False,
                    "status": "ROLLED_BACK" if rolled_back else "SAFE_STATE_ACTIVE",
                    "command_id": command_id,
                    "target": norm_target,
                    "error_code": err_code,
                    "now_ms": effective_now_ms,
                }
            self._emergency_backup_relay_closed = resolved_value
            self._emergency_bus_powered = resolved_value
            return {
                "accepted": True,
                "status": "APPLIED",
                "command_id": command_id,
                "target": norm_target,
                "error_code": None,
                "now_ms": effective_now_ms,
            }

        self._record_error("UNKNOWN_COMMAND_TARGET")
        return {
            "accepted": False,
            "status": "VALIDATION_ERROR",
            "command_id": command_id,
            "target": norm_target,
            "error_code": "UNKNOWN_COMMAND_TARGET",
            "now_ms": effective_now_ms,
        }

    def get_controller_status(self) -> ControllerStatus:
        """Return a snapshot of the 12 controller status fields."""
        health = self._hal.read_bus_health()
        self._sync_health(health, None)
        return {
            "safe_state_active": self._safe_state_active,
            "watchdog_timed_out": self._watchdog.tripped,
            "last_watchdog_kick_ms": self._last_watchdog_kick_ms,
            "active_wallbox_phases": self._active_wallbox_phases,
            "emergency_backup_relay_closed": self._emergency_backup_relay_closed,
            "emergency_bus_powered": self._emergency_bus_powered,
            "bus_backpressure_active": self._bus_backpressure_active,
            "contactor_welded": self._contactor_welded,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "last_error_code": self._last_error_code,
            "error_history": list(self._error_history),
            "now_ms": self._now_ms,
        }


Router = CommandRouter
HALProtocol = BusHALProtocol
TelemetryFrame = HALTelemetryFrame
ActuatorResult = HALActuatorResult
BusHealth = HALBusHealth
BatterySpecs = HALBatterySpecs

__all__ = [
    "ActuatorResult",
    "BatterySpecs",
    "BusHALProtocol",
    "BusHealth",
    "CommandRouter",
    "ControllerApplyResult",
    "ControllerStatus",
    "ControllerTelemetryResult",
    "HALActuatorResult",
    "HALBatterySpecs",
    "HALBusHealth",
    "HALProtocol",
    "HALTelemetryFrame",
    "ManualCommandResult",
    "Router",
    "TelemetryFrame",
    "WatchdogProtocol",
]
