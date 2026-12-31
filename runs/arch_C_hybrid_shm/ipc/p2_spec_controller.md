# Layer Spec: Controller (`Arch-Controller`)
**Target Modules:** `sehg_core/controller/watchdog.py`, `sehg_core/controller/router.py`
**Shared ICD:** Import all types, constants, enums, DTOs, and Protocols verbatim from `shared_contracts.icd_types`. Python 3.12+ stdlib only, `mypy --strict` zero errors, zero wall-clock calls.

---

## 1. `sehg_core/controller/watchdog.py` — `WindowedWatchdog`
Implements `WatchdogProtocol`. Zero-arg constructor `def __init__(self) -> None`.

### State & Window Invariants
- `_last_heartbeat_ms: TimestampMs | None = None`
- `_tripped: bool = False`
- `_safe_state_latched: bool = False`
- Window: inclusive `[WATCHDOG_MIN_MS, WATCHDOG_MAX_MS]` = `[20, 50]` ms.
- **`kick(self, now_ms: TimestampMs) -> WatchdogTickResult`**:
  - If `self._safe_state_latched`: return `WatchdogTickResult(ok=False, tripped=True, safe_state_latched=True, error_code=ErrorCode.SAFE_STATE_ACTIVE, dt_ms=None)` (NO auto-recovery on valid heartbeats).
  - If `self._last_heartbeat_ms is None` (first call after init or reset): anchor `self._last_heartbeat_ms = now_ms` and return `WatchdogTickResult(ok=True, tripped=False, safe_state_latched=False, error_code=None, dt_ms=DurationMs(0))`.
  - Compute `dt = DurationMs(now_ms - self._last_heartbeat_ms)`.
  - If `WATCHDOG_MIN_MS <= dt <= WATCHDOG_MAX_MS`: update `self._last_heartbeat_ms = now_ms` and return `WatchdogTickResult(ok=True, tripped=False, safe_state_latched=False, error_code=None, dt_ms=dt)`.
  - Else: latch `self._tripped = True`, `self._safe_state_latched = True`, `err = ErrorCode.WATCHDOG_TOO_FAST if dt < WATCHDOG_MIN_MS else ErrorCode.WATCHDOG_TIMEOUT`, return `WatchdogTickResult(ok=False, tripped=True, safe_state_latched=True, error_code=err, dt_ms=dt)`.
- **`check_timeout(self, now_ms: TimestampMs) -> WatchdogTickResult`**:
  - If `self._safe_state_latched`: return latched failure (`ErrorCode.SAFE_STATE_ACTIVE`).
  - If `self._last_heartbeat_ms is None`: anchor `self._last_heartbeat_ms = now_ms` and return OK (`dt_ms=DurationMs(0)`).
  - Compute `dt = DurationMs(now_ms - self._last_heartbeat_ms)` (do NOT update `_last_heartbeat_ms`).
  - If `dt > WATCHDOG_MAX_MS` or `dt < 0`: latch `self._tripped = True`, `self._safe_state_latched = True`, return failure with `ErrorCode.WATCHDOG_TIMEOUT`.
  - Else: return OK (`dt_ms=dt`).
- **`trip_safe_state(self, reason: ErrorCode) -> WatchdogTickResult`**: latches `_tripped = True`, `_safe_state_latched = True`, returns failure with `reason`.
- **`reset(self, reset_token: str) -> bool`**:
  - Only if `reset_token == HW_RESET_TOKEN`: clears `_tripped = False`, `_safe_state_latched = False`, sets `_last_heartbeat_ms = None` (so next `step()` / `kick()` anchors cleanly), returns `True`. Otherwise returns `False`.

---

## 2. `sehg_core/controller/router.py` — `ControllerRouter`
Implements `ControllerRouterProtocol`. Constructor: `def __init__(self, bus_hal: BusHALProtocol) -> None`.

### Core Responsibilities
1. **Sole Unit Converter (`W`/`A`/`V` <-> `int mW`/`int mA`/`int mV`)**:
   - Converts `MeterRegistersMW -> MeterTelemetryW` using `mw_to_watts`, `ma_to_amps`, `mv_to_volts`.
   - Converts validated `Watts -> ActuatorRegisterCmdMW` using `watts_to_mw` and `watts_to_ma` at `NOMINAL_PHASE_VOLTAGE_V` (`230.0` V/phase).
