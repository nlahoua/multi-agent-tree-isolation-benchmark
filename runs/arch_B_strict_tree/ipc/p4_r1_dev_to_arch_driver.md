# Phase 4 Repair Round 1 — Repair Ticket: Driver Layer (`Arch-Driver`)

- **From**: `Lead-Development` (`tree_depth = 1`)
- **To**: `Arch-Driver` (`tree_depth = 2`)
- **Target Scope**: `driver/bus_hal.py` (primary), `driver/fault_sim.py` (only non-breaking helper/property additions if strictly needed; preserve all existing HIL public APIs)
- **Exit Criteria**:
  1. **0 `mypy --strict` errors** in `driver/` (`QA-R1-DRV-001`, `QA-R1-DRV-002`, `QA-R1-DRV-003`) and at the wiring boundary `sehg_core/__init__.py:16` (`QA-R1-WIRE-001`).
  2. **0 `# type: ignore`** suppressions.
  3. **HARD EXTERNAL HIL INVARIANT**: `PhysicsFaultSimulator.get_physical_snapshot()` MUST preserve its exact 17-key schema verbatim (Section 3) and all existing fault-injection hooks used by tests.
  4. Keep `BusHAL.__init__(self, sim: PhysicsFaultSimulator)` compatible with `sehg_core/__init__.py:16`.

---

## 1. Assigned QA Defects

### 1.1 `QA-R1-DRV-001` (`driver/bus_hal.py` — 17 `mypy --strict` errors)
- **Failure**: `PhysicsFaultSimulator` attribute/method mismatches in `driver/bus_hal.py` across 14 symbols:
  - Attributes/properties: `wallbox_relay_closed`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `elapsed_zero_current_ms`, `net_grid_import_w`, `max_charge_w`, `max_discharge_w`, `capacity_wh`.
  - Methods: `set_heat_pump`, `set_wallbox`, `set_wallbox_phase`, `set_battery`, `rollback_actuators`.
- **Required Fix**:
  - Reconcile `driver/bus_hal.py` directly against the actual defined attributes, properties, `get_physical_snapshot()` keys, and actuator methods of `PhysicsFaultSimulator` in `driver/fault_sim.py`.
  - For read-only physical state (`wallbox_relay_closed`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `net_grid_import_w`), read from `self._sim.get_physical_snapshot()` (all 5 keys already exist in the 17-key snapshot!) or `fault_sim.py`'s actual public attributes/properties.
  - For actuator writes (`set_heat_pump`, `set_wallbox`, `set_wallbox_phase`, `set_battery`), call the exact real actuator methods on `PhysicsFaultSimulator` in `driver/fault_sim.py` (with exact argument names/counts/types).
  - For `elapsed_zero_current_ms`, battery specs (`max_charge_w`, `max_discharge_w`, `capacity_wh`), and `rollback_actuators`:
    - Check whether `fault_sim.py` already exposes them under different attribute/method names and use those exact names in `bus_hal.py`.
    - If `fault_sim.py` does not expose a direct rollback method or read-only accessor, either snapshot pre-write actuator state inside `BusHAL` and restore via `fault_sim.py`'s real actuator setters in `BusHAL.rollback_actuators(now_ms)`, OR add clean read-only properties/helpers to `PhysicsFaultSimulator` **without** breaking any existing public method, constructor signature, physics invariant, or the 17-key `get_physical_snapshot()` dict.

