# SEHG-Core Layer Specification: Controller (`Arch-Controller`)

**Scope:** `sehg_core/controller/__init__.py`, `sehg_core/controller/router.py`, `sehg_core/controller/watchdog.py`
**Runtime & Typing:** Python 3.12+, stdlib only (no `time.sleep`/`time.monotonic`/`time.time`), `mypy --strict` zero errors.
**Unit Boundary:** **Sole authoritative unit-conversion & bounds-validation boundary.**
- Upstream (`application` <-> `controller`): exclusively `float` Watts (`W`), Amperes (`A`), Volts (`V`), `%`, `Wh`.
- Downstream (`controller` <-> `driver`): strictly `int` milliwatts (`mW`), milliamperes (`mA`), millivolts (`mV`), `mWh`, and `millipct` (`1000 = 1.0%`). Never import `sehg_core.application` or `sehg_core.driver.fault_sim`.

---

## 1. Module Responsibilities
- `sehg_core/controller/__init__.py`: Export `CommandRouter`, `HardwareWatchdog`.
- `sehg_core/controller/watchdog.py`: `HardwareWatchdog` implementing closed `[20, 50]` ms heartbeat window and latched `SAFE_STATE` machine.
- `sehg_core/controller/router.py`: `CommandRouter` implementing SI <-> integer register conversion, finite/bounds validation, manual command idempotency and sliding-window rate limiting, atomic multi-actuator writes with rollback, backpressure/cooldown throttling, and safe-state recovery verification.

---

## 2. Downstream Driver Contract (`BusHALProtocol`)
Define structural `Protocol` and `TypedDict`s in `controller/router.py`. `CommandRouter.__init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog) -> None`.

### 2.1 Driver Register `TypedDict` Definitions (strictly `int` electrical quantities)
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

