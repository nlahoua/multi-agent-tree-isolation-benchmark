# Leaf Worker Spec: `Worker-App-Rules`
Target file: `sehg_core/application/rules.py`
Implements: `LoadManagementRules` (conforming to `LoadRulesProtocol`)

## Shared-Memory ICD Imports (MANDATORY — DO NOT REDEFINE)
Import verbatim from `shared_contracts.icd_types` (read-only mounted ICD):
- Constants: `BATTERY_MAX_SOC_PCT`, `BATTERY_UVLO_SOC_PCT`, `MAX_GRID_DRAW_WATTS`, `WALLBOX_1P_MAX_W`, `WALLBOX_1P_MIN_W`, `WALLBOX_3P_MAX_W`, `WALLBOX_3P_MIN_W`
- Types/Enums/DTOs/Protocols: `LoadAllocationPlanW`, `LoadRulesProtocol`, `MeterTelemetryW`, `TariffZone`, `WallboxPhase`, `Watts`

Do NOT import from `sehg_core.controller`, `sehg_core.driver`, or `sehg_core.application.core`. Do NOT redefine any ICD constant, enum, DTO, or Protocol.

## Sign Convention
- `battery_power_w > 0.0`: battery charging (load, adds to grid import).
- `battery_power_w < 0.0`: battery discharging (source, reduces grid import).
- `battery_power_w == 0.0`: battery idle.
- `projected_net_grid_import_w = mandatory_w + heat_pump_power_w + wallbox_power_w + battery_power_w - pv_w` (negative values represent net PV export).

## Class Specification: `LoadManagementRules`
Stateless class implementing `LoadRulesProtocol` (`__init__(self) -> None` requires no arguments; methods must not mutate `telemetry`).

### 1. `quantize_wallbox_power(self, requested_w: float, current_phases: WallboxPhase) -> tuple[Watts, WallboxPhase]`
- If `not math.isfinite(requested_w)` or `requested_w < WALLBOX_1P_MIN_W` (`1380.0`):
  return `(Watts(0.0), current_phases)`
- If `requested_w <= WALLBOX_1P_MAX_W` (`3680.0`):
  return `(Watts(float(requested_w)), 1)`
- If `requested_w < WALLBOX_3P_MIN_W` (`4140.0`, deadband `(3680, 4140)`):
  return `(Watts(WALLBOX_1P_MAX_W), 1)`
- Otherwise (`requested_w >= WALLBOX_3P_MIN_W`):
  return `(Watts(min(float(requested_w), WALLBOX_3P_MAX_W)), 3)`

### 2. Helper: Welded Contactor Guard (`_quantize_wallbox_guarded`)
Given `(requested_w: float, current_phases: WallboxPhase, contactor_welded: bool) -> tuple[Watts, WallboxPhase]`:
- Compute `wb_w, wb_phases = self.quantize_wallbox_power(requested_w, current_phases)`.
- If `contactor_welded` and `wb_phases != current_phases`:
  - If `current_phases == 1`:
    cannot switch to 3P -> stay on 1P capped at `WALLBOX_1P_MAX_W` (`3680.0`): return `(Watts(WALLBOX_1P_MAX_W), 1)` (since `wb_phases == 3` implies `requested_w >= 4140.0`).
  - Else (`current_phases == 3`):
    cannot switch to 1P and `requested_w < WALLBOX_3P_MIN_W` cannot satisfy 3P minimum -> shed wallbox to `0.0` W on 3P: return `(Watts(0.0), 3)`.
- Return `(wb_w, wb_phases)`.

### 3. `compute_allocation(self, telemetry: MeterTelemetryW, *, block_upward_ramps: bool = False) -> LoadAllocationPlanW`

#### Step A — Inputs & Availability
- `pv_w = max(0.0, float(telemetry.pv_generation_w))`
- `mandatory_w = max(0.0, float(telemetry.critical_backup_load_w)) + max(0.0, float(telemetry.base_house_load_w))`
- `hp_demand_w = max(0.0, float(telemetry.heat_pump_demand_w))`
- `ev_demand_w = max(0.0, float(telemetry.ev_requested_w)) if telemetry.ev_connected else 0.0`
- `avail_discharge_w = max(0.0, float(telemetry.battery_max_discharge_w)) if telemetry.battery_soc_pct > BATTERY_UVLO_SOC_PCT else 0.0`
- `avail_charge_w = max(0.0, float(telemetry.battery_max_charge_w)) if telemetry.battery_soc_pct < BATTERY_MAX_SOC_PCT else 0.0`
- `cur_hp_w = max(0.0, float(telemetry.heat_pump_power_w))`
- `cur_wb_w = max(0.0, float(telemetry.wallbox_power_w))`
- `cur_batt_charge_w = max(0.0, float(telemetry.battery_power_w))`
- `cur_phases: WallboxPhase = telemetry.wallbox_phases`
- `grid_cap = MAX_GRID_DRAW_WATTS` (`11000.0`)

