# SEHG-Core Requirements Specification

**System:** Smart-Energy & Home-Automation Gateway (`SEHG-Core`)  
**Target Runtime:** Python 3.12+ (standard library only, `mypy --strict` compliant)  
**Document Phase:** Phase 1 — Requirements Engineering

---

## 1. System Scope & Package Boundary

`sehg_core` is a deterministic, hardware-in-the-loop (HIL) testable residential energy management gateway coordinating:
- Photovoltaic (PV) generation
- Base household load
- Critical / Emergency Backup Bus
- Heat Pump load
- EV Wallbox (1-phase / 3-phase switchable)
- Stationary Battery Storage System (BMS)

### 1.1 Required Package Structure
- `sehg_core/__init__.py` — factory `create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]`
- `sehg_core/application/core.py` — `SEHGGateway` facade and control loop
- `sehg_core/application/rules.py` — dynamic load management, priority scheduling, tariff rules, PV surplus routing
- `sehg_core/controller/router.py` — unit conversion/validation boundary, command routing, idempotency, sliding-window rate limiting, phase-switch state machine, transactional rollback
- `sehg_core/controller/watchdog.py` — windowed hardware watchdog and latched `SAFE_STATE` machine
- `sehg_core/driver/bus_hal.py` — clocked Modbus-RTU meter, CAN-Bus BMS, 3-channel relay & phase-selector HAL
- `sehg_core/driver/fault_sim.py` — `PhysicsFaultSimulator` deterministic physical plant and fault injector

---

## 2. Functional Requirements

### FR-01: Grid Import Hard Cap
- Net grid import `net_grid_import_w` MUST NOT exceed `max_grid_draw_watts = 11000.0 W` at any time under controllable load management.
- Physical net grid import formula:
  `net_grid_import_w = base_house_load_w + critical_grid_load_w + wallbox_power_w + heat_pump_power_w + battery_power_w - pv_generation_w`
  where `critical_grid_load_w = 0.0` when `emergency_backup_relay_closed == True` (islanded on battery backup) and `critical_backup_load_w` when grid-fed. Negative values represent grid export.

### FR-02: Strict Load Priority Hierarchy
When available supply (`PV + battery_discharge + 11000.0 W grid cap`) is constrained, power MUST be allocated in strict descending priority order:
1. Critical / Emergency Backup Bus (`critical_backup_load_w`)
2. Base House Load (`base_house_load_w`)
3. Heat Pump (`heat_pump_demand_w`)
4. EV Wallbox (`ev_requested_w`, only when `ev_connected == True`)
5. Stationary Battery Charging (PV surplus / opportunistic storage)

### FR-03: Deterministic Tariff-Zone Control Rules
- **`"NORMAL"`:** Serve Critical, Base, Heat Pump, and EV within the `11000.0 W` grid cap. Charge battery primarily from PV surplus (`pv_generation_w > total_loads_w`). Discharge battery only to prevent exceeding `11000.0 W` grid import, respecting the `15.0%` SoC reserve floor.
- **`"OFF_PEAK"`:** Serve requested EV and Heat Pump loads up to `11000.0 W` grid cap and permit grid-assisted battery charging up to `max_charge_w` within remaining grid headroom (`11000.0 W` cap).
- **`"PEAK"`:** Serve Critical, Base, and Heat Pump loads; throttle discretionary EV charging to available PV surplus plus safe battery discharge assist (down to `15.0%` SoC floor) to keep net grid import minimal; discharge battery (down to `15.0%` SoC floor) to shave peak grid import.

### FR-04: EV Disconnection Enforcement
- During automated control cycles, when `ev_connected == False`, Wallbox target power MUST be `0.0 W` and `WALLBOX_RELAY` MUST be open (`wallbox_relay_closed == False`).

### FR-05: EV Wallbox 1-Phase / 3-Phase Operating Ranges
Nominal voltage is `230.0 V` per phase:
- **1-phase (`wallbox_phases == 1`):** Active charging range `1380.0 W` (`6 A`) to `3680.0 W` (`16 A`).
- **3-phase (`wallbox_phases == 3`):** Active charging range `4140.0 W` (`3 x 6 A`) to `11000.0 W` (`~3 x 16 A`).
- Target power `< 1380.0 W` disables charging (`0.0 W`, relay open).
- Target power in `(3680.0 W, 4140.0 W)` is capped at `3680.0 W` in 1-phase mode.
- Wallbox initializes in 1-phase mode (`wallbox_phases = 1`, `wallbox_power_w = 0.0`, `wallbox_relay_closed = False`).

