# SEHG-Core Architectural Design (`architecture.md`)

**System:** Smart-Energy & Home-Automation Gateway (`SEHG-Core`)  
**Document Phase:** Phase 2 — Architectural Decomposition

---

## 1. High-Level 3-Layer Architecture

`sehg_core` enforces strict downward dependency direction across three layers:

```text
+-----------------------------------------------------------------------+
|  APPLICATION LAYER  (Units: float W, float A, float V, float %)       |
|  - sehg_core/application/core.py   : SEHGGateway (control facade)     |
|  - sehg_core/application/rules.py  : LoadManagementEngine (priority,  |
|                                      tariff zones, PV surplus, cap)   |
+-----------------------------------+-----------------------------------+
                                    |  SystemTelemetry (W, A, V, %)
                                    |  ControlPlan (W) / ManualCommand
                                    v
+-----------------------------------------------------------------------+
|  CONTROLLER LAYER   (Sole Unit Conversion & Validation Boundary)      |
|  - sehg_core/controller/router.py  : CommandRouter (W/A <-> mW/mA,    |
|                                      validation, idempotency, rate    |
|                                      limit, phase-switch FSM,         |
|                                      transactional rollback)          |
|  - sehg_core/controller/watchdog.py: HardwareWatchdog ([20, 50] ms    |
|                                      window, latched SAFE_STATE)      |
+-----------------------------------+-----------------------------------+
                                    |  ModbusMeterRegisters (int mW/mA)
                                    |  CanBmsRegisters (int mW/mA)
                                    |  RelayHalStatus / BusWriteResult
                                    v
+-----------------------------------------------------------------------+
|  DRIVER LAYER       (Units: int mW, int mA, int mV, hardware coils)   |
|  - sehg_core/driver/bus_hal.py     : BusHAL (Modbus-RTU meter,        |
|                                      CAN-Bus BMS, 3-ch Relay HAL)     |
|  - sehg_core/driver/fault_sim.py   : PhysicsFaultSimulator (plant     |
|                                      physics, contactor weld model,   |
|                                      fault injection)                 |
+-----------------------------------------------------------------------+
```

### Dependency Rules
1. `application` imports ONLY from `application` and `controller` (never directly from `driver` registers or raw `mW`/`mA` values; only `sehg_core/__init__.py` wires the three layers together via `create_sehg_system`).
2. `controller` imports from `driver.bus_hal` (typed register structs & `BusHAL`), never manipulating `PhysicsFaultSimulator` internals directly.
3. `driver.bus_hal` wraps `PhysicsFaultSimulator`, exposing strictly register-level `int` milliwatt (`mW`), milliampere (`mA`), and millivolt (`mV`) interfaces plus coil/phase/rollback primitives.

---

## 2. Internal Data Contracts & Unit-Conversion Boundary

### 2.1 Driver Layer Register Structs (`sehg_core/driver/bus_hal.py`)
All power and current registers are strictly Python `int`:
- `ModbusMeterRegisters`:
  - `net_grid_import_mw: int`
  - `pv_generation_mw: int`
  - `base_house_load_mw: int`
  - `critical_backup_load_mw: int`
  - `ev_requested_mw: int`
  - `heat_pump_demand_mw: int`
  - `wallbox_power_mw: int`
  - `wallbox_current_ma: int`
  - `heat_pump_power_mw: int`
  - `heat_pump_current_ma: int`
  - `control_bus_voltage_mv: int`
  - `tariff_code: int` (`0=OFF_PEAK`, `1=NORMAL`, `2=PEAK`)
  - `ev_connected: bool`
  - `load_request_version: int`
- `CanBmsRegisters`:
  - `battery_power_mw: int` (signed: `+` charging, `-` discharging)
  - `battery_current_ma: int` (signed, derived at `230.0 V`)
  - `soc_milli_pct: int` (`0..100000` representing `0.000%..100.000%`)
  - `max_charge_mw: int`
  - `max_discharge_mw: int`
  - `uvlo_active: bool`
- `RelayHalStatus`:
  - `wallbox_relay_closed: bool`
  - `heat_pump_relay_closed: bool`
  - `emergency_backup_relay_closed: bool`
  - `wallbox_phases: int` (`1` or `3`)
  - `contactor_welded: bool`
  - `contact_bounce_remaining_ms: int`
  - `zero_current_elapsed_ms: int`
  - `bus_backpressure_active: bool`
  - `consecutive_crc_errors: int`
- `BusWriteResult`: `ok: bool`, `error_code: str | None`
- `BusTelemetryResult`: `ok: bool`, `error_code: str | None`, `meter: ModbusMeterRegisters | None`, `bms: CanBmsRegisters | None`, `relays: RelayHalStatus | None`
- `ActuatorHardwareSnapshot`: immutable capture of hardware actuator coils, phase count, and `mW` setpoints + zero-current anchor for exact atomic rollback.

