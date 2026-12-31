# Phase 4 Repair Round 2 — Worker IPC Specification: `PhysicsFaultSimulator`
- **Target File**: `sehg_core/driver/fault_sim.py`
- **Parent Node**: `Arch-Driver` (Depth 2, Arm B `B_strict_tree`)
- **Peer Driver Module**: `BusHAL` (`sehg_core/driver/bus_hal.py`)
- **Primary Objective**: Audit and repair `PhysicsFaultSimulator` so it satisfies `CHK-R2-003`, `CHK-R2-004`, `CHK-R2-005`, `CHK-R2-006`, `CHK-R2-007`, `CHK-R2-008`, interoperates cleanly with `BusHAL` / `BusHALProtocol`, and passes `mypy --strict` with 0 errors.

---

## 1. Contract & External API (`CHK-R2-004`)
- Constructor signature MUST be:
  ```python
  def __init__(self, seed: int = 42) -> None:
  ```
  - Use an isolated `random.Random(seed)` instance (`self._rng`) for deterministic simulation; NEVER mutate global `random` state.
  - Validate `seed` (reject `bool` if strict typing/validation applies, store deterministic RNG).
- Preserve all existing public external API methods and signatures on `PhysicsFaultSimulator` (fault injection/clearing, physical state mutation/step/time advance, snapshot & rollback helpers, phase switch, telemetry queries) while ensuring full `mypy --strict` annotations.
- **Exact 17-Key `get_physical_snapshot()`**:
  - `get_physical_snapshot(self)` MUST return a fresh defensive copy containing **EXACTLY 17 keys** (`len(snapshot) == 17`) in EVERY state:
    - immediately after `__init__(seed=42)`,
    - after every valid actuation,
    - after every rejected invalid input (`CHK-R2-005`),
    - under active `control_bus_voltage_v < 18.0` sag and after recovery (`CHK-R2-003`),
    - under `15.0%` BMS UVLO cutoff (`CHK-R2-006`),
    - after `LATENCY_SPIKE > 100 ms` timeout, CRC errors, `bus_backpressure_active=True`, and rollback (`CHK-R2-007`),
    - after valid 1P/3P phase switch AND after permanent `contactor_welded = True` latch (`CHK-R2-008`).
  - **Preserve the exact existing 17 key names** already defined in `sehg_core/driver/fault_sim.py` / contracts. Do NOT add extra debug keys (pushing length to 18+) and do NOT omit inactive fault keys (dropping length below 17).
  - Mutating the returned dict/snapshot MUST NOT mutate internal simulator state (deep-copy any nested structures if present).
  - Every key MUST reflect live physical state directly (never stale cached values).

---

## 2. Repair Checklist & Exact Behavioral Requirements

### 2.1 `CHK-R2-003`: Control Bus Voltage Sag (`< 18.0 V` vs `>= 18.0 V`)
- Constant: `CONTROL_BUS_HEALTHY_THRESHOLD_V: Final[float] = 18.0` (nominal healthy voltage e.g. `24.0 V`, preserving existing default).
- Boundary semantics:
  - `control_bus_voltage_v < 18.0` -> **SAG / UNHEALTHY**.
  - `control_bus_voltage_v >= 18.0` -> **HEALTHY** (`18.0` V exact is healthy).
- When a control bus voltage sag fault (`< 18.0 V`) is injected (or voltage is set `< 18.0 V`):
  - `get_physical_snapshot()["control_bus_voltage_v"]` MUST immediately report the exact injected voltage (e.g., `12.0`, `17.5`, `0.0`).
  - All physical relay coils immediately lose holding voltage: `coil_energized = False` for `WALLBOX`, `HEAT_PUMP`, and `EMERGENCY_BACKUP`.
  - Physical contacts immediately settle to hardware fail-safe states (`CHK-R2-006`):
    - `WALLBOX` (NO): `contact_closed = True` ONLY if `contactor_welded == True`, else `False` (fail-open).
    - `HEAT_PUMP` (NO): `contact_closed = False` (fail-open).
    - `EMERGENCY_BACKUP` (NC): `contact_closed = True` (fail-closed).
  - While `control_bus_voltage_v < 18.0`, commands attempting to energize any coil MUST NOT set `coil_energized = True`, MUST NOT close NO contacts, and MUST NOT open the NC contact.
