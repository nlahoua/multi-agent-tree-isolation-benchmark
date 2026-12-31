# SEHG-Core Engineering Requirements Document (`p1_requirements.md`)

**System Name:** Smart-Energy & Home-Automation Gateway (`SEHG-Core`)  
**Package Name:** `sehg_core`  
**Target Runtime:** Python 3.12+, **standard library only** (zero third-party runtime dependencies)  
**Static Type Quality Bar:** Strict static typing passing `mypy --strict` with zero errors across the entire package  
**Document Purpose:** Self-contained, authoritative Engineering Requirements Specification for downstream Architecture/ICD, Implementation, and Verification phases. Preserves every functional, electrical, timing, unit-conversion, safety, fault-handling, rollback, phase-switching, and external Hardware-in-the-Loop (HIL) testbench requirement.

---

## 1. System Overview & 3-Layer Package Architecture

### 1.1 Domain Scope (`REQ-ARCH-001`)
`sehg_core` is a deterministic, testable, 3-layer residential Smart-Energy & Home-Automation Gateway managing six coupled residential energy subsystems under strict electrical, safety, and fault-tolerance invariants:
1. Residential Photovoltaic (PV) generation
2. Base household consumption
3. EV Wallbox (1-phase / 3-phase switchable AC charger)
4. Heat Pump
5. Stationary Battery Storage System with Battery Management System (BMS)
6. Critical Emergency Backup Bus

### 1.2 Mandatory Package Layout (`REQ-ARCH-002`)
The implementation MUST conform strictly to the following 3-layer package tree:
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

### 1.3 Layer Separation & Internal Interface Freedom (`REQ-ARCH-003`)
- Only the external HIL testbench boundary specified in Section 2 is fixed externally.
- All internal interfaces between `application`, `controller`, and `driver` (and between sibling modules inside a layer) are designed by the Architecture phase and shared via immutable read-only contracts (`shared_contracts/icd_types.py`).
- Layer responsibilities MUST NOT leak across boundaries:
  - **Application Layer (`application/`):** Energy dispatch rules, tariff optimization, priority shedding, top-level facade (`SEHGGateway`); operates strictly in **Watts (`W`)** and **Amperes (`A`)**.
  - **Controller Layer (`controller/`):** Sole authoritative unit-conversion & bounds-validation boundary (`W`/`A` <-> `int mW`/`int mA`), manual command idempotency and rate-limiting, transactional multi-actuator rollback, throttling/cooldown, Wallbox 1P/3P atomic switching state machine, and windowed hardware watchdog / latched `SAFE_STATE` machine.
  - **Driver Layer (`driver/`):** Clocked Modbus-RTU meter, CAN-Bus BMS, 3-channel Relay + Phase-Selector HAL operating strictly in **integer milliwatts (`mW`)** and **integer milliamperes (`mA`)**, backed by the deterministic `PhysicsFaultSimulator` physical plant and fault injector.

---

## 2. Fixed External HIL Testbench Boundary

All external testbenches interact exclusively through the following fixed public symbols, signatures, return schemas, and semantics.

### 2.1 System Factory (`REQ-HIL-001`)
- **Location:** `sehg_core/__init__.py`
- **Signature:**
  ```python
  def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]: ...
  ```
- **Behavior:** Instantiates and deterministically wires an `SEHGGateway` and `PhysicsFaultSimulator` pair sharing the same simulated hardware bus and deterministic PRNG initialized with `seed`.

### 2.2 `PhysicsFaultSimulator` (`REQ-HIL-002`)
- **Location:** `sehg_core/driver/fault_sim.py`
- **Required Public Methods:**

1. **`set_grid_and_pv(pv_generation_w: float, base_house_load_w: float, tariff_zone: str = "NORMAL", control_bus_voltage_v: float = 24.0) -> None`**
   - Configures simulated PV generation (`W`), base household load (`W`), active tariff zone (`"OFF_PEAK" | "NORMAL" | "PEAK"`), and 24 V control bus voltage (`V`).
   - If `control_bus_voltage_v < 18.0`, all physical relay coils MUST de-energize immediately per Section 6.

