"""Dynamic load management, priority queues, tariff windows, and PV surplus rules.

All calculations in this module operate strictly in Watts (W) and Amperes (A)
at nominal 230.0 V per phase.
"""

from __future__ import annotations

from sehg_core.controller.router import ControlPlan, SystemTelemetry

NOMINAL_PHASE_VOLTAGE_V: float = 230.0
MAX_GRID_DRAW_WATTS: float = 11000.0
BATTERY_RESERVE_SOC_PCT: float = 15.0
COIL_MIN_VOLTAGE_V: float = 18.0

WALLBOX_1P_MIN_WATTS: float = 1380.0
WALLBOX_1P_MAX_WATTS: float = 3680.0
WALLBOX_3P_MIN_WATTS: float = 4140.0
WALLBOX_MAX_WATTS: float = 11000.0
HEAT_PUMP_MAX_WATTS: float = 11000.0


def watts_to_phase_amps(watts: float, phases: int = 1) -> float:
    """Compute nominal line current in Amperes (A) at 230.0 V per phase."""
    return watts / (NOMINAL_PHASE_VOLTAGE_V * float(phases))


def snap_wallbox_watts(allocated_w: float, ev_active: bool) -> float:
    """Snap an allocated Wallbox power budget (W) to valid 1P/3P electrical bounds."""
    if not ev_active or allocated_w < WALLBOX_1P_MIN_WATTS:
        return 0.0
    if allocated_w <= WALLBOX_1P_MAX_WATTS:
        return allocated_w
    if allocated_w < WALLBOX_3P_MIN_WATTS:
        return WALLBOX_1P_MAX_WATTS
    return min(allocated_w, WALLBOX_MAX_WATTS)


