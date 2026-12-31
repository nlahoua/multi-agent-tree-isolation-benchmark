# Worker Spec: `Worker-Drv-BusHAL` -> `sehg_core/driver/bus_hal.py`

## 1. Shared-Memory ICD Requirement (IMMUTABLE)
You have `[PROT_READ SHARED MEMORY: shared_contracts/icd_types.py]` mounted read-only (Frozen SHA-256: `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).
- Import ALL types, conversion helpers, constants, enums, DTOs, and `BusHALProtocol` verbatim from `shared_contracts.icd_types`.
- Do NOT redefine duplicate constants, enums, DTOs, or protocols.
- Match the exact field names, types, and constructor signatures of `PhysicalSnapshotDict`, `MeterRegistersMW`, `ActuatorRegisterCmdMW`, `ActuatorSnapshotMW`, `BusReadResult`, `LayerWriteResult`, `ErrorCode`, and `BusHALProtocol` as defined in `shared_contracts/icd_types.py`.

## 2. Target Class
Implement `SimulatedBusHAL(seed: int = 42)` satisfying `BusHALProtocol` in `sehg_core/driver/bus_hal.py`.
- Use Python stdlib only (`math`, `random`, `typing`, etc.) plus `shared_contracts.icd_types`.
- Store all electrical/power hardware registers as integer `mW` (`MilliWatts`), `mA` (`MilliAmps`), `mV` (`MilliVolts`) internally.

## 3. Initial Hardware State (`__init__(self, seed: int = 42)`)
- PRNG: `self._rng = random.Random(seed)` (used exclusively for `SENSOR_NOISE`).
- Time: `self._last_time_ms: Optional[TimestampMs] = None`.
- Control bus & coils:
  - `_control_bus_voltage_mv = volts_to_mv(NOMINAL_BUS_VOLTAGE_V)` (`24000`)
  - `_coils_commanded_deenergized = False`
  - `_emergency_backup_relay_closed = False` (NC relay held open by energized coil)
  - `_backup_bus_powered = True`
- Grid / PV / Loads / Tariff:
  - `_grid_connected = True`
  - `_grid_voltage_mv = volts_to_mv(NOMINAL_PHASE_VOLTAGE_V)` (`230000`)
  - `_tariff_zone = TariffZone.NORMAL`
  - `_pv_generation_mw = MilliWatts(0)`
  - `_base_load_mw = MilliWatts(0)`
  - `_critical_backup_load_mw = watts_to_mw(DEFAULT_CRITICAL_BACKUP_LOAD_W)` (`500000`)
  - `_wallbox_request_mw = MilliWatts(0)`
  - `_heat_pump_request_mw = MilliWatts(0)`
- Battery (sign convention: `+` = charging, `-` = discharging):
  - `_battery_soc_pct: float = 50.0`
  - `_battery_max_charge_mw = watts_to_mw(DEFAULT_BATTERY_MAX_CHARGE_W)` (`5000000`)
  - `_battery_max_discharge_mw = watts_to_mw(DEFAULT_BATTERY_MAX_DISCHARGE_W)` (`5000000`)
  - `_battery_capacity_wh: float = DEFAULT_BATTERY_CAPACITY_WH` (`10000.0`)
  - `_battery_power_mw = MilliWatts(0)`
- Actuators & Contactor:
  - `_wallbox_phases: WallboxPhase = 1`
  - `_wallbox_power_mw = MilliWatts(0)`, `_wallbox_relay_closed = False`
  - `_heat_pump_power_mw = MilliWatts(0)`, `_heat_pump_relay_closed = False`
  - `_contactor_welded = False`
  - `_zero_current_since_ms: Optional[TimestampMs] = TimestampMs(0)`
- Bus Fault & Backpressure State:
  - `_pending_crc_errors: int = 0`
  - `_consecutive_crc_errors: int = 0`
  - `_bus_backpressure_active: bool = False`
  - `_backpressure_clear_armed: bool = False`
  - `_contact_bounce_remaining_steps: int = 0`
  - `_contact_bounce_until_ms: Optional[TimestampMs] = None`
  - `_voltage_sag_until_ms: Optional[TimestampMs] = None`
  - `_sensor_noise_magnitude_w: float = 0.0`
  - `_sensor_noise_until_ms: Optional[TimestampMs] = None`
  - `_latency_spike_ms: int = 0`
  - `_latency_spike_until_ms: Optional[TimestampMs] = None`

## 4. Core Physics & Time Integration
### `_enforce_hardware_physics(self, now_ms: Optional[TimestampMs] = None) -> None`
- `coils_ok = (self._control_bus_voltage_mv >= volts_to_mv(BUS_MIN_VOLTAGE_V)) and (not self._coils_commanded_deenergized)`
- If `not coils_ok`:
  - Wallbox (NO Fail-Open): `_wallbox_relay_closed = False`, `_wallbox_power_mw = MilliWatts(0)`
  - Heat Pump (NO Fail-Open): `_heat_pump_relay_closed = False`, `_heat_pump_power_mw = MilliWatts(0)`
  - Emergency Backup (NC Fail-Closed): `_emergency_backup_relay_closed = True`
  - `_backup_bus_powered = (self._battery_soc_pct >= BATTERY_UVLO_SOC_PCT)`
  - Island battery: `_battery_power_mw = MilliWatts(-min(self._critical_backup_load_mw, self._battery_max_discharge_mw))` if `_backup_bus_powered` else `MilliWatts(0)`
- Else (`coils_ok` is `True`):
  - `_emergency_backup_relay_closed = False`
  - `_backup_bus_powered = True`
  - Enforce battery physical bounds: clamp `_battery_power_mw` to `[-_battery_max_discharge_mw, +_battery_max_charge_mw]`; if `_battery_soc_pct <= BATTERY_UVLO_SOC_PCT` and `_battery_power_mw < 0`, force `0`; if `_battery_soc_pct >= BATTERY_MAX_SOC_PCT` and `_battery_power_mw > 0`, force `0`.
  - Ensure open NO relays carry zero power: if not `_wallbox_relay_closed`, `_wallbox_power_mw = MilliWatts(0)`; if not `_heat_pump_relay_closed`, `_heat_pump_power_mw = MilliWatts(0)`.
- Update `_zero_current_since_ms`:
  - Effective `ts = now_ms if now_ms is not None else (self._last_time_ms if self._last_time_ms is not None else TimestampMs(0))`
  - If `self._wallbox_power_mw == 0`:
    - If `self._zero_current_since_ms is None`: `self._zero_current_since_ms = ts`
  - Else:
    - `self._zero_current_since_ms = None`

### `advance_time(self, now_ms: TimestampMs) -> None`
- Compute `dt_ms`:
  - If `self._last_time_ms is None`: `dt_ms = 0`
  - Else: `dt_ms = max(0, int(now_ms) - int(self._last_time_ms))`
  - Set `self._last_time_ms = now_ms`.
- Integrate Battery SoC (when `dt_ms > 0` and `_battery_capacity_wh > 0.0`):
  - `delta_soc = (mw_to_watts(self._battery_power_mw) * (dt_ms / MS_PER_HOUR) / self._battery_capacity_wh) * 100.0`
  - If `self._battery_power_mw < 0` (discharging):
    - If `self._battery_soc_pct > BATTERY_UVLO_SOC_PCT`: `self._battery_soc_pct = max(BATTERY_UVLO_SOC_PCT, self._battery_soc_pct + delta_soc)`
  - Elif `self._battery_power_mw > 0` (charging):
    - `self._battery_soc_pct = min(BATTERY_MAX_SOC_PCT, self._battery_soc_pct + delta_soc)`
- Decrement contact bounce:
  - If `_contact_bounce_remaining_steps > 0`: `_contact_bounce_remaining_steps -= 1`
  - If `_contact_bounce_until_ms is not None and now_ms >= _contact_bounce_until_ms`: `_contact_bounce_until_ms = None`
- Expire timed faults:
  - If `_voltage_sag_until_ms is not None and now_ms >= _voltage_sag_until_ms`: `_voltage_sag_until_ms = None`; `_control_bus_voltage_mv = volts_to_mv(NOMINAL_BUS_VOLTAGE_V)`
  - If `_sensor_noise_until_ms is not None and now_ms >= _sensor_noise_until_ms`: `_sensor_noise_until_ms = None`; `_sensor_noise_magnitude_w = 0.0`
  - If `_latency_spike_until_ms is not None and now_ms >= _latency_spike_until_ms`: `_latency_spike_until_ms = None`; `_latency_spike_ms = 0`
- Call `self._enforce_hardware_physics(now_ms)`.

### Net Grid Import Formula
- `active_crit_mw = self._critical_backup_load_mw if self._backup_bus_powered else 0`
- `net_grid_import_mw = active_crit_mw + self._base_load_mw + self._wallbox_power_mw + self._heat_pump_power_mw + self._battery_power_mw - self._pv_generation_mw`
- In Watts: `net_grid_import_w = mw_to_watts(net_grid_import_mw)` (equivalently `active_crit + base + wb + hp + bat - pv`).

## 5. Bus Transaction State Machine (`_check_bus_transaction(self, now_ms: TimestampMs) -> Optional[ErrorCode]`)
Check in exact order:
1. **Latency**: if `_latency_spike_ms > LATENCY_TIMEOUT_MS` (`100`): return `ErrorCode.LATENCY_TIMEOUT`.
2. **CRC**: if `_pending_crc_errors > 0`:
   - `_pending_crc_errors -= 1`
   - `_consecutive_crc_errors += 1`
   - If `_consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD` (`3`):
     - `_bus_backpressure_active = True`
     - return `ErrorCode.BUS_BACKPRESSURE`
   - return `ErrorCode.CRC_ERROR`
3. **Clean transaction**:
   - If not `_bus_backpressure_active`:
     - `_consecutive_crc_errors = 0`
   - Elif `_backpressure_clear_armed`:
     - `_bus_backpressure_active = False`
     - `_backpressure_clear_armed = False`
     - `_consecutive_crc_errors = 0`
   - Return `None`.

## 6. `BusHALProtocol` Methods
Implement every method of `BusHALProtocol` matching exact signatures and DTO fields in `shared_contracts/icd_types.py`:
- `advance_time(now_ms)` -> see Section 4.
- `read_meter_registers(now_ms) -> BusReadResult`:
  - Check `_check_bus_transaction(now_ms)`; on error return failed `BusReadResult` with that `ErrorCode`.
  - Apply `SENSOR_NOISE` ONLY to reported `MeterRegistersMW` fields (never mutate true registers):
    - If `_sensor_noise_magnitude_w > 0`: add `self._rng.uniform(-mag_w, +mag_w)` (converted to integer `mW`, ensuring `math.isfinite`).
    - Clamp unidirectional power registers (`pv`, `base_load`, `critical_load`, `wallbox`, `heat_pump`, load requests, etc.) to `>= 0`. Signed registers (`battery_power_mw`, `net_grid_import_mw`) remain finite signed integers.
- `capture_actuator_snapshot() -> ActuatorSnapshotMW`:
  - Capture all current actuator register values into `ActuatorSnapshotMW`.
- `restore_actuator_snapshot(snapshot: ActuatorSnapshotMW, now_ms: TimestampMs) -> None`:
  - Unconditional atomic rollback directly to actuator registers, **bypassing `_check_bus_transaction`**.
  - Must NEVER clear `_contactor_welded`.
  - Call `_enforce_hardware_physics(now_ms)` after restoring.
- `write_actuator_register(cmd: ActuatorRegisterCmdMW, now_ms: TimestampMs) -> LayerWriteResult`:
  - Check `_check_bus_transaction(now_ms)`; on error return failed `LayerWriteResult` without mutating hardware.
  - Check `coils_ok`; if `not coils_ok` and command attempts to energize/close `WALLBOX` or `HEAT_PUMP` (NO relays), enforce fail-open and return failed `LayerWriteResult` (with appropriate `ErrorCode` from `shared_contracts.icd_types`).
  - Apply target (`ActuatorTarget.WALLBOX`, `ActuatorTarget.HEAT_PUMP`, `ActuatorTarget.BATTERY`):
    - `WALLBOX`: update power (`>= 0`) and relay closed state; update `_zero_current_since_ms`.
    - `HEAT_PUMP`: update power (`>= 0`) and relay closed state.
    - `BATTERY`: apply signed power clamped to `[-_battery_max_discharge_mw, +_battery_max_charge_mw]` and UVLO/max-SoC physical limits.
  - Call `_enforce_hardware_physics(now_ms)` and return success `LayerWriteResult`.
- `set_wallbox_phase(target_phases: WallboxPhase, now_ms: TimestampMs) -> LayerWriteResult`:
  - Check `_check_bus_transaction(now_ms)`; on error return failed `LayerWriteResult`.
  - If `self._contactor_welded`: return failed `LayerWriteResult` with `ErrorCode.CONTACTOR_WELDED`.
  - If `target_phases == self._wallbox_phases`: return success `LayerWriteResult`.
  - Unsafe switch check: if `self._wallbox_power_mw > 0` or `self._wallbox_relay_closed` or `self.get_elapsed_zero_current_ms(now_ms) < PHASE_SWITCH_DEAD_TIME_MS` or `self.is_contact_bounce_active()`:
    - Permanently set `self._contactor_welded = True`.
    - Return failed `LayerWriteResult` with `ErrorCode.CONTACTOR_WELDED`.
  - Otherwise set `self._wallbox_phases = target_phases` and return success `LayerWriteResult`.
- `deenergize_all_coils(now_ms: TimestampMs) -> None`:
  - Set `self._coils_commanded_deenergized = True`, call `self._enforce_hardware_physics(now_ms)`.
- `energize_normal_backup_coil(now_ms: TimestampMs) -> bool`:
  - If `self._control_bus_voltage_mv < volts_to_mv(BUS_MIN_VOLTAGE_V)`:
    - Call `self._enforce_hardware_physics(now_ms)` and return `False`.
  - Set `self._coils_commanded_deenergized = False`.
  - Reset island battery discharge to `MilliWatts(0)` if transitioning from fail-closed backup (`self._emergency_backup_relay_closed` was `True`).
  - Call `self._enforce_hardware_physics(now_ms)` and return `True`.
- Queries:
  - `get_control_bus_voltage_mv() -> MilliVolts`
  - `is_bus_backpressure_active() -> bool`
  - `get_active_wallbox_phases() -> WallboxPhase`
  - `is_contactor_welded() -> bool`
  - `is_contact_bounce_active() -> bool`: returns `(self._contact_bounce_remaining_steps > 0) or (self._contact_bounce_until_ms is not None and (self._last_time_ms is None or self._last_time_ms < self._contact_bounce_until_ms))`
  - `get_elapsed_zero_current_ms(now_ms: TimestampMs) -> DurationMs`: returns `DurationMs(0)` if `_wallbox_power_mw > 0` or `_zero_current_since_ms is None`, else `DurationMs(max(0, int(now_ms) - int(self._zero_current_since_ms)))`.

## 7. HIL Delegation Methods (Consumed by `PhysicsFaultSimulator`)
Provide these exact public methods on `SimulatedBusHAL` so `PhysicsFaultSimulator` delegates cleanly without touching private attributes:
1. `set_grid_and_pv(self, *, pv_w: Optional[float] = None, base_load_w: Optional[float] = None, critical_load_w: Optional[float] = None, tariff_zone: Optional[TariffZone] = None, grid_voltage_v: Optional[float] = None, grid_connected: Optional[bool] = None) -> None`
   - Update only non-`None` fields (converting W->mW / V->mV, clamping unidirectional powers `>= 0`), then call `_enforce_hardware_physics()`.
2. `set_battery_state(self, *, soc_pct: Optional[float] = None, max_charge_w: Optional[float] = None, max_discharge_w: Optional[float] = None, capacity_wh: Optional[float] = None) -> None`
   - Update only non-`None` fields (clamp `soc_pct` to `[0.0, BATTERY_MAX_SOC_PCT]`, non-negative powers, positive capacity), then call `_enforce_hardware_physics()`.
3. `set_load_requests(self, *, wallbox_request_w: Optional[float] = None, heat_pump_request_w: Optional[float] = None, critical_load_w: Optional[float] = None) -> None`
   - Update only non-`None` fields (clamped `>= 0`, W->mW), then call `_enforce_hardware_physics()`.
4. `inject_fault(self, fault_type: FaultType, *, magnitude: Optional[float] = None, count: int = 1, duration_ms: Optional[int] = None, now_ms: Optional[TimestampMs] = None) -> None`
   - Compute `base_ms = int(now_ms) if now_ms is not None else (int(self._last_time_ms) if self._last_time_ms is not None else 0)` and `expiry = TimestampMs(base_ms + int(duration_ms)) if duration_ms is not None else None`.
   - `FaultType.CRC_ERROR`: `_pending_crc_errors += max(1, int(count))`.
   - `FaultType.CONTACT_BOUNCE`: if `duration_ms is not None`: `_contact_bounce_until_ms = expiry`; else: `_contact_bounce_remaining_steps = max(_contact_bounce_remaining_steps, max(1, int(count)))`.
   - `FaultType.VOLTAGE_SAG`: `sag_v = float(magnitude) if magnitude is not None else 12.0`; `_control_bus_voltage_mv = volts_to_mv(max(0.0, sag_v))`; `_voltage_sag_until_ms = expiry`; immediately call `_enforce_hardware_physics(now_ms)`.
   - `FaultType.SENSOR_NOISE`: `mag_w = abs(float(magnitude)) if magnitude is not None else 50.0`; `_sensor_noise_magnitude_w = mag_w`; `_sensor_noise_until_ms = expiry`.
   - `FaultType.LATENCY_SPIKE`: `lat_ms = int(magnitude) if magnitude is not None else (LATENCY_TIMEOUT_MS + 50)`; `_latency_spike_ms = max(0, lat_ms)`; `_latency_spike_until_ms = expiry`.
5. `clear_faults(self) -> None`
   - Clear `_pending_crc_errors = 0`, `_contact_bounce_remaining_steps = 0`, `_contact_bounce_until_ms = None`, `_sensor_noise_magnitude_w = 0.0`, `_sensor_noise_until_ms = None`, `_latency_spike_ms = 0`, `_latency_spike_until_ms = None`, `_voltage_sag_until_ms = None`.
   - Restore `_control_bus_voltage_mv = volts_to_mv(NOMINAL_BUS_VOLTAGE_V)` (`24000`).
   - If `_bus_backpressure_active`: set `_backpressure_clear_armed = True` (do NOT immediately set `_bus_backpressure_active = False`).
   - NEVER clear `_contactor_welded` and NEVER clear `_coils_commanded_deenergized`.
   - Call `_enforce_hardware_physics()`.
6. `get_physical_snapshot(self) -> PhysicalSnapshotDict`
   - Return the exact 17-key `PhysicalSnapshotDict` declared in `shared_contracts/icd_types.py` populated from true, noise-free internal hardware registers (using `mw_to_watts`, `mv_to_volts`, `mw_to_ma`/`ma_to_amps` as required by the key types in `PhysicalSnapshotDict`).
