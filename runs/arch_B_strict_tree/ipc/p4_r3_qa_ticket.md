# QA Defect Ticket — Phase 4, Repair Round 3 (FINAL ROUND)

- **Arm**: `B_strict_tree`
- **Author**: `Lead-QA-Verification` (Depth 1)
- **Trigger**: Post-Round 2 CI regression — `mypy --strict --python-version 3.12 sehg_core` regressed from **1 -> 20 errors**, and `pytest` is blocked at **0/30 passed**.
- **Objective**: Drive `mypy --strict --python-version 3.12 sehg_core` to **0 errors** and `pytest` to **30/30 passed** in a single coordinated bottom-up contract reconciliation pass.

---

## 1. Root Cause Summary

Round 2 edits introduced **uncoordinated cross-layer contract drift** across all four stack boundaries (`driver` -> `controller` -> `application` -> `sehg_core` root):
1. **Untyped `object` coercion** in `sehg_core/controller/router.py` (2 errors).
2. **Removed/relocated/unexported public register & telemetry types** in `sehg_core/controller/router.py` breaking `sehg_core/controller/__init__.py` (10 errors).
3. **Field-name divergence** between `sehg_core/application/core.py` and `LoadRuleInput` / `LoadRuleDecision` (3 errors).
4. **Cascading Protocol vs. Concrete-Class & Constructor drift** exposed at the composition root `sehg_core/__init__.py:13-17` across `PhysicsFaultSimulator`, `BusHAL`, `HardwareWatchdog`, `CommandRouter`, and `SEHGGateway` (5 errors), which also blocks `pytest` (0/30) at wiring/instantiation time.

---

## 2. Concrete Defect Breakdown (All 20 `mypy --strict` Errors)

### D-01: Untyped `object` passed to `float()` in `CommandRouter` [Errors 1–2]
- **Locations**:
  - `sehg_core/controller/router.py:422` (`[arg-type]`)
  - `sehg_core/controller/router.py:448` (`[arg-type]`)
- **Symptom**: `Argument 1 to "float" has incompatible type "object"; expected "str | Buffer | SupportsFloat | SupportsIndex"`.
- **Root Cause**: Values read from a loosely typed container/attribute (`object`) are passed directly to `float(...)` without type narrowing or typed schema extraction.
- **Required Fix**:
  - Prefer reading from a strongly typed dataclass/TypedDict field already typed as `float | int`.
  - If dynamic `object` extraction is unavoidable, introduce a strict narrowing helper (e.g., `_coerce_float(value: object, name: str) -> float`) checking `isinstance(value, (int, float)) and not isinstance(value, bool)` (and `str` only if stringified numeric payloads are part of the contract), raising `TypeError`/`ValueError` otherwise.
  - Forbidden: `# type: ignore` or `cast(Any, ...)`.

### D-02: Missing 10 Re-Exported Types on `sehg_core.controller.router` [Errors 3–12]
- **Location**: `sehg_core/controller/__init__.py:1`
- **Missing Attributes on `sehg_core.controller.router`** (exact 10 symbols):
  1. `ActuatorRegisterSnapshot`
  2. `BMSLimitsRegisters`
  3. `BMSRegisters`
  4. `BusSafetyStatusResult`
  5. `BusTelemetryResult`
  6. `BusWriteResult`
  7. `ControllerMode`
  8. `ControllerTelemetry`
  9. `MeterRegisters`
  10. `RelayStatusRegisters`
- **Root Cause**: `sehg_core/controller/__init__.py` imports these 10 symbols from `sehg_core.controller.router`, but Round 2 removed, renamed, moved, or implicitly imported them without explicit re-export under `mypy --strict` (`--no-implicit-reexport`).
- **Required Fix**:
  - Establish a **single canonical definition** for each of the 10 symbols (do NOT duplicate class definitions across modules, which causes nominal type mismatches in D-04/D-05/D-06).
  - Ensure all 10 exact symbol names are either defined in `sehg_core/controller/router.py` or explicitly re-exported there using `from <canonical_module> import Symbol as Symbol` and listed in `router.__all__`.
  - Ensure `sehg_core/controller/__init__.py` uses explicit re-exports (`Symbol as Symbol`) and lists them in `__all__`.

