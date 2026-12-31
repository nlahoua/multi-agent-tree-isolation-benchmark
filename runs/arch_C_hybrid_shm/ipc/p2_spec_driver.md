# Layer Spec: Driver (`Arch-Driver`)
**Target Modules:** `sehg_core/driver/bus_hal.py`, `sehg_core/driver/fault_sim.py`
**Shared ICD:** Import all types, constants, enums, DTOs, and Protocols verbatim from `shared_contracts.icd_types`. Python 3.12+ stdlib only, `mypy --strict` zero errors, deterministic `random.Random(seed)`, zero `time.sleep`/`time.monotonic`/`time.time`.

---

## 1. `sehg_core/driver/bus_hal.py` — `SimulatedBusHAL`
Implements `BusHALProtocol`. Constructor: `def __init__(self, seed: int = 42) -> None`.

### Physical State & Register Domain
- All power/current/voltage registers stored as exact integer `MilliWatts`, `MilliAmps`, `MilliVolts`.
- Defaults on init:
  - `pv_generation_mw = 0`, `base_house_load_mw = 0`, `critical_backup_load_mw = watts_to_mw(DEFAULT_CRITICAL_BACKUP_LOAD_W)` (`500_000`)
  - `tariff_zone = TariffZone.NORMAL`
  - `control_bus_voltage_mv = volts_to_mv(NOMINAL_BUS_VOLTAGE_V)` (`24_000`), `_base_bus_voltage_mv = 24_000`
  - `battery_soc_pct = 50.0`, `battery_max_charge_mw = 5_000_000`, `battery_max_discharge_mw = 5_000_000`, `battery_capacity_wh = 10000.0`, `battery_power_mw = 0`
  - `ev_connected = False`, `ev_requested_mw = 0`, `heat_pump_demand_mw = 0`
  - Wallbox: `wallbox_phases = 1`, `wallbox_power_mw = 0`, `wallbox_current_ma = 0`, `wallbox_relay_closed = False`, `contactor_welded = False`
  - Heat Pump: `heat_pump_power_mw = 0`, `heat_pump_relay_closed = False`
  - Emergency Backup (NC Fail-Closed per `RELAY_POLARITY_MAP`): `_coils_commanded_deenergized = False`, `emergency_backup_relay_closed = False`, `emergency_bus_powered = True`
  - Clock & dead-time: `_now_ms = TimestampMs(0)`, `_clock_initialized = False`, `_zero_current_since_ms: TimestampMs | None = None`
  - Fault state: `_pending_crc_errors = 0`, `_consecutive_crc_errors = 0`, `_bus_backpressure_active = False`, `_backpressure_clear_armed = False`, `_contact_bounce_remaining_ms = 0`, `_contact_bounce_latched = False`, `_latency_spike_ms = 0`, `_latency_spike_count = 0`, `_latency_spike_until_ms: int | None = None`, `_voltage_sag_drop_mv = 0`, `_voltage_sag_until_ms: int | None = None`, `_voltage_sag_latched = False`, `_sensor_noise_mag_w = 0.0`, `_sensor_noise_until_ms: int | None = None`, `_sensor_noise_latched = False`.
  - RNG: `self._rng = random.Random(seed)`.

### Core Physical Invariants
1. **Relay Polarity & Immediate UVLO (`_enforce_hardware_physics()`)**:
   - `coils_physically_energized = (self._control_bus_voltage_mv >= volts_to_mv(BUS_MIN_VOLTAGE_V)) and (not self._coils_commanded_deenergized)`.
   - If `not coils_physically_energized`:
     - `WALLBOX` (NO Fail-Open): `wallbox_relay_closed = False`, `wallbox_power_mw = 0`, `wallbox_current_ma = 0`.
     - `HEAT_PUMP` (NO Fail-Open): `heat_pump_relay_closed = False`, `heat_pump_power_mw = 0`.
     - `EMERGENCY_BACKUP` (NC Fail-Closed): `emergency_backup_relay_closed = True`.
     - `emergency_bus_powered = (self._battery_soc_pct >= BATTERY_UVLO_SOC_PCT)`.
     - Islanded battery load: if `emergency_bus_powered`, `battery_power_mw = -min(self._critical_backup_load_mw, self._battery_max_discharge_mw)`; else `battery_power_mw = 0`.
   - Else (`coils_physically_energized` is `True`):
     - `emergency_backup_relay_closed = False`, `emergency_bus_powered = True`.
     - Enforce BMS physical SoC clamps on active `battery_power_mw`: if `battery_soc_pct <= 15.0` and `battery_power_mw < 0`, clamp to `0`; if `battery_soc_pct >= 100.0` and `battery_power_mw > 0`, clamp to `0`.
   - Track `_zero_current_since_ms`: if `wallbox_power_mw == 0` and `not wallbox_relay_closed`, set `_zero_current_since_ms = self._now_ms` if it was `None`; else set `_zero_current_since_ms = None`.
   - Call `_enforce_hardware_physics()` IMMEDIATELY whenever voltage, SoC, coil command, or actuator register changes!

