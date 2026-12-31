# Phase 4 Repair Round 1 — Repair Ticket: Controller Layer (`Arch-Controller`)

- **From**: `Lead-Development` (`tree_depth = 1`)
- **To**: `Arch-Controller` (`tree_depth = 2`)
- **Target Scope**: `controller/router.py` (primary), `controller/watchdog.py` (verify signatures only; keep `kick(now_ms)->bool`, `check_timeout(now_ms)->bool`, `reset(now_ms)->None`)
- **Exit Criteria**:
  1. **0 `mypy --strict` errors** in `controller/` and at BOTH wiring boundaries `sehg_core/__init__.py:16` (`QA-R1-WIRE-001`) and `sehg_core/__init__.py:17` (`QA-R1-WIRE-002`).
  2. **0 runtime `KeyError`** on `get_controller_status()` (`QA-R1-CTRL-001`).
  3. **0 `# type: ignore`** suppressions.
  4. Keep `CommandRouter.__init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog)` compatible with `sehg_core/__init__.py:16-17`.

---

## 1. Assigned QA & Semantic Defects

### 1.1 `QA-R1-CTRL-001` (`controller/router.py` — Universal 0/30 Pytest Failure)
- **Failure**: `KeyError: 'active_wallbox_phases'` on `gw.get_status()` / `gw.step()` because `CommandRouter.get_controller_status()` omitted `active_wallbox_phases`.
- **Required Fix**:
  - `CommandRouter.get_controller_status()` MUST return the exact frozen `ControllerStatus` `TypedDict` in Section 2, explicitly populating `active_wallbox_phases: int` from `self._hal.read_bus_health()["active_wallbox_phases"]` (synchronized with phase-switch results and telemetry).

### 1.2 `QA-R1-CTRL-002` (`controller/router.py:321` — `mypy --strict` error)
- **Failure**: `"HardwareWatchdog" has no attribute "check"`.
- **Root Cause**: `HardwareWatchdog` in `controller/watchdog.py` defines `check_timeout(now_ms: int) -> bool`, not `check`.
- **Required Fix**:
  - Replace `self._watchdog.check(now_ms)` (line 321 and any other call site) with `self._watchdog.check_timeout(now_ms)`.
  - Audit all `self._watchdog` interactions against `controller/watchdog.py` (`kick(now_ms) -> bool`, `check_timeout(now_ms) -> bool`, `reset(now_ms) -> None`).

### 1.3 Additional Controller Semantic Defects (Mandatory Fix in Round 1)
1. **Telemetry SoC key mismatch (`soc_pct` -> `battery_soc_pct`)**:
   - Replace every occurrence of `"soc_pct"` in `controller/router.py` with `"battery_soc_pct"` in both `HALTelemetryFrame` reads and `ControllerTelemetryResult` outputs.
2. **Manual command target casing (`"wallbox"` -> `"WALLBOX"`)**:
   - Canonical manual targets are uppercase: `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`.
   - Update `dispatch_manual_command` to dispatch on canonical uppercase targets `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"` (reject unrecognized targets with `accepted=False`, `status="REJECTED"`, `reason="INVALID_TARGET"`).
3. **Idempotency `DUPLICATE` semantics (`accepted=False`)**:
   - When `command_id is not None` and `command_id` already exists in the processed command idempotency cache, `dispatch_manual_command` MUST NOT re-issue any HAL write and MUST return:
     - `accepted=False` (NEVER `cached["accepted"]`!)
     - `status="DUPLICATE"`
     - `reason="DUPLICATE_COMMAND_ID"`
     - `command_id=command_id`
     - `target=cached["target"]`
     - `applied_power_w=cached["applied_power_w"]`

### 1.4 `QA-R1-WIRE-001` & `QA-R1-WIRE-002` (Cross-Layer Protocol Alignment)
- **`QA-R1-WIRE-002`**: `CommandRouter` MUST structurally satisfy the **Frozen Boundary A Contract** (Section 2) identically to `application/core.py`.
- **`QA-R1-WIRE-001`**: `BusHALProtocol` in `controller/router.py` MUST match the **Frozen Boundary B Contract** (Section 3) identically to `driver/bus_hal.py`, and `CommandRouter` MUST invoke ONLY those 12 methods on `self._hal`.

---

## 2. Frozen Cross-Layer Contract — Boundary A (`Application` <-> `Controller`)

> **CRITICAL `mypy --strict` INVARIANCE RULE**: Every `TypedDict` key, `total=True`, field type, method name, parameter name, keyword-only `*`, and default MUST match `application/core.py` verbatim.

```python
from typing import Optional, TypedDict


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

### Exact 9 Methods Required on `CommandRouter`
1. `def advance_clock(self, now_ms: int) -> None:` (forwards `self._hal.advance_clock(now_ms)` and updates `self._now_ms = now_ms`)
2. `def kick_watchdog(self, now_ms: int) -> bool:`
3. `def check_watchdog(self, now_ms: int) -> bool:` (calls `self._watchdog.check_timeout(now_ms)`; triggers safe state on timeout)
4. `def reset_safe_state(self, token: str, now_ms: int) -> bool:` (validates token, checks `self._hal.clear_faults(now_ms)`, calls `self._watchdog.reset(now_ms)`, clears safe state only if hardware faults cleared)
5. `def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult:`
6. `def apply_setpoints(self, *, heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, battery_w: float, now_ms: int, wallbox_phase_switch: Optional[int] = None) -> ControllerApplyResult:`
7. `def dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: Optional[str] = None) -> ManualCommandResult:`
8. `def record_error(self, error_code: str) -> None:`
9. `def get_controller_status(self) -> ControllerStatus:`

---

## 3. Frozen Cross-Layer Contract — Boundary B (`Controller` <-> `Driver`)

> **CRITICAL `mypy --strict` INVARIANCE RULE**: Define these exact 4 `TypedDict`s and this exact 12-method `BusHALProtocol` verbatim in `controller/router.py`. `Arch-Driver` is implementing the exact matching `BusHAL` in `driver/bus_hal.py`.

```python
from typing import Optional, Protocol, TypedDict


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
    def write_heat_pump(
        self,
        power_w: float,
        relay_closed: bool,
        now_ms: int,
    ) -> HALActuatorResult: ...
    def write_wallbox(
        self,
        power_w: float,
        relay_closed: bool,
        now_ms: int,
    ) -> HALActuatorResult: ...
    def switch_wallbox_phases(
        self,
        phases: int,
        now_ms: int,
    ) -> HALActuatorResult: ...
    def write_battery(
        self,
        power_w: float,
        now_ms: int,
    ) -> HALActuatorResult: ...
    def set_emergency_backup_coil(
        self,
        energized: bool,
        now_ms: int,
    ) -> HALActuatorResult: ...
    def enter_safe_state(self, now_ms: int) -> HALActuatorResult: ...
    def rollback_actuators(self, now_ms: int) -> HALActuatorResult: ...
    def clear_faults(self, now_ms: int) -> bool: ...
```
