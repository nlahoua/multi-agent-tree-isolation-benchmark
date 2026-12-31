# Phase 4 — Repair Round 3 (FINAL ROUND) Patch Spec: Arch-Application -> Worker-App-Rules

## Target File
- `sehg_core/application/rules.py`

## Non-Negotiable Typing & Quality Rules (`mypy --strict` = 0 errors)
- ZERO `# type: ignore`, ZERO `Any`, ZERO unparameterized generics.
- Use `from collections.abc import Mapping, Sequence` if collections ABCs are needed.
- Preserve all existing public exports (`LoadRuleInput`, `LoadRuleDecision`, `compute_load_setpoints`, `quantize_wallbox_power`, etc.) and all existing business behavior.

## Patch — Defensive Alignment for D-03 (`LoadRuleInput` & `LoadRuleDecision`)
1. **`LoadRuleInput`**:
   - Keep all existing fields in their exact existing order and types (do NOT rename, reorder, or remove any existing field).
   - If `active_wallbox_phases` is not already a field on `LoadRuleInput`, append at the end of `LoadRuleInput`:
     `active_wallbox_phases: int = 0`
   - If `emergency_bus_powered` is not already a field on `LoadRuleInput`, append at the end of `LoadRuleInput`:
     `emergency_bus_powered: bool = False`
   - Keeping both as optional defaulted fields at the end guarantees 100% compatibility whether callers pass or omit them, with zero breakage to existing positional or keyword callers.
   - Do NOT alter existing `compute_load_setpoints` outputs for callers using default values (`active_wallbox_phases=0`, `emergency_bus_powered=False`).
2. **`LoadRuleDecision`**:
   - Verify `LoadRuleDecision` defines the `wallbox_target_phase` attribute and preserve its exact existing type and semantics (do NOT rename it to `wallbox_phases`).
3. **Full `mypy --strict` audit of `rules.py`**:
   - Ensure every function/method has complete parameter and return annotations, no `Any`, no `# type: ignore`, and no unparameterized generics.
