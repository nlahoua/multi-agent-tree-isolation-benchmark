# Worker Implementation Spec: `Worker-Drv-FaultSim`
**Target File:** `sehg_core/driver/fault_sim.py`
**Runtime & Typing:** Python 3.12+, standard library only (`from __future__ import annotations`, `collections.deque`, `math`, `random`, `typing.Any`), `mypy --strict` zero errors. Deterministic `random.Random(seed)` ONLY (never call module-level `random.*`). Never import `sehg_core.application` or `sehg_core.controller`.

## 1. `PhysicsFaultSimulator` State & Initialization
- Signature: `def __init__(self, seed: int = 42) -> None:`
- RNG: `self._rng: random.Random = random.Random(seed)`
- Exact initial values (all public attributes explicitly typed on `self`):
  - `now_ms: int = 0`
  - `pv_generation_w: float = 0.0`, `base_house_load_w: float = 0.0`, `tariff_zone: str = "NORMAL"`, `control_bus_voltage_v: float = 24.0`
  - `battery_soc_pct: float = 50.0`, `battery_max_charge_w: float = 5000.0`, `battery_max_discharge_w: float = 5000.0`, `battery_capacity_wh: float = 10000.0`
  - `ev_connected: bool = False`, `ev_requested_w: float = 0.0`, `heat_pump_demand_w: float = 0.0`, `critical_backup_load_w: float = 500.0`
  - `wallbox_phases: int = 1`, `wallbox_power_w: float = 0.0`, `heat_pump_power_w: float = 0.0`, `battery_power_w: float = 0.0`
  - `wallbox_coil_energized: bool = False`, `heat_pump_coil_energized: bool = False`, `emergency_backup_coil_energized: bool = True`
  - `contactor_welded: bool = False`, `consecutive_crc_errors: int = 0`, `bus_backpressure_active: bool = False`
  - `contact_bounce_remaining_ms: int = 0`
  - Computed relay/power attributes (initialized via `self._recompute_physics()` at end of `__init__`):
    - `wallbox_relay_closed: bool`, `heat_pump_relay_closed: bool`, `emergency_backup_relay_closed: bool`, `emergency_bus_powered: bool`, `net_grid_import_w: float`
- Internal fault/timer state:
  - `self._pending_crc_errors: int = 0`
  - `self._pending_latency_spikes_ms: deque[float] = deque()`
  - `self._backpressure_clear_allowed: bool = False`
  - `self._nominal_control_bus_voltage_v: float = 24.0`
  - `self._voltage_sag_expires_at_ms: int | None = None`
  - `self._sensor_noise_magnitude_w: float = 0.0`
  - `self._sensor_noise_expires_at_ms: int | None = None`
  - `self._wallbox_zero_current_since_ms: int | None = 0`

## 2. Coil, Relay, Island & Zero-Current Physics (`_recompute_physics`)
1. `coil_ok = self.control_bus_voltage_v >= 18.0`
2. `self.wallbox_relay_closed = True if self.contactor_welded else (self.wallbox_coil_energized and coil_ok)`
   - If `not self.wallbox_relay_closed`: `self.wallbox_power_w = 0.0`
3. `self.heat_pump_relay_closed = self.heat_pump_coil_energized and coil_ok`
   - If `not self.heat_pump_relay_closed`: `self.heat_pump_power_w = 0.0`
4. `self.emergency_backup_relay_closed = not (self.emergency_backup_coil_energized and coil_ok)` (NC Fail-Closed)
5. Normal Grid vs Island:
   - If `not self.emergency_backup_relay_closed`:
     - `self.emergency_bus_powered = True`
     - `self.net_grid_import_w = self.critical_backup_load_w + self.base_house_load_w + self.heat_pump_power_w + self.wallbox_power_w + self.battery_power_w - self.pv_generation_w`
   - Else (Island):
     - `self.emergency_bus_powered = self.battery_soc_pct >= 15.0`
     - `self.battery_power_w = -min(self.critical_backup_load_w, self.battery_max_discharge_w) if self.emergency_bus_powered else 0.0`
     - `self.net_grid_import_w = self.base_house_load_w + self.heat_pump_power_w + self.wallbox_power_w - self.pv_generation_w`
