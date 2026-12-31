# Phase 4 — Repair Round 3 (FINAL ROUND) Patch Spec: Arch-Application -> Worker-App-Core

## Target Files
- `sehg_core/application/core.py`
- `sehg_core/application/__init__.py`

## Non-Negotiable Typing & Quality Rules (`mypy --strict` = 0 errors)
- ZERO `# type: ignore`, ZERO `Any`, ZERO unparameterized generics (`dict`, `list`, `tuple`, `set`, `Mapping`, `Sequence`, `Callable`).
- Import `Mapping, Sequence` from `collections.abc` and `Protocol` from `typing`.
- Every function, method (including `__init__`), and helper MUST have full parameter and return type annotations.
- Do NOT import anything from `sehg_core.middleware`, `sehg_core.drivers`, or `sehg_core.hal`.
- Preserve `SEHGGateway`'s existing public method names, signatures (other than typing `router: CommandRouterProtocol`), return types, and business behavior.

---

## Patch 1 — Fix D-03 in `sehg_core/application/core.py` (lines ~395 and ~413)
Note: You cannot see `rules.py`, so follow these exact rules to guarantee alignment with `rules.py`:
1. **`LoadRuleInput(...)` call site (around line 395, and any other `LoadRuleInput(...)` calls in `core.py`)**:
   - Remove the unexpected keyword arguments `active_wallbox_phases` and `emergency_bus_powered` from the `LoadRuleInput(...)` constructor call.
   - Keep all other existing keyword arguments passed to `LoadRuleInput(...)` intact (they already match `rules.py`).
   - If local variables `active_wallbox_phases` or `emergency_bus_powered` are still used elsewhere in the method (e.g., for status dicts, telemetry snapshots, or relay/safety checks), keep those local variables; only remove them from `LoadRuleInput(...)`.
2. **`LoadRuleDecision` attribute access (around line 413, and any other `LoadRuleDecision` accesses in `core.py`)**:
   - Replace `.wallbox_phases` with `.wallbox_target_phase`.
   - When placing `decision.wallbox_target_phase` into the command dictionary for `apply_command_dict(...)`, pass it directly under the canonical key `"wallbox_target_phase": decision.wallbox_target_phase` (in a `dict[str, object]`).
   - Do NOT force an unnecessary concrete local annotation (`: int` or `: str`) on a local variable holding `decision.wallbox_target_phase`. If an existing gateway return dataclass field or helper strictly requires `int`, narrow safely via `_to_int(decision.wallbox_target_phase, 0)` (or `_to_str(...)` if strictly `str`) so `core.py` type-checks regardless of `LoadRuleDecision.wallbox_target_phase`'s exact concrete type.

---

## Patch 2 — Fix D-06 in `sehg_core/application/core.py` (`CommandRouterProtocol` & `SEHGGateway`)
1. **Replace `CommandRouterProtocol` with the EXACT verbatim `CommandRouterContract` (all 8 methods, ZERO extra methods, ZERO properties, ZERO attributes, ZERO nominal types)**:
   ```python
   from collections.abc import Mapping, Sequence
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
   - Parameter names (`command`, `reason`, `mode`, `dt_s`), default values (`reason: str = ""`, `dt_s: float = 1.0`), parameter types, and return types MUST match verbatim so `sehg_core/__init__.py:17` passes structural subtyping under `mypy --strict`.

2. **Type `SEHGGateway.__init__`**:
   - Signature: `def __init__(self, router: CommandRouterProtocol, ...) -> None:` (preserving any existing optional parameters and defaults after `router`).
   - Store `self._router: CommandRouterProtocol = router`.

3. **Route ALL `self._router.*` calls exclusively through the 8 canonical methods and canonical payload keys**:
   - `self._router.read_telemetry_dict()` -> `Mapping[str, object]` with keys:
     `"ok"`, `"error"`, `"mode"`, `"timestamp_s"`, `"safe"`, `"fault_active"`, `"watchdog_expired"`, `"soc_pct"`, `"battery_power_w"`, `"battery_voltage_v"`, `"battery_temp_c"`, `"max_charge_w"`, `"max_discharge_w"`, `"min_soc_pct"`, `"max_soc_pct"`, `"grid_power_w"`, `"grid_voltage_v"`, `"grid_frequency_hz"`, `"grid_connected"`, `"pv_power_w"`, `"house_load_w"`, `"phase_l1_a"`, `"phase_l2_a"`, `"phase_l3_a"`, `"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"active_wallbox_phases"`, `"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`.
   - `self._router.apply_command_dict(command)` where `command: dict[str, object]` uses ONLY optional keys:
     `"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"target_mode"`;
     returns `Mapping[str, object]` with keys: `"ok"` (`bool`), `"error"` (`str | None`), `"mode"` (`str`), `"applied"` (`Mapping[str, object]`).
   - `self._router.read_safety_dict()` -> returns `Mapping[str, object]` with keys:
     `"safe"` (`bool`), `"bus_healthy"` (`bool`), `"fault_active"` (`bool`), `"fault_codes"` (`Sequence[str]`), `"watchdog_expired"` (`bool`), `"emergency_stop_active"` (`bool`), `"mode"` (`str`).
   - `self._router.trigger_safe_state(reason=...)` -> returns `Mapping[str, object]` with keys:
     `"ok"` (`bool`), `"error"` (`str | None`), `"mode"` (`str`).
   - `self._router.get_mode_name()` -> `str`.
   - `self._router.set_mode_name(mode)` -> `bool`.
   - `self._router.step_cycle(dt_s)` -> `None`.
   - `self._router.kick_watchdog()` -> `None`.
   - Remove/replace ANY non-canonical `self._router.*` method calls or attribute accesses.

