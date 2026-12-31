# Phase 4 — Repair Round 3 (FINAL) Leaf Patch Spec: `sehg_core/driver/bus_hal.py` & `sehg_core/driver/__init__.py`

## Target Files
- `sehg_core/driver/bus_hal.py`
- `sehg_core/driver/__init__.py`

## Strictness & Invariants
- Achieve **0 `mypy --strict` errors** across `sehg_core/driver/` AND at composition root `sehg_core/__init__.py:13-16`.
- FORBIDDEN: `# type: ignore`, `Any`, unparameterized generics (`dict`, `list`, `tuple`, `set`).
- Use `from __future__ import annotations` and `from collections.abc import Mapping, Sequence`.
- Preserve ALL pre-existing public/internal `BusHAL` methods, behavior, and all 8 `TypedDict`s (`MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult`) so existing driver tests continue to pass.

---

## Patch 1: `sehg_core/driver/bus_hal.py`

### 1. Fix Defect D-04 (`BusHAL.__init__` & Concrete `PhysicsFaultSimulator`)
Composition root (`sehg_core/__init__.py:13-14`) calls:
```python
sim = PhysicsFaultSimulator(seed=seed)
hal = BusHAL(sim)
```
- **REMOVE** any incompatible local `class PhysicsFaultSimulator(Protocol): ...` from `bus_hal.py`.
- Import the concrete simulator directly:
  ```python
  from .fault_sim import PhysicsFaultSimulator
  ```
- Update `BusHAL.__init__` signature:
  ```python
  def __init__(self, fault_sim: PhysicsFaultSimulator, ...) -> None:
  ```
  - `fault_sim: PhysicsFaultSimulator` MUST be the first parameter.
  - Any pre-existing extra parameters MUST have typed defaults so `BusHAL(sim)` works with 1 argument.
  - Store `self._fault_sim: PhysicsFaultSimulator = fault_sim` (preserve any existing attribute name alias if tests inspect it).
  - Verify every attribute/method access on `self._fault_sim` matches the concrete `PhysicsFaultSimulator` in `sehg_core/driver/fault_sim.py` (`advance_clock`, `consume_bus_transaction`, `sample_sensor_power_w`, `get_elapsed_zero_current_ms`, `set_heat_pump_actuator`, `set_wallbox_actuator`, `set_wallbox_phases`, `set_battery_actuator`, `set_emergency_backup_coil`, `deenergize_all_coils`, `apply_actuator_rollback`, `seed`).
- Initialize internal typed state needed for canonical `BusHALContract` methods (without breaking pre-existing state):
  - `self._sim_time_ms: int = 0`
  - `self._registers: dict[tuple[int, int], int] = {}`
  - `self._comm_errors: int = 0`
  - `self._bus_healthy: bool = True`
  - `self._emergency_stop_active: bool = False`
  - `self._active_fault_codes: list[str] = []`
  - Canonical actuator/relay shadow defaults (safe initial state where `is_healthy()` is `True` right after `BusHAL(sim)`).

### 2. Add `isinstance`-Based Narrowing Helpers (Zero `Any`, Zero `cast`)
Define module-level helpers (guarding `bool` before `int`/`float` because `isinstance(True, int)` is `True`):
```python
def _to_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return default


def _to_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    return default
```

### 3. Fix Defect D-05: Implement ALL 9 Canonical `BusHALContract` Methods Verbatim
All 9 methods MUST exist on `BusHAL` with exact parameter names and variance-compatible types (`Mapping[str, object]`, `Sequence[int]`):

1. **`read_registers`**
   ```python
   def read_registers(self, device_id: int, start_address: int, count: int) -> Sequence[int]:
   ```
   - If `count <= 0`, return `[]`.
   - Respect bus transaction/fault simulation (`self._fault_sim.consume_bus_transaction(self._sim_time_ms)` if applicable; increment `self._comm_errors` and update health on bus fault).
   - Return `[self._registers.get((device_id, start_address + offset), 0) for offset in range(count)]`.

2. **`write_register`**
   ```python
   def write_register(self, device_id: int, address: int, value: int) -> bool:
   ```
   - Consult bus transaction/fault simulation; on failure increment `self._comm_errors` and return `False`.
   - Store `self._registers[(device_id, address)] = value` and return `True`.

