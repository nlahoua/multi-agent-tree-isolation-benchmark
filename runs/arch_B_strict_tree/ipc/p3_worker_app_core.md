# Worker Implementation Spec: `Worker-App-Core`
**Deliverables:**
1. `sehg_core/application/core.py`
2. `sehg_core/application/__init__.py`

**Runtime & Compliance:**
- Python 3.12+, stdlib ONLY (`from __future__ import annotations`, `typing.Any`, `typing.Protocol`, `typing.TypedDict`).
- FORBIDDEN: `time.sleep`, `time.monotonic`, `time.time`, importing `sehg_core.driver` or `sehg_core.controller`, any `mW`/`mA` conversions.
- Must pass `mypy --strict` with zero errors.
- Exclusively SI `float` (`W`, `A`, `V`, `%`, `Wh`) and `int` (`ms`, phase count `1 | 3`).

## 1. Imported Interface from `sehg_core.application.rules`
Import ONLY these exact symbols from `sehg_core.application.rules`:
- Constants: `MAX_GRID_DRAW_WATTS: float` (`11000.0`)
- Frozen dataclasses:
  - `LoadRuleInput(pv_generation_w: float, base_house_load_w: float, critical_backup_load_w: float, heat_pump_demand_w: float, ev_requested_w: float, ev_connected: bool, tariff_zone: str, battery_soc_pct: float, capacity_wh: float, max_charge_w: float, max_discharge_w: float, mode: str, current_heat_pump_w: float, current_wallbox_w: float, current_battery_w: float, dt_ms: int)`
  - `LoadRuleDecision(heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, wallbox_target_phase: int | None, battery_w: float, avail_charge_w: float, avail_discharge_w: float, mandatory_load_w: float)`
- Functions:
  - `quantize_wallbox_power(power_w: float) -> tuple[float, int | None]`
  - `recompute_battery_setpoint(*, tariff_zone: str, mandatory_load_w: float, heat_pump_w: float, wallbox_w: float, pv_generation_w: float, avail_charge_w: float, avail_discharge_w: float, mode: str, current_battery_w: float) -> float`
  - `compute_load_setpoints(inputs: LoadRuleInput) -> LoadRuleDecision`

## 2. Downstream Controller Contract (Define in `sehg_core/application/core.py`)
Define exact `TypedDict`s and structural `Protocol`:

```python
class ControllerTelemetry(TypedDict):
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
    battery_power_w: float
    battery_current_a: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float
    battery_soc_pct: float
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
    reason: str | None
    phase_switch_target: int | None
    effective_power_w: float

class ControllerStatus(TypedDict):
    mode: str
    watchdog_tripped: bool
    backpressure_cooldown_until_ms: int
    active_wallbox_phases: int
    last_error_code: str | None

class CommandRouterProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...
    def kick_watchdog(self, now_ms: int) -> bool: ...
    def check_watchdog(self, now_ms: int) -> bool: ...
    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool: ...
    def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult: ...
    def apply_setpoints(
        self,
        *,
        heat_pump_w: float,
        heat_pump_relay: bool,
        wallbox_w: float,
        wallbox_relay: bool,
        battery_w: float,
        now_ms: int,
        wallbox_phase_switch: int | None = None,
    ) -> ControllerApplyResult: ...
    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> ManualCommandResult: ...
    def record_error(self, error_code: str) -> None: ...
    def get_controller_status(self) -> ControllerStatus: ...
```

## 3. Constants in `sehg_core/application/core.py`
- `MIN_CONTROL_BUS_VOLTAGE_V: float = 18.0`
- `PHASE_SWITCH_ZERO_CURRENT_MS: int = 3000`
- `DEFAULT_STEP_DT_MS: int = 1000`

## 4. `SEHGGateway` Implementation (`sehg_core/application/core.py`)
### State (`__init__(self, router: CommandRouterProtocol) -> None`)
- `self._router: CommandRouterProtocol = router`
- `self._phase_switch_in_progress: bool = False`
- `self._pending_target_phase: int | None = None`
- `self._pending_manual_target_w: float | None = None`
- `self._pre_switch_wallbox_w: float = 0.0`
- `self._last_step_ms: int | None = None`

