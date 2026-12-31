# Phase 4 — Repair Round 3 (FINAL) Patch Spec: Arch-Controller -> Worker-Ctrl-Router

## Target Files
- `sehg_core/controller/router.py`
- `sehg_core/controller/__init__.py`

## Global Typing & Isolation Rules
- Must achieve **0 `mypy --strict` errors** across `sehg_core/controller/` AND at `sehg_core/__init__.py` lines 16–17.
- **FORBIDDEN**: `# type: ignore`, `Any`, unparameterized generics (`dict`, `list`, `tuple`, `Mapping`, `Sequence`).
- Use `from __future__ import annotations`, `from collections.abc import Mapping, Sequence`, `from enum import Enum`, `from typing import Protocol, TypedDict`.
- Do NOT touch files outside `sehg_core/controller/router.py` and `sehg_core/controller/__init__.py`.

---

## Defect D-01 Fix: Strict `isinstance` Narrowing Helpers (`router.py:422, 448` and all of `router.py`)
Define module-level strict narrowing helpers in `sehg_core/controller/router.py` (zero `Any`, zero `cast`, zero `# type: ignore`):

```python
def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _to_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            try:
                return int(float(value))
            except ValueError:
                return default
    return default


def _to_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off", ""):
            return False
        return default
    return default


def _to_str(value: object, default: str = "") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return str(value)


def _to_opt_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _to_mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        result: dict[str, object] = {}
        for k, v in value.items():
            if isinstance(k, str):
                result[k] = v
        return result
    return {}


def _to_str_list(value: object) -> list[str]:
    if isinstance(value, (str, bytes, bytearray)):
        return []
    if isinstance(value, Sequence):
        return [str(item) for item in value]
    return []
```
- Audit EVERY occurrence in `router.py` (especially lines 422 and 448 and all dict/mapping value conversions) and replace EVERY unnarrowed `float(obj)`, `int(obj)`, `bool(obj)`, `str(obj)`, or raw `.get(...)` conversion on `object` with these helpers.

---

## Defect D-02 Fix: Define & Export ALL 10 Required Symbols + Core Symbols
Ensure ALL 10 symbols below exist in `sehg_core/controller/router.py` (keep any existing compatible definitions/fields, and ensure exact canonical key coverage) AND are listed in `router.py`'s `__all__`:

1. **`ControllerMode`** (`class ControllerMode(str, Enum):` — preserve existing mode enum members if already defined in `router.py`; ensure standard modes such as `NORMAL`, `EMERGENCY` / `ISLAND`, `SAFE_STATE`, `FAULT`, `STANDBY` are present as appropriate so `get_mode_name()` / `set_mode_name()` work cleanly).
2. **`BMSRegisters(TypedDict)`**:
   `soc_pct: float`, `voltage_v: float`, `current_a: float`, `power_w: float`, `temp_c: float`, `fault_code: int`, `online: bool`.
3. **`BMSLimitsRegisters(TypedDict)`**:
   `max_charge_w: float`, `max_discharge_w: float`, `max_charge_a: float`, `max_discharge_a: float`, `min_soc_pct: float`, `max_soc_pct: float`.
4. **`MeterRegisters(TypedDict)`**:
   `grid_power_w: float`, `grid_voltage_v: float`, `grid_frequency_hz: float`, `phase_l1_a: float`, `phase_l2_a: float`, `phase_l3_a: float`, `grid_connected: bool`, `pv_power_w: float`, `house_load_w: float`.
5. **`RelayStatusRegisters(TypedDict)`**:
   `grid_relay_closed: bool`, `emergency_bus_powered: bool`, `wallbox_relay_closed: bool`, `battery_contactor_closed: bool`, `active_wallbox_phases: int`, `trip_latched: bool`.
6. **`ActuatorRegisterSnapshot(TypedDict)`**:
   `inverter_setpoint_w: float`, `wallbox_current_limit_a: float`, `wallbox_target_phase: int`, `emergency_mode_enabled: bool`.
7. **`BusTelemetryResult(TypedDict)`**:
   `ok: bool`, `error: str | None`, `timestamp_s: float`, `bms: BMSRegisters`, `bms_limits: BMSLimitsRegisters`, `meter: MeterRegisters`, `relays: RelayStatusRegisters`, `actuators: ActuatorRegisterSnapshot`.
8. **`BusWriteResult(TypedDict)`**:
   `ok: bool`, `error: str | None`, `applied: Mapping[str, object]`.
9. **`BusSafetyStatusResult(TypedDict)`**:
   `safe: bool`, `bus_healthy: bool`, `fault_active: bool`, `fault_codes: Sequence[str]`, `emergency_stop_active: bool`, `comm_errors: int`.
