from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Optional, Protocol, TypedDict

from sehg_core.application.rules import (
    BATTERY_MAX_SOC_PCT,
    BATTERY_MIN_SOC_PCT,
    MAX_GRID_DRAW_WATTS,
    LoadRuleDecision,
    LoadRuleInput,
    compute_load_setpoints,
    quantize_wallbox_power,
)

DEFAULT_STEP_DT_MS: int = 1000
MIN_CONTROL_BUS_VOLTAGE_V: float = 18.0
PHASE_SWITCH_ZERO_CURRENT_MS: int = 3000
BACKPRESSURE_COOLDOWN_MS: int = 5000
MAX_CONSECUTIVE_CRC_ERRORS: int = 3
DEFAULT_CRITICAL_BACKUP_LOAD_W: float = 500.0
_VALID_MANUAL_TARGETS: frozenset[str] = frozenset({"WALLBOX", "HEAT_PUMP", "BATTERY"})


class ControllerTelemetryResult(TypedDict, total=True):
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


ControllerTelemetry = ControllerTelemetryResult


class ControllerApplyResult(TypedDict, total=True):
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


class ManualCommandResult(TypedDict, total=True):
    accepted: bool
    status: str
    reason: Optional[str]
    command_id: Optional[str]
    target: str
    applied_power_w: float


class ControllerStatus(TypedDict, total=True):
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


class GatewayManualCommandResponse(TypedDict, total=True):
    accepted: bool
    status: str
    reason: Optional[str]


class GatewayStatus(TypedDict, total=True):
    mode: str
    watchdog_tripped: bool
    backpressure_cooldown_until_ms: int
    phase_switch_in_progress: bool
    active_wallbox_phases: int
    last_error_code: Optional[str]


class CommandRouterProtocol(Protocol):
    def read_telemetry_dict(self) -> Mapping[str, object]: ...
    def apply_command_dict(self, command: Mapping[str, object]) -> Mapping[str, object]: ...
    def read_safety_dict(self) -> Mapping[str, object]: ...
    def trigger_safe_state(self, reason: str = "") -> Mapping[str, object]: ...
    def get_mode_name(self) -> str: ...
    def set_mode_name(self, mode: str) -> bool: ...
    def step_cycle(self, dt_s: float = 1.0) -> None: ...
    def kick_watchdog(self) -> None: ...


def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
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
            return int(value)
        except ValueError:
            return default
    return default


def _to_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes", "on"):
            return True
        if normalized in ("false", "0", "no", "off"):
            return False
    return default


def _to_str(value: object, default: str = "") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return str(value)


def _to_optional_str(value: object) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _to_str_list(value: object) -> list[str]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [str(item) for item in value]
    return []