### `get_status(self) -> dict[str, Any]`
Fetch `status = self._router.get_controller_status()` and return EXACTLY these 6 keys:
```python
{
    "mode": status["mode"],
    "watchdog_tripped": status["watchdog_tripped"],
    "backpressure_cooldown_until_ms": status["backpressure_cooldown_until_ms"],
    "phase_switch_in_progress": self._phase_switch_in_progress,
    "active_wallbox_phases": status["active_wallbox_phases"],
    "last_error_code": status["last_error_code"],
}
```

### `kick_watchdog(self, now_ms: int) -> bool`
1. `self._router.advance_clock(now_ms)`
2. `return self._router.kick_watchdog(now_ms)`

### `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
1. `self._router.advance_clock(now_ms)`
2. `ok = self._router.reset_safe_state(reset_token, now_ms)`
3. If `ok`: reset `_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_pending_manual_target_w = None`, `_pre_switch_wallbox_w = 0.0`.
4. `return ok`

### `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> dict[str, Any]`
1. `self._router.advance_clock(now_ms)`
2. `res = self._router.dispatch_manual_command(target, power_w, now_ms, command_id=command_id)`
3. If `res["accepted"]`:
   - `ctrl_status = self._router.get_controller_status()`
   - If `res["phase_switch_target"] is not None` and `res["phase_switch_target"] != ctrl_status["active_wallbox_phases"]`:
     - `self._phase_switch_in_progress = True`
     - `self._pending_target_phase = res["phase_switch_target"]`
     - `self._pending_manual_target_w = max(0.0, res["effective_power_w"])`
   - Else if `target == "wallbox"` and `res["phase_switch_target"] is None` and `res["effective_power_w"] <= 0.0`:
     - Clear any pending manual phase switch (`_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_pending_manual_target_w = None`, `_pre_switch_wallbox_w = 0.0`).
4. Return EXACTLY these 3 keys:
   `{"accepted": res["accepted"], "status": res["status"], "reason": res["reason"]}`

### `step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]`
Helper `_step_status(self, now_ms: int) -> dict[str, Any]` returns `{**self.get_status(), "now_ms": now_ms}`.
Execute strictly in this order:
1. **Compute `dt_ms`:**
   - If `self._last_step_ms is None`: `dt_ms = DEFAULT_STEP_DT_MS`
   - Else: `dt_ms = max(0, now_ms - self._last_step_ms)`
   - Set `self._last_step_ms = now_ms`.
2. **Advance clock:** `self._router.advance_clock(now_ms)`.
3. **Watchdog:**
   - `wd_ok = self._router.kick_watchdog(now_ms) if send_heartbeat else self._router.check_watchdog(now_ms)`
   - `ctrl_status = self._router.get_controller_status()`
   - If `not wd_ok` or `ctrl_status["watchdog_tripped"]` or `ctrl_status["mode"] == "SAFE_STATE"`:
     return `self._step_status(now_ms)`.
4. **Read telemetry:**
   - `tel_res = self._router.read_telemetry(now_ms)`
   - If `not tel_res["ok"]` or `tel_res["telemetry"] is None`:
     return `self._step_status(now_ms)`.
   - `tel = tel_res["telemetry"]`
   - Refresh `ctrl_status = self._router.get_controller_status()` (telemetry read may have changed `mode` to `"THROTTLED"` or `"SAFE_STATE"`).
   - If `ctrl_status["mode"] == "SAFE_STATE"` or `ctrl_status["watchdog_tripped"]`:
     return `self._step_status(now_ms)`.
