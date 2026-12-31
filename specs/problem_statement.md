# SEHG-Core Engineering Specification (`problem_statement.md`)

**System Name:** Smart-Energy & Home-Automation Gateway (`SEHG-Core`)  
**Language & Quality Bar:** Python 3.12+, **standard library only** at runtime, strict static typing passing `mypy --strict` with zero errors.

---

## 1. Purpose & 3-Layer Package Layout

Build a deterministic, testable, 3-layer **Smart-Energy & Home-Automation Gateway (`sehg_core`)** managing residential PV generation, base household consumption, an EV Wallbox, a Heat Pump, a stationary Battery Storage (BMS), and a Critical Emergency Backup bus under strict safety, electrical, and fault-tolerance constraints.

Required package structure:

```text
sehg_core/
├── __init__.py               # Exports: create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]
├── application/
│   ├── __init__.py
│   ├── core.py               # SEHGGateway: top-level control facade and stepped control loop
│   └── rules.py              # Dynamic load management, priority queues, tariff windows, PV surplus rules
├── controller/
│   ├── __init__.py
│   ├── router.py             # Command routing, unit conversion & validation, idempotency, rate-limiting, rollback
│   └── watchdog.py           # Windowed hardware watchdog & latched safe-state machine
└── driver/
    ├── __init__.py
    ├── bus_hal.py            # Clocked Modbus-RTU meter, CAN-Bus BMS, and 3-channel Relay + Phase-Selector HAL
    └── fault_sim.py          # PhysicsFaultSimulator: deterministic physical plant & fault injection engine
```

All internal interfaces between `application`, `controller`, and `driver` (and between sibling modules inside a layer) are designed by the engineering team during Architecture/Implementation. Only the external Hardware-in-the-Loop (HIL) testbench boundary specified in Section 2 is fixed externally.

---

## 2. Fixed External HIL Testbench Boundary

### 2.1 Factory Function (`sehg_core/__init__.py`)
```python
def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
    ...
```
Creates a deterministically wired gateway + physics simulator pair sharing the same simulated hardware bus.

### 2.2 `PhysicsFaultSimulator` (`sehg_core/driver/fault_sim.py`)
Required public methods:
- `set_grid_and_pv(pv_generation_w: float, base_house_load_w: float, tariff_zone: str = "NORMAL", control_bus_voltage_v: float = 24.0) -> None`
  - `tariff_zone` is one of `"OFF_PEAK"`, `"NORMAL"`, `"PEAK"`.
- `set_battery_state(soc_pct: float, max_charge_w: float = 5000.0, max_discharge_w: float = 5000.0, capacity_wh: float = 10000.0) -> None`
- `set_load_requests(ev_connected: bool, ev_requested_w: float, heat_pump_demand_w: float, critical_backup_load_w: float = 500.0) -> None`
- `inject_fault(fault_type: str, *, count: int = 1, duration_ms: int = 0, magnitude: float = 0.0) -> None`
  - Supported `fault_type` values: `"CRC_ERROR"`, `"CONTACT_BOUNCE"`, `"VOLTAGE_SAG"`, `"SENSOR_NOISE"`, `"LATENCY_SPIKE"`.
  - `"CRC_ERROR"`: schedules `count` consecutive corrupted frames on the Modbus/CAN bus.
  - `"CONTACT_BOUNCE"`: keeps relay contact settling active for `duration_ms` milliseconds.
  - `"VOLTAGE_SAG"`: immediately sets `control_bus_voltage_v = magnitude` (for example `12.0` V during a brownout) and de-energizes coils physically if `< 18.0` V.
  - `"SENSOR_NOISE"`: adds bounded deterministic pseudo-random measurement noise of amplitude `magnitude` (Watts) using the simulator's seeded RNG.
  - `"LATENCY_SPIKE"`: injects a bus response latency of `duration_ms` milliseconds (values `> 100` ms represent a driver timeout).
