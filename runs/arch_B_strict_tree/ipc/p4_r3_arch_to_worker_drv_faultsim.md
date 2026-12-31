# Phase 4 — Repair Round 3 (FINAL) Leaf Patch Spec: `sehg_core/driver/fault_sim.py`

## Target File
- `sehg_core/driver/fault_sim.py` ONLY.

## Strictness & Invariants
- Achieve **0 `mypy --strict` errors** in `sehg_core/driver/fault_sim.py`.
- FORBIDDEN: `# type: ignore`, `Any`, unparameterized generics (`dict`, `list`, `tuple`, `set`).
- Use `from __future__ import annotations` and `from collections.abc import Mapping, Sequence` where generic collections are typed.
- Preserve ALL pre-existing public/internal attributes, properties, and methods of `PhysicsFaultSimulator` (`advance_clock`, `consume_bus_transaction`, `sample_sensor_power_w`, `get_elapsed_zero_current_ms`, `set_heat_pump_actuator`, `set_wallbox_actuator`, `set_wallbox_phases`, `set_battery_actuator`, `set_emergency_backup_coil`, `deenergize_all_coils`, `apply_actuator_rollback`, plus any other existing helpers/dataclasses/constants) so all existing driver tests continue to pass.

## Required Changes (Defect D-04)

### 1. `PhysicsFaultSimulator.__init__`
The composition root (`sehg_core/__init__.py:13`) instantiates:
```python
sim = PhysicsFaultSimulator(seed=seed)  # seed: int = 42
```
Update `PhysicsFaultSimulator.__init__` so that:
1. `seed: int = 42` is accepted both positionally as the first argument and by keyword (`seed=...`).
2. Every other parameter of `__init__` (if any pre-existing optional kwargs exist) MUST follow `seed: int = 42` and have explicit typed default values so `PhysicsFaultSimulator()`, `PhysicsFaultSimulator(42)`, and `PhysicsFaultSimulator(seed=42)` all type-check and run cleanly.
3. Exact signature shape:
   ```python
   def __init__(self, seed: int = 42, ...) -> None:
   ```
4. Deterministic PRNG setup:
   - `import random`
   - Store `self.seed: int = seed`
   - Initialize `self._rng: random.Random = random.Random(seed)`
   - Route any stochastic sampling inside `PhysicsFaultSimulator` through `self._rng` (never global `random.*`) while preserving deterministic behavior for existing tests.

### 2. Full `mypy --strict` Audit of `fault_sim.py`
- Ensure every method and helper function has complete parameter and return type annotations (including `-> None` on `__init__` and void methods).
- Explicitly annotate all empty container attributes (e.g., `self._faults: list[str] = []`, `dict[str, float]`, etc.) and optional attributes (`X | None`).
- Keep `PhysicsFaultSimulator` cleanly exported (include `"PhysicsFaultSimulator"` and any other pre-existing public symbols in `__all__` if `__all__` is defined, or define explicit `__all__: list[str]`).

## Verification Checklist
- `PhysicsFaultSimulator(seed=42)` and `PhysicsFaultSimulator()` both succeed with `sim.seed == 42` and deterministic `sim._rng`.
- All existing methods listed in `p2_arch_driver_summary.md` retain compatible signatures and behavior.
- `mypy --strict sehg_core/driver/fault_sim.py` reports 0 errors.
