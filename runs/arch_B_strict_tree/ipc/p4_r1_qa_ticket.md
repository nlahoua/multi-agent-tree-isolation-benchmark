# QA Defect Ticket — Phase 4, Round 1 (Independent Black-Box Verification)

- **Ticket Batch ID**: `QA-P4-R1-20261231`
- **From**: `Lead-QA-Verification` (`tree_depth = 1`)
- **To**: `Neon-Master-Orchestrator` (`tree_depth = 0`) — for routing to `Lead-Development`
- **Architecture Arm**: `B_strict_tree`
- **Repair Iteration**: `0` (First-Pass Freeze)
- **Overall Gate Verdict**: **BLOCKED / FAIL**

---

## 1. Executive Summary

First-Pass CI verification failed completely on both runtime integration and static type safety:

| Verification Gate | Result | Summary |
|---|---|---|
| Pytest Golden Suite | **0 / 30 PASSED (0.0%)** | Universal `KeyError: 'active_wallbox_phases'` on `gw.get_status()` / `gw.step()` |
| `mypy --strict` | **39 errors (4 files)** | Cross-layer Protocol mismatches, non-indexable DTO misuse, HAL-to-Simulator API drift, missing Watchdog method |
| Independent Black-Box QA Suite | **Authored (`tests/test_qa_blackbox.py`)** | Ready for Round 2 execution once Round 1 blockers are resolved |

> **Critical Masking Notice**: Because `KeyError: 'active_wallbox_phases'` aborts every single golden test at initialization/first step, **all deeper behavioral contracts** (watchdog `[20, 50]` ms window, NO/NC fail-safe relays, `< 18.0 V` sag, `15.0%` BMS UVLO, CRC backpressure/cooldown, `> 100 ms` latency atomic rollback, and `3000 ms` 1P/3P dead-time) remain **unexercised at runtime**. Fixing the tickets below will likely expose secondary behavioral defects in Round 2.

---

## 2. Defect Distribution by Layer

| Layer | Ticket IDs | `mypy --strict` Errors | Pytest Impact | Affected Files |
|---|---|---:|---|---|
| **Controller** | `QA-R1-CTRL-001`, `QA-R1-CTRL-002` | 1 | **30 / 30 tests FAIL** | `sehg_core/controller/router.py` |
| **Application** | `QA-R1-APP-001` | 11 | Latent runtime `TypeError` | `sehg_core/application/core.py` |
| **Driver** | `QA-R1-DRV-001`, `QA-R1-DRV-002`, `QA-R1-DRV-003` | 25 | Latent `AttributeError` / `TypeError` | `sehg_core/driver/bus_hal.py` |
| **Cross-Layer Wiring** | `QA-R1-WIRE-001`, `QA-R1-WIRE-002` | 2 | Protocol boundary violation | `sehg_core/__init__.py` (+ Protocols) |
| **Total** | **8 Tickets** | **39** | **0 / 30 PASSED** | **4 files** |

---

## 3. Categorized Layer Defect Tickets

### 3.1 Controller Layer

#### Ticket `QA-R1-CTRL-001` — P0 Blocker (Pytest 30/30 Failure)
- **Location**: `sehg_core/controller/router.py` (`CommandRouter.get_controller_status()`)
- **Symptom**: All 30 / 30 golden tests raise `KeyError: 'active_wallbox_phases'` during `gw.get_status()` and `gw.step()`.
- **Violated Contract (`ipc/p1_requirements.md`)**:
  - `SEHGGateway.get_status()` MUST return the exact 6 keys:
    `mode`, `watchdog_tripped`, `backpressure_cooldown_until_ms`, `phase_switch_in_progress`, `active_wallbox_phases`, `last_error_code`.
- **Root Cause**: `CommandRouter.get_controller_status()` omits the mandatory `active_wallbox_phases` field from its returned status dictionary/structure.
- **Recommended Repair Scope (`Controller` leaf)**:
  1. Populate `active_wallbox_phases` in `CommandRouter.get_controller_status()` from authoritative controller/wallbox phase state (`1` or `3`, or `0` if off per spec).
  2. Type the status return structure with a shared `TypedDict` (or exact contract type) matching `CommandRouterProtocol` so missing keys are caught statically by `mypy --strict`.

#### Ticket `QA-R1-CTRL-002` — P0 Type & Watchdog Enforcement Error
- **Location**: `sehg_core/controller/router.py:321`
- **Symptom (`mypy --strict`, 1 error)**:
  - `"HardwareWatchdog" has no attribute "check"`
- **Violated Contract (`ipc/p1_requirements.md`)**:
  - Watchdog timing window `[20, 50]` ms inclusive, latched `SAFE_STATE`, reset gated by `"SEHG-HW-RESET-ACK"` + `control_bus_voltage_v >= 18.0` + `not bus_backpressure_active`.
  - Internal Controller ↔ `HardwareWatchdog` interface contract.