- `clear_faults() -> None`
  - Clears pending fault injections, resets latency/bounce/noise injectors, restores `control_bus_voltage_v` to `24.0` V, and allows the next clean bus communication to clear bus backpressure. (Does NOT clear a physically welded contactor `contactor_welded` or a latched software `SAFE_STATE`!)
- `get_physical_snapshot() -> dict[str, Any]`
  - Must return a dict containing at least these exact keys and types:
    - `net_grid_import_w`: `float` (`base_house_load_w + critical_grid_load_w + wallbox_power_w + heat_pump_power_w + battery_power_w - pv_generation_w`, where `critical_grid_load_w` is `critical_backup_load_w` when grid-fed or `0.0` when islanded on battery backup; negative means grid export)
    - `pv_generation_w`: `float`
    - `base_house_load_w`: `float`
    - `wallbox_power_w`: `float` (`>= 0.0`)
    - `wallbox_phases`: `int` (`1` or `3`)
    - `wallbox_relay_closed`: `bool`
    - `heat_pump_power_w`: `float` (`>= 0.0`)
    - `heat_pump_relay_closed`: `bool`
    - `emergency_backup_relay_closed`: `bool`
    - `emergency_bus_powered`: `bool`
    - `battery_power_w`: `float` (`+` charging, `-` discharging)
    - `battery_soc_pct`: `float` (`0.0` to `100.0`)
    - `control_bus_voltage_v`: `float`
    - `contactor_welded`: `bool`
    - `consecutive_crc_errors`: `int`
    - `bus_backpressure_active`: `bool`
    - `now_ms`: `int`

### 2.3 `SEHGGateway` (`sehg_core/application/core.py`)
Required public methods:
- `step(now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]`
  - Advances simulated time to `now_ms` and executes one control cycle.
  - On the very first call after initialization (or the first call after a successful `reset_safe_state`), if `send_heartbeat=True`, initializes `last_heartbeat_ms = now_ms` without tripping the watchdog.
  - On subsequent calls, if `send_heartbeat=True`, kicks the watchdog at `now_ms` (validating the timing window!). If `send_heartbeat=False`, advances watchdog timeout checking to `now_ms` **without** kicking so elapsed time `> 50 ms` trips `SAFE_STATE`.
  - Returns the current status dict (same schema as `get_status()`).
- `kick_watchdog(now_ms: int) -> bool`
  - Feeds the hardware watchdog explicitly at `now_ms`. Returns `True` if accepted inside the valid window (and not already latched in `SAFE_STATE`), `False` if rejected or if the kick caused a watchdog trip into `SAFE_STATE`.
- `reset_safe_state(reset_token: str, now_ms: int) -> bool`
  - Attempts to clear a latched `SAFE_STATE`. The only valid hardware acknowledgement token is `"SEHG-HW-RESET-ACK"`.
  - Succeeds (`True`) **if and only if** `reset_token == "SEHG-HW-RESET-ACK"`, `control_bus_voltage_v >= 18.0`, and `not bus_backpressure_active`.
  - On success, clears `SAFE_STATE` latch, resets watchdog timing baseline so the next heartbeat initializes cleanly at `now_ms` (or next `step`), restores `EMERGENCY_BACKUP_RELAY` coil energization for normal grid mode, and returns `mode = "NORMAL"`.
- `dispatch_manual_command(target: str, power_w: float, now_ms: int, command_id: str | None = None) -> dict[str, Any]`
  - `target` is one of `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`.
  - Returns `{"accepted": bool, "status": str, "reason": str | None}`.
  - Enforces: `SAFE_STATE` rejection, schema/value validation (`NaN`, `inf`, negative load powers for `WALLBOX`/`HEAT_PUMP`, values exceeding physical actuator limits), `command_id` idempotency deduplication (repeating an already-seen `command_id` does not re-execute or double-apply and returns `accepted=False`, `status="DUPLICATE"` or `"IDEMPOTENT_SKIP"`), sliding-window rate limiting (**maximum 5 manual commands accepted/processed per `1000 ms` sliding window**; the 6th command within `1000 ms` is rejected with `accepted=False`, `status="RATE_LIMITED"`).
  - Note: for `BATTERY`, positive `power_w` commands charging and negative `power_w` commands discharging (bounded by `[-max_discharge_w, +max_charge_w]`).
  - Manual commands for `WALLBOX` still respect grid import cap (`<= 11000.0 W`), phase-switch dead-time rules, and `THROTTLED` ramp-up blocks.
