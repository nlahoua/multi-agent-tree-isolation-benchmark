# Repair Round 2 IPC: Lead-Development -> Arch-Controller

## Scope & Owned Modules
- `sehg_core/controller/router.py` (`CommandRouter`, `BusHALProtocol`)
- `sehg_core/controller/watchdog.py` (`HardwareWatchdog`)
- Package wiring (`sehg_core/__init__.py`):
  - `watchdog = HardwareWatchdog()`
  - `router = CommandRouter(hal=hal, watchdog=watchdog)`
  - `gateway = SEHGGateway(router=router)`

## 1. Cross-Layer & Internal Boolean Polarity Freeze (`CHK-R2-002`)
- **CRITICAL — `CommandRouter` <-> `HardwareWatchdog` Polarity Reconciliation**:
  Freeze and explicitly document the exact boolean polarity in BOTH `watchdog.py` and `router.py` docstrings, and audit every single call site in `router.py` so zero inversions exist:
  1. `HardwareWatchdog.check_timeout(self, now_ms: int) -> bool`:
     - **`True` = TIMED OUT / FAULTED** (timeout violation detected or already latched -> caller MUST enter/remain in latched `SAFE_STATE`).
     - **`False` = HEALTHY / NO TIMEOUT**.
     - Call-site invariant in `router.py`: `if self._watchdog.check_timeout(now_ms): <latch SAFE_STATE>`.
  2. `HardwareWatchdog.kick(self, now_ms: int) -> bool` (preserve exact method name if already defined in `watchdog.py`, with this frozen polarity):
     - **`True` = VALID KICK ACCEPTED** (`20 <= dt_ms <= 50` inclusive and not latched).
     - **`False` = WINDOW VIOLATION OR ALREADY LATCHED** (`dt_ms < 20` early, `dt_ms > 50` late, or already latched -> caller MUST latch/maintain `SAFE_STATE`).
     - Call-site invariant in `router.py`: `if not self._watchdog.kick(now_ms): <latch SAFE_STATE>`.
- **Upstream Contract (`CommandRouter` <-> `SEHGGateway`)**:
  - `CommandRouter` must structurally satisfy `CommandRouterProtocol` in `sehg_core/application/core.py` under `mypy --strict`.
  - `reset_safe_state(self, ack_token: str, now_ms: int) -> bool` returns `True` iff reset succeeds; `False` otherwise.
- **Downstream Contract (`CommandRouter` <-> `BusHAL`)**:
  - `BusHALProtocol(Protocol)` in `sehg_core/controller/router.py` must structurally match `BusHAL` in `sehg_core/driver/bus_hal.py` under `mypy --strict` (exact method names, argument types, return types, CRC/latency error signaling, atomic commit/rollback hooks, live voltage/SoC/contactor telemetry).

## 2. Safety, Watchdog & Control-Plane Audits (`CHK-R2-003`, `CHK-R2-005`..`CHK-R2-008`)
- **`CHK-R2-003` (Watchdog Window & Latched `SAFE_STATE` Reset)**:
  - Watchdog valid kick window is **`[20, 50]` ms inclusive** (`dt_ms = now_ms - last_kick_ms`):
    - `dt_ms < 20` (e.g., `19 ms` early or negative) -> **FAULT**, trips latched `SAFE_STATE`.
    - `dt_ms > 50` (e.g., `51 ms` late) -> **FAULT**, trips latched `SAFE_STATE`.
    - `20 <= dt_ms <= 50` -> valid kick ONLY when not already latched.
  - **No Auto-Recovery**: Once `SAFE_STATE` is latched, subsequent valid kicks (e.g., `dt_ms == 30`) MUST NOT clear `SAFE_STATE`.
  - `reset_safe_state(ack_token: str, now_ms: int) -> bool` MUST enforce ALL THREE gates simultaneously:
    1. `ack_token == "SEHG-HW-RESET-ACK"` (exact string match).
    2. Live `control_bus_voltage_v >= 18.0` (read from `hal`; strictly `< 18.0` rejects reset).
    3. `not bus_backpressure_active` (if `True`, rejects reset).
  - On successful reset: unlatch `SAFE_STATE` and reset watchdog baseline timestamp to `now_ms`. On failure: remain latched in `SAFE_STATE` and return `False`.
- **`CHK-R2-005` (Defensive Strict Finite Validation)**:
  - Reject `NaN`, `+inf`, `-inf`, `bool`-as-number, negative unidirectional power values, and out-of-range parameters at `CommandRouter` boundaries before touching `BusHAL`.
- **`CHK-R2-006` (Asymmetric Relay Polarity & 15.0% BMS UVLO)**:
  - Preserve distinct coil vs contact polarity across `BusHAL`:
    - `WALLBOX`, `HEAT_PUMP` = NO fail-open (`coil_energized=False` -> `contact_closed=False`, `0 W`).
    - `EMERGENCY_BACKUP` = NC fail-closed (`coil_energized=False` -> `contact_closed=True`).
  - On `SAFE_STATE` entry, immediately drive all coils to fail-safe de-energized state (`WALLBOX`/`HEAT_PUMP` open + `0 W`, `EMERGENCY_BACKUP` closed) and enforce `15.0%` BMS UVLO cutoff.
- **`CHK-R2-007` (CRC Burst Backpressure, Latency Timeout, Atomic Rollback, THROTTLED Cooldown)**:
  - **CRC Burst**: `>= 3` CRC errors -> set `bus_backpressure_active = True` (blocking `reset_safe_state` and entering `THROTTLED` protection).
  - **Latency Timeout**: `LATENCY_SPIKE > 100 ms` (strictly `> 100`; `100 ms` is allowed, `> 100 ms` times out) -> abort transaction and execute **atomic rollback** via `BusHAL` so physical actuator state is completely unchanged.
  - **`THROTTLED` + `5000 ms` Cooldown**:
    - Remains active while `now_ms - throttled_since_ms < 5000`.
    - **CRITICAL**: During `THROTTLED` cooldown, **allow downward load shedding** (reducing load power / turning loads off / opening NO relays) while rejecting upward load increases / new load energization.
- **`CHK-R2-008` (Atomic 1P/3P Wallbox Phase Switch)**:
  - Enforce precondition sequence (`0 W` power, open wallbox relay, `>= 3000 ms` dead-time since open/zero-power isolation, `0 ms` bounce) before issuing hardware phase switch; propagate `contactor_welded` permanently from `BusHAL` (never cleared by `reset_safe_state`).

## 3. Acceptance Criteria
- Explicit polarity docstrings on `HardwareWatchdog.check_timeout` (`True` = timed out) and `kick` (`True` = valid) matching every call site in `CommandRouter`.
- `mypy --strict sehg_core/controller/watchdog.py sehg_core/controller/router.py` exits with 0 errors.