### D-03: `LoadRuleInput` / `LoadRuleDecision` Field-Name Mismatch in Application Core [Errors 13–15]
- **Locations**:
  - `sehg_core/application/core.py:395` (`[call-arg]`): Unexpected keyword arguments `active_wallbox_phases`, `emergency_bus_powered` for `LoadRuleInput`.
  - `sehg_core/application/core.py:413` (`[attr-defined]`): `LoadRuleDecision` has no attribute `wallbox_phases` (mypy hint: `wallbox_target_phase`).
- **Root Cause**: `sehg_core/application/core.py` and the load-rules module diverged on dataclass field names during Round 2.
- **Required Fix**:
  - Reconcile `LoadRuleInput` and `LoadRuleDecision` against the canonical architecture spec and the 30-test `pytest` suite (check which names tests assert on!).
  - For `LoadRuleInput`: either update `core.py:395` to pass the canonical field names defined on `LoadRuleInput` OR restore `active_wallbox_phases` and `emergency_bus_powered` on `LoadRuleInput` (and consume them in the rule engine — never add dead/ignored fields).
  - For `LoadRuleDecision`: unify `wallbox_phases` vs `wallbox_target_phase` across `LoadRuleDecision`, `core.py:413`, and any callers/tests so every reference uses the exact same attribute name and phase type.

### D-04: `PhysicsFaultSimulator` Constructor `seed` & `BusHAL` Protocol Mismatch [Errors 16–17]
- **Locations**:
  - `sehg_core/__init__.py:13` (`[call-arg]`): Unexpected keyword argument `seed` for `PhysicsFaultSimulator`.
  - `sehg_core/__init__.py:14` (`[arg-type]`): Argument 1 to `BusHAL` incompatible (`sehg_core.driver.fault_sim.PhysicsFaultSimulator` vs local `sehg_core.driver.bus_hal.PhysicsFaultSimulator` Protocol).
- **Root Cause**:
  - `sehg_core.driver.fault_sim.PhysicsFaultSimulator.__init__` does not accept `seed` despite `sehg_core/__init__.py:13` passing `seed=...` (required for deterministic testing/simulation).
  - `sehg_core/driver/bus_hal.py` defines a local Protocol also named `PhysicsFaultSimulator` whose method names, parameter names/types, optional defaults, or return types do not structurally match the concrete `sehg_core.driver.fault_sim.PhysicsFaultSimulator`.
- **Required Fix**:
  - Restore/add `seed: int | None = None` (or align with canonical signature used by `sehg_core/__init__.py` and tests) on `sehg_core.driver.fault_sim.PhysicsFaultSimulator.__init__` and wire it into the simulator's RNG (`random.Random(seed)`).
  - Align every method signature (names, parameter names, positional/keyword compatibility, argument types, return types, properties) between `sehg_core.driver.fault_sim.PhysicsFaultSimulator` and the Protocol in `sehg_core/driver/bus_hal.py` (consider renaming the Protocol to `PhysicsFaultSimulatorProtocol` if no external code imports `bus_hal.PhysicsFaultSimulator` directly, or keep the name if exported, while ensuring exact structural conformance).

### D-05: `CommandRouter` Constructor Protocol Mismatches (`BusHAL` & `HardwareWatchdog`) [Errors 18–19]
- **Locations**:
  - `sehg_core/__init__.py:16` (`[arg-type]`): Argument `hal` to `CommandRouter` incompatible (`BusHAL` vs `BusHALProtocol`).
  - `sehg_core/__init__.py:16` (`[arg-type]`): Argument `watchdog` to `CommandRouter` incompatible (`HardwareWatchdog` vs `WatchdogProtocol | None`).
- **Root Cause**:
  - Concrete `BusHAL` does not structurally conform to `BusHALProtocol` expected by `CommandRouter.__init__` (mismatched method names, arg names/types, return DTO types, or exception/result wrappers).
  - Concrete `HardwareWatchdog` does not structurally conform to `WatchdogProtocol` expected by `CommandRouter.__init__` (mismatched method/property names or signatures, e.g., kick/feed/check/status/timeout).