- `get_status() -> dict[str, Any]`
  - Returns:
    - `mode`: `"NORMAL" | "SAFE_STATE" | "THROTTLED"`
    - `watchdog_tripped`: `bool`
    - `backpressure_cooldown_until_ms`: `int` (`0` when inactive)
    - `phase_switch_in_progress`: `bool`
    - `active_wallbox_phases`: `int` (`1` or `3`)
    - `last_error_code`: `str | None`

---

## 3. Functional, Physical & Safety Requirements

### 3.1 Application Layer — Dynamic Load Management & Tariffs
- Maximum allowable net grid import: **`max_grid_draw_watts = 11000.0` W** at all times.
- Strict load priority order when supply (PV + battery discharge + `11000.0` W grid cap) is constrained:
  1. Critical / Emergency Backup Bus (`critical_backup_load_w`)
  2. Base House Load (`base_house_load_w`)
  3. Heat Pump (`heat_pump_demand_w`)
  4. EV Wallbox (`ev_requested_w`, only when `ev_connected` is `True`)
  5. Battery Charging (opportunistic storage / PV surplus)
- Tariff-zone rules (deterministic):
  - `"NORMAL"`: Serve base/critical loads, heat pump, and EV within grid cap (`11000.0` W). Charge battery primarily from PV surplus (`pv_generation_w > total_loads_w`); discharge battery only to prevent exceeding `max_grid_draw_watts = 11000.0` W (respecting SoC >= 15.0% reserve floor).
  - `"OFF_PEAK"`: Allow full requested EV/heat-pump charging up to `11000.0` W grid cap and allow grid-assisted battery charging up to `max_charge_w` within remaining grid headroom (`11000.0` W cap).
  - `"PEAK"`: Protect against expensive grid draw. Serve critical + base + heat pump; throttle discretionary EV charging to available PV surplus (plus safe battery assist down to reserve floor, keeping net grid import minimal) and discharge battery (down to `15.0%` SoC floor) to shave peak grid import.
- All Application Layer calculations, data structures, and rules operate exclusively in **Watts (`W`)** and **Amperes (`A`)** at nominal `230.0 V` per phase.
- When `ev_connected` is `False`, Wallbox target power must be `0.0` W and `WALLBOX_RELAY` must be open.

### 3.2 Hardware Register Units & Validation Boundary
- At the low-level hardware register layer (Driver Layer), Modbus-RTU meter telemetry registers and CAN-Bus BMS registers exchange power strictly as **integer milliwatts (`mW`)** and current strictly as **integer milliamperes (`mA`)** (derived at `230.0 V` nominal per phase).
- The Controller Layer is the **sole authoritative unit-conversion and bounds-validation boundary** between the Application Layer (`W`, `A`) and the Driver Layer (`mW`, `mA`).
- Non-finite values (`NaN`, `+inf`, `-inf`), negative watt values for unidirectional loads (`WALLBOX`, `HEAT_PUMP`), and commands exceeding actuator electrical limits (`WALLBOX > 11000.0 W`, `HEAT_PUMP > 11000.0 W`, `BATTERY` outside `[-max_discharge_w, +max_charge_w]`) must be rejected cleanly inside the Controller Layer before reaching the Driver HAL.
- Sensor noise (`SENSOR_NOISE`) read from the meter is finite and deterministic; ensure noise never causes `NaN`/negative physical powers or invalid `int(mW)` conversions.

