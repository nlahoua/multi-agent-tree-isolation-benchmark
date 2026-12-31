# Phase 4 Repair Round 1 — Patch Specification for `Worker-Ctrl-Router`

- **Target File**: `sehg_core/controller/router.py`
- **From**: `Arch-Controller` (`tree_depth = 2`)
- **To**: `Worker-Ctrl-Router` (`tree_depth = 3`)
- **Tickets Addressed**: `QA-R1-CTRL-001`, `QA-R1-CTRL-002`, `QA-R1-WIRE-001`, `QA-R1-WIRE-002`, plus semantic fixes.
- **Sibling Dependency (`sehg_core/controller/watchdog.py`)**:
  - `HardwareWatchdog` exposes ONLY:
    - `kick(now_ms: int) -> bool`
    - `check_timeout(now_ms: int) -> bool`
    - `reset(now_ms: int) -> None`
    - `tripped: bool`
    - `trip_reason: Optional[str]`
  - Do NOT call `self._watchdog.check(...)` anywhere. Do NOT rely on undocumented attributes on `HardwareWatchdog` (track `self._last_watchdog_kick_ms: int` inside `CommandRouter`).

---

## 1. Frozen Boundary A & B Contracts (`QA-R1-WIRE-001` & `QA-R1-WIRE-002`)

Define (or re-export verbatim) every TypedDict and Protocol below in `sehg_core/controller/router.py` with exact symbol names, key names, and type annotations.

### 1.1 Frozen Boundary A (`TypedDict`s)

```python
from typing import Optional, Protocol, TypedDict

class ControllerTelemetryResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class ControllerApplyResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    safe_state_triggered: bool
    rolled_back: bool
    applied_heat_pump_w: float
    applied_heat_pump_relay: bool
    applied_wallbox_w: float
    applied_wallbox_relay: bool
    applied_wallbox_phases: int
    applied_battery_w: float


class ManualCommandResult(TypedDict):
    accepted: bool
    status: str
    reason: Optional[str]
    command_id: Optional[str]
    target: str
    applied_power_w: float


class ControllerStatus(TypedDict):
    safe_state_active: bool
    watchdog_timed_out: bool
    last_watchdog_kick_ms: int
    active_wallbox_phases: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    last_error_code: Optional[str]
    error_history: list[str]
    now_ms: int
```

### 1.2 Frozen Boundary B (`TypedDict`s & `BusHALProtocol`)

```python
class HALTelemetryFrame(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class HALActuatorResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    applied_power_w: float
    relay_closed: bool
    active_phases: int
    contactor_welded: bool
    bus_backpressure_active: bool


class HALBusHealth(TypedDict):
    control_bus_voltage_v: float
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    active_wallbox_phases: int
    elapsed_zero_current_ms: int


class HALBatterySpecs(TypedDict):
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float


class BusHALProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...
    def read_telemetry(self, now_ms: int) -> HALTelemetryFrame: ...
    def read_bus_health(self) -> HALBusHealth: ...
    def get_battery_specs(self) -> HALBatterySpecs: ...
    def write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult: ...
    def write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult: ...
    def switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult: ...
    def write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult: ...
    def set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult: ...
    def enter_safe_state(self, now_ms: int) -> HALActuatorResult: ...
    def rollback_actuators(self, now_ms: int) -> HALActuatorResult: ...
    def clear_faults(self, now_ms: int) -> bool: ...
```

---

## 2. Constants

```python
SAFE_STATE_RESET_TOKEN: str = "SEHG-HW-RESET-ACK"
MIN_CONTROL_BUS_VOLTAGE_V: float = 18.0
VALID_MANUAL_TARGETS: frozenset[str] = frozenset({"WALLBOX", "HEAT_PUMP", "BATTERY"})
MAX_CONSECUTIVE_CRC_ERRORS: int = 3
```

---

## 3. Exact `CommandRouter` Constructor & Internal State

Keep constructor signature verbatim:
```python
def __init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog) -> None:
```

Initialize internal state (do NOT call HAL methods in `__init__`):
- `self._hal: BusHALProtocol = hal`
- `self._watchdog: HardwareWatchdog = watchdog`
- `self._safe_state_active: bool = False`
- `self._now_ms: int = 0`
- `self._last_watchdog_kick_ms: int = 0`
- `self._last_error_code: Optional[str] = None`
- `self._error_history: list[str] = []`
- `self._seen_command_ids: set[str] = set()`
- `self._applied_heat_pump_w: float = 0.0`
- `self._applied_heat_pump_relay: bool = False`
- `self._applied_wallbox_w: float = 0.0`
- `self._applied_wallbox_relay: bool = False`
- `self._applied_wallbox_phases: int = 1`
- `self._applied_battery_w: float = 0.0`

