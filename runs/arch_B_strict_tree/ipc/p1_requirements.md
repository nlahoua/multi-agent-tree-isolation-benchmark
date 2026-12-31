# SEHG-Core Engineering Requirements Document (`ipc/p1_requirements.md`)

**Document Owner:** Lead-Requirements (`tree_depth = 1`)  
**System Name:** Smart-Energy & Home-Automation Gateway (`SEHG-Core`, package `sehg_core`)  
**Target Runtime:** Python 3.12+, Python Standard Library ONLY at runtime  
**Type Safety Standard:** `mypy --strict` with zero errors across the entire package  
**Scope:** Complete, self-contained functional, electrical, timing, unit-conversion, safety, fault-handling, rollback, phase-switching, and external Hardware-in-the-Loop (HIL) testbench requirements for downstream Architecture and Implementation nodes.

---

## 1. System Overview & Mandatory 3-Layer Package Layout

### 1.1 Purpose (`REQ-ARCH-001`)
Build a deterministic, testable, 3-layer **Smart-Energy & Home-Automation Gateway (`sehg_core`)** managing:
1. Residential PV generation (`pv_generation_w`)
2. Base household consumption (`base_house_load_w`)
3. EV Wallbox (`WALLBOX`, 1-phase / 3-phase switchable)
4. Heat Pump (`HEAT_PUMP`)
5. Stationary Battery Storage / BMS (`BATTERY`, bidirectional charge/discharge)
6. Critical Emergency Backup Bus (`EMERGENCY_BACKUP_RELAY` / `critical_backup_load_w`)

under strict electrical safety, watchdog, brownout, bus-fault, transactional rollback, and contactor-protection constraints.

### 1.2 Mandatory Package Layout (`REQ-ARCH-002`)
The exact package layout MUST be preserved verbatim:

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
- All internal interfaces between `application`, `controller`, and `driver` (and between sibling modules inside a layer) are designed during Architecture/Implementation, subject to strict unidirectional dependency & unit-boundary discipline:
  - `application` <-> `controller` exchanges physical units exclusively in **Watts (`W`, `float`)** and **Amperes (`A`, `float`)**.
  - `controller` is the **sole authoritative unit-conversion & bounds-validation boundary**.
  - `controller` <-> `driver` exchanges Modbus-RTU meter and CAN-Bus BMS register values strictly in **integer milliwatts (`mW`, `int`)** and **integer milliamperes (`mA`, `int`)**.

---

## 2. Fixed External HIL Testbench Boundary

All signatures, parameter names, keyword-only markers, default values, return types, dictionary keys, and literal string tokens in this section are **normative and immutable**.

### 2.1 System Factory (`REQ-HIL-001`)
Location: `sehg_core/__init__.py`

```python
def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]: ...
```
- Instantiates and wires a deterministic `(SEHGGateway, PhysicsFaultSimulator)` pair sharing the same simulated hardware bus/plant.
- `seed` seeds the simulator's deterministic PRNG (e.g., `random.Random(seed)`), ensuring bit-identical repeatability across runs with the same `seed` and inputs.

### 2.2 `PhysicsFaultSimulator` (`REQ-HIL-002`)
Location: `sehg_core/driver/fault_sim.py`

Required public methods:

1. **`set_grid_and_pv`**
   ```python
   def set_grid_and_pv(
       self,
       pv_generation_w: float,
       base_house_load_w: float,
       tariff_zone: str = "NORMAL",
       control_bus_voltage_v: float = 24.0,
   ) -> None: ...
   ```
   - `tariff_zone` domain: `"OFF_PEAK"`, `"NORMAL"`, `"PEAK"`.
   - `control_bus_voltage_v` default: `24.0` V. If set `< 18.0` V, all relay coils MUST physically de-energize immediately per `REQ-PHY-001`.

2. **`set_battery_state`**
   ```python
   def set_battery_state(
       self,
       soc_pct: float,
       max_charge_w: float = 5000.0,
       max_discharge_w: float = 5000.0,
       capacity_wh: float = 10000.0,
   ) -> None: ...
   ```
   - Sets battery State of Charge (`0.0..100.0` %), max charge rate (W), max discharge rate (W), and energy capacity (Wh).
   - Immediately updates UVLO-dependent physical outputs if currently in island backup mode (`REQ-PHY-005`).

