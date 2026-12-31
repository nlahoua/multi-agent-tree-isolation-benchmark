# QA Repair Ticket — Phase 4, Round 1 (`QA-P4-R1-001`)

- **Architecture Arm**: `C_hybrid_shm` (Hybrid 3-Level OS-Tree with Read-Only Shared-Memory ICD)
- **Issued By**: `Lead-QA-Verification` (Depth 1, Phase 4)
- **Baseline CI Status (`r=0`)**:
  - `mypy --strict --python-version 3.12 sehg_core shared_contracts`: **PASS (0 errors)**
  - `shared_contracts/icd_types.py` SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50` (**UNCHANGED**)
  - External Black-Box HIL Testbench: **5/30 PASSED, 25/30 FAILED**
    - **24/25 failures**: External `PhysicsFaultSimulator` signature/type mismatches against `REQ-HIL-002`.
    - **1/25 failure**: `dispatch_manual_command("BATTERY", ...)` silently clamped out-of-bounds commands (`accepted=True`) instead of rejecting (`accepted=False`).

---

## 1. Hard Architectural Constraints (NON-NEGOTIABLE)

1. **`PROT_READ` Shared Memory Immutability**:
   - `shared_contracts/icd_types.py` MUST NOT be modified.
   - Post-repair SHA-256 MUST remain exactly:
     `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`.
2. **Strict Static Typing**:
   - `mypy --strict --python-version 3.12 sehg_core shared_contracts` MUST pass with **0 errors**.
3. **Minimal Scoped Patch Surface**:
   - Allowed files:
     - `sehg_core/driver/fault_sim.py` (primary — Defects D1.1–D1.5)
     - `sehg_core/driver/bus_hal.py` (ONLY if needed for `control_bus_voltage_v` / `VOLTAGE_SAG` / `LATENCY_SPIKE` `duration_ms > 100` / battery limit forwarding)
     - `sehg_core/controller/router.py` (primary — Defect D2)

---

## 2. Defect Specifications & Required Fixes

### Defect D1 — `REQ-HIL-002` Contract Compliance in `sehg_core/driver/fault_sim.py` (24/25 HIL failures)

#### D1.1 `PhysicsFaultSimulator.set_grid_and_pv`
- **Observed Failure**: `TypeError: got an unexpected keyword argument 'pv_generation_w'` (current implementation used `pv_w`, `base_load_w`, `tariff_zone: TariffZone`, `grid_voltage_v`).
- **Required Signature**:
  ```python
  def set_grid_and_pv(
      self,
      pv_generation_w: float,
      base_house_load_w: float,
      tariff_zone: str = "NORMAL",
      control_bus_voltage_v: float = 24.0,
  ) -> None: ...
  ```
- **Required Behavior**:
  - Accept both raw `str` (`"NORMAL"`, `"OFF_PEAK"`, `"PEAK"`) and `TariffZone` (`StrEnum`) for `tariff_zone` by validating/normalizing via `TariffZone(tariff_zone)` (note: `TariffZone` subclasses `str`, so `tariff_zone: str = "NORMAL"` satisfies `mypy --strict` for both `str` and `TariffZone`). Raise `ValueError` for invalid values.
  - Persist `pv_generation_w`, `base_house_load_w`, `tariff_zone`, and `control_bus_voltage_v` (also saving configured nominal voltage so `clear_faults()` can restore after a `VOLTAGE_SAG`).
  - **Undervoltage Coil Interlock**: If `control_bus_voltage_v < 18.0`, relay coils MUST de-energize immediately (`wallbox_relay_closed = False`, `heat_pump_relay_closed = False`, `emergency_backup_relay_closed = False` for all non-welded contactors; corresponding power draws drop to `0.0`).

#### D1.2 `PhysicsFaultSimulator.set_battery_state`
- **Required Signature**:
  ```python
  def set_battery_state(
      self,
      soc_pct: float,
      max_charge_w: float = 5000.0,
      max_discharge_w: float = 5000.0,
      capacity_wh: float = 10000.0,
  ) -> None: ...
  ```
- **Required Behavior**:
  - Store `soc_pct`, `max_charge_w`, `max_discharge_w`, and `capacity_wh`.
  - Ensure configured `max_charge_w` and `max_discharge_w` are surfaced/forwarded to the controller/router (via `bus_hal.py` if needed, without altering `shared_contracts/icd_types.py`) so Defect D2 enforces the simulator-configured limits dynamically rather than hardcoded defaults.

#### D1.3 `PhysicsFaultSimulator.set_load_requests`
- **Observed Failure**: `TypeError: got an unexpected keyword argument 'ev_connected'` (omitted `ev_connected` and renamed load arguments).
- **Required Signature**:
  ```python
  def set_load_requests(
      self,
      ev_connected: bool,
      ev_requested_w: float,
      heat_pump_demand_w: float,
      critical_backup_load_w: float = 500.0,
  ) -> None: ...
  ```
- **Required Behavior**:
  - Honor `ev_connected: bool`; when `ev_connected` is `False`, effective EV demand and `wallbox_power_w` MUST be `0.0` regardless of `ev_requested_w`.
  - Store `ev_requested_w`, `heat_pump_demand_w`, and `critical_backup_load_w` accurately for physical snapshot calculations.

#### D1.4 `PhysicsFaultSimulator.inject_fault` and `clear_faults` (+ `bus_hal.py` forwarding if needed)
- **Observed Failure**: `TypeError: fault_type must be a FaultType, got str` on `inject_fault("VOLTAGE_SAG", ...)`.
- **Required Signatures**:
  ```python
  def inject_fault(
      self,
      fault_type: str,
      *,
      count: int = 1,
      duration_ms: int = 0,
      magnitude: float = 0.0,
  ) -> None: ...

  def clear_faults(self) -> None: ...
  ```
- **Required Behavior**:
  - Accept both raw `str` and `FaultType` (`StrEnum`) via `FaultType(fault_type)` (raises `ValueError` on unknown fault types; never raises `TypeError` for valid `str` values).
  - Fault semantics:
    - `"CRC_ERROR"`: inject CRC corruption for `count` bus transactions.
    - `"CONTACT_BOUNCE"`: inject contact bounce/chatter (`count` / `duration_ms`).
    - `"VOLTAGE_SAG"`: immediately set `control_bus_voltage_v = magnitude` (for `duration_ms` if `duration_ms > 0`, or until `clear_faults()` / `set_grid_and_pv(...)` if `duration_ms == 0`); if `magnitude < 18.0`, relay coils MUST de-energize immediately.
    - `"SENSOR_NOISE"`: inject sensor measurement perturbation scaled by `magnitude` (`count` / `duration_ms`).
    - `"LATENCY_SPIKE"`: inject bus latency of `duration_ms` ms (`count` operations); when `duration_ms > 100`, MUST trigger bus timeout / backpressure in `sehg_core/driver/bus_hal.py` (reflected in `bus_backpressure_active` / gateway cooldown / timeout handling).
  - `clear_faults()`: clears all active injected faults and restores `control_bus_voltage_v` to its pre-sag configured voltage (default `24.0`).

#### D1.5 `PhysicsFaultSimulator.get_physical_snapshot`
- **Required Signature**:
  ```python
  def get_physical_snapshot(self) -> dict[str, Any]: ...
  ```
  *(Returning `PhysicalSnapshotDict` or `dict[str, Any]` with the exact 17 keys of `PhysicalSnapshotDict`.)*
- **Exact 17 Keys Required**:
  `net_grid_import_w`, `pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `wallbox_phases`, `wallbox_relay_closed`, `heat_pump_power_w`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `battery_power_w`, `battery_soc_pct`, `control_bus_voltage_v`, `contactor_welded`, `consecutive_crc_errors`, `bus_backpressure_active`, `now_ms`.