4. **Strict `isinstance`-based narrowing helpers (module-private in `core.py`)**:
   Define and use these exact helpers to narrow `object` values extracted from `Mapping[str, object]` (avoiding `Any` and `--warn-return-any`):
   ```python
   def _to_float(value: object, default: float = 0.0) -> float:
       if isinstance(value, bool):
           return default
       if isinstance(value, (int, float)):
           return float(value)
       if isinstance(value, str):
           try:
               return float(value)
           except ValueError:
               return default
       return default


   def _to_int(value: object, default: int = 0) -> int:
       if isinstance(value, bool):
           return default
       if isinstance(value, int):
           return value
       if isinstance(value, float):
           return int(value)
       if isinstance(value, str):
           try:
               return int(value)
           except ValueError:
               return default
       return default


   def _to_bool(value: object, default: bool = False) -> bool:
       if isinstance(value, bool):
           return value
       if isinstance(value, (int, float)):
           return bool(value)
       if isinstance(value, str):
           lowered = value.strip().lower()
           if lowered in {"1", "true", "yes", "on"}:
               return True
           if lowered in {"0", "false", "no", "off", ""}:
               return False
       return default


   def _to_str(value: object, default: str = "") -> str:
       if isinstance(value, str):
           return value
       if value is None:
           return default
       return str(value)


   def _to_optional_str(value: object) -> str | None:
       if value is None:
           return None
       if isinstance(value, str):
           return value
       return str(value)


   def _to_str_list(value: object) -> list[str]:
       result: list[str] = []
       if isinstance(value, str):
           result.append(value)
           return result
       if isinstance(value, Sequence):
           for item in value:
               result.append(str(item))
       return result


   def _to_object_dict(value: object) -> dict[str, object]:
       result: dict[str, object] = {}
       if isinstance(value, Mapping):
           for k, v in value.items():
               result[str(k)] = v
       return result
   ```

---

## Patch 3 — Explicit Re-Exports in `sehg_core/application/__init__.py`
- Under `mypy --strict` (`--no-implicit-reexport`), every symbol re-exported by `sehg_core/application/__init__.py` MUST use explicit `X as X` import aliasing AND be listed in `__all__: list[str]`.
- Keep all existing public exports from `.core` and `.rules`, and ensure at minimum `CommandRouterProtocol as CommandRouterProtocol`, `SEHGGateway as SEHGGateway`, `LoadRuleInput as LoadRuleInput`, `LoadRuleDecision as LoadRuleDecision`, `compute_load_setpoints as compute_load_setpoints`, and `quantize_wallbox_power as quantize_wallbox_power` (plus any other public symbols already exported in `application/__init__.py`) are explicitly aliased (`X as X`) and included in `__all__`.