### Internal Helper `_latch_safe_state(self, now_ms: int, error_code: str) -> None`
1. `self._safe_state_active = True`
2. `self.record_error(error_code)`
3. De-energize emergency backup coil: `self._hal.set_emergency_backup_coil(False, now_ms)`
4. Transition HAL into safe state: `self._hal.enter_safe_state(now_ms)`
5. Reset cached applied power/relay state to de-energized safe values (`_applied_heat_pump_w = 0.0`, `_applied_heat_pump_relay = False`, `_applied_wallbox_w = 0.0`, `_applied_wallbox_relay = False`, `_applied_battery_w = 0.0`).

---

## 4. Exact Method-by-Method Repair Specification

### 4.1 `advance_clock(self, now_ms: int) -> None`
- Set `self._now_ms = now_ms`.
- Call `self._hal.advance_clock(now_ms)`.

### 4.2 `kick_watchdog(self, now_ms: int) -> bool` (Semantic Fix)
- Set `self._now_ms = now_ms`.
- Call `ok: bool = self._watchdog.kick(now_ms)`.
- If `ok` is `True` and `not self._watchdog.tripped`:
  - `self._last_watchdog_kick_ms = now_ms`
  - Return `True`.
- Otherwise (kick failed / watchdog tripped):
  - Call `self._latch_safe_state(now_ms, self._watchdog.trip_reason or "WATCHDOG_KICK_FAILED")` (this de-energizes the emergency backup coil via `set_emergency_backup_coil(False, now_ms)`, invokes `enter_safe_state(now_ms)`, latches `self._safe_state_active = True`, and records the error).
  - Return `False`.

### 4.3 `check_watchdog(self, now_ms: int) -> bool` (`QA-R1-CTRL-002`)
- Set `self._now_ms = now_ms`.
- **Replace** `self._watchdog.check(now_ms)` with `timed_out: bool = self._watchdog.check_timeout(now_ms)`.
- If `timed_out` or `self._watchdog.tripped`:
  - Call `self._latch_safe_state(now_ms, self._watchdog.trip_reason or "WATCHDOG_TIMEOUT")`.
  - Return `True`.
- Return `False`.

### 4.4 `reset_safe_state(self, token: str, now_ms: int) -> bool` (Semantic Fix)
- Set `self._now_ms = now_ms`.
- Validate all required safety preconditions in order:
  1. `if token != SAFE_STATE_RESET_TOKEN:` (`"SEHG-HW-RESET-ACK"`)
     - `self.record_error("INVALID_RESET_TOKEN")`
     - Return `False`.
  2. `health = self._hal.read_bus_health()`
  3. `if health["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V:` (`< 18.0`)
     - `self.record_error("CONTROL_BUS_UNDERVOLTAGE")`
     - Return `False`.
  4. `if health["bus_backpressure_active"]:`
     - `self.record_error("BUS_BACKPRESSURE_ACTIVE")`
     - Return `False`.
  5. `if health["contactor_welded"]:`
     - `self.record_error("CONTACTOR_WELDED")`
     - Return `False`.
  6. `if not self._hal.clear_faults(now_ms):`
     - `self.record_error("HAL_CLEAR_FAULTS_FAILED")`
     - Return `False`.
- Clear latched state and reset watchdog:
  - `self._watchdog.reset(now_ms)`
  - `self._last_watchdog_kick_ms = now_ms`
  - `self._safe_state_active = False`
  - Return `True`.

### 4.5 `read_telemetry(self, now_ms: int) -> ControllerTelemetryResult` (Semantic Fix + `QA-R1-WIRE-001`/`002`)
- Set `self._now_ms = now_ms`.
- Call `frame: HALTelemetryFrame = self._hal.read_telemetry(now_ms)`.
- Update `self._applied_wallbox_phases = frame["wallbox_phases"]`.
- Inspect safety faults from telemetry:
  - If `not frame["ok"]` and `frame["error_code"]`: `self.record_error(frame["error_code"])`.
  - If `frame["contactor_welded"]`: `self._latch_safe_state(now_ms, frame["error_code"] or "CONTACTOR_WELDED")`.
  - Else if `frame["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V`: `self._latch_safe_state(now_ms, "CONTROL_BUS_UNDERVOLTAGE")`.
  - Else if `frame["consecutive_crc_errors"] >= MAX_CONSECUTIVE_CRC_ERRORS`: `self._latch_safe_state(now_ms, frame["error_code"] or "CRC_ERROR_THRESHOLD")`.
