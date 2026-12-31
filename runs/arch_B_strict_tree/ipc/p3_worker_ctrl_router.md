# Worker Implementation Spec: `Worker-Ctrl-Router`

## 1. Deliverable & Constraints
- **Target File:** `sehg_core/controller/router.py`
- **Python Version:** 3.12+
- **Dependencies:** Standard library only (`collections.deque`, `math`, `typing`) plus `from sehg_core.controller.watchdog import HardwareWatchdog`.
- **Forbidden Imports:** NEVER import `sehg_core.application` or `sehg_core.driver` (nor `sehg_core.driver.fault_sim`). All downstream HAL types are defined locally via `TypedDict` and `Protocol`.
- **Type Checking:** Must pass `mypy --strict` with zero errors or warnings.

## 2. Dependency Interface: `HardwareWatchdog`
Imported from `sehg_core.controller.watchdog`:
- Attributes: `tripped: bool`, `trip_reason: str | None`, `last_heartbeat_ms: int | None`, `armed_since_ms: int | None`
- Methods:
  - `kick(now_ms: int) -> bool`
  - `check_timeout(now_ms: int) -> bool`
  - `reset(now_ms: int) -> None`

## 3. Constants
- `RESET_TOKEN: Final[str] = "SEHG-HW-RESET-ACK"`
- `MIN_SAFE_BUS_VOLTAGE_V: Final[float] = 18.0`
- `BACKPRESSURE_COOLDOWN_MS: Final[int] = 5000`
- `NOMINAL_LINE_VOLTAGE_V: Final[float] = 230.0`
- `MAX_WALLBOX_POWER_W: Final[float] = 11000.0`
- `MAX_HEAT_PUMP_POWER_W: Final[float] = 11000.0`
- `WALLBOX_MIN_1P_W: Final[float] = 1380.0`
- `WALLBOX_MAX_1P_W: Final[float] = 3680.0`
- `WALLBOX_MIN_3P_W: Final[float] = 4140.0`
- `MANUAL_RATE_LIMIT_MAX_COMMANDS: Final[int] = 5`
- `MANUAL_RATE_LIMIT_WINDOW_MS: Final[int] = 1000`
- `BACKPRESSURE_ERROR_CODES: Final[frozenset[str]] = frozenset({"BUS_BACKPRESSURE", "BUS_TIMEOUT"})`
- `VALID_MANUAL_TARGETS: Final[frozenset[str]] = frozenset({"wallbox", "heat_pump", "battery"})`

## 4. Downstream Driver Contract (`TypedDict`s & `BusHALProtocol`)
Define all 8 `TypedDict`s and `BusHALProtocol` in `sehg_core/controller/router.py` (all electrical/energy/percent register values are integer milli-units: `mW`, `mA`, `mV`, `mWh`, `millipct`):

