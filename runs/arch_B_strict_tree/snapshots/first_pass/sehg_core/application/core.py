from __future__ import annotations

from typing import Any, Protocol, TypedDict

from sehg_core.application.rules import (
    MAX_GRID_DRAW_WATTS,
    LoadRuleDecision,
    LoadRuleInput,
    compute_load_setpoints,
    quantize_wallbox_power,
    recompute_battery_setpoint,
)

MIN_CONTROL_BUS_VOLTAGE_V: float = 18.0
PHASE_SWITCH_ZERO_CURRENT_MS: int = 3000
DEFAULT_STEP_DT_MS: int = 1000

__all__ = [
    "CommandRouterProtocol",
    "ControllerApplyResult",
    "ControllerStatus",
    "ControllerTelemetry",
    "ControllerTelemetryResult",
    "DEFAULT_STEP_DT_MS",
    "MAX_GRID_DRAW_WATTS",
    "MIN_CONTROL_BUS_VOLTAGE_V",
    "ManualCommandResult",
    "PHASE_SWITCH_ZERO_CURRENT_MS",
    "SEHGGateway",
]


class ControllerTelemetry(TypedDict):
    pv_generation_w: float
    base_house_load_w: float
    critical_backup_load_w: float
    net_grid_import_w: float
    wallbox_power_w: float
    wallbox_current_a: float
    heat_pump_power_w: float
    heat_pump_current_a: float
    ev_requested_w: float
    heat_pump_demand_w: float
    ev_connected: bool
    tariff_zone: str
    control_bus_voltage_v: float
    battery_power_w: float
    battery_current_a: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float
    battery_soc_pct: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool
    elapsed_zero_current_ms: int
    contact_bounce_remaining_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class ControllerTelemetryResult(TypedDict):
    ok: bool
    error_code: str | None
    telemetry: ControllerTelemetry | None


class ControllerApplyResult(TypedDict):
    ok: bool
    error_code: str | None
    rolled_back: bool


class ManualCommandResult(TypedDict):
    accepted: bool
    status: str
    reason: str | None
    phase_switch_target: int | None
    effective_power_w: float | None


class ControllerStatus(TypedDict):
    mode: str
    watchdog_tripped: bool
    backpressure_cooldown_until_ms: int
    active_wallbox_phases: int
    last_error_code: str | None


class CommandRouterProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...

    def kick_watchdog(self, now_ms: int) -> bool: ...

    def check_watchdog(self, now_ms: int) -> bool: ...

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool: ...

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
        wallbox_phase_switch: int | None = None,
    ) -> ControllerApplyResult: ...

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> ManualCommandResult: ...

    def record_error(self, error_code: str) -> None: ...

    def get_controller_status(self) -> ControllerStatus: ...