- **Root Cause**: `CommandRouter` invokes a non-existent `.check(...)` method on `HardwareWatchdog` (method name mismatch against the actual `HardwareWatchdog` API).
- **Recommended Repair Scope (`Controller` leaf)**:
  1. Inspect `HardwareWatchdog`'s defined public method (e.g., `evaluate` / `feed` / `tick` / `validate_window`) and update `sehg_core/controller/router.py:321` to call the canonical method with strictly typed arguments.
  2. Confirm the invoked method enforces inclusive `[20, 50]` ms bounds and latches `SAFE_STATE`.

---

### 3.2 Application Layer

#### Ticket `QA-R1-APP-001` — P0 Type & Runtime Subscript Error (11 errors)
- **Location**: `sehg_core/application/core.py` — lines `158, 162, 163, 291, 292, 293, 294, 295, 296, 363, 364`
- **Symptom (`mypy --strict`, 11 errors)**:
  - `Value of type "LoadRuleDecision" is not indexable` (11 occurrences)
- **Violated Contract**:
  - Internal Application ↔ Rule Engine DTO contract (`LoadRuleDecision` representation).
  - Downstream `SEHGGateway` dispatch/control-loop contracts (`dispatch_manual_command`, `step`, `get_status`).
- **Root Cause**: `sehg_core/application/core.py` indexes `LoadRuleDecision` using dict subscript syntax (`decision["..."]`), whereas `LoadRuleDecision` is declared as a non-indexable class/dataclass exposing named attributes. At runtime this will raise `TypeError: 'LoadRuleDecision' object is not subscriptable` as soon as `QA-R1-CTRL-001` is unblocked.
- **Recommended Repair Scope (`Application` leaf)**:
  1. Refactor all 11 subscript accesses at lines `158, 162, 163, 291–296, 363, 364` in `sehg_core/application/core.py` to use typed attribute access on `LoadRuleDecision` (e.g., `decision.field_name`).
  2. Audit `SEHGGateway.get_status()` to ensure it returns the exact 6 required keys from `ipc/p1_requirements.md` and aligns with `CommandRouterProtocol`.

---

### 3.3 Driver Layer

#### Ticket `QA-R1-DRV-001` — P0 HAL-to-Simulator Attribute & Method Contract Drift (17 errors)
- **Location**: `sehg_core/driver/bus_hal.py` — lines `166, 172, 178, 184, 194, 221, 258, 259, 260, 307, 308, 309, 333, 358, 373, 391, 475`
- **Symptom (`mypy --strict`, 17 errors)**:
  - Attribute/method mismatches against `PhysicsFaultSimulator` for:
    - Telemetry / state attributes: `wallbox_relay_closed`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `elapsed_zero_current_ms`, `net_grid_import_w`
    - Battery parameter attributes: `max_charge_w`, `max_discharge_w`, `capacity_wh`
    - Actuator / rollback methods: `set_heat_pump`, `set_wallbox`, `set_wallbox_phase`, `set_battery`, `rollback_actuators`
- **Violated Contract (`ipc/p1_requirements.md`)**:
  - External HIL telemetry boundary: physical state MUST be read via `PhysicsFaultSimulator.get_physical_snapshot()` (exact 17 keys), not via ad-hoc internal attributes on the simulator object.
  - Physical actuator & rollback boundary: `LATENCY_SPIKE > 100 ms` atomic rollback, NO/NC relay actuation, 1P/3P phase switching (`3000 ms` dead-time), and battery UVLO (`>= 15.0%`) MUST bind to the real `PhysicsFaultSimulator` method surface.
- **Recommended Repair Scope (`Driver` leaf)**:
  1. Replace direct simulator attribute reads (`wallbox_relay_closed`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `net_grid_import_w`) with lookups from `sim.get_physical_snapshot()`.
  2. Resolve `elapsed_zero_current_ms` via HAL/Controller zero-current dwell tracking (or the actual simulator query method if defined) — do not assume it exists as a simulator attribute.
  3. Replace `max_charge_w`, `max_discharge_w`, `capacity_wh` direct attribute accesses with the simulator's documented specification/config getter or HAL/domain constants per the Driver spec.
  4. Replace hallucinated actuator calls (`set_heat_pump`, `set_wallbox`, `set_wallbox_phase`, `set_battery`, `rollback_actuators`) with the exact methods exposed by `PhysicsFaultSimulator`; implement atomic rollback in `BusHAL` (e.g., staging/restoring pre-transaction actuator commands on `LATENCY_SPIKE > 100 ms`) if the simulator does not provide a bulk `rollback_actuators` primitive.

#### Ticket `QA-R1-DRV-002` — P0 Sensor Sampling Signature Mismatch (7 errors)
- **Location**: `sehg_core/driver/bus_hal.py` (7 call sites)
- **Symptom (`mypy --strict`, 7 errors)**:
  - `Missing named argument "unidirectional" for "sample_sensor_power_w"` (7 lines)
- **Violated Contract**:
  - `PhysicsFaultSimulator.sample_sensor_power_w(..., *, unidirectional: bool)` HIL sensor sampling contract (preserving signed bidirectional telemetry for grid import/export and battery charge/discharge vs. non-negative clamping for unidirectional PV/loads).