class LoadManagementEngine:
    """Deterministic priority-based load allocation and tariff policy engine (W / A only)."""

    def compute_plan(
        self,
        telemetry: SystemTelemetry,
        *,
        manual_hp_w: float | None = None,
        manual_wb_w: float | None = None,
        manual_batt_w: float | None = None,
    ) -> ControlPlan:
        """Compute deterministic Watt setpoints respecting priority order, grid cap, and tariff."""
        # During control bus brownout (< 18.0 V), all coils physically de-energize
        if telemetry.control_bus_voltage_v < COIL_MIN_VOLTAGE_V:
            return ControlPlan(
                heat_pump_target_w=0.0,
                wallbox_target_w=0.0,
                battery_target_w=0.0,
            )

        pv_w = max(0.0, telemetry.pv_generation_w)
        base_w = max(0.0, telemetry.base_house_load_w)
        crit_w = (
            0.0
            if telemetry.emergency_backup_relay_closed
            else max(0.0, telemetry.critical_backup_load_w)
        )
        mandatory_w = crit_w + base_w

        hp_req_w = (
            max(0.0, manual_hp_w)
            if manual_hp_w is not None
            else max(0.0, telemetry.heat_pump_demand_w)
        )
        ev_active = (manual_wb_w is not None and manual_wb_w > 0.0) or telemetry.ev_connected
        if manual_wb_w is not None:
            ev_req_w = max(0.0, manual_wb_w)
        elif telemetry.ev_connected:
            ev_req_w = max(0.0, telemetry.ev_requested_w)
        else:
            ev_req_w = 0.0

        avail_discharge_w = (
            max(0.0, telemetry.battery_max_discharge_w)
            if telemetry.battery_soc_pct > BATTERY_RESERVE_SOC_PCT
            else 0.0
        )
        avail_charge_w = (
            max(0.0, telemetry.battery_max_charge_w)
            if telemetry.battery_soc_pct < 100.0
            else 0.0
        )

        zone = telemetry.tariff_zone
        if zone == "OFF_PEAK":
            return self._compute_off_peak(
                pv_w=pv_w,
                mandatory_w=mandatory_w,
                hp_req_w=hp_req_w,
                ev_active=ev_active,
                ev_req_w=ev_req_w,
                avail_charge_w=avail_charge_w,
                avail_discharge_w=avail_discharge_w,
                manual_batt_w=manual_batt_w,
            )

        if zone == "PEAK":
            return self._compute_peak(
                pv_w=pv_w,
                mandatory_w=mandatory_w,
                hp_req_w=hp_req_w,
                ev_active=ev_active,
                ev_req_w=ev_req_w,
                avail_charge_w=avail_charge_w,
                avail_discharge_w=avail_discharge_w,
                manual_wb_override=(manual_wb_w is not None),
                manual_batt_w=manual_batt_w,
            )

        return self._compute_normal(
            pv_w=pv_w,
            mandatory_w=mandatory_w,
            hp_req_w=hp_req_w,
            ev_active=ev_active,
            ev_req_w=ev_req_w,
            avail_charge_w=avail_charge_w,
            avail_discharge_w=avail_discharge_w,
            manual_batt_w=manual_batt_w,
        )

    def _compute_normal(
        self,
        *,
        pv_w: float,
        mandatory_w: float,
        hp_req_w: float,
        ev_active: bool,
        ev_req_w: float,
        avail_charge_w: float,
        avail_discharge_w: float,
        manual_batt_w: float | None,
    ) -> ControlPlan:
        """NORMAL tariff: serve loads within 11 kW cap, charge from PV surplus, discharge only to cap grid."""
        max_supply_w = MAX_GRID_DRAW_WATTS + pv_w + avail_discharge_w
        rem_supply_w = max(0.0, max_supply_w - mandatory_w)

        # Priority 3: Heat Pump
        hp_w = min(hp_req_w, rem_supply_w, HEAT_PUMP_MAX_WATTS)
        rem_supply_w = max(0.0, rem_supply_w - hp_w)

        # Priority 4: EV Wallbox
        wb_w = snap_wallbox_watts(min(ev_req_w, rem_supply_w, WALLBOX_MAX_WATTS), ev_active)

        # Priority 5: Battery (PV surplus charging / cap-protection discharging)
        total_loads_w = mandatory_w + hp_w + wb_w
        net_before_batt_w = total_loads_w - pv_w

        if manual_batt_w is not None:
            batt_w = self._bound_manual_battery(
                manual_batt_w=manual_batt_w,
                net_before_batt_w=net_before_batt_w,
                avail_charge_w=avail_charge_w,
                avail_discharge_w=avail_discharge_w,
            )
        elif net_before_batt_w > MAX_GRID_DRAW_WATTS:
            batt_w = -min(net_before_batt_w - MAX_GRID_DRAW_WATTS, avail_discharge_w)
        elif net_before_batt_w < 0.0:
            batt_w = min(-net_before_batt_w, avail_charge_w)
        else:
            batt_w = 0.0

        return ControlPlan(
            heat_pump_target_w=hp_w,
            wallbox_target_w=wb_w,
            battery_target_w=batt_w,
        )

    def _compute_off_peak(
        self,
        *,
        pv_w: float,
        mandatory_w: float,
        hp_req_w: float,
        ev_active: bool,
        ev_req_w: float,
        avail_charge_w: float,
        avail_discharge_w: float,
        manual_batt_w: float | None,
    ) -> ControlPlan:
        """OFF_PEAK tariff: serve full requested loads + grid-assisted battery charging up to 11 kW cap."""
        max_supply_w = MAX_GRID_DRAW_WATTS + pv_w + avail_discharge_w
        rem_supply_w = max(0.0, max_supply_w - mandatory_w)

        # Priority 3: Heat Pump
        hp_w = min(hp_req_w, rem_supply_w, HEAT_PUMP_MAX_WATTS)
        rem_supply_w = max(0.0, rem_supply_w - hp_w)

        # Priority 4: EV Wallbox
        wb_w = snap_wallbox_watts(min(ev_req_w, rem_supply_w, WALLBOX_MAX_WATTS), ev_active)

        # Priority 5: Grid-assisted + PV battery charging within remaining 11 kW headroom
        total_loads_w = mandatory_w + hp_w + wb_w
        net_before_batt_w = total_loads_w - pv_w

        if manual_batt_w is not None:
            batt_w = self._bound_manual_battery(
                manual_batt_w=manual_batt_w,
                net_before_batt_w=net_before_batt_w,
                avail_charge_w=avail_charge_w,
                avail_discharge_w=avail_discharge_w,
            )
        else:
            grid_headroom_w = MAX_GRID_DRAW_WATTS - net_before_batt_w
            if grid_headroom_w > 0.0:
                batt_w = min(grid_headroom_w, avail_charge_w)
            else:
                batt_w = -min(-grid_headroom_w, avail_discharge_w)

        return ControlPlan(
            heat_pump_target_w=hp_w,
            wallbox_target_w=wb_w,
            battery_target_w=batt_w,
        )

    def _compute_peak(
        self,
        *,
        pv_w: float,
        mandatory_w: float,
        hp_req_w: float,
        ev_active: bool,
        ev_req_w: float,
        avail_charge_w: float,
        avail_discharge_w: float,
        manual_wb_override: bool,
        manual_batt_w: float | None,
    ) -> ControlPlan:
        """PEAK tariff: protect against expensive grid draw; throttle EV to PV+battery; peak-shave."""
        max_supply_w = MAX_GRID_DRAW_WATTS + pv_w + avail_discharge_w
        rem_supply_w = max(0.0, max_supply_w - mandatory_w)

        # Priority 3: Heat Pump
        hp_w = min(hp_req_w, rem_supply_w, HEAT_PUMP_MAX_WATTS)
        non_ev_load_w = mandatory_w + hp_w

        # Compute clean non-grid budget (PV surplus + remaining safe battery discharge)
        pv_surplus_after_non_ev = max(0.0, pv_w - non_ev_load_w)
        grid_deficit_non_ev = max(0.0, non_ev_load_w - pv_w)
        batt_for_non_ev = min(grid_deficit_non_ev, avail_discharge_w)
        rem_discharge_w = max(0.0, avail_discharge_w - batt_for_non_ev)

        # Priority 4: Discretionary EV throttled to PV surplus + safe battery assist
        if manual_wb_override:
            wb_budget_w = min(ev_req_w, max(0.0, max_supply_w - non_ev_load_w), WALLBOX_MAX_WATTS)
        else:
            wb_budget_w = min(
                ev_req_w,
                pv_surplus_after_non_ev + rem_discharge_w,
                WALLBOX_MAX_WATTS,
            )
        wb_w = snap_wallbox_watts(wb_budget_w, ev_active)

        # Priority 5: Discharge battery down to 15.0% SoC floor to shave peak import
        total_loads_w = non_ev_load_w + wb_w
        net_before_batt_w = total_loads_w - pv_w

        if manual_batt_w is not None:
            batt_w = self._bound_manual_battery(
                manual_batt_w=manual_batt_w,
                net_before_batt_w=net_before_batt_w,
                avail_charge_w=avail_charge_w,
                avail_discharge_w=avail_discharge_w,
            )
        elif net_before_batt_w > 0.0:
            batt_w = -min(net_before_batt_w, avail_discharge_w)
        else:
            batt_w = min(-net_before_batt_w, avail_charge_w)

        return ControlPlan(
            heat_pump_target_w=hp_w,
            wallbox_target_w=wb_w,
            battery_target_w=batt_w,
        )

    def _bound_manual_battery(
        self,
        *,
        manual_batt_w: float,
        net_before_batt_w: float,
        avail_charge_w: float,
        avail_discharge_w: float,
    ) -> float:
        """Bound a manual battery target to SoC limits and 11000.0 W grid import cap."""
        if manual_batt_w < 0.0:
            batt_w = max(manual_batt_w, -avail_discharge_w)
        else:
            headroom_w = max(0.0, MAX_GRID_DRAW_WATTS - net_before_batt_w)
            batt_w = min(manual_batt_w, avail_charge_w, headroom_w)
        if net_before_batt_w + batt_w > MAX_GRID_DRAW_WATTS:
            batt_w = max(-avail_discharge_w, MAX_GRID_DRAW_WATTS - net_before_batt_w)
        return batt_w
