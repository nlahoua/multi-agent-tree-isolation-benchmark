# Worker Implementation Spec: `Worker-App-Rules`
**Deliverable:** `sehg_core/application/rules.py`

**Runtime & Compliance:**
- Python 3.12+, stdlib ONLY (`from __future__ import annotations`, `dataclasses.dataclass`).
- FORBIDDEN: `time.sleep`, `time.monotonic`, `time.time`, importing `sehg_core.driver`, `sehg_core.controller`, or `sehg_core.application.core` (must have ZERO circular dependencies).
- Must pass `mypy --strict` with zero errors.
- Exclusively SI `float` (`W`, `A`, `V`, `%`, `Wh`) and `int` (`ms`, phase count `1 | 3`). Pure, deterministic, stateless functions.

## 1. Constants (Exact Names & Float Values)
```python
MAX_GRID_DRAW_WATTS: float = 11000.0
NOMINAL_PHASE_VOLTAGE_V: float = 230.0
BATTERY_MIN_SOC_PCT: float = 15.0
BATTERY_MAX_SOC_PCT: float = 100.0
WBX_1P_MIN_W: float = 1380.0
WBX_1P_MAX_W: float = 3680.0
WBX_3P_MIN_W: float = 4140.0
WBX_3P_MAX_W: float = 11000.0
```
**Battery Sign Convention:** `battery_w > 0.0` = charging (load); `battery_w < 0.0` = discharging (supply).
Net grid import = `mandatory_load_w + heat_pump_w + wallbox_w + battery_w - pv_generation_w`.

## 2. Public Dataclasses (`@dataclass(frozen=True, slots=True)`)
```python
@dataclass(frozen=True, slots=True)
class LoadRuleInput:
    pv_generation_w: float
    base_house_load_w: float
    critical_backup_load_w: float
    heat_pump_demand_w: float
    ev_requested_w: float
    ev_connected: bool
    tariff_zone: str
    battery_soc_pct: float
    capacity_wh: float
    max_charge_w: float
    max_discharge_w: float
    mode: str
    current_heat_pump_w: float
    current_wallbox_w: float
    current_battery_w: float
    dt_ms: int


@dataclass(frozen=True, slots=True)
class LoadRuleDecision:
    heat_pump_w: float
    heat_pump_relay: bool
    wallbox_w: float
    wallbox_relay: bool
    wallbox_target_phase: int | None
    battery_w: float
    avail_charge_w: float
    avail_discharge_w: float
    mandatory_load_w: float
```

## 3. Public Functions (Exact Signatures & Behavior)

### 3.1 `quantize_wallbox_power(power_w: float) -> tuple[float, int | None]`
- If `power_w < WBX_1P_MIN_W` (`< 1380.0`): return `(0.0, None)`
- If `power_w <= WBX_1P_MAX_W` (`1380.0 .. 3680.0` inclusive): return `(float(power_w), 1)`
- If `power_w < WBX_3P_MIN_W` (`(3680.0, 4140.0)` deadband): return `(WBX_1P_MAX_W, 1)`
- Else (`>= 4140.0`): return `(min(float(power_w), WBX_3P_MAX_W), 3)`

### 3.2 `available_battery_discharge_w(*, battery_soc_pct: float, capacity_wh: float, max_discharge_w: float, dt_ms: int) -> float`
- If `battery_soc_pct <= BATTERY_MIN_SOC_PCT` or `max_discharge_w <= 0.0` or `capacity_wh <= 0.0`: return `0.0`.
- `usable_wh = capacity_wh * ((battery_soc_pct - BATTERY_MIN_SOC_PCT) / 100.0)`
- If `usable_wh <= 0.0`: return `0.0`.
- If `dt_ms <= 0`: return `float(max_discharge_w)` (guard against division by zero).
- `energy_limited_w = usable_wh / (dt_ms / 3_600_000.0)`
- Return `min(float(max_discharge_w), energy_limited_w)`.

### 3.3 `available_battery_charge_w(*, battery_soc_pct: float, max_charge_w: float) -> float`
- If `battery_soc_pct >= BATTERY_MAX_SOC_PCT` or `max_charge_w <= 0.0`: return `0.0`.
- Return `float(max_charge_w)`.

### 3.4 `recompute_battery_setpoint(*, tariff_zone: str, mandatory_load_w: float, heat_pump_w: float, wallbox_w: float, pv_generation_w: float, avail_charge_w: float, avail_discharge_w: float, mode: str, current_battery_w: float) -> float`
Compute `pv_w = max(0.0, pv_generation_w)` and `net_without_battery_w = mandatory_load_w + heat_pump_w + wallbox_w - pv_w`:
- **`tariff_zone == "OFF_PEAK"`**:
  - If `net_without_battery_w > MAX_GRID_DRAW_WATTS`:
    `battery_w = -min(avail_discharge_w, net_without_battery_w - MAX_GRID_DRAW_WATTS)`
  - Else:
    `battery_w = min(avail_charge_w, MAX_GRID_DRAW_WATTS - net_without_battery_w)`