3. **`set_load_requests`**
   ```python
   def set_load_requests(
       self,
       ev_connected: bool,
       ev_requested_w: float,
       heat_pump_demand_w: float,
       critical_backup_load_w: float = 500.0,
   ) -> None: ...
   ```
   - Sets EV connection presence, EV requested power (W), heat pump demand (W), and critical backup bus load (W, default `500.0`).

4. **`inject_fault`**
   ```python
   def inject_fault(
       self,
       fault_type: str,
       *,
       count: int = 1,
       duration_ms: int = 0,
       magnitude: float = 0.0,
   ) -> None: ...
   ```
   Supported `fault_type` values:
   - `"CRC_ERROR"`: schedules `count` consecutive corrupted frames on the Modbus/CAN bus.
   - `"CONTACT_BOUNCE"`: keeps relay contact settling active for `duration_ms` milliseconds from the current simulator time `now_ms`.
   - `"VOLTAGE_SAG"`: immediately sets `control_bus_voltage_v = magnitude` and immediately physically de-energizes all relay coils if `magnitude < 18.0` V.
   - `"SENSOR_NOISE"`: adds bounded deterministic pseudo-random measurement noise of amplitude `magnitude` (Watts) using the simulator's seeded RNG.
   - `"LATENCY_SPIKE"`: injects a bus response latency of `duration_ms` milliseconds (`duration_ms > 100` ms represents a driver timeout error).

5. **`clear_faults`**
   ```python
   def clear_faults(self) -> None: ...
   ```
   - Clears pending fault injections (`CRC_ERROR` queue, etc.).
   - Resets latency, contact-bounce, and sensor-noise injectors.
   - Restores `control_bus_voltage_v` to `24.0` V.
   - Allows the next clean bus communication to clear bus backpressure (`bus_backpressure_active = False` and `consecutive_crc_errors = 0`).
   - **MUST NOT** clear `contactor_welded` (permanent hardware weld).
   - **MUST NOT** clear a latched software `SAFE_STATE`.

6. **`get_physical_snapshot`**
   ```python
   def get_physical_snapshot(self) -> dict[str, Any]: ...
   ```
   MUST return a dictionary containing all **17** required keys with exact names, types, signs, and invariants:

   | Key | Type | Domain / Sign / Invariant |
   |---|---|---|
   | `net_grid_import_w` | `float` | Net grid power draw (`+` import from grid, `-` export to grid) |
   | `pv_generation_w` | `float` | `>= 0.0`, PV power generation (W) |
   | `base_house_load_w` | `float` | `>= 0.0`, base household load (W) |
   | `wallbox_power_w` | `float` | `>= 0.0`, actual Wallbox power (`0.0` if relay open) |
   | `wallbox_phases` | `int` | `1` or `3` (initialized to `1`) |
   | `wallbox_relay_closed` | `bool` | `WALLBOX_RELAY` physical contact state (initialized to `False`) |
   | `heat_pump_power_w` | `float` | `>= 0.0`, actual Heat Pump power (`0.0` if relay open) |
   | `heat_pump_relay_closed` | `bool` | `HEAT_PUMP_RELAY` physical contact state |
   | `emergency_backup_relay_closed` | `bool` | `EMERGENCY_BACKUP_RELAY` physical NC contact state (`False` in normal energized grid mode, `True` when de-energized) |
   | `emergency_bus_powered` | `bool` | `True` in normal grid mode; `(battery_soc_pct >= 15.0)` when `emergency_backup_relay_closed == True` |
   | `battery_power_w` | `float` | `+` charging / `-` discharging (W) |
   | `battery_soc_pct` | `float` | `0.0..100.0` (%) |
   | `control_bus_voltage_v` | `float` | Control rail voltage in Volts (nominal `24.0`) |
   | `contactor_welded` | `bool` | Permanent latch (`False` initially; `True` if phase-switch interlock violated) |
   | `consecutive_crc_errors` | `int` | Count of consecutive CRC frame failures (`>= 0`) |
   | `bus_backpressure_active` | `bool` | `True` once `>= 3` consecutive CRC errors occur until cleared by clean bus comm after `clear_faults()` |
   | `now_ms` | `int` | Current simulated monotonic clock in milliseconds |

### 2.3 `SEHGGateway` (`REQ-HIL-003`)
Location: `sehg_core/application/core.py`

Required public methods:

