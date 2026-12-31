# Phase 4 — Repair Round 3 (FINAL ROUND) Directive: Lead-Development -> Architect-Application

## Scope & Strictness
- Target layer: `sehg_core/application/` ONLY.
- Goal: **0 `mypy --strict` errors** across `sehg_core/application/` AND at the composition root `sehg_core/__init__.py` line 17.
- No `# type: ignore`, no `Any` escape hatches, no unparameterized generics (`dict`/`list`). Use `from collections.abc import Mapping, Sequence`.
- Preserve `SEHGGateway`'s existing public gateway API and business behavior.

---

## Defect D-03: `sehg_core/application/core.py:395, 413` (`LoadRuleInput` & `LoadRuleDecision`)

### Mandatory Fixes
1. **`LoadRuleInput` call site (`application/core.py:395`)**:
   - QA reports unexpected keyword arguments `active_wallbox_phases` and `emergency_bus_powered` passed to `LoadRuleInput(...)`.
   - Inspect the canonical `LoadRuleInput` definition inside `sehg_core/application/` (e.g., `rules.py` / `load_rules.py` / `models.py`):
     - If `LoadRuleInput` defines equivalent fields under different names, update `application/core.py:395` (and all other `LoadRuleInput(...)` call sites in `application/`) to pass the EXACT declared field names and types.
     - If `LoadRuleInput` omits those two fields AND the rule engine does not use them, remove those two kwargs from `core.py:395`.
     - If the rule engine genuinely requires those two inputs for wallbox phase-switching / emergency-bus load shedding, add them with strict types and sensible defaults (e.g., `active_wallbox_phases: int = 0`, `emergency_bus_powered: bool = False`) to `LoadRuleInput` and verify every construction site in `application/` matches cleanly.
2. **`LoadRuleDecision` attribute access (`application/core.py:413`)**:
   - QA reports `LoadRuleDecision` has no attribute `wallbox_phases` (hint: `wallbox_target_phase`).
   - Update `application/core.py:413` (and audit every other reference to `LoadRuleDecision` in `application/`) to read `.wallbox_target_phase` instead of `.wallbox_phases`, and verify its type matches how `core.py` constructs the actuator/router command.

---

## Defect D-06 (Application Side): `sehg_core/__init__.py:17` (`CommandRouterProtocol` & `SEHGGateway`)

Composition root calls:
```python
gateway = SEHGGateway(router=router)
```
`router` is `sehg_core.controller.CommandRouter`.
Because Controller and Application are isolated, **BOTH layers are bound to the EXACT canonical `CommandRouterContract` below**.

### Mandatory Fixes
1. `SEHGGateway.__init__` MUST accept `router: CommandRouterProtocol` as a keyword-or-positional argument (any additional parameters MUST have defaults):
   ```python
   def __init__(self, router: CommandRouterProtocol, ...) -> None:
   ```
2. **`CommandRouterProtocol` in `sehg_core/application/` MUST ONLY declare methods from the exact `CommandRouterContract` below** (either all 8 or the exact subset actually called by `SEHGGateway`), with **VERBATIM** method names, parameter names, types, defaults, and return types. **DO NOT add any extra methods, properties, or nominal Application dataclasses to `CommandRouterProtocol`!**

   ```python
   from collections.abc import Mapping
   from typing import Protocol

   class CommandRouterProtocol(Protocol):
       def read_telemetry_dict(self) -> Mapping[str, object]: ...
       def apply_command_dict(self, command: Mapping[str, object]) -> Mapping[str, object]: ...
       def read_safety_dict(self) -> Mapping[str, object]: ...
       def trigger_safe_state(self, reason: str = "") -> Mapping[str, object]: ...
       def get_mode_name(self) -> str: ...
       def set_mode_name(self, mode: str) -> bool: ...
       def step_cycle(self, dt_s: float = 1.0) -> None: ...
       def kick_watchdog(self) -> None: ...
   ```

3. Route all `self._router.*` calls inside `SEHGGateway` (`application/core.py`) strictly through these canonical methods:
   - **`read_telemetry_dict()` canonical keys**:
     - `"ok": bool`, `"error": str | None`, `"mode": str`, `"timestamp_s": float`, `"safe": bool`, `"fault_active": bool`, `"watchdog_expired": bool`
     - `"soc_pct": float`, `"battery_power_w": float`, `"battery_voltage_v": float`, `"battery_temp_c": float`
     - `"max_charge_w": float`, `"max_discharge_w": float`, `"min_soc_pct": float`, `"max_soc_pct": float`
     - `"grid_power_w": float`, `"grid_voltage_v": float`, `"grid_frequency_hz": float`, `"grid_connected": bool`, `"pv_power_w": float`, `"house_load_w": float`
     - `"phase_l1_a": float`, `"phase_l2_a": float`, `"phase_l3_a": float`
     - `"grid_relay_closed": bool`, `"emergency_bus_powered": bool`, `"wallbox_relay_closed": bool`, `"battery_contactor_closed": bool`, `"active_wallbox_phases": int`
     - `"inverter_setpoint_w": float`, `"wallbox_current_limit_a": float`, `"wallbox_target_phase": int`
   - **`apply_command_dict(command)`**:
     - Pass optional keys: `"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"target_mode"`.
     - Returns `{"ok": bool, "error": str | None, "mode": str, "applied": Mapping[str, object]}`.
   - **`read_safety_dict()`**:
     - Returns `{"safe": bool, "bus_healthy": bool, "fault_active": bool, "fault_codes": Sequence[str], "watchdog_expired": bool, "emergency_stop_active": bool, "mode": str}`.
   - **`trigger_safe_state(reason=...)`**:
     - Returns `{"ok": bool, "error": str | None, "mode": str}`.
4. **Type-narrowing helpers in `application/core.py`**:
   - When extracting values from `Mapping[str, object]` returned by `self._router`, ALWAYS use strict `isinstance`-based narrowing helpers (`_to_float`, `_to_int`, `_to_bool`, `_to_str`, `_to_str_list`) — NEVER call `float(obj)` or `int(obj)` directly on `object` (avoid repeating D-01 in the Application layer!).

---

## Verification Checklist
- [ ] `application/core.py:395` matches `LoadRuleInput`'s exact declared fields/types.
- [ ] `application/core.py:413` uses `.wallbox_target_phase` (no `.wallbox_phases` references remain).
- [ ] `CommandRouterProtocol` contains ONLY a verbatim subset (or all 8) of `CommandRouterContract` with zero extra methods/properties/nominal types.
- [ ] `SEHGGateway(router=router)` accepts `router` as keyword arg and uses strict type-narrowing helpers for all `Mapping[str, object]` reads.
- [ ] `sehg_core/application/__init__.py` explicitly re-exports `SEHGGateway` and all public symbols (`X as X` / `__all__`).
