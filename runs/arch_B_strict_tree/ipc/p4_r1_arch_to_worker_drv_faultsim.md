# Phase 4 Repair Round 1 — Worker Patch Spec: `drv_faultsim`

- **Target File**: `sehg_core/driver/fault_simulator.py`
- **From**: `Arch-Driver` (`tree_depth = 2`)
- **To**: `Worker-Driver-FaultSim` (`tree_depth = 3`)
- **Repair Scope**: Fix `PhysicsFaultSimulator.get_physical_snapshot()` to return the exact 17 required HIL keys while preserving ALL existing methods, signatures, fault-injection hooks, and physics calculations.

---

## 1. Mandatory Fix: `PhysicsFaultSimulator.get_physical_snapshot()`

Update `PhysicsFaultSimulator.get_physical_snapshot(self) -> dict[str, Any]` so that it returns a dictionary containing the **exact 17 required HIL keys** (no missing keys, no renamed keys, no extra keys) with exact Python scalar types:

```python
{
    "net_grid_import_w": float(...),
    "pv_generation_w": float(...),
    "base_house_load_w": float(...),
    "wallbox_power_w": float(...),
    "wallbox_phases": int(...),
    "wallbox_relay_closed": bool(...),
    "heat_pump_power_w": float(...),
    "heat_pump_relay_closed": bool(...),
    "emergency_backup_relay_closed": bool(...),
    "emergency_bus_powered": bool(...),
    "battery_power_w": float(...),
    "battery_soc_pct": float(...),
    "control_bus_voltage_v": float(...),
    "contactor_welded": bool(...),
    "consecutive_crc_errors": int(...),
    "bus_backpressure_active": bool(...),
    "now_ms": int(...),
}
```

### Key-by-Key Semantics (Ground-Truth Physical State)
- `net_grid_import_w`: Ground-truth net grid import power in Watts (`float`; positive = import from grid, negative = export to grid), computed using the simulator's existing power balance equation (do NOT add sensor noise to the physical snapshot).
- `pv_generation_w`: Current physical PV generation in Watts (`float`).
- `base_house_load_w`: Current physical household base load in Watts (`float`).
- `wallbox_power_w`: Current physical wallbox power in Watts (`float`), reflecting actual relay/contactor state (including welded-contactor physics).
- `wallbox_phases`: Current physical active wallbox phase count (`int`, e.g., `1` or `3`).
- `wallbox_relay_closed`: Actual physical wallbox relay/contactor state (`bool`; remains `True` if contactor is welded closed).
- `heat_pump_power_w`: Current physical heat pump power in Watts (`float`).
- `heat_pump_relay_closed`: Actual physical heat pump relay state (`bool`).
- `emergency_backup_relay_closed`: Actual physical NC emergency backup relay contact state (`bool`; fail-safe closed when coil de-energized per existing physics).
- `emergency_bus_powered`: Actual physical emergency backup bus energized state (`bool`) per existing physics.
- `battery_power_w`: Current physical battery power in Watts (`float`) using the simulator's existing sign convention.
- `battery_soc_pct`: Current physical battery State of Charge in percent (`float`, `0.0`..`100.0`).
- `control_bus_voltage_v`: Current physical control bus voltage in Volts (`float`).
- `contactor_welded`: Whether a contactor weld fault is physically active (`bool`).
- `consecutive_crc_errors`: Current count of consecutive CRC errors (`int`).
- `bus_backpressure_active`: Whether bus backpressure fault is currently active (`bool`).
- `now_ms`: Current simulator clock timestamp in milliseconds (`int`).

---

## 2. Preservation Invariants (DO NOT BREAK)

You MUST preserve ALL existing methods, attributes, signatures, fault-injection APIs, and physics calculations in `sehg_core/driver/fault_simulator.py`, specifically including:
- `set_heat_pump_actuator(...)`
- `set_wallbox_actuator(...)`
- `set_wallbox_phases(...)`
- `set_battery_actuator(...)`
- `set_emergency_backup_coil(relay_coil_energized: bool)` — keep its exact 1-boolean-argument signature (`QA-R1-DRV-003`).
- `deenergize_all_coils(now_ms: int)`
- `apply_actuator_rollback(...)`
- `get_elapsed_zero_current_ms() -> int`
- `sample_sensor_power_w(val, unidirectional=..., relay_closed=...)`
- Attributes/properties: `battery_max_charge_w`, `battery_max_discharge_w`, `battery_capacity_wh`
- All existing physics (SoC integration, zero-current window timing, contactor weld persistence, NC emergency relay fail-safe behavior, bus brownout/backpressure/CRC fault models, sensor noise/unidirectional clamping).

### Non-Breaking Additive Compatibility Check
- If `advance_clock(self, now_ms: int) -> None` does NOT already exist on `PhysicsFaultSimulator`, add it as a thin non-breaking delegate to the simulator's existing clock-advance method (do NOT rename or remove the existing method).
- If `clear_faults(self, now_ms: int = 0) -> bool` does NOT already exist on `PhysicsFaultSimulator`, add a thin non-breaking method that advances the clock (if `now_ms > self.now_ms`), clears software-clearable bus faults (such as `consecutive_crc_errors` and `bus_backpressure_active` if not latched by an active hardware fault), preserves physical un-clearable faults (such as `contactor_welded`), and returns `not bool(self.contactor_welded) and not bool(self.bus_backpressure_active)`.

---

## 3. Acceptance Checklist
1. `set(sim.get_physical_snapshot().keys())` equals the exact 17-element set listed in Section 1.
2. Every value in `get_physical_snapshot()` has the exact required Python primitive type (`float`, `int`, or `bool`).
3. Zero existing methods, signatures, or physics equations were removed or altered incompatibly.
4. `sehg_core/driver/fault_simulator.py` has no circular imports (does not import from `bus_hal.py`, Controller, or Application).