1. **`step`**
   ```python
   def step(self, now_ms: int, *, send_heartbeat: bool = True) -> dict[str, Any]: ...
   ```
   - Advances simulated time to `now_ms` and executes one deterministic control cycle.
   - First call after initialization OR after a successful `reset_safe_state(...)` anchors `last_heartbeat_ms = now_ms` without tripping the watchdog.
   - Subsequent calls:
     - If `send_heartbeat=True`: kicks the watchdog at `now_ms` (valid iff `20 <= now_ms - last_heartbeat_ms <= 50`).
     - If `send_heartbeat=False`: checks timeout WITHOUT kicking, so `now_ms - last_heartbeat_ms > 50` trips `SAFE_STATE` (while `<= 50` leaves `last_heartbeat_ms` unchanged without tripping).
   - Returns status dictionary matching `get_status()`.

2. **`kick_watchdog`**
   ```python
   def kick_watchdog(self, now_ms: int) -> bool: ...
   ```
   - Feeds the hardware watchdog at `now_ms`.
   - Returns `True` iff accepted inside the valid window (or anchoring an un-anchored baseline) and not already latched in `SAFE_STATE`.
   - Returns `False` if already latched in `SAFE_STATE`, or if `now_ms` violates the closed `[20, 50]` ms window (in which case it trips and latches `SAFE_STATE` and de-energizes all coils).

3. **`reset_safe_state`**
   ```python
   def reset_safe_state(self, reset_token: str, now_ms: int) -> bool: ...
   ```
   - Valid reset token literal: `"SEHG-HW-RESET-ACK"`.
   - Succeeds and returns `True` iff ALL three preconditions hold:
     1. `reset_token == "SEHG-HW-RESET-ACK"`
     2. `control_bus_voltage_v >= 18.0`
     3. `not bus_backpressure_active`
   - Otherwise returns `False` and leaves `SAFE_STATE` latched.
   - On success:
     - Clears `SAFE_STATE` latch (`watchdog_tripped = False`).
     - Resets watchdog baseline so the next `step(now_ms)` (or `kick_watchdog(now_ms)`) anchors `last_heartbeat_ms = now_ms` without tripping.
     - Restores `EMERGENCY_BACKUP_RELAY` coil energization for normal grid mode (`emergency_backup_relay_closed = False`, `emergency_bus_powered = True`).
     - Sets gateway `mode = "NORMAL"` (and clears `backpressure_cooldown_until_ms = 0` if inactive).

4. **`dispatch_manual_command`**
   ```python
   def dispatch_manual_command(
       self,
       target: str,
       power_w: float,
       now_ms: int,
       command_id: str | None = None,
   ) -> dict[str, Any]: ...
   ```
   - Allowed `target` values: `{"WALLBOX", "HEAT_PUMP", "BATTERY"}`. Any other target is rejected.
   - Returns exact response schema: `{"accepted": bool, "status": str, "reason": str | None}`.
   - Enforces all of the following:
     1. **`SAFE_STATE` rejection:** Rejects all manual commands when `mode == "SAFE_STATE"`.
     2. **Idempotency (`command_id`):** If `command_id is not None` and was already processed, does NOT re-execute the actuator command and returns `"status"` equal to `"DUPLICATE"` or `"IDEMPOTENT_SKIP"` (pick one consistent literal in Architecture, e.g., `"IDEMPOTENT_SKIP"` or `"DUPLICATE"`).
     3. **Sliding-window rate limit:** Maximum **5** manual commands per `1000 ms` window; the **6th** command within `1000 ms` MUST be rejected with `"accepted": False, "status": "RATE_LIMITED"`.
     4. **Validation (in Controller before HAL):** Rejects `NaN`, `+inf`, `-inf`, negative values for unidirectional loads (`WALLBOX < 0.0`, `HEAT_PUMP < 0.0`), and over-limit actuator values (`WALLBOX > 11000.0`, `HEAT_PUMP > 11000.0`, `BATTERY` outside `[-max_discharge_w, +max_charge_w]`).
     5. **`BATTERY` bidirectionality:** Allows any finite value in `[-max_discharge_w, +max_charge_w]` (`+` charging, `-` discharging).
     6. **`WALLBOX` constraints:** Manual Wallbox commands MUST respect:
        - Grid cap (`net_grid_import_w <= 11000.0` W),
        - Phase-switch dead-time (`3000 ms` zero-current) and `CONTACT_BOUNCE` interlock (never welding the contactor),
        - `THROTTLED` / active backpressure / cooldown ramp-up blocks (blocking upward ramps while allowing downward load reduction).
     7. **`THROTTLED` ramp-up blocks (general):** During cooldown (`now_ms < backpressure_cooldown_until_ms`) or active backpressure, upward power ramps via manual commands MUST be blocked while downward load-shedding commands remain permitted (`REQ-FLT-005`).

