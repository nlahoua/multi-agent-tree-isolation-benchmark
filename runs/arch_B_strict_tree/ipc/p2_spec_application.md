# SEHG-Core Layer Specification: Application (`Arch-Application`)

**Scope:** `sehg_core/application/__init__.py`, `sehg_core/application/core.py`, `sehg_core/application/rules.py`
**Runtime & Typing:** Python 3.12+, stdlib only (no `time.sleep`/`time.monotonic`/`time.time`), `mypy --strict` zero errors.
**Unit Boundary:** Exclusively SI `float` Watts (`W`), Amperes (`A`), Volts (`V`), `%`, `Wh`, and `int` timestamps (`ms`) / phase counts (`1 | 3`). Never convert to or handle `mW`/`mA` in this layer, and never import `sehg_core.driver`.

---

## 1. Module Responsibilities
- `sehg_core/application/__init__.py`: Export `SEHGGateway`.
- `sehg_core/application/rules.py`: Pure, deterministic dynamic load management, priority allocation, tariff-window policy, wallbox 1P/3P band quantization, battery SoC bounds, and throttled upward-ramp clamping.
- `sehg_core/application/core.py`: `SEHGGateway` top-level facade implementing the fixed HIL testbench API, stepped control loop, and safe 3-step EV wallbox phase-switching state machine.

---

## 2. Downstream Controller Contract (`CommandRouterProtocol`)
Define structural `Protocol` and `TypedDict`s in `application/core.py` (no shared contract module). `SEHGGateway.__init__(self, router: CommandRouterProtocol) -> None` receives the router via dependency injection.

### 2.1 `TypedDict` Definitions
- `ControllerTelemetry`:
  `pv_generation_w: float`, `base_house_load_w: float`, `critical_backup_load_w: float`, `net_grid_import_w: float`, `wallbox_power_w: float`, `wallbox_current_a: float`, `heat_pump_power_w: float`, `heat_pump_current_a: float`, `ev_requested_w: float`, `heat_pump_demand_w: float`, `ev_connected: bool`, `tariff_zone: str`, `control_bus_voltage_v: float`, `battery_power_w: float`, `battery_current_a: float`, `max_charge_w: float`, `max_discharge_w: float`, `capacity_wh: float`, `battery_soc_pct: float`, `wallbox_phases: int`, `wallbox_relay_closed: bool`, `heat_pump_relay_closed: bool`, `emergency_backup_relay_closed: bool`, `emergency_bus_powered: bool`, `contactor_welded: bool`, `elapsed_zero_current_ms: int`, `contact_bounce_remaining_ms: int`, `consecutive_crc_errors: int`, `bus_backpressure_active: bool`, `now_ms: int`
- `ControllerTelemetryResult`:
  `ok: bool`, `error_code: str | None`, `telemetry: ControllerTelemetry | None`
- `ControllerApplyResult`:
  `ok: bool`, `error_code: str | None`, `rolled_back: bool`
- `ManualCommandResult`:
  `accepted: bool`, `status: str`, `reason: str | None`, `phase_switch_target: int | None`, `effective_power_w: float`
- `ControllerStatus`:
  `mode: str`, `watchdog_tripped: bool`, `backpressure_cooldown_until_ms: int`, `active_wallbox_phases: int`, `last_error_code: str | None`