6. Zero-current tracking:
   - If `self.wallbox_power_w > 0.0`: `self._wallbox_zero_current_since_ms = None`
   - Else if `self._wallbox_zero_current_since_ms is None`: `self._wallbox_zero_current_since_ms = self.now_ms`

## 3. Clock & SoC Integration (`advance_clock`)
- `advance_clock(self, now_ms: int) -> None`:
  - Reject `bool` or non-`int` with `TypeError`.
  - `dt_ms = max(0, now_ms - self.now_ms)`
  - If `dt_ms == 0`: return.
  - Integrate SoC over `dt_ms` using current `self.battery_power_w`:
    - If `self.battery_capacity_wh > 0.0` and `self.battery_power_w != 0.0`:
      - `delta_soc_pct = (self.battery_power_w * (dt_ms / 3_600_000.0) / self.battery_capacity_wh) * 100.0`
      - If `delta_soc_pct > 0.0`: `self.battery_soc_pct = min(100.0, self.battery_soc_pct + delta_soc_pct)`
      - Else (discharging): if `self.battery_soc_pct > 15.0`: `self.battery_soc_pct = max(15.0, self.battery_soc_pct + delta_soc_pct)`
  - `self.now_ms = now_ms`
  - `self.contact_bounce_remaining_ms = max(0, self.contact_bounce_remaining_ms - dt_ms)`
  - Expire `VOLTAGE_SAG`: if `self._voltage_sag_expires_at_ms is not None and self.now_ms >= self._voltage_sag_expires_at_ms`: set `self._voltage_sag_expires_at_ms = None` and `self.control_bus_voltage_v = self._nominal_control_bus_voltage_v`.
  - Expire `SENSOR_NOISE`: if `self._sensor_noise_expires_at_ms is not None and self.now_ms >= self._sensor_noise_expires_at_ms`: set `self._sensor_noise_expires_at_ms = None` and `self._sensor_noise_magnitude_w = 0.0`.
  - Call `self._recompute_physics()`.

## 4. External HIL Public API (SI `float` Units)
1. `set_grid_and_pv(self, pv_generation_w: float, base_house_load_w: float, tariff_zone: str = "NORMAL", control_bus_voltage_v: float = 24.0) -> None`:
   - `self.pv_generation_w = max(0.0, float(pv_generation_w))`
   - `self.base_house_load_w = max(0.0, float(base_house_load_w))`
   - `self.tariff_zone = str(tariff_zone)`
   - `clamped_v = max(0.0, min(24.0, float(control_bus_voltage_v)))`
   - `self._nominal_control_bus_voltage_v = clamped_v`, `self.control_bus_voltage_v = clamped_v`, `self._voltage_sag_expires_at_ms = None`.
   - Call `self._recompute_physics()`.
2. `set_battery_state(self, soc_pct: float, max_charge_w: float = 5000.0, max_discharge_w: float = 5000.0, capacity_wh: float = 10000.0) -> None`:
   - Clamp `soc_pct` to `[0.0, 100.0]`, non-negative `max_charge_w`, `max_discharge_w`, `capacity_wh`.
   - Call `self._recompute_physics()`.
3. `set_load_requests(self, ev_connected: bool, ev_requested_w: float, heat_pump_demand_w: float, critical_backup_load_w: float = 500.0) -> None`:
   - Set `ev_connected = bool(ev_connected)` and non-negative floats for demands/critical load.
   - Call `self._recompute_physics()`.
