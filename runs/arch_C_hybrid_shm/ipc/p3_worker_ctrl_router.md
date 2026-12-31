# Worker Spec: `Worker-Ctrl-Router` -> `sehg_core/controller/router.py`

## Shared-Memory Contract Rule
Import ALL shared types, unit NewTypes, conversion helpers (`watts_to_mw`, `mw_to_watts`, `amps_to_ma`, `ma_to_amps`, `volts_to_mv`, `mv_to_volts`, `watts_to_ma`, `ma_to_watts`, `mw_to_ma`), constants, enums, DTOs, `BusHALProtocol`, and `ControllerRouterProtocol` verbatim from `shared_contracts.icd_types` (mounted read-only). Do NOT redefine duplicates. Match exact DTO field names, sign conventions (especially battery charge/discharge sign and grid-draw formula), and Protocol method signatures from `shared_contracts/icd_types.py`. Zero imports from Application, Driver concrete classes, or `watchdog.py`.

## Deliverable
- Module: `sehg_core/controller/router.py`
- Class: `ControllerRouter` implementing `ControllerRouterProtocol`.

## Constructor & State
- `__init__(self, bus_hal: BusHALProtocol) -> None`
- Internal state:
  - `_bus: BusHALProtocol = bus_hal`
  - `_backpressure_cooldown_until_ms: Optional[TimestampMs] = None`
  - `_last_error_code: Optional[ErrorCode] = None`
  - `_last_telemetry: Optional[MeterTelemetryW] = None`
  - Phase-switch state machine:
    - `_phase_switch_in_progress: bool = False`
    - `_phase_switch_started_ms: Optional[TimestampMs] = None`
    - `_phase_switch_target_phases: Optional[WallboxPhase] = None`
    - `_phase_switch_target_power_w: Optional[Watts] = None`
  - Manual command state:
    - `_idempotency_cache: dict[str, ManualCommandResultDict] = {}`
    - `_manual_cmd_timestamps: deque[TimestampMs] = deque()`
- Protocol properties & helpers:
  - `backpressure_cooldown_until_ms -> Optional[TimestampMs]`
  - `phase_switch_in_progress -> bool`
  - `active_wallbox_phases -> WallboxPhase` (delegate to `self._bus.get_active_wallbox_phases()`)
  - `last_error_code -> Optional[ErrorCode]`
  - `record_error(error_code: Optional[ErrorCode]) -> None`
  - `advance_clock(now_ms: TimestampMs) -> None` -> `self._bus.advance_time(now_ms)`

## Unit Conversion & Validation Boundary
`ControllerRouter` is the sole boundary converting float `Watts`/`Amps`/`Volts` <-> integer `MilliWatts`/`MilliAmps`/`MilliVolts` using the ICD helpers.
- Validation helper `_validate_setpoint(target, power_w) -> Optional[ErrorCode]`:
  1. `target` must be an `ActuatorTarget` member (`WALLBOX`, `HEAT_PUMP`, `BATTERY`); else `ErrorCode.INVALID_TARGET`.
  2. Reject `bool`, non-real, `math.isnan(power_w)`, or `math.isinf(power_w)` -> `ErrorCode.INVALID_VALUE_NON_FINITE`.
  3. Bounds:
     - `WALLBOX` / `HEAT_PUMP`: `< 0.0` -> `ErrorCode.OUT_OF_BOUNDS_NEGATIVE`; `> MAX_GRID_DRAW_WATTS` (`11000.0`) -> `ErrorCode.OUT_OF_BOUNDS_MAX`.
     - `BATTERY`: honor any battery min/max constants in `shared_contracts/icd_types.py`, else `abs(power_w) > MAX_GRID_DRAW_WATTS` -> `ErrorCode.OUT_OF_BOUNDS_BATTERY`.

## Mode Arbitration (`get_mode`)
`get_mode(now_ms: TimestampMs, *, safe_state_active: bool) -> GatewayMode`
1. If `safe_state_active` is `True`: return `GatewayMode.SAFE_STATE`.
2. If `mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V` (`18.0`): record `ErrorCode.CONTROL_BUS_UVLO` and return `GatewayMode.SAFE_STATE`.
3. If `self._bus.is_bus_backpressure_active()` or (`self._backpressure_cooldown_until_ms is not None and now_ms < self._backpressure_cooldown_until_ms`): return `GatewayMode.THROTTLED`.
4. Otherwise: clear `self._backpressure_cooldown_until_ms = None` and return `GatewayMode.NORMAL`.

