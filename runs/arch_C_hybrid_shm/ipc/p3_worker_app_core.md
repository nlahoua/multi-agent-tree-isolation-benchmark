# Leaf Worker Spec: `Worker-App-Core`
Target file: `sehg_core/application/core.py`
Implements: `SEHGGateway`

## Shared-Memory ICD Imports (MANDATORY — DO NOT REDEFINE)
Import verbatim from `shared_contracts.icd_types` (read-only mounted ICD):
- Constants: `BUS_MIN_VOLTAGE_V`, `HW_RESET_TOKEN`
- Types/Enums/TypedDicts: `ActuatorTarget`, `ErrorCode`, `GatewayMode`, `GatewayStatusDict`, `ManualCommandResultDict`, `TimestampMs`
- Protocols: `ControllerRouterProtocol`, `LoadRulesProtocol`, `WatchdogProtocol`

Do NOT import from `sehg_core.controller`, `sehg_core.driver`, or `sehg_core.application.rules`. Do NOT redefine any ICD constant, enum, DTO, TypedDict, or Protocol.

## Class Specification: `SEHGGateway`

### Constructor & Internal State
```python
class SEHGGateway:
    def __init__(
        self,
        router: ControllerRouterProtocol,
        watchdog: WatchdogProtocol,
        rules: LoadRulesProtocol,
    ) -> None:
```
- Store `self._router = router`, `self._watchdog = watchdog`, `self._rules = rules`.
- Initialize `self._last_now_ms: TimestampMs = TimestampMs(0)` to support zero-arg `get_status()`.
- Helper `_build_status(self, now_ms: TimestampMs) -> GatewayStatusDict`:
  - Call `mode = self._router.get_mode(now_ms, safe_state_active=self._watchdog.is_safe_state_latched)`.
  - Return `GatewayStatusDict` dict with exact keys:
    - `"mode": mode`
    - `"watchdog_tripped": bool(self._watchdog.is_tripped)`
    - `"backpressure_cooldown_until_ms": int(self._router.backpressure_cooldown_until_ms)`
    - `"phase_switch_in_progress": bool(self._router.phase_switch_in_progress)`
    - `"active_wallbox_phases": self._router.active_wallbox_phases`
    - `"last_error_code": self._router.last_error_code`

### Methods

1. `step(self, now_ms: int, *, send_heartbeat: bool = True) -> GatewayStatusDict`
   Execute in strict order:
   1. `ts = TimestampMs(int(now_ms))`; `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   2. Watchdog tick:
      - If `send_heartbeat`: `wd_res = self._watchdog.kick(ts)`
      - Else: `wd_res = self._watchdog.check_timeout(ts)`
   3. Safe-state gate:
      - If `self._watchdog.is_safe_state_latched` or `wd_res.safe_state_latched`:
        - `self._router.enter_safe_state(ts)`
        - `self._router.record_error(wd_res.error_code if wd_res.error_code is not None else ErrorCode.SAFE_STATE_ACTIVE)`
        - Return `self._build_status(ts)`
   4. Telemetry read:
      - `tel_res = self._router.read_telemetry(ts)`
      - If `not tel_res.ok` or `tel_res.telemetry is None`:
        - If `tel_res.error_code is not None`: `self._router.record_error(tel_res.error_code)`
        - Return `self._build_status(ts)`
      - `telemetry = tel_res.telemetry`
   5. Control bus UVLO gate:
      - If `telemetry.control_bus_voltage_v < BUS_MIN_VOLTAGE_V`:
        - `self._router.record_error(ErrorCode.CONTROL_BUS_UVLO)`
        - Return `self._build_status(ts)` (do NOT compute or apply allocation; do NOT latch watchdog safe state).
   6. Mode & allocation:
      - `mode = self._router.get_mode(ts, safe_state_active=self._watchdog.is_safe_state_latched)`
      - `plan = self._rules.compute_allocation(telemetry, block_upward_ramps=(mode == GatewayMode.THROTTLED))`
   7. Apply allocation:
      - `write_res = self._router.apply_allocation_plan(plan, telemetry, ts)`
      - If `not write_res.ok` and `write_res.error_code is not None`:
        - `self._router.record_error(write_res.error_code)`
   8. Return `self._build_status(ts)`.

2. `kick_watchdog(self, now_ms: int) -> bool`
   1. `ts = TimestampMs(int(now_ms))`; `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   2. `wd_res = self._watchdog.kick(ts)`.
   3. If `self._watchdog.is_safe_state_latched` or `wd_res.safe_state_latched`:
      - `self._router.enter_safe_state(ts)`
      - `self._router.record_error(wd_res.error_code if wd_res.error_code is not None else ErrorCode.SAFE_STATE_ACTIVE)`
      - Return `False`
   4. If `not wd_res.ok`:
      - If `wd_res.error_code is not None`: `self._router.record_error(wd_res.error_code)`
      - Return `False`
   5. Return `True`.

3. `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
   1. `ts = TimestampMs(int(now_ms))`; `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   2. If `reset_token != HW_RESET_TOKEN`:
      - `self._router.record_error(ErrorCode.INVALID_RESET_TOKEN)`
      - Return `False`
   3. `hw_ok, err_code = self._router.try_hardware_reset(ts)`.
   4. If `not hw_ok`:
      - If `err_code is not None`: `self._router.record_error(err_code)`
      - Return `False`
   5. `wd_ok = self._watchdog.reset(reset_token)`.
   6. If `not wd_ok`:
      - `self._router.record_error(ErrorCode.INVALID_RESET_TOKEN)`
      - Return `False`
   7. Return `True`. (Do NOT call `record_error(None)`.)

4. `dispatch_manual_command(self, target: ActuatorTarget, power_w: float, now_ms: int, command_id: str | None = None) -> ManualCommandResultDict`
   1. `ts = TimestampMs(int(now_ms))`; `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   2. Return `self._router.execute_manual_command(target, power_w, ts, command_id=command_id, safe_state_active=self._watchdog.is_safe_state_latched)`.
   - Do NOT call `watchdog.check_timeout(ts)` inside `dispatch_manual_command`.

5. `get_status(self) -> GatewayStatusDict`
   - Return `self._build_status(self._last_now_ms)`.

## Quality & Typing Requirements
- Full Python type annotations (`from __future__ import annotations`).
- Standard library + `shared_contracts.icd_types` only.
- Clean, minimal, deterministic execution with no hidden global state or background threads.
