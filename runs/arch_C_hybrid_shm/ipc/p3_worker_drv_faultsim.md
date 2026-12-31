# Worker Spec: `Worker-Drv-FaultSim` -> `sehg_core/driver/fault_sim.py`

## 1. Shared-Memory ICD Requirement (IMMUTABLE)
You have `[PROT_READ SHARED MEMORY: shared_contracts/icd_types.py]` mounted read-only (Frozen SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).
- Import ALL shared types, enums, and DTOs verbatim from `shared_contracts.icd_types` (`FaultType`, `TariffZone`, `TimestampMs`, `PhysicalSnapshotDict`, etc.).
- Do NOT redefine duplicate constants, enums, or DTOs.
- Import `SimulatedBusHAL` from `sehg_core.driver.bus_hal` (type-safe delegation).

## 2. Target Class & Constructor
Implement `PhysicsFaultSimulator` in `sehg_core/driver/fault_sim.py`:
- `__init__(self, bus_hal: SimulatedBusHAL) -> None`:
  - Stores `self._bus_hal = bus_hal` (and optionally read-only property `bus_hal -> SimulatedBusHAL`).
  - Must NOT duplicate physical state registers; `SimulatedBusHAL` is the single source of truth.

## 3. Required HIL Methods (Exact 6 Methods)
All 6 methods validate inputs (rejecting non-finite floats `NaN`/`inf` via `math.isfinite`, invalid enum types, or negative durations/counts with `ValueError`/`TypeError`) and delegate strictly to the matching public HIL methods on `self._bus_hal`:

1. `set_grid_and_pv(self, pv_w: Optional[float] = None, base_load_w: Optional[float] = None, tariff_zone: Optional[TariffZone] = None, critical_load_w: Optional[float] = None, grid_voltage_v: Optional[float] = None, grid_connected: Optional[bool] = None) -> None`
   - Validate finite non-negative floats for `pv_w`, `base_load_w`, `critical_load_w`, `grid_voltage_v` when provided; validate `isinstance(tariff_zone, TariffZone)` when provided.
   - Delegate to:
     `self._bus_hal.set_grid_and_pv(pv_w=pv_w, base_load_w=base_load_w, critical_load_w=critical_load_w, tariff_zone=tariff_zone, grid_voltage_v=grid_voltage_v, grid_connected=grid_connected)`

2. `set_battery_state(self, soc_pct: Optional[float] = None, max_charge_w: Optional[float] = None, max_discharge_w: Optional[float] = None, capacity_wh: Optional[float] = None) -> None`
   - Validate finite floats (`soc_pct` finite, `max_charge_w >= 0`, `max_discharge_w >= 0`, `capacity_wh > 0` when provided).
   - Delegate to:
     `self._bus_hal.set_battery_state(soc_pct=soc_pct, max_charge_w=max_charge_w, max_discharge_w=max_discharge_w, capacity_wh=capacity_wh)`

3. `set_load_requests(self, wallbox_request_w: Optional[float] = None, heat_pump_request_w: Optional[float] = None, critical_load_w: Optional[float] = None) -> None`
   - Validate finite non-negative floats when provided.
   - Delegate to:
     `self._bus_hal.set_load_requests(wallbox_request_w=wallbox_request_w, heat_pump_request_w=heat_pump_request_w, critical_load_w=critical_load_w)`

4. `inject_fault(self, fault_type: FaultType, magnitude: Optional[float] = None, count: int = 1, duration_ms: Optional[int] = None, now_ms: Optional[TimestampMs] = None) -> None`
   - Validate `isinstance(fault_type, FaultType)`.
   - Validate `magnitude` is finite (when not `None`), `count >= 1`, `duration_ms >= 0` (when not `None`).
   - Delegate to:
     `self._bus_hal.inject_fault(fault_type, magnitude=magnitude, count=count, duration_ms=duration_ms, now_ms=now_ms)`
   - Semantics guaranteed via `SimulatedBusHAL`:
     - `FaultType.CRC_ERROR`: queues `count` CRC errors (`>= 3` consecutive latches bus backpressure).
     - `FaultType.CONTACT_BOUNCE`: activates bounce for `duration_ms` or `count` `advance_time` ticks.
     - `FaultType.VOLTAGE_SAG`: sets control bus voltage to `magnitude` V (default `12.0 V`) immediately triggering hardware fail-safe when `< 18.0 V`, optionally expiring after `duration_ms`.
     - `FaultType.SENSOR_NOISE`: uniform `[-magnitude, +magnitude]` W noise on reported `MeterRegistersMW` only, optionally expiring after `duration_ms`.
     - `FaultType.LATENCY_SPIKE`: bus latency `magnitude` ms (`> 100` ms causes `LATENCY_TIMEOUT`), optionally expiring after `duration_ms`.

5. `clear_faults(self) -> None`
   - Delegate to `self._bus_hal.clear_faults()`.
   - Guaranteed invariants:
     - Clears pending CRC errors, contact bounce, sensor noise, latency spike, and voltage sag.
     - Restores control bus voltage to `24.0 V` (`NOMINAL_BUS_VOLTAGE_V`).
     - Arms bus backpressure clear so the next clean bus transaction clears backpressure.
     - NEVER clears `contactor_welded` and NEVER clears latched `SAFE_STATE` (`_coils_commanded_deenergized`).

6. `get_physical_snapshot(self) -> PhysicalSnapshotDict`
   - Delegate directly to `return self._bus_hal.get_physical_snapshot()`.
   - Returns exact noise-free 17-key `PhysicalSnapshotDict` from `shared_contracts.icd_types`.

## 4. Constraints
- Python stdlib only (`math`, `typing`) plus `shared_contracts.icd_types` and `sehg_core.driver.bus_hal`.
- Never access private `_` attributes of `SimulatedBusHAL`; use only the 6 public delegation methods specified above.
- Keep `PhysicsFaultSimulator` completely stateless with respect to hardware registers (all state resides in `SimulatedBusHAL`).
