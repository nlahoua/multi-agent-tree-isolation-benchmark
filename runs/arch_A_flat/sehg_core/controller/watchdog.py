"""Windowed hardware watchdog and latched SAFE_STATE machine for SEHG-Core."""

from __future__ import annotations


class HardwareWatchdog:
    """Enforces a strict [20, 50] ms heartbeat window with latched SAFE_STATE.

    - First heartbeat after initialization or successful reset anchors the timer.
    - Subsequent kicks with delta < 20 ms (early-kick runaway fault) or
      delta > 50 ms (timeout fault) permanently latch SAFE_STATE.
    - Recovery requires an explicit hardware reset token plus healthy control
      bus voltage (>= 18.0 V) and no active bus backpressure.
    """

    MIN_WINDOW_MS: int = 20
    MAX_WINDOW_MS: int = 50
    HW_RESET_ACK_TOKEN: str = "SEHG-HW-RESET-ACK"
    MIN_RESET_VOLTAGE_V: float = 18.0

    def __init__(self) -> None:
        self._tripped: bool = False
        self._last_heartbeat_ms: int | None = None
        self._reset_baseline_ms: int | None = None
        self._trip_reason: str | None = None

    @property
    def is_tripped(self) -> bool:
        """True when SAFE_STATE is latched."""
        return self._tripped

    @property
    def last_heartbeat_ms(self) -> int | None:
        """Timestamp of the last accepted heartbeat, or None before first kick."""
        return self._last_heartbeat_ms

    @property
    def trip_reason(self) -> str | None:
        """Last watchdog trip error code, if any."""
        return self._trip_reason

    def kick(self, now_ms: int) -> bool:
        """Feed the watchdog at now_ms.

        Returns True iff accepted inside the valid window while not latched.
        Returns False if already latched or if this kick tripped SAFE_STATE.
        """
        if self._tripped:
            return False

        if self._last_heartbeat_ms is None:
            self._last_heartbeat_ms = now_ms
            self._reset_baseline_ms = None
            return True

        delta_ms = now_ms - self._last_heartbeat_ms
        if delta_ms < self.MIN_WINDOW_MS:
            self._tripped = True
            self._trip_reason = "WATCHDOG_EARLY_KICK"
            return False

        if delta_ms > self.MAX_WINDOW_MS:
            self._tripped = True
            self._trip_reason = "WATCHDOG_TIMEOUT"
            return False

        self._last_heartbeat_ms = now_ms
        return True

    def check_timeout(self, now_ms: int) -> bool:
        """Evaluate watchdog timeout without feeding a heartbeat.

        Returns True if still healthy, False if already latched or newly tripped.
        """
        if self._tripped:
            return False

        anchor = (
            self._last_heartbeat_ms
            if self._last_heartbeat_ms is not None
            else self._reset_baseline_ms
        )
        if anchor is not None and (now_ms - anchor) > self.MAX_WINDOW_MS:
            self._tripped = True
            self._trip_reason = "WATCHDOG_TIMEOUT"
            return False

        return True

    def attempt_reset(
        self,
        reset_token: str,
        now_ms: int,
        control_bus_voltage_v: float,
        bus_backpressure_active: bool,
    ) -> tuple[bool, str | None]:
        """Attempt to clear a latched SAFE_STATE.

        Succeeds iff reset_token == "SEHG-HW-RESET-ACK",
        control_bus_voltage_v >= 18.0 V, and not bus_backpressure_active.
        """
        if reset_token != self.HW_RESET_ACK_TOKEN:
            return False, "INVALID_RESET_TOKEN"

        if control_bus_voltage_v < self.MIN_RESET_VOLTAGE_V:
            return False, "CONTROL_BUS_UNDERVOLTAGE"

        if bus_backpressure_active:
            return False, "BUS_BACKPRESSURE_ACTIVE"

        self._tripped = False
        self._trip_reason = None
        self._last_heartbeat_ms = None
        self._reset_baseline_ms = now_ms
        return True, None