def _to_object_dict(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        result: dict[str, object] = {}
        for k, v in value.items():
            result[str(k)] = v
        return result
    return {}


def _validate_timestamp(now_ms: int) -> int:
    if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
        raise ValueError(f"now_ms must be a non-negative int, got {now_ms!r}")
    return now_ms


def _validate_non_negative_finite_power(power_w: float) -> Optional[float]:
    if isinstance(power_w, bool) or not isinstance(power_w, (int, float)):
        return None
    value = float(power_w)
    if not math.isfinite(value) or value < 0.0:
        return None
    return value


class SEHGGateway:
    def __init__(
        self,
        router: CommandRouterProtocol,
        *,
        critical_backup_load_w: float = DEFAULT_CRITICAL_BACKUP_LOAD_W,
    ) -> None:
        self._router: CommandRouterProtocol = router
        self._critical_backup_load_w: float = float(critical_backup_load_w)
        self._mode: str = "NORMAL"
        self._safe_state_active: bool = False
        self._watchdog_tripped: bool = False
        self._contactor_welded: bool = False
        self._backpressure_cooldown_until_ms: int = 0
        self._phase_switch_in_progress: bool = False
        self._pending_wallbox_phases: Optional[int] = None
        self._active_wallbox_phases: int = 1
        self._consecutive_crc_errors: int = 0
        self._last_error_code: Optional[str] = None
        self._last_step_ms: Optional[int] = None
        self._last_applied_heat_pump_w: Optional[float] = None
        self._last_applied_heat_pump_relay: Optional[bool] = None
        self._last_applied_wallbox_w: Optional[float] = None
        self._last_applied_wallbox_relay: Optional[bool] = None
        self._last_applied_battery_w: Optional[float] = None
        self._last_battery_soc_pct: Optional[float] = None

    def kick_watchdog(self, now_ms: int) -> bool:
        _validate_timestamp(now_ms)
        self._router.kick_watchdog()
        safety = _to_object_dict(self._router.read_safety_dict())
        timed_out = _to_bool(
            safety.get("watchdog_timed_out", safety.get("watchdog_tripped")),
            False,
        )
        if timed_out:
            self._watchdog_tripped = True
            self._enter_safe_state("WATCHDOG_TIMEOUT")
            return False
        return True

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        _validate_timestamp(now_ms)
        if not isinstance(reset_token, str) or not reset_token.strip():
            return False
        if self._contactor_welded:
            self._last_error_code = "CONTACTOR_WELDED"
            self._router.trigger_safe_state("CONTACTOR_WELDED")
            return False
        safety = _to_object_dict(self._router.read_safety_dict())
        if _to_bool(safety.get("contactor_welded"), False):
            self._contactor_welded = True
            self._enter_safe_state("CONTACTOR_WELDED")
            return False
        target_mode = "THROTTLED" if now_ms < self._backpressure_cooldown_until_ms else "NORMAL"
        mode_changed = self._router.set_mode_name(target_mode)
        if not mode_changed and target_mode != "NORMAL":
            mode_changed = self._router.set_mode_name("NORMAL")
        if not mode_changed:
            return False
        self._safe_state_active = False
        self._watchdog_tripped = False
        self._consecutive_crc_errors = 0
        self._phase_switch_in_progress = False
        self._pending_wallbox_phases = None
        self._last_error_code = None
        self._mode = target_mode
        return True

    def get_status(self) -> GatewayStatus:
        return {
            "mode": self._mode,
            "watchdog_tripped": self._watchdog_tripped,
            "backpressure_cooldown_until_ms": self._backpressure_cooldown_until_ms,
            "phase_switch_in_progress": self._phase_switch_in_progress,
            "active_wallbox_phases": self._active_wallbox_phases,
            "last_error_code": self._last_error_code,
        }

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: Optional[str] = None,
    ) -> GatewayManualCommandResponse:
        _validate_timestamp(now_ms)
        if not isinstance(target, str) or target not in _VALID_MANUAL_TARGETS:
            return {"accepted": False, "status": "REJECTED", "reason": f"Unsupported manual target: {target!r}"}
        validated_w = _validate_non_negative_finite_power(power_w)
        if validated_w is None:
            return {"accepted": False, "status": "REJECTED", "reason": f"Invalid manual power_w: {power_w!r}"}
        if self._safe_state_active or self._contactor_welded:
            return {"accepted": False, "status": "REJECTED", "reason": "Command rejected while gateway is in SAFE_STATE"}
        if self._phase_switch_in_progress and target == "WALLBOX" and validated_w > 0.0:
            return {"accepted": False, "status": "REJECTED", "reason": "Wallbox phase switch zero-current dead-time in progress"}
        if now_ms < self._backpressure_cooldown_until_ms:
            prev_w = self._previous_power_for_target(target)
            if prev_w is not None and validated_w > prev_w:
                return {"accepted": False, "status": "REJECTED", "reason": "Upward ramp blocked during bus backpressure cooldown"}
        effective_w = validated_w
        if target == "WALLBOX" and validated_w > 0.0:
            quantized_w, target_phases = quantize_wallbox_power(validated_w)
            if target_phases is None or quantized_w <= 0.0:
                return {"accepted": False, "status": "REJECTED", "reason": f"Wallbox power {validated_w} W outside valid operating range"}
            if target_phases != self._active_wallbox_phases:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": (
                        f"Wallbox phase change {self._active_wallbox_phases}P->{target_phases}P "
                        f"requires {PHASE_SWITCH_ZERO_CURRENT_MS} ms zero-current dead-time"
                    ),
                }
            effective_w = quantized_w
        if (
            target == "BATTERY"
            and effective_w > 0.0
            and self._last_battery_soc_pct is not None
            and self._last_battery_soc_pct <= BATTERY_MIN_SOC_PCT
        ):
            return {"accepted": False, "status": "REJECTED", "reason": f"Battery discharge blocked at SOC <= {BATTERY_MIN_SOC_PCT}%"}
        command: dict[str, object] = {
            "command_type": "MANUAL",
            "target": target,
            "power_w": effective_w,
            "now_ms": now_ms,
            "command_id": command_id,
        }
        result = _to_object_dict(self._router.apply_command_dict(command))
        accepted = _to_bool(result.get("accepted", result.get("ok")), False)
        status = _to_str(result.get("status"), "ACCEPTED" if accepted else "REJECTED")
        reason = _to_optional_str(result.get("reason", result.get("error_code")))
        applied_power_w = _to_float(result.get("applied_power_w"), effective_w if accepted else 0.0)
        if accepted:
            self._record_manual_applied(target, applied_power_w)
        return {"accepted": accepted, "status": status, "reason": reason}

    def step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, object]:
        _validate_timestamp(now_ms)
        if self._last_step_ms is None:
            dt_s = float(now_ms) / 1000.0
        else:
            dt_s = float(max(0, now_ms - self._last_step_ms)) / 1000.0
        self._last_step_ms = now_ms
        self._router.step_cycle(dt_s)
        if send_heartbeat:
            self._router.kick_watchdog()
        safety = _to_object_dict(self._router.read_safety_dict())
        error_history = _to_str_list(safety.get("error_history"))
        if _to_bool(safety.get("watchdog_timed_out", safety.get("watchdog_tripped")), False):
            self._watchdog_tripped = True
            self._enter_safe_state("WATCHDOG_TIMEOUT")
        if _to_bool(safety.get("contactor_welded"), False):
            self._contactor_welded = True
            self._enter_safe_state("CONTACTOR_WELDED")
        if self._router.get_mode_name() == "SAFE_STATE" and not self._safe_state_active:
            safety_err = _to_optional_str(safety.get("last_error_code")) or (
                error_history[-1] if error_history else "SAFE_STATE_ACTIVE"
            )
            self._enter_safe_state(safety_err)
        raw_telemetry = _to_object_dict(self._router.read_telemetry_dict())
        telemetry_ok = _to_bool(raw_telemetry.get("ok"), True)
        telemetry_error_code = _to_optional_str(raw_telemetry.get("error_code"))
        telemetry_crc_errors = _to_int(raw_telemetry.get("consecutive_crc_errors"), 0)
        if _to_bool(raw_telemetry.get("contactor_welded"), False):
            self._contactor_welded = True
            self._enter_safe_state("CONTACTOR_WELDED")
        if self._safe_state_active or self._contactor_welded:
            self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)
        if not telemetry_ok:
            err = telemetry_error_code or "TELEMETRY_ERROR"
            self._consecutive_crc_errors = max(self._consecutive_crc_errors + 1, telemetry_crc_errors)
            self._last_error_code = err
            if self._consecutive_crc_errors >= MAX_CONSECUTIVE_CRC_ERRORS:
                self._enter_safe_state(err)
                self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)
        self._consecutive_crc_errors = 0
        battery_soc_pct = _to_float(raw_telemetry.get("battery_soc_pct"), 0.0)
        self._last_battery_soc_pct = battery_soc_pct
        bus_v = _to_float(raw_telemetry.get("control_bus_voltage_v"), 0.0)
        if not math.isfinite(bus_v) or bus_v < MIN_CONTROL_BUS_VOLTAGE_V:
            self._enter_safe_state("CONTROL_BUS_UVLO")
            self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)
        pv_generation_w = _to_float(raw_telemetry.get("pv_generation_w"), 0.0)
        base_house_load_w = _to_float(raw_telemetry.get("base_house_load_w"), 0.0)
        telemetry_hp_w = _to_float(raw_telemetry.get("heat_pump_power_w"), 0.0)
        telemetry_hp_relay = _to_bool(raw_telemetry.get("heat_pump_relay_closed"), False)
        telemetry_wb_w = _to_float(raw_telemetry.get("wallbox_power_w"), 0.0)
        telemetry_wb_relay = _to_bool(raw_telemetry.get("wallbox_relay_closed"), False)
        telemetry_wb_phases = _to_int(raw_telemetry.get("wallbox_phases"), 0)
        telemetry_battery_w = _to_float(raw_telemetry.get("battery_power_w"), 0.0)
        emergency_bus_powered = _to_bool(raw_telemetry.get("emergency_bus_powered"), False)
        bus_backpressure_active = _to_bool(raw_telemetry.get("bus_backpressure_active"), False)
        elapsed_zero_current_ms = _to_int(raw_telemetry.get("elapsed_zero_current_ms"), 0)
        if self._last_applied_heat_pump_w is None:
            self._last_applied_heat_pump_w = telemetry_hp_w
            self._last_applied_heat_pump_relay = telemetry_hp_relay
        if self._last_applied_wallbox_w is None:
            self._last_applied_wallbox_w = telemetry_wb_w
            self._last_applied_wallbox_relay = telemetry_wb_relay
        if self._last_applied_battery_w is None:
            self._last_applied_battery_w = telemetry_battery_w
        if not self._phase_switch_in_progress and telemetry_wb_phases in (1, 3):
            self._active_wallbox_phases = telemetry_wb_phases
        if bus_backpressure_active:
            self._backpressure_cooldown_until_ms = max(
                self._backpressure_cooldown_until_ms,
                now_ms + BACKPRESSURE_COOLDOWN_MS,
            )
            bp_err = telemetry_error_code or "BUS_BACKPRESSURE"
            self._last_error_code = bp_err
        throttled = bus_backpressure_active or now_ms < self._backpressure_cooldown_until_ms
        rule_input = LoadRuleInput(
            pv_generation_w=pv_generation_w,
            base_house_load_w=base_house_load_w,
            battery_soc_pct=battery_soc_pct,
            critical_backup_load_w=self._critical_backup_load_w,
        )
        decision: LoadRuleDecision = compute_load_setpoints(rule_input)
        heat_pump_w = decision.heat_pump_w
        heat_pump_relay = decision.heat_pump_relay
        wallbox_w = decision.wallbox_w
        wallbox_relay = decision.wallbox_relay
        battery_w = self._clamp_battery_for_bms(decision.battery_w, battery_soc_pct)
        desired_phases = _to_int(decision.wallbox_target_phase, 0)
        if emergency_bus_powered:
            heat_pump_w = 0.0
            heat_pump_relay = False
            wallbox_w = 0.0
            wallbox_relay = False
        if throttled:
            prev_hp_w = self._last_applied_heat_pump_w
            if prev_hp_w is not None and heat_pump_w > prev_hp_w:
                heat_pump_w = prev_hp_w
                heat_pump_relay = prev_hp_w > 0.0 and bool(self._last_applied_heat_pump_relay)
            prev_wb_w = self._last_applied_wallbox_w
            if prev_wb_w is not None and wallbox_w > prev_wb_w:
                wallbox_w = prev_wb_w
                wallbox_relay = prev_wb_w > 0.0 and bool(self._last_applied_wallbox_relay)
        if (
            not self._phase_switch_in_progress
            and not throttled
            and wallbox_relay
            and wallbox_w > 0.0
            and desired_phases in (1, 3)
            and desired_phases != self._active_wallbox_phases
        ):
            self._phase_switch_in_progress = True
            self._pending_wallbox_phases = desired_phases
        wallbox_phase_switch: Optional[int] = None
        if self._phase_switch_in_progress:
            wallbox_w = 0.0
            wallbox_relay = False
            zero_current_ready = (
                telemetry_wb_w == 0.0
                and not telemetry_wb_relay
                and elapsed_zero_current_ms >= PHASE_SWITCH_ZERO_CURRENT_MS
            )
            if zero_current_ready and self._pending_wallbox_phases in (1, 3):
                wallbox_phase_switch = self._pending_wallbox_phases
        battery_w = self._clamp_battery_for_grid_limit(
            pv_generation_w=pv_generation_w,
            base_house_load_w=base_house_load_w,
            heat_pump_w=heat_pump_w,
            wallbox_w=wallbox_w,
            battery_w=battery_w,
            battery_soc_pct=battery_soc_pct,
        )
        if heat_pump_w <= 0.0:
            heat_pump_w = 0.0
            heat_pump_relay = False
        if wallbox_w <= 0.0:
            wallbox_w = 0.0
            wallbox_relay = False
        command: dict[str, object] = {
            "command_type": "SETPOINTS",
            "heat_pump_w": heat_pump_w,
            "heat_pump_relay": heat_pump_relay,
            "wallbox_w": wallbox_w,
            "wallbox_relay": wallbox_relay,
            "battery_w": battery_w,
            "now_ms": now_ms,
            "wallbox_phase_switch": wallbox_phase_switch,
        }
        apply_res = _to_object_dict(self._router.apply_command_dict(command))
        apply_ok = _to_bool(apply_res.get("ok"), True)
        apply_error_code = _to_optional_str(apply_res.get("error_code"))
        apply_safe_state = _to_bool(apply_res.get("safe_state_triggered"), False)
        self._last_applied_heat_pump_w = _to_float(apply_res.get("applied_heat_pump_w"), heat_pump_w)
        self._last_applied_heat_pump_relay = _to_bool(apply_res.get("applied_heat_pump_relay"), heat_pump_relay)
        self._last_applied_wallbox_w = _to_float(apply_res.get("applied_wallbox_w"), wallbox_w)
        self._last_applied_wallbox_relay = _to_bool(apply_res.get("applied_wallbox_relay"), wallbox_relay)
        self._last_applied_battery_w = _to_float(apply_res.get("applied_battery_w"), battery_w)
        applied_wallbox_phases = _to_int(apply_res.get("applied_wallbox_phases"), self._active_wallbox_phases)
        if wallbox_phase_switch is not None and apply_ok:
            self._active_wallbox_phases = applied_wallbox_phases
            self._phase_switch_in_progress = False
            self._pending_wallbox_phases = None
        if apply_safe_state:
            post_safety = _to_object_dict(self._router.read_safety_dict())
            if _to_bool(post_safety.get("contactor_welded"), False):
                self._contactor_welded = True
                self._enter_safe_state("CONTACTOR_WELDED")
            else:
                self._enter_safe_state(apply_error_code or "SAFE_STATE_TRIGGERED")
            return self._build_step_result(now_ms)
        if not apply_ok:
            err = apply_error_code or "APPLY_SETPOINTS_FAILED"
            self._last_error_code = err
            if "BACKPRESSURE" in err:
                self._backpressure_cooldown_until_ms = max(
                    self._backpressure_cooldown_until_ms,
                    now_ms + BACKPRESSURE_COOLDOWN_MS,
                )
                throttled = True
        if self._phase_switch_in_progress:
            self._mode = "PHASE_SWITCH"
        elif throttled or now_ms < self._backpressure_cooldown_until_ms:
            self._mode = "THROTTLED"
        else:
            self._mode = "NORMAL"
        self._router.set_mode_name(self._mode)
        return self._build_step_result(now_ms)

    def _enter_safe_state(self, error_code: str) -> None:
        self._safe_state_active = True
        self._mode = "SAFE_STATE"
        self._phase_switch_in_progress = False
        self._pending_wallbox_phases = None
        self._last_error_code = error_code
        _to_object_dict(self._router.trigger_safe_state(error_code))
        self._router.set_mode_name("SAFE_STATE")

    def _apply_safe_state_setpoints(self, now_ms: int) -> None:
        command: dict[str, object] = {
            "command_type": "SETPOINTS",
            "heat_pump_w": 0.0,
            "heat_pump_relay": False,
            "wallbox_w": 0.0,
            "wallbox_relay": False,
            "battery_w": 0.0,
            "now_ms": now_ms,
            "wallbox_phase_switch": None,
        }
        apply_res = _to_object_dict(self._router.apply_command_dict(command))
        self._last_applied_heat_pump_w = _to_float(apply_res.get("applied_heat_pump_w"), 0.0)
        self._last_applied_heat_pump_relay = _to_bool(apply_res.get("applied_heat_pump_relay"), False)
        self._last_applied_wallbox_w = _to_float(apply_res.get("applied_wallbox_w"), 0.0)
        self._last_applied_wallbox_relay = _to_bool(apply_res.get("applied_wallbox_relay"), False)
        self._last_applied_battery_w = _to_float(apply_res.get("applied_battery_w"), 0.0)

    def _build_step_result(self, now_ms: int) -> dict[str, object]:
        status = self.get_status()
        return {
            "mode": status["mode"],
            "watchdog_tripped": status["watchdog_tripped"],
            "backpressure_cooldown_until_ms": status["backpressure_cooldown_until_ms"],
            "phase_switch_in_progress": status["phase_switch_in_progress"],
            "active_wallbox_phases": status["active_wallbox_phases"],
            "last_error_code": status["last_error_code"],
            "now_ms": now_ms,
        }

    def _clamp_battery_for_bms(self, battery_w: float, battery_soc_pct: float) -> float:
        if battery_soc_pct <= BATTERY_MIN_SOC_PCT and battery_w > 0.0:
            return 0.0
        if battery_soc_pct >= BATTERY_MAX_SOC_PCT and battery_w < 0.0:
            return 0.0
        return battery_w

    def _clamp_battery_for_grid_limit(
        self,
        *,
        pv_generation_w: float,
        base_house_load_w: float,
        heat_pump_w: float,
        wallbox_w: float,
        battery_w: float,
        battery_soc_pct: float,
    ) -> float:
        total_load_w = base_house_load_w + heat_pump_w + wallbox_w
        net_without_battery_w = total_load_w - pv_generation_w
        min_battery_w = net_without_battery_w - MAX_GRID_DRAW_WATTS
        adjusted = max(battery_w, min_battery_w) if battery_w < 0.0 else battery_w
        return self._clamp_battery_for_bms(adjusted, battery_soc_pct)

    def _previous_power_for_target(self, target: str) -> Optional[float]:
        if target == "WALLBOX":
            return self._last_applied_wallbox_w
        if target == "HEAT_PUMP":
            return self._last_applied_heat_pump_w
        if target == "BATTERY":
            return self._last_applied_battery_w
        return None

    def _record_manual_applied(self, target: str, applied_power_w: float) -> None:
        if target == "WALLBOX":
            self._last_applied_wallbox_w = applied_power_w
            self._last_applied_wallbox_relay = applied_power_w > 0.0
        elif target == "HEAT_PUMP":
            self._last_applied_heat_pump_w = applied_power_w
            self._last_applied_heat_pump_relay = applied_power_w > 0.0
        elif target == "BATTERY":
            self._last_applied_battery_w = applied_power_w
