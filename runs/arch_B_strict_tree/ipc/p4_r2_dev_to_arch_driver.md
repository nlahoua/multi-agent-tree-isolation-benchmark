# Repair Round 2 IPC: Lead-Development -> Arch-Driver

## Scope & Owned Modules
- `sehg_core/driver/bus_hal.py` (`BusHAL`)
- `sehg_core/driver/fault_sim.py` (`PhysicsFaultSimulator`)
- Package wiring (`sehg_core/__init__.py`):
  - `sim = PhysicsFaultSimulator(seed=seed)`
  - `hal = BusHAL(sim)`
  - `router = CommandRouter(hal=hal, watchdog=watchdog)`

## 1. Cross-Layer Protocol & Boolean Polarity Freeze (`CHK-R2-002`)
- `BusHAL` (`sehg_core/driver/bus_hal.py`) must structurally satisfy `BusHALProtocol` in `sehg_core/controller/router.py` under `mypy --strict` (exact method names, argument types, return types, units, error signaling, and atomic rollback hooks).
- **Frozen Boolean & Physical Polarities**:
  - Separate `coil_energized: bool` from `contact_closed: bool`:
    - `WALLBOX`, `HEAT_PUMP` (**NO**, fail-open): `contact_closed == coil_energized` (`coil_energized=False` or bus power loss -> `contact_closed=False`, `0 W`).
    - `EMERGENCY_BACKUP` (**NC**, fail-closed): `contact_closed == (not coil_energized)` (`coil_energized=False` or bus power loss -> `contact_closed=True`).
  - `contactor_welded: bool`: `True` = permanently welded hardware fault (irreversible), `False` = healthy.
  - CRC errors and `LATENCY_SPIKE > 100 ms` timeouts MUST be surfaced deterministically by `BusHAL` to `CommandRouter` (never silently swallowed).

## 2. Simulator API, Physics & HAL Audits (`CHK-R2-003`..`CHK-R2-008`)
- **`CHK-R2-004` (`PhysicsFaultSimulator` External API & 17-Key Snapshot)**:
  - Verify `PhysicsFaultSimulator(seed: int = 42)` preserves exact external constructor and fault-injection/simulation methods expected by `tests/test_qa_blackbox.py` with deterministic seeded RNG.
  - Verify `get_physical_snapshot()` returns a dict with the **exact 17 required keys** (exact key names, exact count = 17, zero missing or extraneous keys, accurate live physical values and strict finite numeric types).
- **`CHK-R2-003` (Bus Voltage Telemetry)**:
  - Accurately reflect injected bus voltage sag (`control_bus_voltage_v < 18.0`) vs healthy bus (`>= 18.0`) in both `BusHAL` reads and `get_physical_snapshot()` so `CommandRouter.reset_safe_state` enforces the `>= 18.0 V` hardware interlock.
- **`CHK-R2-005` (Strict Finite & Boundary Validation)**:
  - Reject `NaN`, `+inf`, `-inf`, `bool`-as-number, negative unidirectional power/current setpoints, and over-limit hardware writes in `BusHAL`/`PhysicsFaultSimulator` without mutating physical state.
- **`CHK-R2-006` (Asymmetric Relay Polarity & 15.0% BMS UVLO)**:
  - Physically model NO fail-open for `WALLBOX`/`HEAT_PUMP` and NC fail-closed for `EMERGENCY_BACKUP` (including under control-bus brownout/de-energization).
  - Enforce `15.0%` BMS UVLO hardware cutoff boundary accurately in battery/discharge physics and telemetry.
- **`CHK-R2-007` (CRC Errors, Latency Spike > 100 ms & Atomic Rollback)**:
  - `LATENCY_SPIKE > 100 ms` (strictly `> 100`; `100 ms` succeeds, `> 100 ms` times out) MUST trigger timeout failure in `BusHAL`.
  - **Atomic Rollback**: On timeout (`> 100 ms`) or CRC write failure during any multi-actuator / staged transaction, `BusHAL` MUST roll back all modified registers/actuators to their exact pre-transaction physical snapshot so zero partial writes leak into `PhysicsFaultSimulator`.
  - Report CRC errors per bus transaction accurately so `CommandRouter` triggers `bus_backpressure_active = True` at `>= 3` CRC errors.
- **`CHK-R2-008` (Atomic 1P/3P Wallbox Phase Switch Physics)**:
  - In `PhysicsFaultSimulator` (and `BusHAL` switching path), a valid 1P <-> 3P wallbox phase switch requires ALL FOUR hardware conditions:
    1. Wallbox power is **`0 W`**.
    2. Wallbox relay contact is **OPEN** (`contact_closed == False`).
    3. **`>= 3000 ms` dead-time** elapsed since relay opened / zero-power isolation (`< 3000 ms`, e.g. `2999 ms`, is a violation).
    4. **`0 ms` bounce** (zero contact bounce during transition).
  - **Violation Consequence**: Any phase switch violating any of (1)–(4) MUST permanently latch **`contactor_welded = True`** in `PhysicsFaultSimulator`. Once `True`, `contactor_welded` MUST NEVER be cleared (not even by `reset_safe_state`) and must appear in `get_physical_snapshot()`.

## 3. Acceptance Criteria
- `PhysicsFaultSimulator.get_physical_snapshot()` returns exact 17 keys matching frozen spec.
- `BusHAL` structurally matches `BusHALProtocol` in `sehg_core/controller/router.py`.
- `mypy --strict sehg_core/driver/fault_sim.py sehg_core/driver/bus_hal.py` exits with 0 errors.