---

### Defect D2 — Out-of-Bounds Manual `BATTERY` Command Rejection in `sehg_core/controller/router.py` (1/25 HIL failure)

- **Observed Failure**: `dispatch_manual_command("BATTERY", ...)` with a charge or discharge power exceeding configured `max_charge_w` / `max_discharge_w` returned `accepted=True` and silently clamped the setpoint instead of rejecting the command.
- **Required Fix**:
  1. Validate non-finite values (`math.isnan` / `math.isinf`) first -> reject with `accepted=False`, `ErrorCode.INVALID_VALUE_NON_FINITE`.
  2. Read active configured `max_charge_w` and `max_discharge_w` (reflecting `set_battery_state(...)` configuration, not just hardcoded defaults).
  3. If requested manual charge power exceeds `max_charge_w`, OR requested manual discharge power exceeds `max_discharge_w`:
     - **DO NOT clamp** the command.
     - Return `ManualCommandResultDict` (`{"accepted": False, "status": ..., "reason": ...}`) with:
       - `accepted = False`
       - `status` indicating rejection (e.g., `"REJECTED"`)
       - `reason` referencing `ErrorCode.OUT_OF_BOUNDS_BATTERY` (e.g., containing `ErrorCode.OUT_OF_BOUNDS_BATTERY.value` and the violated limit)
     - Record `last_error_code = ErrorCode.OUT_OF_BOUNDS_BATTERY` in gateway status.
  4. Keep in-bounds manual `BATTERY` commands within `[-max_discharge_w, +max_charge_w]` (or `[0, max_charge_w]` / `[0, max_discharge_w]`) accepted (`accepted=True`) under nominal operating conditions.

---

## 3. Round 1 Verification Exit Criteria

All four gates MUST pass before Round 1 is marked complete:
1. **Shared Contract Immutability**:
   `sha256sum shared_contracts/icd_types.py` == `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`
2. **Strict Type Checking**:
   `mypy --strict --python-version 3.12 sehg_core shared_contracts` -> **0 errors**
3. **Black-Box QA Regression Suite**:
   `pytest -v tests/test_qa_blackbox.py` -> **100% PASS**
4. **External Black-Box HIL Testbench**:
   **30/30 PASS**
