# Phase 4 — Repair Round 3 (FINAL) Patch Spec: Arch-Controller -> Worker-Ctrl-Watchdog

## Target File
- `sehg_core/controller/watchdog.py` ONLY.

## Global Typing & Isolation Rules
- Must pass `mypy --strict` with **0 errors**.
- **FORBIDDEN**: `# type: ignore`, `Any`, unparameterized generics (`dict`, `list`, `tuple`, `Callable`).
- Use `from __future__ import annotations` and `from collections.abc import Callable`.
- Do **NOT** import from `sehg_core.controller.router` (prevent circular imports).

## Exact Changes Required in `sehg_core/controller/watchdog.py`

### 1. Zero-Argument Constructor Compatibility
`HardwareWatchdog()` MUST work with **0 arguments**. Preserve any existing optional parameters by giving every `__init__` parameter a default value:
```python
class HardwareWatchdog:
    def __init__(
        self,
        timeout_s: float = 5.0,
        clock: Callable[[], float] | None = None,
        on_trip: Callable[[str], None] | None = None,
        # Preserve any existing optional kwargs with defaults here
    ) -> None:
```
- Validate `timeout_s > 0.0` (raise `ValueError("timeout_s must be positive")` if `timeout_s <= 0.0`).
- Default `clock` to `time.monotonic` when `clock is None`.
- Initialize strictly typed private state:
  - `self._timeout_s: float = float(timeout_s)`
  - `self._clock: Callable[[], float] = clock if clock is not None else time.monotonic`
  - `self._on_trip: Callable[[str], None] | None = on_trip`
  - `self._last_kick_s: float = self._clock()`
  - `self._tripped: bool = False`
  - `self._last_trip_reason: str = ""`
  - If existing code supports simulated time offset (e.g., `advance(dt_s)` / `step(dt_s)`), keep `self._time_offset_s: float = 0.0` and compute `def _now(self) -> float: return self._clock() + self._time_offset_s`.

### 2. Implement ALL 7 Canonical `WatchdogContract` Members Verbatim
`HardwareWatchdog` MUST structurally satisfy `WatchdogProtocol` under `mypy --strict`. Every canonical member MUST have the exact return type shown below (critical: `mypy --strict` rejects `-> bool` for a protocol method declared `-> None`!) and MUST be callable with **0 arguments**:

1. **`@property def timeout_s(self) -> float:`**
   - Returns `self._timeout_s`.

2. **`@property def tripped(self) -> bool:`**
   - Must be a `@property` (NOT a method `tripped()`).
   - Check expiry first: if not `self._tripped` and `(self._now() - self._last_kick_s) >= self._timeout_s`, latch `self._tripped = True`, record reason `"watchdog timeout expired"`, and invoke `self._on_trip` once if set.
   - Return `self._tripped`.

3. **`def kick(self, now_s: float | None = None) -> None:`**
   - Return type MUST be `-> None` (NOT `bool`!). Any extra parameter (`now_s`) MUST be optional with default `None` so `wd.kick()` works with 0 args.
   - Behavior:
     - Determine `current = self._now() if now_s is None else float(now_s)`.
     - If `self._tripped` is already `True`, do NOT clear the tripped latch (a latched watchdog requires explicit `reset()`).
     - Otherwise, check if `(current - self._last_kick_s) >= self._timeout_s`; if expired, latch `self._tripped = True` (and fire `_on_trip` once); if not expired, refresh `self._last_kick_s = current`.

4. **`def is_expired(self, now_s: float | None = None) -> bool:`**
   - Callable with 0 args (`wd.is_expired()`).
   - Determine `current = self._now() if now_s is None else float(now_s)`.
   - Compute `expired = (current - self._last_kick_s) >= self._timeout_s`.
   - If `expired` and not `self._tripped`: latch `self._tripped = True`, set `self._last_trip_reason = "watchdog timeout expired"`, invoke `self._on_trip` once if set.
   - Return `expired or self._tripped`.

5. **`def reset(self, now_s: float | None = None) -> None:`**
   - Return type MUST be `-> None`. Any extra parameter (`now_s`) MUST be optional with default `None` so `wd.reset()` works with 0 args.
   - Clears `self._tripped = False`, clears `self._last_trip_reason = ""`, and resets `self._last_kick_s = self._now() if now_s is None else float(now_s)`.

6. **`def trigger_safe_state(self, reason: str = "") -> None:`**
   - Return type MUST be `-> None`. Any extra parameter (`reason`) MUST be optional with default `""` so `wd.trigger_safe_state()` works with 0 args.
   - If not already `self._tripped`: set `self._tripped = True`, set `self._last_trip_reason = reason or "safe state triggered"`, invoke `self._on_trip(self._last_trip_reason)` if configured.
   - If already `self._tripped` and `reason` is non-empty and `self._last_trip_reason` is empty, store `reason`.

7. **`def remaining_seconds(self, now_s: float | None = None) -> float:`**
   - Callable with 0 args (`wd.remaining_seconds()`).
   - If `self._tripped`: return `0.0`.
   - Determine `current = self._now() if now_s is None else float(now_s)`.
   - Compute `rem = self._timeout_s - (current - self._last_kick_s)`.
   - If `rem <= 0.0`: latch `self._tripped = True` (and fire `_on_trip` once if set) and return `0.0`.
   - Return `rem`.

### 3. Backwards Compatibility & Exports
- Preserve any existing helper methods or properties in `watchdog.py` (e.g., `advance`, `step`, `last_trip_reason`, `elapsed_seconds`, `status`, etc.) as compatible methods/aliases without altering the 7 canonical signatures above.
- If an existing method previously conflicted with `kick`/`reset`/`tripped`/`trigger_safe_state` (for example returning `bool` or requiring a positional argument), fix the canonical method to match Section 2 verbatim and, if needed for internal helpers, keep a distinctly named helper (e.g., `try_kick`).
- Ensure `__all__` explicitly lists `"HardwareWatchdog"` plus any other existing public symbols in `watchdog.py`.
