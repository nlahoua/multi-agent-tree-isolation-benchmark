# Controller Layer Architecture Summary (`Arch-Controller`)

## Scope & Decomposition
Controller layer sits strictly between Application (`Watts`/`Amps`/`Volts` floats) and Driver (`BusHALProtocol`, integer `MilliWatts`/`MilliAmps`/`MilliVolts`). All shared constants, enums, unit helpers, DTOs, and Protocols are imported verbatim from read-only `shared_contracts.icd_types` (SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).

### Leaf Worker Assignments
1. **`Worker-Ctrl-Watchdog` -> `sehg_core/controller/watchdog.py`**
   - Implements `WindowedWatchdog` conforming to `WatchdogProtocol`.
   - Deterministic latched windowed supervision `[WATCHDOG_MIN_MS=20, WATCHDOG_MAX_MS=50]` ms (inclusive).
   - First `kick`/`check_timeout` anchors `_last_heartbeat_ms = now_ms`.
   - Trips & latches on `delta < 20` (`WATCHDOG_TOO_FAST` on `kick`) or `delta > 50` (`WATCHDOG_TIMEOUT` on `kick`/`check_timeout`), or explicit `trip_safe_state(reason)`.
   - Valid heartbeats never auto-recover; recovery requires `reset(HW_RESET_TOKEN)` which resets `_last_heartbeat_ms = None`.

2. **`Worker-Ctrl-Router` -> `sehg_core/controller/router.py`**
   - Implements `ControllerRouter(bus_hal: BusHALProtocol)` conforming to `ControllerRouterProtocol`.
   - Sole unit-conversion boundary (`watts_to_mw`, `mw_to_watts`, `amps_to_ma`, `ma_to_amps`, `volts_to_mv`, `mv_to_volts`) and input validator (`INVALID_TARGET`, `INVALID_VALUE_NON_FINITE`, `OUT_OF_BOUNDS_*`).
   - Mode arbiter (`SAFE_STATE` > `THROTTLED` > `NORMAL`) factoring `safe_state_active`, `BUS_MIN_VOLTAGE_V=18.0`, bus backpressure, and `BACKPRESSURE_COOLDOWN_MS=5000`.
   - Telemetry reader with up to `CRC_BACKPRESSURE_THRESHOLD=3` retries on non-backpressured `CRC_ERROR`; immediate `5000 ms` cooldown on `BUS_BACKPRESSURE` / `LATENCY_TIMEOUT`.
   - Atomic `apply_allocation_plan` with pre-write HAL snapshot + full rollback (`rolled_back=True`) and phase-switch state revert on any fault.
   - 6-step `execute_manual_command` pipeline: (1) SAFE_STATE/UVLO gate, (2) `command_id` idempotency replay without rate-limit consumption, (3) sliding-window rate limit (`5` per `1000 ms`), (4) validation, (5) safety/mode/grid-cap interlocks, (6) execution with safe 1P/3P phase switch and rollback.
   - Safe Wallbox 1P/3P switching state machine enforcing `0 mW` de-energize, `PHASE_SWITCH_DEAD_TIME_MS=3000` (both elapsed zero-current and wall-clock), `not contact_bounce_active`, and `not contactor_welded` before `set_wallbox_phase` and re-energize.
   - `enter_safe_state` cancels phase switch & de-energizes all coils; `try_hardware_reset` probes bus, verifies `V >= 18.0` and no backpressure, energizes backup coil, and clears cooldown/error/phase-switch state.

## Cross-Module Interface Boundaries
- `WindowedWatchdog` and `ControllerRouter` have zero cross-imports; Application coordinates `safe_state_active` flag into `ControllerRouter.get_mode` and `ControllerRouter.execute_manual_command` per `ControllerRouterProtocol`.
- No concrete Driver or Application modules are imported anywhere in `sehg_core/controller/`.