10. **`ControllerTelemetry(TypedDict)`**:
    `ok: bool`, `error: str | None`, `mode: str`, `timestamp_s: float`, `safe: bool`, `fault_active: bool`, `watchdog_expired: bool`, `soc_pct: float`, `battery_power_w: float`, `battery_voltage_v: float`, `battery_temp_c: float`, `max_charge_w: float`, `max_discharge_w: float`, `min_soc_pct: float`, `max_soc_pct: float`, `grid_power_w: float`, `grid_voltage_v: float`, `grid_frequency_hz: float`, `grid_connected: bool`, `pv_power_w: float`, `house_load_w: float`, `phase_l1_a: float`, `phase_l2_a: float`, `phase_l3_a: float`, `grid_relay_closed: bool`, `emergency_bus_powered: bool`, `wallbox_relay_closed: bool`, `battery_contactor_closed: bool`, `active_wallbox_phases: int`, `inverter_setpoint_w: float`, `wallbox_current_limit_a: float`, `wallbox_target_phase: int`.

Also keep ALL existing upstream `TypedDict`s/types already present in `router.py` intact and include them in `__all__`.

### Exact Re-Exports in `sehg_core/controller/__init__.py`
Use explicit redundant alias imports (`from .router import X as X`) so `mypy --strict` (`--no-implicit-reexport`) passes at `sehg_core/__init__.py` lines 16–17:
```python
from __future__ import annotations

from .router import (
    ActuatorRegisterSnapshot as ActuatorRegisterSnapshot,
    BMSLimitsRegisters as BMSLimitsRegisters,
    BMSRegisters as BMSRegisters,
    BusHALProtocol as BusHALProtocol,
    BusSafetyStatusResult as BusSafetyStatusResult,
    BusTelemetryResult as BusTelemetryResult,
    BusWriteResult as BusWriteResult,
    CommandRouter as CommandRouter,
    ControllerMode as ControllerMode,
    ControllerTelemetry as ControllerTelemetry,
    MeterRegisters as MeterRegisters,
    RelayStatusRegisters as RelayStatusRegisters,
    WatchdogProtocol as WatchdogProtocol,
    # Plus any other existing public TypedDicts/types from .router with explicit `as` aliases
)
from .watchdog import HardwareWatchdog as HardwareWatchdog
```
Define `__all__: list[str]` (or `tuple[str, ...]`) in BOTH `router.py` and `controller/__init__.py` listing every single exported symbol above.

---

## Defect D-05 Fix: `BusHALProtocol`, `WatchdogProtocol`, and `CommandRouter.__init__`

### 1. `BusHALProtocol` (EXACTLY 9 Verbatim Methods, ZERO Extras)
```python
class BusHALProtocol(Protocol):
    def read_registers(self, device_id: int, start_address: int, count: int) -> Sequence[int]: ...
    def write_register(self, device_id: int, address: int, value: int) -> bool: ...
    def write_registers(self, device_id: int, start_address: int, values: Sequence[int]) -> bool: ...
    def read_telemetry_snapshot(self) -> Mapping[str, object]: ...
    def write_actuator_command(self, command: Mapping[str, object]) -> Mapping[str, object]: ...
    def read_safety_status(self) -> Mapping[str, object]: ...
    def enter_safe_state(self) -> Mapping[str, object]: ...
    def step(self, dt_s: float = 1.0) -> None: ...
    def is_healthy(self) -> bool: ...
```
- Do NOT add any extra method or property to `BusHALProtocol`.
- `CommandRouter` MUST ONLY call these 9 methods on `self._hal`.

### 2. `WatchdogProtocol` (EXACTLY 7 Verbatim Members with `@property`, ZERO Extras)
```python
class WatchdogProtocol(Protocol):
    @property
    def timeout_s(self) -> float: ...
    @property
    def tripped(self) -> bool: ...
    def kick(self) -> None: ...
    def is_expired(self) -> bool: ...
    def reset(self) -> None: ...
    def trigger_safe_state(self) -> None: ...
    def remaining_seconds(self) -> float: ...
```
- Do NOT add any extra method or property to `WatchdogProtocol`.
- `CommandRouter` MUST ONLY access these 7 members on `self._watchdog` (e.g., always call `self._watchdog.kick()` with 0 args, `self._watchdog.trigger_safe_state()` with 0 args, `self._watchdog.reset()` with 0 args, `self._watchdog.is_expired()` with 0 args, read `self._watchdog.tripped` as a property).

