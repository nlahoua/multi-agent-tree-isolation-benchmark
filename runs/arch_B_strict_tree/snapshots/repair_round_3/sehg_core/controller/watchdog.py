"""Windowed hardware watchdog timer for safety-critical controller loops."""
from __future__ import annotations

from collections.abc import Callable
import math
import time
from typing import Final

__all__ = [
    "MIN_WINDOW_MS",
    "MAX_WINDOW_MS",
    "RESET_ACK_TOKEN",
    "MIN_RESET_BUS_VOLTAGE_V",
    "REASON_EARLY_KICK",
    "REASON_LATE_KICK",
    "REASON_TIMEOUT",
    "REASON_INVALID_TIMESTAMP",
    "HardwareWatchdog",
]

MIN_WINDOW_MS: Final[int] = 20
MAX_WINDOW_MS: Final[int] = 50
RESET_ACK_TOKEN: Final[str] = "SEHG-HW-RESET-ACK"
MIN_RESET_BUS_VOLTAGE_V: Final[float] = 18.0
REASON_EARLY_KICK: Final[str] = "WATCHDOG_EARLY_KICK"
REASON_LATE_KICK: Final[str] = "WATCHDOG_LATE_KICK"
REASON_TIMEOUT: Final[str] = "WATCHDOG_TIMEOUT"
REASON_INVALID_TIMESTAMP: Final[str] = "WATCHDOG_INVALID_TIMESTAMP"


