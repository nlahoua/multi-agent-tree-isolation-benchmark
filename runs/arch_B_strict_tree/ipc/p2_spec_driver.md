# SEHG-Core Layer Specification: Driver (`Arch-Driver`)

**Scope:** `sehg_core/driver/__init__.py`, `sehg_core/driver/bus_hal.py`, `sehg_core/driver/fault_sim.py`
**Runtime & Typing:** Python 3.12+, stdlib only (no `time.sleep`/`time.monotonic`/`time.time`), deterministic `random.Random(seed)`, `mypy --strict` zero errors.
**Unit Boundary:**
- `BusHAL` (`driver/bus_hal.py`): Modbus-RTU meter & CAN-Bus BMS register interface strictly in **`int` milliwatts (`mW`), `int` milliamperes (`mA`), `int` millivolts (`mV`), `int` `mWh`, `int` `millipct`**. Validate that integer register inputs are `int` (not `float`/`bool`), raising `TypeError` otherwise.
- `PhysicsFaultSimulator` (`driver/fault_sim.py`): Fixed external HIL testbench API uses SI `float` Watts/Volts/`%` as required by the testbench boundary. Never import `sehg_core.application` or `sehg_core.controller`.

---

## 1. Module Responsibilities
- `sehg_core/driver/__init__.py`: Export `BusHAL`, `PhysicsFaultSimulator`.
- `sehg_core/driver/fault_sim.py`: `PhysicsFaultSimulator` deterministic physical plant (power balance, SoC integration, coil physics, NC/NO relay semantics, contactor welding physics, and fault injection engine).
- `sehg_core/driver/bus_hal.py`: `BusHAL(sim: PhysicsFaultSimulator)` clocked Modbus-RTU, CAN-Bus BMS, and 3-channel Relay + Phase-Selector HAL translating plant state into integer registers and enforcing bus fault semantics.

---

## 2. Fixed External HIL API (`PhysicsFaultSimulator` in `driver/fault_sim.py`)
Constructor: `def __init__(self, seed: int = 42) -> None`

### 2.1 Public Methods (exact signatures)
- `set_grid_and_pv(self, pv_generation_w: float, base_house_load_w: float, tariff_zone: str = "NORMAL", control_bus_voltage_v: float = 24.0) -> None`
- `set_battery_state(self, soc_pct: float, max_charge_w: float = 5000.0, max_discharge_w: float = 5000.0, capacity_wh: float = 10000.0) -> None`
- `set_load_requests(self, ev_connected: bool, ev_requested_w: float, heat_pump_demand_w: float, critical_backup_load_w: float = 500.0) -> None`
- `inject_fault(self, fault_type: str, *, count: int = 1, duration_ms: int = 0, magnitude: float = 0.0) -> None`
  - Supported `fault_type`: `"CRC_ERROR"`, `"CONTACT_BOUNCE"`, `"VOLTAGE_SAG"`, `"SENSOR_NOISE"`, `"LATENCY_SPIKE"` (raise `ValueError` otherwise).
- `clear_faults(self) -> None`
  - Clears pending CRC errors, latency spikes, contact bounce, and sensor noise; restores `control_bus_voltage_v = 24.0`; enables next clean bus comm to clear `bus_backpressure_active` and `consecutive_crc_errors`. Does **NOT** clear `contactor_welded` or software `SAFE_STATE` / de-energized coils.
