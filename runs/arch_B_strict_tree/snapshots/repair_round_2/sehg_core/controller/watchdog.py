"""Windowed hardware watchdog timer for safety-critical controller loops."""
from __future__ import annotations

import math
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
    tripped: bool
    last_heartbeat_ms: int | None
    armed_since_ms: int | None
    trip_reason: str | None

    def __init__(
        self,
        min_window_ms: int = MIN_WINDOW_MS,
        max_window_ms: int = MAX_WINDOW_MS,
    ) -> None:
        _validate_non_negative_int(min_window_ms, "min_window_ms")
        _validate_non_negative_int(max_window_ms, "max_window_ms")
        if min_window_ms > max_window_ms:
            raise ValueError("min_window_ms must be <= max_window_ms")
        self.min_window_ms = min_window_ms
        self.max_window_ms = max_window_ms
        self.tripped = False
        self.last_heartbeat_ms = None
        self.armed_since_ms = None
        self.trip_reason = None

    @property
    def is_latched(self) -> bool:
        """Return True if a watchdog fault is currently latched."""
        return self.tripped

    @property
    def last_kick_ms(self) -> int | None:
        """Return the timestamp of the most recent accepted kick, if any."""
        return self.last_heartbeat_ms

    @property
    def fault_reason(self) -> str | None:
        """Return the latched fault reason, if any."""
        return self.trip_reason

    def _trip(self, reason: str) -> None:
        self.tripped = True
        self.trip_reason = reason

    def latch_fault(self, reason: str) -> None:
        """Externally latch the watchdog into fault state with a reason."""
        if not self.tripped:
            resolved = reason if isinstance(reason, str) and reason else "EXTERNAL_FAULT"
            self._trip(resolved)

    def kick(self, now_ms: int) -> bool:
        """Service the watchdog.

        Returns True iff the kick is accepted (first kick anchors cleanly;
        subsequent kicks require min_window_ms <= dt_ms <= max_window_ms).
        Returns False on window violation, invalid timestamp, or if already latched.
        """
        if self.tripped:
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
        """Poll watchdog health.

        Returns True when TIMED OUT / FAULTED (and latches fault on timeout or
        invalid/non-monotonic timestamp), and False when HEALTHY / NO TIMEOUT.
        """
        if self.tripped:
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

    def reset(self, now_ms: int) -> None:
        """Clear latched state and re-arm the watchdog at now_ms."""
        _validate_non_negative_int(now_ms, "now_ms")
        self.tripped = False
        self.trip_reason = None
        self.last_heartbeat_ms = None
        self.armed_since_ms = now_ms

    def reset_safe_state(
        self,
        token: str,
        now_ms: int,
        *,
        control_bus_voltage_v: float | None = None,
        bus_backpressure_active: bool | None = None,
    ) -> bool:
        """Reset latched safe state only when acknowledgment token and hardware interlocks pass."""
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
        self.tripped = False
        self.trip_reason = None
        self.last_heartbeat_ms = None
        self.armed_since_ms = now_ms
        return True
