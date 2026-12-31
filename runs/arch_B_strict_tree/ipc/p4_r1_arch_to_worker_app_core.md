# Phase 4 Repair Round 1 — Patch Specification for `Worker-App-Core`

- **From**: `Arch-Application` (`tree_depth = 2`)
- **To**: `Worker-App-Core` (`tree_depth = 3`)
- **Target File**: `sehg_core/application/core.py` (ONLY modify this file)
- **Defects Addressed**: `QA-R1-APP-001`, `QA-R1-WIRE-002`
- **Strict Constraints**:
  - Maintain strict layer isolation: DO NOT import from `sehg_core.controller` or `sehg_core.driver`. Communicate exclusively through `CommandRouterProtocol`.
  - Pass `mypy --strict` with zero errors and zero `# type: ignore` suppressions.
  - Keep `SEHGGateway.__init__(self, router: CommandRouterProtocol, ...)` callable as `SEHGGateway(router)` (any additional configuration parameters MUST be optional with safe defaults).

---

## 1. Fix `QA-R1-APP-001` — Replace ALL 11 Dict Subscript Accesses on `LoadRuleDecision`

`sehg_core/application/rules.py` defines `@dataclass class LoadRuleDecision` (NOT a `dict` or `TypedDict`) with the following 9 dataclass attributes:

| Old Dict Subscript (REMOVE ALL) | New Dataclass Attribute Access (USE EVERYWHERE) |
|---|---|
| `decision["heat_pump_w"]` | `decision.heat_pump_w` |
| `decision["heat_pump_relay"]` | `decision.heat_pump_relay` |
| `decision["wallbox_w"]` | `decision.wallbox_w` |
| `decision["wallbox_relay"]` | `decision.wallbox_relay` |
| `decision["wallbox_target_phase"]` | `decision.wallbox_target_phase` |
| `decision["battery_w"]` | `decision.battery_w` |
| `decision["avail_charge_w"]` | `decision.avail_charge_w` |
| `decision["avail_discharge_w"]` | `decision.avail_discharge_w` |
| `decision["mandatory_load_w"]` | `decision.mandatory_load_w` |

### Required Actions
1. Audit every occurrence of the `LoadRuleDecision` variable in `sehg_core/application/core.py` and replace **all 11** subscript accesses (`decision["..."]` / `.get("...")`) with direct attribute accesses (`decision.<field>`). Confirm **0** remaining subscript accesses on `LoadRuleDecision`.
2. Explicitly annotate the decision variable as `LoadRuleDecision` (imported from `sehg_core.application.rules` / `.rules`) so `mypy --strict` enforces attribute access statically.
3. For phase-switch forwarding to `apply_setpoints(...)`:
   - Compare `decision.wallbox_target_phase` against the current active phases (`telemetry["wallbox_phases"]`).
   - Compute:
     ```python
     wallbox_phase_switch: Optional[int] = (
         decision.wallbox_target_phase
         if decision.wallbox_target_phase != telemetry["wallbox_phases"]
         else None
     )
     ```
     (Handles both `int` and `Optional[int]` cleanly under `mypy --strict`: if `decision.wallbox_target_phase` is `None` or equals `telemetry["wallbox_phases"]`, `wallbox_phase_switch` evaluates to `None`; otherwise it passes the requested target phase `int`.)

---

## 2. Fix `QA-R1-WIRE-002` — Frozen Boundary A Contract (Verbatim Replacement)

Replace the 4 `TypedDict` definitions and `CommandRouterProtocol` in `sehg_core/application/core.py` **verbatim** with the following frozen contract from `Lead-Development`:

