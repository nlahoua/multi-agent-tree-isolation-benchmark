# Phase 4 — Repair Round 3 (FINAL ROUND) Directive: Lead-Development -> Architect-Controller

## Scope & Strictness
- Target layer: `sehg_core/controller/` ONLY.
- Goal: **0 `mypy --strict` errors** across `sehg_core/controller/` AND at the composition root `sehg_core/__init__.py` lines 16–17.
- No `# type: ignore`, no `Any` escape hatches, no unparameterized generics (`dict`/`list`). Use `from collections.abc import Mapping, Sequence`.

---

## Defect D-01: `sehg_core/controller/router.py:422, 448` (`float()` on `object`)

- Under `mypy --strict`, `float(x)` rejects `x: object`.
- Add strict type-narrowing helpers in `sehg_core/controller/router.py`:
  ```python
  from collections.abc import Mapping, Sequence
  from typing import SupportsFloat

  def _to_float(value: object, default: float = 0.0) -> float:
      if isinstance(value, bool):
          return float(int(value))
      if isinstance(value, (int, float, str, bytes, bytearray)):
          return float(value)
      if isinstance(value, SupportsFloat):
          return float(value)
      return default

  def _to_int(value: object, default: int = 0) -> int:
      if isinstance(value, bool):
          return int(value)
      if isinstance(value, int):
          return value
      if isinstance(value, float):
          return int(value)
      if isinstance(value, (str, bytes, bytearray)):
          return int(value)
      return default

  def _to_bool(value: object, default: bool = False) -> bool:
      if isinstance(value, bool):
          return value
      if isinstance(value, (int, float)):
          return bool(value)
      return default

  def _to_str(value: object, default: str = "") -> str:
      return value if isinstance(value, str) else default

  def _to_mapping(value: object) -> Mapping[str, object]:
      if isinstance(value, Mapping):
          return {str(k): v for k, v in value.items()}
      return {}
  ```
- Replace the `float(...)` calls at `router.py:422` and `router.py:448` (and audit the ENTIRE `controller/` layer for any `float(object)`, `int(object)`, or unnarrowed `object` operations). If raising `TypeError` on invalid input is required by existing controller logic at lines 422/448 instead of returning `default`, raise `TypeError` in a dedicated `_require_float(value: object) -> float` helper — either way, narrow via `isinstance` before calling `float()`.

---

## Defect D-02: `sehg_core/controller/__init__.py:1` (10 Missing Re-Exported Symbols in `router.py`)

`sehg_core/controller/__init__.py` imports 10 symbols from `.router` that are missing or not explicitly re-exported under `mypy --strict` (`no_implicit_reexport = True`).

### Mandatory Fixes
1. In `sehg_core/controller/router.py`:
   - Ensure ALL 10 of the following symbols are either defined in `router.py` OR imported using explicit re-export syntax (`from ... import Symbol as Symbol`), AND listed in `router.py`'s `__all__`:
     1. `ActuatorRegisterSnapshot`
     2. `BMSLimitsRegisters`
     3. `BMSRegisters`
     4. `BusSafetyStatusResult`
     5. `BusTelemetryResult`
     6. `BusWriteResult`
     7. `ControllerMode`
     8. `ControllerTelemetry`
     9. `MeterRegisters`
     10. `RelayStatusRegisters`
   - Also include `CommandRouter`, `BusHALProtocol`, `WatchdogProtocol` (and any other public symbols imported by `controller/__init__.py`) in `router.py`'s `__all__`.
2. In `sehg_core/controller/__init__.py`:
   - Re-export all public controller symbols explicitly (`from .router import X as X` AND define `__all__`) so `mypy --strict` passes with 0 re-export errors.

---

## Defect D-05 (Controller Side): `sehg_core/__init__.py:16` (`BusHALProtocol` & `WatchdogProtocol`)

Composition root calls:
```python
router = CommandRouter(hal=hal, watchdog=watchdog)
```

### Mandatory Fixes
1. `CommandRouter.__init__` MUST accept `hal: BusHALProtocol` and `watchdog: WatchdogProtocol | None = None` as keyword-or-positional arguments (any additional parameters MUST have defaults).
2. **`BusHALProtocol` in `router.py` MUST ONLY declare methods from the exact `BusHALContract` below** (either all 9 or the exact subset actually called by `CommandRouter`), with **VERBATIM** method names, parameter names, types, defaults, and return types. **DO NOT add any extra methods, properties, or nominal Controller types to `BusHALProtocol`!**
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
   - Route all `self._hal.*` calls inside `CommandRouter` strictly through these methods, parsing `Mapping[str, object]` into `BMSRegisters`, `BMSLimitsRegisters`, `MeterRegisters`, `RelayStatusRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusWriteResult`, `BusSafetyStatusResult` using `_to_float`/`_to_int`/`_to_bool`/`_to_str`/`_to_mapping`.
   - Canonical keys returned by `BusHAL`:
     - `read_telemetry_snapshot()`: `"ok"`, `"error"`, `"timestamp_s"`, `"bms"` (`"soc_pct"`, `"voltage_v"`, `"current_a"`, `"power_w"`, `"temp_c"`, `"fault_code"`, `"online"`), `"bms_limits"` (`"max_charge_w"`, `"max_discharge_w"`, `"max_charge_a"`, `"max_discharge_a"`, `"min_soc_pct"`, `"max_soc_pct"`), `"meter"` (`"grid_power_w"`, `"grid_voltage_v"`, `"grid_frequency_hz"`, `"phase_l1_a"`, `"phase_l2_a"`, `"phase_l3_a"`, `"grid_connected"`, `"pv_power_w"`, `"house_load_w"`), `"relays"` (`"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"active_wallbox_phases"`, `"trip_latched"`), `"actuators"` (`"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"emergency_mode_enabled"`).
     - `write_actuator_command(command)`: returns `{"ok": bool, "error": str | None, "applied": Mapping[str, object]}`.
     - `read_safety_status()`: returns `{"safe": bool, "bus_healthy": bool, "fault_active": bool, "fault_codes": Sequence[str], "emergency_stop_active": bool, "comm_errors": int}`.
     - `enter_safe_state()`: returns `{"ok": bool, "error": str | None}`.

