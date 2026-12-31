# SEHG-Core Phase 2b Architecture Summary: Controller Layer (`Arch-Controller`)

## 1. Layer Scope & Architectural Boundaries
- **Package:** `sehg_core/controller/` (`__init__.py`, `watchdog.py`, `router.py`)
- **Runtime & Typing:** Python 3.12+, standard library only (`collections`, `math`, `typing`), `mypy --strict` zero errors.
- **Strict Import Isolation:**
  - `sehg_core/controller/watchdog.py`: stdlib only; zero `sehg_core` imports.
  - `sehg_core/controller/router.py`: stdlib + `from sehg_core.controller.watchdog import HardwareWatchdog` only. Never imports `sehg_core.application` or `sehg_core.driver`.
  - `sehg_core/controller/__init__.py`: re-exports public controller API from `.watchdog` and `.router`.
- **Unit Boundary:** Sole authoritative conversion & validation boundary between Application SI `float` units (`W`, `A`, `V`, `Wh`, `%`) and Driver integer milli-units (`mW`, `mA`, `mV`, `mWh`, `millipct`).

## 2. Worker Decomposition (Depth-3 Leaf Specs)
| Worker | Target File | Spec File | Responsibility |
| --- | --- | --- | --- |
| `Worker-Ctrl-Watchdog` | `sehg_core/controller/watchdog.py` | `ipc/p3_worker_ctrl_watchdog.md` | Latched hardware window watchdog (`[20, 50]` ms closed interval, `kick`, `check_timeout`, `reset`, trip reasons). |
| `Worker-Ctrl-Router` | `sehg_core/controller/router.py` | `ipc/p3_worker_ctrl_router.md` | `BusHALProtocol` + 8 downstream `TypedDict`s, 5 upstream `TypedDict`s, `CommandRouter` unit conversion/validation, SAFE_STATE & reset gate, backpressure throttle/cooldown, atomic `apply_setpoints` with rollback, 6-stage `dispatch_manual_command`. |

## 3. Package Re-Export Spec (`sehg_core/controller/__init__.py`)
Since only the two implementation workers (`router.py`, `watchdog.py`) are spawned, `Lead-Development` should assemble `sehg_core/controller/__init__.py` to re-export:
- From `.watchdog`: `HardwareWatchdog`
- From `.router`: `ActuatorRegisterSnapshot`, `BMSLimitsRegisters`, `BMSRegisters`, `BusHALProtocol`, `BusSafetyStatusResult`, `BusTelemetryResult`, `BusWriteResult`, `CommandRouter`, `ControllerApplyResult`, `ControllerMode`, `ControllerStatus`, `ControllerTelemetry`, `ControllerTelemetryResult`, `ManualCommandResult`, `MeterRegisters`, `RelayStatusRegisters`

## 4. Key Interface Contracts
- **Downstream (`BusHALProtocol`):** Structural `typing.Protocol` with 12 methods operating on 8 `TypedDict` register/result schemas (`MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult`), all integer milli-units.
- **Upstream (`CommandRouter`):**
  - `ControllerTelemetry`: 30 flattened keys mapped 1-to-1 from `MeterRegisters` (13) + `BMSRegisters` (6) + `RelayStatusRegisters` (11) with unit suffixes converted (`_mw`->`_w`, `_ma`->`_a`, `_mv`->`_v`, `_mwh`->`_wh`, `_millipct`->`_pct`).
  - `ControllerTelemetryResult`: `ok`, `error_code`, `telemetry`.
  - `ControllerApplyResult`: `ok`, `error_code`, `rolled_back`.
  - `ManualCommandResult`: `accepted`, `status`, `reason`, `phase_switch_target`, `effective_power_w`.
  - `ControllerStatus`: `mode`, `watchdog_tripped`, `watchdog_trip_reason`, `last_error_code`, `backpressure_cooldown_until_ms`.
- **Safety & Fault Semantics:**
  - Any watchdog kick/timeout failure immediately calls `hal.deenergize_all_coils(now_ms)`, latches `mode = "SAFE_STATE"`, and sets `last_error_code = watchdog.trip_reason`.
  - `reset_safe_state` requires `"SEHG-HW-RESET-ACK"`, healthy `read_hardware_safety_status(now_ms)` with `control_bus_voltage_v >= 18.0` and `not bus_backpressure_active`, plus successful `write_emergency_backup_coil(True, now_ms)`; restores `"THROTTLED"` if `now_ms < backpressure_cooldown_until_ms` else `"NORMAL"`.
  - `BUS_BACKPRESSURE` / `BUS_TIMEOUT` enters `"THROTTLED"` (unless `"SAFE_STATE"`) with `5000 ms` cooldown; recovery to `"NORMAL"` occurs on clean `read_telemetry` with `not bus_backpressure_active` and `now_ms >= backpressure_cooldown_until_ms`.
  - `apply_setpoints` validates bounds via `read_bms_limits_no_fault()`, captures actuator snapshot, writes HP -> optional WB phase -> WB -> Battery, and invokes `rollback_actuators(snapshot, now_ms)` on any write failure.
  - `dispatch_manual_command` enforces: (1) `command_id` idempotency -> `"DUPLICATE"`, (2) `SAFE_STATE` rejection, (3) 5/1000 ms sliding-window rate limit -> `"RATE_LIMITED"`, (4) target/bounds validation, (5) throttle upward-ramp blocking (downward shedding allowed), (6) Wallbox IEC 61851 band mapping + safe step-1 `0 W` open on phase mismatch / HP / Battery writes with rollback.

## 5. Cross-Layer Alignment Checkpoints for `Lead-Development`
1. Confirm `Arch-Driver` returns dict-compatible `TypedDict` payloads matching the 8 downstream schemas and accepts positional-or-keyword arguments on all 12 `BusHALProtocol` methods.
2. Confirm `Arch-Application` expects the exact 30 `ControllerTelemetry` key names (specifically `max_charge_w`, `max_discharge_w`, `capacity_wh`, `soc_pct`), `ControllerStatus` keys, `ManualCommandResult` status strings, and lowercase manual target strings (`"wallbox"`, `"heat_pump"`, `"battery"`).
3. Confirm battery throttle semantics during `THROTTLED` mode (`abs(power_w) > abs(current_battery_power_w)` blocks magnitude ramps while allowing shedding toward `0 W` in both charge and discharge directions).
