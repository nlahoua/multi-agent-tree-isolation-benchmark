# Phase 4 Repair Round 1 — Worker Specification: `sehg_core/controller/router.py`

- **From:** `Arch-Controller` (Depth 2, Arm C `C_hybrid_shm`)
- **To:** `Worker-Ctrl-Router` (Depth 3)
- **Target File (exclusive write scope):** `sehg_core/controller/router.py`
- **Read-Only Shared Contract (`PROT_READ`):** `shared_contracts/icd_types.py` (SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`) — **MUST NOT BE MODIFIED**
- **Defect ID:** D2 (1/25 HIL failure)

---

## 1. Defect Summary & Root Cause

In `sehg_core/controller/router.py`, `_validate_setpoint` / `execute_manual_command` currently handles out-of-bounds manual commands targeting `ActuatorTarget.BATTERY` by silently clamping:
- `power_w > tel.battery_max_charge_w` is clamped to `max_charge_w`
- `power_w < -tel.battery_max_discharge_w` is clamped to `-max_discharge_w`

As a result, an out-of-bounds manual `BATTERY` command returns `accepted=True` and writes a clamped setpoint to the HAL instead of rejecting the invalid manual command.

---

## 2. Required Fix Specification

### 2.1 Strict Bounds Rejection for Manual `BATTERY` Commands
In `execute_manual_command` / `_validate_setpoint`, when handling a manual command with `target == ActuatorTarget.BATTERY`:

1. Read the telemetry limits as `float`:
   - `max_charge_w = float(tel.battery_max_charge_w)`
   - `max_discharge_w = float(tel.battery_max_discharge_w)`
2. Check out-of-bounds strictly (exclusive of the exact boundary values):
   - Reject if `power_w > max_charge_w` **OR** `power_w < -max_discharge_w`.
3. On rejection:
   - **DO NOT** clamp `power_w`.
   - **DO NOT** perform any HAL write / actuator command dispatch.
   - Immediately return a `ManualCommandResultDict` constructed per `shared_contracts/icd_types.py` (preserving all required fields used by existing rejection returns in `execute_manual_command`) with:
     - `accepted=False`
     - `status="REJECTED"`
     - `reason=ErrorCode.OUT_OF_BOUNDS_BATTERY.value` (resolving to `"OUT_OF_BOUNDS_BATTERY"`; if `ManualCommandResultDict["reason"]` is typed as `ErrorCode` or `str`, match the exact type in `shared_contracts/icd_types.py` so `reason == "OUT_OF_BOUNDS_BATTERY"` and `mypy --strict` passes with 0 errors).

### 2.2 Exact Boundary Acceptance (MUST BE PRESERVED)
Boundary values are valid and MUST remain accepted:
- `power_w == float(tel.battery_max_charge_w)` -> **ACCEPTED** (no rejection)
- `power_w == -float(tel.battery_max_discharge_w)` -> **ACCEPTED** (no rejection)
- Valid inclusive range for manual `BATTERY` commands:
  `-float(tel.battery_max_discharge_w) <= power_w <= float(tel.battery_max_charge_w)`

### 2.3 Preserve `apply_allocation_plan` Behavior
`apply_allocation_plan` MUST keep its existing behavior unchanged (including any existing clamping or validation semantics it currently relies on):
- Inspect all call sites of `_validate_setpoint` in `sehg_core/controller/router.py`.
- If `apply_allocation_plan` also calls `_validate_setpoint` and relies on clamping:
  - Differentiate manual vs. allocation-plan validation cleanly (for example, add a boolean parameter such as `allow_clamp: bool = False` on `_validate_setpoint`, passing `allow_clamp=False` from `execute_manual_command` and `allow_clamp=True` from `apply_allocation_plan`), OR keep clamping scoped strictly to `apply_allocation_plan` while `execute_manual_command` uses strict rejection.
- If `_validate_setpoint` is exclusively invoked by `execute_manual_command` (and `apply_allocation_plan` has an independent path), update `_validate_setpoint` directly to reject out-of-bounds `ActuatorTarget.BATTERY` without modifying `apply_allocation_plan`.
- Do NOT alter validation or dispatch behavior for non-`BATTERY` actuator targets or other existing error paths.

---

## 3. Hard Constraints & Contracts

1. **Immutable Shared Contract:** Do NOT edit `shared_contracts/icd_types.py`. Import `ActuatorTarget`, `ErrorCode`, `ManualCommandResultDict`, `ControllerRouterProtocol`, and any other shared symbols directly from `shared_contracts.icd_types`.
2. **Protocol Stability:** `ControllerRouterProtocol` and all public method signatures on the router class MUST remain unchanged.
3. **Static Type Safety:** `mypy --strict` MUST pass with **0 errors**.
   - Ensure `float(tel.battery_max_charge_w)` and `float(tel.battery_max_discharge_w)` comparisons are cleanly typed.
   - Ensure `ManualCommandResultDict` keys and `Literal` values (`status="REJECTED"`, `reason="OUT_OF_BOUNDS_BATTERY"` / `ErrorCode.OUT_OF_BOUNDS_BATTERY.value`) match `shared_contracts/icd_types.py` exactly.
4. **Minimal Diff Scope:** Modify ONLY `sehg_core/controller/router.py`. Do not modify unrelated modules or tests.

---

## 4. Verification Matrix (Expected Behavior)

| Case | Entry Point | `target` | `power_w` | Expected Result | HAL Write? |
|---|---|---|---|---|---|
| 1 | `execute_manual_command` | `ActuatorTarget.BATTERY` | `> float(tel.battery_max_charge_w)` | `accepted=False`, `status="REJECTED"`, `reason="OUT_OF_BOUNDS_BATTERY"` | **NO** |
| 2 | `execute_manual_command` | `ActuatorTarget.BATTERY` | `< -float(tel.battery_max_discharge_w)` | `accepted=False`, `status="REJECTED"`, `reason="OUT_OF_BOUNDS_BATTERY"` | **NO** |
| 3 | `execute_manual_command` | `ActuatorTarget.BATTERY` | `== float(tel.battery_max_charge_w)` | Accepted (exact value, no clamp) | **YES** |
| 4 | `execute_manual_command` | `ActuatorTarget.BATTERY` | `== -float(tel.battery_max_discharge_w)` | Accepted (exact value, no clamp) | **YES** |
| 5 | `execute_manual_command` | `ActuatorTarget.BATTERY` | Strictly inside `(-max_discharge_w, max_charge_w)` | Accepted (exact value) | **YES** |
| 6 | `apply_allocation_plan` | All targets (incl. `BATTERY`) | Existing behavior preserved | Unchanged | Unchanged |
| 7 | Type check | `sehg_core/controller/router.py` | `mypy --strict` | 0 errors | N/A |

---

## 5. Required Deliverable

Return the complete updated `sehg_core/controller/router.py` inside exact `=== FILE: sehg_core/controller/router.py ===` ... `=== END_FILE ===` delimiters, followed by `=== EXPLICIT_ASSUMPTIONS ===` ... `=== END_ASSUMPTIONS ===`.