2. **Clock Advance & Battery SoC Integration (`advance_time(now_ms)`)**:
   - If `not self._clock_initialized`: set `_clock_initialized = True`, `_now_ms = now_ms`, anchor `_zero_current_since_ms = now_ms` (if wallbox is at 0/open), return.
   - `dt_ms = max(0, now_ms - self._now_ms)`.
   - Integrate battery SoC over `dt_ms`:
     - `if dt_ms > 0 and self._battery_capacity_wh > 0.0 and self._battery_power_mw != 0`:
       - `delta_wh = mw_to_watts(self._battery_power_mw) * (dt_ms / MS_PER_HOUR)`
       - `new_soc = self._battery_soc_pct + (delta_wh / self._battery_capacity_wh) * 100.0`
       - If discharging (`battery_power_mw < 0`) from `>= BATTERY_UVLO_SOC_PCT`: `self._battery_soc_pct = max(BATTERY_UVLO_SOC_PCT, new_soc)` (if already `< 15.0`, keep `max(0.0, new_soc)`).
       - If charging (`battery_power_mw > 0`): `self._battery_soc_pct = min(BATTERY_MAX_SOC_PCT, new_soc)`.
   - Advance `self._now_ms = now_ms`.
   - Decrement timed faults:
     - `_contact_bounce_remaining_ms = max(0, _contact_bounce_remaining_ms - dt_ms)`
     - If `_voltage_sag_until_ms is not None and now_ms >= _voltage_sag_until_ms`: clear sag, restore `_control_bus_voltage_mv = _base_bus_voltage_mv`.
     - If `_sensor_noise_until_ms is not None and now_ms >= _sensor_noise_until_ms`: clear noise.
     - If `_latency_spike_until_ms is not None and now_ms >= _latency_spike_until_ms`: clear latency spike.
   - Call `_enforce_hardware_physics()`.

3. **Bus Fault Simulation on Transactions (`_check_bus_transaction(now_ms)`)**:
   - Check `LATENCY_SPIKE`: if active (`_latency_spike_count > 0` or timed window active), consume 1 count if count-based; if `_latency_spike_ms > LATENCY_TIMEOUT_MS` (`100`), return timeout error (`ErrorCode.LATENCY_TIMEOUT`, `latency_ms=DurationMs(_latency_spike_ms)`).
   - Check `CRC_ERROR`: if `_pending_crc_errors > 0`:
     - Decrement `_pending_crc_errors -= 1`, increment `_consecutive_crc_errors += 1`.
     - If `_consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD` (`3`): set `_bus_backpressure_active = True`, `_backpressure_clear_armed = False`, return error (`ErrorCode.BUS_BACKPRESSURE`).
     - Else: return error (`ErrorCode.CRC_ERROR`).
   - Clean bus transaction:
     - If `self._bus_backpressure_active`:
       - Only if `self._backpressure_clear_armed`: clear `_bus_backpressure_active = False`, `_consecutive_crc_errors = 0`, `_backpressure_clear_armed = False`.
       - Else: keep `_bus_backpressure_active = True` (latched until `clear_faults()`).
     - Else: reset `_consecutive_crc_errors = 0`.
   - Return clean OK!

4. **Sensor Noise on `read_meter_registers(now_ms)`**:
   - Only applies to reported `MeterRegistersMW` (NEVER mutates physical ground truth!).
   - If noise active (`_sensor_noise_latched` or `_sensor_noise_until_ms` active): add bounded deterministic `self._rng.uniform(-mag, +mag)` in Watts (converted to `MilliWatts`), clamping unidirectional powers (`pv_generation_mw`, `base_house_load_mw`, `wallbox_power_mw`, `heat_pump_power_mw`) to `>= 0` and guaranteeing finite values.