5. **Control bus voltage sag guard (`< 18.0 V`):**
   - If `tel["control_bus_voltage_v"] < MIN_CONTROL_BUS_VOLTAGE_V`:
     - If `tel["heat_pump_relay_closed"]` or `tel["wallbox_relay_closed"]` or `tel["battery_power_w"] != 0.0`:
       call `self._router.apply_setpoints(heat_pump_w=0.0, heat_pump_relay=False, wallbox_w=0.0, wallbox_relay=False, battery_w=0.0, now_ms=now_ms, wallbox_phase_switch=None)` (safe de-energize only; never energize or switch phases).
     - Call `self._router.record_error("VOLTAGE_SAG")` (after any de-energize so `"VOLTAGE_SAG"` is preserved as `last_error_code`).
     - Return `self._step_status(now_ms)`.
6. **Run load management & tariff rules:**
   - `mode = ctrl_status["mode"]`
   - `active_phases = ctrl_status["active_wallbox_phases"]`
   - `effective_current_wbx_w = max(tel["wallbox_power_w"], self._pre_switch_wallbox_w) if self._phase_switch_in_progress else tel["wallbox_power_w"]`
   - Build `LoadRuleInput` from `tel` + `mode=mode`, `current_heat_pump_w=tel["heat_pump_power_w"]`, `current_wallbox_w=effective_current_wbx_w`, `current_battery_w=tel["battery_power_w"]`, `dt_ms=dt_ms`.
   - `decision = compute_load_setpoints(rule_input)`.
7. **Safe 3-Step EV Phase-Switching State Machine:**
   Start with:
   - `final_hp_w = decision.heat_pump_w`, `final_hp_relay = decision.heat_pump_relay`
   - `final_wbx_w = decision.wallbox_w`, `final_wbx_relay = decision.wallbox_relay`
   - `final_battery_w = decision.battery_w`
   - `phase_switch_cmd: int | None = None`
   - `completing_switch = False`

   - **Branch A (`not self._phase_switch_in_progress`):**
     - If `decision.wallbox_target_phase is not None` and `decision.wallbox_target_phase != active_phases`:
       - If `mode == "THROTTLED"` and `decision.wallbox_w > tel["wallbox_power_w"]`:
         - Block upward ramp & phase switch:
           `clamped_w, clamped_phase = quantize_wallbox_power(max(0.0, tel["wallbox_power_w"]))`
           If `clamped_phase != active_phases`: `clamped_w = 0.0`
           `final_wbx_w = clamped_w`
           `final_wbx_relay = clamped_w > 0.0`
           `phase_switch_cmd = None`
           `final_battery_w = recompute_battery_setpoint(tariff_zone=tel["tariff_zone"], mandatory_load_w=decision.mandatory_load_w, heat_pump_w=final_hp_w, wallbox_w=final_wbx_w, pv_generation_w=tel["pv_generation_w"], avail_charge_w=decision.avail_charge_w, avail_discharge_w=decision.avail_discharge_w, mode=mode, current_battery_w=tel["battery_power_w"])`
       - Else (**Step 1 — Initiate**):
         - `self._phase_switch_in_progress = True`
         - `self._pending_target_phase = decision.wallbox_target_phase`
         - `self._pre_switch_wallbox_w = max(0.0, tel["wallbox_power_w"])`
         - `final_wbx_w = 0.0`, `final_wbx_relay = False`, `phase_switch_cmd = None`
         - Recompute `final_battery_w` via `recompute_battery_setpoint(..., wallbox_w=0.0, ...)`.

   - **Branch B (`self._phase_switch_in_progress`):**
     - Safety guard for Step 2 -> Step 3:
       `guard_met = (not tel["wallbox_relay_closed"]) and (not tel["contactor_welded"]) and (tel["elapsed_zero_current_ms"] >= PHASE_SWITCH_ZERO_CURRENT_MS) and (tel["contact_bounce_remaining_ms"] == 0)`
     - If `not guard_met` (**Step 2 — Hold 0.0 W / Open**):
       - `final_wbx_w = 0.0`, `final_wbx_relay = False`, `phase_switch_cmd = None`
       - Recompute `final_battery_w` via `recompute_battery_setpoint(..., wallbox_w=0.0, ...)`.
     - Else (**Step 3 — Commit Phase Switch**):
       - If `self._pending_manual_target_w is not None`:
         - Safe EV power ceiling: `max_safe_ev_w = max(0.0, MAX_GRID_DRAW_WATTS + max(0.0, tel["pv_generation_w"]) + decision.avail_discharge_w - decision.mandatory_load_w - final_hp_w)`
         - `q_w, q_phase = quantize_wallbox_power(min(self._pending_manual_target_w, max_safe_ev_w))`
         - If `q_w > 0.0` and `q_phase == self._pending_target_phase`:
           - `phase_switch_cmd = self._pending_target_phase`
           - `final_wbx_w = q_w`, `final_wbx_relay = True`, `completing_switch = True`
           - Recompute `final_battery_w` via `recompute_battery_setpoint(..., wallbox_w=final_wbx_w, ...)`.
         - Else if `self._pending_manual_target_w <= 0.0`:
           - Cancel pending switch (`_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_pending_manual_target_w = None`, `_pre_switch_wallbox_w = 0.0`); keep `decision` outputs.
         - Else:
           - Hold `0.0 W` / open (recompute `final_battery_w` against `wallbox_w=0.0`) until budget supports `_pending_target_phase`.
       - Else (automatic phase switch):
         - If `decision.wallbox_target_phase == self._pending_target_phase` and `decision.wallbox_w > 0.0`:
           - `phase_switch_cmd = self._pending_target_phase`
           - `final_wbx_w = decision.wallbox_w`, `final_wbx_relay = True`, `completing_switch = True`
         - Else if `decision.wallbox_target_phase is None` or `decision.wallbox_target_phase == active_phases` or `decision.wallbox_w <= 0.0`:
           - Target no longer needs switching: clear `_phase_switch_in_progress = False`, `_pending_target_phase = None`, `_pre_switch_wallbox_w = 0.0`; apply `decision` outputs with `phase_switch_cmd = None`.
         - Else:
           - Update `self._pending_target_phase = decision.wallbox_target_phase`, set `phase_switch_cmd = self._pending_target_phase`, `final_wbx_w = decision.wallbox_w`, `final_wbx_relay = True`, `completing_switch = True`.