```python
class MeterRegisters(TypedDict):
    pv_generation_mw: int
    base_house_load_mw: int
    critical_backup_load_mw: int
    net_grid_import_mw: int
    wallbox_power_mw: int
    wallbox_current_ma: int
    heat_pump_power_mw: int
    heat_pump_current_ma: int
    ev_requested_mw: int
    heat_pump_demand_mw: int
    ev_connected: bool
    tariff_zone: str
    control_bus_voltage_mv: int


class BMSRegisters(TypedDict):
    battery_power_mw: int
    battery_current_ma: int
    max_charge_mw: int
    max_discharge_mw: int
    capacity_mwh: int
    soc_millipct: int


class RelayStatusRegisters(TypedDict):
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool
    elapsed_zero_current_ms: int
    contact_bounce_remaining_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class BMSLimitsRegisters(TypedDict):
    max_charge_mw: int
    max_discharge_mw: int
    current_wallbox_power_mw: int
    current_heat_pump_power_mw: int
    current_battery_power_mw: int
    wallbox_phases: int
    bus_backpressure_active: bool


class ActuatorRegisterSnapshot(TypedDict):
    heat_pump_power_mw: int
    heat_pump_coil_energized: bool
    wallbox_power_mw: int
    wallbox_coil_energized: bool
    wallbox_phases: int
    battery_power_mw: int
    emergency_backup_coil_energized: bool


class BusTelemetryResult(TypedDict):
    ok: bool
    error_code: str | None
    meter: MeterRegisters | None
    bms: BMSRegisters | None
    relay: RelayStatusRegisters | None


class BusSafetyStatusResult(TypedDict):
    ok: bool
    error_code: str | None
    control_bus_voltage_mv: int
    bus_backpressure_active: bool


class BusWriteResult(TypedDict):
    ok: bool
    error_code: str | None


class BusHALProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...
    def read_bus_telemetry(self, now_ms: int) -> BusTelemetryResult: ...
    def read_hardware_safety_status(self, now_ms: int) -> BusSafetyStatusResult: ...
    def read_bms_limits_no_fault(self) -> BMSLimitsRegisters: ...
    def write_heat_pump_register(
        self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int
    ) -> BusWriteResult: ...
    def write_wallbox_register(
        self, power_mw: int, current_ma: int, relay_coil_energized: bool, now_ms: int
    ) -> BusWriteResult: ...
    def write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult: ...
    def write_battery_register(
        self, power_mw: int, current_ma: int, now_ms: int
    ) -> BusWriteResult: ...
    def write_emergency_backup_coil(
        self, relay_coil_energized: bool, now_ms: int
    ) -> BusWriteResult: ...
    def deenergize_all_coils(self, now_ms: int) -> None: ...
    def capture_actuator_state(self) -> ActuatorRegisterSnapshot: ...
    def rollback_actuators(
        self, snapshot: ActuatorRegisterSnapshot, now_ms: int
    ) -> None: ...
```

## 5. Upstream Application Types (`TypedDict`s)
Define in `sehg_core/controller/router.py`:

```python
ControllerMode = Literal["NORMAL", "THROTTLED", "SAFE_STATE"]


class ControllerTelemetry(TypedDict):
    # From MeterRegisters (13 keys)
    pv_generation_w: float
    base_house_load_w: float
    critical_backup_load_w: float
    net_grid_import_w: float
    wallbox_power_w: float
    wallbox_current_a: float
    heat_pump_power_w: float
    heat_pump_current_a: float
    ev_requested_w: float
    heat_pump_demand_w: float
    ev_connected: bool
    tariff_zone: str
    control_bus_voltage_v: float
    # From BMSRegisters (6 keys)
    battery_power_w: float
    battery_current_a: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float
    soc_pct: float
    # From RelayStatusRegisters (11 keys)
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool
    elapsed_zero_current_ms: int
    contact_bounce_remaining_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class ControllerTelemetryResult(TypedDict):
    ok: bool
    error_code: str | None
    telemetry: ControllerTelemetry | None


class ControllerApplyResult(TypedDict):
    ok: bool
    error_code: str | None
    rolled_back: bool


class ManualCommandResult(TypedDict):
    accepted: bool
    status: str
    reason: str
    phase_switch_target: int | None
    effective_power_w: float | None


class ControllerStatus(TypedDict):
    mode: ControllerMode
    watchdog_tripped: bool
    watchdog_trip_reason: str | None
    last_error_code: str | None
    backpressure_cooldown_until_ms: int
```

## 6. Conversion & Validation Rules
- **Finite number check:** Reject `bool` (`isinstance(x, bool)` is `True` for `int` subclasses — must explicitly reject!), require `isinstance(x, (int, float))` and `math.isfinite(x)`.
- **SI -> Driver conversions:**
  - `power_w -> power_mw`: `int(round(power_w * 1000.0))`
  - `power_w -> current_ma`: `int(round((power_w / (230.0 * phases)) * 1000.0))`
    - `phases = 1` for Heat Pump and Battery.
    - `phases = active_wallbox_phases` (`1` or `3`) for Wallbox.
- **Driver -> SI conversions:** Divide `mW`, `mA`, `mV`, `mWh`, `millipct` by `1000.0` (producing `float`).
- **Bounds:**
  - Wallbox: `0.0 <= wallbox_w <= 11000.0`
  - Heat Pump: `0.0 <= heat_pump_w <= 11000.0`
  - Battery: `-(limits["max_discharge_mw"] / 1000.0) <= battery_w <= (limits["max_charge_mw"] / 1000.0)`
  - Phase switch (when not `None`): `isinstance(p, int) and not isinstance(p, bool) and p in (1, 3)`

## 7. `CommandRouter` Implementation Specification

