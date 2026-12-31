# Worker Spec: `Worker-Ctrl-Watchdog` -> `sehg_core/controller/watchdog.py`

## Shared-Memory Contract Rule
Import ALL shared types, constants, enums, DTOs, and `WatchdogProtocol` verbatim from `shared_contracts.icd_types` (mounted read-only). Do NOT redefine any constant, enum, DTO, or Protocol. Match exact `WatchdogProtocol` method signatures and `WatchdogTickResult` field names from `shared_contracts/icd_types.py`. Zero imports from Application, Driver, or `router.py`.

## Deliverable
- Module: `sehg_core/controller/watchdog.py`
- Class: `WindowedWatchdog` implementing `WatchdogProtocol`.

## Constants & Symbols (from `shared_contracts.icd_types`)
- Types/DTOs: `TimestampMs`, `DurationMs`, `WatchdogTickResult`, `WatchdogProtocol`
- Constants: `WATCHDOG_MIN_MS` (`20`), `WATCHDOG_MAX_MS` (`50`), `HW_RESET_TOKEN` (`"SEHG-HW-RESET-ACK"`)
- Error codes: `ErrorCode.WATCHDOG_TOO_FAST`, `ErrorCode.WATCHDOG_TIMEOUT`, `ErrorCode.SAFE_STATE_ACTIVE`, `ErrorCode.INVALID_RESET_TOKEN`

## Constructor & State
- `__init__(self, min_ms: DurationMs = WATCHDOG_MIN_MS, max_ms: DurationMs = WATCHDOG_MAX_MS) -> None`
  - Validate `0 <= min_ms <= max_ms` (raise `ValueError` otherwise).
  - `_min_ms`, `_max_ms`
  - `_last_heartbeat_ms: Optional[TimestampMs] = None`
  - `_tripped: bool = False`
  - `_safe_state_latched: bool = False`
  - `_trip_reason: Optional[ErrorCode] = None`
- Properties (per `WatchdogProtocol`):
  - `is_tripped -> bool`
  - `is_safe_state_latched -> bool`
  - `last_heartbeat_ms -> Optional[TimestampMs]`

## Behavioral Specification
1. **Latched-Fault Invariant (No Auto-Recovery)**
   - Once `_tripped` or `_safe_state_latched` is `True`, NEITHER `kick(now_ms)` NOR `check_timeout(now_ms)` may clear the latch or advance `_last_heartbeat_ms`.
   - Both must return a failure `WatchdogTickResult` indicating tripped/latched state with `ErrorCode.SAFE_STATE_ACTIVE` (verify exact `WatchdogTickResult` field names in `shared_contracts/icd_types.py`).

2. **`kick(now_ms: TimestampMs) -> WatchdogTickResult`**
   - If `_tripped` or `_safe_state_latched`: return latched failure (`ErrorCode.SAFE_STATE_ACTIVE`).
   - If `_last_heartbeat_ms is None`:
     - Anchor `_last_heartbeat_ms = now_ms`.
     - Return healthy `WatchdogTickResult` (delta `0` / `None` per DTO schema).
   - Compute `delta_ms = now_ms - _last_heartbeat_ms`:
     - If `delta_ms < self._min_ms` (covers `< 20` and negative delta):
       - Call `self.trip_safe_state(ErrorCode.WATCHDOG_TOO_FAST)`.
       - Return tripped `WatchdogTickResult` with `ErrorCode.WATCHDOG_TOO_FAST`.
     - If `delta_ms > self._max_ms` (covers `> 50`):
       - Call `self.trip_safe_state(ErrorCode.WATCHDOG_TIMEOUT)`.
       - Return tripped `WatchdogTickResult` with `ErrorCode.WATCHDOG_TIMEOUT`.
     - Inclusive valid window (`self._min_ms <= delta_ms <= self._max_ms`, i.e., `20 <= delta_ms <= 50`):
       - Update `_last_heartbeat_ms = now_ms`.
       - Return healthy `WatchdogTickResult`.

3. **`check_timeout(now_ms: TimestampMs) -> WatchdogTickResult`**
   - Read-only timeout poll; NEVER updates `_last_heartbeat_ms` after initial anchor and NEVER triggers `WATCHDOG_TOO_FAST`.
   - If `_tripped` or `_safe_state_latched`: return latched failure (`ErrorCode.SAFE_STATE_ACTIVE`).
   - If `_last_heartbeat_ms is None`:
     - Anchor `_last_heartbeat_ms = now_ms` (first kick/check anchors clock).
     - Return healthy `WatchdogTickResult`.
   - Compute `delta_ms = now_ms - _last_heartbeat_ms`:
     - If `delta_ms > self._max_ms`:
       - Call `self.trip_safe_state(ErrorCode.WATCHDOG_TIMEOUT)`.
       - Return tripped `WatchdogTickResult` with `ErrorCode.WATCHDOG_TIMEOUT`.
     - Otherwise (`delta_ms <= self._max_ms`):
       - Return healthy `WatchdogTickResult` without modifying `_last_heartbeat_ms`.

4. **`trip_safe_state(reason: ErrorCode) -> None`**
   - Set `_tripped = True`, `_safe_state_latched = True`, `_trip_reason = reason`.

5. **`reset(reset_token: str) -> ...` (match `WatchdogProtocol.reset` return type verbatim)**
   - Compare exact token equality: `isinstance(reset_token, str) and reset_token == HW_RESET_TOKEN`.
   - If valid:
     - Clear `_tripped = False`, `_safe_state_latched = False`, `_trip_reason = None`.
     - Set `_last_heartbeat_ms = None` so the next `kick`/`check_timeout` re-anchors cleanly.
     - Return success per `WatchdogProtocol.reset`.
   - If invalid:
     - Do NOT alter `_tripped`, `_safe_state_latched`, or `_last_heartbeat_ms`.
     - Return failure (or `INVALID_RESET_TOKEN` result) per `WatchdogProtocol.reset`.

## Edge Cases to Guarantee
- Boundary values `delta_ms == 20` and `delta_ms == 50` on `kick` MUST pass; `19` trips `WATCHDOG_TOO_FAST`, `51` trips `WATCHDOG_TIMEOUT`.
- `delta_ms == 50` on `check_timeout` passes; `51` trips `WATCHDOG_TIMEOUT`; `delta_ms == 5` on `check_timeout` passes without mutating `_last_heartbeat_ms`.
- Valid `kick` after trip stays tripped (`is_tripped == True`, `is_safe_state_latched == True`).
- Wrong `reset_token` (empty, whitespace, case mismatch, wrong string) leaves latch active.
- Immediately after successful `reset(HW_RESET_TOKEN)`, first `kick(t)` at any `t` re-anchors and succeeds.