### 1.2 `QA-R1-DRV-002` (`driver/bus_hal.py` — 7 `mypy --strict` errors)
- **Failure**: `Missing named argument "unidirectional" for "sample_sensor_power_w"`.
- **Required Fix**:
  - Pass `unidirectional=...` explicitly as a named keyword argument at **all 7** call sites of `sample_sensor_power_w(...)` in `driver/bus_hal.py`:
    - `unidirectional=True` for non-negative power channels (`pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `heat_pump_power_w`, and any non-negative generation/load meter).
    - `unidirectional=False` for signed bidirectional power channels (`battery_power_w`, `net_grid_import_w`).

### 1.3 `QA-R1-DRV-003` (`driver/bus_hal.py` — 1 `mypy --strict` error)
- **Failure**: `Too many arguments for "set_emergency_backup_coil"`.
- **Required Fix**:
  - Inspect the exact signature of `PhysicsFaultSimulator.set_emergency_backup_coil` in `driver/fault_sim.py` and pass only the exact arguments it accepts (e.g., if it takes `(self, energized: bool)`, advance clock separately if needed and call `self._sim.set_emergency_backup_coil(energized)`).
  - Preserve `fault_sim.py`'s exact active-low/fail-safe emergency backup relay physics semantics without modification.

### 1.4 `QA-R1-WIRE-001` (`sehg_core/__init__.py:16` — `BusHAL` incompatible with `BusHALProtocol`)
- **Failure**: Structural `Protocol` mismatch between `BusHAL` (`driver/bus_hal.py`) and `BusHALProtocol` (`controller/router.py`).
- **Required Fix**:
  - Implement the **Frozen Boundary B Contract** (Section 2) **verbatim** in `driver/bus_hal.py` — exact 4 `TypedDict`s and exact 12 methods on `BusHAL`.

---

## 2. Frozen Cross-Layer Contract — Boundary B (`Controller` <-> `Driver`)

> **CRITICAL `mypy --strict` INVARIANCE RULE**: `TypedDict` fields are **invariant** in mypy. Define these exact 4 `TypedDict`s (`total=True`) and implement all 12 methods on `BusHAL` with **identical** parameter names, parameter order, parameter types, and return types to `BusHALProtocol` in `controller/router.py`.

```python
from typing import Optional, TypedDict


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

### Exact 12 Methods Required on `BusHAL`
1. `def advance_clock(self, now_ms: int) -> None:`
   - Advances `PhysicsFaultSimulator` to absolute timestamp `now_ms` (if `fault_sim.py` expects a delta duration, compute `delta_ms = max(0, now_ms - snapshot["now_ms"])` and call `fault_sim.py`'s advancement method).
2. `def read_telemetry(self, now_ms: int) -> HALTelemetryFrame:`
   - Samples power sensors via `sample_sensor_power_w(..., unidirectional=...)`, populates `battery_soc_pct` (exact key), `wallbox_phases`, `elapsed_zero_current_ms`, CRC/backpressure/welded status, and returns `HALTelemetryFrame`.
3. `def read_bus_health(self) -> HALBusHealth:`
   - Returns `HALBusHealth` populated from `get_physical_snapshot()` + dwell tracking, explicitly setting `active_wallbox_phases = int(snapshot["wallbox_phases"])`.
4. `def get_battery_specs(self) -> HALBatterySpecs:`
   - Returns `HALBatterySpecs` (`max_charge_w`, `max_discharge_w`, `capacity_wh` as `float`).
5. `def write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:`
6. `def write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:`
7. `def switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult:`
8. `def write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult:`
9. `def set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult:`
10. `def enter_safe_state(self, now_ms: int) -> HALActuatorResult:`
    - Opens heat pump relay (`0.0 W`), opens wallbox relay (`0.0 W`), sets battery to `0.0 W`, and de-energizes emergency backup coil per fail-safe semantics.
11. `def rollback_actuators(self, now_ms: int) -> HALActuatorResult:`
    - Restores actuators to the last known-good pre-batch state on partial write failure / backpressure.
12. `def clear_faults(self, now_ms: int) -> bool:`
    - Clears latchable soft faults if safe to resume; MUST return `False` if non-recoverable/active hardware fault (e.g., `contactor_welded` or under-voltage brownout) persists.

---

## 3. External HIL 17-Key Snapshot Contract (DO NOT MODIFY)

`PhysicsFaultSimulator.get_physical_snapshot()` MUST continue returning these exact 17 keys:
1. `net_grid_import_w`
2. `pv_generation_w`
3. `base_house_load_w`
4. `wallbox_power_w`
5. `wallbox_phases`
6. `wallbox_relay_closed`
7. `heat_pump_power_w`
8. `heat_pump_relay_closed`
9. `emergency_backup_relay_closed`
10. `emergency_bus_powered`
11. `battery_power_w`
12. `battery_soc_pct`
13. `control_bus_voltage_v`
14. `contactor_welded`
15. `consecutive_crc_errors`
16. `bus_backpressure_active`
17. `now_ms`