### FR-06: Manual Command Dispatch
`SEHGGateway.dispatch_manual_command(target, power_w, now_ms, command_id=None)` supports targets `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"` and returns `{"accepted": bool, "status": str, "reason": str | None}`:
- Rejects all commands while latched in `SAFE_STATE`.
- Validates finite numeric inputs (`NaN`, `+inf`, `-inf` rejected), non-negative values for unidirectional loads (`WALLBOX`, `HEAT_PUMP`), and physical actuator bounds (`WALLBOX <= 11000.0 W`, `HEAT_PUMP <= 11000.0 W`, `BATTERY in [-max_discharge_w, +max_charge_w]`).
- Enforces `command_id` idempotency deduplication: previously seen `command_id` is not re-executed and returns `accepted=False`, `status="DUPLICATE"`.
- Enforces a sliding-window rate limit of at most **5 accepted commands per `1000 ms` sliding window**; the 6th command within `1000 ms` returns `accepted=False`, `status="RATE_LIMITED"`.
- Wallbox manual commands still enforce the `11000.0 W` grid import cap, 1P/3P atomic phase-switch dead-time rules, and `THROTTLED` upward ramp-up blocks.

---

## 3. Safety & Hardware Protection Requirements

### SR-01: Windowed Hardware Watchdog
- On initialization and immediately after a successful `reset_safe_state`, the first heartbeat anchors `last_heartbeat_ms = now_ms` without tripping.
- Every subsequent heartbeat interval `delta_ms = now_ms - last_heartbeat_ms` MUST satisfy `20 <= delta_ms <= 50` (closed interval `[20, 50]` ms):
  - `delta_ms < 20`: early-kick fault -> immediately trip `SAFE_STATE`.
  - `delta_ms > 50`: timeout fault -> immediately trip `SAFE_STATE`.
- Calling `step(now_ms, send_heartbeat=False)` checks timeout without updating `last_heartbeat_ms`; if `now_ms - last_heartbeat_ms > 50`, immediately trip `SAFE_STATE`.

### SR-02: Latched Safe-State & Manual Hardware Reset
- Once tripped, `SAFE_STATE` is permanently latched (`mode == "SAFE_STATE"`, `watchdog_tripped == True`).
- All relay coils are immediately de-energized via an emergency driver path bypassing bus backpressure (`WALLBOX` and `HEAT_PUMP` drop to `0.0 W` and open; `EMERGENCY_BACKUP_RELAY` closes onto island battery reserve).
- Valid heartbeats (`20..50 ms`) MUST NOT auto-recover from `SAFE_STATE`.
- Recovery succeeds via `reset_safe_state(reset_token, now_ms)` **if and only if**:
  1. `reset_token == "SEHG-HW-RESET-ACK"`
  2. `control_bus_voltage_v >= 18.0`
  3. `not bus_backpressure_active`
- On successful reset: clears latch, resets watchdog baseline, restores `EMERGENCY_BACKUP_RELAY` coil energization for normal grid mode, and returns `mode == "NORMAL"`.

### SR-03: Asymmetric Relay Coil Polarity & Brownout Physics
- All relay coils require `control_bus_voltage_v >= 18.0 V` to stay energized; below `18.0 V`, all coils physically de-energize immediately regardless of software commands.
- `WALLBOX_RELAY` (Normally-Open / Fail-Open): closed iff coil energized and `V >= 18.0 V`; open (`0.0 W`) when de-energized.
- `HEAT_PUMP_RELAY` (Normally-Open / Fail-Open): closed iff coil energized and `V >= 18.0 V`; open (`0.0 W`) when de-energized.
- `EMERGENCY_BACKUP_RELAY` (Normally-Closed / Fail-Closed): open during normal grid operation (`coil energized` and `V >= 18.0 V`, `emergency_bus_powered == True`); physically closes (`emergency_backup_relay_closed == True`) when de-energized (`SAFE_STATE` or `V < 18.0 V`), routing island battery power to the critical bus.
- **BMS UVLO:** When `emergency_backup_relay_closed == True`, `emergency_bus_powered == True` iff `battery_soc_pct >= 15.0`; below `15.0%`, `emergency_bus_powered == False`.