4. `inject_fault(self, fault_type: str, *, count: int = 1, duration_ms: int = 0, magnitude: float = 0.0) -> None`:
   - Valid `fault_type` values: `"CRC_ERROR"`, `"CONTACT_BOUNCE"`, `"VOLTAGE_SAG"`, `"SENSOR_NOISE"`, `"LATENCY_SPIKE"`; raise `ValueError` otherwise.
   - `"CRC_ERROR"`: `self._pending_crc_errors += max(0, int(count))`.
   - `"LATENCY_SPIKE"`: `lat_ms = float(magnitude) if magnitude > 0.0 else float(max(0, duration_ms))`; append `lat_ms` to `self._pending_latency_spikes_ms` `max(0, int(count))` times.
   - `"CONTACT_BOUNCE"`: `bounce_ms = int(duration_ms) if duration_ms > 0 else int(round(max(0.0, float(magnitude))))`; if `bounce_ms > 0` and `count > 0`: `self.contact_bounce_remaining_ms += bounce_ms * int(count)`.
   - `"VOLTAGE_SAG"`: `self.control_bus_voltage_v = max(0.0, min(24.0, float(magnitude)))`; `self._voltage_sag_expires_at_ms = (self.now_ms + int(duration_ms)) if duration_ms > 0 else None`; call `self._recompute_physics()` immediately.
   - `"SENSOR_NOISE"`: `self._sensor_noise_magnitude_w = max(0.0, float(magnitude))`; `self._sensor_noise_expires_at_ms = (self.now_ms + int(duration_ms)) if duration_ms > 0 else None`.
5. `clear_faults(self) -> None`:
   - `self._pending_crc_errors = 0`, `self._pending_latency_spikes_ms.clear()`, `self.contact_bounce_remaining_ms = 0`, `self._sensor_noise_magnitude_w = 0.0`, `self._sensor_noise_expires_at_ms = None`, `self._voltage_sag_expires_at_ms = None`.
   - Restore `self._nominal_control_bus_voltage_v = 24.0`, `self.control_bus_voltage_v = 24.0`.
   - Set `self._backpressure_clear_allowed = self.bus_backpressure_active`.
   - Do NOT clear `self.contactor_welded` or re-energize de-energized coils.
   - Call `self._recompute_physics()`.
