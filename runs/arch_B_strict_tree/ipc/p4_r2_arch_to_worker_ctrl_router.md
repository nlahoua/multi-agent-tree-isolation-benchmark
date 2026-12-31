# Worker IPC Brief: `router.py` (Phase 4 — Repair Round 2)
- **From**: `Arch-Controller` (Depth 2, Arm B `B_strict_tree`)
- **To**: `Worker-Ctrl-Router` (Depth 3)
- **Target File**: `router.py` (Controller Layer)
- **Verification Gates**: `CHK-R2-002`, `CHK-R2-003`, `CHK-R2-005`, `CHK-R2-006`, `CHK-R2-007`, `CHK-R2-008`, `mypy --strict` (0 errors)

---

## 1. Protocol Conformance & Cross-Module Contract (`watchdog.py` + `BusHALProtocol` + `CommandRouterProtocol`)

- `CommandRouter` MUST implement `CommandRouterProtocol` with 100% signature compatibility under `mypy --strict` (exact method names, parameter names/types/defaults, and return types).
- All HAL interactions MUST go strictly through `BusHALProtocol` typed on `self._hal: BusHALProtocol` (no unannotated dynamic attributes, no protocol drift).
- Import and consume the reconciled `HardwareWatchdog` contract from `watchdog.py`:
  - `WATCHDOG_MIN_WINDOW_MS = 20`, `WATCHDOG_MAX_WINDOW_MS = 50`
  - `HW_RESET_ACK_TOKEN = "SEHG-HW-RESET-ACK"`
  - `MIN_CONTROL_BUS_VOLTAGE_V = 18.0`
  - `HardwareWatchdog.check_timeout(now_ms: int) -> bool`
  - `HardwareWatchdog.kick(now_ms: int) -> bool`
  - `HardwareWatchdog.latch_fault(reason: str) -> None`
  - `HardwareWatchdog.reset_safe_state(token: str, now_ms: int, *, control_bus_voltage_v: float | None = None, bus_backpressure_active: bool | None = None) -> bool`

---

## 2. Frozen Watchdog Boolean Polarity & Call Sites (`CHK-R2-002`)

Reconcile EVERY watchdog call site and docstring in `router.py` to the frozen polarity:

1. **Timeout check**:
   - `HardwareWatchdog.check_timeout(now_ms)` returns **`True` = TIMED OUT / FAULTED**, **`False` = HEALTHY / NO TIMEOUT**.
   - Mandatory call-site pattern everywhere in `router.py`:
     ```python
     if self._watchdog.check_timeout(now_ms):
         self._enter_safe_state("WATCHDOG_TIMEOUT")
     ```
2. **Watchdog kick**:
   - `HardwareWatchdog.kick(now_ms)` returns **`True` = VALID KICK ACCEPTED** (`20 <= dt_ms <= 50` inclusive and not latched), **`False` = WINDOW VIOLATION OR ALREADY LATCHED**.
   - Mandatory call-site pattern everywhere in `router.py`:
     ```python
     if not self._watchdog.kick(now_ms):
         self._enter_safe_state("WATCHDOG_KICK_VIOLATION")
     ```
3. **Audit all existing inverted conditions**: Inspect every `if self._watchdog.check_timeout(...)` and `if self._watchdog.kick(...)` branch in `router.py` and verify ZERO inverted polarity checks remain. Update docstrings on `router.py` methods that wrap `check_timeout` / `kick` to explicitly document the same frozen polarity.
4. **No auto-recovery**: Once `SAFE_STATE` is latched (by watchdog early kick `19 ms`, late kick `51 ms`, timeout `> 50 ms`, or hardware fault), subsequent valid kicks in `[20, 50] ms` MUST NEVER exit `SAFE_STATE`.

---

## 3. Safe-State Latch & Explicit Reset (`CHK-R2-003`)

Implement `reset_safe_state(self, token: str, now_ms: int) -> bool`:
- Enforce ALL preconditions before clearing `SAFE_STATE`:
  1. `isinstance(token, str) and token == "SEHG-HW-RESET-ACK"` (exact match).
  2. `now_ms` is a valid non-`bool` `int` (`>= 0`).
  3. Current `control_bus_voltage_v` is finite (not `NaN`/`inf`/`bool`) AND `>= 18.0` V.
  4. `not self._bus_backpressure_active` (backpressure MUST be inactive).
  5. Permanent hardware fault check: `not self._contactor_welded` — `contactor_welded` is a PERMANENT latch and MUST NEVER be cleared by software reset.
  6. Delegate to `self._watchdog.reset_safe_state(token, now_ms, control_bus_voltage_v=voltage_v, bus_backpressure_active=self._bus_backpressure_active)`.