8. **Apply setpoints:**
   ```python
   apply_res = self._router.apply_setpoints(
       heat_pump_w=final_hp_w,
       heat_pump_relay=final_hp_relay,
       wallbox_w=final_wbx_w,
       wallbox_relay=final_wbx_relay,
       battery_w=final_battery_w,
       now_ms=now_ms,
       wallbox_phase_switch=phase_switch_cmd,
   )
   if completing_switch and apply_res["ok"]:
       self._phase_switch_in_progress = False
       self._pending_target_phase = None
       self._pending_manual_target_w = None
       self._pre_switch_wallbox_w = 0.0
   ```
   (CRITICAL: Clear `self._phase_switch_in_progress` ONLY when `apply_res["ok"]` is `True`!)
9. **Return** `self._step_status(now_ms)`.

## 5. Package Exports (`sehg_core/application/__init__.py`)
Re-export cleanly with `__all__`:
- From `.core`: `CommandRouterProtocol`, `ControllerApplyResult`, `ControllerStatus`, `ControllerTelemetry`, `ControllerTelemetryResult`, `DEFAULT_STEP_DT_MS`, `MIN_CONTROL_BUS_VOLTAGE_V`, `ManualCommandResult`, `PHASE_SWITCH_ZERO_CURRENT_MS`, `SEHGGateway`
- From `.rules`: `BATTERY_MAX_SOC_PCT`, `BATTERY_MIN_SOC_PCT`, `LoadRuleDecision`, `LoadRuleInput`, `MAX_GRID_DRAW_WATTS`, `NOMINAL_PHASE_VOLTAGE_V`, `WBX_1P_MAX_W`, `WBX_1P_MIN_W`, `WBX_3P_MAX_W`, `WBX_3P_MIN_W`, `available_battery_charge_w`, `available_battery_discharge_w`, `compute_load_setpoints`, `quantize_wallbox_power`, `recompute_battery_setpoint`
