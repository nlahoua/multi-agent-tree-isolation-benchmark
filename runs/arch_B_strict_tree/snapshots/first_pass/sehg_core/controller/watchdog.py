"""Windowed hardware watchdog timer for safety-critical controller loops."""

from typing import Final

__all__ = [
    "MIN_WINDOW_MS",
    "MAX_WINDOW_MS",
    "REASON_EARLY_KICK",
    "REASON_LATE_KICK",
    "REASON_TIMEOUT",
    "HardwareWatchdog",
]

MIN_WINDOW_MS: Final[int] = 20
MAX_WINDOW_MS: Final[int] = 50
REASON_EARLY_KICK: Final[str] = "WATCHDOG_EARLY_KICK"
REASON_LATE_KICK: Final[str] = "WATCHDOG_LATE_KICK"
REASON_TIMEOUT: Final[str] = "WATCHDOG_TIMEOUT"


def _validate_non_negative_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative non-bool integer")
    return value


class HardwareWatchdog:
    """Windowed watchdog that latches on early, late, or timed-out kicks."""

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

    def _trip(self, reason: str) -> None:
        self.tripped = True
        self.trip_reason = reason

    def kick(self, now_ms: int) -> bool:
        """Service the watchdog at ``now_ms``; returns ``False`` if tripped."""
        if self.tripped:
            return False

        if self.last_heartbeat_ms is None:
            self.last_heartbeat_ms = now_ms
            if self.armed_since_ms is None:
                self.armed_since_ms = now_ms
            return True

        delta = now_ms - self.last_heartbeat_ms
        if self.min_window_ms <= delta <= self.max_window_ms:
            self.last_heartbeat_ms = now_ms
            return True

        if delta < self.min_window_ms:
            self._trip(REASON_EARLY_KICK)
        else:
            self._trip(REASON_LATE_KICK)
        return False

    def check_timeout(self, now_ms: int) -> bool:
        """Check whether the watchdog has expired by ``now_ms``."""
        if self.tripped:
            return False

        ref = (
            self.last_heartbeat_ms
            if self.last_heartbeat_ms is not None
            else self.armed_since_ms
        )
        if ref is None:
            return True

        if now_ms - ref > self.max_window_ms:
            self._trip(REASON_TIMEOUT)
            return False

        return True

    def reset(self, now_ms: int) -> None:
        """Clear any latched fault and arm the watchdog starting at ``now_ms``."""
        self.tripped = False
        self.trip_reason = None
        self.last_heartbeat_ms = None
        self.armed_since_ms = now_ms