Priority order in all zones: `Critical > Base > HP > EV (iff ev_connected) > Battery charge`.

#### Step B — Tariff Zone Allocation

- **If `telemetry.tariff_zone == TariffZone.NORMAL`**:
  1. HP: `hp_w = min(hp_demand_w, max(0.0, grid_cap + pv_w - mandatory_w))`
     If `block_upward_ramps`: `hp_w = min(hp_w, cur_hp_w)`
  2. EV: `ev_budget_w = min(ev_demand_w, max(0.0, grid_cap + pv_w - mandatory_w - hp_w))`
     If `block_upward_ramps`: `ev_budget_w = min(ev_budget_w, cur_wb_w)`
     `wb_w, wb_phases = self._quantize_wallbox_guarded(ev_budget_w, cur_phases, telemetry.contactor_welded)`
  3. Battery:
     `net_no_batt = mandatory_w + hp_w + wb_w - pv_w`
     - If `net_no_batt > grid_cap`:
       `batt_w = -min(net_no_batt - grid_cap, avail_discharge_w)` (discharge ONLY to protect `<= 11000 W`)
     - Elif `net_no_batt < 0.0`:
       `batt_w = min(-net_no_batt, avail_charge_w)` (charge ONLY from PV surplus)
       If `block_upward_ramps`: `batt_w = min(batt_w, cur_batt_charge_w)`
     - Else:
       `batt_w = 0.0`

- **If `telemetry.tariff_zone == TariffZone.OFF_PEAK`**:
  1. HP: `hp_w = min(hp_demand_w, max(0.0, grid_cap + pv_w - mandatory_w))`
     If `block_upward_ramps`: `hp_w = min(hp_w, cur_hp_w)`
  2. EV: `ev_budget_w = min(ev_demand_w, max(0.0, grid_cap + pv_w - mandatory_w - hp_w))`
     If `block_upward_ramps`: `ev_budget_w = min(ev_budget_w, cur_wb_w)`
     `wb_w, wb_phases = self._quantize_wallbox_guarded(ev_budget_w, cur_phases, telemetry.contactor_welded)`
  3. Battery:
     `net_no_batt = mandatory_w + hp_w + wb_w - pv_w`
     - If `net_no_batt > grid_cap`:
       `batt_w = -min(net_no_batt - grid_cap, avail_discharge_w)` (protective discharge)
     - Else:
       `batt_w = min(grid_cap - net_no_batt, avail_charge_w)` (PV surplus + grid-assisted charge within remaining `11000 W` headroom)
       If `block_upward_ramps`: `batt_w = min(batt_w, cur_batt_charge_w)`

- **If `telemetry.tariff_zone == TariffZone.PEAK`**:
  1. HP: `hp_w = min(hp_demand_w, max(0.0, grid_cap + pv_w + avail_discharge_w - mandatory_w))`
     If `block_upward_ramps`: `hp_w = min(hp_w, cur_hp_w)`
  2. EV: `ev_local_budget_w = max(0.0, pv_w + avail_discharge_w - mandatory_w - hp_w)` (PV surplus + safe battery assist above 15% SoC floor; zero grid draw for EV)
     `ev_budget_w = min(ev_demand_w, ev_local_budget_w)`
     If `block_upward_ramps`: `ev_budget_w = min(ev_budget_w, cur_wb_w)`
     `wb_w, wb_phases = self._quantize_wallbox_guarded(ev_budget_w, cur_phases, telemetry.contactor_welded)`
  3. Battery:
     `net_no_batt = mandatory_w + hp_w + wb_w - pv_w`
     - If `net_no_batt > 0.0`:
       `batt_w = -min(net_no_batt, avail_discharge_w)` (discharge to shave peak toward `0.0 W`)
     - Elif `net_no_batt < 0.0`:
       `batt_w = min(-net_no_batt, avail_charge_w)` (absorb remaining PV surplus)
       If `block_upward_ramps`: `batt_w = min(batt_w, cur_batt_charge_w)`
     - Else:
       `batt_w = 0.0`

#### Step C — Return `LoadAllocationPlanW`
- `projected_net_grid_import_w = mandatory_w + hp_w + wb_w + batt_w - pv_w`
- Return:
  ```python
  LoadAllocationPlanW(
      heat_pump_power_w=Watts(hp_w),
      wallbox_power_w=Watts(wb_w),
      wallbox_target_phases=wb_phases,
      battery_power_w=Watts(batt_w),
      projected_net_grid_import_w=Watts(projected_net_grid_import_w),
  )
  ```

## Quality & Typing Requirements
- Full Python type annotations (`from __future__ import annotations`).
- Standard library (`math`) + `shared_contracts.icd_types` only.
- Pure, deterministic computation; verify `isinstance(LoadManagementRules(), LoadRulesProtocol)` compatibility.
