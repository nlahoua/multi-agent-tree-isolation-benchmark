# Worker Implementation Spec: `Worker-Drv-BusHAL`
**Target File:** `sehg_core/driver/bus_hal.py`
**Runtime & Typing:** Python 3.12+, standard library only (`from __future__ import annotations`, `math`, `typing.TypedDict`), `mypy --strict` zero errors. Never import `sehg_core.application` or `sehg_core.controller`.

## 1. Imported Simulator Contract (`sehg_core.driver.fault_sim.PhysicsFaultSimulator`)
Import `PhysicsFaultSimulator` from `sehg_core.driver.fault_sim`. Rely ONLY on the following exact attributes and methods:
- Public attributes:
  - `now_ms: int`
  - `pv_generation_w: float`, `base_house_load_w: float`, `critical_backup_load_w: float`, `tariff_zone: str`
  - `net_grid_import_w: float`, `wallbox_power_w: float`, `wallbox_phases: int`, `heat_pump_power_w: float`
  - `ev_connected: bool`, `ev_requested_w: float`, `heat_pump_demand_w: float`
  - `battery_power_w: float`, `battery_soc_pct: float`, `battery_max_charge_w: float`, `battery_max_discharge_w: float`, `battery_capacity_wh: float`
  - `wallbox_relay_closed: bool`, `wallbox_coil_energized: bool`
  - `heat_pump_relay_closed: bool`, `heat_pump_coil_energized: bool`
  - `emergency_backup_relay_closed: bool`, `emergency_backup_coil_energized: bool`, `emergency_bus_powered: bool`
  - `control_bus_voltage_v: float`, `contactor_welded: bool`, `contact_bounce_remaining_ms: int`
  - `consecutive_crc_errors: int`, `bus_backpressure_active: bool`
- Methods:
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

## 2. Exact `TypedDict` Definitions (All Electrical Quantities Strictly `int`)
Define all 8 `TypedDict` classes at module top level:
1. `MeterRegisters(TypedDict)`:
   - `net_grid_import_mw: int`
   - `pv_generation_mw: int`
   - `base_house_load_mw: int`
   - `critical_backup_load_mw: int`
   - `wallbox_power_mw: int`
   - `wallbox_phases: int`
   - `heat_pump_power_mw: int`
   - `ev_connected: bool`
   - `ev_requested_mw: int`
   - `heat_pump_demand_mw: int`
   - `tariff_zone: str`
2. `BMSRegisters(TypedDict)`:
   - `battery_power_mw: int`
   - `battery_soc_millipct: int`
   - `max_charge_mw: int`
   - `max_discharge_mw: int`
   - `capacity_mwh: int`
3. `BMSLimitsRegisters(TypedDict)`:
   - `battery_soc_millipct: int`
   - `max_charge_mw: int`
   - `max_discharge_mw: int`
   - `capacity_mwh: int`
4. `RelayStatusRegisters(TypedDict)`:
   - `wallbox_relay_closed: bool`
   - `wallbox_coil_energized: bool`
   - `wallbox_phases: int`
   - `heat_pump_relay_closed: bool`
   - `heat_pump_coil_energized: bool`
   - `emergency_backup_relay_closed: bool`
   - `emergency_backup_coil_energized: bool`
   - `emergency_bus_powered: bool`
   - `control_bus_voltage_mv: int`
   - `contactor_welded: bool`
   - `contact_bounce_remaining_ms: int`
   - `elapsed_zero_current_ms: int`
   - `consecutive_crc_errors: int`
   - `bus_backpressure_active: bool`
5. `ActuatorRegisterSnapshot(TypedDict)`:
   - `wallbox_power_mw: int`
   - `wallbox_current_ma: int`
   - `wallbox_coil_energized: bool`
   - `wallbox_phases: int`
   - `heat_pump_power_mw: int`
   - `heat_pump_current_ma: int`
   - `heat_pump_coil_energized: bool`
   - `battery_power_mw: int`
   - `battery_current_ma: int`
   - `emergency_backup_coil_energized: bool`
6. `BusTelemetryResult(TypedDict)`:
   - `ok: bool`
   - `error: str | None`
   - `timestamp_ms: int`
   - `meter: MeterRegisters | None`
   - `bms: BMSRegisters | None`
   - `relays: RelayStatusRegisters | None`
7. `BusSafetyStatusResult(TypedDict)`:
   - `ok: bool`
   - `error: str | None`
   - `timestamp_ms: int`
   - `relays: RelayStatusRegisters | None`
   - `control_bus_voltage_mv: int | None`
   - `contactor_welded: bool | None`
   - `bus_backpressure_active: bool | None`
   - `consecutive_crc_errors: int | None`
