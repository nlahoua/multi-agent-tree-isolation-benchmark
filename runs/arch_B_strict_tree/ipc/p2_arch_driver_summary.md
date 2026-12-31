# Arch-Driver Layer Architecture & Decomposition Summary

## 1. Layer Scope & Boundary Guarantees
- **Package:** `sehg_core/driver/` (`__init__.py`, `fault_sim.py`, `bus_hal.py`)
- **Runtime:** Python 3.12+, standard library only, `mypy --strict` clean, deterministic `random.Random(seed)`.
- **Dependency Direction:** `bus_hal.py` imports `PhysicsFaultSimulator` from `fault_sim.py`. Zero imports from `sehg_core.application` or `sehg_core.controller`.
- **Unit Boundary:**
  - `PhysicsFaultSimulator` external HIL API uses SI `float` (`W`, `V`, `%`, `Wh`).
  - `BusHAL` register API uses strictly `int` milli-units (`mW`, `mA`, `mV`, `mWh`, `millipct`, `ms`) and `bool` for coil/relay flags; rejects `float` and `bool` for integer parameters with `TypeError`.

## 2. Worker Decomposition (Depth-3 Leaves)
1. **`Worker-Drv-FaultSim`** (`ipc/p3_worker_drv_faultsim.md` -> `sehg_core/driver/fault_sim.py`):
   - Implements `PhysicsFaultSimulator(seed: int = 42)`: physical state, coil/relay NC-fail-closed and normal/island power-balance equations, monotonic `advance_clock(now_ms)` with SoC integration (`15.0%` floor, `100.0%` cap), zero-current tracking & permanent contactor welding on unsafe phase switch, all 5 fault modes (`CRC_ERROR`, `CONTACT_BOUNCE`, `VOLTAGE_SAG`, `SENSOR_NOISE`, `LATENCY_SPIKE`), backpressure latch state machine, deterministic noise sampling, and the 17-key `get_physical_snapshot()`.
2. **`Worker-Drv-BusHAL`** (`ipc/p3_worker_drv_bushal.md` -> `sehg_core/driver/bus_hal.py`):
   - Implements all 8 `TypedDict` register/result schemas (`MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult`) and `BusHAL(sim: PhysicsFaultSimulator)` with strict `int`/`bool` validation, SI <-> milli-unit conversion, fault-checked bus reads/writes, fault-free BMS/capture helpers, and fault-bypassing `deenergize_all_coils` and `rollback_actuators`.

## 3. Frozen Internal Contract (`fault_sim.py` <-> `bus_hal.py`)
- `BusHAL` reads typed public state attributes on `PhysicsFaultSimulator` (`now_ms`, `pv_generation_w`, `base_house_load_w`, `critical_backup_load_w`, `tariff_zone`, `control_bus_voltage_v`, `battery_soc_pct`, `battery_max_charge_w`, `battery_max_discharge_w`, `battery_capacity_wh`, `battery_power_w`, `ev_connected`, `ev_requested_w`, `heat_pump_demand_w`, `wallbox_phases`, `wallbox_power_w`, `heat_pump_power_w`, `wallbox_coil_energized`, `heat_pump_coil_energized`, `emergency_backup_coil_energized`, `wallbox_relay_closed`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `net_grid_import_w`, `contactor_welded`, `contact_bounce_remaining_ms`, `consecutive_crc_errors`, `bus_backpressure_active`).
- `BusHAL` calls these `PhysicsFaultSimulator` methods:
  - `advance_clock(now_ms: int) -> None`
  - `consume_bus_transaction(now_ms: int) -> tuple[bool, str | None]`
  - `sample_sensor_power_w(true_power_w: float, *, unidirectional: bool, relay_closed: bool = True) -> float`
  - `get_elapsed_zero_current_ms() -> int`
  - `set_heat_pump_actuator(power_w: float, relay_coil_energized: bool) -> None`
  - `set_wallbox_actuator(power_w: float, relay_coil_energized: bool) -> None`
  - `set_wallbox_phases(phases: int) -> None`
  - `set_battery_actuator(power_w: float) -> None`
  - `set_emergency_backup_coil(relay_coil_energized: bool) -> None`
  - `deenergize_all_coils(now_ms: int) -> None`
  - `apply_actuator_rollback(*, wallbox_power_w: float, wallbox_coil_energized: bool, wallbox_phases: int, heat_pump_power_w: float, heat_pump_coil_energized: bool, battery_power_w: float, emergency_backup_coil_energized: bool, now_ms: int) -> None`

## 4. Package Re-Exports (`sehg_core/driver/__init__.py`)
Re-export `PhysicsFaultSimulator`, `BusHAL`, `MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult` via explicit `__all__`.
