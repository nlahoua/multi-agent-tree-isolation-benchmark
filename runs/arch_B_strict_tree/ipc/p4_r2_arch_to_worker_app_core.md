# Repair Round 2 IPC Specification: `Arch-Application` -> `Worker-App-Core`

## 1. Mission & Scope
- **Target File (Exclusive)**: `sehg_core/application/core.py`
- **P0 Blocker to Resolve (`DEF-R2-001`)**:
  - `sehg_core/application/core.py:5` currently imports from nonexistent `sehg_core.domain.load_rules`.
  - **REQUIRED**: Remove ALL imports and references to `sehg_core.domain` / `sehg_core.domain.load_rules`.
  - **REQUIRED**: Import rule symbols directly from the real sibling module `sehg_core.application.rules`.
  - **FORBIDDEN**: Do NOT create `sehg_core/domain/` or any shim/alias package. Do NOT modify `sehg_core/application/rules.py` or any neighbor-layer (`controller/`, `hal/`, `models/`) files.

## 2. Authoritative Exports of `sehg_core/application/rules.py`
Import ONLY from this exact exported surface (do not invent or assume other symbols in `rules.py`, and do not leave unused imports):

- **Constants**:
  - `MAX_GRID_DRAW_WATTS`
  - `NOMINAL_PHASE_VOLTAGE_V`
  - `BATTERY_MIN_SOC_PCT` (`15.0%` BMS UVLO cutoff)
  - `BATTERY_MAX_SOC_PCT`
  - `WBX_1P_MIN_W`
  - `WBX_1P_MAX_W`
  - `WBX_3P_MIN_W`
  - `WBX_3P_MAX_W`
- **Frozen Dataclasses**:
  - `LoadRuleInput`
  - `LoadRuleDecision`
- **Functions**:
  - `quantize_wallbox_power(power_w: float) -> tuple[float, int | None]`
  - `available_battery_discharge_w`
  - `available_battery_charge_w`
  - `recompute_battery_setpoint`
  - `compute_load_setpoints(inputs: LoadRuleInput) -> LoadRuleDecision`

## 3. Cross-Layer & Structural Contracts

### 3.1 `CommandRouterProtocol` (Dependency Inversion)
- Maintain `CommandRouterProtocol(typing.Protocol)` inside `sehg_core/application/core.py` matching `CommandRouter` (`sehg_core/controller/router.py`) structurally without introducing unsafe runtime coupling or circular imports.
- Exact required reset method signature on `CommandRouterProtocol`:
  - `def reset_safe_state(self, ack_token: str, now_ms: int) -> bool: ...`
- When `SEHGGateway.reset_safe_state(self, reset_token: str, now_ms: int) -> bool` delegates to the router, pass `(reset_token, now_ms)` (or `ack_token=reset_token, now_ms=now_ms`) after verifying no permanent latch (e.g., `contactor_welded`) blocks reset.
- Preserve all existing `CommandRouterProtocol` methods required by `SEHGGateway` (`step`, watchdog/heartbeat forwarding, telemetry collection, command dispatch, safe-state actuation, relay/status queries) with strict type annotations.

