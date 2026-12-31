from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Protocol, TypedDict


class ControllerMode(str, Enum):
    """Operating modes for the SEHG command router."""

    AUTO = "auto"
    MANUAL = "manual"
    SAFE_STATE = "safe_state"
    EMERGENCY_STOP = "emergency_stop"
    STANDBY = "standby"
    FAULT = "fault"


class BMSRegisters(TypedDict):
    """Battery Management System register snapshot."""

    soc_pct: float
    voltage_v: float
    current_a: float
    power_w: float
    temperature_c: float
    soh_pct: float


class BMSLimitsRegisters(TypedDict):
    """Battery Management System operating limits."""

    max_charge_w: float
    max_discharge_w: float
    min_soc_pct: float
    max_soc_pct: float


class MeterRegisters(TypedDict):
    """Grid, PV, and load meter register snapshot."""

    grid_power_w: float
    grid_voltage_v: float
    grid_frequency_hz: float
    pv_power_w: float
    load_power_w: float


class RelayStatusRegisters(TypedDict):
    """Contactor / relay state registers."""

    grid_relay_closed: bool
    battery_relay_closed: bool
    pv_relay_closed: bool
    load_relay_closed: bool


class ActuatorRegisterSnapshot(TypedDict):
    """Current actuator setpoint and relay snapshot."""

    battery_power_setpoint_w: float
    curtailment_pct: float
    grid_export_limit_w: float
    grid_relay_closed: bool
    battery_relay_closed: bool
    pv_relay_closed: bool
    load_relay_closed: bool


class BusTelemetryResult(TypedDict):
    """Typed result wrapper for bus telemetry reads."""

    ok: bool
    error: str | None
    bms: BMSRegisters
    bms_limits: BMSLimitsRegisters
    meter: MeterRegisters
    relays: RelayStatusRegisters


class BusWriteResult(TypedDict):
    """Typed result wrapper for bus actuator writes."""

    ok: bool
    error: str | None
    applied: dict[str, object]


class BusSafetyStatusResult(TypedDict):
    """Typed result wrapper for bus safety status reads."""

    safe: bool
    bus_healthy: bool
    fault_active: bool
    fault_codes: list[str]
    watchdog_expired: bool
    emergency_stop_active: bool
    mode: str


class ControllerTelemetry(TypedDict):
    """Canonical 32-key controller telemetry payload."""

    timestamp_ms: int
    mode: str
    bus_healthy: bool
    safe_state: bool
    emergency_stop_active: bool
    watchdog_expired: bool
    watchdog_remaining_s: float
    fault_active: bool
    fault_codes: list[str]
    pv_power_w: float
    load_power_w: float
    grid_power_w: float
    grid_voltage_v: float
    grid_frequency_hz: float
    battery_soc_pct: float
    battery_power_w: float
    battery_voltage_v: float
    battery_current_a: float
    battery_temperature_c: float
    battery_soh_pct: float
    max_charge_power_w: float
    max_discharge_power_w: float
    min_soc_pct: float
    max_soc_pct: float
    battery_power_setpoint_w: float
    pv_curtailment_pct: float
    grid_export_limit_w: float
    grid_relay_closed: bool
    battery_relay_closed: bool
    pv_relay_closed: bool
    load_relay_closed: bool
    cycle_count: int


class ControllerTelemetryResult(TypedDict):
    """Structured telemetry read result for typed callers."""

    ok: bool
    error: str | None
    mode: str
    telemetry: ControllerTelemetry


class ControllerApplyResult(TypedDict):
    """Structured setpoint/command application result."""

    ok: bool
    error: str | None
    mode: str
    applied: dict[str, object]


class ManualCommandResult(TypedDict):
    """Structured manual command dispatch result."""

    ok: bool
    error: str | None
    mode: str
    command: str
    applied: dict[str, object]


class ControllerStatus(TypedDict):
    """Summary of controller runtime and safety state."""

    mode: str
    bus_healthy: bool
    safe_state: bool
    emergency_stop_active: bool
    watchdog_tripped: bool
    watchdog_remaining_s: float
    cycle_count: int
    now_ms: int
    last_error: str | None


class BusHealth(TypedDict):
    """Compatibility summary of bus health."""

    healthy: bool
    fault_active: bool
    fault_codes: list[str]
    safe: bool