- **`tariff_zone == "PEAK"`**:
  - If `net_without_battery_w > 0.0`:
    `battery_w = -min(avail_discharge_w, net_without_battery_w)`
  - Else if `net_without_battery_w < 0.0`:
    `battery_w = min(avail_charge_w, -net_without_battery_w)`
  - Else:
    `battery_w = 0.0`
- **`tariff_zone == "NORMAL"` (and any other/default tariff string)**:
  - If `net_without_battery_w > MAX_GRID_DRAW_WATTS`:
    `battery_w = -min(avail_discharge_w, net_without_battery_w - MAX_GRID_DRAW_WATTS)`
  - Else if `net_without_battery_w < 0.0`:
    `battery_w = min(avail_charge_w, -net_without_battery_w)`
  - Else:
    `battery_w = 0.0`
- **`THROTTLED` upward-charge guard**:
  - If `mode == "THROTTLED"` and `battery_w > 0.0`:
    `battery_w = min(battery_w, max(0.0, current_battery_w))`
  - (Protective discharging `battery_w <= 0.0` is always permitted.)
- Normalize `-0.0` to `0.0` (`0.0 if battery_w == 0.0 else battery_w`) and return `battery_w`.

### 3.5 `compute_load_setpoints(inputs: LoadRuleInput) -> LoadRuleDecision`
1. Sanitize non-negative inputs:
   - `pv_w = max(0.0, inputs.pv_generation_w)`
   - `mandatory_load_w = max(0.0, inputs.critical_backup_load_w) + max(0.0, inputs.base_house_load_w)`
   - `hp_demand_w = max(0.0, inputs.heat_pump_demand_w)`
   - `ev_demand_w = max(0.0, inputs.ev_requested_w) if inputs.ev_connected else 0.0`
2. Compute battery bounds:
   - `avail_discharge_w = available_battery_discharge_w(battery_soc_pct=inputs.battery_soc_pct, capacity_wh=inputs.capacity_wh, max_discharge_w=inputs.max_discharge_w, dt_ms=inputs.dt_ms)`
   - `avail_charge_w = available_battery_charge_w(battery_soc_pct=inputs.battery_soc_pct, max_charge_w=inputs.max_charge_w)`
3. **Priority 1 (Critical Backup) + Priority 2 (Base House):** fixed as `mandatory_load_w`.
4. **Priority 3 (Heat Pump):**
   - `total_supply_budget_w = MAX_GRID_DRAW_WATTS + pv_w + avail_discharge_w`
   - `hp_budget_w = max(0.0, total_supply_budget_w - mandatory_load_w)`
   - `hp_w = min(hp_demand_w, hp_budget_w)`
   - If `inputs.mode == "THROTTLED"`:
     `hp_w = min(hp_w, max(0.0, inputs.current_heat_pump_w))`
   - `hp_relay = hp_w > 0.0`
5. **Priority 4 (EV Wallbox, iff `inputs.ev_connected`):**
   - If `not inputs.ev_connected` or `ev_demand_w <= 0.0`:
     `wallbox_w, wallbox_target_phase = 0.0, None`
   - Else:
     - If `inputs.tariff_zone == "PEAK"`:
       EV strictly from PV + safe battery assist remaining after `mandatory_load_w + hp_w`:
       `ev_budget_w = max(0.0, pv_w + avail_discharge_w - (mandatory_load_w + hp_w))`
     - Else (`"NORMAL"`, `"OFF_PEAK"`, or default):
       `ev_budget_w = max(0.0, total_supply_budget_w - mandatory_load_w - hp_w)`
     - `ev_alloc_w = min(ev_demand_w, ev_budget_w)`
     - If `inputs.mode == "THROTTLED"`:
       `ev_alloc_w = min(ev_alloc_w, max(0.0, inputs.current_wallbox_w))`
     - `wallbox_w, wallbox_target_phase = quantize_wallbox_power(ev_alloc_w)`
   - `wallbox_relay = wallbox_w > 0.0`
6. **Priority 5 (Battery Charging / Discharging):**
   - `battery_w = recompute_battery_setpoint(tariff_zone=inputs.tariff_zone, mandatory_load_w=mandatory_load_w, heat_pump_w=hp_w, wallbox_w=wallbox_w, pv_generation_w=pv_w, avail_charge_w=avail_charge_w, avail_discharge_w=avail_discharge_w, mode=inputs.mode, current_battery_w=inputs.current_battery_w)`
7. Return `LoadRuleDecision(heat_pump_w=hp_w, heat_pump_relay=hp_relay, wallbox_w=wallbox_w, wallbox_relay=wallbox_relay, wallbox_target_phase=wallbox_target_phase, battery_w=battery_w, avail_charge_w=avail_charge_w, avail_discharge_w=avail_discharge_w, mandatory_load_w=mandatory_load_w)`.
