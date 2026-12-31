# Driver Layer Architecture Summary (`Arch-Driver`)

## Scope & Decomposition
The Driver layer (`sehg_core/driver/`) implements deterministic hardware-in-the-loop (HIL) physics, integer-register bus emulation, relay fail-safe enforcement, and fault injection strictly conforming to `shared_contracts/icd_types.py` (Frozen SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).

| Worker Node | Output File | Primary Class | Contract / Role |
|---|---|---|---|
| `Worker-Drv-BusHAL` | `sehg_core/driver/bus_hal.py` | `SimulatedBusHAL(seed: int = 42)` | Implements `BusHALProtocol`; owns integer `mW`/`mA`/`mV` registers, SoC integration, coil/relay fail-safe physics, contactor weld interlock, bus fault/backpressure state machine, noise-isolated meter reads, atomic snapshot rollback, and HIL mutator/snapshot hooks. |
| `Worker-Drv-FaultSim` | `sehg_core/driver/fault_sim.py` | `PhysicsFaultSimulator(bus_hal: SimulatedBusHAL)` | Thin HIL facade exposing the 6 exact simulator methods (`set_grid_and_pv`, `set_battery_state`, `set_load_requests`, `inject_fault`, `clear_faults`, `get_physical_snapshot`) with input validation and strict delegation to `SimulatedBusHAL`. |

## Key Architectural Invariants
1. **Read-Only Shared-Memory ICD**: Both workers import all unit `NewType`s, conversion helpers, physical constants, enums (`TariffZone`, `ActuatorTarget`, `FaultType`, `RelayChannel`, `RelayPolarity`, `RELAY_POLARITY_MAP`, `ErrorCode`), DTOs (`PhysicalSnapshotDict`, `MeterRegistersMW`, `ActuatorRegisterCmdMW`, `ActuatorSnapshotMW`, `BusReadResult`, `LayerWriteResult`), and `BusHALProtocol` verbatim from `shared_contracts.icd_types`. Zero duplicate definitions.
2. **Hardware Fail-Safe Dominance**: `_enforce_hardware_physics(now_ms)` computes `coils_ok = (control_bus_voltage_mv >= 18000) and not _coils_commanded_deenergized`. When `not coils_ok`: Wallbox & Heat Pump (NO) force fail-open (`closed=False`, `0 mW`), Emergency Backup (NC) forces fail-closed (`closed=True`), `backup_bus_powered = (soc_pct >= 15.0)`, and island battery discharges `-min(critical_load_mw, max_discharge_mw)` if powered else `0 mW`.
3. **Permanent Hardware & Safety Latches**:
   - `contactor_welded` latches permanently on unsafe `1 <-> 3` phase switch (`wb_power > 0` or `wb_closed` or `elapsed_zero_current_ms < 3000` or `contact_bounce_active`) and is never cleared by `clear_faults()` or `restore_actuator_snapshot()`.
   - `clear_faults()` clears transient faults (pending CRC, bounce, noise, latency, voltage sag), restores `24.0 V`, and arms `_backpressure_clear_armed = True` so the next clean bus transaction clears backpressure; it never clears `contactor_welded` or `_coils_commanded_deenergized` (preserving latched `SAFE_STATE` until explicit `energize_normal_backup_coil()`).
4. **Noise Isolation & Atomic Rollback**:
   - `SENSOR_NOISE` (seeded `random.Random(seed)`, uniform `[-mag, +mag]` W) perturbs only reported `MeterRegistersMW` (finite, `>= 0` clamped on unidirectional powers) and never mutates physical state or `get_physical_snapshot()`.
   - `restore_actuator_snapshot(snapshot, now_ms)` bypasses `_check_bus_transaction()` for unconditional atomic rollback, then re-enforces hardware physics.
5. **Internal Driver Contract**: `PhysicsFaultSimulator` communicates with `SimulatedBusHAL` exclusively through 6 dedicated public HIL methods (`set_grid_and_pv`, `set_battery_state`, `set_load_requests`, `inject_fault`, `clear_faults`, `get_physical_snapshot`), avoiding private attribute coupling.