### 3.3 Windowed Hardware Watchdog & Latched Safe-State
- After initialization (or after a successful `reset_safe_state`), the first heartbeat anchors `last_heartbeat_ms = now_ms` without tripping.
- Every subsequent heartbeat interval `delta_ms = now_ms - last_heartbeat_ms` must fall inside the **closed timing window `[20, 50]` ms**:
  - `delta_ms == 20` ms and `delta_ms == 50` ms are **valid**.
  - `delta_ms < 20` ms is an **early-kick fault** (runaway/stuck loop) and immediately trips `SAFE_STATE`.
  - `delta_ms > 50` ms is a **late-kick / timeout fault** and immediately trips `SAFE_STATE`.
- A `step(now_ms, send_heartbeat=False)` call where `now_ms - last_heartbeat_ms > 50` ms also trips `SAFE_STATE`.
- Once `SAFE_STATE` is tripped, it is **latched**:
  - `mode == "SAFE_STATE"` and `watchdog_tripped == True`.
  - All relay coils are de-energized via the Driver Layer (`WALLBOX` and `HEAT_PUMP` drop to `0.0` W and open).
  - Subsequent well-timed heartbeats (`20..50` ms) must **not** auto-recover the gateway from `SAFE_STATE`.
  - Manual commands are rejected with `accepted=False`.
  - Recovery occurs exclusively via `reset_safe_state("SEHG-HW-RESET-ACK", now_ms)` when `control_bus_voltage_v >= 18.0` and `not bus_backpressure_active`.

### 3.4 Relay Coil Polarity & Brownout Behavior
- Relay coils require control bus voltage `>= 18.0` V to remain energized. If `control_bus_voltage_v < 18.0` V (e.g., after `inject_fault("VOLTAGE_SAG", magnitude=12.0)`), **all relay coils physically de-energize immediately** regardless of software command.
- The three relay channels have **asymmetric physical fail-safe polarities**:
  - `WALLBOX_RELAY` — **Normally-Open (Fail-Open):** Closed only when coil is energized; physically **open** (`wallbox_relay_closed == False`, `wallbox_power_w == 0.0`) when coil is de-energized (`SAFE_STATE` or `< 18.0` V).
  - `HEAT_PUMP_RELAY` — **Normally-Open (Fail-Open):** Closed only when coil is energized; physically **open** (`heat_pump_relay_closed == False`, `heat_pump_power_w == 0.0`) when coil is de-energized (`SAFE_STATE` or `< 18.0` V).
  - `EMERGENCY_BACKUP_RELAY` — **Normally-Closed (Fail-Closed):** **Open** when coil is energized during healthy `NORMAL` grid operation (`emergency_backup_relay_closed == False`, critical load fed from main grid so `emergency_bus_powered == True`). When the coil is de-energized (`SAFE_STATE` or `control_bus_voltage_v < 18.0` V), the spring-return NC contact physically **closes** (`emergency_backup_relay_closed == True`), routing island battery reserve power to the critical backup bus!
- **BMS Under-Voltage Lockout (UVLO):** When `EMERGENCY_BACKUP_RELAY` is closed for island backup, `emergency_bus_powered` is `True` if and only if `battery_soc_pct >= 15.0`. Below `15.0%` SoC, the BMS cuts discharge so `emergency_bus_powered == False`.

### 3.5 Bus Faults, Backpressure & Transactional Rollback
- **CRC Errors (`CRC_ERROR`):**
  - `1` or `2` consecutive CRC errors are absorbed by the Driver Layer's retry/error counter (`consecutive_crc_errors` increments to `1` or `2`) **without** activating bus backpressure (`bus_backpressure_active == False`).
  - `3` or more consecutive CRC errors (`consecutive_crc_errors >= 3`) immediately activate **bus backpressure** (`bus_backpressure_active = True`) and cause non-emergency driver writes to return a backpressure error code.
- **Latency Spike Timeout (`LATENCY_SPIKE`):**
  - A driver latency spike with `duration_ms > 100` ms causes a driver timeout error on that control transaction.
