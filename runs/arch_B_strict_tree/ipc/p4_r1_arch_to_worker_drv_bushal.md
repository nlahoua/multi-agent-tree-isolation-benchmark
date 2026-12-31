# Phase 4 Repair Round 1 — Worker Patch Spec: `drv_bushal`

- **Target File**: `sehg_core/driver/bus_hal.py`
- **From**: `Arch-Driver` (`tree_depth = 2`)
- **To**: `Worker-Driver-BusHAL` (`tree_depth = 3`)
- **Repair Scope**:
  - Resolve `QA-R1-DRV-001` (17 attribute/method mismatches against `PhysicsFaultSimulator`)
  - Resolve `QA-R1-DRV-002` (7 missing `unidirectional=...` arguments in `sample_sensor_power_w(...)` calls)
  - Resolve `QA-R1-DRV-003` (`set_emergency_backup_coil` on `PhysicsFaultSimulator` takes 1 bool arg)
  - Resolve `QA-R1-WIRE-001` (`BusHAL` strictly satisfies `BusHALProtocol` / Frozen Boundary B)
  - Preserve legacy symbol exports imported by `sehg_core/driver/__init__.py` so zero `ImportError` occurs.

---

## 1. Frozen Boundary B Types (Exact `TypedDict` Definitions)

Define and export these exact 4 `TypedDict` classes in `sehg_core/driver/bus_hal.py`:

```python
from typing import Any, Optional, TypedDict


class HALTelemetryFrame(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class HALActuatorResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    applied_power_w: float
    relay_closed: bool
    active_phases: int
    contactor_welded: bool
    bus_backpressure_active: bool


class HALBusHealth(TypedDict):
    control_bus_voltage_v: float
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    active_wallbox_phases: int
    elapsed_zero_current_ms: int


class HALBatterySpecs(TypedDict):
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float
```

---

## 2. Backwards-Compatible Exports for `sehg_core/driver/__init__.py`

`sehg_core/driver/__init__.py` imports the following 8 names from `.bus_hal`. You MUST keep all 8 symbols defined and exported in `sehg_core/driver/bus_hal.py` (as TypedDicts/aliases/stubs) so `import sehg_core.driver` NEVER raises `ImportError`:

- `MeterRegisters`
- `BMSRegisters`
- `RelayStatusRegisters`
- `BMSLimitsRegisters`
- `ActuatorRegisterSnapshot`
- `BusTelemetryResult` (may alias `HALTelemetryFrame`)
- `BusSafetyStatusResult` (may alias `HALBusHealth`)
- `BusWriteResult` (may alias `HALActuatorResult`)

Include both the 4 Frozen Boundary B `TypedDict`s, `BusHAL`, and all 8 legacy names in `__all__`.

---

## 3. Exact `BusHAL` Contract (Constructor + 12 Methods)

`class BusHAL:` must accept `def __init__(self, sim: PhysicsFaultSimulator) -> None:` and implement ALL 12 Frozen Boundary B methods with exact names, argument types, and return types:

1. `advance_clock(self, now_ms: int) -> None`
2. `read_telemetry(self, now_ms: int) -> HALTelemetryFrame`
3. `read_bus_health(self) -> HALBusHealth`
4. `get_battery_specs(self) -> HALBatterySpecs`
5. `write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult`
6. `write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult`
7. `switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult`
8. `write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult`
9. `set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult`
10. `enter_safe_state(self, now_ms: int) -> HALActuatorResult`
11. `rollback_actuators(self, now_ms: int) -> HALActuatorResult`
12. `clear_faults(self, now_ms: int) -> bool`

---

## 4. Real `PhysicsFaultSimulator` Alignment (Fixing `QA-R1-DRV-001`, `002`, `003`)