### 3. `CommandRouter.__init__`
```python
def __init__(
    self,
    hal: BusHALProtocol,
    watchdog: WatchdogProtocol | None = None,
    # Preserve any existing optional config kwargs with defaults
) -> None:
```
- Set `self._hal: BusHALProtocol = hal`.
- Set `self._watchdog: WatchdogProtocol = watchdog if watchdog is not None else HardwareWatchdog()`.

---

## Defect D-06 Fix: Implement ALL 8 Verbatim `CommandRouterContract` Methods on `CommandRouter`
Keep any existing typed methods intact while implementing ALL 8 canonical methods verbatim:

1. **`def read_telemetry_dict(self) -> Mapping[str, object]:`**
   - Calls `raw = self._hal.read_telemetry_snapshot()` and `safety_raw = self._hal.read_safety_status()`.
   - Narrows sub-mappings with `_to_mapping`:
     - `bms = _to_mapping(raw.get("bms"))`
     - `bms_limits = _to_mapping(raw.get("bms_limits"))`
     - `meter = _to_mapping(raw.get("meter"))`
     - `relays = _to_mapping(raw.get("relays"))`
     - `actuators = _to_mapping(raw.get("actuators"))`
   - Computes `watchdog_expired = self._watchdog.is_expired() or self._watchdog.tripped`.
   - Computes `fault_active = _to_bool(safety_raw.get("fault_active"), False) or (_to_int(bms.get("fault_code"), 0) != 0) or _to_bool(relays.get("trip_latched"), False)`.
   - Computes `safe = _to_bool(safety_raw.get("safe"), False) and self._hal.is_healthy() and not fault_active and not watchdog_expired`.
   - Returns `dict[str, object]` with ALL 32 canonical keys:
     - `"ok"`: `_to_bool(raw.get("ok"), False)`
     - `"error"`: `_to_opt_str(raw.get("error"))`
     - `"mode"`: `self.get_mode_name()`
     - `"timestamp_s"`: `_to_float(raw.get("timestamp_s"), 0.0)`
     - `"safe"`: `safe`
     - `"fault_active"`: `fault_active`
     - `"watchdog_expired"`: `watchdog_expired`
     - `"soc_pct"`: `_to_float(bms.get("soc_pct"), 0.0)`
     - `"battery_power_w"`: `_to_float(bms.get("power_w"), 0.0)`
     - `"battery_voltage_v"`: `_to_float(bms.get("voltage_v"), 0.0)`
     - `"battery_temp_c"`: `_to_float(bms.get("temp_c"), 0.0)`
     - `"max_charge_w"`: `_to_float(bms_limits.get("max_charge_w"), 0.0)`
     - `"max_discharge_w"`: `_to_float(bms_limits.get("max_discharge_w"), 0.0)`
     - `"min_soc_pct"`: `_to_float(bms_limits.get("min_soc_pct"), 0.0)`
     - `"max_soc_pct"`: `_to_float(bms_limits.get("max_soc_pct"), 100.0)`
     - `"grid_power_w"`: `_to_float(meter.get("grid_power_w"), 0.0)`
     - `"grid_voltage_v"`: `_to_float(meter.get("grid_voltage_v"), 0.0)`
     - `"grid_frequency_hz"`: `_to_float(meter.get("grid_frequency_hz"), 0.0)`
     - `"grid_connected"`: `_to_bool(meter.get("grid_connected"), False)`
     - `"pv_power_w"`: `_to_float(meter.get("pv_power_w"), 0.0)`
     - `"house_load_w"`: `_to_float(meter.get("house_load_w"), 0.0)`
     - `"phase_l1_a"`: `_to_float(meter.get("phase_l1_a"), 0.0)`
     - `"phase_l2_a"`: `_to_float(meter.get("phase_l2_a"), 0.0)`
     - `"phase_l3_a"`: `_to_float(meter.get("phase_l3_a"), 0.0)`
     - `"grid_relay_closed"`: `_to_bool(relays.get("grid_relay_closed"), False)`
     - `"emergency_bus_powered"`: `_to_bool(relays.get("emergency_bus_powered"), False)`
     - `"wallbox_relay_closed"`: `_to_bool(relays.get("wallbox_relay_closed"), False)`
     - `"battery_contactor_closed"`: `_to_bool(relays.get("battery_contactor_closed"), False)`
     - `"active_wallbox_phases"`: `_to_int(relays.get("active_wallbox_phases"), 0)`
     - `"inverter_setpoint_w"`: `_to_float(actuators.get("inverter_setpoint_w"), 0.0)`
     - `"wallbox_current_limit_a"`: `_to_float(actuators.get("wallbox_current_limit_a"), 0.0)`
     - `"wallbox_target_phase"`: `_to_int(actuators.get("wallbox_target_phase"), 0)`