## Telemetry Read (`read_telemetry`)
`read_telemetry(now_ms: TimestampMs) -> TelemetryReadResult`
- Attempt up to `CRC_BACKPRESSURE_THRESHOLD` (`3`) calls to `self._bus.read_meter_registers(now_ms)`:
  - On success: convert `MeterRegistersMW` -> `MeterTelemetryW` via ICD helpers (`mw_to_watts`, `ma_to_amps`, `mv_to_volts`), store `_last_telemetry`, return success `TelemetryReadResult`.
  - On `ErrorCode.CRC_ERROR`:
    - Record `ErrorCode.CRC_ERROR`.
    - If `self._bus.is_bus_backpressure_active()`: enter cooldown (`now_ms + BACKPRESSURE_COOLDOWN_MS`), record `ErrorCode.BUS_BACKPRESSURE`, stop retrying, return failure `TelemetryReadResult` with `ErrorCode.BUS_BACKPRESSURE`.
    - Else if attempt `< CRC_BACKPRESSURE_THRESHOLD`: retry immediately.
    - Else (retries exhausted): return failure `TelemetryReadResult` with `ErrorCode.CRC_ERROR`.
  - On `ErrorCode.BUS_BACKPRESSURE` or `ErrorCode.LATENCY_TIMEOUT`:
    - Set `_backpressure_cooldown_until_ms = TimestampMs(now_ms + BACKPRESSURE_COOLDOWN_MS)` (`now_ms + 5000`).
    - Record error code, stop retrying, return failure `TelemetryReadResult`.
  - On any other error: record error code, stop retrying, return failure `TelemetryReadResult`.

## Safe Wallbox 1P/3P Phase-Switch State Machine
- Target phase selection (when `wallbox_w > 0.0`):
  - If `LoadAllocationPlanW` provides an explicit phase field in `shared_contracts/icd_types.py`, use it.
  - Otherwise: `3` if `wallbox_w > WALLBOX_1P_MAX_W` (`3680.0`), `1` if `wallbox_w <= WALLBOX_1P_MAX_W` (`3680.0`).
  - When `wallbox_w == 0.0`: keep current phase (no switch).
- Helper `_phase_switch_ready(now_ms: TimestampMs) -> bool`:
  - Returns `True` iff ALL hold:
    1. `self._phase_switch_in_progress` is `True` and `self._phase_switch_started_ms is not None`
    2. `self._bus.get_elapsed_zero_current_ms(now_ms) >= PHASE_SWITCH_DEAD_TIME_MS` (`3000`)
    3. `(now_ms - self._phase_switch_started_ms) >= PHASE_SWITCH_DEAD_TIME_MS` (`3000`)
    4. `not self._bus.is_contact_bounce_active()`
- Helper `_cancel_phase_switch() -> None`:
  - Resets `_phase_switch_in_progress = False`, `_phase_switch_started_ms = None`, `_phase_switch_target_phases = None`, `_phase_switch_target_power_w = None`.
- Transitions:
  1. **Initiate**: When `target_phases != active_wallbox_phases` and `not _phase_switch_in_progress`:
     - Guard: if `self._bus.is_contactor_welded()`, record `ErrorCode.CONTACTOR_WELDED` and fail without switching.
     - Command `WALLBOX` to `MilliWatts(0)` to de-energize to zero current.
     - Latch `_phase_switch_in_progress = True`, `_phase_switch_started_ms = now_ms`, `_phase_switch_target_phases = target_phases`, `_phase_switch_target_power_w = wallbox_w`.
  2. **Hold**: While `_phase_switch_in_progress` and `not _phase_switch_ready(now_ms)`:
     - Guard: if `self._bus.is_contactor_welded()`, fail with `ErrorCode.CONTACTOR_WELDED`.
     - Wallbox MUST remain at `MilliWatts(0)`.
  3. **Complete & Re-energize**: When `_phase_switch_ready(now_ms)` and `not self._bus.is_contactor_welded()`:
     - Call `self._bus.set_wallbox_phase(self._phase_switch_target_phases, now_ms)`.
     - On success: `_cancel_phase_switch()` and proceed to write non-zero wallbox power (`watts_to_mw(...)`).
     - On failure: roll back snapshot, set cooldown if backpressure/timeout, keep wallbox de-energized.