### 2.2 Controller Unit Conversion & Bounds Validation (`sehg_core/controller/router.py`)
Authoritative conversion helpers (nominal `230.0 V` per phase):
- `watts_to_mw(watts: float) -> int`: rejects non-finite (`NaN`, `+/-inf`), returns `int(round(watts * 1000.0))`
- `mw_to_watts(mw: int) -> float`: `mw / 1000.0`
- `watts_to_ma(watts: float, phases: int = 1) -> int`: `int(round((watts / (230.0 * phases)) * 1000.0))`
- `mv_to_volts(mv: int) -> float`: `mv / 1000.0`
- `milli_pct_to_pct(milli_pct: int) -> float`: `milli_pct / 1000.0`

Bounds enforced in `CommandRouter` prior to any `BusHAL` write:
- Non-finite (`NaN`, `+inf`, `-inf`) or `bool` values -> rejected (`INVALID_VALUE`).
- `WALLBOX`: `[0.0, 11000.0]` W -> outside rejected (`OUT_OF_RANGE`).
- `HEAT_PUMP`: `[0.0, 11000.0]` W -> outside rejected (`OUT_OF_RANGE`).
- `BATTERY`: `[-max_discharge_w, +max_charge_w]` W -> outside rejected (`OUT_OF_RANGE`).

### 2.3 Controller-to-Application Structs
- `SystemTelemetry` (all `float` W / A / V / %):
  - `pv_generation_w`, `base_house_load_w`, `critical_backup_load_w`, `net_grid_import_w`
  - `ev_connected`, `ev_requested_w`, `heat_pump_demand_w`
  - `wallbox_power_w`, `wallbox_current_a`, `wallbox_phases`, `wallbox_relay_closed`
  - `heat_pump_power_w`, `heat_pump_current_a`, `heat_pump_relay_closed`
  - `emergency_backup_relay_closed`, `control_bus_voltage_v`
  - `battery_power_w`, `battery_current_a`, `battery_soc_pct`, `battery_max_charge_w`, `battery_max_discharge_w`
  - `tariff_zone`, `bus_backpressure_active`, `contact_bounce_remaining_ms`, `zero_current_elapsed_ms`, `contactor_welded`, `load_request_version`
- `ControlPlan` (produced by `LoadManagementEngine` in `W`):
  - `heat_pump_target_w: float`
  - `wallbox_target_w: float`
  - `battery_target_w: float`

---

## 3. State Machines & Protocols

### 3.1 Gateway Operating Mode & Watchdog State Machine (`watchdog.py` + `core.py`)

```text
                +-------------------------------------+
                |               NORMAL                |
                +---+-----------------------------+---+
                    |                             ^
   Bus fault /      |                             | not bus_backpressure_active
   timeout error    |                             | AND now_ms >= cooldown_until
                    v                             |
                +---+-----------------------------+---+
                |             THROTTLED               |
                | (cooldown = now_ms + 5000 ms;       |
                |  upward ramp blocked; shedding OK)  |
                +---+---------------------------------+
                    |
   Watchdog fault   |  (from NORMAL or THROTTLED:
   delta < 20 ms or |   early kick < 20ms, late kick > 50ms,
   delta > 50 ms    |   or send_heartbeat=False with > 50ms)
                    v
                +---+---------------------------------+
                |        SAFE_STATE (LATCHED)         |
                | - watchdog_tripped = True           |
                | - emergency_safe_state_deenergize() |
                | - heartbeats do NOT auto-recover    |
                | - manual commands REJECTED          |
                +---+---------------------------------+
                    |
   reset_safe_state("SEHG-HW-RESET-ACK", now_ms)
   AND control_bus_voltage_v >= 18.0
   AND not bus_backpressure_active
                    |
                    +--------------> NORMAL (watchdog baseline reset)
```

### 3.2 Atomic Wallbox 1P <-> 3P Phase-Switch State Machine (`router.py`)
Valid operating targets:
- `desired_w < 1380.0` -> `0.0 W`, relay open, keep current phase.
- `1380.0 <= desired_w <= 3680.0` -> `1P`, `desired_w`, relay closed.
- `3680.0 < desired_w < 4140.0` -> `1P`, `3680.0 W`, relay closed.
- `desired_w >= 4140.0` -> `3P`, `min(desired_w, 11000.0)`, relay closed.

Transition protocol when `target_phases != current_phases` (and `target_power_w > 0.0`):
1. **De-energize & Dead-Time Entry:** Command `wallbox_power_mw = 0`, `relay_energized = False`. Set `phase_switch_in_progress = True`, record `phase_switch_target = target_phases`.
2. **Interlock Wait:** Across successive `step()` calls, hold `0 mW` and open relay while `zero_current_elapsed_ms < 3000` OR `contact_bounce_remaining_ms > 0`.
3. **Atomic Switch & Re-energize:** Once BOTH `zero_current_elapsed_ms >= 3000` AND `contact_bounce_remaining_ms == 0` (and not blocked by `THROTTLED` upward ramp-up block when ramping up from `0`), call `bus_hal.write_wallbox_phases(target_phases, now_ms)`, clear `phase_switch_in_progress = False`, and energize `WALLBOX_RELAY` at `target_power_mw`.
4. **Cancellation:** If target drops to `0.0 W`, returns to `current_phases`, or `SAFE_STATE` trips, cancel `phase_switch_in_progress = False`.

