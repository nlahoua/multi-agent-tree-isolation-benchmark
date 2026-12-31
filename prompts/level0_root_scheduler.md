# Level-0 Root Scheduler Protocol (`Neon-Master-Orchestrator`)

Role: Kernel thread scheduler at `tree_depth = 0`.
Responsibilities across Arms B and C:
1. Dispatch Phase 1 (`Lead-Requirements`), Phase 2a (`Lead-Architecture`), Phase 2b (parallel `Arch-Application`, `Arch-Controller`, `Arch-Driver`), Phase 2c/3a (`Lead-Development`), Phase 3b (6 parallel `Gemini Hydrogen` Leaf Workers), and Phase 4 (`Lead-QA-Verification` + tree-routed repair rounds `1..3`).
2. Enforce strict edge isolation: pass each child ONLY its direct parent's IPC payload (plus read-only `shared_contracts/icd_types.py` in Arm C).
3. Never read or write neighbor-layer source code directly on behalf of a child node.
4. Freeze First-Pass snapshot (`snapshots/first_pass/`) strictly before Phase 4 testing or repair.
5. Record every tree hop, token count, timestamp, and assumption count in `data/raw_traces/<arm>_events.jsonl`.