class BatterySpecs(TypedDict):
    """Compatibility battery specification structure."""

    capacity_kwh: float
    max_charge_w: float
    max_discharge_w: float
    min_soc_pct: float
    max_soc_pct: float
    nominal_voltage_v: float


TelemetryFrame = ControllerTelemetry
ActuatorResult = BusWriteResult


class BusHALProtocol(Protocol):
    """Canonical 9-method Hardware Abstraction Layer protocol."""

    def read_registers(self, device_id: int, start_address: int, count: int) -> Sequence[int]:
        ...

    def write_register(self, device_id: int, address: int, value: int) -> bool:
        ...

    def write_registers(self, device_id: int, start_address: int, values: Sequence[int]) -> bool:
        ...

    def read_telemetry_snapshot(self) -> Mapping[str, object]:
        ...

    def write_actuator_command(self, command: Mapping[str, object]) -> Mapping[str, object]:
        ...

    def read_safety_status(self) -> Mapping[str, object]:
        ...

    def enter_safe_state(self) -> Mapping[str, object]:
        ...

    def step(self, dt_s: float = 1.0) -> None:
        ...

    def is_healthy(self) -> bool:
        ...


HALProtocol = BusHALProtocol


class WatchdogProtocol(Protocol):
    """Canonical 7-member hardware/software watchdog protocol."""

    @property
    def timeout_s(self) -> float:
        ...

    @property
    def tripped(self) -> bool:
        ...

    def kick(self) -> None:
        ...

    def is_expired(self) -> bool:
        ...

    def reset(self) -> None:
        ...

    def trigger_safe_state(self) -> None:
        ...

    def remaining_seconds(self) -> float:
        ...


def _to_float(value: object, default: float = 0.0) -> float:
    """Narrow an arbitrary object to a finite float."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        converted = float(value)
        return converted if math.isfinite(converted) else default
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            converted = float(stripped)
        except ValueError:
            return default
        return converted if math.isfinite(converted) else default
    return default


def _to_int(value: object, default: int = 0) -> int:
    """Narrow an arbitrary object to an int."""
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else default
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            return int(stripped)
        except ValueError:
            try:
                parsed = float(stripped)
            except ValueError:
                return default
            return int(parsed) if math.isfinite(parsed) else default
    return default


def _to_bool(value: object, default: bool = False) -> bool:
    """Narrow an arbitrary object to a bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        return default
    return default


def _to_str(value: object, default: str = "") -> str:
    """Narrow an arbitrary object to a str."""
    if isinstance(value, str):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float, bool)):
        return str(value)
    return default


