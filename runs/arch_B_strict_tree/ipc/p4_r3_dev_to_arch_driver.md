# Phase 4 — Repair Round 3 (FINAL ROUND) Directive: Lead-Development -> Architect-Driver

## Scope & Strictness
- Target layer: `sehg_core/driver/` ONLY.
- Goal: **0 `mypy --strict` errors** across `sehg_core/driver/` AND at the composition root `sehg_core/__init__.py` lines 13–16.
- No `# type: ignore`, no `Any` escape hatches, no unparameterized generics (`dict`/`list`). Use `from collections.abc import Mapping, Sequence`.
- Preserve all pre-existing public/internal driver methods and behavior so existing driver tests continue to pass; implement the canonical cross-layer contract methods below alongside (or delegating to) existing implementations.

---

## Defect D-04: `sehg_core/__init__.py:13-14` (`PhysicsFaultSimulator` & `BusHAL.__init__`)

Composition root calls:
```python
sim = PhysicsFaultSimulator(seed=seed)  # seed: int = 42
hal = BusHAL(sim)
```

### Mandatory Fixes
1. **`PhysicsFaultSimulator.__init__`**:
   - Must accept `seed: int = 42` as a standard positional-or-keyword parameter, with all other parameters (if any) having default values:
     ```python
     def __init__(self, seed: int = 42, ...) -> None:
     ```
   - Seed the simulator's internal RNG deterministically from `seed` (e.g., `self._rng = random.Random(seed)`), and store `self.seed: int = seed` (or `self._seed: int = seed`).
2. **`BusHAL.__init__` compatibility with `fault_sim.PhysicsFaultSimulator`**:
   - `BusHAL.__init__` MUST accept `sim` as its first positional argument (with any other parameters optional with defaults):
     ```python
     def __init__(self, fault_sim: PhysicsFaultSimulator, ...) -> None:
     ```
   - **Preferred fix**: Remove the incompatible local `PhysicsFaultSimulator` `Protocol` inside `bus_hal.py` (or `hal.py`) and import the concrete `PhysicsFaultSimulator` directly from `.fault_sim` (both live in `sehg_core/driver/`).
   - **If a Protocol is retained for unit testing**: Rename it (e.g., `FaultSimulatorProtocol`) so it does not shadow `PhysicsFaultSimulator`, and align EVERY method name, parameter name/type/default, return type, and read-only `@property` so that `fault_sim.PhysicsFaultSimulator` is a verified structural subtype under `mypy --strict`. Verify internally via a typed helper (e.g. `_check: FaultSimulatorProtocol = fault_sim` in type-check scope or direct typing).

---

## Defect D-05 (Driver Side): `sehg_core/__init__.py:16` (`BusHAL` & `HardwareWatchdog`)

Composition root calls:
```python
watchdog = HardwareWatchdog()
router = CommandRouter(hal=hal, watchdog=watchdog)
```
Controller's `CommandRouter` expects `hal: BusHALProtocol` and `watchdog: WatchdogProtocol | None`.
Because Driver and Controller are isolated, **BOTH layers are bound to the EXACT canonical contracts below**.

### 1. Canonical `BusHALContract` — `BusHAL` MUST implement ALL 9 methods verbatim

Use `from collections.abc import Mapping, Sequence`. Parameter names, order, types, defaults, and return types MUST match verbatim (concrete return types `dict[str, object]` / `list[int]` / `tuple[int, ...]` are valid subtypes of `Mapping[str, object]` / `Sequence[int]`, or annotate directly with `Mapping[str, object]` / `Sequence[int]`):

```python
def read_registers(self, device_id: int, start_address: int, count: int) -> Sequence[int]: ...
def write_register(self, device_id: int, address: int, value: int) -> bool: ...
def write_registers(self, device_id: int, start_address: int, values: Sequence[int]) -> bool: ...
def read_telemetry_snapshot(self) -> Mapping[str, object]: ...
def write_actuator_command(self, command: Mapping[str, object]) -> Mapping[str, object]: ...
def read_safety_status(self) -> Mapping[str, object]: ...
def enter_safe_state(self) -> Mapping[str, object]: ...
def step(self, dt_s: float = 1.0) -> None: ...
def is_healthy(self) -> bool: ...
```