### SR-04: Atomic Phase-Switch & Contact-Bounce Interlock
- Switching `wallbox_phases` between `1` and `3` while `wallbox_power_w > 0.0`, while `wallbox_relay_closed == True`, before `3000 ms` of continuous zero-current dead-time has elapsed, or while `CONTACT_BOUNCE` settling has not expired permanently welds the contactor (`contactor_welded = True`, never cleared by `clear_faults()`).
- Safe transition sequence:
  1. Command `wallbox_power_w = 0.0` and open `WALLBOX_RELAY`.
  2. Set `phase_switch_in_progress = True` and hold `0.0 W` / relay open across steps until BOTH `elapsed_zero_current_ms >= 3000` AND `contact_bounce_remaining_ms == 0`.
  3. Toggle `wallbox_phases` to target phase, set `phase_switch_in_progress = False`, and energize `WALLBOX_RELAY` at the new power.
- Initial 3-phase requests from initial 1-phase state MUST also respect the `3000 ms` zero-current dead-time so the contactor never welds.

---

## 4. Fault Handling & Transactional Integrity Requirements

### FH-01: Bus CRC Error Absorption & Backpressure
- `1` or `2` consecutive CRC errors are absorbed by the Driver Layer (`consecutive_crc_errors` reaches `1` or `2`) without activating backpressure (`bus_backpressure_active == False`).
- `3` or more consecutive CRC errors immediately activate `bus_backpressure_active = True` and cause non-emergency driver writes to fail with a backpressure error code.

### FH-02: Latency Spike Timeout
- Injected bus latency `duration_ms > 100` ms causes a `DRIVER_TIMEOUT` error on the bus transaction. Values `<= 100` ms succeed normally.

### FH-03: Atomic Transactional Rollback & Throttle Cooldown
- If any write in a multi-actuator cycle fails due to `BUS_BACKPRESSURE` or `DRIVER_TIMEOUT`, the Controller Layer MUST atomically roll back all actuators and relay states modified earlier in that cycle to their exact pre-cycle state.
- The gateway transitions to `mode = "THROTTLED"`, records `last_error_code`, and sets `backpressure_cooldown_until_ms = now_ms + 5000`.
- While `now_ms < backpressure_cooldown_until_ms` or `bus_backpressure_active == True`, upward power ramp-ups (including manual upward commands) are blocked, while protective downward load shedding to maintain `net_grid_import_w <= 11000.0 W` remains permitted.
- After `clear_faults()`, the next clean bus communication clears `bus_backpressure_active = False` and `consecutive_crc_errors = 0`. Once `not bus_backpressure_active` and `now_ms >= backpressure_cooldown_until_ms` (and not `SAFE_STATE`), `mode` returns to `"NORMAL"` with `backpressure_cooldown_until_ms = 0`.

### FH-04: Sensor Noise Handling
- `SENSOR_NOISE` adds bounded deterministic pseudo-random measurement noise (`[-magnitude, +magnitude]` W) using the simulator's seeded RNG.
- Readings MUST remain finite, non-negative for unidirectional powers, and cleanly convertible to integer milliwatts (`mW`).

---

## 5. Interface, Unit-Boundary & Non-Functional Requirements

### IR-01: Strict Layer Unit Boundary
- **Application Layer:** Operates exclusively in `float` Watts (`W`) and Amperes (`A`) at `230.0 V` nominal per phase.
- **Driver Layer:** Modbus-RTU meter and CAN-Bus BMS registers exchange power strictly as `int` milliwatts (`mW`) and current as `int` milliamperes (`mA`).
- **Controller Layer:** Sole authoritative unit-conversion and bounds-validation boundary between `W`/`A` and `mW`/`mA`.

### IR-02: Fixed External HIL API
- `create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]`
- `PhysicsFaultSimulator`: `set_grid_and_pv`, `set_battery_state`, `set_load_requests`, `inject_fault`, `clear_faults`, `get_physical_snapshot` (all 17 required keys and exact types).
- `SEHGGateway`: `step`, `kick_watchdog`, `reset_safe_state`, `dispatch_manual_command`, `get_status` (all 6 required keys and exact types).

### NFR-01: Determinism & Zero External Dependencies
- Standard library only (Python 3.12+).
- Zero wall-clock calls (`time.sleep`, `time.monotonic`, `time.time`); all timing derives strictly from `now_ms: int`.
- Seeded `random.Random(seed)` guarantees reproducible trajectories.
- Full static type annotations passing `mypy --strict` with zero errors.
