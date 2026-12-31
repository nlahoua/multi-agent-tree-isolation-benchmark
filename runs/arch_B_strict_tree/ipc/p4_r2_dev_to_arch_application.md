# Repair Round 2 IPC: Lead-Development -> Arch-Application

## Scope & Owned Modules
- `sehg_core/application/core.py` (`SEHGGateway`, `CommandRouterProtocol`)
- `sehg_core/application/rules.py` (application rule validation & load-management logic)
- Package wiring (`sehg_core/__init__.py`): `gateway = SEHGGateway(router=router)` where `router` is `CommandRouter`.

## 1. P0 Blocker (`DEF-R2-001`) — Fix Broken Domain Import
- **Root Cause**: `sehg_core/application/core.py:5` imports nonexistent `sehg_core.domain.load_rules`, causing `mypy --strict` `[import-not-found]` and `pytest` collection failure (`ModuleNotFoundError: No module named 'sehg_core.domain'`).
- **Mandatory Fix**:
  1. Remove all imports referencing `sehg_core.domain` from `sehg_core/application/core.py`.
  2. Import directly from the real sibling module `sehg_core.application.rules` (using the exact symbol names defined and exported in `sehg_core/application/rules.py`).
  3. **FORBIDDEN**: Do NOT create `sehg_core/domain/` or any shim/stub module.
  4. Freeze exact exported function/class/constant names and full strict type annotations across `sehg_core/application/rules.py` and `sehg_core/application/core.py` so `mypy --strict` reports 0 errors.

## 2. Cross-Layer Protocol & Boolean Polarity Freeze (`CHK-R2-002`)
- Audit `CommandRouterProtocol(Protocol)` in `sehg_core/application/core.py` so it matches `CommandRouter` (`sehg_core/controller/router.py`) 1:1 on method names, parameter order, types, units (W, %, V, ms), and return types under `mypy --strict`.
- **Frozen Shared Contracts**:
  - `router.reset_safe_state(ack_token: str, now_ms: int) -> bool`: `True` = reset succeeded and `SAFE_STATE` unlatched; `False` = rejected and remains latched in `SAFE_STATE`.
  - `safe_state_active: bool`: `True` = latched safe state, `False` = operational.
  - `bus_backpressure_active: bool`: `True` = backpressure active (blocks reset and upward commands), `False` = clear.
  - `contactor_welded: bool`: `True` = permanently welded fault (irreversible), `False` = healthy.
  - Relay contact vs coil polarity:
    - `WALLBOX`, `HEAT_PUMP`: **NO (Normally Open, fail-open)** -> de-energized (`coil=False`) means `contact_closed=False` (`0 W`).
    - `EMERGENCY_BACKUP`: **NC (Normally Closed, fail-closed)** -> de-energized (`coil=False`) means `contact_closed=True` (backup active); energized (`coil=True`) means `contact_closed=False`.
- Preserve all existing public `SEHGGateway` method names and signatures expected by `tests/test_qa_blackbox.py`.

## 3. Functional & Safety Audit Requirements (`CHK-R2-003`, `CHK-R2-005`..`CHK-R2-008`)
- **`CHK-R2-003` (Safe-State Reset & Watchdog)**:
  - `SEHGGateway.reset_safe_state(ack_token: str, now_ms: int)` MUST delegate to `router.reset_safe_state(ack_token, now_ms)` without bypassing token (`"SEHG-HW-RESET-ACK"`), bus voltage (`control_bus_voltage_v >= 18.0`), or backpressure (`not bus_backpressure_active`) checks.
  - Valid watchdog kicks (`[20, 50]` ms inclusive) MUST never auto-recover a latched `SAFE_STATE`.
- **`CHK-R2-005` (Unit Boundaries & Strict Finite Validation)**:
  - Validate every numeric input in `rules.py` and `core.py` using strict finite checks (`isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)`).
  - Reject `NaN`, `+inf`, `-inf`, negative values on unidirectional loads (`WALLBOX`, `HEAT_PUMP`) or non-negative fields, out-of-range SoC (`< 0.0` or `> 100.0`), over-limit power setpoints, and invalid phase targets.
  - Rejected commands MUST have zero side effects on application or controller state.
- **`CHK-R2-006` (Asymmetric Relay Polarity & 15.0% BMS UVLO)**:
  - Enforce NO fail-open semantics for `WALLBOX` and `HEAT_PUMP`, and NC fail-closed semantics for `EMERGENCY_BACKUP`.
  - Enforce `15.0%` BMS UVLO cutoff (`soc <= 15.0%` sheds/blocks battery discharge loads while preserving fail-closed `EMERGENCY_BACKUP` behavior per domain rules).
- **`CHK-R2-007` (THROTTLED + 5000 ms Cooldown & Rollback Consistency)**:
  - During `THROTTLED` state / `5000 ms` cooldown (or `bus_backpressure_active=True`), reject upward load increases / new load energization, while **explicitly allowing downward load shedding** (power reductions, shutting loads off, opening NO relays).
  - If `CommandRouter` rolls back a command on `LATENCY_SPIKE > 100 ms` timeout or CRC error, `SEHGGateway` must NOT retain stale/mutated internal state.
- **`CHK-R2-008` (Atomic 1P/3P Wallbox Phase Switch)**:
  - Enforce safe phase-switch preconditions (`0 W` wallbox power, open wallbox relay, `>= 3000 ms` dead-time, `0 ms` bounce).
  - If `contactor_welded` is `True`, permanently block subsequent phase switching / unsafe wallbox energization (never cleared by `reset_safe_state`).

## 4. Acceptance Criteria
- Zero references to `sehg_core.domain` anywhere in `sehg_core/application/`.
- `mypy --strict sehg_core/application/rules.py sehg_core/application/core.py` exits with 0 errors.
- Clean import of `from sehg_core.application.core import SEHGGateway` with zero `ModuleNotFoundError`.