2. **Sole Bounds & Finite Validator**:
   - Rejects `math.isnan(power_w)` or `math.isinf(power_w)` (`ErrorCode.INVALID_VALUE_NON_FINITE`).
   - Rejects unknown target (`ErrorCode.INVALID_TARGET`).
   - `WALLBOX` / `HEAT_PUMP`: rejects `< 0.0` (`ErrorCode.OUT_OF_BOUNDS_NEGATIVE`) and `> MAX_GRID_DRAW_WATTS` (`ErrorCode.OUT_OF_BOUNDS_MAX`).
   - `BATTERY`: rejects `< -max_discharge_w` or `> max_charge_w` (`ErrorCode.OUT_OF_BOUNDS_BATTERY`).
3. **CRC Retry, Backpressure & Cooldown**:
   - `read_telemetry(now_ms)`: calls `bus_hal.read_meter_registers(now_ms)`. If a frame fails with `ErrorCode.CRC_ERROR` and `not res.backpressure_active`, retries up to `CRC_BACKPRESSURE_THRESHOLD` total attempts so 1-2 consecutive CRC errors are absorbed while `>= 3` engages `bus_backpressure_active=True`.
   - On `BUS_BACKPRESSURE` or `LATENCY_TIMEOUT`: sets `_backpressure_cooldown_until_ms = TimestampMs(now_ms + BACKPRESSURE_COOLDOWN_MS)`, sets `_last_error_code = res.error_code`.
   - `get_mode(now_ms, safe_state_active=...)`:
     - Returns `GatewayMode.SAFE_STATE` if `safe_state_active` or `bus_hal.get_control_bus_voltage_mv() < volts_to_mv(BUS_MIN_VOLTAGE_V)`.
     - Returns `GatewayMode.THROTTLED` if `bus_hal.is_bus_backpressure_active()` or (`_backpressure_cooldown_until_ms > 0` and `now_ms < _backpressure_cooldown_until_ms`).
     - Otherwise clears `_backpressure_cooldown_until_ms = TimestampMs(0)` and returns `GatewayMode.NORMAL`.
4. **Wallbox 1P/3P Safe Switching State Machine**:
   - Tracks `_phase_switch_in_progress: bool`, `_pending_target_phase: WallboxPhase | None`, `_phase_switch_started_ms: TimestampMs | None`.
   - Desired phase from power: `< 1380.0` -> `0.0 W` (keep current phase); `1380..3680` -> `1P`; `3680..4140` -> `3680.0 W` (`1P`); `4140..11000` -> `3P`.
   - When desired power `> 0` requires `target_phase != active_phases`:
     - If `bus_hal.is_contactor_welded()`: block switch, record `ErrorCode.CONTACTOR_WELDED`, keep safe power on current phase (or `0.0 W`).
     - Step 1 (initiate): command wallbox `0 mW` / `relay_closed=False`, set `_phase_switch_in_progress = True`, `_pending_target_phase = target_phase`, `_phase_switch_started_ms = now_ms`.
     - Step 2 (dead-time hold): while `bus_hal.get_elapsed_zero_current_ms(now_ms) < PHASE_SWITCH_DEAD_TIME_MS` OR `(now_ms - _phase_switch_started_ms) < PHASE_SWITCH_DEAD_TIME_MS` OR `bus_hal.is_contact_bounce_active()`, keep wallbox `0 mW` / `relay_closed=False` and `_phase_switch_in_progress = True`.
     - Step 3 (toggle & re-energize): once dead-time `>= 3000` ms AND `not contact_bounce_active`, call `bus_hal.set_wallbox_phase(target_phase, now_ms)`; if OK, clear `_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_phase_switch_started_ms = None`, and write target wallbox power!
   - If target wallbox power drops to `0.0 W` (or back to `active_phases`) during Step 2, cancel `_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_phase_switch_started_ms = None`.