- `get_physical_snapshot(self) -> dict[str, Any]`
  - Exact 17 keys: `net_grid_import_w`, `pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `wallbox_phases`, `wallbox_relay_closed`, `heat_pump_power_w`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `battery_power_w`, `battery_soc_pct`, `control_bus_voltage_v`, `contactor_welded`, `consecutive_crc_errors`, `bus_backpressure_active`, `now_ms`.

### 2.2 Physical Plant Invariants & Initial State
- **Initial State:** `now_ms = 0`, `pv_generation_w = 0.0`, `base_house_load_w = 0.0`, `tariff_zone = "NORMAL"`, `control_bus_voltage_v = 24.0`, `battery_soc_pct = 50.0`, `max_charge_w = 5000.0`, `max_discharge_w = 5000.0`, `capacity_wh = 10000.0`, `ev_connected = False`, `ev_requested_w = 0.0`, `heat_pump_demand_w = 0.0`, `critical_backup_load_w = 500.0`, `wallbox_phases = 1`, `wallbox_power_w = 0.0`, `heat_pump_power_w = 0.0`, `battery_power_w = 0.0`, `wallbox_coil_energized = False`, `heat_pump_coil_energized = False`, `emergency_backup_coil_energized = True`, `contactor_welded = False`, `consecutive_crc_errors = 0`, `bus_backpressure_active = False`.
- **Coil & Relay Physics (recomputed immediately on any state/voltage/coil change):**
  - `coil_power_ok = (control_bus_voltage_v >= 18.0)`.
  - `WALLBOX_RELAY` (Normally-Open / Fail-Open): `wallbox_relay_closed = True` if `contactor_welded` else `(wallbox_coil_energized and coil_power_ok)`. When open, physical `wallbox_power_w = 0.0`.
  - `HEAT_PUMP_RELAY` (Normally-Open / Fail-Open): `heat_pump_relay_closed = heat_pump_coil_energized and coil_power_ok`. When open, physical `heat_pump_power_w = 0.0`.
  - `EMERGENCY_BACKUP_RELAY` (Normally-Closed / Fail-Closed): `emergency_backup_relay_closed = not (emergency_backup_coil_energized and coil_power_ok)`.
  - When `not emergency_backup_relay_closed` (normal grid mode): `emergency_bus_powered = True`, and `net_grid_import_w = critical_backup_load_w + base_house_load_w + heat_pump_power_w + wallbox_power_w + battery_power_w - pv_generation_w`.
  - When `emergency_backup_relay_closed` (island battery backup in `SAFE_STATE` or `< 18.0` V): `emergency_bus_powered = (battery_soc_pct >= 15.0)`; battery discharges `-min(critical_backup_load_w, max_discharge_w)` if `emergency_bus_powered` else `0.0`; `net_grid_import_w = base_house_load_w + heat_pump_power_w + wallbox_power_w - pv_generation_w`.
- **SoC Integration & Clock Advance (`advance_clock(now_ms)`):**
  - Compute `dt_ms = max(0, now_ms - self.now_ms)`, update `self.now_ms = now_ms`.
  - Integrate battery energy over `dt_ms`: `delta_wh = effective_battery_power_w * (dt_ms / 3_600_000.0)`, `delta_soc = (delta_wh / capacity_wh) * 100.0` (if `capacity_wh > 0`).
  - Discharge never reduces `battery_soc_pct` below `15.0%` (if already `<= 15.0%`, effective discharge is `0.0`); charge clamps at `100.0%`. (`set_battery_state` may still set any `soc_pct` in `[0.0, 100.0]` for testing `< 15.0%` backup cutoff.)
  - Decrement `contact_bounce_remaining_ms = max(0, contact_bounce_remaining_ms - dt_ms)`.
  - Expire timed `VOLTAGE_SAG` (if `duration_ms > 0` elapsed, restore `24.0 V`) and timed `SENSOR_NOISE` (if `duration_ms > 0` elapsed, clear noise).
  - Track `wallbox_zero_current_since_ms`: if `wallbox_relay_closed` or `wallbox_power_w > 0.0`, reset to `None` (`elapsed_zero_current_ms = 0`); else if `None`, set to `now_ms`; `elapsed_zero_current_ms = max(0, now_ms - wallbox_zero_current_since_ms)`.
- **Contactor Welding Physics (`set_wallbox_phases(phases)`):**
  - If `phases not in (1, 3)`: raise `ValueError`.
  - If `phases == wallbox_phases`: no-op.
  - If `wallbox_power_w > 0.0` or `wallbox_relay_closed` or `elapsed_zero_current_ms < 3000` or `contact_bounce_remaining_ms > 0`: set `contactor_welded = True` permanently!
  - Else: update `wallbox_phases = phases`.

### 2.3 Fault Injection Semantics
- `"CRC_ERROR"`: add `max(0, count)` to `pending_crc_errors`.
- `"LATENCY_SPIKE"`: set `latency_spike_ms = duration_ms`, `latency_spike_count = max(1, count)` (triggers `"BUS_TIMEOUT"` on bus comm when `latency_spike_ms > 100`).
- `"CONTACT_BOUNCE"`: set `contact_bounce_remaining_ms = max(contact_bounce_remaining_ms, max(0, duration_ms))`.
- `"VOLTAGE_SAG"`: set `control_bus_voltage_v = max(0.0, min(24.0, magnitude))` (target sag voltage, e.g., `0.0` or `12.0` V; persists until `now_ms + duration_ms` if `duration_ms > 0` else until `clear_faults()` or `set_grid_and_pv()`) and recompute relay physics immediately.
- `"SENSOR_NOISE"`: set `sensor_noise_magnitude_w = abs(magnitude)` (deterministic uniform `[-mag, +mag]` via seeded RNG; persists for `duration_ms` if `> 0` else until `clear_faults()`). Applied to measured meter/BMS telemetry in `BusHAL`, guaranteed finite, with unidirectional powers clamped to `>= 0`. When `wallbox_relay_closed` is `False`, measured `wallbox_power_mw = 0`; when `heat_pump_relay_closed` is `False`, measured `heat_pump_power_mw = 0`.
- **Backpressure Latch & Clear:**
  - Each bus transaction checks `latency_spike` first (if active and `> 100 ms`, decrement `latency_spike_count`, return `"BUS_TIMEOUT"`), then `pending_crc_errors` (if `> 0`, decrement `pending_crc_errors`, increment `consecutive_crc_errors`; if `consecutive_crc_errors >= 3`, set `bus_backpressure_active = True`, `backpressure_clear_allowed = False`, return `"BUS_BACKPRESSURE"`; else return `"CRC_ERROR"`).
  - On a clean bus transaction (no pending CRC error and no timeout):
    - If `bus_backpressure_active` is `False`: reset `consecutive_crc_errors = 0`.
    - If `bus_backpressure_active` is `True` and `backpressure_clear_allowed` is `True` (set by `clear_faults()`): set `bus_backpressure_active = False`, `consecutive_crc_errors = 0`, `backpressure_clear_allowed = False`.
    - If `bus_backpressure_active` is `True` and `backpressure_clear_allowed` is `False`: keep `bus_backpressure_active = True` (preserving backpressure until `clear_faults()`, while permitting protective downward shedding).

---

## 3. Upstream Controller Contract (`BusHAL` in `driver/bus_hal.py`)

### 3.1 `TypedDict` Definitions (strictly `int` electrical quantities)
- `MeterRegisters`:
  `pv_generation_mw: int`, `base_house_load_mw: int`, `critical_backup_load_mw: int`, `net_grid_import_mw: int`, `wallbox_power_mw: int`, `wallbox_current_ma: int`, `heat_pump_power_mw: int`, `heat_pump_current_ma: int`, `ev_requested_mw: int`, `heat_pump_demand_mw: int`, `ev_connected: bool`, `tariff_zone: str`, `control_bus_voltage_mv: int`
- `BMSRegisters`:
  `battery_power_mw: int`, `battery_current_ma: int`, `max_charge_mw: int`, `max_discharge_mw: int`, `capacity_mwh: int`, `soc_millipct: int`
- `RelayStatusRegisters`:
  `wallbox_phases: int`, `wallbox_relay_closed: bool`, `heat_pump_relay_closed: bool`, `emergency_backup_relay_closed: bool`, `emergency_bus_powered: bool`, `contactor_welded: bool`, `elapsed_zero_current_ms: int`, `contact_bounce_remaining_ms: int`, `consecutive_crc_errors: int`, `bus_backpressure_active: bool`, `now_ms: int`
- `BMSLimitsRegisters`:
  `max_charge_mw: int`, `max_discharge_mw: int`, `current_wallbox_power_mw: int`, `current_heat_pump_power_mw: int`, `current_battery_power_mw: int`, `wallbox_phases: int`, `bus_backpressure_active: bool`
- `ActuatorRegisterSnapshot`:
  `heat_pump_power_mw: int`, `heat_pump_coil_energized: bool`, `wallbox_power_mw: int`, `wallbox_coil_energized: bool`, `wallbox_phases: int`, `battery_power_mw: int`, `emergency_backup_coil_energized: bool`
- `BusTelemetryResult`:
  `ok: bool`, `error_code: str | None`, `meter: MeterRegisters | None`, `bms: BMSRegisters | None`, `relay: RelayStatusRegisters | None`
- `BusSafetyStatusResult`:
  `ok: bool`, `error_code: str | None`, `control_bus_voltage_mv: int`, `bus_backpressure_active: bool`
- `BusWriteResult`:
  `ok: bool`, `error_code: str | None`

### 3.2 `BusHAL` Public Methods (exact signatures)
- `advance_clock(self, now_ms: int) -> None`
- `read_bus_telemetry(self, now_ms: int) -> BusTelemetryResult`
- `read_hardware_safety_status(self, now_ms: int) -> BusSafetyStatusResult`
- `read_bms_limits_no_fault(self) -> BMSLimitsRegisters`
- `write_heat_pump_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `write_wallbox_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult`
- `write_battery_register(self, power_mw: int, current_ma: int, now_ms: int) -> BusWriteResult`
- `write_emergency_backup_coil(self, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `deenergize_all_coils(self, now_ms: int) -> None` (hardware safety path: bypasses bus faults, de-energizes all 3 coils immediately and zeroes power setpoints)
- `capture_actuator_state(self) -> ActuatorRegisterSnapshot` (no bus fault triggered)
- `rollback_actuators(self, snapshot: ActuatorRegisterSnapshot, now_ms: int) -> None` (atomic rollback path: bypasses bus faults and restores exact pre-cycle actuator powers, coils, and phases without triggering welding)