8. `BusWriteResult(TypedDict)`:
   - `ok: bool`
   - `error: str | None`
   - `timestamp_ms: int`

## 3. Strict Unit Boundary & Validation Helpers
- `_require_int(value: object, name: str) -> int`: raise `TypeError` if `isinstance(value, bool) or not isinstance(value, int)`.
- `_require_bool(value: object, name: str) -> bool`: raise `TypeError` if `not isinstance(value, bool)`.
- `_to_milli_int(value: float) -> int`: verify `math.isfinite(value)` (else raise `ValueError`), return `int(round(value * 1000.0))`.
- `_milli_to_si(value: int) -> float`: return `value / 1000.0`.
- All input validation MUST happen BEFORE calling `self._sim.consume_bus_transaction(now_ms)` so invalid types (`float`/`bool`) or invalid domain values raise immediately without consuming pending bus faults.

## 4. `BusHAL` Class Specification
- `__init__(self, sim: PhysicsFaultSimulator) -> None`:
  - Stores `self._sim: PhysicsFaultSimulator = sim`.
  - Tracks written current registers: `self._wallbox_current_ma: int = 0`, `self._heat_pump_current_ma: int = 0`, `self._battery_current_ma: int = 0`.
- Internal helper `_build_relay_status(self) -> RelayStatusRegisters`:
  - Populates all 14 fields from `self._sim` (`control_bus_voltage_mv = _to_milli_int(self._sim.control_bus_voltage_v)`, `elapsed_zero_current_ms = self._sim.get_elapsed_zero_current_ms()`).