- **Recommended Repair Scope (`Driver` leaf)**:
  1. Update all 7 `sample_sensor_power_w(...)` call sites in `sehg_core/driver/bus_hal.py` to explicitly pass `unidirectional=True` for unidirectional channels (`pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `heat_pump_power_w`) and `unidirectional=False` for bidirectional channels (`net_grid_import_w`, `battery_power_w`).

#### Ticket `QA-R1-DRV-003` — P0 Emergency Backup NC Coil Signature Mismatch (1 error)
- **Location**: `sehg_core/driver/bus_hal.py` (1 call site)
- **Symptom (`mypy --strict`, 1 error)**:
  - `Too many arguments for "set_emergency_backup_coil"` (1 line)
- **Violated Contract (`ipc/p1_requirements.md`)**:
  - `EMERGENCY_BACKUP` NC Fail-Closed relay contract (`emergency_backup_relay_closed == False` when coil energized in normal grid mode; `True` when de-energized or `control_bus_voltage_v < 18.0 V`).
  - `PhysicsFaultSimulator.set_emergency_backup_coil(...)` call signature.
- **Recommended Repair Scope (`Driver` leaf)**:
  1. Match the exact parameter list of `PhysicsFaultSimulator.set_emergency_backup_coil(...)` at the offending call site in `sehg_core/driver/bus_hal.py` while verifying active-energize polarity (energized = open in normal mode, de-energized = closed in fail-safe/sag).

---

### 3.4 Cross-Layer Wiring

#### Ticket `QA-R1-WIRE-001` — P0 Driver-to-Controller Protocol Incompatibility (1 error)
- **Location**: `sehg_core/__init__.py:16`
- **Symptom (`mypy --strict`, 1 error)**:
  - `Argument "hal" to "CommandRouter" has incompatible type "BusHAL"; expected "BusHALProtocol"`
- **Violated Contract**:
  - Structural subtyping contract between `Driver` (`BusHAL`) and `Controller` (`BusHALProtocol`).
- **Recommended Repair Scope (`Cross-Layer Wiring` + `Driver` / `Controller` alignment)**:
  1. Diff every method name, parameter list, and return type of `BusHAL` against `BusHALProtocol`.
  2. Reconcile mismatched method signatures so `BusHAL` structurally satisfies `BusHALProtocol` without `# type: ignore` or unsafe `cast(...)`.

#### Ticket `QA-R1-WIRE-002` — P0 Controller-to-Application Protocol Incompatibility (1 error)
- **Location**: `sehg_core/__init__.py:17`
- **Symptom (`mypy --strict`, 1 error)**:
  - `Argument "router" to "SEHGGateway" has incompatible type "CommandRouter"; expected "CommandRouterProtocol"`
- **Violated Contract**:
  - Structural subtyping contract between `Controller` (`CommandRouter`) and `Application` (`CommandRouterProtocol`), including the 6-key status contract (`active_wallbox_phases`).
- **Recommended Repair Scope (`Cross-Layer Wiring` + `Controller` / `Application` alignment)**:
  1. Diff every method name, parameter list, and return type of `CommandRouter` against `CommandRouterProtocol`.
  2. Ensure `CommandRouter.get_controller_status()` (see `QA-R1-CTRL-001`) and all command/step/reset methods match `CommandRouterProtocol` exactly under `mypy --strict`.

---

## 4. Recommended Routing Plan for `Lead-Development`

Execute in two tightly scoped waves to avoid cascading churn across strict tree branches:

1. **Wave 1 (Parallel Leaf Repairs — Zero Cross-Branch Coupling)**:
   - **Driver Leaf**: Resolve `QA-R1-DRV-001`, `QA-R1-DRV-002`, `QA-R1-DRV-003` in `sehg_core/driver/bus_hal.py` against the authoritative `PhysicsFaultSimulator` interface and `BusHALProtocol`.
   - **Controller Leaf**: Resolve `QA-R1-CTRL-001` (`active_wallbox_phases`) and `QA-R1-CTRL-002` (`HardwareWatchdog` method alignment) in `sehg_core/controller/router.py` against `CommandRouterProtocol`.
   - **Application Leaf**: Resolve `QA-R1-APP-001` (11 `LoadRuleDecision` attribute accesses) in `sehg_core/application/core.py` and verify exact 6-key `SEHGGateway.get_status()` output.
2. **Wave 2 (Cross-Layer Integration Verification)**:
   - **Wiring / Integration**: Verify `QA-R1-WIRE-001` and `QA-R1-WIRE-002` in `sehg_core/__init__.py` pass `mypy --strict` with zero suppressions once Wave 1 leaf fixes merge.

---

## 5. Round 2 Re-Entry Gate Criteria

Before returning to `Lead-QA-Verification` for Round 2 verification:
1. `mypy --strict sehg_core` MUST report **0 errors** (zero `# type: ignore` suppressions introduced to mask Protocol or signature mismatches).
2. Pytest Golden Suite MUST clear the `KeyError: 'active_wallbox_phases'` blocker and report per-test pass/fail telemetry for all 30 tests.
3. Independent Black-Box QA Suite (`tests/test_qa_blackbox.py`) MUST be executed in CI alongside the Golden Suite to verify all external HIL, watchdog, relay, CRC/latency, and 1P/3P dead-time invariants.
