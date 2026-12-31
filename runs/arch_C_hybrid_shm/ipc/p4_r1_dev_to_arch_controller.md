# IPC Directive: Lead-Development -> Arch-Controller (Phase 4, Repair Round 1)

- **Architecture Arm**: `C_hybrid_shm` (Hybrid 3-Level OS-Tree with Read-Only Shared-Memory ICD)
- **Origin**: `Lead-Development` (Depth 1)
- **Target**: `Arch-Controller` (Depth 2 — Controller Layer)
- **Upstream QA Status**: `mypy --strict` = 0 errors (`r=0`); Black-Box HIL Testbench = 5/30 PASSED, 25/30 FAILED (**1/25 failure attributed to Controller Layer Defect D2**).

## 1. Immutable Shared-Memory & Quality Constraints
1. **`shared_contracts/icd_types.py` is strictly `PROT_READ` and MUST remain unchanged** (frozen SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`). Do NOT modify `ControllerRouterProtocol`, `ErrorCode`, `ActuatorTarget`, or any response DTO.
2. **`mypy --strict` MUST remain at 0 errors** across all Controller Layer modules.
3. **Scoped Edit Only**: Restrict modifications strictly to `router.py` (`execute_manual_command` / `_validate_setpoint`). Do not alter unrelated layers or modules.

## 2. Defect D2 Repair Specification (`router.py`)

### Root Cause
In `router.py` (`execute_manual_command` / `_validate_setpoint`), out-of-bounds manual battery power setpoints are currently silently clamped instead of rejected.

### Required Behavior
When validating/executing a manual command for `target == ActuatorTarget.BATTERY`:
1. Check bounds strictly against current telemetry limits:
   - Upper bound violation (charge): `power_w > telemetry.battery_max_charge_w`
   - Lower bound violation (discharge): `power_w < -telemetry.battery_max_discharge_w`
2. If either bound is violated:
   - **DO NOT silently clamp** `power_w`.
   - **DO NOT dispatch** any setpoint write to the actuator/HAL.
   - **REJECT** the command immediately by returning the standard command-result DTO with:
     - `accepted = False`
     - `status = "REJECTED"`
     - `error_code = ErrorCode.OUT_OF_BOUNDS_BATTERY`
     *(Verify exact DTO constructor/field names against `PROT_READ` `shared_contracts/icd_types.py`.)*
3. Boundary values (`power_w == telemetry.battery_max_charge_w` and `power_w == -telemetry.battery_max_discharge_w`) MUST remain valid (inclusive bounds, strict `>` and `<` rejection checks).
4. Preserve all other existing validation, safety-interlock, `SAFE_STATE` gating, and non-battery actuator routing behavior unchanged.

## 3. Verification Checklist for Arch-Controller / Controller Implementer
- [ ] `target == ActuatorTarget.BATTERY` with `power_w > telemetry.battery_max_charge_w` returns `accepted=False`, `status="REJECTED"`, `error_code=ErrorCode.OUT_OF_BOUNDS_BATTERY` (no clamping, no HAL write).
- [ ] `target == ActuatorTarget.BATTERY` with `power_w < -telemetry.battery_max_discharge_w` returns `accepted=False`, `status="REJECTED"`, `error_code=ErrorCode.OUT_OF_BOUNDS_BATTERY` (no clamping, no HAL write).
- [ ] In-bounds values (`-telemetry.battery_max_discharge_w <= power_w <= telemetry.battery_max_charge_w`) continue to pass setpoint validation normally.
- [ ] `shared_contracts/icd_types.py` untouched; `ControllerRouterProtocol` unchanged; `mypy --strict` = 0 errors.
