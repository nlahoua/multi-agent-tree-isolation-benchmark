# Phase 4 Repair Round 1 — Repair Ticket: Application Layer (`Arch-Application`)

- **From**: `Lead-Development` (`tree_depth = 1`)
- **To**: `Arch-Application` (`tree_depth = 2`)
- **Target Scope**: `application/core.py` (primary), `application/rules.py` (verify dataclass field alignment only; preserve `@dataclass LoadRuleDecision`)
- **Exit Criteria**:
  1. **0 `mypy --strict` errors** in `application/` and at the wiring boundary `sehg_core/__init__.py:17` (`QA-R1-APP-001`, `QA-R1-WIRE-002`).
  2. **0 `# type: ignore`** suppressions.
  3. Preserve all public Gateway APIs consumed by `sehg_core/__init__.py` and the 30-test Golden Suite (constructor, `step`, `get_status`, manual command entry point, safe-state reset, etc.).

---

## 1. Assigned QA Defects

### 1.1 `QA-R1-APP-001` (`application/core.py` — 11 `mypy --strict` errors)
- **Failure**: `Value of type "LoadRuleDecision" is not indexable`.
- **Root Cause**: `application/rules.py` defines `LoadRuleDecision` as a `@dataclass`, whereas `application/core.py` indexes into the returned decision object using dict subscripts (`decision["..."]` / `decision.get(...)`).
- **Required Fix**:
  - Keep `LoadRuleDecision` as a `@dataclass` in `application/rules.py`.
  - In `application/core.py`, replace **every** dict subscript access on `LoadRuleDecision` (all 11 sites) with direct dataclass attribute access (`decision.<field_name>`).
  - Verify that every attribute name accessed in `application/core.py` matches the exact field name and type declared on `LoadRuleDecision` in `application/rules.py`.

### 1.2 `QA-R1-WIRE-002` (`sehg_core/__init__.py:17` — `CommandRouter` incompatible with `CommandRouterProtocol`)
- **Failure**: Structural `Protocol` incompatibility between `CommandRouter` (`controller/router.py`) and `CommandRouterProtocol` (`application/core.py`) under `mypy --strict`.
- **Required Fix**:
  - Replace/align the `TypedDict` definitions and `CommandRouterProtocol` in `application/core.py` to match the **Frozen Boundary A Contract** in Section 2 **verbatim** (character-for-character identical method names, parameter names, keyword-only `*`, defaults, `TypedDict` keys, and invariant value types).
  - Update all call sites and dict key lookups in `application/core.py` to use ONLY the frozen keys and signatures below.

---

## 2. Frozen Cross-Layer Contract — Boundary A (`Application` <-> `Controller`)

> **CRITICAL `mypy --strict` INVARIANCE RULE**: `TypedDict` fields are **invariant** in mypy. You MUST use the exact key names, `total=True` (default), and exact types below (`float` vs `int`, `str` vs `Literal`, `Optional[str]`, `list[str]`). Do NOT add, remove, rename, or narrow/widen any field or parameter.

```python
from typing import Optional, Protocol, TypedDict


class ControllerTelemetryResult(TypedDict):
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


class ControllerApplyResult(TypedDict):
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


class ManualCommandResult(TypedDict):
    accepted: bool
    status: str
    reason: Optional[str]
    command_id: Optional[str]
    target: str
    applied_power_w: float


class ControllerStatus(TypedDict):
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

## 3. Semantic & Runtime Verification Checklist for `application/core.py`

1. **`advance_clock(now_ms)`**: Always pass the absolute monotonic timestamp `now_ms: int` (NOT `delta_ms`) to `router.advance_clock(now_ms)`.
2. **`active_wallbox_phases`**: Read `status["active_wallbox_phases"]` from `router.get_controller_status()` (guaranteed present by `Arch-Controller` fix for `QA-R1-CTRL-001`).
3. **`battery_soc_pct`**: Read `telemetry["battery_soc_pct"]` (NEVER `"soc_pct"`).
4. **Manual Command Targets & Idempotency**:
   - Canonical target names across Boundary A are uppercase: `"WALLBOX"`, `"HEAT_PUMP"`, `"BATTERY"`.
   - When `router.dispatch_manual_command(...)` returns `status == "DUPLICATE"`, `accepted` is `False`; ensure `core.py` preserves `accepted=False` and `status="DUPLICATE"` without treating it as a new accepted command.
5. **Constructor Compatibility**: Keep the Gateway constructor accepting `router: CommandRouterProtocol` so `sehg_core/__init__.py:17` passes `mypy --strict` without modifying `sehg_core/__init__.py`.
