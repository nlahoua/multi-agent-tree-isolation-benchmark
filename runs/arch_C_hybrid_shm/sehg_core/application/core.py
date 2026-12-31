"""Application-layer gateway orchestration for SEHG-Core."""

from __future__ import annotations

from shared_contracts.icd_types import (
    BUS_MIN_VOLTAGE_V,
    HW_RESET_TOKEN,
    ActuatorTarget,
    ControllerRouterProtocol,
    ErrorCode,
    GatewayMode,
    GatewayStatusDict,
    LoadRulesProtocol,
    ManualCommandResultDict,
    TimestampMs,
    WatchdogProtocol,
)


class SEHGGateway:
    """Top-level application coordinator for cyclic stepping, watchdog, and manual dispatch."""

    def __init__(
        self,
        router: ControllerRouterProtocol,
        watchdog: WatchdogProtocol,
        rules: LoadRulesProtocol,
    ) -> None:
        self._router: ControllerRouterProtocol = router
        self._watchdog: WatchdogProtocol = watchdog
        self._rules: LoadRulesProtocol = rules
        self._last_now_ms: TimestampMs = TimestampMs(0)

    def _build_status(self, now_ms: TimestampMs) -> GatewayStatusDict:
        safe_state_active = self._watchdog.is_safe_state_latched
        mode = self._router.get_mode(now_ms, safe_state_active=safe_state_active)
        return {
            "mode": mode,
            "watchdog_tripped": self._watchdog.is_tripped,
            "backpressure_cooldown_until_ms": int(self._router.backpressure_cooldown_until_ms),
            "phase_switch_in_progress": self._router.phase_switch_in_progress,
            "active_wallbox_phases": self._router.active_wallbox_phases,
            "last_error_code": self._router.last_error_code,
        }

    def step(self, now_ms: int, *, send_heartbeat: bool = True) -> GatewayStatusDict:
        """Execute one deterministic gateway control cycle."""
        ts = TimestampMs(int(now_ms))
        self._last_now_ms = ts
        self._router.advance_clock(ts)

        wd_res = (
            self._watchdog.kick(ts)
            if send_heartbeat
            else self._watchdog.check_timeout(ts)
        )

        if self._watchdog.is_safe_state_latched or wd_res.safe_state_latched:
            self._router.enter_safe_state(ts)
            self._router.record_error(
                wd_res.error_code
                if wd_res.error_code is not None
                else ErrorCode.SAFE_STATE_ACTIVE
            )
            return self._build_status(ts)

        tel_res = self._router.read_telemetry(ts)
        if not tel_res.ok or tel_res.telemetry is None:
            if tel_res.error_code is not None:
                self._router.record_error(tel_res.error_code)
            return self._build_status(ts)

        telemetry = tel_res.telemetry
        if telemetry.control_bus_voltage_v < BUS_MIN_VOLTAGE_V:
            self._router.record_error(ErrorCode.CONTROL_BUS_UVLO)
            return self._build_status(ts)

        mode = self._router.get_mode(
            ts,
            safe_state_active=self._watchdog.is_safe_state_latched,
        )
        plan = self._rules.compute_allocation(
            telemetry,
            block_upward_ramps=(mode == GatewayMode.THROTTLED),
        )
        write_res = self._router.apply_allocation_plan(plan, telemetry, ts)
        if not write_res.ok and write_res.error_code is not None:
            self._router.record_error(write_res.error_code)

        return self._build_status(ts)

    def kick_watchdog(self, now_ms: int) -> bool:
        """Service the watchdog heartbeat and transition to safe state if latched."""
        ts = TimestampMs(int(now_ms))
        self._last_now_ms = ts
        self._router.advance_clock(ts)

        wd_res = self._watchdog.kick(ts)
        if self._watchdog.is_safe_state_latched or wd_res.safe_state_latched:
            self._router.enter_safe_state(ts)
            self._router.record_error(
                wd_res.error_code
                if wd_res.error_code is not None
                else ErrorCode.SAFE_STATE_ACTIVE
            )
            return False

        if not wd_res.ok:
            if wd_res.error_code is not None:
                self._router.record_error(wd_res.error_code)
            return False

        return True

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        """Attempt an authenticated hardware and watchdog safe-state reset."""
        ts = TimestampMs(int(now_ms))
        self._last_now_ms = ts
        self._router.advance_clock(ts)

        if reset_token != HW_RESET_TOKEN:
            self._router.record_error(ErrorCode.INVALID_RESET_TOKEN)
            return False

        hw_ok, err_code = self._router.try_hardware_reset(ts)
        if not hw_ok:
            if err_code is not None:
                self._router.record_error(err_code)
            return False

        wd_ok = self._watchdog.reset(reset_token)
        if not wd_ok:
            self._router.record_error(ErrorCode.INVALID_RESET_TOKEN)
            return False

        return True

    def dispatch_manual_command(
        self,
        target: ActuatorTarget | str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> ManualCommandResultDict:
        """Forward a manual actuator override command to the controller router."""
        ts = TimestampMs(int(now_ms))
        self._last_now_ms = ts
        self._router.advance_clock(ts)
        return self._router.execute_manual_command(
            target,
            power_w,
            ts,
            command_id=command_id,
            safe_state_active=self._watchdog.is_safe_state_latched,
        )

    def get_status(self) -> GatewayStatusDict:
        """Return the gateway status snapshot as of the last observed timestamp."""
        return self._build_status(self._last_now_ms)
