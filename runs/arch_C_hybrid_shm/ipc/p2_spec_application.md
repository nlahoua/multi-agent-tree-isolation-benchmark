# Layer Spec: Application (`Arch-Application`)
**Target Modules:** `sehg_core/application/rules.py`, `sehg_core/application/core.py`
**Shared ICD:** Import all types, constants, enums, DTOs, and Protocols verbatim from `shared_contracts.icd_types`. Python 3.12+ stdlib only, `mypy --strict` zero errors, zero wall-clock calls.

---

## 1. `sehg_core/application/rules.py` — `LoadManagementRules`
Implements `LoadRulesProtocol`. Zero-arg constructor `def __init__(self) -> None`.

### Sign & Priority Invariants
- All loads are non-negative `Watts` (`>= 0.0`).
- Battery sign convention: `> 0.0` W = charging (consumes power), `< 0.0` W = discharging (supplies power).
- Mandatory load: `mandatory_w = telemetry.critical_backup_load_w + telemetry.base_house_load_w`.
- Strict grid cap: `net_grid_import_w = mandatory_w + heat_pump_w + wallbox_w + battery_w - pv_generation_w <= MAX_GRID_DRAW_WATTS` (`11000.0` W).
- Priority order: `Critical > Base > Heat Pump > EV (iff ev_connected) > Battery charge`.
- Battery availability:
  - `avail_discharge_w = telemetry.battery_max_discharge_w if telemetry.battery_soc_pct > BATTERY_UVLO_SOC_PCT else 0.0`
  - `avail_charge_w = telemetry.battery_max_charge_w if telemetry.battery_soc_pct < BATTERY_MAX_SOC_PCT else 0.0`

### `quantize_wallbox_power(self, requested_w: float, current_phases: WallboxPhase) -> tuple[Watts, WallboxPhase]`
- If `requested_w < WALLBOX_1P_MIN_W` (`1380.0`): return `(Watts(0.0), current_phases)` (OFF, do not trigger unnecessary phase switch).
- If `requested_w <= WALLBOX_1P_MAX_W` (`3680.0`): return `(Watts(requested_w), 1)`.
- If `requested_w < WALLBOX_3P_MIN_W` (`4140.0`): dead-band `3680..4140` caps to `(WALLBOX_1P_MAX_W, 1)` (`3680.0` W, 1P).
- Otherwise: cap to `min(requested_w, WALLBOX_3P_MAX_W)` and return `(Watts(capped), 3)`.

### `compute_allocation(self, telemetry: MeterTelemetryW, *, block_upward_ramps: bool = False) -> LoadAllocationPlanW`
1. **Tariff Allocation**:
   - `grid_pv_budget_w = MAX_GRID_DRAW_WATTS + telemetry.pv_generation_w`.
   - **`TariffZone.NORMAL`**:
     - Allocate Heat Pump: `hp_raw = min(max(0.0, telemetry.heat_pump_demand_w), MAX_GRID_DRAW_WATTS, max(0.0, grid_pv_budget_w - mandatory_w))`.
     - Allocate EV (iff `telemetry.ev_connected` and `not telemetry.contactor_welded` or staying on current phase):
       - `ev_headroom = max(0.0, grid_pv_budget_w - mandatory_w - hp_raw)`.
       - `ev_cap = min(max(0.0, telemetry.ev_requested_w), ev_headroom) if telemetry.ev_connected else 0.0`.
       - `(wb_w, wb_phases) = self.quantize_wallbox_power(ev_cap, telemetry.wallbox_phases)`.
     - If `telemetry.contactor_welded` and `wb_phases != telemetry.wallbox_phases`: cap EV to `telemetry.wallbox_phases` operating band (`<= 3680.0` on 1P; or `0.0` if welded on 3P and `< 4140.0`).
     - Battery:
       - `net_load_w = mandatory_w + hp_raw + wb_w - telemetry.pv_generation_w`.
       - If `net_load_w > MAX_GRID_DRAW_WATTS`: discharge ONLY to protect grid cap: `batt_w = -min(avail_discharge_w, net_load_w - MAX_GRID_DRAW_WATTS)`.
       - Else if `net_load_w < 0.0`: charge ONLY from PV surplus: `batt_w = min(avail_charge_w, -net_load_w)`.
       - Else: `batt_w = 0.0`.
   - **`TariffZone.OFF_PEAK`**:
     - Same Heat Pump & EV allocation within `grid_pv_budget_w`.
     - Battery:
       - `net_load_w = mandatory_w + hp_raw + wb_w - telemetry.pv_generation_w`.
       - If `net_load_w > MAX_GRID_DRAW_WATTS`: discharge `batt_w = -min(avail_discharge_w, net_load_w - MAX_GRID_DRAW_WATTS)`.
       - Else: grid-assisted battery charge within grid cap: `batt_w = min(avail_charge_w, max(0.0, MAX_GRID_DRAW_WATTS - net_load_w))`.
   - **`TariffZone.PEAK`**:
     - Heat Pump gets up to `min(max(0.0, telemetry.heat_pump_demand_w), MAX_GRID_DRAW_WATTS, max(0.0, grid_pv_budget_w + avail_discharge_w - mandatory_w))`.
     - Compute remaining PV + safe battery assist after mandatory + HP:
       - `net_before_ev = mandatory_w + hp_raw - telemetry.pv_generation_w`.
       - `batt_used_for_house = min(avail_discharge_w, max(0.0, net_before_ev))`.
       - `pv_surplus_for_ev = max(0.0, -net_before_ev)`.
       - `ev_peak_budget = pv_surplus_for_ev + (avail_discharge_w - batt_used_for_house)`.
     - EV (iff `telemetry.ev_connected`): throttle EV to `min(max(0.0, telemetry.ev_requested_w), ev_peak_budget)` via `quantize_wallbox_power` (respecting welded contactor).
     - Battery:
       - `net_load_w = mandatory_w + hp_raw + wb_w - telemetry.pv_generation_w`.
       - If `net_load_w > 0.0`: discharge to shave peak: `batt_w = -min(avail_discharge_w, net_load_w)`.
       - Else if `net_load_w < 0.0`: charge from remaining PV surplus: `batt_w = min(avail_charge_w, -net_load_w)`.
       - Else: `batt_w = 0.0`.