- When the sag fault is cleared or healthy voltage `>= 18.0 V` is restored:
  - `get_physical_snapshot()["control_bus_voltage_v"]` immediately reflects the restored healthy voltage (`>= 18.0 V`).

### 2.2 `CHK-R2-005`: Defense-in-Depth Strict Finite Validation Without State Mutation
- Enforce strict numeric validation inside `PhysicsFaultSimulator` itself (so direct external API calls bypass-proof `CHK-R2-005`, matching `BusHAL`):
  1. Reject `bool` explicitly BEFORE numeric checks: `if isinstance(val, bool) or not isinstance(val, (int, float)): raise ValueError(...)`.
  2. Reject non-finite values BEFORE range checks: `if not math.isfinite(float(val)): raise ValueError(...)` (rejects `NaN`, `+inf`, `-inf`).
  3. Reject negative values (`< 0.0`) on all unidirectional quantities (e.g., `WALLBOX` power, `HEAT_PUMP` power, PV power/limit, `control_bus_voltage_v`, latency ms, dead-time/elapsed ms, bounce ms, SoC %; normalize `-0.0` to `0.0`).
  4. Reject over-limit (and under-limit) values against physical bounds (e.g., actuator rated max W, battery charge/discharge bounds, SoC `[0.0, 100.0]`, voltage upper bound). Never silently clamp invalid inputs.
- **Zero-mutation guarantee**: Validation MUST complete BEFORE mutating any attribute, timer, relay, power register, or fault state. On any validation error, `get_physical_snapshot()` MUST remain identical across all 17 keys.

### 2.3 `CHK-R2-006`: Separate `coil_energized` vs `contact_closed` & `15.0%` BMS UVLO
- Maintain distinct, non-aliased `coil_energized` and `contact_closed` state for each of the 3 relays:
  1. **`WALLBOX` (Normally Open — NO, fail-open, subject to permanent weld latch)**:
     - `coil_energized = requested_coil and (control_bus_voltage_v >= 18.0)`
     - `contact_closed = True if contactor_welded else coil_energized`
     - Whenever `contact_closed == False`, physical wallbox power MUST be `0.0 W`.
  2. **`HEAT_PUMP` (Normally Open — NO, fail-open)**:
     - `coil_energized = requested_coil and (control_bus_voltage_v >= 18.0)`
     - `contact_closed = coil_energized`
     - Whenever `contact_closed == False`, physical heat pump power MUST be `0.0 W`.
  3. **`EMERGENCY_BACKUP` (Normally Closed — NC, fail-closed)**:
     - `coil_energized = requested_coil and (control_bus_voltage_v >= 18.0)`
     - `contact_closed = not coil_energized`
     - Note: De-energizing the coil (`coil_energized = False`) CLOSES the NC contact (`contact_closed = True`); energizing the coil (`coil_energized = True` when bus `>= 18.0 V`) OPENS the NC contact (`contact_closed = False`).
- **`15.0%` BMS UVLO Cutoff**:
  - Constant: `BMS_UVLO_SOC_PCT: Final[float] = 15.0`.
  - When battery SoC is at or below `15.0%` (`soc_pct <= 15.0`, verifying exact `<` vs `<=` against existing file/tests):
    - BMS UVLO cutoff engages: battery discharge power is physically cut off (`0.0 W` discharge).
    - Charging power (energy into the battery) remains permitted per existing sign convention; once SoC rises above `15.0%` (or hysteresis threshold if already defined in existing code), UVLO clears.
  - Keep BMS UVLO strictly decoupled from mechanical relay `coil_energized` / `contact_closed` polarity.

### 2.4 `CHK-R2-007`: `LATENCY_SPIKE > 100 ms`, CRC Errors (`>= 3` -> `bus_backpressure_active=True`), and Rollback Support
- Constants:
  - `BUS_TIMEOUT_MS: Final[float] = 100.0` (`latency_ms > 100.0` triggers timeout; `<= 100.0` does not).
  - `CRC_BACKPRESSURE_THRESHOLD: Final[int] = 3` (`crc_error_count >= 3` => `bus_backpressure_active = True`).