5. **`get_status`**
   ```python
   def get_status(self) -> dict[str, Any]: ...
   ```
   MUST return a dictionary containing all **6** required keys with exact names, types, and domains:

   | Key | Type | Domain |
   |---|---|---|
   | `mode` | `str` | `"NORMAL" \| "SAFE_STATE" \| "THROTTLED"` |
   | `watchdog_tripped` | `bool` | `True` iff watchdog tripped and `SAFE_STATE` is latched |
   | `backpressure_cooldown_until_ms` | `int` | Cooldown expiry timestamp in ms; `0` when inactive |
   | `phase_switch_in_progress` | `bool` | `True` while Wallbox is executing 1P<->3P zero-current / bounce hold |
   | `active_wallbox_phases` | `int` | `1` or `3` |
   | `last_error_code` | `str \| None` | Last recorded fault/error code string, or `None` if none |

---

## 3. Application Layer — Dynamic Load Management & Tariffs

### 3.1 Electrical Constants & Cap (`REQ-APP-001`)
- `MAX_GRID_DRAW_WATTS = 11000.0` W (`net_grid_import_w <= 11000.0` W MUST be maintained at all times).
- Nominal AC grid phase voltage: `230.0 V` per phase.
- Application Layer operates exclusively in **Watts (`W`)** and **Amperes (`A`)**; it MUST NOT manipulate raw `mW` or `mA` integers.

### 3.2 Strict Load Priority Hierarchy (`REQ-APP-002`)
Loads MUST be allocated in strict descending priority order:
1. **Priority 1:** Critical / Emergency Backup Bus (`critical_backup_load_w`)
2. **Priority 2:** Base House Load (`base_house_load_w`)
3. **Priority 3:** Heat Pump (`heat_pump_demand_w`)
4. **Priority 4:** EV Wallbox (`ev_requested_w`) — ONLY when `ev_connected == True`
5. **Priority 5:** Stationary Battery Charging (`+battery_power_w`, up to `max_charge_w`)

### 3.3 EV Disconnection Rule (`REQ-APP-003`)
- Whenever `ev_connected == False`, Wallbox power MUST be `0.0 W` and `wallbox_relay_closed == False`.

### 3.4 Tariff Zone Control Policies (`REQ-APP-004`)
Battery minimum discharge SoC floor is `15.0%` (`battery_soc_pct >= 15.0`) across all policies. Battery charging stops at `100.0%` SoC.

1. **`"NORMAL"` Tariff Zone:**
   - Serve Priority 1 (Critical), 2 (Base), 3 (Heat Pump), and 4 (EV Wallbox, if `ev_connected`) within the `11000.0 W` net grid import cap.
   - Charge battery ONLY from PV surplus (excess `pv_generation_w` after serving Priorities 1–4), up to `max_charge_w` and `soc_pct < 100.0%`.
   - Discharge battery ONLY when required to prevent `net_grid_import_w` from exceeding `11000.0 W` (up to `max_discharge_w`, respecting `battery_soc_pct >= 15.0%`).

2. **`"OFF_PEAK"` Tariff Zone:**
   - Allow full requested Heat Pump and EV Wallbox (in priority order) up to the `11000.0 W` net grid import cap.
   - Allow **grid-assisted battery charging** up to `max_charge_w` within remaining grid headroom (`11000.0 W` cap minus net loads + PV) and `soc_pct < 100.0%`.
   - Discharge battery only if needed to prevent exceeding `11000.0 W` (respecting `battery_soc_pct >= 15.0%`).

3. **`"PEAK"` Tariff Zone:**
   - Serve Priority 1 (Critical), 2 (Base), and 3 (Heat Pump) within grid + battery capacity.
   - Throttle discretionary EV Wallbox to **PV surplus plus safe battery assist** (down to the `15.0%` SoC floor) rather than drawing peak grid power for EV charging.
   - Discharge battery (up to `max_discharge_w`, down to the `15.0%` SoC floor) to shave peak grid import (reducing `net_grid_import_w` toward `0.0 W`).

