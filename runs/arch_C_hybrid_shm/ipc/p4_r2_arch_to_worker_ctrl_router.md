# IPC Directive: Arch-Controller -> Worker-Ctrl-Router (P4-R2-001)

- **Architecture Arm:** `C_hybrid_shm`
- **Phase / Round:** Phase 4, Repair Round 2
- **Task ID:** `P4-R2-001`
- **From:** `Arch-Controller` (Depth 2)
- **To:** `Worker-Ctrl-Router` (Depth 3)
- **Shared Memory Constraint:** `shared_contracts/icd_types.py` is `PROT_READ` immutable and MUST NOT be modified. Keep using `ManualCommandStatus` imported verbatim from `shared_contracts.icd_types`.

## Target File
- `sehg_core/controller/router.py`

## Target Function & Branch
- Function: `execute_manual_command`
- Branch: duplicate `command_id` idempotency replay branch

## Surgical Patch Specification
In `sehg_core/controller/router.py`, inside `execute_manual_command`'s duplicate `command_id` idempotency replay return payload ONLY:
1. Change `"accepted": cached["accepted"]` to `"accepted": False`.
2. Keep `"status": ManualCommandStatus.IDEMPOTENT_REPLAY.value` unchanged.
3. Set `"reason": cached["reason"] if cached["reason"] is not None else "Duplicate command_id"`.

## Strict Non-Regression / Scope Constraints
- Do NOT touch any other line in `sehg_core/controller/router.py`.
- Do NOT modify `shared_contracts/icd_types.py` or any other file.
- Return the updated `sehg_core/controller/router.py` verbatim in the required `=== FILE: sehg_core/controller/router.py ===` delimiter block.