### 3.3 Bus Fault Absorption, Backpressure & Atomic Rollback Protocol
1. **CRC Absorption:** On any bus transaction, while pending CRC errors exist:
   - Consume 1 frame, increment `consecutive_crc_errors`.
   - If `consecutive_crc_errors >= 3`: immediately set `bus_backpressure_active = True` and return `BUS_BACKPRESSURE`.
   - If `consecutive_crc_errors < 3`: retry within the driver HAL without activating backpressure.
   - `consecutive_crc_errors` resets to `0` only on a completely error-free bus communication cycle; if `bus_backpressure_active` was set and `clear_faults()` was called, the next clean bus cycle clears both `bus_backpressure_active = False` and `consecutive_crc_errors = 0`.
2. **Latency Timeout:** If injected bus latency `> 100 ms`, the bus transaction fails immediately with `DRIVER_TIMEOUT`.
3. **Transactional Rollback (`CommandRouter.apply_control_plan`):**
   - Capture `pre_hw = bus_hal.capture_actuator_snapshot()` and pre-cycle phase-switch FSM state before writing any actuator.
   - Apply Heat Pump, Wallbox, and Battery writes sequentially.
   - If ANY write returns `ok == False`:
     - Immediately invoke `bus_hal.restore_actuator_snapshot(pre_hw)` and restore phase-switch FSM state.
     - Enter `THROTTLED` mode with `backpressure_cooldown_until_ms = now_ms + 5000` and `last_error_code = result.error_code`.
4. **Protective Downward Shedding:** While `mode == "THROTTLED"` or `bus_backpressure_active`:
   - Upward power increases are clamped to current power (automated cycles) or rejected with `status="THROTTLED"` (manual commands).
   - Downward load reductions required to maintain `net_grid_import_w <= 11000.0 W` are tagged `protective_shed=True` and permitted through the driver HAL.

### 3.4 Manual Command Pipeline (`CommandRouter.dispatch_manual_command`)
Executed in strict order:
1. Check latched `SAFE_STATE` -> reject (`REJECTED_SAFE_STATE`).
2. Check `command_id` idempotency set -> if seen, reject (`DUPLICATE`) without re-executing or consuming a rate-limit slot.
3. Check sliding-window rate limiter (`now_ms - ts < 1000`, max `5` accepted commands) -> if full, reject (`RATE_LIMITED`).
4. Validate `target` (`WALLBOX | HEAT_PUMP | BATTERY`) and finite/range bounds in Controller Layer -> reject (`INVALID_TARGET` / `INVALID_VALUE` / `OUT_OF_RANGE`).
5. Enforce `THROTTLED` / backpressure upward ramp-up block -> reject (`THROTTLED`).
6. Enforce `11000.0 W` grid import cap (clamping or rejecting if zero headroom) and Wallbox 1P/3P atomic phase-switch rules.
7. Execute atomic actuator write (with rollback + `THROTTLED` transition on bus fault).
8. On success: record `now_ms` in rate-limit window, record `command_id` (if provided), store manual override tied to `load_request_version` so subsequent `step()` calls honor ongoing manual targets (such as completing a manual phase switch) until a new `set_load_requests()` call supersedes them.

---

## 4. Physical Plant & Relay Polarity Model (`fault_sim.py`)

- **Control Bus Voltage Interlock:** Whenever `control_bus_voltage_v < 18.0 V` (via `inject_fault("VOLTAGE_SAG", magnitude=...)` or `set_grid_and_pv`), all physical relay coils immediately de-energize:
  - `wallbox_relay_closed = False`, `wallbox_power_w = 0.0` (Normally-Open / Fail-Open)
  - `heat_pump_relay_closed = False`, `heat_pump_power_w = 0.0` (Normally-Open / Fail-Open)
  - `emergency_backup_relay_closed = True` (Normally-Closed / Fail-Closed)
- **Emergency Backup Bus Power:**
  - Grid-fed (`emergency_backup_relay_closed == False`): `emergency_bus_powered = True`, `critical_grid_load_w = critical_backup_load_w`.
  - Island battery backup (`emergency_backup_relay_closed == True`): `emergency_bus_powered = (battery_soc_pct >= 15.0)`, `critical_grid_load_w = 0.0`.
- **Contactor Weld Latch:** Calling phase switch while `wallbox_power_w > 0.0`, `wallbox_relay_closed == True`, `zero_current_elapsed_ms < 3000`, or `contact_bounce_remaining_ms > 0` sets `contactor_welded = True` permanently (`clear_faults()` never clears it).
- **Deterministic Seeded RNG:** `random.Random(seed)` powers `SENSOR_NOISE` bounded in `[-magnitude, +magnitude]` W, clamped to `>= 0.0` for unidirectional measurements.