### 3.2 External HIL API of `SEHGGateway`
Preserve exact public method names, parameter names, keyword-only arguments, and defaults on `SEHGGateway`:
1. `step(self, now_ms: int, *, send_heartbeat: bool = True) -> ...`
2. `kick_watchdog(self, now_ms: int) -> ...`
3. `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
4. `dispatch_manual_command(self, target: ..., power_w: float, now_ms: int, command_id: str | None = None) -> ...`
5. `get_status(self) -> ...`

## 4. Safety, Control & Validation Invariants to Preserve/Enforce

### 4.1 `THROTTLED` Mode & `5000 ms` Cooldown
- When grid overload / thermal / throttle conditions enter `THROTTLED`:
  - Record throttle timestamp in integer milliseconds (`now_ms`).
  - Enforce a strict `5000 ms` cooldown (`now_ms - throttle_timestamp_ms < 5000`).
  - **Downward load shedding ALLOWED**: Any reduction in load power (`new_power_w <= current_power_w`, or shedding to `0.0 W`) MUST execute immediately even during `THROTTLED` and cooldown.
  - **Upward ramps BLOCKED**: Any requested increase (`new_power_w > current_power_w`) MUST be blocked/clamped until both the overload condition has cleared AND `now_ms - throttle_timestamp_ms >= 5000`.

### 4.2 Strict Finite & Domain Validation
- Validate ALL numeric inputs (telemetry readings, manual command `power_w`, timestamps, SoC, limits):
  - Explicitly reject `bool` (`isinstance(x, bool)`) because `bool` subclasses `int` in Python.
  - Enforce `math.isfinite(float(x))` — reject `NaN`, `+inf`, `-inf`.
  - Validate `now_ms`: must be `int`, not `bool`, and non-negative (`>= 0`).
  - **Unidirectional loads** (e.g., Wallbox / EVSE, Heat Pump): strictly reject negative power values (`power_w < 0.0`).
  - **Bidirectional storage** (Battery): allow signed finite values within rated charge/discharge limits, subject to SoC bounds.
  - Never propagate non-finite or out-of-domain values to `rules.py` or `CommandRouterProtocol`.

### 4.3 `15.0%` BMS UVLO Cutoff
- Use `BATTERY_MIN_SOC_PCT` (`15.0`) imported from `sehg_core.application.rules`.
- When battery SoC is at or below `BATTERY_MIN_SOC_PCT` (`<= 15.0%`), battery discharge MUST be strictly `0.0 W` (zero discharge allowed).
- Delegate allocation to `compute_load_setpoints` / `available_battery_discharge_w` / `available_battery_charge_w` / `recompute_battery_setpoint` from `sehg_core.application.rules` and retain a defense-in-depth guard ensuring discharge cannot exceed `0.0 W` under UVLO.

### 4.4 Asymmetric Relay Polarity
- Enforce explicit fail-safe polarity semantics for all relays:
  - **Wallbox (WB) & Heat Pump (HP)**: **Normally-Open (NO), fail-open**.
    - Safe-state / de-energized -> OPEN (disconnected).
  - **Emergency Backup**: **Normally-Closed (NC), fail-closed**.
    - Safe-state / de-energized -> CLOSED (backup power preserved).
- Ensure safe-state transitions and status reporting consistently distinguish NO vs NC polarity (never drive emergency backup open on safe-state entry).

### 4.5 Safe 1P/3P Wallbox Phase Switch State Machine
- Any transition between 1-phase (`1P`) and 3-phase (`3P`) operation MUST follow the exact ordered state machine:
  1. **Zero Power**: Command wallbox power to `0.0 W` and verify zero power/current before opening contactor.
  2. **Open Relay**: Command phase contactor OPEN and verify feedback contact confirms OPEN.
  3. **Dead-Time (`>= 3000 ms`)**: Hold wallbox at `0.0 W` with relay OPEN for at least `3000 ms` (`now_ms - opened_at_ms >= 3000`).
  4. **Zero Bounce (`0 ms` bounce tolerance)**: Any unexpected re-closure / contact bounce during dead-time immediately aborts the phase switch and triggers fault handling.
  5. **Permanent `contactor_welded` Fault**:
     - If contactor feedback remains CLOSED when commanded OPEN (welded contact detected), immediately latch `contactor_welded = True` permanently.
     - Enter safe state immediately (WB `0.0 W`, NO relays OPEN, NC emergency backup CLOSED).
     - Permanently refuse all subsequent wallbox enable/phase-switch commands.
     - `reset_safe_state(reset_token, now_ms)` MUST return `False` and MUST NOT clear `contactor_welded`.
  6. **Re-engage & Quantize**: Only after `>= 3000 ms` clean open dead-time with `0 ms` bounce may the target phase close and resume power delivery quantized via `quantize_wallbox_power`.

## 5. Static Typing & Quality Gates
- **`mypy --strict` MUST exit with 0 errors** on `sehg_core/application/core.py`:
  - Use `from __future__ import annotations`.
  - Provide complete, explicit type annotations for all functions, methods, attributes, dataclasses, protocols, and containers (no implicit `Any`, no bare generics, no `# type: ignore` hiding import/type defects).
  - Verify zero unused imports and zero unreachable-code warnings.
- **Verification Checklist for `Worker-App-Core`**:
  1. Zero occurrences of `sehg_core.domain` or `load_rules` anywhere in `sehg_core/application/core.py`.
  2. Every imported symbol from `sehg_core.application.rules` is in the exact export list in Section 2.
  3. `CommandRouterProtocol.reset_safe_state(self, ack_token: str, now_ms: int) -> bool` matches `CommandRouter`.
  4. All 5 `SEHGGateway` HIL API methods match exact signatures.
  5. All 5 safety invariants (`THROTTLED` + `5000 ms` cooldown, strict finite/non-bool/non-negative validation, `15.0%` BMS UVLO, asymmetric NO/NC relay polarity, 1P/3P phase switch with `0 W` + open + `>= 3000 ms` + `0 ms` bounce + permanent `contactor_welded`) are intact.
  6. `mypy --strict` passes with 0 errors.