- **Required Fix**:
  - Diff every method/property on `BusHAL` against `BusHALProtocol`, and every method/property on `HardwareWatchdog` against `WatchdogProtocol`.
  - Pay special attention to:
    - Parameter names (in `mypy --strict`, Protocol parameters that are not positional-only `/` require matching names on concrete implementations).
    - Return types referencing duplicate/drifted DTO classes (resolve via D-02 single source of truth).
    - Contravariance/invariance of mutable containers (`dict`, `list`) vs read-only `Mapping`/`Sequence`.
  - Converge both concrete classes and Protocols onto the single canonical contract verified by tests.

### D-06: `SEHGGateway` Constructor Protocol Mismatch (`CommandRouter`) [Error 20]
- **Location**:
  - `sehg_core/__init__.py:17` (`[arg-type]`): Argument `router` to `SEHGGateway` incompatible (`CommandRouter` vs `CommandRouterProtocol`).
- **Root Cause**: Concrete `CommandRouter` does not structurally conform to `CommandRouterProtocol` expected by `SEHGGateway.__init__` (method signature or telemetry/result DTO type drift, tightly coupled to D-02).
- **Required Fix**:
  - Diff every method/property on `CommandRouter` against `CommandRouterProtocol` in `sehg_core/application/core.py` (or its protocol module).
  - Ensure both sides import the exact same canonical DTO/register/telemetry/mode types (D-02) and match exact parameter names, defaults, and return types.

---

## 3. Mandatory Bottom-Up Repair Order (Preventing Circular Drift)

Execute Round 3 repairs strictly bottom-up so upper layers consume finalized lower-layer contracts:

1. **Step 1 — Shared Types & Driver Layer** (`sehg_core/driver/fault_sim.py`, `sehg_core/driver/bus_hal.py`, watchdog module):
   - Fix D-04 (`seed` parameter + `PhysicsFaultSimulator` <-> `bus_hal` Protocol conformance).
   - Finalize `BusHAL` and `HardwareWatchdog` public method signatures and shared register/result DTOs.
2. **Step 2 — Controller Layer** (`sehg_core/controller/router.py`, `sehg_core/controller/__init__.py`):
   - Fix D-01 (type-narrow lines 422 & 448 before `float()`).
   - Fix D-02 (single-source-of-truth definitions + explicit re-exports of all 10 symbols in `router.py` and `controller/__init__.py`).
   - Fix D-05 (`BusHALProtocol` and `WatchdogProtocol` aligned 1:1 with `BusHAL` and `HardwareWatchdog`).
3. **Step 3 — Application Layer** (`sehg_core/application/core.py` and load-rules module):
   - Fix D-03 (`LoadRuleInput` & `LoadRuleDecision` field alignment).
   - Fix D-06 (`CommandRouterProtocol` aligned 1:1 with `CommandRouter`).
4. **Step 4 — Composition Root** (`sehg_core/__init__.py`):
   - Verify lines 13–17 instantiate `PhysicsFaultSimulator`, `BusHAL`, `HardwareWatchdog`, `CommandRouter`, and `SEHGGateway` cleanly with zero signature or Protocol errors.

---

## 4. Final-Round Acceptance Gates & Guardrails

- **Gate 1 (Static Typing)**: `mypy --strict --python-version 3.12 sehg_core` MUST report **Success: no issues found (0 errors)**.
- **Gate 2 (Test Suite)**: `pytest` MUST pass **30/30** tests with zero skips, zero errors, and zero xfails.
- **Strict Guardrails**:
  - **NO** `# type: ignore`, `Any` escape hatches, or `cast(...)` workarounds to silence mypy errors.
  - **NO** duplicate dataclass/Enum definitions for the same domain DTO across layers (always import from one canonical module and explicitly re-export via `X as X` where needed).
  - **NO** weakening of `mypy --strict` configuration or test assertions.