### 3.5 Power Balance & Battery Energy Integration (`REQ-APP-005`)
- Net grid power balance in normal grid-connected operation (`emergency_backup_relay_closed == False`):
  ```text
  net_grid_import_w = (
      base_house_load_w
      + critical_backup_load_w
      + heat_pump_power_w
      + wallbox_power_w
      + battery_power_w
      - pv_generation_w
  )
  ```
- Battery SoC integration across elapsed step `dt_ms = now_ms - prev_now_ms` (`dt_ms > 0`):
  ```text
  delta_wh = battery_power_w * (dt_ms / 3_600_000.0)
  battery_soc_pct = clamp(battery_soc_pct + (delta_wh / capacity_wh) * 100.0, 0.0, 100.0)
  ```
  (`+battery_power_w` increases SoC; `-battery_power_w` decreases SoC.)

---

## 4. Hardware Register Units, Controller Validation & Sensor Noise Hygiene

### 4.1 Hardware Register Units (`REQ-CTL-001`)
- Driver Layer (`bus_hal.py`) Modbus-RTU meter and CAN-Bus BMS registers MUST exchange:
  - Power strictly as **integer milliwatts (`mW`, `int`)**,
  - Current strictly as **integer milliamperes (`mA`, `int`)**,
  at nominal `230.0 V` per phase (`1P: I = P / 230.0`, `3P: I_phase = P / (3.0 * 230.0)`).

### 4.2 Authoritative Controller Boundary (`REQ-CTL-002`)
- Controller Layer (`router.py`) is the **sole authoritative unit-conversion & bounds-validation boundary** between Application (`W`, `A`) and Driver (`mW`, `mA`).
- Every actuator command (both automatic control-loop and manual commands) MUST pass through Controller validation BEFORE reaching the Driver HAL.

### 4.3 Input Validation & Bounds Rejection (`REQ-CTL-003`)
Controller MUST reject BEFORE HAL invocation:
- Non-finite floating-point inputs: `NaN`, `+inf`, `-inf`.
- Negative values for unidirectional loads: `WALLBOX < 0.0` W, `HEAT_PUMP < 0.0` W.
- Over-limit commands:
  - `WALLBOX > 11000.0` W
  - `HEAT_PUMP > 11000.0` W
  - `BATTERY < -max_discharge_w` or `BATTERY > +max_charge_w`

### 4.4 `SENSOR_NOISE` Hygiene (`REQ-CTL-004`)
- `SENSOR_NOISE` adds bounded deterministic pseudo-random measurement noise of amplitude `magnitude` (Watts) using the simulator's seeded RNG.
- Noisy readings MUST always remain finite (`not isnan`, `not isinf`), MUST NEVER produce negative values for inherently non-negative physical powers (`pv_generation_w`, `base_house_load_w`, `wallbox_power_w`, `heat_pump_power_w` clamped `>= 0.0`), and MUST NEVER cause invalid `int(mW)` conversions or exceptions.

---

## 5. Windowed Hardware Watchdog & Latched Safe-State

### 5.1 Windowed Timing Specification (`REQ-WDG-001`)
- Valid heartbeat window: **closed interval `[20, 50]` ms** (`20 <= delta_ms <= 50`), where `delta_ms = now_ms - last_heartbeat_ms`.
  - `delta_ms == 20`: **VALID**.
  - `delta_ms == 50`: **VALID**.
  - `delta_ms < 20`: **EARLY-KICK FAULT** -> immediately trips `SAFE_STATE`.
  - `delta_ms > 50`: **LATE-KICK / TIMEOUT FAULT** -> immediately trips `SAFE_STATE`.

### 5.2 Baseline Anchoring & `send_heartbeat` Modes (`REQ-WDG-002`)
- The first `step(now_ms)` after initialization OR after a successful `reset_safe_state(...)` anchors `last_heartbeat_ms = now_ms` without tripping.
- On subsequent calls:
  - `step(now_ms, send_heartbeat=True)` kicks the watchdog at `now_ms` (evaluating `delta_ms` against `[20, 50]`).
  - `step(now_ms, send_heartbeat=False)` does NOT kick the watchdog; it evaluates `now_ms - last_heartbeat_ms > 50` and trips `SAFE_STATE` if exceeded (if `<= 50`, `last_heartbeat_ms` remains unchanged).

