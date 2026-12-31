from __future__ import annotations

import math
from typing import Any, Optional, Protocol, TypedDict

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
    def advance_clock(self, now_ms: int) -> None: ...
    def kick_watchdog(self, now_ms: int) -> bool: ...
    def check_watchdog(self, now_ms: int) -> bool: ...
    def reset_safe_state(self, token: str, now_ms: int) -> bool: ...
    def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult: ...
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
    ) -> ControllerApplyResult: ...
    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: Optional[str] = None,
    ) -> ManualCommandResult: ...
    def record_error(self, error_code: str) -> None: ...
    def get_controller_status(self) -> ControllerStatus: ...


def _validate_timestamp(now_ms: int) -> int:
    """Validate that a millisecond timestamp is a non-negative non-bool integer."""
    if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
        raise ValueError(f"now_ms must be a non-negative int, got {now_ms!r}")
    return now_ms


def _validate_non_negative_finite_power(power_w: float) -> Optional[float]:
    """Return float(power_w) if finite, non-bool, and non-negative; else None."""
    if isinstance(power_w, bool) or not isinstance(power_w, (int, float)):
        return None
    value = float(power_w)
    if not math.isfinite(value) or value < 0.0:
        return None
    return value


class SEHGGateway:
    """Application-layer gateway orchestrating SEHG safety invariants and load control."""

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

        self._last_applied_heat_pump_w: Optional[float] = None
        self._last_applied_heat_pump_relay: Optional[bool] = None
        self._last_applied_wallbox_w: Optional[float] = None
        self._last_applied_wallbox_relay: Optional[bool] = None
        self._last_applied_battery_w: Optional[float] = None
        self._last_battery_soc_pct: Optional[float] = None

    def kick_watchdog(self, now_ms: int) -> bool:
        """Forward a watchdog heartbeat at now_ms to the underlying command router."""
        _validate_timestamp(now_ms)
        kicked = self._router.kick_watchdog(now_ms)
        if not kicked:
            self._watchdog_tripped = True
            self._enter_safe_state("WATCHDOG_TIMEOUT")
        return kicked

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        """Attempt to exit SAFE_STATE; permanently blocked when contactor_welded is latched."""
        _validate_timestamp(now_ms)
        if not isinstance(reset_token, str) or not reset_token.strip():
            return False

        if self._contactor_welded:
            self._last_error_code = "CONTACTOR_WELDED"
            self._router.record_error("CONTACTOR_WELDED")
            return False

        ctrl_status = self._router.get_controller_status()
        if ctrl_status["contactor_welded"]:
            self._contactor_welded = True
            self._enter_safe_state("CONTACTOR_WELDED")
            return False

        reset_ok = self._router.reset_safe_state(reset_token, now_ms)
        if not reset_ok:
            return False

        self._safe_state_active = False
        self._watchdog_tripped = False
        self._consecutive_crc_errors = 0
        self._phase_switch_in_progress = False
        self._pending_wallbox_phases = None
        self._last_error_code = None
        self._mode = (
            "THROTTLED" if now_ms < self._backpressure_cooldown_until_ms else "NORMAL"
        )
        return True

    def get_status(self) -> GatewayStatus:
        """Return the current 6-field GatewayStatus snapshot."""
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
        """Validate and dispatch a manual target power command under gateway safety guards."""
        _validate_timestamp(now_ms)

        if not isinstance(target, str) or target not in _VALID_MANUAL_TARGETS:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": f"Unsupported manual target: {target!r}",
            }

        validated_w = _validate_non_negative_finite_power(power_w)
        if validated_w is None:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": f"Invalid manual power_w: {power_w!r}",
            }

        if self._safe_state_active or self._contactor_welded:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "Command rejected while gateway is in SAFE_STATE",
            }

        if self._phase_switch_in_progress and target == "WALLBOX" and validated_w > 0.0:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "Wallbox phase switch zero-current dead-time in progress",
            }

        if now_ms < self._backpressure_cooldown_until_ms:
            prev_w = self._previous_power_for_target(target)
            if prev_w is not None and validated_w > prev_w:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": "Upward ramp blocked during bus backpressure cooldown",
                }

        effective_w = validated_w
        if target == "WALLBOX" and validated_w > 0.0:
            quantized_w, target_phases = quantize_wallbox_power(validated_w)
            if target_phases is None or quantized_w <= 0.0:
                return {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": f"Wallbox power {validated_w} W outside valid operating range",
                }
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
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": f"Battery discharge blocked at SOC <= {BATTERY_MIN_SOC_PCT}%",
            }

        result = self._router.dispatch_manual_command(
            target,
            effective_w,
            now_ms,
            command_id=command_id,
        )
        if result["accepted"]:
            self._record_manual_applied(target, result["applied_power_w"])
        return {
            "accepted": result["accepted"],
            "status": result["status"],
            "reason": result["reason"],
        }

    def step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]:
        """Execute one deterministic control-loop step at now_ms."""
        _validate_timestamp(now_ms)
        self._router.advance_clock(now_ms)

        if send_heartbeat and not self._router.kick_watchdog(now_ms):
            self._watchdog_tripped = True
            self._enter_safe_state("WATCHDOG_TIMEOUT")

        if self._router.check_watchdog(now_ms):
            self._watchdog_tripped = True
            self._enter_safe_state("WATCHDOG_TIMEOUT")

        telemetry = self._router.read_telemetry(now_ms)

        if telemetry["contactor_welded"]:
            self._contactor_welded = True
            self._enter_safe_state("CONTACTOR_WELDED")

        if self._safe_state_active or self._contactor_welded:
            self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)

        if not telemetry["ok"]:
            err = telemetry["error_code"] or "TELEMETRY_ERROR"
            self._consecutive_crc_errors = max(
                self._consecutive_crc_errors + 1,
                telemetry["consecutive_crc_errors"],
            )
            self._last_error_code = err
            self._router.record_error(err)
            if self._consecutive_crc_errors >= MAX_CONSECUTIVE_CRC_ERRORS:
                self._enter_safe_state(err)
                self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)

        self._consecutive_crc_errors = 0
        self._last_battery_soc_pct = telemetry["battery_soc_pct"]

        bus_v = telemetry["control_bus_voltage_v"]
        if not math.isfinite(bus_v) or bus_v < MIN_CONTROL_BUS_VOLTAGE_V:
            self._enter_safe_state("CONTROL_BUS_UVLO")
            self._apply_safe_state_setpoints(now_ms)
            return self._build_step_result(now_ms)

        if self._last_applied_heat_pump_w is None:
            self._last_applied_heat_pump_w = telemetry["heat_pump_power_w"]
            self._last_applied_heat_pump_relay = telemetry["heat_pump_relay_closed"]
        if self._last_applied_wallbox_w is None:
            self._last_applied_wallbox_w = telemetry["wallbox_power_w"]
            self._last_applied_wallbox_relay = telemetry["wallbox_relay_closed"]
        if self._last_applied_battery_w is None:
            self._last_applied_battery_w = telemetry["battery_power_w"]

        if not self._phase_switch_in_progress and telemetry["wallbox_phases"] in (1, 3):
            self._active_wallbox_phases = telemetry["wallbox_phases"]

        if telemetry["bus_backpressure_active"]:
            self._backpressure_cooldown_until_ms = max(
                self._backpressure_cooldown_until_ms,
                now_ms + BACKPRESSURE_COOLDOWN_MS,
            )
            bp_err = telemetry["error_code"] or "BUS_BACKPRESSURE"
            self._last_error_code = bp_err
            self._router.record_error(bp_err)

        throttled = (
            telemetry["bus_backpressure_active"]
            or now_ms < self._backpressure_cooldown_until_ms
        )

        rule_input = LoadRuleInput(
            pv_generation_w=telemetry["pv_generation_w"],
            base_house_load_w=telemetry["base_house_load_w"],
            battery_soc_pct=telemetry["battery_soc_pct"],
            active_wallbox_phases=self._active_wallbox_phases,
            emergency_bus_powered=telemetry["emergency_bus_powered"],
            critical_backup_load_w=self._critical_backup_load_w,
        )
        decision: LoadRuleDecision = compute_load_setpoints(rule_input)

        heat_pump_w = decision.heat_pump_w
        heat_pump_relay = decision.heat_pump_relay
        wallbox_w = decision.wallbox_w
        wallbox_relay = decision.wallbox_relay
        battery_w = self._clamp_battery_for_bms(
            decision.battery_w,
            telemetry["battery_soc_pct"],
        )
        desired_phases = decision.wallbox_phases

        # Enforce fail-open load shedding on emergency backup bus.
        if telemetry["emergency_bus_powered"]:
            heat_pump_w = 0.0
            heat_pump_relay = False
            wallbox_w = 0.0
            wallbox_relay = False

        if throttled:
            prev_hp_w = self._last_applied_heat_pump_w
            if prev_hp_w is not None and heat_pump_w > prev_hp_w:
                heat_pump_w = prev_hp_w
                heat_pump_relay = prev_hp_w > 0.0 and bool(
                    self._last_applied_heat_pump_relay
                )

            prev_wb_w = self._last_applied_wallbox_w
            if prev_wb_w is not None and wallbox_w > prev_wb_w:
                wallbox_w = prev_wb_w
                wallbox_relay = prev_wb_w > 0.0 and bool(
                    self._last_applied_wallbox_relay
                )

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
            # Maintain 0 W and open NO relay (0 ms bounce) throughout the 3000 ms dead-time.
            wallbox_w = 0.0
            wallbox_relay = False
            zero_current_ready = (
                telemetry["wallbox_power_w"] == 0.0
                and not telemetry["wallbox_relay_closed"]
                and telemetry["elapsed_zero_current_ms"] >= PHASE_SWITCH_ZERO_CURRENT_MS
            )
            if zero_current_ready and self._pending_wallbox_phases in (1, 3):
                wallbox_phase_switch = self._pending_wallbox_phases

        battery_w = self._clamp_battery_for_grid_limit(
            pv_generation_w=telemetry["pv_generation_w"],
            base_house_load_w=telemetry["base_house_load_w"],
            heat_pump_w=heat_pump_w,
            wallbox_w=wallbox_w,
            battery_w=battery_w,
            battery_soc_pct=telemetry["battery_soc_pct"],
        )

        # Ensure NO relays open whenever commanded load power is 0 W.
        if heat_pump_w <= 0.0:
            heat_pump_w = 0.0
            heat_pump_relay = False
        if wallbox_w <= 0.0:
            wallbox_w = 0.0
            wallbox_relay = False

        apply_res = self._router.apply_setpoints(
            heat_pump_w=heat_pump_w,
            heat_pump_relay=heat_pump_relay,
            wallbox_w=wallbox_w,
            wallbox_relay=wallbox_relay,
            battery_w=battery_w,
            now_ms=now_ms,
            wallbox_phase_switch=wallbox_phase_switch,
        )

        self._last_applied_heat_pump_w = apply_res["applied_heat_pump_w"]
        self._last_applied_heat_pump_relay = apply_res["applied_heat_pump_relay"]
        self._last_applied_wallbox_w = apply_res["applied_wallbox_w"]
        self._last_applied_wallbox_relay = apply_res["applied_wallbox_relay"]
        self._last_applied_battery_w = apply_res["applied_battery_w"]

        if wallbox_phase_switch is not None and apply_res["ok"]:
            self._active_wallbox_phases = apply_res["applied_wallbox_phases"]
            self._phase_switch_in_progress = False
            self._pending_wallbox_phases = None

        if apply_res["safe_state_triggered"]:
            ctrl_status = self._router.get_controller_status()
            if ctrl_status["contactor_welded"]:
                self._contactor_welded = True
                self._enter_safe_state("CONTACTOR_WELDED")
            else:
                self._enter_safe_state(apply_res["error_code"] or "SAFE_STATE_TRIGGERED")
            return self._build_step_result(now_ms)

        if not apply_res["ok"]:
            err = apply_res["error_code"] or "APPLY_SETPOINTS_FAILED"
            self._last_error_code = err
            self._router.record_error(err)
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

        return self._build_step_result(now_ms)

    def _enter_safe_state(self, error_code: str) -> None:
        self._safe_state_active = True
        self._mode = "SAFE_STATE"
        self._phase_switch_in_progress = False
        self._pending_wallbox_phases = None
        self._last_error_code = error_code
        self._router.record_error(error_code)

    def _apply_safe_state_setpoints(self, now_ms: int) -> None:
        apply_res = self._router.apply_setpoints(
            heat_pump_w=0.0,
            heat_pump_relay=False,
            wallbox_w=0.0,
            wallbox_relay=False,
            battery_w=0.0,
            now_ms=now_ms,
            wallbox_phase_switch=None,
        )
        self._last_applied_heat_pump_w = apply_res["applied_heat_pump_w"]
        self._last_applied_heat_pump_relay = apply_res["applied_heat_pump_relay"]
        self._last_applied_wallbox_w = apply_res["applied_wallbox_w"]
        self._last_applied_wallbox_relay = apply_res["applied_wallbox_relay"]
        self._last_applied_battery_w = apply_res["applied_battery_w"]

    def _build_step_result(self, now_ms: int) -> dict[str, Any]:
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

    def _clamp_battery_for_bms(
        self,
        battery_w: float,
        battery_soc_pct: float,
    ) -> float:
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
