from __future__ import annotations

from typing import Optional, Protocol, TypedDict

from sehg_core.domain.load_rules import (
    LoadRuleDecision,
    LoadRuleInput,
    evaluate_load_rules,
)

DEFAULT_STEP_DT_MS: int = 1000
MIN_CONTROL_BUS_VOLTAGE_V: float = 20.0
PHASE_SWITCH_ZERO_CURRENT_MS: int = 500
BACKPRESSURE_COOLDOWN_MS: int = 5000
MAX_CONSECUTIVE_CRC_ERRORS: int = 3
DEFAULT_CRITICAL_BACKUP_LOAD_W: float = 500.0

_VALID_MANUAL_TARGETS: frozenset[str] = frozenset(
    {"WALLBOX", "HEAT_PUMP", "BATTERY"}
)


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


class SEHGGateway:
    """Application-layer gateway coordinating domain load rules and hardware routing."""

    def __init__(self, router: CommandRouterProtocol) -> None:
        self._router: CommandRouterProtocol = router
        self._tariff_zone: str = "NORMAL"
        self._max_charge_w: float = 5000.0
        self._max_discharge_w: float = 5000.0
        self._capacity_wh: float = 10000.0
        self._critical_backup_load_w: float = DEFAULT_CRITICAL_BACKUP_LOAD_W

        self._mode: str = "NORMAL"
        self._watchdog_tripped: bool = False
        self._backpressure_cooldown_until_ms: int = 0
        self._phase_switch_in_progress: bool = False
        self._pending_target_phase: Optional[int] = None
        self._active_wallbox_phases: int = 3
        self._last_error_code: Optional[str] = None
        self._last_step_ms: Optional[int] = None
        self._seen_command_ids: set[str] = set()
        self._last_avail_charge_w: float = 0.0
        self._last_avail_discharge_w: float = 0.0
        self._last_mandatory_load_w: float = 0.0

    def set_tariff_zone(self, tariff_zone: str) -> None:
        self._tariff_zone = tariff_zone

    def reset_safe_state(self, token: str, now_ms: int) -> bool:
        reset_ok = self._router.reset_safe_state(token, now_ms)
        if reset_ok:
            self._watchdog_tripped = False
            self._mode = "NORMAL"
            self._last_error_code = None
        return reset_ok

    def step(self, now_ms: int) -> ControllerApplyResult:
        self._router.advance_clock(now_ms)
        self._router.check_watchdog(now_ms)
        controller_status = self._router.get_controller_status()
        self._active_wallbox_phases = controller_status["active_wallbox_phases"]

        if controller_status["watchdog_timed_out"]:
            self._watchdog_tripped = True
            self._mode = "SAFE_STATE"
            self._record_gateway_error("WATCHDOG_TIMEOUT")

        telemetry = self._router.read_telemetry(now_ms)
        if not telemetry["ok"]:
            err = telemetry["error_code"] or "TELEMETRY_READ_FAILED"
            self._record_gateway_error(err)
            if (
                telemetry["consecutive_crc_errors"] >= MAX_CONSECUTIVE_CRC_ERRORS
                or telemetry["contactor_welded"]
                or telemetry["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V
            ):
                self._mode = "SAFE_STATE"
            return self._apply_safe_state_setpoints(now_ms)

        self._active_wallbox_phases = telemetry["wallbox_phases"]
        contact_bounce_remaining_ms = 0

        self._mode = self._determine_mode(telemetry, controller_status)
        if telemetry["bus_backpressure_active"]:
            self._backpressure_cooldown_until_ms = now_ms + BACKPRESSURE_COOLDOWN_MS
            self._record_gateway_error("BUS_BACKPRESSURE")

        if (
            self._mode != "SAFE_STATE"
            and now_ms < self._backpressure_cooldown_until_ms
        ):
            self._router.kick_watchdog(now_ms)
            return ControllerApplyResult(
                ok=False,
                error_code="BUS_BACKPRESSURE_COOLDOWN",
                safe_state_triggered=False,
                rolled_back=False,
                applied_heat_pump_w=telemetry["heat_pump_power_w"],
                applied_heat_pump_relay=telemetry["heat_pump_relay_closed"],
                applied_wallbox_w=telemetry["wallbox_power_w"],
                applied_wallbox_relay=telemetry["wallbox_relay_closed"],
                applied_wallbox_phases=telemetry["wallbox_phases"],
                applied_battery_w=telemetry["battery_power_w"],
            )

        dt_ms = (
            DEFAULT_STEP_DT_MS
            if self._last_step_ms is None
            else max(1, now_ms - self._last_step_ms)
        )
        self._last_step_ms = now_ms

        ev_requested_w = telemetry["wallbox_power_w"]
        heat_pump_demand_w = telemetry["heat_pump_power_w"]
        ev_connected = bool(
            telemetry["wallbox_relay_closed"] or telemetry["wallbox_power_w"] > 0.0
        )

        rule_input = LoadRuleInput(
            pv_generation_w=telemetry["pv_generation_w"],
            base_house_load_w=telemetry["base_house_load_w"],
            critical_backup_load_w=self._critical_backup_load_w,
            heat_pump_demand_w=heat_pump_demand_w,
            ev_requested_w=ev_requested_w,
            ev_connected=ev_connected,
            tariff_zone=self._tariff_zone,
            battery_soc_pct=telemetry["battery_soc_pct"],
            capacity_wh=self._capacity_wh,
            max_charge_w=self._max_charge_w,
            max_discharge_w=self._max_discharge_w,
            mode=self._mode,
            current_heat_pump_w=telemetry["heat_pump_power_w"],
            current_wallbox_w=telemetry["wallbox_power_w"],
            current_battery_w=telemetry["battery_power_w"],
            dt_ms=dt_ms,
        )
        decision: LoadRuleDecision = evaluate_load_rules(rule_input)
        self._last_avail_charge_w = decision.avail_charge_w
        self._last_avail_discharge_w = decision.avail_discharge_w
        self._last_mandatory_load_w = decision.mandatory_load_w

        wallbox_w = decision.wallbox_w
        wallbox_relay = decision.wallbox_relay
        wallbox_phase_switch: Optional[int] = None

        target_phase = decision.wallbox_target_phase
        if target_phase in (1, 3) and target_phase != telemetry["wallbox_phases"]:
            self._phase_switch_in_progress = True
            self._pending_target_phase = target_phase
            wallbox_w = 0.0
            wallbox_relay = False
            zero_current_ready = (
                telemetry["wallbox_power_w"] == 0.0
                and not telemetry["wallbox_relay_closed"]
                and telemetry["elapsed_zero_current_ms"] >= PHASE_SWITCH_ZERO_CURRENT_MS
                and contact_bounce_remaining_ms == 0
            )
            if zero_current_ready:
                wallbox_phase_switch = target_phase
        else:
            self._phase_switch_in_progress = False
            self._pending_target_phase = None

        apply_result = self._router.apply_setpoints(
            heat_pump_w=decision.heat_pump_w,
            heat_pump_relay=decision.heat_pump_relay,
            wallbox_w=wallbox_w,
            wallbox_relay=wallbox_relay,
            battery_w=decision.battery_w,
            now_ms=now_ms,
            wallbox_phase_switch=wallbox_phase_switch,
        )

        self._active_wallbox_phases = apply_result["applied_wallbox_phases"]
        if (
            wallbox_phase_switch is not None
            and apply_result["ok"]
            and apply_result["applied_wallbox_phases"] == wallbox_phase_switch
        ):
            self._phase_switch_in_progress = False
            self._pending_target_phase = None

        if not apply_result["ok"] and apply_result["error_code"] is not None:
            self._last_error_code = apply_result["error_code"]

        if apply_result["safe_state_triggered"]:
            self._mode = "SAFE_STATE"
        elif not self._watchdog_tripped and self._mode != "SAFE_STATE":
            self._router.kick_watchdog(now_ms)

        return apply_result

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: Optional[str] = None,
    ) -> GatewayManualCommandResponse:
        normalized_target = target.strip().upper()
        if normalized_target not in _VALID_MANUAL_TARGETS:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": f"Unsupported manual target: {target}",
            }

        if command_id is not None and command_id in self._seen_command_ids:
            return {
                "accepted": False,
                "status": "DUPLICATE",
                "reason": f"Duplicate command_id: {command_id}",
            }

        if now_ms < self._backpressure_cooldown_until_ms:
            return {
                "accepted": False,
                "status": "REJECTED",
                "reason": "BUS_BACKPRESSURE_COOLDOWN",
            }

        if command_id is not None:
            self._seen_command_ids.add(command_id)

        result = self._router.dispatch_manual_command(
            normalized_target,
            power_w,
            now_ms,
            command_id=command_id,
        )
        return {
            "accepted": result["accepted"],
            "status": result["status"],
            "reason": result["reason"],
        }

    def get_status(self) -> GatewayStatus:
        return {
            "mode": self._mode,
            "watchdog_tripped": self._watchdog_tripped,
            "backpressure_cooldown_until_ms": self._backpressure_cooldown_until_ms,
            "phase_switch_in_progress": self._phase_switch_in_progress,
            "active_wallbox_phases": self._active_wallbox_phases,
            "last_error_code": self._last_error_code,
        }

    def _determine_mode(
        self,
        telemetry: ControllerTelemetryResult,
        controller_status: ControllerStatus,
    ) -> str:
        if telemetry["contactor_welded"]:
            self._record_gateway_error("CONTACTOR_WELDED")
            return "SAFE_STATE"
        if telemetry["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V:
            self._record_gateway_error("CONTROL_BUS_UNDERVOLTAGE")
            return "SAFE_STATE"
        if telemetry["consecutive_crc_errors"] >= MAX_CONSECUTIVE_CRC_ERRORS:
            self._record_gateway_error("CRC_ERROR_THRESHOLD")
            return "SAFE_STATE"
        if (
            controller_status["safe_state_active"]
            or controller_status["watchdog_timed_out"]
            or self._watchdog_tripped
        ):
            return "SAFE_STATE"
        if (
            telemetry["emergency_bus_powered"]
            or telemetry["emergency_backup_relay_closed"]
        ):
            return "EMERGENCY_BACKUP"
        return "NORMAL"

    def _record_gateway_error(self, error_code: str) -> None:
        self._last_error_code = error_code
        self._router.record_error(error_code)

    def _apply_safe_state_setpoints(self, now_ms: int) -> ControllerApplyResult:
        result = self._router.apply_setpoints(
            heat_pump_w=0.0,
            heat_pump_relay=False,
            wallbox_w=0.0,
            wallbox_relay=False,
            battery_w=0.0,
            now_ms=now_ms,
            wallbox_phase_switch=None,
        )
        self._active_wallbox_phases = result["applied_wallbox_phases"]
        return result


__all__ = [
    "DEFAULT_STEP_DT_MS",
    "MIN_CONTROL_BUS_VOLTAGE_V",
    "PHASE_SWITCH_ZERO_CURRENT_MS",
    "CommandRouterProtocol",
    "ControllerApplyResult",
    "ControllerStatus",
    "ControllerTelemetry",
    "ControllerTelemetryResult",
    "GatewayManualCommandResponse",
    "GatewayStatus",
    "ManualCommandResult",
    "SEHGGateway",
]
