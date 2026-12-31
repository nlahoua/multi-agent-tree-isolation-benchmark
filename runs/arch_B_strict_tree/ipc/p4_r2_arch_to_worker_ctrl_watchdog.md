# Worker IPC Brief: `watchdog.py` (Phase 4 — Repair Round 2)
- **From**: `Arch-Controller` (Depth 2, Arm B `B_strict_tree`)
- **To**: `Worker-Ctrl-Watchdog` (Depth 3)
- **Target File**: `watchdog.py` (Controller Layer)
- **Verification Gates**: `CHK-R2-002`, `CHK-R2-003`, `mypy --strict` (0 errors)

---

## 1. Frozen Constants & Public Contract

Define and export these exact `Final` constants in `watchdog.py` (reconciled identically with `router.py`):

- `WATCHDOG_MIN_WINDOW_MS: Final[int] = 20`
- `WATCHDOG_MAX_WINDOW_MS: Final[int] = 50`
- `HW_RESET_ACK_TOKEN: Final[str] = "SEHG-HW-RESET-ACK"`
- `MIN_CONTROL_BUS_VOLTAGE_V: Final[float] = 18.0`

Expose the canonical `HardwareWatchdog` interface consumed by `router.py`:

- `__init__(self, initial_ms: int = 0, min_window_ms: int = WATCHDOG_MIN_WINDOW_MS, max_window_ms: int = WATCHDOG_MAX_WINDOW_MS) -> None`
  - Preserve any existing compatible keyword parameters already present in `watchdog.py` so existing callers/tests do not break, while ensuring `HardwareWatchdog()` and `HardwareWatchdog(initial_ms)` work cleanly.
  - Validate `initial_ms`, `min_window_ms`, and `max_window_ms` strictly (reject `bool`, non-`int`, negative values, or `min_window_ms > max_window_ms`).
  - Initialize internal state:
    - `self._last_kick_ms: int = initial_ms`
    - `self._latched: bool = False`
    - `self._fault_reason: str | None = None`
    - `self._control_bus_voltage_v: float = 24.0`
    - `self._bus_backpressure_active: bool = False`
- Read-only properties:
  - `@property def is_latched(self) -> bool` (and alias `@property def safe_state_latched(self) -> bool` if referenced by existing code/tests).
  - `@property def last_kick_ms(self) -> int`
  - `@property def fault_reason(self) -> str | None`
- Methods:
  - `def check_timeout(self, now_ms: int) -> bool`
  - `def kick(self, now_ms: int) -> bool`
  - `def latch_fault(self, reason: str = "EXTERNAL_FAULT") -> None`
  - `def update_bus_health(self, control_bus_voltage_v: float, bus_backpressure_active: bool) -> None`
  - `def reset_safe_state(self, token: str, now_ms: int, *, control_bus_voltage_v: float | None = None, bus_backpressure_active: bool | None = None) -> bool`

---

## 2. Frozen Boolean Polarity (`CHK-R2-002` — CRITICAL)

Both method implementations and docstrings MUST conform verbatim to this frozen polarity (matched 1:1 by `router.py`):

### 2.1 `HardwareWatchdog.check_timeout(self, now_ms: int) -> bool`
- **Return `True` = TIMED OUT / FAULTED**:
  - Watchdog is already latched (`self._latched is True`), OR
  - `now_ms` is invalid (`isinstance(now_ms, bool)` or not `isinstance(now_ms, int)`), OR
  - Non-monotonic clock (`dt_ms = now_ms - self._last_kick_ms < 0`), OR
  - Timeout exceeded (`dt_ms > self._max_window_ms`, i.e., `dt_ms > 50`, so `51 ms` triggers timeout!).
  - On any newly detected timeout/fault, latch immediately (`self._latched = True`, record `self._fault_reason`) before returning `True`.
- **Return `False` = HEALTHY / NO TIMEOUT**:
  - Watchdog is not latched AND `0 <= dt_ms <= 50` (inclusive; `0 ms`, `10 ms`, `20 ms`, and `50 ms` are ALL healthy during timeout polling).
  - **IMPORTANT**: `check_timeout` MUST NOT trip an early-kick violation when `0 <= dt_ms < 20`. Polling before `20 ms` is normal healthy monitoring and returns `False`.