```python
from typing import Literal, Optional, Protocol, TypedDict


class ControllerTelemetryResult(TypedDict, total=True):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class ControllerApplyResult(TypedDict, total=True):
    ok: bool
    error_code: Optional[str]
    safe_state_triggered: bool
    rolled_back: bool
    applied_heat_pump_w: float
    applied_heat_pump_relay: bool
    applied_wallbox_w: float
    applied_wallbox_relay: bool
    applied_wallbox_phases: int
    applied_battery_w: float


class ManualCommandResult(TypedDict, total=True):
    accepted: bool
    status: str
    reason: Optional[str]
    command_id: Optional[str]
    target: str
    applied_power_w: float


class ControllerStatus(TypedDict, total=True):
    safe_state_active: bool
    watchdog_timed_out: bool
    last_watchdog_kick_ms: int
    active_wallbox_phases: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    last_error_code: Optional[str]
    error_history: list[str]
    now_ms: int


class CommandRouterProtocol(Protocol):
    def advance_clock(self, now_ms: int) -> None: ...
    def kick_watchdog(self, now_ms: int) -> bool: ...
    def check_watchdog(self, now_ms: int) -> bool: ...
    def reset_safe_state(self, token: str, now_ms: int) -> bool: ...
    def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult: ...
    def apply_setpoints(
        self,
        *,
        heat_pump_w: float,
        heat_pump_relay: bool,
        wallbox_w: float,
        wallbox_relay: bool,
        battery_w: float,
        now_ms: int,
        wallbox_phase_switch: Optional[int] = None,
    ) -> ControllerApplyResult: ...
    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: Optional[str] = None,
    ) -> ManualCommandResult: ...
    def record_error(self, error_code: str) -> None: ...
    def get_controller_status(self) -> ControllerStatus: ...
```

---

## 3. Update All Boundary A Call Sites & Dropped Telemetry Fields

### 3.1 Protocol Method Call Sites
Update every router call site in `SEHGGateway` to match `CommandRouterProtocol` verbatim:
1. **`advance_clock(now_ms)`**:
   - Call `self._router.advance_clock(now_ms)` passing the absolute monotonic timestamp `now_ms: int` (replace any prior `dt_ms` or renamed clock method call).
2. **`kick_watchdog(now_ms)` / `check_watchdog(now_ms)` / `reset_safe_state(token, now_ms)`**:
   - Match exact argument order and `bool` return types.
3. **`read_telemetry(now_ms)`**:
   - Use ONLY the exact 20 frozen keys of `ControllerTelemetryResult`.
   - Specifically replace any prior SoC key (`soc_pct`, `battery_soc`, etc.) with `telemetry["battery_soc_pct"]`.
   - Read wallbox phases on telemetry as `telemetry["wallbox_phases"]`.
   - Read zero-current duration on telemetry as `telemetry["elapsed_zero_current_ms"]`.
4. **`apply_setpoints(...)`**:
   - Pass ALL arguments strictly as keyword arguments (enforced by `*`):
     ```python
     apply_result = self._router.apply_setpoints(
         heat_pump_w=decision.heat_pump_w,
         heat_pump_relay=decision.heat_pump_relay,
         wallbox_w=decision.wallbox_w,
         wallbox_relay=decision.wallbox_relay,
         battery_w=decision.battery_w,
         now_ms=now_ms,
         wallbox_phase_switch=wallbox_phase_switch,
     )
     ```
   - Read applied values strictly from `ControllerApplyResult` keys: `ok`, `error_code`, `safe_state_triggered`, `rolled_back`, `applied_heat_pump_w`, `applied_heat_pump_relay`, `applied_wallbox_w`, `applied_wallbox_relay`, `applied_wallbox_phases`, `applied_battery_w`.
5. **`get_controller_status()`**:
   - Read active wallbox phases on status strictly as `status["active_wallbox_phases"]` (distinct from `telemetry["wallbox_phases"]` and `apply_result["applied_wallbox_phases"]`).
   - Use ONLY the exact 12 frozen keys of `ControllerStatus`.
6. **`record_error(error_code)`**:
   - Guard `Optional[str]` before passing to `record_error(error_code: str)` (e.g., `if err is not None: self._router.record_error(err)` or pass a concrete fallback `str` error code) so `mypy --strict` passes.

### 3.2 Handling the 8 Dropped Telemetry Fields (Zero `KeyError`, Zero `mypy --strict` Errors)
The following 8 keys were **removed** from `ControllerTelemetryResult`:
- `ev_requested_w`
- `heat_pump_demand_w`
- `ev_connected`
- `tariff_zone`
- `max_charge_w`
- `max_discharge_w`
- `capacity_wh`
- `contact_bounce_remaining_ms`

**CRITICAL `mypy --strict` RULE**: Do **NOT** subscript `telemetry["<dropped_key>"]` and do **NOT** call `telemetry.get("<dropped_key>", ...)` on a `ControllerTelemetryResult`-typed variable — both fail `mypy --strict`.