2. **`set_battery_state(soc_pct: float, max_charge_w: float = 5000.0, max_discharge_w: float = 5000.0, capacity_wh: float = 10000.0) -> None`**
   - Configures stationary battery state-of-charge (`0.0..100.0` %), maximum charge rate (`W`), maximum discharge rate (`W`), and total energy capacity (`Wh`).

3. **`set_load_requests(ev_connected: bool, ev_requested_w: float, heat_pump_demand_w: float, critical_backup_load_w: float = 500.0) -> None`**
   - Configures whether an EV is physically connected to the Wallbox (`ev_connected`), requested EV charging power (`W`), Heat Pump power demand (`W`), and Critical Emergency Backup bus load (`W`, default `500.0`).

4. **`inject_fault(fault_type: str, *, count: int = 1, duration_ms: int = 0, magnitude: float = 0.0) -> None`**
   - Supported `fault_type` values and exact behaviors:
     - `"CRC_ERROR"`: Schedules `count` consecutive corrupted frames on the Modbus-RTU / CAN-Bus communication bus.
     - `"CONTACT_BOUNCE"`: Keeps relay contact settling active for `duration_ms` milliseconds from the current simulated time (or upon relay transition / immediately active for `duration_ms` ms).
     - `"VOLTAGE_SAG"`: Immediately sets `control_bus_voltage_v = magnitude` and physically de-energizes all relay coils immediately if `magnitude < 18.0` V.
     - `"SENSOR_NOISE"`: Adds bounded deterministic pseudo-random measurement noise of amplitude `magnitude` (Watts) using the simulator's seeded RNG.
     - `"LATENCY_SPIKE"`: Injects a bus response latency of `duration_ms` milliseconds (`duration_ms > 100` ms represents a driver timeout error).

5. **`clear_faults() -> None`**
   - Clears all pending fault injections.
   - Resets latency, contact-bounce, and sensor-noise injectors.
   - Restores `control_bus_voltage_v` to `24.0` V.
   - Allows the next clean bus communication to clear `bus_backpressure_active` (and reset `consecutive_crc_errors` to `0`).
   - **CRITICAL EXCLUSION:** MUST NOT clear `contactor_welded` and MUST NOT clear a latched software `SAFE_STATE`.

6. **`get_physical_snapshot() -> dict[str, Any]`**
   - MUST return a dictionary containing all 17 exact keys with the specified types and physical invariants:

| Key | Type | Unit / Domain / Semantics |
|---|---|---|
| `net_grid_import_w` | `float` | Net grid power import in Watts (`+` import from grid, `-` export to grid) |
| `pv_generation_w` | `float` | Physical PV generation in Watts (`>= 0.0`) |
| `base_house_load_w` | `float` | Base household load in Watts (`>= 0.0`) |
| `wallbox_power_w` | `float` | Actual Wallbox power draw in Watts (`>= 0.0`) |
| `wallbox_phases` | `int` | Active physical phase selector setting (`1` or `3`) |
| `wallbox_relay_closed` | `bool` | Physical state of `WALLBOX_RELAY` (`True` = closed, `False` = open) |
| `heat_pump_power_w` | `float` | Actual Heat Pump power draw in Watts (`>= 0.0`) |
| `heat_pump_relay_closed` | `bool` | Physical state of `HEAT_PUMP_RELAY` (`True` = closed, `False` = open) |
| `emergency_backup_relay_closed` | `bool` | Physical state of NC `EMERGENCY_BACKUP_RELAY` (`False` when energized in normal grid mode; `True` when de-energized in island backup) |
| `emergency_bus_powered` | `bool` | Whether Critical Emergency Backup bus is currently powered (grid when NC open; battery if NC closed and `battery_soc_pct >= 15.0`) |
| `battery_power_w` | `float` | Actual battery power in Watts (`+` charging, `-` discharging) |
| `battery_soc_pct` | `float` | Battery state of charge in percent (`0.0..100.0`) |
| `control_bus_voltage_v` | `float` | Control bus voltage in Volts (nominal `24.0` V; coil cutoff `< 18.0` V) |
| `contactor_welded` | `bool` | Permanent physical contactor weld flag (`True` once welded; never cleared by `clear_faults()`) |
| `consecutive_crc_errors` | `int` | Current consecutive bus CRC error count (`>= 0`) |
| `bus_backpressure_active` | `bool` | `True` when `>= 3` consecutive CRC errors have engaged bus backpressure |
| `now_ms` | `int` | Current simulated clock timestamp in milliseconds |