3. **`WatchdogProtocol` in `router.py` MUST ONLY declare members from the exact `WatchdogContract` below** (exact subset or all 7), with **VERBATIM** signatures and `@property` decorators (NEVER bare attribute annotations!):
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
   - Route all `self._watchdog.*` calls inside `CommandRouter` strictly through these members.
   - (Note: If `HardwareWatchdog` happens to reside in `sehg_core/controller/` rather than `driver/`, ensure `HardwareWatchdog` also implements ALL 7 members of `WatchdogContract` verbatim and accepts 0 required `__init__` args.)

---

## Defect D-06 (Controller Side): `sehg_core/__init__.py:17` (`CommandRouter` -> `CommandRouterProtocol`)

Composition root calls:
```python
gateway = SEHGGateway(router=router)
```
Application's `SEHGGateway` expects `router: CommandRouterProtocol`.

### Mandatory Fix — Canonical `CommandRouterContract`
`CommandRouter` MUST implement **ALL 8 methods below verbatim** (while keeping all existing typed controller methods returning `ControllerTelemetry`, `BusTelemetryResult`, etc. intact for internal/test callers):

```python
def read_telemetry_dict(self) -> Mapping[str, object]: ...
def apply_command_dict(self, command: Mapping[str, object]) -> Mapping[str, object]: ...
def read_safety_dict(self) -> Mapping[str, object]: ...
def trigger_safe_state(self, reason: str = "") -> Mapping[str, object]: ...
def get_mode_name(self) -> str: ...
def set_mode_name(self, mode: str) -> bool: ...
def step_cycle(self, dt_s: float = 1.0) -> None: ...
def kick_watchdog(self) -> None: ...
```

#### Canonical Payload Key Schemas for `CommandRouterContract`
- `read_telemetry_dict() -> Mapping[str, object]` returns:
  - `"ok": bool`, `"error": str | None`, `"mode": str`, `"timestamp_s": float`, `"safe": bool`, `"fault_active": bool`, `"watchdog_expired": bool`
  - `"soc_pct": float`, `"battery_power_w": float`, `"battery_voltage_v": float`, `"battery_temp_c": float`
  - `"max_charge_w": float`, `"max_discharge_w": float`, `"min_soc_pct": float`, `"max_soc_pct": float`
  - `"grid_power_w": float`, `"grid_voltage_v": float`, `"grid_frequency_hz": float`, `"grid_connected": bool`, `"pv_power_w": float`, `"house_load_w": float`
  - `"phase_l1_a": float`, `"phase_l2_a": float`, `"phase_l3_a": float`
  - `"grid_relay_closed": bool`, `"emergency_bus_powered": bool`, `"wallbox_relay_closed": bool`, `"battery_contactor_closed": bool`, `"active_wallbox_phases": int`
  - `"inverter_setpoint_w": float`, `"wallbox_current_limit_a": float`, `"wallbox_target_phase": int`
- `apply_command_dict(command: Mapping[str, object]) -> Mapping[str, object]`:
  - Accepts optional keys: `"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"target_mode"`.
  - Enforces controller safety limits & watchdog check, writes via HAL, returns `{"ok": bool, "error": str | None, "mode": str, "applied": Mapping[str, object]}`.
- `read_safety_dict() -> Mapping[str, object]`:
  - Returns `{"safe": bool, "bus_healthy": bool, "fault_active": bool, "fault_codes": Sequence[str], "watchdog_expired": bool, "emergency_stop_active": bool, "mode": str}`.
- `trigger_safe_state(reason: str = "") -> Mapping[str, object]`:
  - Transitions controller to safe state, invokes `hal.enter_safe_state()`, returns `{"ok": bool, "error": str | None, "mode": str}`.
- `get_mode_name() -> str`: returns current mode value string.
- `set_mode_name(mode: str) -> bool`: transitions mode if valid and safe; returns `True` if applied.
- `step_cycle(dt_s: float = 1.0) -> None`: advances `hal.step(dt_s)` and checks watchdog/safety.
- `kick_watchdog() -> None`: kicks `self._watchdog.kick()` if `self._watchdog is not None`.

---

## Verification Checklist
- [ ] Zero `float(object)` / `int(object)` errors in `router.py` (lines 422, 448 and whole file).
- [ ] All 10 symbols in D-02 explicitly exported from `router.py` and `controller/__init__.py` (`__all__` + `as`).
- [ ] `BusHALProtocol` and `WatchdogProtocol` contain ONLY verbatim subsets of `BusHALContract` and `WatchdogContract`.
- [ ] `CommandRouter` implements ALL 8 methods of `CommandRouterContract` verbatim.