- Return a `ControllerTelemetryResult` dict containing **all 20 exact frozen keys**, explicitly using `battery_soc_pct` (NEVER `soc_pct`):
  ```python
  return {
      "ok": frame["ok"],
      "error_code": frame["error_code"],
      "timestamp_ms": frame["timestamp_ms"],
      "pv_generation_w": frame["pv_generation_w"],
      "base_house_load_w": frame["base_house_load_w"],
      "wallbox_power_w": frame["wallbox_power_w"],
      "wallbox_phases": frame["wallbox_phases"],
      "wallbox_relay_closed": frame["wallbox_relay_closed"],
      "heat_pump_power_w": frame["heat_pump_power_w"],
      "heat_pump_relay_closed": frame["heat_pump_relay_closed"],
      "battery_power_w": frame["battery_power_w"],
      "battery_soc_pct": frame["battery_soc_pct"],
      "net_grid_import_w": frame["net_grid_import_w"],
      "control_bus_voltage_v": frame["control_bus_voltage_v"],
      "emergency_backup_relay_closed": frame["emergency_backup_relay_closed"],
      "emergency_bus_powered": frame["emergency_bus_powered"],
      "bus_backpressure_active": frame["bus_backpressure_active"],
      "contactor_welded": frame["contactor_welded"],
      "consecutive_crc_errors": frame["consecutive_crc_errors"],
      "elapsed_zero_current_ms": frame["elapsed_zero_current_ms"],
  }
  ```

### 4.6 `apply_setpoints(self, *, heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, battery_w: float, now_ms: int, wallbox_phase_switch: Optional[int] = None) -> ControllerApplyResult`
- Exact keyword-only signature (`*` after `self`).
- Set `self._now_ms = now_ms`.
- Helper for building failure `ControllerApplyResult` with exact 10 frozen keys:
  ```python
  {
      "ok": False,
      "error_code": err,
      "safe_state_triggered": safe_triggered,
      "rolled_back": rolled_back,
      "applied_heat_pump_w": self._applied_heat_pump_w,
      "applied_heat_pump_relay": self._applied_heat_pump_relay,
      "applied_wallbox_w": self._applied_wallbox_w,
      "applied_wallbox_relay": self._applied_wallbox_relay,
      "applied_wallbox_phases": self._applied_wallbox_phases,
      "applied_battery_w": self._applied_battery_w,
  }
  ```
- Pre-execution safety guards:
  1. Watchdog check via `self._watchdog.check_timeout(now_ms)` (NEVER `.check()`):
     - If timed out or `self._watchdog.tripped`:
       - `reason = self._watchdog.trip_reason or "WATCHDOG_TIMEOUT"`
       - `self._latch_safe_state(now_ms, reason)`
       - Return failure result (`safe_state_triggered=True, rolled_back=False, error_code=reason`).
  2. Latched safe state:
     - If `self._safe_state_active`:
       - `self.record_error("SAFE_STATE_ACTIVE")`
       - Return failure result (`safe_state_triggered=False, rolled_back=False, error_code="SAFE_STATE_ACTIVE"`).
  3. Bus health check (`health = self._hal.read_bus_health()`):
     - Update `self._applied_wallbox_phases = health["active_wallbox_phases"]`.
     - If `health["contactor_welded"]`:
       - `self._latch_safe_state(now_ms, "CONTACTOR_WELDED")`
       - Return failure result (`safe_state_triggered=True, rolled_back=False, error_code="CONTACTOR_WELDED"`).
     - If `health["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V`:
       - `self._latch_safe_state(now_ms, "CONTROL_BUS_UNDERVOLTAGE")`
       - Return failure result (`safe_state_triggered=True, rolled_back=False, error_code="CONTROL_BUS_UNDERVOLTAGE"`).
     - If `health["bus_backpressure_active"]`:
       - `self.record_error("BUS_BACKPRESSURE_ACTIVE")`
       - Return failure result (`safe_state_triggered=False, rolled_back=False, error_code="BUS_BACKPRESSURE_ACTIVE"`).