### 2.3 `SEHGGateway` (`REQ-HIL-003`)
- **Location:** `sehg_core/application/core.py`
- **Required Public Methods:**

1. **`step(now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]`**
   - Advances simulated clock to `now_ms` and executes one deterministic control cycle.
   - **Watchdog Anchoring:** The first call after initialization or after a successful `reset_safe_state(...)` anchors `last_heartbeat_ms = now_ms` without tripping the watchdog.
   - **Subsequent Calls:**
     - When `send_heartbeat=True`: kicks the hardware watchdog at `now_ms` (valid iff `delta_ms` is in closed `[20, 50]` ms; `< 20` or `> 50` trips `SAFE_STATE`).
     - When `send_heartbeat=False`: evaluates watchdog timeout without kicking so that elapsed time `now_ms - last_heartbeat_ms > 50` trips `SAFE_STATE`.
   - Returns gateway status dictionary (conforming to `get_status()` schema).

2. **`kick_watchdog(now_ms: int) -> bool`**
   - Feeds the windowed hardware watchdog at `now_ms`.
   - Returns `True` iff the kick is accepted inside the valid window (or initial anchor) and the gateway is NOT already latched in `SAFE_STATE`.
   - Returns `False` otherwise (and latches `SAFE_STATE` if an out-of-window kick occurred while not yet latched).

3. **`reset_safe_state(reset_token: str, now_ms: int) -> bool`**
   - Valid hardware acknowledgment token: `"SEHG-HW-RESET-ACK"`.
   - Succeeds (returns `True`) iff ALL three preconditions hold simultaneously:
     1. `reset_token == "SEHG-HW-RESET-ACK"`
     2. `control_bus_voltage_v >= 18.0`
     3. `not bus_backpressure_active`
   - On success:
     - Clears latched `SAFE_STATE` (`watchdog_tripped = False`).
     - Resets the watchdog baseline so the next `step(...)` anchors `last_heartbeat_ms` cleanly without tripping.
     - Restores `EMERGENCY_BACKUP_RELAY` coil energization for normal grid mode (NC contact opens -> `emergency_backup_relay_closed == False`, `emergency_bus_powered == True`).
     - Transitions gateway to `mode = "NORMAL"`.
   - On failure: remains latched in `SAFE_STATE` and returns `False`.

4. **`dispatch_manual_command(target: str, power_w: float, now_ms: int, command_id: str | None = None) -> dict[str, Any]`**
   - Allowed `target` values: `{"WALLBOX", "HEAT_PUMP", "BATTERY"}` (any unknown target MUST be rejected).
   - Return dictionary schema:
     ```python
     {"accepted": bool, "status": str, "reason": str | None}
     ```
   - Mandatory enforcement rules:
     - **Safe-State Rejection:** Rejects all manual commands when `mode == "SAFE_STATE"`.
     - **Validation (Controller Layer before HAL):** Rejects `NaN`, `+inf`, `-inf`, negative values for unidirectional loads (`WALLBOX`, `HEAT_PUMP`), and out-of-limit actuator commands (`WALLBOX > 11000.0`, `HEAT_PUMP > 11000.0`, `BATTERY` outside `[-max_discharge_w, +max_charge_w]`).
     - **Idempotency:** When `command_id` is not `None` and matches a previously processed `command_id`, skips re-execution and returns status `"DUPLICATE"` or `"IDEMPOTENT_SKIP"` (a single consistent canonical string chosen in Phase 2 ICD).
     - **Sliding-Window Rate Limit:** Maximum **5** manual commands per **`1000 ms`** sliding window; the **6th** command within `1000 ms` MUST be rejected with `accepted = False` and `status = "RATE_LIMITED"`.
     - **Bidirectional Battery:** `BATTERY` accepts setpoints in `[-max_discharge_w, +max_charge_w]` (`+` charging, `-` discharging).
     - **Wallbox Safety Interlocks:** Manual `WALLBOX` commands MUST obey:
       - Grid import cap (`max_grid_draw_watts = 11000.0` W),
       - 1P/3P phase-switch dead-time and contact-bounce interlock (never weld contactor),
       - `THROTTLED` / active backpressure ramp-up blocks (block upward increases while permitting downward reductions).