2. **Cooldown / Backpressure Upward-Ramp Block (`block_upward_ramps=True`)**:
   - Permit protective downward load shedding (`<= current`), block upward ramps:
     - `hp_raw = min(hp_raw, telemetry.heat_pump_power_w)`
     - If `wb_w > telemetry.wallbox_power_w`: re-quantize `min(wb_w, telemetry.wallbox_power_w)` (keeping `telemetry.wallbox_phases` if unchanged).
     - If `batt_w > max(0.0, telemetry.battery_power_w)`: clamp `batt_w = max(0.0, telemetry.battery_power_w)` (still allowing discharge `< 0.0` to protect grid cap).
3. Return `LoadAllocationPlanW(heat_pump_power_w=Watts(hp_raw), wallbox_power_w=wb_w, wallbox_target_phases=wb_phases, battery_power_w=Watts(batt_w), projected_net_grid_import_w=Watts(mandatory_w + hp_raw + wb_w + batt_w - telemetry.pv_generation_w))`.

---

## 2. `sehg_core/application/core.py` — `SEHGGateway`
Constructor:
`def __init__(self, router: ControllerRouterProtocol, watchdog: WatchdogProtocol, rules: LoadRulesProtocol) -> None`
Maintains `self._last_now_ms: TimestampMs = TimestampMs(0)`.

### Exact Public HIL Methods
1. `step(self, now_ms: int, *, send_heartbeat: bool = True) -> GatewayStatusDict`:
   - `ts = TimestampMs(now_ms)`; update `self._last_now_ms = ts`.
   - `self._router.advance_clock(ts)`.
   - Watchdog:
     - If `send_heartbeat`: `wd = self._watchdog.kick(ts)`
     - Else: `wd = self._watchdog.check_timeout(ts)`
     - If `wd.safe_state_latched`:
       - `self._router.enter_safe_state(ts)`
       - If `wd.error_code is not None`: `self._router.record_error(wd.error_code)`
       - Return `self.get_status()`.
   - Read telemetry: `tel_res = self._router.read_telemetry(ts)`.
     - If `not tel_res.ok` or `tel_res.telemetry is None`: return `self.get_status()`.
   - UVLO guard: if `tel_res.telemetry.control_bus_voltage_v < BUS_MIN_VOLTAGE_V`:
     - `self._router.record_error(ErrorCode.CONTROL_BUS_UVLO)`
     - Return `self.get_status()` (do NOT trip watchdog; coils are physically de-energized by HAL).
   - Compute & apply allocation:
     - `mode_now = self._router.get_mode(ts, safe_state_active=False)`
     - `plan = self._rules.compute_allocation(tel_res.telemetry, block_upward_ramps=(mode_now == GatewayMode.THROTTLED))`
     - `self._router.apply_allocation_plan(plan, tel_res.telemetry, ts)`
   - Return `self.get_status()`.

2. `kick_watchdog(self, now_ms: int) -> bool`:
   - `ts = TimestampMs(now_ms)`; update `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   - `wd = self._watchdog.kick(ts)`.
   - If `wd.safe_state_latched`:
     - `self._router.enter_safe_state(ts)`
     - If `wd.error_code is not None`: `self._router.record_error(wd.error_code)`
     - Return `False`.
   - Return `wd.ok`.

3. `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`:
   - `ts = TimestampMs(now_ms)`; update `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   - If `reset_token != HW_RESET_TOKEN`:
     - `self._router.record_error(ErrorCode.INVALID_RESET_TOKEN)`
     - Return `False`.
   - `hw_ok, err = self._router.try_hardware_reset(ts)`.
   - If `not hw_ok`:
     - If `err is not None`: `self._router.record_error(err)`
     - Return `False`.
   - `reset_ok = self._watchdog.reset(reset_token)`.
   - Return `reset_ok`.

4. `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> ManualCommandResultDict`:
   - `ts = TimestampMs(now_ms)`; update `self._last_now_ms = ts`; `self._router.advance_clock(ts)`.
   - Delegate directly to `self._router.execute_manual_command(target, power_w, ts, command_id, safe_state_active=self._watchdog.is_safe_state_latched)`.

5. `get_status(self) -> GatewayStatusDict`:
   - Returns exact 6-key `GatewayStatusDict`:
     - `mode`: `self._router.get_mode(self._last_now_ms, safe_state_active=self._watchdog.is_safe_state_latched)`
     - `watchdog_tripped`: `self._watchdog.is_tripped`
     - `backpressure_cooldown_until_ms`: `int(self._router.backpressure_cooldown_until_ms)`
     - `phase_switch_in_progress`: `self._router.phase_switch_in_progress`
     - `active_wallbox_phases`: `self._router.active_wallbox_phases`
     - `last_error_code`: `self._router.last_error_code`