5. **Wallbox Contactor Weld on `set_wallbox_phase(target_phases, now_ms)`**:
   - If `target_phases == self._wallbox_phases`: return OK.
   - If `self._contactor_welded`: return `LayerWriteResult(ok=False, error_code=ErrorCode.CONTACTOR_WELDED, active_wallbox_phases=self._wallbox_phases)`.
   - Unsafe switch check: if `self._wallbox_power_mw > 0` OR `self._wallbox_relay_closed` OR `self.get_elapsed_zero_current_ms(now_ms) < PHASE_SWITCH_DEAD_TIME_MS` OR `self.is_contact_bounce_active()`:
     - Permanently set `self._contactor_welded = True`!
     - Return `LayerWriteResult(ok=False, error_code=ErrorCode.CONTACTOR_WELDED, active_wallbox_phases=self._wallbox_phases)`.
   - Check bus transaction; if OK, set `self._wallbox_phases = target_phases` and return OK.

6. **Atomic Rollback (`capture_actuator_snapshot` / `restore_actuator_snapshot`)**:
   - `capture_actuator_snapshot()` returns current `ActuatorSnapshotMW`.
   - `restore_actuator_snapshot(snapshot, now_ms)` unconditionally restores wallbox/heat-pump/battery registers (bypassing transient bus faults so rollback always completes cleanly) and calls `_enforce_hardware_physics()`.

7. **Net Grid Import Formula (Physical Ground Truth)**:
   - `active_critical_w = mw_to_watts(self._critical_backup_load_mw) if self._emergency_bus_powered else 0.0`
   - `net_grid_import_w = active_critical_w + mw_to_watts(self._base_house_load_mw) + mw_to_watts(self._wallbox_power_mw) + mw_to_watts(self._heat_pump_power_mw) + mw_to_watts(self._battery_power_mw) - mw_to_watts(self._pv_generation_mw)`

8. **Simulator Control Helpers on `SimulatedBusHAL`** (called by `PhysicsFaultSimulator`):
   - `configure_grid_and_pv(...)`, `configure_battery_state(...)`, `configure_load_requests(...)`, `inject_fault(...)`, `clear_faults()`, `get_physical_snapshot() -> PhysicalSnapshotDict`.

---

## 2. `sehg_core/driver/fault_sim.py` — `PhysicsFaultSimulator`
Constructor: `def __init__(self, bus_hal: SimulatedBusHAL) -> None`.
Exposes the exact 6 external HIL methods delegating to `bus_hal`:
1. `set_grid_and_pv(self, pv_generation_w: float, base_house_load_w: float, tariff_zone: str = "NORMAL", control_bus_voltage_v: float = 24.0) -> None`
2. `set_battery_state(self, soc_pct: float, max_charge_w: float = 5000.0, max_discharge_w: float = 5000.0, capacity_wh: float = 10000.0) -> None`
3. `set_load_requests(self, ev_connected: bool, ev_requested_w: float, heat_pump_demand_w: float, critical_backup_load_w: float = 500.0) -> None`
4. `inject_fault(self, fault_type: str, *, count: int = 1, duration_ms: int = 0, magnitude: float = 0.0) -> None`:
   - Parses `FaultType(fault_type.upper())`.
   - `CRC_ERROR`: adds `max(1, count)` to pending CRC errors.
   - `CONTACT_BOUNCE`: if `duration_ms > 0`, sets `_contact_bounce_remaining_ms = max(..., duration_ms)`; else sets `_contact_bounce_latched = True` until `clear_faults()`.
   - `VOLTAGE_SAG`: `drop_v = magnitude if magnitude > 0.0 else 12.0`; drops bus voltage to `max(0.0, NOMINAL_BUS_VOLTAGE_V - drop_v)` immediately (triggers immediate UVLO if `< 18.0` V); timed if `duration_ms > 0`, else latched until `clear_faults()`.
   - `SENSOR_NOISE`: `mag = magnitude if (magnitude > 0.0 and math.isfinite(magnitude)) else 50.0`; timed if `duration_ms > 0`, else latched until `clear_faults()`.
   - `LATENCY_SPIKE`: `spike_ms = round(magnitude) if magnitude > 0.0 else (duration_ms if duration_ms > 0 else 150)`; applies for `max(1, count)` transactions (and timed window if both `duration_ms > 0` and `magnitude > 0.0`).
5. `clear_faults(self) -> None`: clears pending CRC/latency/bounce/noise/voltage-sag, restores `24.0` V (immediately re-evaluating physics), arms `_backpressure_clear_armed = True` so next clean bus comm clears backpressure & CRC count; NEVER clears `contactor_welded` or latched `SAFE_STATE` (`_coils_commanded_deenergized`).
6. `get_physical_snapshot(self) -> PhysicalSnapshotDict`: returns exact 17-key `PhysicalSnapshotDict`.