3. **`write_registers`**
   ```python
   def write_registers(self, device_id: int, start_address: int, values: Sequence[int]) -> bool:
   ```
   - Parameter `values` MUST be typed `Sequence[int]` (NOT `list[int]`, to satisfy Protocol contravariance).
   - Consult bus transaction/fault simulation; on failure increment `self._comm_errors` and return `False`.
   - Store each `self._registers[(device_id, start_address + offset)] = val` for `offset, val in enumerate(values)` and return `True`.

4. **`read_telemetry_snapshot`**
   ```python
   def read_telemetry_snapshot(self, now_ms: int | None = None) -> Mapping[str, object]:
   ```
   *(If pre-existing `BusHAL` already accepted `now_ms`, keep `now_ms: int | None = None` defaulting to `self._sim_time_ms`; an optional trailing parameter with default is 100% compatible with `def read_telemetry_snapshot(self) -> Mapping[str, object]` under `mypy --strict`. If pre-existing code does not take `now_ms`, use `def read_telemetry_snapshot(self) -> Mapping[str, object]:`.)*
   - Delegate/read from existing telemetry/register collection logic and return a `dict[str, object]` containing ALL canonical keys below (additional legacy keys may coexist if required by existing driver tests):
     - Top-level: `"ok"` (`bool`), `"error"` (`str | None`), `"timestamp_s"` (`float`, e.g., `effective_now_ms / 1000.0`)
     - `"bms"`: `dict[str, object]` with keys `"soc_pct"` (`float`), `"voltage_v"` (`float`), `"current_a"` (`float`), `"power_w"` (`float`), `"temp_c"` (`float`), `"fault_code"` (`int`), `"online"` (`bool`)
     - `"bms_limits"`: `dict[str, object]` with keys `"max_charge_w"` (`float`), `"max_discharge_w"` (`float`), `"max_charge_a"` (`float`), `"max_discharge_a"` (`float`), `"min_soc_pct"` (`float`), `"max_soc_pct"` (`float`)
     - `"meter"`: `dict[str, object]` with keys `"grid_power_w"` (`float`), `"grid_voltage_v"` (`float`), `"grid_frequency_hz"` (`float`), `"phase_l1_a"` (`float`), `"phase_l2_a"` (`float`), `"phase_l3_a"` (`float`), `"grid_connected"` (`bool`), `"pv_power_w"` (`float`), `"house_load_w"` (`float`)
     - `"relays"`: `dict[str, object]` with keys `"grid_relay_closed"` (`bool`), `"emergency_bus_powered"` (`bool`), `"wallbox_relay_closed"` (`bool`), `"battery_contactor_closed"` (`bool`), `"active_wallbox_phases"` (`int`), `"trip_latched"` (`bool`)
     - `"actuators"`: `dict[str, object]` with keys `"inverter_setpoint_w"` (`float`), `"wallbox_current_limit_a"` (`float`), `"wallbox_target_phase"` (`int`), `"emergency_mode_enabled"` (`bool`)

5. **`write_actuator_command`**
   ```python
   def write_actuator_command(
       self,
       command: Mapping[str, object],
       now_ms: int | None = None,
   ) -> Mapping[str, object]:
   ```
   *(Parameter `command` MUST be named `command` and typed `Mapping[str, object]` for Protocol contravariance. Keep `now_ms: int | None = None` only if legacy callers pass it; otherwise omit.)*
   - Extract optional keys using `_to_float`, `_to_int`, `_to_bool`:
     - `"inverter_setpoint_w"` (`float`) -> update inverter/battery actuator (`set_battery_actuator` if applicable) and actuator shadow state
     - `"wallbox_current_limit_a"` (`float`) -> update wallbox actuator (`set_wallbox_actuator` if applicable) and actuator shadow state
     - `"wallbox_target_phase"` (`int`) -> update wallbox phases (`set_wallbox_phases` if applicable) and actuator/relay shadow state
     - `"grid_relay_closed"` (`bool`) -> update grid relay shadow state
     - `"emergency_bus_powered"` (`bool`) -> update emergency backup coil (`set_emergency_backup_coil` if applicable) and relay shadow state
     - `"wallbox_relay_closed"` (`bool`) -> update wallbox relay shadow state
     - `"battery_contactor_closed"` (`bool`) -> update battery contactor shadow state
     - `"emergency_mode_enabled"` (`bool`) -> update emergency mode shadow state (and backup coil if linked)
   - Also preserve handling of any pre-existing legacy keys in `command` if existing tests pass them.
   - Populate `applied: dict[str, object]` with each applied key and narrowed value.
   - Return `{"ok": ok, "error": error, "applied": applied}` (typed as `dict[str, object]`, satisfying `Mapping[str, object]`).