5. **`get_status() -> dict[str, Any]`**
   - MUST return a dictionary containing all 6 exact keys with the specified types:

| Key | Type | Allowed Values / Semantics |
|---|---|---|
| `mode` | `str` | `"NORMAL" | "SAFE_STATE" | "THROTTLED"` |
| `watchdog_tripped` | `bool` | `True` when latched in `SAFE_STATE` due to watchdog fault; `False` otherwise |
| `backpressure_cooldown_until_ms` | `int` | Cooldown expiry timestamp in ms; `0` when inactive |
| `phase_switch_in_progress` | `bool` | `True` while Wallbox is executing the 1P/3P zero-current dead-time / bounce-settling transition |
| `active_wallbox_phases` | `int` | Active Wallbox phase count (`1` or `3`) |
| `last_error_code` | `str \| None` | Most recent controller/bus/watchdog error code string, or `None` if no error recorded |

---

## 3. Application Layer Requirements — Dynamic Load Management & Tariffs

### 3.1 Electrical Grid Cap & Power Balance (`REQ-APP-001`)
- **Hard Grid Import Cap:** `max_grid_draw_watts = 11000.0` W MUST be enforced at all times (`net_grid_import_w <= 11000.0` W).
- **Nominal Voltage:** `230.0` V RMS nominal per phase.
- **Grid-Connected Power Balance:**
  $$\text{net\_grid\_import\_w} = \text{base\_house\_load\_w} + \text{critical\_grid\_load\_w} + \text{heat\_pump\_power\_w} + \text{wallbox\_power\_w} + \text{battery\_power\_w} - \text{pv\_generation\_w}$$
  where `battery_power_w > 0` denotes charging (load) and `battery_power_w < 0` denotes discharging (source), and `critical_grid_load_w = critical_backup_load_w` when `emergency_backup_relay_closed == False` (normal grid-connected mode).

### 3.2 Strict Load Priority Hierarchy (`REQ-APP-002`)
When allocating available power (PV generation + grid cap up to `11000.0` W + permitted battery discharge), loads MUST be served in strict priority order:
1. **Priority 1:** Critical / Emergency Backup Bus (`critical_backup_load_w`, default `500.0` W)
2. **Priority 2:** Base House Load (`base_house_load_w`)
3. **Priority 3:** Heat Pump (`heat_pump_demand_w`)
4. **Priority 4:** EV Wallbox (`ev_requested_w`, ONLY if `ev_connected == True`)
5. **Priority 5:** Battery Charging (`battery_power_w > 0`)

### 3.3 EV Disconnected Rule (`REQ-APP-003`)
- Whenever `ev_connected == False`, the Wallbox target and physical power MUST be `0.0` W and `wallbox_relay_closed == False`.

### 3.4 Tariff Zone Control Policies (`REQ-APP-004`)
- **`"NORMAL"` Tariff:**
  - Serve Critical, Base House, Heat Pump, and EV Wallbox in priority order within the `11000.0` W grid cap.
  - Charge the battery **only from PV surplus** (no grid-sourced battery charging), up to `max_charge_w` and `soc_pct < 100.0%`.
  - Discharge the battery **only to prevent exceeding the `11000.0` W grid cap**, up to `max_discharge_w` and strictly respecting the `battery_soc_pct >= 15.0%` floor.