### 5.3 Latched `SAFE_STATE` Semantics (`REQ-WDG-003`)
Upon tripping `SAFE_STATE`:
1. `mode` transitions to and latches at `"SAFE_STATE"`.
2. `watchdog_tripped` latches at `True`.
3. `last_error_code` records the watchdog fault code.
4. All 3 relay coils are immediately de-energized:
   - `WALLBOX_RELAY` opens (`wallbox_relay_closed = False`, `wallbox_power_w = 0.0`).
   - `HEAT_PUMP_RELAY` opens (`heat_pump_relay_closed = False`, `heat_pump_power_w = 0.0`).
   - `EMERGENCY_BACKUP_RELAY` NC spring-return closes (`emergency_backup_relay_closed = True`), transferring the critical bus to island battery reserve (subject to BMS UVLO `battery_soc_pct >= 15.0%`).
5. **No auto-recovery:** Subsequent valid heartbeats (`kick_watchdog` or `step(..., send_heartbeat=True)`) MUST NOT clear `SAFE_STATE`; `kick_watchdog` returns `False`.
6. **Manual command rejection:** All `dispatch_manual_command(...)` calls MUST be rejected while latched in `SAFE_STATE`.
7. **`clear_faults()` isolation:** `PhysicsFaultSimulator.clear_faults()` MUST NOT clear a latched software `SAFE_STATE`.
8. **Exclusive recovery path:** ONLY `reset_safe_state("SEHG-HW-RESET-ACK", now_ms)` clears `SAFE_STATE`, and ONLY when `control_bus_voltage_v >= 18.0` AND `not bus_backpressure_active`.

---

## 6. Relay Coil Polarity, Brownout & BMS UVLO

### 6.1 Control-Bus Brownout Threshold (`REQ-PHY-001`)
- Relay coils require `control_bus_voltage_v >= 18.0` V to remain energized (nominal `24.0` V).
- Whenever `control_bus_voltage_v < 18.0` V (via `inject_fault("VOLTAGE_SAG", magnitude=...)` or `set_grid_and_pv(..., control_bus_voltage_v=...)`), ALL 3 relay coils MUST physically de-energize **immediately**.

### 6.2 `WALLBOX_RELAY` — Normally-Open / Fail-Open (`REQ-PHY-002`)
- Coil energized (`V >= 18.0 V` and commanded closed) => `wallbox_relay_closed = True`.
- Coil de-energized (`SAFE_STATE`, commanded open, or `V < 18.0 V`) => `wallbox_relay_closed = False` AND `wallbox_power_w = 0.0`.

### 6.3 `HEAT_PUMP_RELAY` — Normally-Open / Fail-Open (`REQ-PHY-003`)
- Coil energized (`V >= 18.0 V` and commanded closed) => `heat_pump_relay_closed = True`.
- Coil de-energized (`SAFE_STATE`, commanded open, or `V < 18.0 V`) => `heat_pump_relay_closed = False` AND `heat_pump_power_w = 0.0`.

### 6.4 `EMERGENCY_BACKUP_RELAY` — Normally-Closed / Fail-Closed (`REQ-PHY-004`)
- During healthy `NORMAL` (and `THROTTLED`) grid mode with `control_bus_voltage_v >= 18.0` V: coil is **energized**, holding the NC contact physically **OPEN** (`emergency_backup_relay_closed = False`), and the critical bus is powered by the main grid (`emergency_bus_powered = True`).
- When coil is **de-energized** (`SAFE_STATE` OR `control_bus_voltage_v < 18.0` V): spring-return NC contact physically **CLOSES** (`emergency_backup_relay_closed = True`), routing island battery reserve to the critical bus.
- Note: A hardware brownout (`control_bus_voltage_v < 18.0` V) physically de-energizes all coils and prevents `reset_safe_state` while `< 18.0` V, but does NOT by itself permanently weld or irreversibly latch software `SAFE_STATE` unless watchdog also tripped (see Explicit Assumptions).

### 6.5 BMS Under-Voltage Lockout / UVLO (`REQ-PHY-005`)
- Whenever `emergency_backup_relay_closed == True` (island backup mode):
  ```text
  emergency_bus_powered == (battery_soc_pct >= 15.0)
  ```
