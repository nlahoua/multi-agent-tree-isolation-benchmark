# Phase 3 Development Worker Dispatch Plan (`Lead-Development`)

## 1. Scaffolding Delivered
- `sehg_core/__init__.py` — top-level factory `create_sehg_system(seed: int = 42)` and public exports (`create_sehg_system`, `SEHGGateway`, `PhysicsFaultSimulator`).
- `sehg_core/application/__init__.py` — re-exports confirmed public Application API from `.core`.
- `sehg_core/controller/__init__.py` — re-exports `HardwareWatchdog` from `.watchdog` and all 16 router/DTO/protocol symbols from `.router`.
- `sehg_core/driver/__init__.py` — re-exports `PhysicsFaultSimulator` from `.fault_sim` and `BusHAL` plus 8 register/result DTOs from `.bus_hal` via explicit `__all__`.

## 2. Phase 3 Worker Launch Checklist

All 6 implementation workers can be dispatched in parallel under strict spec-driven isolation once the orchestrator confirms the cross-layer contracts below.

### Driver Layer
- [ ] **`Worker-Drv-FaultSim`** -> `sehg_core/driver/fault_sim.py`
  - Must expose `PhysicsFaultSimulator` supporting `PhysicsFaultSimulator(seed=seed)` (default `seed: int = 42`).
  - Must NOT import from `sehg_core.controller`, `sehg_core.application`, or top-level `sehg_core`.
- [ ] **`Worker-Drv-BusHAL`** -> `sehg_core/driver/bus_hal.py`
  - Must expose `BusHAL` accepting `sim` as first positional argument (`BusHAL(sim)`).
  - Must define (or re-export) all 8 DTOs required by `sehg_core/driver/__init__.py`: `MeterRegisters`, `BMSRegisters`, `RelayStatusRegisters`, `BMSLimitsRegisters`, `ActuatorRegisterSnapshot`, `BusTelemetryResult`, `BusSafetyStatusResult`, `BusWriteResult`.
  - Must satisfy `BusHALProtocol` expected by `sehg_core/controller/router.py`.

### Controller Layer
- [ ] **`Worker-Ctrl-Watchdog`** -> `sehg_core/controller/watchdog.py`
  - Must expose `HardwareWatchdog` supporting zero-argument instantiation (`HardwareWatchdog()`).
  - Must NOT import from `sehg_core.driver`, `sehg_core.application`, or top-level `sehg_core`.
- [ ] **`Worker-Ctrl-Router`** -> `sehg_core/controller/router.py`
  - Must expose `CommandRouter` supporting keyword arguments `CommandRouter(hal=hal, watchdog=watchdog)`.
  - Must export all 16 symbols re-exported in `sehg_core/controller/__init__.py`: `ActuatorRegisterSnapshot`, `BMSLimitsRegisters`, `BMSRegisters`, `BusHALProtocol`, `BusSafetyStatusResult`, `BusTelemetryResult`, `BusWriteResult`, `CommandRouter`, `ControllerApplyResult`, `ControllerMode`, `ControllerStatus`, `ControllerTelemetry`, `ControllerTelemetryResult`, `ManualCommandResult`, `MeterRegisters`, `RelayStatusRegisters`.
  - Must honor `ControllerTelemetry` fields (`max_charge_w`, `max_discharge_w`, `capacity_wh`, `soc_pct`), `ControllerStatus` fields (`mode`, `watchdog_tripped`, `watchdog_trip_reason`, `last_error_code`, `backpressure_cooldown_until_ms`), and lowercase manual target strings (`"wallbox"`, `"heat_pump"`, `"battery"`).

### Application Layer
- [ ] **`Worker-App-Rules`** -> `sehg_core/application/rules.py`
  - Implement pure application rule/arbitration logic using the `+` = charge, `-` = discharge battery sign convention.
  - Must NOT import from `sehg_core.controller`, `sehg_core.driver`, or top-level `sehg_core`.
- [ ] **`Worker-App-Core`** -> `sehg_core/application/core.py`
  - Must expose `SEHGGateway` supporting keyword argument `SEHGGateway(router=router)`.
  - Must export `CommandRouterProtocol`, `ControllerTelemetry`, `ControllerTelemetryResult`, `ControllerApplyResult`, `ManualCommandResult`, `ControllerStatus`, `SEHGGateway`.
  - Must consume `CommandRouter` strictly through structural typing (`CommandRouterProtocol`) rather than `isinstance` checks against local DTO classes.

## 3. Cross-Layer Alignment Risks Identified From Summaries