def _to_opt_str(value: object) -> str | None:
    """Narrow an arbitrary object to an optional str."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return None


def _to_mapping(value: object) -> dict[str, object]:
    """Narrow an arbitrary object to a string-keyed dict."""
    if isinstance(value, Mapping):
        result: dict[str, object] = {}
        for key, item in value.items():
            if isinstance(key, str):
                result[key] = item
        return result
    return {}


def _to_str_list(value: object) -> list[str]:
    """Narrow an arbitrary object to a list of strings."""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        items: list[str] = []
        for item in value:
            if isinstance(item, str):
                items.append(item)
        return items
    return []


def _flatten_snapshot(raw: Mapping[str, object]) -> dict[str, object]:
    """Flatten top-level and one-level nested register mappings."""
    merged: dict[str, object] = {}
    for key, val in raw.items():
        if not isinstance(val, Mapping):
            merged[key] = val
    for key, val in raw.items():
        if isinstance(val, Mapping):
            sub = _to_mapping(val)
            for sub_key, sub_val in sub.items():
                merged.setdefault(sub_key, sub_val)
    return merged


def _pick_field(snapshot: Mapping[str, object], *keys: str) -> object:
    """Return the first non-None value matching any candidate key."""
    for key in keys:
        if key in snapshot and snapshot[key] is not None:
            return snapshot[key]
    return None


def _parse_mode(mode_name: str) -> ControllerMode | None:
    """Parse a mode name into ControllerMode, supporting common aliases."""
    normalized = mode_name.strip().lower()
    if normalized == "safe":
        return ControllerMode.SAFE_STATE
    for member in ControllerMode:
        if member.value == normalized:
            return member
    return None


class _DefaultWatchdog:
    """Built-in monotonic watchdog conforming strictly to WatchdogProtocol."""

    def __init__(self, timeout_s: float = 5.0) -> None:
        if not math.isfinite(timeout_s) or timeout_s <= 0.0:
            raise ValueError("timeout_s must be a positive finite number")
        self._timeout_s: float = float(timeout_s)
        self._tripped: bool = False
        self._last_kick_s: float = time.monotonic()

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def tripped(self) -> bool:
        return self._tripped

    def kick(self) -> None:
        if not self._tripped:
            self._last_kick_s = time.monotonic()

    def is_expired(self) -> bool:
        if self._tripped:
            return True
        if (time.monotonic() - self._last_kick_s) >= self._timeout_s:
            self._tripped = True
            return True
        return False

    def reset(self) -> None:
        self._tripped = False
        self._last_kick_s = time.monotonic()

    def trigger_safe_state(self) -> None:
        self._tripped = True

    def remaining_seconds(self) -> float:
        if self._tripped:
            return 0.0
        elapsed = time.monotonic() - self._last_kick_s
        remaining = self._timeout_s - elapsed
        return remaining if remaining > 0.0 else 0.0


class CommandRouter:
    """Safety-gated command and telemetry router over BusHALProtocol."""

    def __init__(
        self,
        hal: BusHALProtocol,
        watchdog: WatchdogProtocol | None = None,
        *,
        initial_now_ms: int = 0,
    ) -> None:
        self._hal: BusHALProtocol = hal
        self._watchdog: WatchdogProtocol = watchdog if watchdog is not None else _DefaultWatchdog()
        self._now_ms: int = int(initial_now_ms)
        self._mode: ControllerMode = ControllerMode.AUTO
        self._emergency_stop_active: bool = False
        self._safe_state_reason: str | None = None
        self._last_error: str | None = None
        self._cycle_count: int = 0
        self._last_applied: dict[str, object] = {}

    def _sync_watchdog_safety(self) -> bool:
        """Check watchdog state and latch safe state if expired/tripped."""
        if self._watchdog.tripped or self._watchdog.is_expired():
            self._watchdog.trigger_safe_state()
            self._mode = ControllerMode.SAFE_STATE
            self._last_error = "watchdog_expired"
            self._hal.enter_safe_state()
            return True
        return False

    def _build_telemetry(self) -> ControllerTelemetry:
        """Build the canonical 32-key telemetry structure from HAL and watchdog."""
        raw_snapshot = self._hal.read_telemetry_snapshot()
        flat = _flatten_snapshot(raw_snapshot)
        safety = _to_mapping(self._hal.read_safety_status())

        bus_healthy = self._hal.is_healthy()
        watchdog_expired = self._watchdog.tripped or self._watchdog.is_expired()
        watchdog_remaining = self._watchdog.remaining_seconds()

        fault_codes = _to_str_list(
            _pick_field(safety, "fault_codes") or _pick_field(flat, "fault_codes")
        )
        fault_active = _to_bool(
            _pick_field(safety, "fault_active") or _pick_field(flat, "fault_active"),
            default=len(fault_codes) > 0,
        )
        estop_active = self._emergency_stop_active or _to_bool(
            _pick_field(safety, "emergency_stop_active")
            or _pick_field(flat, "emergency_stop_active"),
            default=False,
        )
        safe_state = (
            self._mode in {ControllerMode.SAFE_STATE, ControllerMode.EMERGENCY_STOP}
            or watchdog_expired
            or estop_active
            or _to_bool(_pick_field(flat, "safe_state"), default=False)
        )

        timestamp_ms = _to_int(_pick_field(flat, "timestamp_ms", "now_ms"), default=self._now_ms)
        pv_power_w = _to_float(_pick_field(flat, "pv_power_w", "solar_power_w"), default=0.0)
        load_power_w = _to_float(_pick_field(flat, "load_power_w", "home_load_w"), default=0.0)
        grid_power_w = _to_float(_pick_field(flat, "grid_power_w", "net_grid_power_w"), default=0.0)
        grid_voltage_v = _to_float(_pick_field(flat, "grid_voltage_v", "ac_voltage_v"), default=230.0)
        grid_frequency_hz = _to_float(
            _pick_field(flat, "grid_frequency_hz", "frequency_hz"), default=50.0
        )

        battery_soc_pct = _to_float(_pick_field(flat, "battery_soc_pct", "soc_pct", "soc"), default=0.0)
        battery_power_w = _to_float(
            _pick_field(flat, "battery_power_w", "power_w", "bess_power_w"), default=0.0
        )
        battery_voltage_v = _to_float(
            _pick_field(flat, "battery_voltage_v", "voltage_v"), default=0.0
        )
        battery_current_a = _to_float(
            _pick_field(flat, "battery_current_a", "current_a"), default=0.0
        )
        battery_temperature_c = _to_float(
            _pick_field(flat, "battery_temperature_c", "temperature_c", "temp_c"), default=25.0
        )
        battery_soh_pct = _to_float(_pick_field(flat, "battery_soh_pct", "soh_pct"), default=100.0)

        max_charge_power_w = _to_float(
            _pick_field(flat, "max_charge_power_w", "max_charge_w"), default=0.0
        )
        max_discharge_power_w = _to_float(
            _pick_field(flat, "max_discharge_power_w", "max_discharge_w"), default=0.0
        )
        min_soc_pct = _to_float(_pick_field(flat, "min_soc_pct"), default=10.0)
        max_soc_pct = _to_float(_pick_field(flat, "max_soc_pct"), default=95.0)

        battery_power_setpoint_w = _to_float(
            _pick_field(flat, "battery_power_setpoint_w", "power_setpoint_w"),
            default=_to_float(self._last_applied.get("battery_power_setpoint_w"), default=0.0),
        )
        pv_curtailment_pct = _to_float(
            _pick_field(flat, "pv_curtailment_pct", "curtailment_pct"),
            default=_to_float(self._last_applied.get("pv_curtailment_pct"), default=0.0),
        )
        grid_export_limit_w = _to_float(
            _pick_field(flat, "grid_export_limit_w"),
            default=_to_float(self._last_applied.get("grid_export_limit_w"), default=0.0),
        )

        grid_relay_closed = _to_bool(_pick_field(flat, "grid_relay_closed"), default=True)
        battery_relay_closed = _to_bool(_pick_field(flat, "battery_relay_closed"), default=True)
        pv_relay_closed = _to_bool(_pick_field(flat, "pv_relay_closed"), default=True)
        load_relay_closed = _to_bool(_pick_field(flat, "load_relay_closed"), default=True)
        cycle_count = _to_int(_pick_field(flat, "cycle_count"), default=self._cycle_count)

        return ControllerTelemetry(
            timestamp_ms=timestamp_ms,
            mode=str(self._mode.value),
            bus_healthy=bus_healthy,
            safe_state=safe_state,
            emergency_stop_active=estop_active,
            watchdog_expired=watchdog_expired,
            watchdog_remaining_s=watchdog_remaining,
            fault_active=fault_active,
            fault_codes=fault_codes,
            pv_power_w=pv_power_w,
            load_power_w=load_power_w,
            grid_power_w=grid_power_w,
            grid_voltage_v=grid_voltage_v,
            grid_frequency_hz=grid_frequency_hz,
            battery_soc_pct=battery_soc_pct,
            battery_power_w=battery_power_w,
            battery_voltage_v=battery_voltage_v,
            battery_current_a=battery_current_a,
            battery_temperature_c=battery_temperature_c,
            battery_soh_pct=battery_soh_pct,
            max_charge_power_w=max_charge_power_w,
            max_discharge_power_w=max_discharge_power_w,
            min_soc_pct=min_soc_pct,
            max_soc_pct=max_soc_pct,
            battery_power_setpoint_w=battery_power_setpoint_w,
            pv_curtailment_pct=pv_curtailment_pct,
            grid_export_limit_w=grid_export_limit_w,
            grid_relay_closed=grid_relay_closed,
            battery_relay_closed=battery_relay_closed,
            pv_relay_closed=pv_relay_closed,
            load_relay_closed=load_relay_closed,
            cycle_count=cycle_count,
        )

    def read_telemetry_dict(self) -> Mapping[str, object]:
        """Return the 32 canonical telemetry keys as a plain Mapping."""
        telemetry = self._build_telemetry()
        return {
            "timestamp_ms": telemetry["timestamp_ms"],
            "mode": telemetry["mode"],
            "bus_healthy": telemetry["bus_healthy"],
            "safe_state": telemetry["safe_state"],
            "emergency_stop_active": telemetry["emergency_stop_active"],
            "watchdog_expired": telemetry["watchdog_expired"],
            "watchdog_remaining_s": telemetry["watchdog_remaining_s"],
            "fault_active": telemetry["fault_active"],
            "fault_codes": telemetry["fault_codes"],
            "pv_power_w": telemetry["pv_power_w"],
            "load_power_w": telemetry["load_power_w"],
            "grid_power_w": telemetry["grid_power_w"],
            "grid_voltage_v": telemetry["grid_voltage_v"],
            "grid_frequency_hz": telemetry["grid_frequency_hz"],
            "battery_soc_pct": telemetry["battery_soc_pct"],
            "battery_power_w": telemetry["battery_power_w"],
            "battery_voltage_v": telemetry["battery_voltage_v"],
            "battery_current_a": telemetry["battery_current_a"],
            "battery_temperature_c": telemetry["battery_temperature_c"],
            "battery_soh_pct": telemetry["battery_soh_pct"],
            "max_charge_power_w": telemetry["max_charge_power_w"],
            "max_discharge_power_w": telemetry["max_discharge_power_w"],
            "min_soc_pct": telemetry["min_soc_pct"],
            "max_soc_pct": telemetry["max_soc_pct"],
            "battery_power_setpoint_w": telemetry["battery_power_setpoint_w"],
            "pv_curtailment_pct": telemetry["pv_curtailment_pct"],
            "grid_export_limit_w": telemetry["grid_export_limit_w"],
            "grid_relay_closed": telemetry["grid_relay_closed"],
            "battery_relay_closed": telemetry["battery_relay_closed"],
            "pv_relay_closed": telemetry["pv_relay_closed"],
            "load_relay_closed": telemetry["load_relay_closed"],
            "cycle_count": telemetry["cycle_count"],
        }

    def apply_command_dict(self, command: Mapping[str, object]) -> Mapping[str, object]:
        """Validate and route a command mapping to the HAL under safety/watchdog guards."""
        cmd = _to_mapping(command)

        if _to_bool(cmd.get("emergency_stop"), default=False):
            self._emergency_stop_active = True
            self._mode = ControllerMode.EMERGENCY_STOP
            self._watchdog.trigger_safe_state()
            hal_res = _to_mapping(self._hal.enter_safe_state())
            ok = _to_bool(hal_res.get("ok"), default=True)
            err = _to_opt_str(hal_res.get("error"))
            self._last_error = err
            return {
                "ok": ok,
                "error": err,
                "mode": str(self._mode.value),
                "applied": {"emergency_stop": True},
            }

        if _to_bool(cmd.get("safe_state"), default=False):
            return self.trigger_safe_state(_to_str(cmd.get("reason"), default="commanded"))

        if _to_bool(cmd.get("reset_safe_state"), default=False):
            reset_res = self.reset_safe_state()
            return {
                "ok": reset_res["ok"],
                "error": reset_res["error"],
                "mode": reset_res["mode"],
                "applied": reset_res["applied"],
            }

        if self._sync_watchdog_safety():
            return {
                "ok": False,
                "error": "watchdog_expired",
                "mode": str(self._mode.value),
                "applied": {},
            }

        if self._emergency_stop_active or self._mode in {
            ControllerMode.SAFE_STATE,
            ControllerMode.EMERGENCY_STOP,
        }:
            return {
                "ok": False,
                "error": "controller_in_safe_state",
                "mode": str(self._mode.value),
                "applied": {},
            }

        if not self._hal.is_healthy():
            self._last_error = "bus_unhealthy"
            return {
                "ok": False,
                "error": "bus_unhealthy",
                "mode": str(self._mode.value),
                "applied": {},
            }

        if "mode" in cmd and cmd["mode"] is not None:
            requested_mode = _parse_mode(_to_str(cmd["mode"]))
            if requested_mode is None:
                return {
                    "ok": False,
                    "error": "invalid_mode",
                    "mode": str(self._mode.value),
                    "applied": {},
                }
            self._mode = requested_mode
            if requested_mode == ControllerMode.SAFE_STATE:
                return self.trigger_safe_state("mode_requested")

        sanitized: dict[str, object] = {}
        numeric_keys = {
            "battery_power_setpoint_w",
            "battery_power_w",
            "power_setpoint_w",
            "pv_curtailment_pct",
            "curtailment_pct",
            "grid_export_limit_w",
        }
        bool_keys = {
            "grid_relay_closed",
            "battery_relay_closed",
            "pv_relay_closed",
            "load_relay_closed",
        }

        for key, raw_val in cmd.items():
            if key == "mode":
                continue
            if key in numeric_keys:
                if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
                    if not math.isfinite(float(raw_val)):
                        return {
                            "ok": False,
                            "error": "non_finite_setpoint",
                            "mode": str(self._mode.value),
                            "applied": {},
                        }
                parsed_float = _to_float(raw_val, default=math.nan)
                if not math.isfinite(parsed_float):
                    return {
                        "ok": False,
                        "error": "invalid_setpoint",
                        "mode": str(self._mode.value),
                        "applied": {},
                    }
                if key in {"pv_curtailment_pct", "curtailment_pct"}:
                    parsed_float = max(0.0, min(100.0, parsed_float))
                elif key == "grid_export_limit_w":
                    parsed_float = max(0.0, parsed_float)
                sanitized[key] = parsed_float
            elif key in bool_keys:
                sanitized[key] = _to_bool(raw_val, default=False)
            elif isinstance(raw_val, (bool, int, float, str)):
                sanitized[key] = raw_val

        hal_res = _to_mapping(self._hal.write_actuator_command(sanitized))
        err = _to_opt_str(hal_res.get("error"))
        ok = _to_bool(hal_res.get("ok"), default=(err is None))
        applied = _to_mapping(hal_res.get("applied"))
        if ok and not applied:
            applied = dict(sanitized)
        if ok:
            self._last_applied.update(applied)
        self._last_error = err
        return {
            "ok": ok,
            "error": err,
            "mode": str(self._mode.value),
            "applied": applied,
        }

    def read_safety_dict(self) -> Mapping[str, object]:
        """Return safety status dictionary with canonical keys."""
        bus_healthy = self._hal.is_healthy()
        safety_raw = _to_mapping(self._hal.read_safety_status())
        watchdog_expired = self._watchdog.tripped or self._watchdog.is_expired()
        fault_codes = _to_str_list(safety_raw.get("fault_codes"))
        fault_active = _to_bool(
            safety_raw.get("fault_active"), default=len(fault_codes) > 0
        )
        emergency_stop_active = self._emergency_stop_active or _to_bool(
            safety_raw.get("emergency_stop_active"), default=False
        )
        hal_safe = _to_bool(safety_raw.get("safe"), default=True)
        safe = (
            hal_safe
            and bus_healthy
            and (not fault_active)
            and (not watchdog_expired)
            and (not emergency_stop_active)
        )
        return {
            "safe": safe,
            "bus_healthy": bus_healthy,
            "fault_active": fault_active,
            "fault_codes": fault_codes,
            "watchdog_expired": watchdog_expired,
            "emergency_stop_active": emergency_stop_active,
            "mode": str(self._mode.value),
        }

    def trigger_safe_state(self, reason: str = "") -> Mapping[str, object]:
        """Transition controller and HAL into safe state."""
        self._mode = ControllerMode.SAFE_STATE
        self._safe_state_reason = reason or None
        self._watchdog.trigger_safe_state()
        hal_res = _to_mapping(self._hal.enter_safe_state())
        err = _to_opt_str(hal_res.get("error"))
        ok = _to_bool(hal_res.get("ok"), default=(err is None))
        self._last_error = err if err is not None else self._safe_state_reason
        return {
            "ok": ok,
            "error": err,
            "mode": str(self._mode.value),
        }

    def get_mode_name(self) -> str:
        """Return the active controller mode string."""
        return str(self._mode.value)

    def set_mode_name(self, mode: str) -> bool:
        """Set the controller mode by name; returns False if unknown."""
        parsed = _parse_mode(mode)
        if parsed is None:
            return False
        if parsed == ControllerMode.SAFE_STATE:
            self.trigger_safe_state("mode_changed")
            return True
        if parsed == ControllerMode.EMERGENCY_STOP:
            self._emergency_stop_active = True
            self._mode = ControllerMode.EMERGENCY_STOP
            self._watchdog.trigger_safe_state()
            self._hal.enter_safe_state()
            return True
        self._mode = parsed
        return True

    def step_cycle(self, dt_s: float = 1.0) -> None:
        """Advance HAL and internal cycle state by dt_s seconds."""
        step_dt = _to_float(dt_s, default=1.0)
        if step_dt < 0.0:
            step_dt = 0.0
        self._hal.step(step_dt)
        self._now_ms += int(round(step_dt * 1000.0))
        self._cycle_count += 1
        self._sync_watchdog_safety()

    def kick_watchdog(self) -> None:
        """Feed the watchdog timer."""
        self._watchdog.kick()

    def read_telemetry(self) -> ControllerTelemetryResult:
        """Typed wrapper around read_telemetry_dict."""
        telemetry = self._build_telemetry()
        return ControllerTelemetryResult(
            ok=telemetry["bus_healthy"],
            error=self._last_error,
            mode=telemetry["mode"],
            telemetry=telemetry,
        )

    def apply_setpoints(self, setpoints: Mapping[str, object]) -> ControllerApplyResult:
        """Typed wrapper around apply_command_dict."""
        res = self.apply_command_dict(setpoints)
        return ControllerApplyResult(
            ok=_to_bool(res.get("ok"), default=False),
            error=_to_opt_str(res.get("error")),
            mode=_to_str(res.get("mode"), default=str(self._mode.value)),
            applied=_to_mapping(res.get("applied")),
        )

    def dispatch_manual_command(
        self, command: str | Mapping[str, object], value: object = None
    ) -> ManualCommandResult:
        """Dispatch a named manual command or command mapping."""
        if isinstance(command, str):
            cmd_name = command.strip()
            payload: dict[str, object] = {cmd_name: value if value is not None else True}
        else:
            cmd_name = _to_str(command.get("command"), default="manual")
            payload = _to_mapping(command)
        res = self.apply_command_dict(payload)
        return ManualCommandResult(
            ok=_to_bool(res.get("ok"), default=False),
            error=_to_opt_str(res.get("error")),
            mode=_to_str(res.get("mode"), default=str(self._mode.value)),
            command=cmd_name,
            applied=_to_mapping(res.get("applied")),
        )

    def get_controller_status(self) -> ControllerStatus:
        """Return a typed summary of controller operational status."""
        bus_healthy = self._hal.is_healthy()
        watchdog_tripped = self._watchdog.tripped or self._watchdog.is_expired()
        return ControllerStatus(
            mode=str(self._mode.value),
            bus_healthy=bus_healthy,
            safe_state=self._mode in {ControllerMode.SAFE_STATE, ControllerMode.EMERGENCY_STOP},
            emergency_stop_active=self._emergency_stop_active,
            watchdog_tripped=watchdog_tripped,
            watchdog_remaining_s=self._watchdog.remaining_seconds(),
            cycle_count=self._cycle_count,
            now_ms=self._now_ms,
            last_error=self._last_error,
        )

    def reset_safe_state(self, *, clear_faults: bool = True) -> ControllerApplyResult:
        """Reset safe state and watchdog latches if bus is healthy."""
        if not self._hal.is_healthy():
            self._last_error = "bus_unhealthy"
            return ControllerApplyResult(
                ok=False,
                error="bus_unhealthy",
                mode=str(self._mode.value),
                applied={},
            )
        if clear_faults:
            safety = _to_mapping(self._hal.read_safety_status())
            if _to_bool(safety.get("fault_active"), default=False):
                self._last_error = "fault_active"
                return ControllerApplyResult(
                    ok=False,
                    error="fault_active",
                    mode=str(self._mode.value),
                    applied={},
                )
        self._watchdog.reset()
        self._emergency_stop_active = False
        self._safe_state_reason = None
        self._last_error = None
        self._mode = ControllerMode.AUTO
        return ControllerApplyResult(
            ok=True,
            error=None,
            mode=str(self._mode.value),
            applied={"safe_state": False},
        )


Router = CommandRouter