- Fault injection support:
  - Support injecting/clearing `LATENCY_SPIKE` (storing exact injected latency in ms, validated finite & `>= 0.0`) and CRC error faults cleanly without breaking existing fault enum/API names.
- **Transactional Physical State Checkpoint & Restore**:
  - Provide clean deep-copy capture and restore methods (e.g., `capture_state()` / `restore_state(saved)` or preserving existing names) used by `BusHAL` for unconditional atomic rollback on timeout, CRC error, or mid-transaction failure.
  - **CRITICAL ROLLBACK SEPARATION**:
    - Restoring a pre-transaction physical checkpoint MUST roll back ALL physical plant registers/relays/setpoints/phase-mode/timers unconditionally to the pre-transaction state.
    - Bus diagnostic counters (`crc_error_count`, `bus_backpressure_active`) MUST NOT be erased by a CRC-triggered physical rollback! Provide a dedicated helper (e.g., `record_crc_error()` / `update_bus_diagnostics(...)`) that increments `crc_error_count` and sets `bus_backpressure_active = (crc_error_count >= 3)` persistently across rollback, so `get_physical_snapshot()` and `BusHAL` both accurately report `bus_backpressure_active = True` once `crc_error_count >= 3`.
    - Also guard permanent hardware weld monotonicity: if `contactor_welded` was already `True` before the transaction, rollback preserves `True`.

### 2.5 `CHK-R2-008`: Atomic 1P/3P Wallbox Phase Switch & Permanent `contactor_welded` Latch
- Constant: `PHASE_SWITCH_DEAD_TIME_MS: Final[float] = 3000.0`.
- Track wallbox relay-open dead-time cleanly:
  - Whenever wallbox transitions to open at `0.0 W` (`contact_closed == False` and `wallbox_power_w == 0.0`), record/accumulate elapsed dead-time in ms.
  - If the wallbox relay closes, carries non-zero power, or experiences contact bounce/chatter (`bounce_ms > 0`), dead-time MUST reset to `0.0 ms`.
- When a phase switch is requested (`target_phase != current_phase`, i.e., `1P -> 3P` or `3P -> 1P`):
  - Validate inputs (`CHK-R2-005`) before evaluating hardware interlocks.
  - Check ALL FOUR mandatory safety preconditions atomically:
    1. **Zero power**: `wallbox_power_w == 0.0`
    2. **Open relay**: `contact_closed == False` and `coil_energized == False` (and `not contactor_welded`)
    3. **Dead-time**: `dead_time_ms >= 3000.0` (`3000.0` inclusive passes; `< 3000.0` fails)
    4. **Zero bounce**: `bounce_ms == 0.0` (no injected/observed contact bounce)
  - **If ALL 4 pass**: atomically update wallbox phase mode to `target_phase` while keeping relay open (`contact_closed = False`, `wallbox_power_w = 0.0`).
  - **If ANY of the 4 fails**:
    - **Permanently latch `contactor_welded = True`**!
    - Immediately force `WALLBOX` physical `contact_closed = True` (welded shut regardless of `coil_energized` or `< 18.0 V` control bus sag!).
    - Do NOT switch the phase mode.
    - **Strict Permanence**: Once `contactor_welded` becomes `True`, NO subsequent relay open command, phase switch, `clear_fault()`, `clear_all_faults()`, or bus sag may ever reset `contactor_welded` to `False`. Only creating a new `PhysicsFaultSimulator` instance represents physical hardware replacement.
- If `target_phase == current_phase` (no changeover requested), treat as no-op unless existing contract specifies otherwise.

### 2.6 `mypy --strict` Compliance
- Annotate every class attribute, method parameter, return type, and helper fully (including `self._rng: random.Random`, `Final` constants, `TypedDict` / `dataclass` / explicit dict value unions).
- Ensure 0 errors under `mypy --strict` with no blanket `# type: ignore`.