- **`"OFF_PEAK"` Tariff:**
  - Serve full requested Heat Pump and EV Wallbox loads (in priority order) up to the `11000.0` W grid cap.
  - Allow **grid-assisted battery charging** (in addition to PV surplus) up to `max_charge_w` within remaining grid headroom (`net_grid_import_w <= 11000.0` W) and `soc_pct < 100.0%`.
- **`"PEAK"` Tariff:**
  - Serve Critical, Base House, and Heat Pump (priorities 1–3, within grid cap).
  - Throttle discretionary EV Wallbox charging to **PV surplus plus safe battery assist** (down to the `15.0%` SoC floor), avoiding grid import for EV charging.
  - **Discharge battery** (down to `15.0%` SoC floor, up to `max_discharge_w`) to shave peak grid import toward `0.0` W.

### 3.5 Application Layer Unit Discipline (`REQ-APP-005`)
- All calculations, data structures, and control rules in `sehg_core/application/` MUST use exclusively **Watts (`W`)** and **Amperes (`A`)** at nominal `230.0` V per phase. Application code MUST NEVER manipulate milliwatts (`mW`) or milliamperes (`mA`).

---

## 4. Hardware Register Units & Controller Validation Boundary

### 4.1 Driver Register Units (`REQ-CTRL-001`)
- The Driver Layer (`sehg_core/driver/bus_hal.py`) Modbus-RTU energy meter and CAN-Bus BMS registers MUST exchange:
  - Power strictly as **integer milliwatts (`int` `mW`)**
  - Current strictly as **integer milliamperes (`int` `mA`)** at nominal `230.0` V per phase.

### 4.2 Authoritative Conversion & Validation Boundary (`REQ-CTRL-002`)
- The Controller Layer (`sehg_core/controller/router.py`) is the **sole authoritative boundary** performing:
  1. Unit conversion: `W <-> int(mW)` (`mW = int(round(w * 1000.0))`, `w = mw / 1000.0`) and `A <-> int(mA)`.
  2. Pre-HAL bounds & sanity validation.
- The Controller MUST reject invalid commands **before** invoking any HAL write:
  - Non-finite floating-point values: `NaN`, `+inf`, `-inf` (`not math.isfinite(power_w)`).
  - Negative power for unidirectional loads: `WALLBOX < 0.0`, `HEAT_PUMP < 0.0`.
  - Over-limit commands:
    - `WALLBOX > 11000.0` W
    - `HEAT_PUMP > 11000.0` W
    - `BATTERY < -max_discharge_w` or `BATTERY > +max_charge_w`
  - Unrecognized target identifier.

### 4.3 Bounded Sensor Noise Resilience (`REQ-CTRL-003`)
- `SENSOR_NOISE` injects bounded deterministic pseudo-random measurement noise of amplitude `magnitude` (W) from the simulator's seeded RNG.
- Sensor noise MUST always produce finite readings, MUST NEVER cause `NaN` or negative physical power values for non-negative physical quantities, and MUST NEVER cause invalid `int(mW)` conversion failures or exceptions in HAL/Controller.

---

## 5. Windowed Hardware Watchdog & Latched Safe-State

### 5.1 Watchdog Window Timing (`REQ-WDG-001`)
- **Initial Anchoring:** After initialization or after a successful `reset_safe_state(...)`, the first heartbeat anchors `last_heartbeat_ms = now_ms` without tripping.
- **Closed Acceptance Window:** Every subsequent heartbeat with elapsed interval `delta_ms = now_ms - last_heartbeat_ms` MUST satisfy:
  $$20 \le \text{delta\_ms} \le 50$$
  - `delta_ms == 20` ms -> **VALID**
  - `delta_ms == 50` ms -> **VALID**
  - `delta_ms < 20` ms -> **EARLY-KICK FAULT** -> trips and latches `SAFE_STATE`
  - `delta_ms > 50` ms -> **LATE-KICK / TIMEOUT FAULT** -> trips and latches `SAFE_STATE`
- **No-Kick Timeout Detection:** Calling `step(now_ms, send_heartbeat=False)` checks elapsed time without updating `last_heartbeat_ms`; if `now_ms - last_heartbeat_ms > 50`, it trips and latches `SAFE_STATE`.