Instead, source all 8 values cleanly from `SEHGGateway` configuration/state (with safe defaults initialized in `SEHGGateway.__init__`, optionally overridable via existing optional kwargs/setters if already present in `core.py`) and valid frozen telemetry fields:

| Dropped Field | Clean Application-Layer Source / Safe Default |
|---|---|
| `ev_requested_w: float` | Use gateway-tracked EV demand override if explicitly set (`self._ev_requested_w`), else fallback to `telemetry["wallbox_power_w"]` (preserves active demand; `0.0` when idle). |
| `heat_pump_demand_w: float` | Use gateway-tracked heat-pump demand override if explicitly set (`self._heat_pump_demand_w`), else fallback to `telemetry["heat_pump_power_w"]` (preserves active demand; `0.0` when idle). |
| `ev_connected: bool` | Use gateway-tracked flag if explicitly set (`self._ev_connected`), else derive `bool(telemetry["wallbox_relay_closed"] or telemetry["wallbox_power_w"] > 0.0 or ev_requested_w > 0.0)`. |
| `tariff_zone: str` | Use gateway-tracked `self._tariff_zone` defaulting to the exact default/normal tariff constant expected by `rules.py` (preserve existing default literal used in `core.py`/`rules.py`, e.g. `"NORMAL"` / `"STANDARD"`). |
| `max_charge_w: float` | Use gateway-configured `self._max_charge_w: float` (preserve existing battery spec constant in `core.py`/`rules.py`, e.g., `5000.0`). |
| `max_discharge_w: float` | Use gateway-configured `self._max_discharge_w: float` (preserve existing battery spec constant in `core.py`/`rules.py`, e.g., `5000.0`). |
| `capacity_wh: float` | Use gateway-configured `self._capacity_wh: float` (preserve existing battery spec constant in `core.py`/`rules.py`, e.g., `10000.0`). |
| `contact_bounce_remaining_ms: int` | Default to `0` (`int`) — do not read from `telemetry`. Keep reading `telemetry["elapsed_zero_current_ms"]` directly from `ControllerTelemetryResult`. |

### 3.3 Manual Command Targets & `DUPLICATE` Handling
1. **Uppercase Targets**:
   - Canonical targets are strictly `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`.
   - Normalize incoming target via `normalized_target = target.strip().upper()`.
   - Validate `normalized_target in {"WALLBOX", "HEAT_PUMP", "BATTERY"}`. If invalid, return:
     ```python
     ManualCommandResult(
         accepted=False,
         status="REJECTED",
         reason=f"Unsupported target: {target}",
         command_id=command_id,
         target=normalized_target,
         applied_power_w=0.0,
     )
     ```
   - Always pass `normalized_target` (uppercase) to `self._router.dispatch_manual_command(normalized_target, power_w, now_ms, command_id=command_id)`.
   - Replace any lowercase `"wallbox"`, `"heat_pump"`, `"battery"` string literals/comparisons in `core.py` with `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`.
2. **`accepted=False` on `"DUPLICATE"`**:
   - Only deduplicate when `command_id is not None` (never add `None` to the seen-command set).
   - If `command_id is not None` and `command_id` was already processed by `SEHGGateway`, DO NOT return a cached `accepted=True` result and DO NOT re-dispatch; return:
     ```python
     ManualCommandResult(
         accepted=False,
         status="DUPLICATE",
         reason="Duplicate command_id",
         command_id=command_id,
         target=normalized_target,
         applied_power_w=0.0,
     )
     ```
   - If the router itself returns a `ManualCommandResult` with `status == "DUPLICATE"`, ensure the returned `ManualCommandResult` has `accepted=False` (do not overwrite it to `True`).

---

## 4. `SEHGGateway.get_status()` — Exact 6 Required Keys

Define a `total=True` TypedDict (or update the existing status TypedDict) and ensure `SEHGGateway.get_status(self) -> GatewayStatus` returns **exclusively** these exact 6 keys:

```python
class GatewayStatus(TypedDict, total=True):
    mode: Literal["NORMAL", "SAFE_STATE", "THROTTLED"]
    watchdog_tripped: bool
    backpressure_cooldown_until_ms: int
    phase_switch_in_progress: bool
    active_wallbox_phases: int
    last_error_code: Optional[str]
```

### Exact Derivation Rules Inside `get_status()`
Fetch `status: ControllerStatus = self._router.get_controller_status()` and compute:

1. **`cooldown_active` & `backpressure_cooldown_until_ms` (`int`, `0` when inactive)**:
   - Track `self._backpressure_cooldown_until_ms: int = 0` on `SEHGGateway`. During `tick(now_ms)`, whenever `telemetry["bus_backpressure_active"]` or `status["bus_backpressure_active"]` is `True`, extend `self._backpressure_cooldown_until_ms = max(self._backpressure_cooldown_until_ms, now_ms + cooldown_duration_ms)` (preserving existing cooldown duration constant in `core.py`). Clear `self._backpressure_cooldown_until_ms = 0` when `not bus_backpressure_active and now_ms >= self._backpressure_cooldown_until_ms`.
   - In `get_status()` (pure computation, never returns `None`):
     ```python
     now_ms: int = status["now_ms"]
     cooldown_active: bool = self._backpressure_cooldown_until_ms > now_ms
     if cooldown_active:
         cooldown_until_ms: int = self._backpressure_cooldown_until_ms
     elif status["bus_backpressure_active"]:
         cooldown_until_ms = now_ms + self._backpressure_cooldown_ms
     else:
         cooldown_until_ms = 0
     ```
2. **`mode` (`"NORMAL" | "SAFE_STATE" | "THROTTLED"`)**:
   - Strict priority order:
     ```python
     mode: Literal["NORMAL", "SAFE_STATE", "THROTTLED"]
     if status["safe_state_active"]:
         mode = "SAFE_STATE"
     elif status["bus_backpressure_active"] or cooldown_active:
         mode = "THROTTLED"
     else:
         mode = "NORMAL"
     ```
3. **`watchdog_tripped` (`bool`)**:
   ```python
   watchdog_tripped: bool = bool(
       status["watchdog_timed_out"] or status["safe_state_active"]
   )
   ```
4. **`phase_switch_in_progress` (`bool`)**:
   - Return `bool(self._phase_switch_in_progress)` (ensure `self._phase_switch_in_progress` is cleared to `False` when `status["safe_state_active"]` is `True`, on `apply_result["safe_state_triggered"]` / `apply_result["rolled_back"]`, or once `applied_wallbox_phases` / `wallbox_phases` reaches the target phase).
5. **`active_wallbox_phases` (`int`)**:
   - Return `status["active_wallbox_phases"]`.
6. **`last_error_code` (`Optional[str]`)**:
   - Return `status["last_error_code"]` (ensure application-layer errors are recorded via `self._router.record_error(...)`, and if a local mirror `self._last_error_code` exists, clear it on successful `reset_safe_state(...)` and prefer `status["last_error_code"]`).

---

## 5. Verification Checklist for `Worker-App-Core`

Before returning the patched `sehg_core/application/core.py`:
- [ ] Zero dict subscript accesses (`[...]`) or `.get(...)` calls on `LoadRuleDecision` remain anywhere in `core.py` (all 11 replaced with `.heat_pump_w`, `.heat_pump_relay`, `.wallbox_w`, `.wallbox_relay`, `.wallbox_target_phase`, `.battery_w`, `.avail_charge_w`, `.avail_discharge_w`, `.mandatory_load_w`).
- [ ] `ControllerTelemetryResult`, `ControllerApplyResult`, `ManualCommandResult`, `ControllerStatus`, and `CommandRouterProtocol` match the Frozen Boundary A Contract verbatim (`total=True`, exact field names, exact types, exact method signatures).
- [ ] Zero accesses to the 8 dropped telemetry keys on `telemetry: ControllerTelemetryResult`.
- [ ] `advance_clock(now_ms)`, `telemetry["battery_soc_pct"]`, `status["active_wallbox_phases"]`, keyword-only `apply_setpoints(...)`, uppercase `"WALLBOX"` / `"HEAT_PUMP"` / `"BATTERY"`, and `accepted=False` on `"DUPLICATE"` are all enforced.
- [ ] `SEHGGateway(router: CommandRouterProtocol)` constructs cleanly with a single `router` argument.
- [ ] `SEHGGateway.get_status()` returns the exact 6 keys (`mode`, `watchdog_tripped`, `backpressure_cooldown_until_ms`, `phase_switch_in_progress`, `active_wallbox_phases`, `last_error_code`).
- [ ] `core.py` is fully compatible with `mypy --strict`.
