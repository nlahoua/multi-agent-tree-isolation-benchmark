# Application Layer Architecture Summary (`Arch-Application`)

## Scope & Decomposition
The Application layer is decomposed into two zero-overlap leaf worker modules that depend strictly on `shared_contracts.icd_types` (read-only shared memory ICD, SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`) and have zero direct imports of Controller or Driver implementations:

1. **`sehg_core/application/rules.py` (`Worker-App-Rules`)** — Pure, stateless load-management engine implementing `LoadRulesProtocol`:
   - `LoadManagementRules.quantize_wallbox_power(requested_w, current_phases) -> tuple[Watts, WallboxPhase]`
   - `LoadManagementRules.compute_allocation(telemetry, *, block_upward_ramps=False) -> LoadAllocationPlanW`
   - Enforces load priority (`Critical > Base > HP > EV [if ev_connected] > Battery charge`), `MAX_GRID_DRAW_WATTS` (`11000.0 W`) protection, `TariffZone` policies (`NORMAL`, `OFF_PEAK`, `PEAK`), battery SoC gates (`> 15.0%` discharge, `< 100.0%` charge), `contactor_welded` phase-change suppression, and `THROTTLED` upward-ramp blocking while allowing protective downward shedding.

2. **`sehg_core/application/core.py` (`Worker-App-Core`)** — Orchestration facade `SEHGGateway` injected with `(router: ControllerRouterProtocol, watchdog: WatchdogProtocol, rules: LoadRulesProtocol)`:
   - `step(now_ms, *, send_heartbeat=True) -> GatewayStatusDict`: deterministic control-loop pipeline (`advance_clock -> watchdog kick/check -> safe-state gate -> read_telemetry -> UVLO gate [< 18.0 V] -> compute_allocation -> apply_allocation_plan -> status`).
   - `kick_watchdog(now_ms) -> bool`: explicit heartbeat forwarding with immediate safe-state enforcement on violation.
   - `reset_safe_state(reset_token, now_ms) -> bool`: gated 3-step recovery (`HW_RESET_TOKEN` check -> `router.try_hardware_reset(ts)` -> `watchdog.reset(reset_token)`).
   - `dispatch_manual_command(target, power_w, now_ms, command_id=None) -> ManualCommandResultDict`: clock-synchronized delegation to `router.execute_manual_command(..., safe_state_active=watchdog.is_safe_state_latched)`.
   - `get_status() -> GatewayStatusDict`: assembled from `router.get_mode(_last_now_ms, safe_state_active=...)`, `watchdog.is_tripped`, and router status attributes.

## Cross-Layer Interface Verification Notes for Lead-Development
- **Battery sign convention**: `rules.py` uses `+` = charging (load) and `-` = discharging (source), with `projected_net_grid_import_w = mandatory + hp + wb + batt - pv`. Confirm Controller/Driver use the identical sign convention.
- **No direct cross-module coupling**: `core.py` depends only on `LoadRulesProtocol`, not on `rules.py` concretely, allowing independent parallel implementation of both leaf workers.
- **Package export**: During assembly, `sehg_core/application/__init__.py` may re-export `SEHGGateway` and `LoadManagementRules`.