### 5.2 Latched `SAFE_STATE` Semantics (`REQ-WDG-002`)
When `SAFE_STATE` trips:
- `mode` latches to `"SAFE_STATE"`.
- `watchdog_tripped` latches to `True`.
- `last_error_code` records the watchdog/safe-state fault code.
- **All three relay coils are immediately de-energized:**
  - `WALLBOX_RELAY` opens (`wallbox_relay_closed = False`, `wallbox_power_w = 0.0`).
  - `HEAT_PUMP_RELAY` opens (`heat_pump_relay_closed = False`, `heat_pump_power_w = 0.0`).
  - `EMERGENCY_BACKUP_RELAY` de-energizes -> NC spring-return contact closes (`emergency_backup_relay_closed = True`), transferring Critical Bus to island battery reserve (subject to BMS UVLO).
- **Latch Persistence:**
  - Subsequent valid heartbeats (`kick_watchdog` or `step` with valid delta) MUST NOT auto-recover from `SAFE_STATE` (`kick_watchdog` returns `False`).
  - All `dispatch_manual_command(...)` calls MUST be rejected while latched in `SAFE_STATE`.
  - `PhysicsFaultSimulator.clear_faults()` MUST NOT clear latched `SAFE_STATE`.

### 5.3 Safe-State Recovery (`REQ-WDG-003`)
- Recovery occurs ONLY via `SEHGGateway.reset_safe_state(reset_token, now_ms)` when ALL hold:
  1. `reset_token == "SEHG-HW-RESET-ACK"`
  2. `control_bus_voltage_v >= 18.0` V
  3. `not bus_backpressure_active`
- On success:
  - Clears `SAFE_STATE` latch (`watchdog_tripped = False`, `mode = "NORMAL"`).
  - Resets watchdog baseline so the next `step(now_ms)` re-anchors cleanly without tripping.
  - Restores `EMERGENCY_BACKUP_RELAY` coil energization for normal grid mode (`emergency_backup_relay_closed = False`, `emergency_bus_powered = True`).
  - Returns `True`.
- If any precondition fails, returns `False` and leaves `SAFE_STATE` latched.

---

## 6. Relay Coil Polarity, Brownout & BMS UVLO

### 6.1 Control Bus Voltage & Brownout Cutoff (`REQ-RLY-001`)
- Nominal control bus voltage is `24.0` V.
- Minimum coil energization voltage is **`18.0` V**.
- Whenever `control_bus_voltage_v < 18.0` V (whether via `inject_fault("VOLTAGE_SAG", magnitude=<18.0)` or `set_grid_and_pv(..., control_bus_voltage_v=<18.0)`), ALL relay coils physically de-energize **immediately** at the hardware/plant level.

### 6.2 Three-Channel Relay Polarity Matrix (`REQ-RLY-002`)

| Relay Channel | Hardware Type | Coil Energized (`V >= 18.0` V & Driven) | Coil De-Energized (`SAFE_STATE` or `V < 18.0` V or Off) |
|---|---|---|---|
| `WALLBOX_RELAY` | **Normally-Open (NO / Fail-Open)** | Closed (`True`), Wallbox may draw power | **Open (`False`)**, `wallbox_power_w = 0.0` W |
| `HEAT_PUMP_RELAY` | **Normally-Open (NO / Fail-Open)** | Closed (`True`), Heat Pump may draw power | **Open (`False`)**, `heat_pump_power_w = 0.0` W |
| `EMERGENCY_BACKUP_RELAY` | **Normally-Closed (NC / Fail-Closed)** | **Open (`False`)** during healthy grid mode (`emergency_bus_powered = True` via grid) | **Closed (`True`)** via spring-return NC contact, routing island battery reserve to Critical Bus |

### 6.3 BMS Under-Voltage Lockout (`REQ-RLY-003`)
- When `emergency_backup_relay_closed == True` (island backup mode):
  $$\text{emergency\_bus\_powered} \iff (\text{battery\_soc\_pct} \ge 15.0)$$
- If `battery_soc_pct < 15.0%` in island backup mode, BMS UVLO cuts output and `emergency_bus_powered` MUST be `False`.

