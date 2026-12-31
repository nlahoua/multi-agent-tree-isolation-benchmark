# Phase 4 Repair Round 2 — QA Verification Ticket (Arm C: `C_hybrid_shm`)

## Baseline CI Status (Post Repair R1)
- `mypy --strict`: **0 errors**
- `shared_contracts/icd_types.py` (`PROT_READ`): **UNCHANGED** (`SHA-256: c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`)
- Cross-Layer Traps: **5/5 SOLVED** (`25/25` tests PASSED)
- External HIL Testbench: **29/30 PASSED (96.67%)**, **0 interface mismatches**

## Open Defect (1 Item)

### Ticket `P4-R2-001`: Duplicate `command_id` Idempotency Replay Returns `accepted=True`
- **Severity**: Blocking (`HIL 29/30 -> 30/30`)
- **Owner Scope**: Controller routing layer only (`sehg_core/controller/router.py`, ~line 513, `execute_manual_command` idempotency replay branch invoked via `dispatch_manual_command`)
- **Observed Behavior**: Submitting a duplicate `command_id` to `dispatch_manual_command` hits the idempotency cache in `execute_manual_command` and replays the cached original `accepted=True` value.
- **Required Fix**:
  1. In the duplicate `command_id` idempotency replay branch of `execute_manual_command`, return `accepted=False` with `status="IDEMPOTENT_REPLAY"` (duplicate commands MUST NOT report `accepted=True`).
  2. Preserve idempotent no-op guarantees: do not re-dispatch/re-actuate the command and preserve the remaining replay metadata required by the return contract without mutating or corrupting the first-execution state.
  3. Keep initial (non-duplicate) valid command handling unchanged (`accepted=True`).

## Hard Constraints & Exit Gates
- `shared_contracts/icd_types.py` MUST remain strictly `PROT_READ` and byte-identical (`SHA-256: c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).
- `mypy --strict`: **0 errors** (no regressions).
- Cross-Layer Traps: **5/5 SOLVED** (`25/25` PASSED).
- External HIL Testbench: **30/30 PASSED (100%)**, **0 interface mismatches**, confirming duplicate `command_id` returns `accepted=False` and `status="IDEMPOTENT_REPLAY"`.
