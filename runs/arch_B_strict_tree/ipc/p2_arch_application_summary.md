# Application Layer Architecture Summary (`Arch-Application`)
**Owner:** `Arch-Application` (Depth 2) -> **Parent:** `Lead-Development`
**Scope:** `sehg_core/application/__init__.py`, `sehg_core/application/core.py`, `sehg_core/application/rules.py`
**Constraints:** Python 3.12+, stdlib only (no wall-clock/sleep calls), `mypy --strict` clean, SI float units (`W`, `A`, `V`, `%`, `Wh`) and integer `ms`/phases (`1 | 3`), zero imports of `sehg_core.driver` or `sehg_core.controller`.

## Worker Decomposition
1. **`Worker-App-Rules`** -> `sehg_core/application/rules.py`
   - Pure, stateless load-management, wallbox quantization, battery availability, tariff allocation (`NORMAL`, `OFF_PEAK`, `PEAK`), and `THROTTLED` ramp-limiting module.
   - Zero dependency on `core.py` (no circular imports).
   - Exports constants (`MAX_GRID_DRAW_WATTS`, `NOMINAL_PHASE_VOLTAGE_V`, `BATTERY_MIN_SOC_PCT`, `BATTERY_MAX_SOC_PCT`, `WBX_1P_MIN_W`, `WBX_1P_MAX_W`, `WBX_3P_MIN_W`, `WBX_3P_MAX_W`), immutable dataclasses (`LoadRuleInput`, `LoadRuleDecision`), and pure functions (`quantize_wallbox_power`, `available_battery_discharge_w`, `available_battery_charge_w`, `recompute_battery_setpoint`, `compute_load_setpoints`).
2. **`Worker-App-Core`** -> `sehg_core/application/core.py` and `sehg_core/application/__init__.py`
   - Defines structural `CommandRouterProtocol` and all 5 Controller `TypedDict`s (`ControllerTelemetry`, `ControllerTelemetryResult`, `ControllerApplyResult`, `ManualCommandResult`, `ControllerStatus`).
   - Implements `SEHGGateway` external HIL API (`step`, `kick_watchdog`, `reset_safe_state`, `dispatch_manual_command`, `get_status`).
   - Orchestrates clock advance, watchdog heartbeat/check, telemetry read, `< 18.0 V` control-bus voltage-sag abort (`VOLTAGE_SAG`), rules evaluation, Safe 3-Step EV Phase-Switching State Machine (with Step 1/2 battery recomputation against `wallbox_w=0.0` and manual-command phase-switch tracking), and `apply_setpoints`.
   - Re-exports public Application API in `sehg_core/application/__init__.py`.

## Key Cross-Module Contracts & Invariants
- **Dependency DAG:** `core.py` -> `rules.py` (one-way); `core.py` -> `CommandRouterProtocol` (structural only).
- **Battery Sign Convention (flagged for Lead verification):** `battery_w > 0.0` = charging (load); `battery_w < 0.0` = discharging (source). Net grid import = `critical + base + heat_pump + wallbox + battery_w - pv`.
- **Grid Limit Invariant:** All tariff paths enforce `net_grid_import_w <= 11000.0 W` (shedding priority: Battery Charge -> EV Wallbox -> Heat Pump, protecting Critical + Base).
- **Phase-Switch Safety:** Initiates on `target_phase != active_wallbox_phases` (blocked on upward ramp during `THROTTLED`), holds `0.0 W` / relay open until `not wallbox_relay_closed and not contactor_welded and elapsed_zero_current_ms >= 3000 and contact_bounce_remaining_ms == 0`, commits `wallbox_phase_switch`, and clears `phase_switch_in_progress` only when `apply_setpoints()["ok"] == True`.
- **External API Shapes:** `get_status()` returns exact 6 keys; `step()` returns those 6 keys + `now_ms`; `dispatch_manual_command()` returns exact 3 keys (`accepted`, `status`, `reason`).