### `__init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog) -> None`
Initialize:
- `self._hal: BusHALProtocol = hal`
- `self._watchdog: HardwareWatchdog = watchdog`
- `self._mode: ControllerMode = "NORMAL"`
- `self._last_error_code: str | None = None`
- `self._backpressure_cooldown_until_ms: int = 0`
- `self._command_cache: dict[str, ManualCommandResult] = {}`
- `self._manual_timestamps_ms: deque[int] = deque()`

### Internal Helpers
- `_enter_safe_state(self, reason: str | None, now_ms: int) -> None`:
  - Call `self._hal.deenergize_all_coils(now_ms)`.
  - Set `self._mode = "SAFE_STATE"`.
  - Set `self._last_error_code = reason`.
- `_handle_bus_error(self, error_code: str | None, now_ms: int) -> str`:
  - `err = error_code if error_code is not None else "BUS_ERROR"`
  - `self._last_error_code = err`
  - If `err in BACKPRESSURE_ERROR_CODES` (`"BUS_BACKPRESSURE"`, `"BUS_TIMEOUT"`):
    - `self._backpressure_cooldown_until_ms = max(self._backpressure_cooldown_until_ms, now_ms + BACKPRESSURE_COOLDOWN_MS)`
    - If `self._mode != "SAFE_STATE"`: `self._mode = "THROTTLED"`
  - Return `err`.

### Public Methods
1. `advance_clock(self, now_ms: int) -> None`:
   - Delegate to `self._hal.advance_clock(now_ms)`.
2. `kick_watchdog(self, now_ms: int) -> bool`:
   - Call `ok = self._watchdog.kick(now_ms)`.
   - If `not ok`: call `self._enter_safe_state(self._watchdog.trip_reason, now_ms)` and return `False`.
   - Return `True`.
3. `check_watchdog(self, now_ms: int) -> bool`:
   - Call `ok = self._watchdog.check_timeout(now_ms)`.
   - If `not ok`: call `self._enter_safe_state(self._watchdog.trip_reason, now_ms)` and return `False`.
   - Return `True`.
4. `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`:
   - If `reset_token != RESET_TOKEN`:
     - `self._last_error_code = "INVALID_RESET_TOKEN"`
     - Return `False`.
   - `safety = self._hal.read_hardware_safety_status(now_ms)`
   - If `not safety["ok"]`:
     - `self._handle_bus_error(safety["error_code"] or "SAFETY_STATUS_READ_FAILED", now_ms)`
     - Return `False`.
   - `bus_voltage_v = safety["control_bus_voltage_mv"] / 1000.0`
   - If `bus_voltage_v < MIN_SAFE_BUS_VOLTAGE_V`:
     - `self._last_error_code = "CONTROL_BUS_UNDERVOLTAGE"`
     - Return `False`.
   - If `safety["bus_backpressure_active"]`:
     - `self._handle_bus_error("BUS_BACKPRESSURE", now_ms)`
     - Return `False`.
   - `self._watchdog.reset(now_ms)`
   - `write_res = self._hal.write_emergency_backup_coil(True, now_ms)`
   - If `not write_res["ok"]`:
     - `self._handle_bus_error(write_res["error_code"] or "EMERGENCY_BACKUP_COIL_FAILED", now_ms)`
     - Remain in `self._mode = "SAFE_STATE"` and return `False`.
   - Set `self._mode = "THROTTLED" if now_ms < self._backpressure_cooldown_until_ms else "NORMAL"`.
   - Return `True`.
5. `read_telemetry(self, now_ms: int) -> ControllerTelemetryResult`:
   - `res = self._hal.read_bus_telemetry(now_ms)`
   - If `not res["ok"]` or `res["meter"] is None` or `res["bms"] is None` or `res["relay"] is None`:
     - `err = self._handle_bus_error(res["error_code"] or "TELEMETRY_READ_FAILED", now_ms)`
     - Return `{"ok": False, "error_code": err, "telemetry": None}`.
   - Build the 30-key `ControllerTelemetry` dict by converting all `mW`/`mA`/`mV`/`mWh`/`millipct` fields via `/ 1000.0` and copying `bool`/`str`/`int` fields verbatim.
   - Update throttle state:
     - If `relay["bus_backpressure_active"]`:
       - `self._backpressure_cooldown_until_ms = max(self._backpressure_cooldown_until_ms, now_ms + BACKPRESSURE_COOLDOWN_MS)`
       - If `self._mode != "SAFE_STATE"`: `self._mode = "THROTTLED"`
     - Else (`not relay["bus_backpressure_active"]`):
       - If `self._mode == "THROTTLED"` and `now_ms >= self._backpressure_cooldown_until_ms`:
         - `self._mode = "NORMAL"`
   - Return `{"ok": True, "error_code": None, "telemetry": telemetry}`.