## Allocation Plan Execution (`apply_allocation_plan`)
`apply_allocation_plan(plan: LoadAllocationPlanW, telemetry: MeterTelemetryW, now_ms: TimestampMs) -> LayerWriteResult`
1. Update `self._last_telemetry = telemetry`.
2. Validate all 3 plan setpoints (`HEAT_PUMP`, `WALLBOX`, `BATTERY`) via `_validate_setpoint`; on failure record error and return `LayerWriteResult(..., ok=False, rolled_back=False)` before touching HAL.
3. Capture `pre_snapshot = self._bus.capture_actuator_snapshot()` and save current `_phase_switch_*` tuple for rollback.
4. Resolve wallbox phase-switch state machine for this tick:
   - If `_phase_switch_in_progress`:
     - If `self._bus.is_contactor_welded()`: record `CONTACTOR_WELDED`, restore snapshot & state, return failure (`rolled_back=True`).
     - If `_phase_switch_ready(now_ms)`: call `set_wallbox_phase(...)`; on failure restore snapshot & state, apply cooldown if backpressure/timeout, return failure (`rolled_back=True`); on success `_cancel_phase_switch()` and use `plan` wallbox watts.
     - Else: hold wallbox write at `0.0 W` (`MilliWatts(0)`) while dead-time/bounce elapses.
   - Else if `plan` requires switching phases (`target_phases != active_wallbox_phases` and `plan.wallbox_w > 0.0`):
     - If `self._bus.is_contactor_welded()`: record `CONTACTOR_WELDED`, return failure (`rolled_back=False`).
     - Write `0.0 W` for wallbox on this tick and stage pending phase-switch state (`started_ms=now_ms`, `target_phases`, `target_power_w=plan.wallbox_w`).
5. Convert setpoints (`watts_to_mw` / `watts_to_ma` per `ActuatorRegisterCmdMW` fields in `shared_contracts/icd_types.py`) and write in order: **HEAT_PUMP**, **WALLBOX**, **BATTERY** via `self._bus.write_actuator_register(cmd, now_ms)`.
6. **Atomic Rollback on ANY failure**:
   - Call `self._bus.restore_actuator_snapshot(pre_snapshot, now_ms)`.
   - Restore saved `_phase_switch_*` tuple.
   - If error is `ErrorCode.BUS_BACKPRESSURE` or `ErrorCode.LATENCY_TIMEOUT`: set `_backpressure_cooldown_until_ms = TimestampMs(now_ms + BACKPRESSURE_COOLDOWN_MS)`.
   - Record error via `self.record_error(err)`.
   - Return `LayerWriteResult` with failure, `error_code=err`, `rolled_back=True`.
7. If all writes succeed: commit any newly staged phase-switch state and return success `LayerWriteResult(..., rolled_back=False)`.

## Manual Command Pipeline (`execute_manual_command`)
`execute_manual_command(target, power_w, now_ms, command_id=None, *, safe_state_active=False) -> ManualCommandResultDict`
Execute in STRICT order:
1. **SAFE_STATE / UVLO Gate** (ALWAYS precedes idempotency):
   - If `safe_state_active`: record `ErrorCode.SAFE_STATE_ACTIVE`, return `REJECTED` (`SAFE_STATE_ACTIVE`).
   - If `mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V`: record `ErrorCode.CONTROL_BUS_UVLO`, return `REJECTED` (`CONTROL_BUS_UVLO`).
2. **Idempotency Replay**:
   - If `command_id is not None` and `command_id in self._idempotency_cache`:
     - Return cached dict copied with `status = ManualCommandStatus.IDEMPOTENT_REPLAY`.
     - MUST NOT consume a rate-limit slot and MUST NOT issue HAL writes.
3. **Sliding-Window Rate Limit** (`MANUAL_RATE_LIMIT_MAX=5` per `MANUAL_RATE_LIMIT_WINDOW_MS=1000`):
   - Pop timestamps from left of `_manual_cmd_timestamps` while `(now_ms - ts) >= MANUAL_RATE_LIMIT_WINDOW_MS`.
   - If `len(_manual_cmd_timestamps) >= MANUAL_RATE_LIMIT_MAX`: record `ErrorCode.RATE_LIMIT_EXCEEDED`, return `REJECTED` (`RATE_LIMIT_EXCEEDED`).
   - Append `now_ms` to `_manual_cmd_timestamps`.
4. **Validation**:
   - Run `_validate_setpoint(target, power_w)`. On error: record and return `REJECTED`.