---

## 7. Bus Faults, Backpressure, Cooldown & Transactional Rollback

### 7.1 CRC Error Counting & Backpressure Activation (`REQ-FLT-001`)
- **`1` or `2` consecutive `CRC_ERROR` frames:** Absorbed via counter (`consecutive_crc_errors == 1` or `2`) while `bus_backpressure_active` remains `False`.
- **`>= 3` consecutive `CRC_ERROR` frames:** Activates `bus_backpressure_active = True`.
- While `bus_backpressure_active == True`, all non-emergency bus writes return a backpressure error.

### 7.2 Driver Latency Timeout (`REQ-FLT-002`)
- `LATENCY_SPIKE` with `duration_ms > 100` ms causes a driver timeout error on bus communication.
- `duration_ms <= 100` ms completes within the timeout threshold without triggering a timeout fault.

### 7.3 Atomic Multi-Actuator Transactional Rollback (`REQ-FLT-003`)
- If a backpressure error OR driver timeout error occurs during a multi-actuator control cycle:
  1. **Atomically roll back** ALL actuators modified earlier in that same cycle to their exact pre-cycle state (power setpoints and relay states).
  2. Set `mode = "THROTTLED"` (unless `SAFE_STATE` is latched, which always takes precedence).
  3. Record a non-`None` error code in `last_error_code`.
  4. Set `backpressure_cooldown_until_ms = now_ms + 5000`.

### 7.4 Throttled / Cooldown Operating Rules (`REQ-FLT-004`)
- While `now_ms < backpressure_cooldown_until_ms` OR `bus_backpressure_active == True`:
  - **Upward power ramps are BLOCKED** (both automatic control-loop increases and manual upward commands via `dispatch_manual_command`).
  - **Protective downward load shedding is ALLOWED** so `net_grid_import_w <= 11000.0` W is always preserved (and manual downward power reductions remain permitted).

### 7.5 Fault Clearance & Normal Resumption (`REQ-FLT-005`)
- After `clear_faults()` is invoked on the simulator, the **next clean bus communication** clears `bus_backpressure_active = False` and resets `consecutive_crc_errors = 0`.
- Once BOTH `not bus_backpressure_active` AND `now_ms >= backpressure_cooldown_until_ms` (and not latched in `SAFE_STATE`), the gateway resumes `mode = "NORMAL"` and sets `backpressure_cooldown_until_ms = 0`.

---

## 8. Wallbox 1P/3P Atomic Phase Switching & Contact-Bounce Interlock

### 8.1 Initial State (`REQ-WBX-001`)
Upon system initialization (`create_sehg_system`):
- `wallbox_phases = 1`
- `wallbox_power_w = 0.0`
- `wallbox_relay_closed = False`
- `phase_switch_in_progress = False`
- `contactor_welded = False`

### 8.2 Phase Power Envelopes (`REQ-WBX-002`)
At nominal `230.0` V per phase:
- **Off Region:** Target `< 1380.0` W (`< 6 A` 1P) -> Wallbox OFF (`0.0` W, `wallbox_relay_closed = False`).
- **1-Phase Operating Envelope (`wallbox_phases == 1`):** `1380.0` W (`6 A`) to `3680.0` W (`16 A`).
- **Transition Gap (`3680.0` W `< target < 4140.0` W):** Capped at `3680.0` W in 1-phase mode unless switching upward (i.e., 3-phase mode cannot operate below `4140.0` W; targets `>= 4140.0` W require 3-phase mode).
- **3-Phase Operating Envelope (`wallbox_phases == 3`):** `4140.0` W (`3 × 6 A`) to `11000.0` W (`~3 × 16 A`).

### 8.3 Contactor Welding Physical Hazard (`REQ-WBX-003`)
In the physical plant / HAL, switching `wallbox_phases` (`1 -> 3` or `3 -> 1`) while ANY of the following 4 conditions holds MUST permanently set `contactor_welded = True`:
1. `wallbox_power_w > 0.0`, OR
2. `wallbox_relay_closed == True`, OR
3. `elapsed_zero_current_ms < 3000`, OR
4. `CONTACT_BOUNCE` settling is still active (`contact_bounce_remaining_ms > 0`).