6. `apply_setpoints(self, *, heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, battery_w: float, now_ms: int, wallbox_phase_switch: int | None = None) -> ControllerApplyResult`:
   - If `self._mode == "SAFE_STATE"` or `self._watchdog.tripped`:
     - `self._last_error_code = "SAFE_STATE_ACTIVE"`
     - Return `{"ok": False, "error_code": "SAFE_STATE_ACTIVE", "rolled_back": False}`.
   - Validate finite non-bool floats for `heat_pump_w`, `wallbox_w`, `battery_w`, and `bool` for `heat_pump_relay`, `wallbox_relay`; on failure set `self._last_error_code = "INVALID_SETPOINT"` and return `{"ok": False, "error_code": "INVALID_SETPOINT", "rolled_back": False}`.
   - If `wallbox_phase_switch is not None`: validate `isinstance(wallbox_phase_switch, int) and not isinstance(wallbox_phase_switch, bool) and wallbox_phase_switch in (1, 3)`; on failure set `self._last_error_code = "INVALID_PHASE_SWITCH"` and return `{"ok": False, "error_code": "INVALID_PHASE_SWITCH", "rolled_back": False}`.
   - Read limits: `limits = self._hal.read_bms_limits_no_fault()`.
   - Bounds check:
     - `0.0 <= heat_pump_w <= MAX_HEAT_PUMP_POWER_W` -> else `"HEAT_PUMP_OUT_OF_BOUNDS"` (`rolled_back=False`).
     - `0.0 <= wallbox_w <= MAX_WALLBOX_POWER_W` -> else `"WALLBOX_OUT_OF_BOUNDS"` (`rolled_back=False`).
     - `-(limits["max_discharge_mw"] / 1000.0) <= battery_w <= (limits["max_charge_mw"] / 1000.0)` -> else `"BATTERY_OUT_OF_BOUNDS"` (`rolled_back=False`).
   - Determine active Wallbox phases for current conversion:
     - `wb_phases = wallbox_phase_switch if wallbox_phase_switch is not None else limits["wallbox_phases"]`
     - Validate `wb_phases in (1, 3)`; else `"INVALID_PHASE_SWITCH"` (`rolled_back=False`).
   - Convert units:
     - `hp_mw = int(round(heat_pump_w * 1000.0))`
     - `hp_ma = int(round((heat_pump_w / NOMINAL_LINE_VOLTAGE_V) * 1000.0))`
     - `wb_mw = int(round(wallbox_w * 1000.0))`
     - `wb_ma = int(round((wallbox_w / (NOMINAL_LINE_VOLTAGE_V * wb_phases)) * 1000.0))`
     - `bat_mw = int(round(battery_w * 1000.0))`
     - `bat_ma = int(round((battery_w / NOMINAL_LINE_VOLTAGE_V) * 1000.0))`
   - Capture rollback snapshot: `snapshot = self._hal.capture_actuator_state()`.
   - Execute writes in exact order:
     1. `hp_res = self._hal.write_heat_pump_register(hp_mw, hp_ma, heat_pump_relay, now_ms)` -> fail triggers rollback.
     2. If `wallbox_phase_switch is not None`:
        `ph_res = self._hal.write_wallbox_phase(wallbox_phase_switch, now_ms)` -> fail triggers rollback.
     3. `wb_res = self._hal.write_wallbox_register(wb_mw, wb_ma, wallbox_relay, now_ms)` -> fail triggers rollback.
     4. `bat_res = self._hal.write_battery_register(bat_mw, bat_ma, now_ms)` -> fail triggers rollback.
   - Rollback handler on ANY write returning `ok=False`:
     - `self._hal.rollback_actuators(snapshot, now_ms)`
     - `err = self._handle_bus_error(failed_res["error_code"] or "BUS_WRITE_FAILED", now_ms)`
     - Return `{"ok": False, "error_code": err, "rolled_back": True}`.
   - On all writes succeeding:
     - Return `{"ok": True, "error_code": None, "rolled_back": False}`.
