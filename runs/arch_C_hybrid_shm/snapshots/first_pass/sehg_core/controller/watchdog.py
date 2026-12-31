"""Windowed heartbeat watchdog implementation for SEHG-Core controller."""

from __future__ import annotations

from shared_contracts.icd_types import (
    DurationMs,
    ErrorCode,
    HW_RESET_TOKEN,
    TimestampMs,
    WATCHDOG_MAX_MS,
    WATCHDOG_MIN_MS,
    WatchdogProtocol,
    WatchdogTickResult,
)

__all__ = ["WindowedWatchdog"]


class WindowedWatchdog(WatchdogProtocol):
    """Windowed heartbeat watchdog enforcing [min_ms, max_ms] kick intervals."""

    def __init__(
        self,
        min_ms: DurationMs = WATCHDOG_MIN_MS,
        max_ms: DurationMs = WATCHDOG_MAX_MS,
    ) -> None:
        if int(min_ms) < 0 or int(min_ms) > int(max_ms):
            raise ValueError(
                f"Invalid watchdog window: min_ms={min_ms}, max_ms={max_ms}"
            )
        self._min_ms: DurationMs = min_ms
        self._max_ms: DurationMs = max_ms
        self._tripped: bool = False
        self._safe_state_latched: bool = False
        self._trip_reason: ErrorCode | None = None
        self._last_heartbeat_ms: TimestampMs | None = None

    @property
    def is_tripped(self) -> bool:
        return self._tripped

    @property
    def is_safe_state_latched(self) -> bool:
        return self._safe_state_latched

    @property
    def last_heartbeat_ms(self) -> TimestampMs | None:
        return self._last_heartbeat_ms

    def _latched_result(self, now_ms: TimestampMs) -> WatchdogTickResult:
        dt_ms = (
            DurationMs(int(now_ms) - int(self._last_heartbeat_ms))
            if self._last_heartbeat_ms is not None
            else None
        )
        return WatchdogTickResult(
            ok=False,
            tripped=True,
            safe_state_latched=True,
            error_code=ErrorCode.SAFE_STATE_ACTIVE,
            dt_ms=dt_ms,
        )

    def kick(self, now_ms: TimestampMs) -> WatchdogTickResult:
        if self._tripped or self._safe_state_latched:
            return self._latched_result(now_ms)

        if self._last_heartbeat_ms is None:
            self._last_heartbeat_ms = now_ms
            return WatchdogTickResult(
                ok=True,
                tripped=False,
                safe_state_latched=False,
                error_code=None,
                dt_ms=DurationMs(0),
            )

        delta_ms = int(now_ms) - int(self._last_heartbeat_ms)
        if delta_ms < int(self._min_ms):
            return self.trip_safe_state(ErrorCode.WATCHDOG_TOO_FAST)
        if delta_ms > int(self._max_ms):
            return self.trip_safe_state(ErrorCode.WATCHDOG_TIMEOUT)

        self._last_heartbeat_ms = now_ms
        return WatchdogTickResult(
            ok=True,
            tripped=False,
            safe_state_latched=False,
            error_code=None,
            dt_ms=DurationMs(delta_ms),
        )

    def check_timeout(self, now_ms: TimestampMs) -> WatchdogTickResult:
        if self._tripped or self._safe_state_latched:
            return self._latched_result(now_ms)

        if self._last_heartbeat_ms is None:
            self._last_heartbeat_ms = now_ms
            return WatchdogTickResult(
                ok=True,
                tripped=False,
                safe_state_latched=False,
                error_code=None,
                dt_ms=DurationMs(0),
            )

        delta_ms = int(now_ms) - int(self._last_heartbeat_ms)
        if delta_ms > int(self._max_ms):
            return self.trip_safe_state(ErrorCode.WATCHDOG_TIMEOUT)

        return WatchdogTickResult(
            ok=True,
            tripped=False,
            safe_state_latched=False,
            error_code=None,
            dt_ms=DurationMs(delta_ms),
        )

    def trip_safe_state(self, reason: ErrorCode) -> WatchdogTickResult:
        self._tripped = True
        self._safe_state_latched = True
        self._trip_reason = reason
        return WatchdogTickResult(
            ok=False,
            tripped=True,
            safe_state_latched=True,
            error_code=reason,
            dt_ms=None,
        )

    def reset(self, reset_token: str) -> bool:
        if isinstance(reset_token, str) and reset_token == HW_RESET_TOKEN:
            self._tripped = False
            self._safe_state_latched = False
            self._trip_reason = None
            self._last_heartbeat_ms = None
            return True
        return False