- Whenever `emergency_backup_relay_closed == False` (normal grid mode):
  ```text
  emergency_bus_powered == True
  ```

---

## 7. Bus Faults, Backpressure, Timeouts & Transactional Rollback

### 7.1 Consecutive CRC Error Threshold (`REQ-FLT-001`)
- `1` or `2` consecutive `CRC_ERROR` frames are absorbed via `consecutive_crc_errors` (`1` or `2`) with `bus_backpressure_active == False`.
- `>= 3` consecutive `CRC_ERROR` frames set `bus_backpressure_active = True`.
- While `bus_backpressure_active == True`, non-emergency bus writes MUST return a backpressure error.
- **Framing Note:** When `inject_fault("CRC_ERROR", count=k)` is injected (`k in {1, 2}`), the bus/HAL MUST NOT accidentally consume `k` frames and then silently reset `consecutive_crc_errors` back to `0` within the exact same fault-testing step before the caller can observe `consecutive_crc_errors == k` and `bus_backpressure_active == False` (Architecture must specify exact per-transaction/per-frame bus sequencing).

### 7.2 Bus Latency Spike / Driver Timeout (`REQ-FLT-002`)
- `inject_fault("LATENCY_SPIKE", duration_ms=d)` introduces simulated bus response latency of `d` ms.
- `d > 100` ms causes a driver timeout error. (`d <= 100` ms completes without timeout.)

### 7.3 Atomic Multi-Actuator Transactional Rollback (`REQ-FLT-003`)
If a bus backpressure error OR driver timeout error occurs during a multi-actuator control cycle:
1. **Atomically roll back** ALL actuators modified earlier in that cycle (power setpoints and relay states) to their exact pre-cycle state.
2. Transition `mode = "THROTTLED"` (provided `mode != "SAFE_STATE"`, as `SAFE_STATE` always dominates).
3. Record a non-null `last_error_code` (identifying backpressure or timeout).
4. Set `backpressure_cooldown_until_ms = now_ms + 5000`.

### 7.4 Throttled / Cooldown / Backpressure Ramp-Up Blocking (`REQ-FLT-004`)
While `now_ms < backpressure_cooldown_until_ms` OR `bus_backpressure_active == True`:
- **BLOCK** all upward power ramps (both automatic control-loop ramps and manual upward commands via `dispatch_manual_command`).
- **ALLOW** protective downward load shedding so `net_grid_import_w <= 11000.0 W` is guaranteed at all times.

### 7.5 Fault Recovery & Return to `"NORMAL"` (`REQ-FLT-005`)
- After `PhysicsFaultSimulator.clear_faults()`, the next clean bus communication clears `bus_backpressure_active = False` and `consecutive_crc_errors = 0`.
- Once ALL three conditions hold:
  1. `not bus_backpressure_active`
  2. `now_ms >= backpressure_cooldown_until_ms`
  3. `mode != "SAFE_STATE"`
  the gateway resumes `mode = "NORMAL"` and sets `backpressure_cooldown_until_ms = 0`.

---

## 8. Wallbox 1P/3P Atomic Switching & Contact-Bounce Interlock

### 8.1 Initial Wallbox State (`REQ-WBX-001`)
At initialization:
- `wallbox_phases = 1`
- `wallbox_power_w = 0.0`
- `wallbox_relay_closed = False`
- `phase_switch_in_progress = False`
- `contactor_welded = False`

### 8.2 Phase Power Envelopes & Hysteresis Deadband (`REQ-WBX-002`)
At nominal `230.0 V` per phase:
- **Off threshold:** Target `< 1380.0 W` => Wallbox OFF (`wallbox_power_w = 0.0`, `wallbox_relay_closed = False`).
- **1-Phase (`wallbox_phases == 1`):** `1380.0 W` (`6 A`) to `3680.0 W` (`16 A`).
- **Deadband (`3680.0 W < target < 4140.0 W`):** Capped at `3680.0 W` (1P) unless switching upward (i.e., if target `>= 4140.0 W`, initiate safe `1P -> 3P` transition; if already in 1P and target is in `(3680.0, 4140.0)`, stay in 1P at `3680.0 W`; if in 3P and target drops below `4140.0 W` while `>= 1380.0 W`, initiate safe `3P -> 1P` transition and serve `min(target, 3680.0)`).
- **3-Phase (`wallbox_phases == 3`):** `4140.0 W` (`3 × 6 A`) to `11000.0 W` (`~3 × 16 A`).