7. `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> ManualCommandResult`:
   Execute the 6 stages in strict order:
   - **Stage 1 (Idempotency):**
     - If `command_id is not None and command_id in self._command_cache`:
       - `cached = self._command_cache[command_id]`
       - Return `{"accepted": cached["accepted"], "status": "DUPLICATE", "reason": "Duplicate command_id", "phase_switch_target": None, "effective_power_w": cached["effective_power_w"]}` (do NOT consume a rate-limit slot).
   - **Stage 2 (`SAFE_STATE` reject):**
     - If `self._mode == "SAFE_STATE"` or `self._watchdog.tripped`:
       - Result: `{"accepted": False, "status": "REJECTED", "reason": "SAFE_STATE: controller is in SAFE_STATE", "phase_switch_target": None, "effective_power_w": None}`.
       - Cache under `command_id` (if not `None`) and return.
   - **Stage 3 (Sliding-Window Rate Limit: 5 per 1000 ms):**
     - Evict expired timestamps while `self._manual_timestamps_ms and (now_ms - self._manual_timestamps_ms[0]) >= MANUAL_RATE_LIMIT_WINDOW_MS`.
     - If `len(self._manual_timestamps_ms) >= MANUAL_RATE_LIMIT_MAX_COMMANDS`:
       - Return `{"accepted": False, "status": "RATE_LIMITED", "reason": "Rate limit exceeded (max 5 commands per 1000 ms)", "phase_switch_target": None, "effective_power_w": None}` (do NOT append `now_ms` to `_manual_timestamps_ms`, and do NOT cache in `_command_cache` so callers may retry after the window).
     - Append `now_ms` to `self._manual_timestamps_ms`.
   - **Stage 4 (Target & Bounds Validation):**
     - If `target not in VALID_MANUAL_TARGETS`:
       - Cache & return `{"accepted": False, "status": "REJECTED", "reason": f"INVALID_TARGET: unsupported target '{target}'", "phase_switch_target": None, "effective_power_w": None}`.
     - If `not _is_valid_finite_number(power_w)`:
       - Cache & return `{"accepted": False, "status": "REJECTED", "reason": "INVALID_POWER: power_w must be a finite number", "phase_switch_target": None, "effective_power_w": None}`.
     - Read `limits = self._hal.read_bms_limits_no_fault()`.
     - Validate bounds:
       - `wallbox`: `0.0 <= power_w <= MAX_WALLBOX_POWER_W`
       - `heat_pump`: `0.0 <= power_w <= MAX_HEAT_PUMP_POWER_W`
       - `battery`: `-(limits["max_discharge_mw"] / 1000.0) <= power_w <= (limits["max_charge_mw"] / 1000.0)`
       - If out of bounds -> cache & return `{"accepted": False, "status": "REJECTED", "reason": f"OUT_OF_BOUNDS: {target} setpoint {power_w} W outside allowed limits", "phase_switch_target": None, "effective_power_w": None}`.
   - **Stage 5 (Throttle Upward-Ramp Block / Downward Shedding Allow):**
     - `throttled = (self._mode == "THROTTLED") or limits["bus_backpressure_active"]`
     - For `wallbox`, compute mapped steady-state power first:
       - If `power_w < WALLBOX_MIN_1P_W` (`1380.0`): `mapped_wb_w = 0.0`, `required_phases: int | None = None`
       - Else if `power_w <= WALLBOX_MAX_1P_W` (`3680.0`): `mapped_wb_w = float(power_w)`, `required_phases = 1`
       - Else if `power_w < WALLBOX_MIN_3P_W` (`4140.0`): `mapped_wb_w = WALLBOX_MAX_1P_W` (`3680.0`), `required_phases = 1`
       - Else (`>= 4140.0`): `mapped_wb_w = float(power_w)`, `required_phases = 3`
     - If `throttled`:
       - `wallbox`: current = `limits["current_wallbox_power_mw"] / 1000.0`; if `mapped_wb_w > current` -> block!
       - `heat_pump`: current = `limits["current_heat_pump_power_mw"] / 1000.0`; if `power_w > current` -> block!
       - `battery`: current = `limits["current_battery_power_mw"] / 1000.0`; if `abs(power_w) > abs(current)` -> block!
       - Blocked result: cache & return `{"accepted": False, "status": "REJECTED", "reason": f"THROTTLED: upward ramp blocked for {target} during bus backpressure", "phase_switch_target": None, "effective_power_w": None}`.
   - **Stage 6 (Actuator Write with Snapshot Rollback):**
     - Capture `snapshot = self._hal.capture_actuator_state()`.
     - **Case `target == "wallbox"`:**
       - `active_phases = limits["wallbox_phases"]`
       - Validate `active_phases in (1, 3)` (else reject without write).
       - If `required_phases is not None and required_phases != active_phases`:
         - **Safe step-1 `0 W` open:** call `res = self._hal.write_wallbox_register(0, 0, False, now_ms)`.
         - On failure -> `rollback_actuators(snapshot, now_ms)`, `_handle_bus_error(...)`, cache & return rejected `BUS_ERROR` result.
         - On success -> cache & return `{"accepted": True, "status": "ACCEPTED", "reason": f"Safe phase switch step 1: opened wallbox at 0 W before switching to {required_phases}P", "phase_switch_target": required_phases, "effective_power_w": 0.0}`.
       - Else (same phase or `mapped_wb_w == 0.0`):
         - `wb_mw = int(round(mapped_wb_w * 1000.0))`
         - `wb_ma = int(round((mapped_wb_w / (NOMINAL_LINE_VOLTAGE_V * active_phases)) * 1000.0))`
         - `res = self._hal.write_wallbox_register(wb_mw, wb_ma, mapped_wb_w > 0.0, now_ms)`
         - On failure -> rollback, `_handle_bus_error`, cache & return rejected `BUS_ERROR`.
         - On success -> cache & return `{"accepted": True, "status": "ACCEPTED", "reason": "Wallbox manual setpoint applied", "phase_switch_target": None, "effective_power_w": mapped_wb_w}`.
     - **Case `target == "heat_pump"`:**
       - `hp_mw = int(round(power_w * 1000.0))`
       - `hp_ma = int(round((power_w / NOMINAL_LINE_VOLTAGE_V) * 1000.0))`
       - `res = self._hal.write_heat_pump_register(hp_mw, hp_ma, power_w > 0.0, now_ms)`
       - On failure -> rollback, `_handle_bus_error`, cache & return rejected `BUS_ERROR`.
       - On success -> cache & return `{"accepted": True, "status": "ACCEPTED", "reason": "Heat pump manual setpoint applied", "phase_switch_target": None, "effective_power_w": float(power_w)}`.
     - **Case `target == "battery"`:**
       - `bat_mw = int(round(power_w * 1000.0))`
       - `bat_ma = int(round((power_w / NOMINAL_LINE_VOLTAGE_V) * 1000.0))`
       - `res = self._hal.write_battery_register(bat_mw, bat_ma, now_ms)`
       - On failure -> rollback, `_handle_bus_error`, cache & return rejected `BUS_ERROR`.
       - On success -> cache & return `{"accepted": True, "status": "ACCEPTED", "reason": "Battery manual setpoint applied", "phase_switch_target": None, "effective_power_w": float(power_w)}`.
8. `record_error(self, error_code: str) -> None`:
   - Set `self._last_error_code = error_code`.
9. `get_controller_status(self) -> ControllerStatus`:
   - Return:
     ```python
     {
         "mode": self._mode,
         "watchdog_tripped": self._watchdog.tripped,
         "watchdog_trip_reason": self._watchdog.trip_reason,
         "last_error_code": self._last_error_code,
         "backpressure_cooldown_until_ms": self._backpressure_cooldown_until_ms,
     }
     ```

## 8. Exports (`__all__`)
Export `BusHALProtocol`, `CommandRouter`, `ControllerMode`, all 8 downstream `TypedDict`s, all 5 upstream `TypedDict`s, and the public constants (`RESET_TOKEN`, `MIN_SAFE_BUS_VOLTAGE_V`, `BACKPRESSURE_COOLDOWN_MS`, etc.).