def _is_valid_timestamp(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def _validate_non_negative_int(value: int, name: str) -> int:
    if not _is_valid_timestamp(value):
        raise ValueError(f"{name} must be a non-negative non-bool integer")
    return value


class HardwareWatchdog:
    """Windowed hardware watchdog with latching fault semantics."""

    min_window_ms: int
    max_window_ms: int
    _timeout_s: float
    _clock: Callable[[], float]
    _clock_is_default: bool
    _on_trip: Callable[[str], None] | None
    _tripped: bool
    _trip_reason: str | None
    _last_kick_s: float
    _has_explicit_s: bool
    last_heartbeat_ms: int | None
    armed_since_ms: int | None

    def __init__(
        self,
        min_window_ms: int = MIN_WINDOW_MS,
        max_window_ms: int = MAX_WINDOW_MS,
        timeout_s: float = 5.0,
        clock: Callable[[], float] | None = None,
        on_trip: Callable[[str], None] | None = None,
    ) -> None:
        _validate_non_negative_int(min_window_ms, "min_window_ms")
        _validate_non_negative_int(max_window_ms, "max_window_ms")
        if min_window_ms > max_window_ms:
            raise ValueError("min_window_ms must be <= max_window_ms")
        if (
            isinstance(timeout_s, bool)
            or not isinstance(timeout_s, (int, float))
            or not math.isfinite(timeout_s)
            or timeout_s <= 0.0
        ):
            raise ValueError("timeout_s must be a positive finite number")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable or None")
        if on_trip is not None and not callable(on_trip):
            raise TypeError("on_trip must be callable or None")

        self.min_window_ms = min_window_ms
        self.max_window_ms = max_window_ms
        self._timeout_s = float(timeout_s)
        self._clock_is_default = clock is None
        self._clock = time.monotonic if clock is None else clock
        self._on_trip = on_trip
        self._tripped = False
        self._trip_reason = None
        self._last_kick_s = self._resolve_now_s(None)
        self._has_explicit_s = False
        self.last_heartbeat_ms = None
        self.armed_since_ms = None

    def _resolve_now_s(self, now_s: float | None) -> float:
        raw = self._clock() if now_s is None else now_s
        if (
            isinstance(raw, bool)
            or not isinstance(raw, (int, float))
            or not math.isfinite(raw)
        ):
            raise ValueError("now_s must be a finite number")
        return float(raw)

    @property
    def timeout_s(self) -> float:
        """Return the configured watchdog timeout in seconds."""
        return self._timeout_s

    @property
    def tripped(self) -> bool:
        """Return True if the watchdog has tripped into safe state."""
        return self._tripped

    @property
    def trip_reason(self) -> str | None:
        """Return the latched trip reason, if any."""
        return self._trip_reason

    @property
    def is_latched(self) -> bool:
        """Return True if a watchdog fault is currently latched."""
        return self._tripped

    @property
    def last_kick_ms(self) -> int | None:
        """Return the timestamp of the most recent accepted kick, if any."""
        return self.last_heartbeat_ms

    @property
    def fault_reason(self) -> str | None:
        """Return the latched fault reason, if any."""
        return self._trip_reason

    def _trip(self, reason: str) -> None:
        if self._tripped:
            return
        self._tripped = True
        self._trip_reason = reason
        if self._on_trip is not None:
            self._on_trip(reason)

    def latch_fault(self, reason: str) -> None:
        """Externally latch the watchdog into fault state with a reason."""
        if not self._tripped:
            resolved = reason if isinstance(reason, str) and reason else "EXTERNAL_FAULT"
            self._trip(resolved)

    def kick(self, now_s: float | None = None) -> None:
        """Feed the watchdog timer with an optional timestamp in seconds."""
        t = self._resolve_now_s(now_s)
        if not self._tripped:
            self._last_kick_s = t
            if now_s is not None:
                self._has_explicit_s = True

    def is_expired(self, now_s: float | None = None) -> bool:
        """Return True if the watchdog has tripped or its seconds timeout elapsed."""
        if self._tripped:
            return True
        if now_s is not None and self._clock_is_default and not self._has_explicit_s:
            self._resolve_now_s(now_s)
            return False
        t = self._resolve_now_s(now_s)
        elapsed = t - self._last_kick_s
        if elapsed >= self._timeout_s:
            self._trip(REASON_TIMEOUT)
            return True
        return False

    def remaining_seconds(self, now_s: float | None = None) -> float:
        """Return remaining seconds before timeout, or 0.0 if tripped/expired."""
        if self._tripped:
            return 0.0
        if now_s is not None and self._clock_is_default and not self._has_explicit_s:
            self._resolve_now_s(now_s)
            return self._timeout_s
        t = self._resolve_now_s(now_s)
        elapsed = t - self._last_kick_s
        if elapsed <= 0.0:
            return self._timeout_s
        remaining = self._timeout_s - elapsed
        return 0.0 if remaining <= 0.0 else remaining

    def reset(self, now_s: float | None = None) -> None:
        """Clear latched state and re-arm the watchdog timer."""
        t = self._resolve_now_s(now_s)
        self._tripped = False
        self._trip_reason = None
        self._last_kick_s = t
        self._has_explicit_s = now_s is not None
        self.last_heartbeat_ms = None
        self.armed_since_ms = None

    def trigger_safe_state(self, reason: str = "") -> None:
        """Latch the watchdog into safe state with an optional reason."""
        resolved = (
            reason if isinstance(reason, str) and reason else "SAFE_STATE_TRIGGERED"
        )
        self._trip(resolved)

    def try_kick(self, now_ms: int) -> bool:
        """Attempt a windowed heartbeat kick in milliseconds."""
        if self._tripped:
            return False
        if not _is_valid_timestamp(now_ms):
            self._trip(REASON_INVALID_TIMESTAMP)
            return False
        if self.last_heartbeat_ms is None:
            if self.armed_since_ms is not None and now_ms < self.armed_since_ms:
                self._trip(REASON_INVALID_TIMESTAMP)
                return False
            self.last_heartbeat_ms = now_ms
            if self.armed_since_ms is None:
                self.armed_since_ms = now_ms
            return True
        delta = now_ms - self.last_heartbeat_ms
        if delta < 0:
            self._trip(REASON_INVALID_TIMESTAMP)
            return False
        if self.min_window_ms <= delta <= self.max_window_ms:
            self.last_heartbeat_ms = now_ms
            return True
        if delta < self.min_window_ms:
            self._trip(REASON_EARLY_KICK)
        else:
            self._trip(REASON_LATE_KICK)
        return False

    def check_timeout(self, now_ms: int) -> bool:
        if self._tripped:
            return True
        if not _is_valid_timestamp(now_ms):
            self._trip(REASON_INVALID_TIMESTAMP)
            return True
        ref = (
            self.last_heartbeat_ms
            if self.last_heartbeat_ms is not None
            else self.armed_since_ms
        )
        if ref is None:
            return False
        dt_ms = now_ms - ref
        if dt_ms < 0:
            self._trip(REASON_INVALID_TIMESTAMP)
            return True
        if dt_ms > self.max_window_ms:
            self._trip(REASON_TIMEOUT)
            return True
        return False

    def reset_safe_state(
        self,
        token: str,
        now_ms: int,
        *,
        control_bus_voltage_v: float | None = None,
        bus_backpressure_active: bool | None = None,
    ) -> bool:
        if token != RESET_ACK_TOKEN:
            return False
        if not _is_valid_timestamp(now_ms):
            return False
        if control_bus_voltage_v is not None:
            if (
                isinstance(control_bus_voltage_v, bool)
                or not isinstance(control_bus_voltage_v, (int, float))
                or not math.isfinite(control_bus_voltage_v)
                or control_bus_voltage_v < MIN_RESET_BUS_VOLTAGE_V
            ):
                return False
        if bus_backpressure_active is not None:
            if not isinstance(bus_backpressure_active, bool) or bus_backpressure_active:
                return False
        self._tripped = False
        self._trip_reason = None
        self._last_kick_s = self._resolve_now_s(None)
        self._has_explicit_s = False
        self.last_heartbeat_ms = None
        self.armed_since_ms = now_ms
        return True