class SEHGGateway:
    """Application gateway orchestrating telemetry, load rules, and safe phase switching."""

    def __init__(self, router: CommandRouterProtocol) -> None:
        self._router: CommandRouterProtocol = router
        self._phase_switch_in_progress: bool = False
        self._pending_target_phase: int | None = None
        self._pending_manual_target_w: float | None = None
        self._pre_switch_wallbox_w: float = 0.0
        self._last_step_ms: int | None = None

    def _reset_phase_switch_state(self) -> None:
        self._phase_switch_in_progress = False
        self._pending_target_phase = None
        self._pending_manual_target_w = None
        self._pre_switch_wallbox_w = 0.0

    def _recompute_battery(
        self,
        telemetry: ControllerTelemetry,
        decision: LoadRuleDecision,
        *,
        heat_pump_w: float,
        wallbox_w: float,
        mode: str,
    ) -> float:
        return recompute_battery_setpoint(
            tariff_zone=telemetry["tariff_zone"],
            mandatory_load_w=decision["mandatory_load_w"],
            heat_pump_w=heat_pump_w,
            wallbox_w=wallbox_w,
            pv_generation_w=telemetry["pv_generation_w"],
            avail_charge_w=decision["avail_charge_w"],
            avail_discharge_w=decision["avail_discharge_w"],
            mode=mode,
            current_battery_w=telemetry["battery_power_w"],
        )

    def get_status(self) -> dict[str, Any]:
        status = self._router.get_controller_status()
        return {
            "mode": status["mode"],
            "watchdog_tripped": status["watchdog_tripped"],
            "backpressure_cooldown_until_ms": status["backpressure_cooldown_until_ms"],
            "phase_switch_in_progress": self._phase_switch_in_progress,
            "active_wallbox_phases": status["active_wallbox_phases"],
            "last_error_code": status["last_error_code"],
        }

    def kick_watchdog(self, now_ms: int) -> bool:
        self._router.advance_clock(now_ms)
        return self._router.kick_watchdog(now_ms)

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        self._router.advance_clock(now_ms)
        ok = self._router.reset_safe_state(reset_token, now_ms)
        if ok:
            self._reset_phase_switch_state()
        return ok

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> dict[str, Any]:
        self._router.advance_clock(now_ms)
        result = self._router.dispatch_manual_command(
            target,
            power_w,
            now_ms,
            command_id=command_id,
        )
        phase_target = result["phase_switch_target"]
        if result["accepted"] and phase_target is not None:
            active_phases = self._router.get_controller_status()["active_wallbox_phases"]
            if phase_target != active_phases:
                self._phase_switch_in_progress = True
                self._pending_target_phase = phase_target
                self._pending_manual_target_w = (
                    result["effective_power_w"]
                    if result["effective_power_w"] is not None
                    else power_w
                )
        return {
            "accepted": result["accepted"],
            "status": result["status"],
            "reason": result["reason"],
        }

    def step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]:
        if self._last_step_ms is None:
            dt_ms = DEFAULT_STEP_DT_MS
        else:
            dt_ms = max(0, now_ms - self._last_step_ms)
        self._last_step_ms = now_ms

        self._router.advance_clock(now_ms)

        watchdog_ok = (
            self._router.kick_watchdog(now_ms)
            if send_heartbeat
            else self._router.check_watchdog(now_ms)
        )
        if not watchdog_ok:
            return {**self.get_status(), "now_ms": now_ms}

        status = self._router.get_controller_status()
        if status["mode"] == "SAFE_STATE":
            return {**self.get_status(), "now_ms": now_ms}

        telemetry_res = self._router.read_telemetry(now_ms)
        telemetry = telemetry_res["telemetry"]
        if not telemetry_res["ok"] or telemetry is None:
            return {**self.get_status(), "now_ms": now_ms}

        if telemetry["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V:
            is_active = (
                telemetry["heat_pump_relay_closed"]
                or telemetry["wallbox_relay_closed"]
                or telemetry["heat_pump_power_w"] > 0.0
                or telemetry["wallbox_power_w"] > 0.0
                or telemetry["battery_power_w"] != 0.0
            )
            if is_active:
                self._router.apply_setpoints(
                    heat_pump_w=0.0,
                    heat_pump_relay=False,
                    wallbox_w=0.0,
                    wallbox_relay=False,
                    battery_w=0.0,
                    now_ms=now_ms,
                )
            self._router.record_error("VOLTAGE_SAG")
            return {**self.get_status(), "now_ms": now_ms}

        mode = status["mode"]
        active_wallbox_phases = status["active_wallbox_phases"]

        decision = compute_load_setpoints(
            LoadRuleInput(
                pv_generation_w=telemetry["pv_generation_w"],
                base_house_load_w=telemetry["base_house_load_w"],
                critical_backup_load_w=telemetry["critical_backup_load_w"],
                heat_pump_demand_w=telemetry["heat_pump_demand_w"],
                ev_requested_w=telemetry["ev_requested_w"],
                ev_connected=telemetry["ev_connected"],
                tariff_zone=telemetry["tariff_zone"],
                battery_soc_pct=telemetry["battery_soc_pct"],
                capacity_wh=telemetry["capacity_wh"],
                max_charge_w=telemetry["max_charge_w"],
                max_discharge_w=telemetry["max_discharge_w"],
                mode=mode,
                current_heat_pump_w=telemetry["heat_pump_power_w"],
                current_wallbox_w=telemetry["wallbox_power_w"],
                current_battery_w=telemetry["battery_power_w"],
                dt_ms=dt_ms,
            )
        )

        heat_pump_w = decision["heat_pump_w"]
        heat_pump_relay = decision["heat_pump_relay"]
        wallbox_w = decision["wallbox_w"]
        wallbox_relay = decision["wallbox_relay"]
        battery_w = decision["battery_w"]
        target_phase = decision["wallbox_target_phase"]
        wallbox_phase_switch: int | None = None
        clear_phase_switch_on_ok = False

        if not self._phase_switch_in_progress:
            # Branch A: evaluate whether a new phase switch should start.
            if target_phase is not None and target_phase != active_wallbox_phases:
                if mode == "THROTTLED" and target_phase > active_wallbox_phases:
                    if telemetry["wallbox_relay_closed"]:
                        wallbox_w, _ = quantize_wallbox_power(
                            min(wallbox_w, telemetry["wallbox_power_w"])
                        )
                        wallbox_relay = wallbox_w > 0.0
                    else:
                        wallbox_w = 0.0
                        wallbox_relay = False
                    battery_w = self._recompute_battery(
                        telemetry,
                        decision,
                        heat_pump_w=heat_pump_w,
                        wallbox_w=wallbox_w,
                        mode=mode,
                    )
                else:
                    # Step 1: latch switch and drop wallbox to 0 W / open relay.
                    self._phase_switch_in_progress = True
                    self._pending_target_phase = target_phase
                    self._pre_switch_wallbox_w = telemetry["wallbox_power_w"]
                    wallbox_w = 0.0
                    wallbox_relay = False
                    battery_w = self._recompute_battery(
                        telemetry,
                        decision,
                        heat_pump_w=heat_pump_w,
                        wallbox_w=0.0,
                        mode=mode,
                    )
        else:
            # Branch B: hold Step 2 until contactor is open, non-welded, settled, and zero-current.
            safe_to_switch = (
                not telemetry["wallbox_relay_closed"]
                and not telemetry["contactor_welded"]
                and telemetry["elapsed_zero_current_ms"] >= PHASE_SWITCH_ZERO_CURRENT_MS
                and telemetry["contact_bounce_remaining_ms"] == 0
            )
            if not safe_to_switch:
                wallbox_w = 0.0
                wallbox_relay = False
                battery_w = self._recompute_battery(
                    telemetry,
                    decision,
                    heat_pump_w=heat_pump_w,
                    wallbox_w=0.0,
                    mode=mode,
                )
            elif self._pending_target_phase is None:
                self._reset_phase_switch_state()
            else:
                # Step 3: commit phase switch; clear latched state only on apply_res["ok"].
                wallbox_phase_switch = self._pending_target_phase
                clear_phase_switch_on_ok = True
                if self._pending_manual_target_w is not None:
                    if telemetry["ev_connected"] and mode != "THROTTLED":
                        q_w, _ = quantize_wallbox_power(self._pending_manual_target_w)
                        wallbox_w = q_w
                        wallbox_relay = wallbox_w > 0.0
                    else:
                        wallbox_w = decision["wallbox_w"]
                        wallbox_relay = decision["wallbox_relay"]
                    battery_w = self._recompute_battery(
                        telemetry,
                        decision,
                        heat_pump_w=heat_pump_w,
                        wallbox_w=wallbox_w,
                        mode=mode,
                    )

        apply_res = self._router.apply_setpoints(
            heat_pump_w=heat_pump_w,
            heat_pump_relay=heat_pump_relay,
            wallbox_w=wallbox_w,
            wallbox_relay=wallbox_relay,
            battery_w=battery_w,
            now_ms=now_ms,
            wallbox_phase_switch=wallbox_phase_switch,
        )
        if clear_phase_switch_on_ok and apply_res["ok"]:
            self._reset_phase_switch_state()

        return {**self.get_status(), "now_ms": now_ms}
