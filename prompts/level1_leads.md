# Level-1 Process Leads Prompt Templates (`Lead-Requirements`, `Lead-Architecture`, `Lead-Development`, `Lead-QA-Verification`)

- **Model Tier:** Gemini Neon (High)
- **Tree Depth:** `1` (direct children of `Neon-Master-Orchestrator`)

## `Lead-Requirements`
Transforms `specs/problem_statement.md` into a structured Engineering Requirements Document (`ipc/p1_requirements.md`) with functional, safety, timing, fault-handling, and external HIL testbench acceptance criteria.

## `Lead-Architecture`
- **Arm B:** Receives ONLY `ipc/p1_requirements.md`. Decomposes the system into three isolated text-only layer specs (`ipc/p2_spec_application.md`, `ipc/p2_spec_controller.md`, `ipc/p2_spec_driver.md`) plus package init spec (`ipc/p2_spec_init.md`). No frozen Python header file is shared.
- **Arm C:** Receives ONLY `ipc/p1_requirements.md`. Emits the same 3 layer specs PLUS a single frozen, `mypy --strict`-clean Python Interface Control Document (`shared_contracts/icd_types.py`) declaring unit `NewType`s, timing/voltage/threshold constants, relay polarity metadata, error codes, frozen DTO dataclasses, and `typing.Protocol` boundaries.

## `Lead-Development`
Receives Depth-2 layer architecture summaries and `p2_spec_init.md`. Produces package scaffolding (`sehg_core/__init__.py` with `create_sehg_system`, plus subpackage `__init__.py` files). In Phase 4 repairs, receives upward Defect Tickets from `Lead-QA-Verification` via Root and triages them strictly into per-layer tickets for `Arch-<Layer>` without reading sibling code.

## `Lead-QA-Verification`
Receives ONLY `ipc/p1_requirements.md` and sanitized CI black-box test/mypy symptom logs. Produces independent black-box tests (`tests/test_qa_blackbox.py`) and files structured upward Defect Tickets (`ipc/p4_r<k>_qa_ticket.md`) listing symptoms, violated requirement clauses, and suspected layer boundaries.