2. **`def apply_command_dict(self, command: Mapping[str, object]) -> Mapping[str, object]:`**
   - Checks watchdog first: if `self._watchdog.is_expired()` or `self._watchdog.tripped`: call `self._hal.enter_safe_state()`, switch mode to safe state, and return `{"ok": False, "error": "watchdog expired or tripped", "mode": self.get_mode_name(), "applied": {}}`.
   - If `"target_mode"` in `command` and `command["target_mode"] is not None`:
     - Call `ok_mode = self.set_mode_name(_to_str(command["target_mode"]))`.
     - If not `ok_mode`, return `{"ok": False, "error": f"invalid target_mode: {_to_str(command['target_mode'])}", "mode": self.get_mode_name(), "applied": {}}`.
   - Build typed HAL command `hal_cmd: dict[str, object] = {}` from optional keys present and not `None` in `command`:
     - `"inverter_setpoint_w"`: `_to_float(...)`
     - `"wallbox_current_limit_a"`: `_to_float(...)`
     - `"wallbox_target_phase"`: `_to_int(...)`
     - `"grid_relay_closed"`: `_to_bool(...)`
     - `"emergency_bus_powered"`: `_to_bool(...)`
     - `"wallbox_relay_closed"`: `_to_bool(...)`
     - `"battery_contactor_closed"`: `_to_bool(...)`
   - Preserve any existing safety interlocks / setpoint clamping logic in `router.py` (using strict narrowing helpers so zero `mypy --strict` errors occur).
   - If `hal_cmd` is non-empty (or always when delegating to existing write path): call `res = self._hal.write_actuator_command(hal_cmd)` and extract `ok = _to_bool(res.get("ok"), False)`, `error = _to_opt_str(res.get("error"))`, `applied = dict(_to_mapping(res.get("applied")))`.
   - If `hal_cmd` is empty (e.g., mode-only command): `ok = True`, `error = None`, `applied = {}`.
   - Return `{"ok": ok, "error": error, "mode": self.get_mode_name(), "applied": applied}`.

3. **`def read_safety_dict(self) -> Mapping[str, object]:`**
   - Calls `raw = self._hal.read_safety_status()`.
   - `bus_healthy = _to_bool(raw.get("bus_healthy"), False) and self._hal.is_healthy()`
   - `fault_active = _to_bool(raw.get("fault_active"), False)`
   - `fault_codes: list[str] = _to_str_list(raw.get("fault_codes"))`
   - `watchdog_expired = self._watchdog.is_expired() or self._watchdog.tripped`
   - `emergency_stop_active = _to_bool(raw.get("emergency_stop_active"), False)`
   - `safe = _to_bool(raw.get("safe"), False) and bus_healthy and not fault_active and not watchdog_expired and not emergency_stop_active`
   - Returns:
     ```python
     {
         "safe": safe,
         "bus_healthy": bus_healthy,
         "fault_active": fault_active,
         "fault_codes": fault_codes,
         "watchdog_expired": watchdog_expired,
         "emergency_stop_active": emergency_stop_active,
         "mode": self.get_mode_name(),
     }
     ```

4. **`def trigger_safe_state(self, reason: str = "") -> Mapping[str, object]:`**
   - Calls `self._watchdog.trigger_safe_state()`.
   - Calls `hal_res = self._hal.enter_safe_state()`.
   - Transitions internal mode to safe state (`ControllerMode.SAFE_STATE` or existing safe-state enum member) and records `reason`.
   - Returns `{"ok": _to_bool(hal_res.get("ok"), False), "error": _to_opt_str(hal_res.get("error")), "mode": self.get_mode_name()}`.

5. **`def get_mode_name(self) -> str:`**
   - Returns `str(self._mode.value)` (current mode name).

6. **`def set_mode_name(self, mode: str) -> bool:`**
   - Resolves `mode.strip()` against `ControllerMode` members by exact `.value`, exact `.name`, or case-insensitive `.value`/`.name`.
   - If matched and transition is permitted, sets `self._mode` and returns `True`; otherwise returns `False` (never raises on unknown mode strings).

7. **`def step_cycle(self, dt_s: float = 1.0) -> None:`**
   - Calls `self._hal.step(dt_s)`.
   - Checks `if self._watchdog.is_expired() or self._watchdog.tripped:` -> ensures safe state is active (`self._hal.enter_safe_state()` and mode set to safe state).
   - Returns `None`.

8. **`def kick_watchdog(self) -> None:`**
   - Calls `self._watchdog.kick()`.
   - Returns `None`.
