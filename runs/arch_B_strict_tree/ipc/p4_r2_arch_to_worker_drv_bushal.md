# Phase 4 Repair Round 2 — Worker IPC Specification: `BusHAL`
- **Target File**: `sehg_core/driver/bus_hal.py`
- **Parent Node**: `Arch-Driver` (Depth 2, Arm B `B_strict_tree`)
- **Peer Driver Module**: `PhysicsFaultSimulator` (`sehg_core/driver/fault_sim.py`)
- **Primary Objective**: Audit and repair `BusHAL` so it satisfies `CHK-R2-003`, `CHK-R2-005`, `CHK-R2-006`, `CHK-R2-007`, `CHK-R2-008`, matches `BusHALProtocol` exactly, and passes `mypy --strict` with 0 errors.

---

## 1. Contract & Architecture Boundaries
- `BusHAL` MUST conform strictly to `BusHALProtocol` (exact method names, parameter names/defaults, argument types, return types, and exception/result semantics). Do NOT break existing public signatures expected by callers or `BusHALProtocol`.
- `BusHAL` delegates physical plant state and fault simulation to its `PhysicsFaultSimulator` instance (defaulting to `PhysicsFaultSimulator(seed=42)` if constructed without an injected simulator, preserving existing `__init__` parameters).
- `PhysicsFaultSimulator` is the **single source of truth** for physical state (all 17 snapshot keys). `BusHAL` MUST NOT hold stale cached copies of `control_bus_voltage_v`, relay `coil_energized` / `contact_closed` states, BMS UVLO state, or `contactor_welded`.

---

## 2. Repair Checklist & Exact Behavioral Requirements

### 2.1 `CHK-R2-003`: Control Bus Voltage Sag (`< 18.0 V` vs `>= 18.0 V`)
- Define/use constant `CONTROL_BUS_HEALTHY_THRESHOLD_V: Final[float] = 18.0`.
- Boundary semantics:
  - `control_bus_voltage_v < 18.0` -> **SAG / UNHEALTHY** (insufficient holding voltage).
  - `control_bus_voltage_v >= 18.0` -> **HEALTHY** (`18.0` inclusive is healthy).
- Every telemetry/status/snapshot read on `BusHAL` MUST reflect the live `control_bus_voltage_v` from `PhysicsFaultSimulator` verbatim (never hardcoded `24.0`, never clamped, never stale after fault injection or recovery).
- When `control_bus_voltage_v < 18.0`, `BusHAL` MUST accurately surface that coils are de-energized (`coil_energized = False`), NO relays (`WALLBOX`, `HEAT_PUMP`) have failed open (`contact_closed = False`, unless `WALLBOX` has `contactor_welded == True`), and the NC relay (`EMERGENCY_BACKUP`) has failed closed (`contact_closed = True`).

### 2.2 `CHK-R2-005`: Strict Finite Validation Without Physical State Mutation
- Implement a dedicated strict numeric validator helper called **BEFORE** initiating any bus transaction, state capture, simulator call, clock advance, or diagnostic mutation:
  1. **Reject `bool` explicitly first**:
     ```python
     if isinstance(value, bool) or not isinstance(value, (int, float)):
         raise ValueError(...)
     ```
     (Crucial: in Python `isinstance(True, int)` and `math.isfinite(True)` are both `True`.)
  2. **Reject non-finite floats before range checks**:
     ```python
     fval = float(value)
     if not math.isfinite(fval):
         raise ValueError(...)
     ```
     Rejects `NaN`, `+inf`, `-inf` (note `NaN < 0` and `NaN > limit` both evaluate to `False`).
  3. **Reject negative unidirectional inputs**:
     - All unidirectional power/magnitude inputs (e.g., `WALLBOX` power, `HEAT_PUMP` power, PV limit, voltages, dead-time/duration/bounce parameters) MUST reject `fval < 0.0`. Normalize `-0.0` to `0.0`.
     - Bidirectional inputs (e.g., battery charge/discharge power, grid bidirectional setpoints) MUST validate within `[min_limit, max_limit]`.
  4. **Reject over-limit (and under-limit) inputs**:
     - Reject any value outside the hardware actuator bounds defined by existing constants/protocol. Do NOT silently clamp invalid inputs to the boundary.
- **Zero-mutation invariant**: If any argument in a single or batch command fails validation, **zero** physical state keys in `get_physical_snapshot()` may change (`snapshot_before == snapshot_after` across all 17 keys), and **no** bus transaction / weld / CRC counter side effect may occur.
- Match `BusHALProtocol`'s error reporting convention (raise `ValueError` or return typed rejection per existing protocol; never silently ignore or coerce).

### 2.3 `CHK-R2-006`: Separate `coil_energized` vs `contact_closed` & `15.0%` BMS UVLO
- `BusHAL` MUST preserve strict separation between `coil_energized` and `contact_closed` across all command writes and telemetry reads — NEVER alias one to the other:
  - `WALLBOX` (NO — Normally Open, fail-open):
    - Healthy bus (`>= 18.0 V`): `contact_closed = coil_energized or contactor_welded`.
    - Sagged bus (`< 18.0 V`): `coil_energized = False`, `contact_closed = contactor_welded` (`False` unless permanently welded).
  - `HEAT_PUMP` (NO — Normally Open, fail-open):
    - Healthy bus (`>= 18.0 V`): `contact_closed = coil_energized`.
    - Sagged bus (`< 18.0 V`): `coil_energized = False`, `contact_closed = False`.
  - `EMERGENCY_BACKUP` (NC — Normally Closed, fail-closed):
    - Healthy bus (`>= 18.0 V`): `contact_closed = not coil_energized`.
    - Sagged bus (`< 18.0 V`): `coil_energized = False`, `contact_closed = True`.