5. **Atomic Multi-Actuator Batch (`apply_allocation_plan`)**:
   - Enforces cooldown/backpressure upward-ramp block while permitting downward load shedding.
   - Captures `pre_snapshot = bus_hal.capture_actuator_snapshot()`.
   - Writes `[HEAT_PUMP, WALLBOX, BATTERY]` register commands (with CRC retry on non-backpressured `CRC_ERROR`).
   - If ANY write or phase-switch fails (`not res.ok`):
     - Calls `bus_hal.restore_actuator_snapshot(pre_snapshot, now_ms)` immediately (atomic rollback).
     - If `res.error_code in (ErrorCode.BUS_BACKPRESSURE, ErrorCode.LATENCY_TIMEOUT)`: sets `_backpressure_cooldown_until_ms = TimestampMs(now_ms + BACKPRESSURE_COOLDOWN_MS)`.
     - Records `_last_error_code = res.error_code`.
     - Returns `LayerWriteResult(ok=False, error_code=res.error_code, latency_ms=res.latency_ms, rolled_back=True, backpressure_active=bus_hal.is_bus_backpressure_active(), phase_switch_in_progress=self._phase_switch_in_progress, active_wallbox_phases=bus_hal.get_active_wallbox_phases())`.
6. **Manual Command Pipeline (`execute_manual_command`)**:
   - Exact order:
     1. **`SAFE_STATE` / UVLO**: if `safe_state_active` or `control_bus_voltage_mv < 18000`: return `{"accepted": False, "status": ManualCommandStatus.REJECTED, "reason": ErrorCode.SAFE_STATE_ACTIVE if safe_state_active else ErrorCode.CONTROL_BUS_UVLO}`.
     2. **Idempotency**: if `command_id is not None` and `command_id in self._idempotency_cache`: return `{"accepted": cached["accepted"], "status": ManualCommandStatus.IDEMPOTENT_REPLAY, "reason": cached["reason"]}` (do NOT consume rate-limit token or re-actuate).
     3. **Rate Limit**: prune `self._manual_cmd_timestamps` where `now_ms - ts >= MANUAL_RATE_LIMIT_WINDOW_MS` (`1000`); if `len >= MANUAL_RATE_LIMIT_MAX` (`5`), return `REJECTED` with `ErrorCode.RATE_LIMIT_EXCEEDED`. Otherwise append `now_ms`.
     4. **Validation**: validate `target` in `ActuatorTarget`, finite `power_w`, and target bounds (using live telemetry for battery `[-max_discharge_w, +max_charge_w]`).
     5. **Interlocks**:
        - Throttled (`bus_backpressure_active` or `now_ms < cooldown_until_ms`): reject upward ramps (`power_w > current` for WB/HP, or `power_w > max(0.0, current_batt)` for BATTERY) with `ErrorCode.BACKPRESSURE_ACTIVE` / `ErrorCode.COOLDOWN_ACTIVE`; permit downward shedding.
        - `WALLBOX` with `power_w > 0`: require `ev_connected` (`ErrorCode.EV_NOT_CONNECTED`); respect welded contactor (`ErrorCode.CONTACTOR_WELDED`).
        - `BATTERY`: reject discharge if `soc_pct <= 15.0` (`ErrorCode.BATTERY_UVLO`); reject charge if `soc_pct >= 100.0` (`ErrorCode.BATTERY_FULL`).
        - Grid Cap: reject if projected `net_grid_import_w > MAX_GRID_DRAW_WATTS` (`11000.0`) AND command increases net grid import (`ErrorCode.GRID_CAP_EXCEEDED`).
     6. **Execute & Cache**: write via HAL (or initiate safe 3-step phase switch for Wallbox -> `ManualCommandStatus.PHASE_SWITCH_INITIATED`). Roll back on bus failure (`LATENCY_TIMEOUT`/`BUS_BACKPRESSURE`). Cache accepted result under `command_id` (when provided).
7. **Safe State & Hardware Reset**:
   - `enter_safe_state(now_ms)`: cancels pending phase switch (`_phase_switch_in_progress = False`, `_pending_target_phase = None`), calls `bus_hal.deenergize_all_coils(now_ms)`.
   - `try_hardware_reset(now_ms)`: probes bus via `read_meter_registers(now_ms)` (so clean comm after `clear_faults()` clears backpressure), verifies `control_bus_voltage_mv >= volts_to_mv(BUS_MIN_VOLTAGE_V)` and `not bus_hal.is_bus_backpressure_active()`, calls `bus_hal.energize_normal_backup_coil(now_ms)`, resets cooldown/phase-switch/`_last_error_code = None`, returns `(True, None)` (or `(False, err)`).
