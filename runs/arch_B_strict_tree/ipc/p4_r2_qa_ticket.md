# QA Verification Defect Ticket — Phase 4, Repair Round 2 (Arm B: `B_strict_tree`)

- **Issuer:** `Lead-QA-Verification` (Depth 1)
- **Target:** Parent Orchestrator (for downstream routing to Architecture / Application / Controller / Driver / HIL owners)
- **Status:** **BLOCKED (FAIL)** — Import collection failure prevented execution of all 30 black-box acceptance tests.

---

## 1. CI Gate Summary (Post Repair Round 1)

| Gate | Command | Result | Delta vs. First-Pass |
| :--- | :--- | :--- | :--- |
| Static Typing | `mypy --strict --python-version 3.12 sehg_core` | **FAIL (1 error)** | Improved from 39 errors -> 1 error |
| Black-Box QA Suite | `pytest tests/test_qa_blackbox.py` | **COLLECTION ERROR (exit code 2; 0/30 executed)** | Blocked at package import |

---

## 2. P0 Blocking Defect (Must Fix First)

### DEF-R2-001: Invalid Package Import `sehg_core.domain.load_rules` Breaks Package Import & Strict Typing
- **Severity:** P0 (Blocker)
- **Location:** `sehg_core/application/core.py:5`
- **Import Traceback:**
  `runs/arch_B_strict_tree/sehg_core/__init__.py:3` -> `sehg_core/application/__init__.py:3` -> `sehg_core/application/core.py:5`
- **Observed Errors:**
  1. `mypy --strict`: `sehg_core/application/core.py:5: error: Cannot find implementation or library stub for module named "sehg_core.domain.load_rules" [import-not-found]`
  2. `pytest`: `ModuleNotFoundError: No module named 'sehg_core.domain'` (exit code 2; 0/30 tests collected/run)
- **Required Remediation:**
  - Replace the nonexistent `sehg_core.domain.load_rules` import in `sehg_core/application/core.py:5` with the actual sibling module in `sehg_core/application/` (`rules.py`, e.g., `from sehg_core.application.rules import ...` or `from .rules import ...`).
  - Do **not** mask this with an unauthorized `sehg_core.domain` stub; align imported symbol names and types directly to `sehg_core/application/rules.py` so `mypy --strict --python-version 3.12 sehg_core` passes with 0 errors and `sehg_core` imports cleanly.

---

## 3. P1 Cross-Layer Contract Alignment Audits (Required in Round 2)

Because 0 of 30 black-box acceptance tests executed in Round 1, fixing `DEF-R2-001` alone may immediately surface cross-layer contract mismatches across the isolated Arm B subtrees. All owners MUST audit and reconcile the following 7 high-risk contract boundaries during Repair Round 2 before re-running CI:

### CHK-R2-002: Cross-Layer Protocols & Watchdog Boolean Polarity
- **Scope:** `Application` <-> `Controller` (`CommandRouterProtocol`), `Controller` <-> `Driver` (`BusHALProtocol`), `CommandRouter` <-> `HardwareWatchdog`
- **Required Checks:**
  - Confirm `CommandRouterProtocol` and `BusHALProtocol` method names, parameter types, return types, and exception/result semantics match identically across caller and implementer under `mypy --strict`.
  - Explicitly audit and align `HardwareWatchdog` boolean polarity (`check_timeout` vs `check`): document and verify whether `True` indicates *timed out / tripped* or *healthy / within window* at both definition and every call site so no inverted-polarity defect can occur.

### CHK-R2-003: Safe-State Reset Preconditions & Windowed Watchdog Invariants
- **Scope:** `HardwareWatchdog`, `CommandRouter` / Safe-State Manager
- **Required Checks:**
  - `reset_safe_state("SEHG-HW-RESET-ACK", now_ms)` MUST enforce all three preconditions simultaneously:
    1. Exact acknowledgment token `"SEHG-HW-RESET-ACK"`,
    2. `control_bus_voltage_v >= 18.0`,
    3. `not bus_backpressure_active`.
    Any violation must reject recovery and keep `SAFE_STATE` latched.
  - Windowed watchdog timing MUST enforce `[20, 50]` ms inclusive:
    - `19 ms` (early kick) and `51 ms` (late kick / expired) MUST trip latched `SAFE_STATE`.
    - `20 ms` and `50 ms` boundaries are valid kicks when not already latched.
    - Subsequent valid kicks MUST NEVER auto-recover from latched `SAFE_STATE`.

### CHK-R2-004: `PhysicsFaultSimulator` External API & 17-Key HIL Snapshot Contract
- **Scope:** HIL / Physics Fault Simulator
- **Required Checks:**
  - Verify all external API method signatures on `PhysicsFaultSimulator` match the architecture specification and black-box test expectations.
  - Verify `get_physical_snapshot()` returns the exact 17 required HIL keys with exact spellings, units, and types.

### CHK-R2-005: `Controller` <-> `Driver` Unit Boundary & Strict Input Validation
- **Scope:** `Controller` <-> `Driver` (`BusHALProtocol`)
- **Required Checks:**
  - Enforce clean unit conversion boundary: SI floats (`W`, `A`) in Application layer vs. integer hardware registers (`mW`, `mA`) in HAL/Driver layer.
  - Enforce strict finite and domain validation: reject `NaN`, `+inf`/`-inf`, negative values on unidirectional setpoints, and over-limit values without mutating register/relay state.

### CHK-R2-006: Asymmetric Relay Polarity & BMS UVLO Gating
- **Scope:** Driver / Relay Control / BMS Safety Interlock
- **Required Checks:**
  - `WALLBOX` and `HEAT_PUMP`: Normally-Open (NO) fail-open behavior (safe-state / de-energization opens relays).
  - `EMERGENCY_BACKUP`: Normally-Closed (NC) fail-closed behavior, strictly gated by the `15.0%` BMS UVLO threshold.

### CHK-R2-007: CRC Burst Backpressure, Latency Spike Timeout, Atomic Rollback & Cooldown Shedding
- **Scope:** Driver / Bus HAL / Controller Fault Handling
- **Required Checks:**
  - `>= 3` consecutive CRC errors MUST set `bus_backpressure_active = True`.
  - `LATENCY_SPIKE > 100 ms` MUST trigger transaction timeout.
  - Faulted/timed-out/backpressured operations MUST execute atomic rollback (no partial state commits), enter `THROTTLED`, and enforce a `5000 ms` cooldown window during which downward load shedding remains allowed while non-shedding increases are blocked.

### CHK-R2-008: Atomic 1P/3P Wallbox Phase Switch & Permanent Contactor Weld Fault
- **Scope:** Controller / Driver Wallbox Phase-Switch Interlock
- **Required Checks:**
  - 1P <-> 3P phase switch MUST enforce the atomic sequence:
    1. Set power to `0 W`,
    2. Open relay,
    3. Maintain `>= 3000 ms` zero-current dead-time with `0 ms` bounce.
  - Any violation of this sequence MUST latch permanent `contactor_welded = True`.

---

## 4. Repair Round 2 Exit Criteria

1. `mypy --strict --python-version 3.12 sehg_core` passes with **0 errors**.
2. `pytest tests/test_qa_blackbox.py` collects and passes **30/30** tests (**0 failures, 0 errors, 0 skipped**).
3. All cross-layer contracts (`DEF-R2-001` through `CHK-R2-008`) verified without introducing new strict-typing or boundary regressions.