5. **Interlocks**:
   - Read `snapshot = self._bus.capture_actuator_snapshot()`.
   - Obtain telemetry (`self._last_telemetry`; if `None` and bus not in backpressure, attempt `read_telemetry(now_ms)`).
   - **Throttled upward block**: If `self._bus.is_bus_backpressure_active()` or (`self._backpressure_cooldown_until_ms is not None and now_ms < self._backpressure_cooldown_until_ms`):
     - If requested power increases load draw above target's current snapshot draw (in Watts), reject with `ErrorCode.BACKPRESSURE_ACTIVE` (if backpressure active) else `ErrorCode.COOLDOWN_ACTIVE`. Downward / zeroing commands are allowed.
   - **Wallbox interlocks** (`target == ActuatorTarget.WALLBOX`):
     - If `power_w > 0.0` and telemetry indicates EV not connected -> reject `ErrorCode.EV_NOT_CONNECTED`.
     - If `self._bus.is_contactor_welded()` and phase switch is needed or in progress -> reject `ErrorCode.CONTACTOR_WELDED`.
     - If `self._phase_switch_in_progress` and `not _phase_switch_ready(now_ms)` and `power_w > 0.0` -> reject `ErrorCode.PHASE_SWITCH_BLOCKED`.
   - **Battery interlocks** (`target == ActuatorTarget.BATTERY`):
     - Follow exact SoC field and charge/discharge sign convention in `shared_contracts/icd_types.py`:
     - Reject discharging when `soc_pct <= BATTERY_UVLO_SOC_PCT` (`15.0`) -> `ErrorCode.BATTERY_UVLO`.
     - Reject charging when `soc_pct >= BATTERY_MAX_SOC_PCT` (`100.0`) -> `ErrorCode.BATTERY_FULL`.
   - **Grid Cap interlock**:
     - Compute projected net grid draw replacing target's current setpoint in `snapshot` with `power_w` (incorporating base load & PV from telemetry per `MeterTelemetryW` / `ActuatorSnapshotMW` schema).
     - If projected grid draw `> MAX_GRID_DRAW_WATTS` (`11000.0`) -> reject `ErrorCode.GRID_CAP_EXCEEDED`.
6. **Execute with Safe Phase Switch & Rollback**:
   - Save `pre_snapshot = snapshot` and `_phase_switch_*` tuple.
   - If `WALLBOX` requires a new phase switch (`desired_phases != active_wallbox_phases` and `power_w > 0.0`):
     - If `self._bus.is_contactor_welded()`: record & return `REJECTED` (`CONTACTOR_WELDED`).
     - Write `MilliWatts(0)` to `WALLBOX`; on failure restore `pre_snapshot`, apply cooldown on backpressure/timeout, record error, return `REJECTED`.
     - Latch `_phase_switch_in_progress = True`, `_phase_switch_started_ms = now_ms`, `_phase_switch_target_phases = desired_phases`, `_phase_switch_target_power_w = power_w`.
     - Cache result under `command_id` (if not `None`) and return `ManualCommandResultDict` with `status = ManualCommandStatus.PHASE_SWITCH_INITIATED`.
   - If `WALLBOX` and `_phase_switch_in_progress` and `_phase_switch_ready(now_ms)`:
     - Call `self._bus.set_wallbox_phase(self._phase_switch_target_phases, now_ms)`; on failure restore `pre_snapshot` & phase-switch state, apply cooldown on backpressure/timeout, return `REJECTED`.
     - Clear `_cancel_phase_switch()`.
   - Write `ActuatorRegisterCmdMW` for `target` with converted `power_w`.
   - On write failure: `restore_actuator_snapshot(pre_snapshot, now_ms)`, restore saved `_phase_switch_*` state, apply `5000 ms` cooldown if `BUS_BACKPRESSURE`/`LATENCY_TIMEOUT`, record error, return `REJECTED`.
   - On success: cache result under `command_id` (if not `None`) and return `ManualCommandResultDict` with `status = ManualCommandStatus.APPLIED`.

## Safe State & Hardware Reset
- **`enter_safe_state(now_ms: TimestampMs) -> None`**:
  - `_cancel_phase_switch()`
  - `self._bus.deenergize_all_coils(now_ms)`
- **`try_hardware_reset(now_ms: TimestampMs) -> bool`** (match `ControllerRouterProtocol.try_hardware_reset` return type verbatim):
  - Probe bus via `self._bus.read_meter_registers(now_ms)`. If probe fails -> record probe error and return `False`.
  - Verify `mv_to_volts(self._bus.get_control_bus_voltage_mv()) >= BUS_MIN_VOLTAGE_V` (`18.0`); else record `ErrorCode.CONTROL_BUS_UVLO` and return `False`.
  - Verify `not self._bus.is_bus_backpressure_active()`; else record `ErrorCode.BUS_BACKPRESSURE` and return `False`.
  - Call `self._bus.energize_normal_backup_coil(now_ms)`; if `False` -> return `False`.
  - On success: clear `_backpressure_cooldown_until_ms = None`, `_last_error_code = None`, `_cancel_phase_switch()`, update `_last_telemetry` from probe registers, and return `True`.