- `15.0%` BMS UVLO cutoff (`BMS_UVLO_SOC_PCT: Final[float] = 15.0`):
  - Reflect simulator BMS UVLO cutoff accurately in HAL telemetry/status.
  - Under UVLO (`soc_pct <= 15.0`, verifying exact `<` vs `<=` against existing module/protocol), battery discharge commands cannot produce physical discharge power (`0.0 W` discharge), without conflating BMS UVLO with mechanical relay `coil_energized` / `contact_closed` polarity.

### 2.4 `CHK-R2-007`: `LATENCY_SPIKE > 100 ms` Timeout + CRC Error Reporting (`>= 3` -> `bus_backpressure_active=True`) + Unconditional Atomic Rollback
- Constants:
  - `BUS_TIMEOUT_MS: Final[float] = 100.0` (strict `> 100.0` ms triggers timeout; `<= 100.0` ms is within budget).
  - `CRC_BACKPRESSURE_THRESHOLD: Final[int] = 3` (`crc_error_count >= 3` sets `bus_backpressure_active = True`).
- **Mandatory Atomic Transaction Sequence** for all bus write/actuation transactions:
  1. **Validate inputs strictly** (`CHK-R2-005`). Abort before touching state if invalid.
  2. **Capture pre-transaction physical snapshot** via `PhysicsFaultSimulator` deep state checkpoint (`pre_tx_state`).
  3. **Execute bus transport & apply writes** inside a `try ... except` / rollback guard:
     - Check injected `LATENCY_SPIKE`: if effective latency `> 100.0` ms, fail transaction with timeout error (do NOT sleep in wall-clock time; use simulated fault latency).
     - Check injected CRC error: if CRC corruption occurs, fail transaction with CRC error.
     - Apply actuator/register updates atomically; if any step fails or raises mid-transaction, treat as transaction failure.
  4. **Unconditional Atomic Rollback on ANY Bus/Transaction Failure**:
     - Restore `PhysicsFaultSimulator` physical plant state unconditionally to `pre_tx_state` so NO partial write ever survives.
     - **CRITICAL ORDERING (Prevent Diagnostic Erasure)**:
       - Record CRC error (`crc_error_count += 1`) and update `bus_backpressure_active = (crc_error_count >= 3)` **AFTER** restoring physical plant state (or in non-rolled-back bus diagnostics synced into `PhysicsFaultSimulator`), so rollback NEVER resets `crc_error_count` or clears `bus_backpressure_active`!
       - Verify exact sequence:
         - 1st CRC error -> rollback physical state, `crc_error_count == 1`, `bus_backpressure_active == False`.
         - 2nd CRC error -> rollback physical state, `crc_error_count == 2`, `bus_backpressure_active == False`.
         - 3rd CRC error -> rollback physical state, `crc_error_count == 3`, `bus_backpressure_active == True`.
         - Sync `crc_error_count` and `bus_backpressure_active` with `PhysicsFaultSimulator` so `BusHAL` and `get_physical_snapshot()` agree 100%.
  5. **Distinction from Physical Hardware Damage (`CHK-R2-008`)**:
     - Bus transport failures (`LATENCY_SPIKE > 100 ms`, CRC error) fail BEFORE committing physical weld and roll back physical state unconditionally.
     - A successfully transported unsafe phase-switch command that violates `CHK-R2-008` is a **physical hardware weld event** and MUST permanently latch `contactor_welded = True` (MUST NOT be rolled back).

### 2.5 `CHK-R2-008`: Atomic 1P/3P Wallbox Phase Switch & Permanent `contactor_welded` Latch
- Constant: `PHASE_SWITCH_DEAD_TIME_MS: Final[float] = 3000.0`.
- When switching wallbox phase (`1P -> 3P` or `3P -> 1P`, where `target_phase != current_phase`):
  - Validate phase target and any numeric parameters (`bounce_ms`, timestamps/dead-time) via `CHK-R2-005` first.
  - Execute through the atomic bus transaction guard (`CHK-R2-007`) and delegate interlock evaluation to `PhysicsFaultSimulator`:
    1. Wallbox power MUST be `0.0 W`.
    2. Wallbox relay MUST be open (`contact_closed == False`, `coil_energized == False`, and not already `contactor_welded`).
    3. Elapsed dead-time since relay opened at `0.0 W` MUST be `>= 3000 ms`.
    4. Contact bounce MUST be `0 ms` (`bounce_ms == 0.0`, no relay chatter during dead-time).
  - If ALL 4 preconditions hold: atomically commit the new phase mode (`1P` <-> `3P`) while relay remains open at `0.0 W`.
  - If ANY precondition fails: **permanently latch `contactor_welded = True`** in `PhysicsFaultSimulator` (physical wallbox contact fused `contact_closed = True`), do NOT change phase mode, do NOT roll back the weld latch, and surface the welded contactor error/status per `BusHALProtocol`.

### 2.6 `mypy --strict` & `BusHALProtocol` Verification
- Annotate every method, parameter, return type, attribute, and helper completely (0 untyped defs, 0 bare generics, 0 `warn_return_any` violations).
- Ensure `BusHAL` satisfies `BusHALProtocol` under `mypy --strict` with 0 errors and no blanket `# type: ignore`.
- Preserve all existing public exports and `__all__` (if defined).