1. **Duplicated DTO Definitions Across Layer Boundaries (Nominal vs. Structural Typing Risk)**
   - Both `application/core.py` and `controller/router.py` define `ControllerTelemetry`, `ControllerTelemetryResult`, `ControllerApplyResult`, `ManualCommandResult`, and `ControllerStatus`.
   - Both `controller/router.py` and `driver/bus_hal.py` define/export `ActuatorRegisterSnapshot`, `BMSLimitsRegisters`, `BMSRegisters`, `BusSafetyStatusResult`, `BusTelemetryResult`, `BusWriteResult`, `MeterRegisters`, and `RelayStatusRegisters`.
   - **Risk**: At runtime (`create_sehg_system`), `SEHGGateway` receives DTO instances constructed by `CommandRouter`, and `CommandRouter` receives DTO instances constructed by `BusHAL`. Any `isinstance(x, LocalDTO)` check, enum identity comparison (e.g., `status.mode == ControllerMode.AUTO` if Application compares against a string or separate enum), or field-name/type drift will fail at integration time.
   - **Mitigation**: Enforce identical field names/types/units across paired layer specs, use `str` or `StrEnum`/compatible values for `ControllerStatus.mode` and error codes, and avoid nominal `isinstance` checks across layer boundaries.

2. **Battery Sign Convention Propagated Only in Application Summary**
   - `p2_arch_application_summary.md` specifies `+` = charge, `-` = discharge, whereas the Controller and Driver summaries do not mention sign convention.
   - **Risk**: If Controller (`router.py`) or Driver (`bus_hal.py` / `fault_sim.py`) adopts `+` = discharge (or double-negates during register encoding), battery power dispatch and SoC integration will be inverted. Also verify whether `max_charge_w` and `max_discharge_w` in `ControllerTelemetry` are strictly non-negative magnitudes.

3. **Manual Target String Normalization Across Application <-> Controller**
   - Controller specifies lowercase manual target strings: `"wallbox"`, `"heat_pump"`, `"battery"`.
   - **Risk**: Application could pass uppercase strings, hyphenated names (`"heat-pump"`), or enum objects unless both specs lock the exact lowercase string literals.

4. **DTO Source Module Ambiguity Inside Driver Package**
   - `p2_arch_driver_summary.md` lists 10 exports for `sehg_core/driver/__init__.py` without stating whether the 8 register/result types live in `bus_hal.py` or `fault_sim.py`.
   - **Risk**: `sehg_core/driver/__init__.py` imports all 8 DTOs from `.bus_hal` (and `PhysicsFaultSimulator` from `.fault_sim`). If `Worker-Drv-FaultSim` defines any register dataclass without `Worker-Drv-BusHAL` importing/re-exporting it in `bus_hal.py`, `import sehg_core` will fail with `ImportError`.

5. **Exact Field Alignment for `ControllerTelemetry` & `ControllerStatus`**
   - Controller notes exact names: `max_charge_w`, `max_discharge_w`, `capacity_wh`, `soc_pct` on `ControllerTelemetry`, and `mode`, `watchdog_tripped`, `watchdog_trip_reason`, `last_error_code`, `backpressure_cooldown_until_ms` on `ControllerStatus`.
   - **Risk**: Application (`core.py` / `rules.py`) could assume alternate field names (e.g., `soc`, `capacity_kwh`, `watchdog_active`) or seconds instead of milliseconds for cooldown/timestamps.

6. **Constructor Signatures Wired in `sehg_core/__init__.py`**
   - `create_sehg_system(seed: int = 42)` rigidly calls `PhysicsFaultSimulator(seed=seed)`, `BusHAL(sim)`, `HardwareWatchdog()`, `CommandRouter(hal=hal, watchdog=watchdog)`, and `SEHGGateway(router=router)`.
   - **Risk**: Any parameter rename (e.g., `bus_hal=` vs `hal=`) or required argument without default in `HardwareWatchdog.__init__` will break system wiring immediately.

7. **Timebase & Monotonicity Alignment Across Driver / Watchdog / Router**
   - `backpressure_cooldown_until_ms` indicates millisecond timestamps in Controller.
   - **Risk**: Mixing wall-clock `time.time()`, `time.monotonic()`, and deterministic simulator-step clocks across `PhysicsFaultSimulator`, `HardwareWatchdog`, and `CommandRouter` could cause flaky cooldowns or spurious watchdog trips under seeded tests (`seed=42`).

8. **Eager Imports & Circular Dependency Risk**
   - Because `sehg_core/__init__.py` and all three subpackage `__init__.py` files eagerly import concrete classes, any leaf module importing `sehg_core` (or importing across sibling layers) risks circular import failures.

## 4. Post-Phase-3 Integration Verification Gates
1. `python -c "import sehg_core; import sehg_core.application; import sehg_core.controller; import sehg_core.driver"` exits 0.
2. Verify `__all__` completeness on all 4 packages matches the architecture summaries.
3. Verify `gateway, sim = sehg_core.create_sehg_system(seed=42)` succeeds and returns `(SEHGGateway, PhysicsFaultSimulator)`.
4. Verify cross-layer field & sign-convention consistency between `SEHGGateway`, `CommandRouter`, `BusHAL`, and `PhysicsFaultSimulator`.