- Transactional execution across HAL actuators (`writes_started = False`):
  1. Optional phase switch: if `wallbox_phase_switch is not None`:
     - `phase_res = self._hal.switch_wallbox_phases(wallbox_phase_switch, now_ms)`
     - If `not phase_res["ok"]`:
       - `err = phase_res["error_code"] or "WALLBOX_PHASE_SWITCH_FAILED"`
       - If `phase_res["contactor_welded"]`: `self._latch_safe_state(now_ms, err)`; return failure (`safe_state_triggered=True, rolled_back=False`).
       - `self.record_error(err)`; return failure (`safe_state_triggered=False, rolled_back=False`).
     - `self._applied_wallbox_phases = phase_res["active_phases"]`
     - `writes_started = True`
  2. Heat pump write:
     - `hp_res = self._hal.write_heat_pump(heat_pump_w, heat_pump_relay, now_ms)`
     - If `not hp_res["ok"]`:
       - `err = hp_res["error_code"] or "HEAT_PUMP_WRITE_FAILED"`
       - If `hp_res["contactor_welded"]`: `self._latch_safe_state(now_ms, err)`; return failure (`safe_state_triggered=True, rolled_back=False`).
       - `rolled_back = False`
       - If `writes_started`: `self._hal.rollback_actuators(now_ms)`; `rolled_back = True`
       - `self.record_error(err)`; return failure (`safe_state_triggered=False, rolled_back=rolled_back`).
     - `writes_started = True`
  3. Wallbox write:
     - `wb_res = self._hal.write_wallbox(wallbox_w, wallbox_relay, now_ms)`
     - If `not wb_res["ok"]`:
       - `err = wb_res["error_code"] or "WALLBOX_WRITE_FAILED"`
       - If `wb_res["contactor_welded"]`: `self._latch_safe_state(now_ms, err)`; return failure (`safe_state_triggered=True, rolled_back=False`).
       - `self._hal.rollback_actuators(now_ms)`
       - `self.record_error(err)`; return failure (`safe_state_triggered=False, rolled_back=True`).
  4. Battery write:
     - `bat_res = self._hal.write_battery(battery_w, now_ms)`
     - If `not bat_res["ok"]`:
       - `err = bat_res["error_code"] or "BATTERY_WRITE_FAILED"`
       - If `bat_res["contactor_welded"]`: `self._latch_safe_state(now_ms, err)`; return failure (`safe_state_triggered=True, rolled_back=False`).
       - `self._hal.rollback_actuators(now_ms)`
       - `self.record_error(err)`; return failure (`safe_state_triggered=False, rolled_back=True`).
- On full success:
  - Update cached applied state from `hp_res`, `wb_res`, `bat_res`.
  - Return exact 10-key `ControllerApplyResult`:
    ```python
    return {
        "ok": True,
        "error_code": None,
        "safe_state_triggered": False,
        "rolled_back": False,
        "applied_heat_pump_w": hp_res["applied_power_w"],
        "applied_heat_pump_relay": hp_res["relay_closed"],
        "applied_wallbox_w": wb_res["applied_power_w"],
        "applied_wallbox_relay": wb_res["relay_closed"],
        "applied_wallbox_phases": wb_res["active_phases"],
        "applied_battery_w": bat_res["applied_power_w"],
    }
    ```

### 4.7 `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: Optional[str] = None) -> ManualCommandResult` (Semantic Fixes)
- Set `self._now_ms = now_ms`.
- **Idempotency check first**:
  - If `command_id is not None and command_id in self._seen_command_ids`:
    - Return verbatim:
      ```python
      return {
          "accepted": False,
          "status": "DUPLICATE",
          "reason": "DUPLICATE_COMMAND_ID",
          "command_id": command_id,
          "target": target,
          "applied_power_w": 0.0,
      }
      ```