- If ANY precondition or watchdog reset fails: keep `SAFE_STATE` latched and return `False`.
- If ALL succeed: clear `self._safe_state = False` (while preserving permanent flags like `contactor_welded` and leaving NO relays safely de-energized until explicitly commanded), and return `True`.

---

## 4. Strict Finite Input Validation (`CHK-R2-005`)

Create centralized, `mypy --strict`-typed validators used on ALL incoming command setpoints, telemetry, voltages, SoC values, and timestamps before any state mutation or HAL call:

- **Float validation helper**:
  - Reject `bool` FIRST (`if isinstance(value, bool): ...` — because `bool` subclasses `int`).
  - Reject non-numeric types (`not isinstance(value, (int, float))`).
  - Reject `NaN`, `+inf`, `-inf` (`not math.isfinite(float_val)`).
  - Reject negative values on all unidirectional channels (e.g., wallbox charging power `< 0.0`, heat pump power `< 0.0`, control bus voltage `< 0.0`, battery SoC `< 0.0`).
  - Reject out-of-bounds values (`< min_bound` or `> max_bound` per existing hardware/contract limits, e.g., SoC outside `[0.0, 100.0]`, power outside rated channel limits).
- **Timestamp / integer validation helper**:
  - Reject `bool` and non-`int`; reject negative timestamps.
- **No partial mutation**: Validation MUST execute before any relay, setpoint, or HAL mutation. Invalid input leaves committed state completely unchanged.

---

## 5. Asymmetric Relay Polarity & `15.0%` BMS UVLO (`CHK-R2-006`)

### 5.1 Asymmetric Relay Polarity
Explicitly separate coil energization (`coil_energized: bool`) from physical contact closure (`contact_closed: bool`):
- **Wallbox (WB) relay — NO (Normally Open, fail-open)**:
  - `contact_closed = coil_energized`
  - De-energized / `SAFE_STATE` (`coil = False`) -> physical contact **OPEN** (`0.0 W` shed).
- **Heat Pump (HP) relay — NO (Normally Open, fail-open)**:
  - `contact_closed = coil_energized`
  - De-energized / `SAFE_STATE` (`coil = False`) -> physical contact **OPEN** (`0.0 W` shed).
- **Emergency Backup relay — NC (Normally Closed, fail-closed)**:
  - `contact_closed = not coil_energized`
  - De-energized / `SAFE_STATE` (`coil = False`) -> physical contact **CLOSED** (emergency backup stays connected when power/controller fails!).
- Entering `SAFE_STATE` MUST immediately de-energize all coils (`WB = OPEN`, `HP = OPEN`, `Emergency Backup = CLOSED`), command `0.0 W` to shed loads, and call `self._watchdog.latch_fault(...)`.

### 5.2 `15.0%` BMS UVLO
- Constant: `BMS_UVLO_SOC_PCT: Final[float] = 15.0`.
- Validate incoming battery SoC strictly (`[0.0, 100.0]`, finite, non-`bool`).
- When `soc_pct <= 15.0` (UVLO active):
  - Lock out battery discharging (reject/block any discharge power command; enforce `0.0 W` discharge floor).
  - Shed discretionary NO loads (WB / HP) or reject load-drawing discharge commands per existing `CommandRouterProtocol` contract while preserving NC emergency backup relay polarity semantics.
  - Charging commands (if otherwise valid and not in `SAFE_STATE`) remain distinguishable from discharging so recovery charging is not mistakenly blocked unless prohibited by existing contract.

---

## 6. Bus Backpressure, Latency Spike Atomic Rollback & Throttled Cooldown (`CHK-R2-007`)

Constants:
- `CRC_ERROR_BACKPRESSURE_THRESHOLD: Final[int] = 3`
- `MAX_BUS_LATENCY_MS: Final[int] = 100`
- `THROTTLE_COOLDOWN_MS: Final[int] = 5000`

### 6.1 CRC Errors -> Backpressure
- Track CRC errors reported by `BusHALProtocol`.
- When `crc_error_count >= 3`: set `self._bus_backpressure_active = True` and enter `THROTTLED` mode (starting/refreshing the `5000 ms` cooldown from `now_ms`).
- While `self._bus_backpressure_active` is `True`:
  - `reset_safe_state(...)` MUST return `False`.
  - Upward load ramps MUST be blocked.