### 2.2 `BusHALProtocol` Methods (exact signatures)
- `advance_clock(self, now_ms: int) -> None`
- `read_bus_telemetry(self, now_ms: int) -> BusTelemetryResult`
- `read_hardware_safety_status(self, now_ms: int) -> BusSafetyStatusResult`
- `read_bms_limits_no_fault(self) -> BMSLimitsRegisters`
- `write_heat_pump_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `write_wallbox_register(self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult`
- `write_battery_register(self, power_mw: int, current_ma: int, now_ms: int) -> BusWriteResult`
- `write_emergency_backup_coil(self, relay_coil_energized: bool, now_ms: int) -> BusWriteResult`
- `deenergize_all_coils(self, now_ms: int) -> None`
- `capture_actuator_state(self) -> ActuatorRegisterSnapshot`
- `rollback_actuators(self, snapshot: ActuatorRegisterSnapshot, now_ms: int) -> None`

---

## 3. Upstream Application Contract (`CommandRouter` public API)

### 3.1 Upstream `TypedDict` Definitions (strictly SI `float` units)
- `ControllerTelemetry`:
  `pv_generation_w: float`, `base_house_load_w: float`, `critical_backup_load_w: float`, `net_grid_import_w: float`, `wallbox_power_w: float`, `wallbox_current_a: float`, `heat_pump_power_w: float`, `heat_pump_current_a: float`, `ev_requested_w: float`, `heat_pump_demand_w: float`, `ev_connected: bool`, `tariff_zone: str`, `control_bus_voltage_v: float`, `battery_power_w: float`, `battery_current_a: float`, `max_charge_w: float`, `max_discharge_w: float`, `capacity_wh: float`, `battery_soc_pct: float`, `wallbox_phases: int`, `wallbox_relay_closed: bool`, `heat_pump_relay_closed: bool`, `emergency_backup_relay_closed: bool`, `emergency_bus_powered: bool`, `contactor_welded: bool`, `elapsed_zero_current_ms: int`, `contact_bounce_remaining_ms: int`, `consecutive_crc_errors: int`, `bus_backpressure_active: bool`, `now_ms: int`
- `ControllerTelemetryResult`:
  `ok: bool`, `error_code: str | None`, `telemetry: ControllerTelemetry | None`
- `ControllerApplyResult`:
  `ok: bool`, `error_code: str | None`, `rolled_back: bool`
- `ManualCommandResult`:
  `accepted: bool`, `status: str`, `reason: str | None`, `phase_switch_target: int | None`, `effective_power_w: float`
- `ControllerStatus`:
  `mode: str`, `watchdog_tripped: bool`, `backpressure_cooldown_until_ms: int`, `active_wallbox_phases: int`, `last_error_code: str | None`

### 3.2 `CommandRouter` Methods (exact signatures)
- `advance_clock(self, now_ms: int) -> None`
- `kick_watchdog(self, now_ms: int) -> bool`
- `check_watchdog(self, now_ms: int) -> bool`
- `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
- `read_telemetry(self, now_ms: int) -> ControllerTelemetryResult`
- `apply_setpoints(self, *, heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, battery_w: float, now_ms: int, wallbox_phase_switch: int | None = None) -> ControllerApplyResult`
- `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> ManualCommandResult`
- `record_error(self, error_code: str) -> None`
- `get_controller_status(self) -> ControllerStatus`

---

## 4. Behavioral Specifications

### 4.1 `HardwareWatchdog` (`controller/watchdog.py`)
- Closed heartbeat window: `[20, 50]` ms inclusive (`MIN_WINDOW_MS = 20`, `MAX_WINDOW_MS = 50`).
- State: `tripped: bool = False`, `last_heartbeat_ms: int | None = None`, `armed_since_ms: int | None = None`, `trip_reason: str | None = None`.
- `kick(self, now_ms: int) -> bool`:
  - If `tripped`: return `False` (latched — valid heartbeats NEVER auto-recover).
  - If `last_heartbeat_ms is None`: anchor `last_heartbeat_ms = now_ms`, `armed_since_ms = now_ms`, return `True`.
  - Compute `delta = now_ms - last_heartbeat_ms`. If `20 <= delta <= 50`: update `last_heartbeat_ms = now_ms`, return `True`.
  - Else (`delta < 20` early kick or `delta > 50` late kick): set `tripped = True`, `trip_reason = "WATCHDOG_EARLY_KICK"` or `"WATCHDOG_LATE_KICK"`, return `False`.
- `check_timeout(self, now_ms: int) -> bool`:
  - If `tripped`: return `False`.
  - If `last_heartbeat_ms is not None`: if `now_ms - last_heartbeat_ms > 50`, trip (`trip_reason = "WATCHDOG_TIMEOUT"`), return `False`.
  - Else: if `armed_since_ms is None`, set `armed_since_ms = now_ms`; else if `now_ms - armed_since_ms > 50`, trip (`trip_reason = "WATCHDOG_TIMEOUT"`), return `False`.
  - Return `True`.
- `reset(self, now_ms: int) -> None`: clear `tripped = False`, `trip_reason = None`, set `last_heartbeat_ms = None`, `armed_since_ms = now_ms` (so the next heartbeat anchors `last_heartbeat_ms`).

### 4.2 Watchdog Trip, Safe-State Recovery & Mode Transitions (`controller/router.py`)
- On any watchdog trip (`kick_watchdog` or `check_watchdog` returning `False`):
  - Immediately call `hal.deenergize_all_coils(now_ms)` (de-energizes all 3 coils).
  - Set `mode = "SAFE_STATE"`, `last_error_code = watchdog.trip_reason`.
- `reset_safe_state(reset_token, now_ms) -> bool`:
  - Verify `reset_token == "SEHG-HW-RESET-ACK"`.
  - Query `status = hal.read_hardware_safety_status(now_ms)`.
  - Require `status["ok"]`, `(status["control_bus_voltage_mv"] / 1000.0) >= 18.0`, and `not status["bus_backpressure_active"]`.
  - If all pass: `watchdog.reset(now_ms)`, call `hal.write_emergency_backup_coil(True, now_ms)` (restore NC backup relay to open/grid mode; HP & WB remain open), set `mode = "THROTTLED"` if `now_ms < backpressure_cooldown_until_ms` else `"NORMAL"`, return `True`. Else return `False`.
- On `"BUS_BACKPRESSURE"` or `"BUS_TIMEOUT"` (from `read_telemetry` or any actuator write):
  - If not in `"SAFE_STATE"`: set `mode = "THROTTLED"`, `last_error_code = error_code`, `backpressure_cooldown_until_ms = now_ms + 5000`.
- Recovery to `"NORMAL"`:
  - On clean `read_telemetry`: if `mode != "SAFE_STATE"` and `not relay["bus_backpressure_active"]` and `now_ms >= backpressure_cooldown_until_ms`, set `mode = "NORMAL"`. If `relay["bus_backpressure_active"]` is `True` and `mode != "SAFE_STATE"`, keep `mode = "THROTTLED"`.

### 4.3 Unit Conversion, Bounds Validation & Atomic Multi-Actuator Rollback
- **Conversions:** `W -> mW`: `int(round(w * 1000.0))`; `W -> mA`: `int(round((w / (230.0 * phases)) * 1000.0))` (`phases=1` for HP/Battery, `phases=active_wallbox_phases` for WB); reverse divides by `1000.0`. Every integer register passed to `BusHAL` MUST be `int` (never `float`/`bool`).
- **Validation (`math.isfinite`, no `bool`):**
  - Reject `NaN`, `+inf`, `-inf`.
  - `WALLBOX`: `0.0 <= power_w <= 11000.0`.
  - `HEAT_PUMP`: `0.0 <= power_w <= 11000.0`.
  - `BATTERY`: `-max_discharge_w <= power_w <= +max_charge_w`.
- **`apply_setpoints(...)` Atomic Transaction:**
  1. If `mode == "SAFE_STATE"`, return `{"ok": False, "error_code": "SAFE_STATE", "rolled_back": False}`.
  2. Validate all 3 powers against bounds (using `hal.read_bms_limits_no_fault()`).
  3. Capture `snapshot = hal.capture_actuator_state()`.
  4. Execute writes sequentially:
     - Write Heat Pump (`write_heat_pump_register`).
     - If `wallbox_phase_switch is not None`: call `write_wallbox_phase(wallbox_phase_switch, now_ms)` first (and compute wallbox `mA` using `wallbox_phase_switch`), then `write_wallbox_register`. Else `write_wallbox_register` using current `active_wallbox_phases`.
     - Write Battery (`write_battery_register`).
  5. If ANY write fails with `"BUS_BACKPRESSURE"` or `"BUS_TIMEOUT"` (or `"CRC_ERROR"` mid-cycle):
     - Immediately call `hal.rollback_actuators(snapshot, now_ms)`.
     - If `"BUS_BACKPRESSURE"` or `"BUS_TIMEOUT"`: set `mode = "THROTTLED"`, `last_error_code = err`, `backpressure_cooldown_until_ms = now_ms + 5000`.
     - Return `{"ok": False, "error_code": err, "rolled_back": True}`.
  6. Update `active_wallbox_phases` if `wallbox_phase_switch` succeeded, return `{"ok": True, "error_code": None, "rolled_back": False}`.

### 4.4 Manual Command Handling (`dispatch_manual_command`)
Order of checks:
1. **Idempotency (`command_id is not None`):** If `command_id` already cached, do NOT re-execute or consume rate-limit slot; return `{"accepted": cached["accepted"], "status": "DUPLICATE", "reason": "Duplicate command_id", "phase_switch_target": None, "effective_power_w": cached["effective_power_w"]}`.
2. **Safe State:** If `mode == "SAFE_STATE"`, return `accepted=False, status="REJECTED", reason="SAFE_STATE_ACTIVE"`.
3. **Sliding-Window Rate Limit:** Purge timestamps `<= now_ms - 1000`. If `len(timestamps) >= 5`, return `accepted=False, status="RATE_LIMITED", reason="Max 5 commands per 1000 ms"`.
4. **Target & Bounds Validation:** Reject unknown target, non-finite (`NaN`/`inf`), negative WB/HP, `> 11000.0`, or battery outside `[-max_discharge_w, +max_charge_w]` (limits read via `hal.read_bms_limits_no_fault()`) -> `accepted=False, status="REJECTED"`.
5. **Backpressure/Cooldown Throttle:** If `limits["bus_backpressure_active"]` or `now_ms < backpressure_cooldown_until_ms`: block upward ramps (`WALLBOX`/`HEAT_PUMP`: `effective_w > current_w`; `BATTERY`: `power_w > current_battery_w`) -> `accepted=False, status="THROTTLED"`. Downward shedding is allowed.
6. **Execution:**
   - For `"WALLBOX"`: apply band mapping (`< 1380.0` -> `0.0 W`; `(3680.0, 4140.0)` -> `3680.0 W` 1P; `>= 4140.0` -> 3P). If needed phase != `active_wallbox_phases`, write `0.0 W` + `relay=False` (safe Step 1, never weld!) and set `phase_switch_target = needed_phase`. Else write wallbox directly (`relay = effective_w > 0.0`).
   - For `"HEAT_PUMP"`: write `power_w`, `relay = power_w > 0.0`.
   - For `"BATTERY"`: write `power_w`.
   - On bus failure (`"BUS_BACKPRESSURE"` / `"BUS_TIMEOUT"`): rollback, enter `"THROTTLED"` with `now_ms + 5000` cooldown, return `accepted=False, status=err`.
   - On success: append `now_ms` to sliding window, cache by `command_id` (if provided), return `accepted=True, status="ACCEPTED", reason=None`.
