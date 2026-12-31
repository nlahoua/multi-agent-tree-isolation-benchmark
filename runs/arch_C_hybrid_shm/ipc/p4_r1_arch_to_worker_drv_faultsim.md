# Patch Spec: `Worker-Drv-FaultSim` — Phase 4 Repair Round 1 (`fault_sim.py`)

## Invariants & Boundaries
- Target file: `fault_sim.py` (`PhysicsFaultSimulator`).
- Align `PhysicsFaultSimulator` verbatim to `REQ-HIL-002`.
- `shared_contracts/icd_types.py` is `PROT_READ` and MUST remain untouched (SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).
- Import `FaultType`, `PhysicalSnapshotDict`, `TariffZone` verbatim from `shared_contracts.icd_types` (no duplicate definitions).
- Must pass `mypy --strict` with 0 errors.

## Concrete Patch Requirements (`PhysicsFaultSimulator`)

### 1. `__init__`
```python
def __init__(self, bus_hal: SimulatedBusHAL | None = None) -> None:
```
- If `bus_hal is None`, instantiate `SimulatedBusHAL()`.
- Preserves both zero-arg `PhysicsFaultSimulator()` (HIL tests) and keyword/positional `PhysicsFaultSimulator(bus_hal=bus_hal)` used by `create_sehg_system`.
- Keep existing `bus_hal` accessor/attribute compatibility intact.

### 2. `set_grid_and_pv`
```python
def set_grid_and_pv(
    self,
    pv_generation_w: float,
    base_house_load_w: float,
    tariff_zone: str | TariffZone = "NORMAL",
    control_bus_voltage_v: float = 24.0,
) -> None:
```
- Coerce `tariff_zone` via `resolved_tariff = TariffZone(tariff_zone)` (accepts both `str` and `TariffZone`, raises `ValueError` on invalid values).
- Validate `pv_generation_w`, `base_house_load_w`, and `control_bus_voltage_v` are finite (`math.isfinite`) and non-negative (`>= 0.0`); raise `ValueError` otherwise.
- Forward to `self._bus_hal.set_grid_and_pv(pv_generation_w, base_house_load_w, resolved_tariff, control_bus_voltage_v=control_bus_voltage_v)`.
  - Guarantees that `control_bus_voltage_v < 18.0` immediately de-energizes coils in `SimulatedBusHAL` (NO fail-open WB/HP -> `False`, NC fail-closed emergency backup -> `True`).

### 3. `set_battery_state`
```python
def set_battery_state(
    self,
    soc_pct: float,
    max_charge_w: float = 5000.0,
    max_discharge_w: float = 5000.0,
    capacity_wh: float = 10000.0,
) -> None:
```
- Validate finite values: `0.0 <= soc_pct <= 100.0`, `max_charge_w >= 0.0`, `max_discharge_w >= 0.0`, `capacity_wh > 0.0`; raise `ValueError` otherwise.
- Forward ALL 4 arguments to `self._bus_hal.set_battery_state(soc_pct, max_charge_w=max_charge_w, max_discharge_w=max_discharge_w, capacity_wh=capacity_wh)`.

### 4. `set_load_requests`
```python
def set_load_requests(
    self,
    ev_connected: bool,
    ev_requested_w: float,
    heat_pump_demand_w: float,
    critical_backup_load_w: float = 500.0,
) -> None:
```
- Validate `ev_connected` (`bool`) and finite non-negative `ev_requested_w`, `heat_pump_demand_w`, `critical_backup_load_w`; raise `ValueError` otherwise.
- Forward ALL 4 arguments (explicitly including `ev_connected`) to `self._bus_hal.set_load_requests(ev_connected, ev_requested_w, heat_pump_demand_w, critical_backup_load_w=critical_backup_load_w)`.

### 5. `inject_fault`
```python
def inject_fault(
    self,
    fault_type: str | FaultType,
    *,
    count: int = 1,
    duration_ms: int = 0,
    magnitude: float = 0.0,
) -> None:
```
- Mandatory `*` keyword-only marker before `count`, `duration_ms`, `magnitude`.
- Coerce `fault_type` via `resolved_fault = FaultType(fault_type)` (accepts both `str` and `FaultType`, raises `ValueError` on invalid values).
- Validate `count >= 0`, `duration_ms >= 0`, `math.isfinite(magnitude)` (and `magnitude >= 0.0` when `resolved_fault is FaultType.VOLTAGE_SAG`); raise `ValueError` otherwise.
- Forward `(resolved_fault, count=count, duration_ms=duration_ms, magnitude=magnitude)` to `self._bus_hal.inject_fault(...)`:
  - `VOLTAGE_SAG`: `magnitude` sets `control_bus_voltage_v = magnitude`.
  - `LATENCY_SPIKE`: `duration_ms > 100` ms triggers `LATENCY_TIMEOUT` even when `magnitude == 0.0`.
  - `CONTACT_BOUNCE`: `duration_ms` sets bounce duration cleanly without spurious bounce on `duration_ms == 0`.

### 6. `clear_faults` & `get_physical_snapshot`
- `clear_faults(self) -> None`: delegates to `self._bus_hal.clear_faults()` (restores pre-sag nominal voltage default `24.0 V`, arms backpressure clear, NEVER clears `contactor_welded` or latched `SAFE_STATE`).
- `get_physical_snapshot(self) -> PhysicalSnapshotDict`: delegates to `self._bus_hal.get_physical_snapshot()` returning the exact 17-key `PhysicalSnapshotDict`.