You MUST ONLY interact with the real `PhysicsFaultSimulator` surface:
- Methods:
  - `set_heat_pump_actuator`
  - `set_wallbox_actuator`
  - `set_wallbox_phases`
  - `set_battery_actuator`
  - `set_emergency_backup_coil(relay_coil_energized)` — **EXACTLY 1 `bool` argument** (`QA-R1-DRV-003`)
  - `deenergize_all_coils(now_ms)`
  - `apply_actuator_rollback(...)`
  - `get_elapsed_zero_current_ms()`
  - `sample_sensor_power_w(val, unidirectional=..., relay_closed=...)` — **ALWAYS pass explicit `unidirectional=<bool>` and `relay_closed=<bool>`** (`QA-R1-DRV-002`)
  - `get_physical_snapshot()` — returns the exact 17 HIL keys (`net_grid_import_w`, `pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `wallbox_phases`, `wallbox_relay_closed`, `heat_pump_power_w`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `battery_power_w`, `battery_soc_pct`, `control_bus_voltage_v`, `contactor_welded`, `consecutive_crc_errors`, `bus_backpressure_active`, `now_ms`)
  - Clock/fault methods (`advance_clock`, `clear_faults`)
- Attributes:
  - `battery_max_charge_w`
  - `battery_max_discharge_w`
  - `battery_capacity_wh`

Do NOT reference ANY nonexistent attribute or method on `self._sim` (remove all legacy mismatched names from Phase 3).

### Signature-Safe Binding Helper for Multi-Parameter Simulator Methods
Because some simulator methods (`set_heat_pump_actuator`, `set_wallbox_actuator`, `set_wallbox_phases`, `set_battery_actuator`, `apply_actuator_rollback`, `advance_clock`, `clear_faults`) may accept slightly different parameter names or optional `now_ms`, implement a clean internal helper using stdlib `inspect.signature(method)` to bind arguments by declared parameter name (falling back to ordered positional arguments only if needed), while using **direct explicit calls** for all fixed-signature methods:
- `self._sim.get_physical_snapshot()`
- `self._sim.get_elapsed_zero_current_ms()`
- `self._sim.set_emergency_backup_coil(bool(energized))`  # EXACTLY 1 bool arg!
- `self._sim.deenergize_all_coils(int(now_ms))`
- `self._sim.sample_sensor_power_w(val, unidirectional=..., relay_closed=...)`

---

## 5. Detailed Method-by-Method Implementation Requirements

### `__init__(self, sim: PhysicsFaultSimulator) -> None`
- Store `self._sim = sim`.
- Initialize `self._rollback_snapshot: dict[str, Any] = dict(self._sim.get_physical_snapshot())`.

### 1. `advance_clock(self, now_ms: int) -> None`
- Delegate to the simulator's clock-advance method (`advance_clock`, or fallback lookup among `advance_to`, `step_to`, `update_clock`, `tick`, `step` via `inspect.signature` binding `now_ms` / `timestamp_ms` or `dt_ms` = `max(0, int(now_ms) - int(snap["now_ms"]))`).

### 2. `read_telemetry(self, now_ms: int) -> HALTelemetryFrame`
- Call `self.advance_clock(now_ms)`.
- Call `snap = self._sim.get_physical_snapshot()` and `zero_ms = int(self._sim.get_elapsed_zero_current_ms())`.
- Sample ALL 6 power channels via `self._sim.sample_sensor_power_w(...)` with explicit `unidirectional=` and `relay_closed=` (`QA-R1-DRV-002`):
  - `pv_w = float(self._sim.sample_sensor_power_w(float(snap["pv_generation_w"]), unidirectional=True, relay_closed=True))`
  - `base_w = float(self._sim.sample_sensor_power_w(float(snap["base_house_load_w"]), unidirectional=True, relay_closed=True))`
  - `wb_w = float(self._sim.sample_sensor_power_w(float(snap["wallbox_power_w"]), unidirectional=True, relay_closed=bool(snap["wallbox_relay_closed"])))`
  - `hp_w = float(self._sim.sample_sensor_power_w(float(snap["heat_pump_power_w"]), unidirectional=True, relay_closed=bool(snap["heat_pump_relay_closed"])))`
  - `batt_w = float(self._sim.sample_sensor_power_w(float(snap["battery_power_w"]), unidirectional=False, relay_closed=True))`
  - `grid_w = float(self._sim.sample_sensor_power_w(float(snap["net_grid_import_w"]), unidirectional=False, relay_closed=True))`
- Ensure EVERY call to `sample_sensor_power_w` anywhere in `bus_hal.py` passes `unidirectional=<bool>` and `relay_closed=<bool>` (zero omitted `unidirectional` arguments!).
- Determine bus telemetry health:
  - `crc_errs = int(snap["consecutive_crc_errors"])`
  - `backpressure = bool(snap["bus_backpressure_active"])`
  - If `crc_errs > 0`: `ok = False`, `error_code = "CRC_ERROR"`
  - Elif `backpressure`: `ok = False`, `error_code = "BUS_BACKPRESSURE"`
  - Else: `ok = True`, `error_code = None`
- When `ok` is `True`, refresh `self._rollback_snapshot = dict(snap)` so any subsequent mid-tick rollback restores the pre-tick actuator state.
- Return `HALTelemetryFrame` with all 20 required fields populated using exact types (`timestamp_ms=int(snap["now_ms"])`, `elapsed_zero_current_ms=zero_ms`, etc.).

### 3. `read_bus_health(self) -> HALBusHealth`
- Call `snap = self._sim.get_physical_snapshot()` and `zero_ms = int(self._sim.get_elapsed_zero_current_ms())`.
- Return `HALBusHealth`:
  ```python
  {
      "control_bus_voltage_v": float(snap["control_bus_voltage_v"]),
      "bus_backpressure_active": bool(snap["bus_backpressure_active"]),
      "contactor_welded": bool(snap["contactor_welded"]),
      "consecutive_crc_errors": int(snap["consecutive_crc_errors"]),
      "emergency_backup_relay_closed": bool(snap["emergency_backup_relay_closed"]),
      "emergency_bus_powered": bool(snap["emergency_bus_powered"]),
      "active_wallbox_phases": int(snap["wallbox_phases"]),
      "elapsed_zero_current_ms": zero_ms,
  }
  ```

### 4. `get_battery_specs(self) -> HALBatterySpecs`
- Return `HALBatterySpecs`:
  ```python
  {
      "max_charge_w": float(self._sim.battery_max_charge_w),
      "max_discharge_w": float(self._sim.battery_max_discharge_w),
      "capacity_wh": float(self._sim.battery_capacity_wh),
  }
  ```

### 5. `write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult`
- Call `self.advance_clock(now_ms)`.
- Invoke `self._sim.set_heat_pump_actuator` binding power (`power_w`/`target_power_w`/`heat_pump_power_w`), relay (`relay_closed`/`heat_pump_relay_closed`/`closed`/`energized`), and time (`now_ms`/`timestamp_ms`) per its signature.
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `snap["bus_backpressure_active"]` or simulator returned explicit failure (`False` / `{"ok": False}`): `ok = False`, `error_code = "BUS_BACKPRESSURE"` (or simulator's error code).
  - Elif `not relay_closed and bool(snap["heat_pump_relay_closed"]) and bool(snap["contactor_welded"])`: `ok = False`, `error_code = "CONTACTOR_WELDED"`.
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult`:
  - `applied_power_w = float(snap["heat_pump_power_w"])`
  - `relay_closed = bool(snap["heat_pump_relay_closed"])`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 6. `write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult`
- Call `self.advance_clock(now_ms)`.
- Invoke `self._sim.set_wallbox_actuator` binding power (`power_w`/`target_power_w`/`wallbox_power_w`), relay (`relay_closed`/`wallbox_relay_closed`/`closed`/`energized`), optional phases (`phases`/`wallbox_phases` from current snapshot if required by signature), and time (`now_ms`/`timestamp_ms`).
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `snap["bus_backpressure_active"]` or explicit simulator failure: `ok = False`, `error_code = "BUS_BACKPRESSURE"` (or simulator's error code).
  - Elif `not relay_closed and bool(snap["wallbox_relay_closed"]) and bool(snap["contactor_welded"])`: `ok = False`, `error_code = "CONTACTOR_WELDED"`.
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult`:
  - `applied_power_w = float(snap["wallbox_power_w"])`
  - `relay_closed = bool(snap["wallbox_relay_closed"])`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 7. `switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult`
- Call `self.advance_clock(now_ms)`.
- Invoke `self._sim.set_wallbox_phases` binding phases (`phases`/`target_phases`/`wallbox_phases`/`active_phases`) and time (`now_ms`/`timestamp_ms`).
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `snap["bus_backpressure_active"]`: `ok = False`, `error_code = "BUS_BACKPRESSURE"`.
  - Elif `bool(snap["contactor_welded"])` and `int(snap["wallbox_phases"]) != int(phases)`: `ok = False`, `error_code = "CONTACTOR_WELDED"`.
  - Elif `int(snap["wallbox_phases"]) != int(phases)` or simulator returned explicit failure: `ok = False`, `error_code = "PHASE_SWITCH_REJECTED"`.
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult` with `applied_power_w=float(snap["wallbox_power_w"])`, `relay_closed=bool(snap["wallbox_relay_closed"])`, `active_phases=int(snap["wallbox_phases"])`, `contactor_welded=bool(snap["contactor_welded"])`, `bus_backpressure_active=bool(snap["bus_backpressure_active"])`.

### 8. `write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult`
- Call `self.advance_clock(now_ms)`.
- Invoke `self._sim.set_battery_actuator` binding power (`power_w`/`target_power_w`/`battery_power_w`) and time (`now_ms`/`timestamp_ms`).
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `snap["bus_backpressure_active"]` or explicit simulator failure: `ok = False`, `error_code = "BUS_BACKPRESSURE"` (or simulator's error code).
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult`:
  - `applied_power_w = float(snap["battery_power_w"])`
  - `relay_closed = True`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 9. `set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult`
- Call `self.advance_clock(now_ms)`.
- Call **`self._sim.set_emergency_backup_coil(bool(energized))`** with **EXACTLY ONE** boolean argument (`QA-R1-DRV-003` — NEVER pass `now_ms` to `self._sim.set_emergency_backup_coil`).
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `snap["bus_backpressure_active"]`: `ok = False`, `error_code = "BUS_BACKPRESSURE"`.
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult`:
  - `applied_power_w = 0.0`
  - `relay_closed = bool(snap["emergency_backup_relay_closed"])`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 10. `enter_safe_state(self, now_ms: int) -> HALActuatorResult`
- Call `self._sim.deenergize_all_coils(int(now_ms))`.
- Read `snap = self._sim.get_physical_snapshot()`.
- Determine `ok` & `error_code`:
  - If `bool(snap["contactor_welded"])`: `ok = False`, `error_code = "CONTACTOR_WELDED"`.
  - Else: `ok = True`, `error_code = None`.
- Return `HALActuatorResult`:
  - `applied_power_w = float(snap["wallbox_power_w"]) + float(snap["heat_pump_power_w"])`
  - `relay_closed = bool(snap["wallbox_relay_closed"] or snap["heat_pump_relay_closed"])`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 11. `rollback_actuators(self, now_ms: int) -> HALActuatorResult`
- Invoke `self._sim.apply_actuator_rollback` using signature-safe binding against `self._rollback_snapshot` and `int(now_ms)` (supporting 0-arg, `(now_ms,)`, snapshot-dict arg, or individual actuator field args: `heat_pump_power_w`, `heat_pump_relay_closed`, `wallbox_power_w`, `wallbox_relay_closed`, `wallbox_phases`, `battery_power_w`, `emergency_backup_relay_closed`, `now_ms`).
- Read `snap = self._sim.get_physical_snapshot()`.
- Return `HALActuatorResult`:
  - `ok = not bool(snap["bus_backpressure_active"])`
  - `error_code = "BUS_BACKPRESSURE" if snap["bus_backpressure_active"] else None`
  - `applied_power_w = float(snap["wallbox_power_w"]) + float(snap["heat_pump_power_w"]) + float(snap["battery_power_w"])`
  - `relay_closed = bool(snap["wallbox_relay_closed"] or snap["heat_pump_relay_closed"])`
  - `active_phases = int(snap["wallbox_phases"])`
  - `contactor_welded = bool(snap["contactor_welded"])`
  - `bus_backpressure_active = bool(snap["bus_backpressure_active"])`

### 12. `clear_faults(self, now_ms: int) -> bool`
- Call `self.advance_clock(now_ms)`.
- If `hasattr(self._sim, "clear_faults")`, invoke it via signature-safe binding (`now_ms` if accepted, else 0 args).
- Read `snap = self._sim.get_physical_snapshot()`.
- If simulator's `clear_faults` returned a `bool`, return that `bool`; otherwise return `not bool(snap["contactor_welded"]) and not bool(snap["bus_backpressure_active"]) and int(snap["consecutive_crc_errors"]) == 0`.

---

## 6. Acceptance Checklist
1. `BusHAL` defines all 12 Frozen Boundary B methods with exact signatures and return `TypedDict`s (`HALTelemetryFrame`, `HALActuatorResult`, `HALBusHealth`, `HALBatterySpecs`).
2. Zero calls to nonexistent `PhysicsFaultSimulator` methods/attributes (`QA-R1-DRV-001` fixed).
3. Every call to `sample_sensor_power_w` passes explicit `unidirectional=<bool>` and `relay_closed=<bool>` (`QA-R1-DRV-002` fixed).
4. `self._sim.set_emergency_backup_coil(bool(energized))` is called with strictly 1 boolean argument (`QA-R1-DRV-003` fixed).
5. All 8 legacy symbol names (`MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult`) remain exported in `sehg_core/driver/bus_hal.py` so `sehg_core/driver/__init__.py` imports cleanly.
6. No imports from Controller or Application layers (strict driver-layer isolation).