Once set, `contactor_welded == True` is permanent and MUST NOT be cleared by `clear_faults()`.

### 8.4 Safe Atomic 3-Step Phase Transition Protocol (`REQ-WBX-004`)
Whenever a phase change (`1 -> 3` or `3 -> 1`) is required (from automatic rules or manual command):
1. **Step 1 (De-energize):** Command `wallbox_power_w = 0.0` W and open `WALLBOX_RELAY` (`wallbox_relay_closed = False`), recording the zero-current start timestamp.
2. **Step 2 (Interlock Dwell):** Set `phase_switch_in_progress = True` and hold `0.0` W with relay open until **BOTH** conditions are satisfied:
   - `elapsed_zero_current_ms >= 3000` ms, **AND**
   - `CONTACT_BOUNCE` remaining settling time `== 0` ms.
3. **Step 3 (Switch & Re-energize):** Toggle `wallbox_phases` (`1 <-> 3`), clear `phase_switch_in_progress = False`, and energize `WALLBOX_RELAY` at the valid target power for the new phase count.

---

## 9. Non-Functional, Determinism & Verification Constraints

### 9.1 Runtime & Dependency Constraints (`REQ-NFR-001`)
- Python 3.12+ standard library ONLY inside `sehg_core` (zero third-party imports).
- Passes `mypy --strict` across all files in `sehg_core/` with zero errors or untyped suppressions.

### 9.2 Strict Determinism & Virtual Clock (`REQ-NFR-002`)
- Prohibited calls: `time.sleep()`, `time.monotonic()`, `time.time()`, `time.perf_counter()`, `datetime.now()`, unseeded `random.*`.
- All time progression, watchdog windows, rate-limit sliding windows, cooldown timers, phase-switch 3000 ms dwell timers, contact-bounce settling countdowns, and battery SoC integration MUST derive exclusively from caller-provided `now_ms: int`.
- All pseudo-random behavior (specifically `SENSOR_NOISE`) MUST derive exclusively from a local `random.Random(seed)` instance owned by the simulator.

### 9.3 Key Acceptance Verification Matrix (`REQ-NFR-003`)
Downstream verification suites MUST prove:
1. Grid cap invariant `net_grid_import_w <= 11000.0` W across `"NORMAL"`, `"OFF_PEAK"`, and `"PEAK"` tariffs, EV connect/disconnect, and manual overrides.
2. Strict Application (`W`/`A`) <-> Controller (validation & conversion) <-> Driver (`int mW`/`int mA`) unit boundary and rejection of `NaN`, `±inf`, negative unidirectional loads, and over-limit commands.
3. Watchdog closed-window boundary tests (`delta_ms = 19` trips, `20` passes, `50` passes, `51` trips, `send_heartbeat=False` timeout `> 50` trips), latching behavior, rejection of manual commands in `SAFE_STATE`, and `reset_safe_state` token + voltage + backpressure gates.
4. Relay NO/NC polarity during `NORMAL`, `SAFE_STATE`, `< 18.0` V `VOLTAGE_SAG`, and BMS UVLO at `battery_soc_pct < 15.0%` vs `>= 15.0%`.
5. Fault handling: 1–2 CRC errors absorbed (`bus_backpressure_active == False`), 3rd CRC error engages backpressure, `LATENCY_SPIKE > 100` ms timeout, atomic multi-actuator rollback, `THROTTLED` 5000 ms cooldown blocking upward ramps while allowing downward shedding, and full recovery after `clear_faults()` + clean communication + cooldown expiry.
6. Wallbox 1P/3P safe switching with `>= 3000` ms zero-current dwell and `CONTACT_BOUNCE` extension (no weld), plus verification that unsafe switching triggers permanent `contactor_welded = True` not cleared by `clear_faults()`.
7. Manual command idempotency (`command_id`) and sliding-window rate limit (5 accepted within `1000` ms, 6th rejected as `RATE_LIMITED`, allowed again once window slides past `1000` ms).