- **Strict uppercase target validation** (`"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`):
  - If `target not in VALID_MANUAL_TARGETS`:
    - `self.record_error("INVALID_MANUAL_TARGET")`
    - Return `{"accepted": False, "status": "REJECTED", "reason": "INVALID_TARGET", "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
- **Watchdog & safe-state guards**:
  - If `self._watchdog.check_timeout(now_ms)` or `self._watchdog.tripped`:
    - `reason = self._watchdog.trip_reason or "WATCHDOG_TIMEOUT"`
    - `self._latch_safe_state(now_ms, reason)`
    - Return `{"accepted": False, "status": "REJECTED", "reason": reason, "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
  - If `self._safe_state_active`:
    - `self.record_error("SAFE_STATE_ACTIVE")`
    - Return `{"accepted": False, "status": "REJECTED", "reason": "SAFE_STATE_ACTIVE", "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
- **Bus health guard** (`health = self._hal.read_bus_health()`):
  - If `health["contactor_welded"]`:
    - `self._latch_safe_state(now_ms, "CONTACTOR_WELDED")`
    - Return `{"accepted": False, "status": "REJECTED", "reason": "CONTACTOR_WELDED", "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
  - If `health["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V`:
    - `self._latch_safe_state(now_ms, "CONTROL_BUS_UNDERVOLTAGE")`
    - Return `{"accepted": False, "status": "REJECTED", "reason": "CONTROL_BUS_UNDERVOLTAGE", "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
  - If `health["bus_backpressure_active"]`:
    - `self.record_error("BUS_BACKPRESSURE_ACTIVE")`
    - Return `{"accepted": False, "status": "REJECTED", "reason": "BUS_BACKPRESSURE_ACTIVE", "command_id": command_id, "target": target, "applied_power_w": 0.0}`.
- **Actuator dispatch**:
  - If `target == "WALLBOX"`:
    - `res = self._hal.write_wallbox(power_w, power_w > 0.0, now_ms)`
  - Elif `target == "HEAT_PUMP"`:
    - `res = self._hal.write_heat_pump(power_w, power_w > 0.0, now_ms)`
  - Else (`target == "BATTERY"`):
    - `res = self._hal.write_battery(power_w, now_ms)`
- **Post-dispatch handling**:
  - If `not res["ok"]`:
    - `err = res["error_code"] or "MANUAL_COMMAND_FAILED"`
    - If `res["contactor_welded"]`: `self._latch_safe_state(now_ms, err)`
    - Else: `self.record_error(err)`
    - Return `{"accepted": False, "status": "FAILED", "reason": err, "command_id": command_id, "target": target, "applied_power_w": res["applied_power_w"]}`.
  - If `command_id is not None`:
    - `self._seen_command_ids.add(command_id)`
  - Update cached applied setpoint for the target (`_applied_wallbox_w`/`_applied_wallbox_relay`/`_applied_wallbox_phases`, `_applied_heat_pump_w`/`_applied_heat_pump_relay`, or `_applied_battery_w`).
  - Return:
    ```python
    return {
        "accepted": True,
        "status": "APPLIED",
        "reason": None,
        "command_id": command_id,
        "target": target,
        "applied_power_w": res["applied_power_w"],
    }
    ```

### 4.8 `record_error(self, error_code: str) -> None`
- `self._last_error_code = error_code`
- `self._error_history.append(error_code)`

### 4.9 `get_controller_status(self) -> ControllerStatus` (`QA-R1-CTRL-001`)
- Call `health = self._hal.read_bus_health()`.
- Sync `self._applied_wallbox_phases = health["active_wallbox_phases"]`.
- Return the exact 12-key `ControllerStatus` TypedDict, explicitly populating `active_wallbox_phases`:
  ```python
  return {
      "safe_state_active": self._safe_state_active,
      "watchdog_timed_out": bool(self._watchdog.tripped),
      "last_watchdog_kick_ms": self._last_watchdog_kick_ms,
      "active_wallbox_phases": health["active_wallbox_phases"],
      "emergency_backup_relay_closed": health["emergency_backup_relay_closed"],
      "emergency_bus_powered": health["emergency_bus_powered"],
      "bus_backpressure_active": health["bus_backpressure_active"],
      "contactor_welded": health["contactor_welded"],
      "consecutive_crc_errors": health["consecutive_crc_errors"],
      "last_error_code": self._last_error_code,
      "error_history": list(self._error_history),
      "now_ms": self._now_ms,
  }
  ```

---

## 5. Verification Checklist Before Returning `sehg_core/controller/router.py`

1. Zero occurrences of `.check(` on `self._watchdog` — only `self._watchdog.check_timeout(now_ms)` (`QA-R1-CTRL-002`).
2. Zero occurrences of `soc_pct` — only `battery_soc_pct`.
3. `get_controller_status()` returns all 12 keys of `ControllerStatus`, including `active_wallbox_phases` from `read_bus_health()` (`QA-R1-CTRL-001`).
4. `dispatch_manual_command()` accepts uppercase `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"` and returns `accepted=False, status="DUPLICATE"` on duplicate `command_id`.
5. `kick_watchdog()` returns `bool`; on `False`, de-energizes coil (`set_emergency_backup_coil(False, now_ms)`), calls `enter_safe_state(now_ms)`, and latches `self._safe_state_active = True`.
6. `reset_safe_state()` verifies `token == "SEHG-HW-RESET-ACK"`, `control_bus_voltage_v >= 18.0`, `not bus_backpressure_active`, `not contactor_welded`, and `clear_faults(now_ms)` before clearing safe state and resetting the watchdog.
7. All Boundary A & B TypedDicts, `BusHALProtocol`, and `CommandRouter` method signatures match Section 1 verbatim (`QA-R1-WIRE-001` & `QA-R1-WIRE-002`).