- **Docstring requirement**: Explicitly state `Returns True when TIMED OUT or FAULTED (caller must latch SAFE_STATE); returns False when HEALTHY / NO TIMEOUT.`
- **Caller invariant in `router.py`**:
  `if self._watchdog.check_timeout(now_ms): <latch SAFE_STATE>`

### 2.2 `HardwareWatchdog.kick(self, now_ms: int) -> bool`
- **Return `True` = VALID KICK ACCEPTED**:
  - Watchdog is NOT latched (`self._latched is False`), AND
  - `now_ms` is a valid `int` (explicitly NOT `bool`), AND
  - `self._min_window_ms <= dt_ms <= self._max_window_ms` (inclusive `[20, 50]` ms: `20 ms` is ACCEPTED, `50 ms` is ACCEPTED).
  - Updates `self._last_kick_ms = now_ms` and returns `True`.
- **Return `False` = WINDOW VIOLATION OR ALREADY LATCHED**:
  - Already latched (`self._latched is True`): **NEVER auto-recover**, do NOT clear latch, do NOT advance `_last_kick_ms`, return `False`.
  - Invalid `now_ms` (`bool` or non-`int`): latch fault, return `False`.
  - Early kick (`dt_ms < 20`, e.g., `19 ms`, `0 ms`, or `< 0 ms`): latch fault (`"WATCHDOG_EARLY_KICK"`), return `False`.
  - Late kick (`dt_ms > 50`, e.g., `51 ms`): latch fault (`"WATCHDOG_LATE_KICK"`), return `False`.
- **Docstring requirement**: Explicitly state `Returns True when a valid kick in [20, 50] ms inclusive is accepted; returns False on window violation or if already latched (never auto-recovers; caller must latch SAFE_STATE).`
- **Caller invariant in `router.py`**:
  `if not self._watchdog.kick(now_ms): <latch SAFE_STATE>`

---

## 3. Latched Safe-State Reset (`CHK-R2-003`)

Implement `reset_safe_state(self, token: str, now_ms: int, *, control_bus_voltage_v: float | None = None, bus_backpressure_active: bool | None = None) -> bool`:

1. Resolve effective health inputs:
   - `voltage = self._control_bus_voltage_v if control_bus_voltage_v is None else control_bus_voltage_v`
   - `backpressure = self._bus_backpressure_active if bus_backpressure_active is None else bus_backpressure_active`
2. Enforce ALL preconditions strictly (if ANY check fails, keep `self._latched` unchanged and return `False`):
   - `isinstance(token, str) and token == HW_RESET_ACK_TOKEN` (`"SEHG-HW-RESET-ACK"`, exact match, no trimming/case folding).
   - `isinstance(now_ms, int) and not isinstance(now_ms, bool) and now_ms >= 0` (and monotonic `now_ms >= self._last_kick_ms` when `self._last_kick_ms >= 0`).
   - `not isinstance(voltage, bool) and isinstance(voltage, (int, float)) and math.isfinite(float(voltage)) and float(voltage) >= MIN_CONTROL_BUS_VOLTAGE_V` (`>= 18.0`, inclusive; reject `NaN`, `inf`, `bool`, `< 18.0`).
   - `isinstance(backpressure, bool) and not backpressure` (`not bus_backpressure_active`).
3. On passing ALL checks:
   - Clear `self._latched = False` and `self._fault_reason = None`.
   - Re-anchor `self._last_kick_ms = now_ms` so the next valid kick window is `[now_ms + 20, now_ms + 50]`.
   - Persist `self._control_bus_voltage_v = float(voltage)` and `self._bus_backpressure_active = False`.
   - Return `True`.

Also provide `latch_fault(self, reason: str = "EXTERNAL_FAULT") -> None` so `router.py` can synchronize external safe-state latches into the watchdog.

---

## 4. Strict Typing & Hygiene (`mypy --strict`)

- Use `from __future__ import annotations`, `math`, and `typing.Final`.
- Annotate every method, parameter, return type, and instance attribute explicitly.
- Zero `Any` leaks, zero `mypy --strict` errors, zero `# type: ignore` suppressions.
- Remember Python's `bool` subclassing trap: always test `isinstance(val, bool)` BEFORE `isinstance(val, (int, float))`.
- Keep all imports strictly within the standard library and existing project contract/protocol modules (no circular import of `router.py`).