### 6.2 `LATENCY_SPIKE > 100 ms` -> Timeout + Atomic Rollback
- Strict threshold: `latency_ms > 100` (`100 ms` is acceptable; `101 ms` or HAL `LATENCY_SPIKE` status triggers fault).
- **Atomic transaction pattern** on command commit:
  1. Snapshot pre-command committed state (all actuator setpoints, relay states, phase state) BEFORE mutating state or dispatching writes.
  2. Execute bus dispatch via `BusHALProtocol`.
  3. If HAL reports `LATENCY_SPIKE`, latency `> 100 ms`, or bus timeout:
     - **Atomically restore** the pre-command snapshot (zero partial setpoint/relay mutations survive; command HAL rollback if partial writes occurred).
     - Record timeout fault, transition bus control state to `THROTTLED`, and set cooldown expiry `self._throttle_until_ms = now_ms + 5000`.
     - Return failure/timeout result per `CommandRouterProtocol`.

### 6.3 `THROTTLED` State & `5000 ms` Cooldown
- Active whenever `self._throttled` is `True` and (`now_ms < self._throttle_until_ms` OR `self._bus_backpressure_active`).
- When `now_ms >= self._throttle_until_ms` AND `not self._bus_backpressure_active`: automatically clear `self._throttled = False`.
- **While `THROTTLED` is active**:
  - **ALLOW downward load shedding**: any command that reduces or maintains (`<=`) load power draw (e.g., lower wallbox W, lower heat pump W, setting `0.0 W`, opening NO relays, entering `SAFE_STATE`) MUST succeed (subject to finite validation and watchdog health).
  - **BLOCK upward ramps**: any command that increases (`>`) load power draw (higher wallbox W, higher heat pump W, closing an open NO load relay for higher load, upward 1P->3P ramp) MUST be rejected without mutating committed setpoints.

---

## 7. Atomic 1P/3P Wallbox Phase Switch (`CHK-R2-008`)

Constants:
- `PHASE_SWITCH_DEAD_TIME_MS: Final[int] = 3000`
- `MAX_CONTACTOR_BOUNCE_MS: Final[int] = 0`

Enforce the exact atomic 1P <-> 3P phase-switch state machine:
1. **Permanent `contactor_welded` check**:
   - If `self._contactor_welded` is `True`: permanently reject ALL phase switches and ALL nonzero wallbox power/close commands. Never clear `self._contactor_welded` on reset.
2. **Zero-power prerequisite (`0.0 W`)**:
   - Wallbox power MUST be `0.0 W` before opening the phase contactor. Never open or switch phases under load (`> 0.0 W`).
3. **Open relay & weld / `0 ms` bounce verification**:
   - Command wallbox NO relay OPEN and inspect HAL relay feedback / bounce telemetry:
     - If relay fails to open (stuck closed / welded contact detected): set `self._contactor_welded = True` **PERMANENTLY**, force wallbox `0.0 W`, latch `SAFE_STATE`, and abort switch.
     - If `bounce_ms > 0` (violates `0 ms` bounce requirement): abort phase switch atomically, keep relay OPEN at `0.0 W`, and latch fault/safe state (do NOT close target phase).
4. **Dead-time enforcement (`>= 3000 ms`)**:
   - Record `self._phase_switch_open_ms = now_ms` once relay is confirmed open with `0 ms` bounce.
   - Reject completion/re-closing while `now_ms - self._phase_switch_open_ms < 3000` (`2999 ms` MUST be rejected; `3000 ms` is allowed).
   - While dead-time is active, wallbox setpoint MUST remain `0.0 W` and relay OPEN.
5. **Atomic completion**:
   - Only after `now_ms - self._phase_switch_open_ms >= 3000`, `0.0 W` confirmed, `0 ms` bounce confirmed, `not self._contactor_welded`, and `not self._safe_state`, atomically commit the target phase (`1P` or `3P`).
   - Any failure at any step leaves wallbox at `0.0 W` with relay OPEN (no half-switched state).

---

## 8. Strict Typing & Hygiene (`mypy --strict`)

- Use `from __future__ import annotations`, `math`, `typing.Final`, and exact imports of `BusHALProtocol`, `CommandRouterProtocol`, and `HardwareWatchdog`.
- Annotate every class attribute, helper, parameter, and return type completely.
- Zero `mypy --strict` errors, zero `Any` leaks, zero `# type: ignore` workarounds.
- Preserve strict layer boundaries: `router.py` imports only from controller-layer `watchdog.py`, shared contracts/protocols, and Python stdlib.
