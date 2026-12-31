# IPC Directive: Lead-Development -> Arch-Controller (Phase 4, Repair Round 2)

- **Architecture Arm:** `C_hybrid_shm` (Hybrid 3-Level OS-Tree with `PROT_READ` Shared-Memory ICD)
- **From:** `Lead-Development` (Depth 1)
- **To:** `Arch-Controller` (Depth 2)
- **Ticket ID:** `P4-R2-001`
- **Priority:** P0 (Final remaining failure: 29/30 -> 30/30)

## 1. Defect Summary
In `sehg_core/controller/router.py`, inside `execute_manual_command`, the duplicate `command_id` idempotency replay branch (~line 513) currently returns `"accepted": cached["accepted"]`, which evaluates to `True` on replayed commands.

## 2. Required Surgical Change
Modify **only** `sehg_core/controller/router.py` in `execute_manual_command`'s duplicate `command_id` idempotency replay branch (~line 513):

1. Set `"accepted": False`.
2. Set `"status": ManualCommandStatus.IDEMPOTENT_REPLAY.value` (imported verbatim from `shared_contracts.icd_types`).
3. Set `"reason": cached["reason"] if cached["reason"] is not None else "Duplicate command_id"` (preserving an existing non-`None` cached reason, or defaulting to `"Duplicate command_id"` when `cached["reason"]` is `None`).
4. Preserve all other existing response fields required by the return contract without mutating the stored cache entry in place.

## 3. Non-Negotiable Invariants & Constraints
- **Zero Re-Actuation:** Duplicate `command_id` replays must short-circuit before any actuator/hardware dispatch or state mutation.
- **Zero Rate-Limit Slot Consumption:** Idempotency lookup and replay return must execute before consuming any rate-limiter quota/slot.
- **Immutable Shared Memory (`PROT_READ`):** `shared_contracts/icd_types.py` MUST NOT be modified. Import `ManualCommandStatus` and all shared types verbatim from `shared_contracts.icd_types`.
- **Static Typing:** `mypy --strict` must pass with 0 errors.
- **Minimal Blast Radius:** Do not alter any other branch, handler, or module outside the duplicate `command_id` replay path in `sehg_core/controller/router.py` so the 29 currently passing tests remain green.

## 4. Verification Criteria
- Duplicate `command_id` call to `execute_manual_command` returns:
  - `"accepted": False`
  - `"status": ManualCommandStatus.IDEMPOTENT_REPLAY.value`
  - `"reason": cached["reason"]` when non-`None`, else `"Duplicate command_id"`
- No re-actuation occurs and no rate-limit slot is consumed on replay.
- `mypy --strict` reports 0 errors.
- Full verification suite reaches 30/30 passing with `shared_contracts/icd_types.py` byte-for-byte unchanged.

## 5. Required Return Artifact
Route this ticket to your controller leaf implementer and return the patched `sehg_core/controller/router.py` wrapped in exact `=== FILE: sehg_core/controller/router.py ===` ... `=== END_FILE ===` delimiters plus `=== EXPLICIT_ASSUMPTIONS ===` ... `=== END_ASSUMPTIONS ===`.