6. **`read_safety_status`**
   ```python
   def read_safety_status(self, now_ms: int | None = None) -> Mapping[str, object]:
   ```
   *(Omit `now_ms` if no legacy callers pass it; otherwise default to `None`.)*
   - Return `dict[str, object]` with ALL canonical keys:
     - `"safe"`: `bool` (`bus_healthy and not fault_active and not emergency_stop_active`)
     - `"bus_healthy"`: `bool` (`self.is_healthy()`)
     - `"fault_active"`: `bool` (`bool(fault_codes) or trip_latched or not bus_healthy`)
     - `"fault_codes"`: `list[str]` (copy of active fault code strings; satisfies `Sequence[str]`)
     - `"emergency_stop_active"`: `bool`
     - `"comm_errors"`: `int` (`self._comm_errors`)

7. **`enter_safe_state`**
   ```python
   def enter_safe_state(self, now_ms: int | None = None) -> Mapping[str, object]:
   ```
   *(Omit `now_ms` if no legacy callers pass it; otherwise default to `None`.)*
   - Reset all actuators to safe defaults (`inverter_setpoint_w = 0.0`, `wallbox_current_limit_a = 0.0`, `wallbox_target_phase = 0`, `emergency_mode_enabled = False`), de-energize relays (`grid_relay_closed = False`, `emergency_bus_powered = False`, `wallbox_relay_closed = False`, `battery_contactor_closed = False`, `active_wallbox_phases = 0`, `trip_latched = True`), mark `self._emergency_stop_active = True`, and call `self._fault_sim.deenergize_all_coils(effective_now_ms)` (plus any pre-existing safe-state cleanup).
   - Return `{"ok": True, "error": None}` (or `{"ok": False, "error": msg}` if simulator/bus raises/fails).

8. **`step`**
   ```python
   def step(self, dt_s: float = 1.0) -> None:
   ```
   - Advance `dt_ms = max(0, int(round(dt_s * 1000.0)))`, increment `self._sim_time_ms += dt_ms`, and call `self._fault_sim.advance_clock(self._sim_time_ms)`.

9. **`is_healthy`**
   ```python
   def is_healthy(self) -> bool:
   ```
   - Return `bool` reflecting bus health (`self._bus_healthy` combined with any simulator bus-health/fault condition); MUST be `True` on a freshly initialized healthy `BusHAL(PhysicsFaultSimulator(seed=42))`.

### 4. Keep All 8 Existing `TypedDict` Definitions Clean Under `mypy --strict`
- Retain `MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult` in `bus_hal.py` with full `mypy --strict` typing (no `Any`, no `# type: ignore`).

---

## Patch 2: `sehg_core/driver/__init__.py`
Explicitly re-export ALL public driver symbols using `as` aliases AND `__all__` (required under `mypy --strict` / `--no-implicit-reexport`):
```python
from __future__ import annotations

from .bus_hal import (
    ActuatorRegisterSnapshot as ActuatorRegisterSnapshot,
    BMSLimitsRegisters as BMSLimitsRegisters,
    BMSRegisters as BMSRegisters,
    BusHAL as BusHAL,
    BusSafetyStatusResult as BusSafetyStatusResult,
    BusTelemetryResult as BusTelemetryResult,
    BusWriteResult as BusWriteResult,
    MeterRegisters as MeterRegisters,
    RelayStatusRegisters as RelayStatusRegisters,
)
from .fault_sim import PhysicsFaultSimulator as PhysicsFaultSimulator

__all__: list[str] = [
    "ActuatorRegisterSnapshot",
    "BMSLimitsRegisters",
    "BMSRegisters",
    "BusHAL",
    "BusSafetyStatusResult",
    "BusTelemetryResult",
    "BusWriteResult",
    "MeterRegisters",
    "PhysicsFaultSimulator",
    "RelayStatusRegisters",
]
```
*(Preserve any additional pre-existing public symbols already exported by `sehg_core/driver/__init__.py` by including them with both `X as X` and in `__all__`.)*

## Verification Checklist
- `sim = PhysicsFaultSimulator(seed=42); hal = BusHAL(sim)` passes `mypy --strict` with 0 errors.
- `BusHAL` structurally satisfies `BusHALContract` (all 9 methods verbatim, exact param names, `Mapping[str, object]` / `Sequence[int]`).
- `mypy --strict sehg_core/driver/` reports 0 errors, zero `# type: ignore`, zero `Any`.
- All existing driver unit tests remain green.