### 2.2 `CommandRouterProtocol` Methods (exact signatures)
- `advance_clock(self, now_ms: int) -> None`
- `kick_watchdog(self, now_ms: int) -> bool`
- `check_watchdog(self, now_ms: int) -> bool`
- `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
- `read_telemetry(self, now_ms: int) -> ControllerTelemetryResult`
- `apply_setpoints(self, *, heat_pump_w: float, heat_pump_relay: bool, wallbox_w: float, wallbox_relay: bool, battery_w: float, now_ms: int, wallbox_phase_switch: int | None = None) -> ControllerApplyResult`
- `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> ManualCommandResult`
- `record_error(self, error_code: str) -> None`
- `get_controller_status(self) -> ControllerStatus`

---

## 3. Fixed External HIL API (`SEHGGateway` in `application/core.py`)
- `step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]`
- `kick_watchdog(self, now_ms: int) -> bool`
- `reset_safe_state(self, reset_token: str, now_ms: int) -> bool`
- `dispatch_manual_command(self, target: str, power_w: float, now_ms: int, command_id: str | None = None) -> dict[str, Any]`
  - Returns exact 3 keys: `{"accepted": bool, "status": str, "reason": str | None}`.
- `get_status(self) -> dict[str, Any]`
  - Returns exact 6 keys: `mode` (`"NORMAL" | "SAFE_STATE" | "THROTTLED"`), `watchdog_tripped` (`bool`), `backpressure_cooldown_until_ms` (`int`), `phase_switch_in_progress` (`bool`), `active_wallbox_phases` (`int`), `last_error_code` (`str | None`).

---

## 4. Behavioral Specifications

### 4.1 Load Management & Tariff Rules (`application/rules.py`)
Constants: `MAX_GRID_DRAW_WATTS = 11000.0`, `NOMINAL_PHASE_VOLTAGE_V = 230.0`, `BATTERY_MIN_SOC_PCT = 15.0`, `BATTERY_MAX_SOC_PCT = 100.0`, `WBX_1P_MIN_W = 1380.0`, `WBX_1P_MAX_W = 3680.0`, `WBX_3P_MIN_W = 4140.0`, `WBX_3P_MAX_W = 11000.0`.

- **Wallbox Band Quantization (`quantize_wallbox_power(power_w: float) -> tuple[float, int | None]`):**
  - `< 1380.0` -> `(0.0, None)` (OFF, keep current phase).
  - `1380.0 .. 3680.0` -> `(power_w, 1)` (1P).
  - `(3680.0, 4140.0)` deadband -> `(3680.0, 1)` (cap at 3680.0 W in 1P).
  - `>= 4140.0` -> `(min(power_w, 11000.0), 3)` (3P).
- **Available Battery Discharge:** `0.0` if `battery_soc_pct <= 15.0`, else `max_discharge_w` (and if `dt_ms > 0` and `capacity_wh > 0`, bounded by `((battery_soc_pct - 15.0) / 100.0) * capacity_wh / (dt_ms / 3_600_000.0)`).
- **Available Battery Charge:** `0.0` if `battery_soc_pct >= 100.0`, else `max_charge_w`.
- **Priority Order:** 1. Critical Backup, 2. Base House, 3. Heat Pump, 4. EV Wallbox (iff `ev_connected`), 5. Battery Charging (`+` charge, `-` discharge).
- **Tariff Windows (`tariff_zone`):**
  - `"NORMAL"`: Serve mandatory (`critical + base`), then HP, then EV (quantized) within `11000.0 + pv + avail_discharge`. Let `net = mandatory + hp + wb - pv`. If `net > 11000.0`, discharge battery `-min(avail_discharge, net - 11000.0)` solely to keep import `<= 11000.0`. Else if `net < 0.0`, charge battery from PV surplus `min(avail_charge, -net)`. Else `battery_w = 0.0`.
  - `"OFF_PEAK"`: Serve mandatory, HP, EV within `11000.0 + pv + avail_discharge`. Let `net = mandatory + hp + wb - pv`. If `net > 11000.0`, discharge `-min(avail_discharge, net - 11000.0)`. Else charge battery from PV + grid headroom `min(avail_charge, 11000.0 - net)`.
  - `"PEAK"`: Serve mandatory and HP within `11000.0 + pv + avail_discharge`. EV budget is strictly PV surplus + safe battery assist down to 15% SoC: `ev_budget = max(0.0, pv + avail_discharge - (mandatory + hp))`; quantize `min(ev_requested_w, ev_budget)` if `ev_connected` else `0.0`. Let `net = mandatory + hp + wb - pv`. If `net > 0.0`, discharge `-min(avail_discharge, net)` to shave grid import. Else if `net < 0.0`, charge `min(avail_charge, -net)` from remaining PV surplus.
- **Throttled / Backpressure Clamping (`mode == "THROTTLED"`):**
  - Block upward ramps: `hp_w = min(hp_w, current_hp_w)`, `wb_w = min(wb_w, current_wb_w)` (re-quantize downward if `< 1380.0` -> `0.0`; do not ramp up), `battery_w = min(battery_w, current_battery_w)`.
  - Protective downward shedding remains permitted so net grid import stays `<= 11000.0 W`.

### 4.2 Safe 3-Step EV Phase-Switching State Machine (`application/core.py`)
- Initial state: `phase_switch_in_progress = False`, `pending_target_phase: int | None = None`.
- When target phase (`1` or `3`) differs from `active_wallbox_phases`:
  1. **Step 1 (De-energize):** If not already in progress, block if `mode == "THROTTLED"` and desired power > current power; otherwise set `phase_switch_in_progress = True`, `pending_target_phase = target_phase`, command `wallbox_w = 0.0`, `wallbox_relay = False`, `wallbox_phase_switch = None`.
  2. **Step 2 (Zero-Current & Bounce Dwell):** Hold `phase_switch_in_progress = True`, `wallbox_w = 0.0`, `wallbox_relay = False` until ALL hold: `not telemetry["wallbox_relay_closed"]`, `telemetry["elapsed_zero_current_ms"] >= 3000`, and `telemetry["contact_bounce_remaining_ms"] == 0`. (If target becomes OFF `0.0 W` or returns to `active_wallbox_phases`, abort switch cleanly and clear `phase_switch_in_progress = False`.)
  3. **Step 3 (Toggle & Re-Energize):** Pass `wallbox_phase_switch = pending_target_phase`, `wallbox_w = target_w`, `wallbox_relay = True` to `router.apply_setpoints(...)`. Only clear `phase_switch_in_progress = False` and `pending_target_phase = None` if `apply_setpoints` returns `ok == True`.
- During Step 1/2 (while `wallbox_w` is held at `0.0`), recompute battery setpoint against actual `wallbox_w = 0.0` so grid balance remains exact.

### 4.3 `SEHGGateway` Method Flows
- `step(now_ms, *, send_heartbeat=True)`:
  1. `router.advance_clock(now_ms)`.
  2. `ok = router.kick_watchdog(now_ms)` if `send_heartbeat` else `router.check_watchdog(now_ms)`. If not `ok` (latched `SAFE_STATE`), clear `phase_switch_in_progress = False`, `pending_target_phase = None`, and return status dict.
  3. `res = router.read_telemetry(now_ms)`. If `not res["ok"]` or `res["telemetry"] is None`, return status dict (1–2 CRC errors absorbed without mutating actuators; backpressure/timeout handled by controller).
  4. If `telemetry["control_bus_voltage_v"] < 18.0`: call `router.record_error("VOLTAGE_SAG")`, clear `phase_switch_in_progress = False`, `pending_target_phase = None`, and return status dict without energizing loads.
  5. Run `rules.py`, apply 3-step phase-switch state machine, call `router.apply_setpoints(...)`, update `last_step_ms`, and return status dict (containing all 6 `get_status()` keys plus `"now_ms"`).
- `kick_watchdog(now_ms)`: `router.advance_clock(now_ms)`; `ok = router.kick_watchdog(now_ms)`; if not `ok`, clear `phase_switch_in_progress = False`, `pending_target_phase = None`; return `ok`.
- `reset_safe_state(reset_token, now_ms)`: `router.advance_clock(now_ms)`; `ok = router.reset_safe_state(reset_token, now_ms)`; if `ok`, clear `phase_switch_in_progress = False`, `pending_target_phase = None`; return `ok`.
- `dispatch_manual_command(target, power_w, now_ms, command_id=None)`:
  - `router.advance_clock(now_ms)`.
  - `res = router.dispatch_manual_command(target, power_w, now_ms, command_id=command_id)`.
  - If `res["accepted"]` and `res["phase_switch_target"] is not None`: set `phase_switch_in_progress = True`, `pending_target_phase = res["phase_switch_target"]`.
  - Return `{"accepted": res["accepted"], "status": res["status"], "reason": res["reason"]}`.