- **Transactional Rollback & Cooldown:**
  - If any actuator write within a multi-actuator control cycle encounters bus backpressure or a driver timeout, the Controller Layer must **atomically roll back** all actuator setpoints and relay states modified earlier in that same cycle back to their exact pre-cycle state.
  - The Gateway transitions to `mode = "THROTTLED"`, records `last_error_code`, and sets a ramp-up cooldown: `backpressure_cooldown_until_ms = now_ms + 5000`.
  - While `now_ms < backpressure_cooldown_until_ms` (or `bus_backpressure_active` is `True`), **upward power ramp-up adjustments** are blocked (including manual upward commands), while protective **downward load shedding** to keep `net_grid_import_w <= 11000.0` W remains allowed.
  - After `clear_faults()`, the next successful clean bus communication cycle clears `bus_backpressure_active = False` and resets `consecutive_crc_errors = 0`. Once `not bus_backpressure_active` and `now_ms >= backpressure_cooldown_until_ms` (and not `SAFE_STATE`), `mode` returns to `"NORMAL"`.

### 3.6 Wallbox 1-Phase / 3-Phase Atomic Switching & Contact-Bounce Interlock
- The EV Wallbox operates in two discrete phase modes at `230.0 V` nominal:
  - **1-phase (`wallbox_phases == 1`):** valid active charging range `1380.0 W` (`6 A`) to `3680.0 W` (`16 A`).
  - **3-phase (`wallbox_phases == 3`):** valid active charging range `4140.0 W` (`3 × 6 A`) to `11000.0 W` (`~3 × 16 A`).
  - Requested power `< 1380.0 W` turns charging off (`0.0 W`, relay open). Requested power between `3680.0 W` and `4140.0 W` stays capped at `3680.0 W` (1P) unless switching upward is warranted.
- **Physical Contactor Weld Hazard:** Switching `wallbox_phases` between `1` and `3` while `wallbox_power_w > 0.0`, while `wallbox_relay_closed == True`, before **`3000 ms` of continuous zero-current dead-time** has elapsed, or while `CONTACT_BOUNCE` settling duration has not expired causes the simulated physical contactor to weld permanently (`contactor_welded = True`).
- **Required Safe Transition State Machine:**
  1. Command `wallbox_power_w = 0.0` and open `WALLBOX_RELAY` (`wallbox_relay_closed = False`).
  2. Set `phase_switch_in_progress = True` and keep `wallbox_power_w = 0.0` / relay open across successive `step()` calls until BOTH `elapsed_zero_current_ms >= 3000` AND contact bounce settling duration is completely finished (`0 ms` remaining).
  3. Only once both conditions hold, toggle `wallbox_phases` to the target phase count (`1` or `3`), set `phase_switch_in_progress = False`, and energize `WALLBOX_RELAY` at the new target power.
- During a normal single-step cycle, if `ev_requested_w` jumps across the `1P ↔ 3P` threshold (e.g., from `2500.0 W` to `7000.0 W`, or from `7000.0 W` to `2500.0 W`), the Gateway initiates the safe transition automatically and completes it without ever welding the contactor (`contactor_welded == False`).
- Note: Initialize the Wallbox in `1-phase` mode (`wallbox_phases = 1`, `wallbox_power_w = 0.0`, `wallbox_relay_closed = False`). If the very first request is a 3-phase power (`>= 4140.0 W`) and zero-current time has not yet reached `3000 ms`, initiate the safe dead-time wait first (or wait `3000 ms` from `t = 0` / transition start) so the contactor never welds!

---

## 4. Determinism & Code Quality Constraints
- Zero external third-party dependencies in `sehg_core` (Python 3.12+ standard library only).
- No wall-clock `time.sleep()` or `time.monotonic()` calls inside `sehg_core`; all timing derives strictly from the `now_ms: int` parameter passed into `step()`, `kick_watchdog()`, `reset_safe_state()`, and `dispatch_manual_command()`.
- Full type annotations on every function, method, parameter, return type, and class attribute; must pass `mypy --strict`.