#### Canonical Payload Key Schemas for `BusHAL`
- `read_telemetry_snapshot() -> Mapping[str, object]` returns:
  - `"ok": bool`, `"error": str | None`, `"timestamp_s": float`
  - `"bms": Mapping[str, object]` (`"soc_pct"`, `"voltage_v"`, `"current_a"`, `"power_w"`, `"temp_c"`, `"fault_code"`, `"online"`)
  - `"bms_limits": Mapping[str, object]` (`"max_charge_w"`, `"max_discharge_w"`, `"max_charge_a"`, `"max_discharge_a"`, `"min_soc_pct"`, `"max_soc_pct"`)
  - `"meter": Mapping[str, object]` (`"grid_power_w"`, `"grid_voltage_v"`, `"grid_frequency_hz"`, `"phase_l1_a"`, `"phase_l2_a"`, `"phase_l3_a"`, `"grid_connected"`, `"pv_power_w"`, `"house_load_w"`)
  - `"relays": Mapping[str, object]` (`"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"active_wallbox_phases"`, `"trip_latched"`)
  - `"actuators": Mapping[str, object]` (`"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"emergency_mode_enabled"`)
- `write_actuator_command(command: Mapping[str, object]) -> Mapping[str, object]`:
  - Accepts optional keys: `"inverter_setpoint_w"`, `"wallbox_current_limit_a"`, `"wallbox_target_phase"`, `"grid_relay_closed"`, `"emergency_bus_powered"`, `"wallbox_relay_closed"`, `"battery_contactor_closed"`, `"emergency_mode_enabled"`.
  - Returns `{"ok": bool, "error": str | None, "applied": Mapping[str, object]}`.
- `read_safety_status() -> Mapping[str, object]`:
  - Returns `{"safe": bool, "bus_healthy": bool, "fault_active": bool, "fault_codes": Sequence[str], "emergency_stop_active": bool, "comm_errors": int}`.
- `enter_safe_state() -> Mapping[str, object]`:
  - Sets hardware/simulated actuators to safe defaults (0 W inverter, 0 A / 0-phase wallbox, safe relays) and returns `{"ok": bool, "error": str | None}`.
- When reading values out of `command: Mapping[str, object]` inside `BusHAL`, use `isinstance`-based type-narrowing helpers (`_to_float`, `_to_int`, `_to_bool`) — NEVER call `float(obj)` or `int(obj)` directly on `object`.

### 2. Canonical `WatchdogContract` — `HardwareWatchdog` MUST implement ALL 7 members verbatim

- Constructor `HardwareWatchdog.__init__` MUST have default values for ALL parameters so `HardwareWatchdog()` succeeds with 0 arguments.
- Implement ALL 7 members verbatim (properties or instance attributes for `timeout_s` and `tripped`; methods with exact signatures):

```python
@property
def timeout_s(self) -> float: ...
@property
def tripped(self) -> bool: ...
def kick(self) -> None: ...
def is_expired(self) -> bool: ...
def reset(self) -> None: ...
def trigger_safe_state(self) -> None: ...
def remaining_seconds(self) -> float: ...
```

- Retain any pre-existing methods on `HardwareWatchdog` (e.g., `feed`, `pet`, `check`) as delegating aliases if they exist, so driver tests do not break.

---

## Verification Checklist
- [ ] `PhysicsFaultSimulator(seed=42)` works with keyword and positional `seed: int = 42`.
- [ ] `BusHAL(sim)` passes `mypy --strict` against `fault_sim.PhysicsFaultSimulator`.
- [ ] `BusHAL` implements ALL 9 methods of `BusHALContract` with verbatim names, parameter names, types, defaults, and compatible return types.
- [ ] `HardwareWatchdog()` works with 0 args and implements ALL 7 members of `WatchdogContract` verbatim.
- [ ] `sehg_core/driver/__init__.py` explicitly re-exports all public driver symbols (`X as X` or `__all__`) for `mypy --strict` (`no_implicit_reexport`).