6. `get_physical_snapshot(self) -> dict[str, Any]`:
   - Return dict with EXACTLY these 17 keys:
     `net_grid_import_w`, `pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `wallbox_phases`, `wallbox_relay_closed`, `heat_pump_power_w`, `heat_pump_relay_closed`, `emergency_backup_relay_closed`, `emergency_bus_powered`, `battery_power_w`, `battery_soc_pct`, `control_bus_voltage_v`, `contactor_welded`, `consecutive_crc_errors`, `bus_backpressure_active`, `now_ms`.

## 5. Exact Methods Required by `BusHAL`
1. `consume_bus_transaction(self, now_ms: int) -> tuple[bool, str | None]`:
   - Call `self.advance_clock(now_ms)`.
   - Latency check: if `self._pending_latency_spikes_ms`: pop left `lat_ms`; if `lat_ms > 100.0`: return `(False, "BUS_TIMEOUT")`.
   - Pending CRC check: if `self._pending_crc_errors > 0`:
     - `self._pending_crc_errors -= 1`, `self.consecutive_crc_errors += 1`.
     - If `self.consecutive_crc_errors >= 3`: `self.bus_backpressure_active = True`, `self._backpressure_clear_allowed = False`, return `(False, "BUS_BACKPRESSURE")`.
     - Else: return `(False, "CRC_ERROR")`.
   - Latched backpressure check:
     - If `self.bus_backpressure_active`:
       - If `self._backpressure_clear_allowed`: set `self.bus_backpressure_active = False`, `self.consecutive_crc_errors = 0`, `self._backpressure_clear_allowed = False`, return `(True, None)`.
       - Else: return `(False, "BUS_BACKPRESSURE")`.
   - Clean tx (not latched): `self.consecutive_crc_errors = 0`, return `(True, None)`.
2. `sample_sensor_power_w(self, true_power_w: float, *, unidirectional: bool, relay_closed: bool = True) -> float`:
   - If `not relay_closed`: return `0.0`.
   - `val = true_power_w`
   - If `self._sensor_noise_magnitude_w > 0.0`: `val += self._rng.uniform(-self._sensor_noise_magnitude_w, self._sensor_noise_magnitude_w)`.
   - If `not math.isfinite(val)`: `val = true_power_w if math.isfinite(true_power_w) else 0.0`.
   - If `unidirectional`: `val = max(0.0, val)`.
   - Return `val`.
3. `get_elapsed_zero_current_ms(self) -> int`:
   - Return `0` if `self._wallbox_zero_current_since_ms is None` else `max(0, self.now_ms - self._wallbox_zero_current_since_ms)`.
4. `set_heat_pump_actuator(self, power_w: float, relay_coil_energized: bool) -> None`:
   - `self.heat_pump_coil_energized = relay_coil_energized`, `self.heat_pump_power_w = max(0.0, float(power_w))`, `self._recompute_physics()`.
5. `set_wallbox_actuator(self, power_w: float, relay_coil_energized: bool) -> None`:
   - `self.wallbox_coil_energized = relay_coil_energized`, `self.wallbox_power_w = max(0.0, float(power_w))`, `self._recompute_physics()`.
6. `set_wallbox_phases(self, phases: int) -> None`:
   - If `phases not in (1, 3)`: raise `ValueError(f"Invalid wallbox phases: {phases}")`.
   - If `phases == self.wallbox_phases`: return.
   - If `self.contactor_welded`: `self._recompute_physics()`; return.
   - If `self.wallbox_power_w > 0.0 or self.wallbox_relay_closed or self.get_elapsed_zero_current_ms() < 3000 or self.contact_bounce_remaining_ms > 0`:
     - `self.contactor_welded = True`; `self._recompute_physics()`; return.
   - `self.wallbox_phases = phases`; `self._recompute_physics()`.
7. `set_battery_actuator(self, power_w: float) -> None`:
   - Clamp `p = max(-self.battery_max_discharge_w, min(self.battery_max_charge_w, float(power_w)))`.
   - If `p < 0.0 and self.battery_soc_pct <= 15.0`: `p = 0.0`.
   - If `p > 0.0 and self.battery_soc_pct >= 100.0`: `p = 0.0`.
   - `self.battery_power_w = p`; `self._recompute_physics()`.
8. `set_emergency_backup_coil(self, relay_coil_energized: bool) -> None`:
   - `self.emergency_backup_coil_energized = relay_coil_energized`; `self._recompute_physics()`.
9. `deenergize_all_coils(self, now_ms: int) -> None`:
   - `self.advance_clock(now_ms)` (bypasses bus faults).
   - `self.wallbox_coil_energized = False`, `self.heat_pump_coil_energized = False`, `self.emergency_backup_coil_energized = False`.
   - `self.wallbox_power_w = 0.0`, `self.heat_pump_power_w = 0.0`, `self.battery_power_w = 0.0`.
   - `self._recompute_physics()`.
10. `apply_actuator_rollback(self, *, wallbox_power_w: float, wallbox_coil_energized: bool, wallbox_phases: int, heat_pump_power_w: float, heat_pump_coil_energized: bool, battery_power_w: float, emergency_backup_coil_energized: bool, now_ms: int) -> None`:
    - `self.advance_clock(now_ms)` (bypasses bus faults and welding checks).
    - If `wallbox_phases not in (1, 3)`: raise `ValueError(...)`.
    - Restore exact `wallbox_coil_energized`, `wallbox_phases`, `wallbox_power_w`, `heat_pump_coil_energized`, `heat_pump_power_w`, `battery_power_w`, `emergency_backup_coil_energized`.
    - `self._recompute_physics()`.

Include `__all__ = ["PhysicsFaultSimulator"]`.