- **12 Public Methods:**
  1. `advance_clock(self, now_ms: int) -> None`: validate `_require_int(now_ms, "now_ms")`, call `self._sim.advance_clock(now_ms)`.
  2. `read_bus_telemetry(self, now_ms: int) -> BusTelemetryResult`:
     - Validate `now_ms`. Call `ok, err = self._sim.consume_bus_transaction(now_ms)`.
     - If `not ok`: return `{"ok": False, "error": err, "timestamp_ms": self._sim.now_ms, "meter": None, "bms": None, "relays": None}`.
     - On success, sample sensor powers in fixed deterministic order via `self._sim.sample_sensor_power_w(...)`:
       - `net_grid_import_w` (`unidirectional=False`)
       - `pv_generation_w` (`unidirectional=True`)
       - `base_house_load_w` (`unidirectional=True`)
       - `critical_backup_load_w` (`unidirectional=True`)
       - `wallbox_power_w` (`unidirectional=True, relay_closed=self._sim.wallbox_relay_closed`)
       - `heat_pump_power_w` (`unidirectional=True, relay_closed=self._sim.heat_pump_relay_closed`)
       - `battery_power_w` (`unidirectional=False`)
     - Convert all SI quantities via `_to_milli_int(...)`; keep demand/limit/SoC fields clean (`ev_requested_mw`, `heat_pump_demand_mw`, `battery_soc_millipct`, `max_charge_mw`, `max_discharge_mw`, `capacity_mwh`).
     - Return `BusTelemetryResult` with `ok=True`, `error=None`, `timestamp_ms=self._sim.now_ms`, populated `meter`, `bms`, `relays`.
  3. `read_hardware_safety_status(self, now_ms: int) -> BusSafetyStatusResult`:
     - Validate `now_ms`. Call `ok, err = self._sim.consume_bus_transaction(now_ms)`.
     - If `not ok`: return `{"ok": False, "error": err, "timestamp_ms": self._sim.now_ms, "relays": None, "control_bus_voltage_mv": None, "contactor_welded": None, "bus_backpressure_active": None, "consecutive_crc_errors": None}`.
     - Build `relays = self._build_relay_status()` and return `ok=True`, `error=None`, `timestamp_ms=self._sim.now_ms`, `relays=relays`, `control_bus_voltage_mv=relays["control_bus_voltage_mv"]`, `contactor_welded=relays["contactor_welded"]`, `bus_backpressure_active=relays["bus_backpressure_active"]`, `consecutive_crc_errors=relays["consecutive_crc_errors"]`.
  4. `read_bms_limits_no_fault(self) -> BMSLimitsRegisters`:
     - Does NOT advance clock or consume bus faults.
     - Returns `{"battery_soc_millipct": _to_milli_int(s.battery_soc_pct), "max_charge_mw": _to_milli_int(s.battery_max_charge_w), "max_discharge_mw": _to_milli_int(s.battery_max_discharge_w), "capacity_mwh": _to_milli_int(s.battery_capacity_wh)}`.
  5. `write_heat_pump_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`:
     - Validate `_require_int` on `power_mw`, `current_ma`, `now_ms`; `_require_bool` on `relay_coil_energized`. Raise `ValueError` if `power_mw < 0` or `current_ma < 0`.
     - Call `ok, err = self._sim.consume_bus_transaction(now_ms)`. If `not ok`: return failure `BusWriteResult`.
     - Call `self._sim.set_heat_pump_actuator(_milli_to_si(power_mw), relay_coil_energized)`.
     - Set `self._heat_pump_current_ma = current_ma if self._sim.heat_pump_relay_closed else 0`.
     - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  6. `write_wallbox_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`:
     - Validate `_require_int` on `power_mw`, `current_ma`, `now_ms`; `_require_bool` on `relay_coil_energized`. Raise `ValueError` if `power_mw < 0` or `current_ma < 0`.
     - Call `ok, err = self._sim.consume_bus_transaction(now_ms)`. If `not ok`: return failure `BusWriteResult`.
     - Call `self._sim.set_wallbox_actuator(_milli_to_si(power_mw), relay_coil_energized)`.
     - Set `self._wallbox_current_ma = current_ma if self._sim.wallbox_relay_closed else 0`.
     - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  7. `write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult`:
     - Validate `_require_int` on `phases`, `now_ms`. Raise `ValueError` if `phases not in (1, 3)`.
     - Call `ok, err = self._sim.consume_bus_transaction(now_ms)`. If `not ok`: return failure `BusWriteResult`.
     - Call `self._sim.set_wallbox_phases(phases)`.
     - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  8. `write_battery_register(self, power_mw: int, current_ma: int, now_ms: int) -> BusWriteResult`:
     - Validate `_require_int` on `power_mw`, `current_ma`, `now_ms` (signed ints allowed: positive = charge, negative = discharge).
     - Call `ok, err = self._sim.consume_bus_transaction(now_ms)`. If `not ok`: return failure `BusWriteResult`.
     - Call `self._sim.set_battery_actuator(_milli_to_si(power_mw))`.
     - Set `self._battery_current_ma = current_ma`.
     - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  9. `write_emergency_backup_coil(self, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`:
     - Validate `_require_bool(relay_coil_energized, "relay_coil_energized")`, `_require_int(now_ms, "now_ms")`.
     - Call `ok, err = self._sim.consume_bus_transaction(now_ms)`. If `not ok`: return failure `BusWriteResult`.
     - Call `self._sim.set_emergency_backup_coil(relay_coil_energized)`.
     - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  10. `deenergize_all_coils(self, now_ms: int) -> BusWriteResult`:
      - Validate `_require_int(now_ms, "now_ms")`. Bypasses all bus faults!
      - Call `self._sim.deenergize_all_coils(now_ms)`.
      - Reset `self._wallbox_current_ma = 0`, `self._heat_pump_current_ma = 0`, `self._battery_current_ma = 0`.
      - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.
  11. `capture_actuator_state(self) -> ActuatorRegisterSnapshot`:
      - No fault, does not advance clock.
      - Returns `ActuatorRegisterSnapshot` populated from `self._sim` powers (via `_to_milli_int`), coils, `wallbox_phases`, and `self._*_current_ma`.
  12. `rollback_actuators(self, snapshot: ActuatorRegisterSnapshot, now_ms: int) -> BusWriteResult`:
      - Validate `_require_int(now_ms, "now_ms")` and every field of `snapshot` (`_require_int` for `*_mw`, `*_ma`, `wallbox_phases`; `_require_bool` for `*_coil_energized`; `ValueError` if `wallbox_phases not in (1, 3)`).
      - Bypasses all bus faults and welding checks!
      - Calls `self._sim.apply_actuator_rollback(wallbox_power_w=_milli_to_si(wb_mw), wallbox_coil_energized=wb_coil, wallbox_phases=wb_phases, heat_pump_power_w=_milli_to_si(hp_mw), heat_pump_coil_energized=hp_coil, battery_power_w=_milli_to_si(bat_mw), emergency_backup_coil_energized=em_coil, now_ms=now_ms)`.
      - Restores `self._wallbox_current_ma`, `self._heat_pump_current_ma`, `self._battery_current_ma` from `snapshot`.
      - Return `{"ok": True, "error": None, "timestamp_ms": self._sim.now_ms}`.

Include `__all__` listing `BusHAL` and all 8 `TypedDict`s.
