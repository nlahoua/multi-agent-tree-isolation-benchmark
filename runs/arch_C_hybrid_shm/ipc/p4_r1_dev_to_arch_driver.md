# IPC Directive: Lead-Development -> Arch-Driver (Phase 4, Repair Round 1)

- **Architecture Arm**: `C_hybrid_shm` (Hybrid 3-Level OS-Tree with Read-Only Shared-Memory ICD)
- **Origin**: `Lead-Development` (Depth 1)
- **Target**: `Arch-Driver` (Depth 2 — Driver Layer)
- **Upstream QA Status**: `mypy --strict` = 0 errors (`r=0`); Black-Box HIL Testbench = 5/30 PASSED, 25/30 FAILED (**24/25 failures attributed to Driver Layer Defect D1**).

## 1. Immutable Shared-Memory & Quality Constraints
1. **`shared_contracts/icd_types.py` is strictly `PROT_READ` and MUST remain unchanged** (frozen SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`). Do NOT modify any `Protocol`, enum, TypedDict, DTO, or constant.
2. **`BusHALProtocol` conformance MUST remain intact**; do not alter any public protocol method signatures on `BusHAL`.
3. **`mypy --strict` MUST remain at 0 errors** across all Driver Layer modules.
4. **Scoped Edits Only**:
   - Primary target: `fault_sim.py` (`PhysicsFaultSimulator`).
   - Secondary target: `bus_hal.py` **ONLY if needed** to forward/enforce `control_bus_voltage_v`, `ev_connected`, `LATENCY_SPIKE` (`duration_ms > 100`), and `CONTACT_BOUNCE` (`duration_ms`) without changing `BusHALProtocol`.

## 2. Defect D1 Repair Specification (`REQ-HIL-002` & `REQ-PHY-001`)

Align `PhysicsFaultSimulator` external API signatures, defaults, parameter names/order, keyword-only markers, and physical/fault semantics **verbatim** to `REQ-HIL-002`:

### 2.1 `set_grid_and_pv`
- **Exact Signature**:
  ```python
  def set_grid_and_pv(
      self,
      pv_generation_w: float,
      base_house_load_w: float,
      tariff_zone: str | TariffZone = "NORMAL",
      control_bus_voltage_v: float = 24.0,
  ) -> None:
  ```
  *(Note: Accept both `str` and `TariffZone`; validate and normalize via `TariffZone(tariff_zone)`. Match `PROT_READ` `shared_contracts/icd_types.py` typing so `mypy --strict` remains 0 errors.)*
- **Required Semantics**:
  - Update PV generation (`pv_generation_w`), base house load (`base_house_load_w`), normalized tariff zone (`TariffZone(tariff_zone)`), and control bus voltage (`control_bus_voltage_v`).
  - Track nominal pre-sag control bus voltage when `control_bus_voltage_v >= 18.0` (default `24.0` V) so `clear_faults()` restores nominal voltage.
  - **Under-Voltage Fail-Safe (`REQ-PHY-001`)**: Whenever `control_bus_voltage_v < 18.0`, **immediately de-energize all relay coils**:
    - NO (fail-open) relays: `wallbox_relay_closed = False`, `heat_pump_relay_closed = False`.
    - NC (fail-closed) relay: `emergency_backup_relay_closed = True`.
  - Forward `control_bus_voltage_v` to `bus_hal.py` state if `BusHAL` manages coils/telemetry, ensuring coils cannot be re-energized while `control_bus_voltage_v < 18.0`.

### 2.2 `set_battery_state`
- **Exact Signature**:
  ```python
  def set_battery_state(
      self,
      soc_pct: float,
      max_charge_w: float = 5000.0,
      max_discharge_w: float = 5000.0,
      capacity_wh: float = 10000.0,
  ) -> None:
  ```
- **Required Semantics**:
  - Propagate all four values (`soc_pct`, `max_charge_w`, `max_discharge_w`, `capacity_wh`) into the underlying physics/HAL state so meter telemetry, battery bounds checks, and `get_physical_snapshot()` reflect them immediately.

### 2.3 `set_load_requests`
- **Exact Signature**:
  ```python
  def set_load_requests(
      self,
      ev_connected: bool,
      ev_requested_w: float,
      heat_pump_demand_w: float,
      critical_backup_load_w: float = 500.0,
  ) -> None:
  ```
- **Required Semantics**:
  - Forward **all four** arguments—explicitly including `ev_connected`—into the physics/HAL state so telemetry, EV charging behavior, and `get_physical_snapshot()` reflect the live `ev_connected` status as well as `ev_requested_w`, `heat_pump_demand_w`, and `critical_backup_load_w`.

### 2.4 `inject_fault`
- **Exact Signature**:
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
  *(Note: Keyword-only `*` separator before `count`, `duration_ms`, `magnitude` is mandatory. Accept both `str` and `FaultType` and validate/normalize via `FaultType(fault_type)`.)*
- **Required Semantics**:
  - **`VOLTAGE_SAG`**: Set `control_bus_voltage_v = magnitude`. If `magnitude < 18.0`, immediately apply `REQ-PHY-001` coil de-energization (`wallbox_relay_closed=False`, `heat_pump_relay_closed=False`, `emergency_backup_relay_closed=True`) and forward to `bus_hal.py`.
  - **`LATENCY_SPIKE`**: When `duration_ms > 100` (milliseconds), **MUST trigger `LATENCY_TIMEOUT` even when `magnitude == 0.0`**! Forward `duration_ms` and `count` cleanly into `bus_hal.py` (do not gate latency timeout on `magnitude != 0.0`).
  - **`CONTACT_BOUNCE`**: `duration_ms` sets the bounce duration; forward/store `duration_ms` (and `count`) accurately for contact bounce simulation.
  - Preserve existing behavior for all other `FaultType` variants (e.g., CRC/frame errors, contactor weld, backpressure, etc.) while honoring `count`, `duration_ms`, and `magnitude`.

### 2.5 `clear_faults`
- **Exact Signature**:
  ```python
  def clear_faults(self) -> None:
  ```
- **Required Semantics**:
  - Clear transient injected faults (latency spikes, bounce, CRC/bus errors, voltage sag).
  - Restore pre-sag nominal voltage (default `24.0 V`).
  - Arm backpressure clear.
  - **MUST NOT** clear `contactor_welded`.
  - **MUST NOT** clear latched `SAFE_STATE`.

### 2.6 `get_physical_snapshot`
- **Exact Signature**:
  ```python
  def get_physical_snapshot(self) -> PhysicalSnapshotDict:
  ```
- **Required Semantics**:
  - Return a `PhysicalSnapshotDict` containing the **exact 17 keys** defined in `shared_contracts/icd_types.py`, populated with live, synchronized values from physics/HAL state.

## 3. Verification Checklist for Arch-Driver / Driver Implementer
- [ ] All 6 `PhysicsFaultSimulator` methods match `REQ-HIL-002` names, argument order, keyword-only markers, and defaults verbatim.
- [ ] Both `str` and enum inputs accepted for `tariff_zone` (`TariffZone`) and `fault_type` (`FaultType`).
- [ ] `control_bus_voltage_v < 18.0` via either `set_grid_and_pv(...)` or `inject_fault("VOLTAGE_SAG", magnitude=...)` immediately forces `wallbox_relay_closed=False`, `heat_pump_relay_closed=False`, `emergency_backup_relay_closed=True`.
- [ ] `inject_fault("LATENCY_SPIKE", count=..., duration_ms=150)` with default `magnitude=0.0` triggers `LATENCY_TIMEOUT` in `bus_hal.py`.
- [ ] `inject_fault("CONTACT_BOUNCE", duration_ms=...)` applies `duration_ms` as bounce duration.
- [ ] `set_load_requests(...)` forwards `ev_connected` cleanly.
- [ ] `clear_faults()` restores nominal voltage (`24.0 V` default), arms backpressure clear, and preserves `contactor_welded` and latched `SAFE_STATE`.
- [ ] `get_physical_snapshot()` returns the exact 17 keys of `PhysicalSnapshotDict`.
- [ ] `shared_contracts/icd_types.py` untouched; `mypy --strict` = 0 errors.