### 8.3 Contactor Welding Physical Plant Interlock (`REQ-WBX-003`)
In the physical plant / driver, attempting to switch `wallbox_phases` (`1 -> 3` or `3 -> 1`) while **ANY** of the following holds MUST permanently latch `contactor_welded = True`:
1. `wallbox_power_w > 0.0`
2. `wallbox_relay_closed == True`
3. `elapsed_zero_current_ms < 3000`
4. `CONTACT_BOUNCE` settling is still active (`contact_bounce_remaining_ms > 0`)

Once `contactor_welded == True`, `clear_faults()` MUST NOT clear it.

### 8.4 Mandatory Safe 3-Step Atomic Phase-Switch Protocol (`REQ-WBX-004`)
Whenever a phase change (`1 -> 3` or `3 -> 1`) is required:
1. **De-energize:** Command `wallbox_power_w = 0.0` and open `WALLBOX_RELAY` (`wallbox_relay_closed = False`). Start zero-current dwell timer.
2. **Hold Dead-Time & Bounce Interlock:** Set `phase_switch_in_progress = True` and hold `0.0 W` / relay open across control steps until **BOTH**:
   - `elapsed_zero_current_ms >= 3000` ms, **AND**
   - `CONTACT_BOUNCE` settling remaining == `0` ms.
3. **Toggle & Re-energize:** Toggle `wallbox_phases` (`1 <-> 3`), clear `phase_switch_in_progress = False`, and energize at the target power (respecting `ev_connected`, grid cap, `SAFE_STATE`, and `THROTTLED` ramp-up blocks).

---

## 9. Non-Functional, Determinism & Code Quality Requirements

### 9.1 Zero External Dependencies (`REQ-NFR-001`)
- `sehg_core` MUST use **Python 3.12+ standard library ONLY** at runtime.

### 9.2 Strict Clock & PRNG Determinism (`REQ-NFR-002`)
- NO `time.sleep()`, NO `time.monotonic()`, NO `time.time()`, NO wall-clock reads anywhere in `sehg_core`.
- All elapsed durations (watchdog `[20, 50]` ms, cooldown `5000` ms, phase-switch `3000` ms, rate-limit `1000` ms, contact bounce `duration_ms`, SoC integration `dt_ms`) MUST derive exclusively from caller-supplied `now_ms: int`.
- All pseudo-random noise MUST use an instance-local seeded RNG derived from `seed: int = 42`.

### 9.3 Strict Static Typing (`REQ-NFR-003`)
- Entire `sehg_core` package MUST pass `mypy --strict` with **0 errors** (full type annotations on all functions, methods, attributes, TypedDicts/dataclasses, and generics).

---

## 10. Requirements-to-Module Traceability Matrix

| Module Path | Assigned Requirements |
|---|---|
| `sehg_core/__init__.py` | `REQ-ARCH-002`, `REQ-HIL-001`, `REQ-NFR-001..003` |
| `sehg_core/application/core.py` | `REQ-HIL-003`, `REQ-APP-001..005`, `REQ-WDG-002..003`, `REQ-FLT-003..005`, `REQ-WBX-004` |
| `sehg_core/application/rules.py` | `REQ-APP-001..004`, `REQ-WBX-002`, `REQ-FLT-004` |
| `sehg_core/controller/router.py` | `REQ-ARCH-003`, `REQ-HIL-003` (manual cmd, idempotency, rate limit), `REQ-CTL-001..004`, `REQ-FLT-003..005`, `REQ-WBX-004` |
| `sehg_core/controller/watchdog.py` | `REQ-WDG-001..003`, `REQ-HIL-003` (`kick_watchdog`, `reset_safe_state`) |
| `sehg_core/driver/bus_hal.py` | `REQ-ARCH-003`, `REQ-CTL-001`, `REQ-CTL-004`, `REQ-PHY-001..005`, `REQ-FLT-001..002`, `REQ-WBX-001`, `REQ-WBX-003` |
| `sehg_core/driver/fault_sim.py` | `REQ-HIL-002`, `REQ-APP-005`, `REQ-CTL-004`, `REQ-PHY-001..005`, `REQ-FLT-001..002`, `REQ-FLT-005`, `REQ-WBX-001`, `REQ-WBX-003` |
