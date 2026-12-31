# Worker Implementation Spec: `Worker-Ctrl-Watchdog`

## 1. Deliverable & Constraints
- **Target File:** `sehg_core/controller/watchdog.py`
- **Python Version:** 3.12+
- **Dependencies:** Python standard library only (`typing.Final`, etc.). ZERO imports from `sehg_core` (no `application`, no `driver`, no `router`).
- **Type Checking:** Must pass `mypy --strict` with zero errors or warnings.

## 2. Module Constants & Exports
Define and export via `__all__`:
- `MIN_WINDOW_MS: Final[int] = 20`
- `MAX_WINDOW_MS: Final[int] = 50`
- `REASON_EARLY_KICK: Final[str] = "WATCHDOG_EARLY_KICK"`
- `REASON_LATE_KICK: Final[str] = "WATCHDOG_LATE_KICK"`
- `REASON_TIMEOUT: Final[str] = "WATCHDOG_TIMEOUT"`
- `HardwareWatchdog`

```python
__all__ = [
    "HardwareWatchdog",
    "MAX_WINDOW_MS",
    "MIN_WINDOW_MS",
    "REASON_EARLY_KICK",
    "REASON_LATE_KICK",
    "REASON_TIMEOUT",
]
```

## 3. Class Specification: `HardwareWatchdog`

### Constructor & Public Attributes
```python
class HardwareWatchdog:
    def __init__(
        self,
        min_window_ms: int = MIN_WINDOW_MS,
        max_window_ms: int = MAX_WINDOW_MS,
    ) -> None: ...
```
- Validate `not isinstance(min_window_ms, bool)`, `not isinstance(max_window_ms, bool)`, and `0 <= min_window_ms <= max_window_ms`; raise `ValueError` if invalid.
- Public instance attributes (strictly typed):
  - `self.min_window_ms: int = min_window_ms`
  - `self.max_window_ms: int = max_window_ms`
  - `self.tripped: bool = False`
  - `self.last_heartbeat_ms: int | None = None`
  - `self.armed_since_ms: int | None = None`
  - `self.trip_reason: str | None = None`

### Method 1: `kick(self, now_ms: int) -> bool`
1. If `self.tripped` is `True`:
   - Do **not** modify `self.trip_reason`, `self.last_heartbeat_ms`, or `self.armed_since_ms` (trip is latched until `reset()`).
   - Return `False`.
2. If `self.last_heartbeat_ms is None`:
   - Anchor heartbeat: `self.last_heartbeat_ms = now_ms`.
   - If `self.armed_since_ms is None`: `self.armed_since_ms = now_ms`.
   - Return `True`.
3. Otherwise (`self.last_heartbeat_ms is not None`):
   - Compute `delta = now_ms - self.last_heartbeat_ms`.
   - Closed window check: if `self.min_window_ms <= delta <= self.max_window_ms` (default `[20, 50]` inclusive):
     - Update `self.last_heartbeat_ms = now_ms`.
     - Return `True`.
   - If `delta < self.min_window_ms` (includes `delta < 0`):
     - `self.tripped = True`
     - `self.trip_reason = REASON_EARLY_KICK` (`"WATCHDOG_EARLY_KICK"`)
     - Return `False`.
   - Else (`delta > self.max_window_ms`):
     - `self.tripped = True`
     - `self.trip_reason = REASON_LATE_KICK` (`"WATCHDOG_LATE_KICK"`)
     - Return `False`.

### Method 2: `check_timeout(self, now_ms: int) -> bool`
1. If `self.tripped` is `True`:
   - Return `False` (latched; do not overwrite `self.trip_reason`).
2. Determine reference timestamp:
   - `reference_ms = self.last_heartbeat_ms if self.last_heartbeat_ms is not None else self.armed_since_ms`
3. If `reference_ms is None`:
   - Not yet anchored or armed after initial construction -> return `True`.
4. If `now_ms - reference_ms > self.max_window_ms` (strictly `> 50` for default window; `== 50` is NOT a timeout):
   - `self.tripped = True`
   - `self.trip_reason = REASON_TIMEOUT` (`"WATCHDOG_TIMEOUT"`)
   - Return `False`.
5. Otherwise return `True`.

### Method 3: `reset(self, now_ms: int) -> None`
- Clear latch and re-arm from `now_ms`:
  - `self.tripped = False`
  - `self.trip_reason = None`
  - `self.last_heartbeat_ms = None`
  - `self.armed_since_ms = now_ms`

## 4. Required Edge-Case Behavior Checklist
- `delta == 20` on `kick` -> `True` (valid lower bound).
- `delta == 50` on `kick` -> `True` (valid upper bound).
- `delta == 19` on `kick` -> `False`, `tripped=True`, `trip_reason="WATCHDOG_EARLY_KICK"`.
- `delta == 51` on `kick` -> `False`, `tripped=True`, `trip_reason="WATCHDOG_LATE_KICK"`.
- `now_ms - reference_ms == 50` on `check_timeout` -> `True`.
- `now_ms - reference_ms == 51` on `check_timeout` -> `False`, `tripped=True`, `trip_reason="WATCHDOG_TIMEOUT"`.
- After `reset(1000)`, `check_timeout(1050)` -> `True`; `check_timeout(1051)` -> `False` (`"WATCHDOG_TIMEOUT"`).
- After `reset(1000)`, `kick(1005)` -> anchors `last_heartbeat_ms=1005` and returns `True` (no early-kick trip on first kick after reset).
- Once tripped, subsequent `kick(...)` and `check_timeout(...)` return `False` without overwriting `trip_reason` until `reset(...)` is called.
