"""Load management and power allocation rules for SEHG-Core."""

from __future__ import annotations

import math

from shared_contracts.icd_types import (
    BATTERY_MAX_SOC_PCT,
    BATTERY_UVLO_SOC_PCT,
    MAX_GRID_DRAW_WATTS,
    WALLBOX_1P_MAX_W,
    WALLBOX_1P_MIN_W,
    WALLBOX_3P_MAX_W,
    WALLBOX_3P_MIN_W,
    LoadAllocationPlanW,
    LoadRulesProtocol,
    MeterTelemetryW,
    TariffZone,
    WallboxPhase,
    Watts,
)


def _non_neg(value: float) -> float:
    """Return a finite non-negative float, clamping non-finite or negative inputs to 0.0."""
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        return 0.0
    return val


def _normalize_zero(value: float) -> float:
    """Collapse negative zero (-0.0) to positive zero (0.0)."""
    return 0.0 if value == 0.0 else value


class LoadManagementRules(LoadRulesProtocol):
    """Deterministic load allocation and wallbox quantization rules."""

    def __init__(self, grid_cap_w: Watts = MAX_GRID_DRAW_WATTS) -> None:
        self._grid_cap_w: float = _non_neg(grid_cap_w)

    def quantize_wallbox_power(
        self,
        requested_w: float,
        current_phases: WallboxPhase,
    ) -> tuple[Watts, WallboxPhase]:
        """Quantize requested wallbox power into legal 1-phase or 3-phase operating bands."""
        if not math.isfinite(requested_w) or requested_w < WALLBOX_1P_MIN_W:
            return (Watts(0.0), current_phases)
        if requested_w <= WALLBOX_1P_MAX_W:
            return (Watts(float(requested_w)), 1)
        if requested_w < WALLBOX_3P_MIN_W:
            return (Watts(WALLBOX_1P_MAX_W), 1)
        return (Watts(min(float(requested_w), WALLBOX_3P_MAX_W)), 3)

    def _quantize_wallbox_guarded(
        self,
        requested_w: float,
        current_phases: WallboxPhase,
        contactor_welded: bool,
    ) -> tuple[Watts, WallboxPhase]:
        """Quantize wallbox power while blocking unsafe phase transitions on a welded contactor."""
        wb_power_w, wb_phases = self.quantize_wallbox_power(requested_w, current_phases)
        if contactor_welded and wb_phases != current_phases:
            if current_phases == 1:
                return (Watts(WALLBOX_1P_MAX_W), 1)
            return (Watts(0.0), 3)
        return (wb_power_w, wb_phases)

    def compute_allocation(
        self,
        telemetry: MeterTelemetryW,
        *,
        block_upward_ramps: bool = False,
    ) -> LoadAllocationPlanW:
        """Compute priority-ordered power allocation across HP, EV wallbox, and battery."""
        tariff_zone = telemetry.tariff_zone
        if tariff_zone not in (TariffZone.NORMAL, TariffZone.OFF_PEAK, TariffZone.PEAK):
            raise ValueError(f"Unsupported tariff zone: {tariff_zone!r}")

        grid_cap_w = self._grid_cap_w
        pv_w = _non_neg(telemetry.pv_generation_w)
        mandatory_w = _non_neg(telemetry.critical_backup_load_w) + _non_neg(
            telemetry.base_house_load_w
        )
        hp_demand_w = _non_neg(telemetry.heat_pump_demand_w)
        ev_demand_w = (
            _non_neg(telemetry.ev_requested_w) if telemetry.ev_connected else 0.0
        )

        avail_discharge_w = (
            _non_neg(telemetry.battery_max_discharge_w)
            if telemetry.battery_soc_pct > BATTERY_UVLO_SOC_PCT
            else 0.0
        )
        avail_charge_w = (
            _non_neg(telemetry.battery_max_charge_w)
            if telemetry.battery_soc_pct < BATTERY_MAX_SOC_PCT
            else 0.0
        )

        cur_hp_w = _non_neg(telemetry.heat_pump_power_w)
        cur_wb_w = _non_neg(telemetry.wallbox_power_w)
        cur_batt_charge_w = _non_neg(telemetry.battery_power_w)

        if tariff_zone == TariffZone.PEAK:
            hp_headroom_w = max(0.0, grid_cap_w + pv_w + avail_discharge_w - mandatory_w)
            ev_base_supply_w = pv_w + avail_discharge_w
        else:
            hp_headroom_w = max(0.0, grid_cap_w + pv_w - mandatory_w)
            ev_base_supply_w = grid_cap_w + pv_w

        hp_w = min(hp_demand_w, hp_headroom_w)
        if block_upward_ramps:
            hp_w = min(hp_w, cur_hp_w)

        ev_headroom_w = max(0.0, ev_base_supply_w - mandatory_w - hp_w)
        ev_target_w = min(ev_demand_w, ev_headroom_w)
        if block_upward_ramps:
            ev_target_w = min(ev_target_w, cur_wb_w)

        wb_w, wb_phases = self._quantize_wallbox_guarded(
            ev_target_w,
            telemetry.wallbox_phases,
            telemetry.contactor_welded,
        )

        net_no_batt_w = mandatory_w + hp_w + wb_w - pv_w

        if tariff_zone == TariffZone.OFF_PEAK:
            if net_no_batt_w > grid_cap_w:
                batt_w = -min(net_no_batt_w - grid_cap_w, avail_discharge_w)
            else:
                batt_w = min(grid_cap_w - net_no_batt_w, avail_charge_w)
                if block_upward_ramps:
                    batt_w = min(batt_w, cur_batt_charge_w)
        else:
            discharge_threshold_w = 0.0 if tariff_zone == TariffZone.PEAK else grid_cap_w
            if net_no_batt_w > discharge_threshold_w:
                batt_w = -min(net_no_batt_w - discharge_threshold_w, avail_discharge_w)
            elif net_no_batt_w < 0.0:
                batt_w = min(-net_no_batt_w, avail_charge_w)
                if block_upward_ramps:
                    batt_w = min(batt_w, cur_batt_charge_w)
            else:
                batt_w = 0.0

        batt_w = _normalize_zero(batt_w)
        projected_net_w = _normalize_zero(mandatory_w + hp_w + wb_w + batt_w - pv_w)

        return LoadAllocationPlanW(
            heat_pump_power_w=Watts(_normalize_zero(hp_w)),
            wallbox_power_w=wb_w,
            wallbox_target_phases=wb_phases,
            battery_power_w=Watts(batt_w),
            projected_net_grid_import_w=Watts(projected_net_w),
        )
