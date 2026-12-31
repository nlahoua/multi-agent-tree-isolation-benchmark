"""SEHGGateway: top-level Application Layer facade and stepped control loop."""

from __future__ import annotations

from typing import Any

from sehg_core.application.rules import LoadManagementEngine
from sehg_core.controller.router import CommandRouter
from sehg_core.controller.watchdog import HardwareWatchdog


class SEHGGateway:
    """Top-level Smart-Energy & Home-Automation Gateway control facade.

    Coordinates the stepped deterministic control loop, windowed hardware
    watchdog, latched safe-state recovery, and validated manual command dispatch.
    All Application-level energy decisions operate strictly in W and A.
    """

    def __init__(
        self,
        router: CommandRouter,
        watchdog: HardwareWatchdog,
        rules: LoadManagementEngine | None = None,
    ) -> None:
        self._router: CommandRouter = router
        self._watchdog: HardwareWatchdog = watchdog
        self._rules: LoadManagementEngine = (
            rules if rules is not None else LoadManagementEngine()
        )
        self._last_now_ms: int = 0

    def step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]:
        """Advance simulated time to now_ms and execute one deterministic control cycle."""
        self._last_now_ms = now_ms
        self._router.advance_clock(now_ms)

        # Latched SAFE_STATE: never auto-recover on heartbeats; keep coils de-energized
        if self._watchdog.is_tripped:
            self._router.probe_reset_preconditions(now_ms)
            return self.get_status()

        # Evaluate windowed hardware watchdog
        if send_heartbeat:
            watchdog_ok = self._watchdog.kick(now_ms)
        else:
            watchdog_ok = self._watchdog.check_timeout(now_ms)

        if not watchdog_ok:
            self._router.enter_safe_state_hardware(now_ms, self._watchdog.trip_reason)
            return self.get_status()

        # Execute clocked bus telemetry read and transactional control cycle
        self._router.begin_cycle(now_ms)
        telemetry, _read_err = self._router.read_telemetry(now_ms)
        if telemetry is None:
            return self.get_status()

        manual_hp_w = self._router.get_manual_override(
            "HEAT_PUMP",
            telemetry.load_request_version,
        )
        manual_wb_w = self._router.get_manual_override(
            "WALLBOX",
            telemetry.load_request_version,
        )
        manual_batt_w = self._router.get_manual_override(
            "BATTERY",
            telemetry.load_request_version,
        )

        plan = self._rules.compute_plan(
            telemetry,
            manual_hp_w=manual_hp_w,
            manual_wb_w=manual_wb_w,
            manual_batt_w=manual_batt_w,
        )
        self._router.apply_control_plan(plan, telemetry, now_ms)
        return self.get_status()

    def kick_watchdog(self, now_ms: int) -> bool:
        """Feed the hardware watchdog explicitly at now_ms.

        Returns True iff accepted inside [20, 50] ms (or first anchor kick) while
        not latched in SAFE_STATE. Immediately de-energizes all coils if tripped.
        """
        self._last_now_ms = now_ms
        self._router.advance_clock(now_ms)

        was_tripped = self._watchdog.is_tripped
        accepted = self._watchdog.kick(now_ms)
        if not accepted and not was_tripped and self._watchdog.is_tripped:
            self._router.enter_safe_state_hardware(now_ms, self._watchdog.trip_reason)
        return accepted

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        """Attempt to clear a latched SAFE_STATE.

        Succeeds iff reset_token == "SEHG-HW-RESET-ACK",
        control_bus_voltage_v >= 18.0 V, and not bus_backpressure_active.
        """
        self._last_now_ms = now_ms
        control_bus_voltage_v, bus_backpressure_active = (
            self._router.probe_reset_preconditions(now_ms)
        )
        ok, err = self._watchdog.attempt_reset(
            reset_token=reset_token,
            now_ms=now_ms,
            control_bus_voltage_v=control_bus_voltage_v,
            bus_backpressure_active=bus_backpressure_active,
        )
        if not ok:
            if err is not None:
                self._router.set_last_error_code(err)
            return False

        self._router.restore_normal_grid_mode(now_ms)
        return True

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> dict[str, Any]:
        """Dispatch a validated manual command for WALLBOX, HEAT_PUMP, or BATTERY."""
        self._last_now_ms = now_ms
        return self._router.dispatch_manual_command(
            target=target,
            power_w=power_w,
            now_ms=now_ms,
            command_id=command_id,
            is_safe_state=self._watchdog.is_tripped,
        )

    def get_status(self) -> dict[str, Any]:
        """Return the gateway's current operating status dictionary."""
        if self._watchdog.is_tripped:
            mode = "SAFE_STATE"
        elif self._router.is_throttled(self._last_now_ms):
            mode = "THROTTLED"
        else:
            mode = "NORMAL"

        cooldown = (
            0
            if mode == "NORMAL"
            else self._router.backpressure_cooldown_until_ms
        )

        return {
            "mode": mode,
            "watchdog_tripped": bool(self._watchdog.is_tripped),
            "backpressure_cooldown_until_ms": int(cooldown),
            "phase_switch_in_progress": bool(self._router.phase_switch_in_progress),
            "active_wallbox_phases": int(self._router.active_wallbox_phases),
            "last_error_code": self._router.last_error_code,
        }
