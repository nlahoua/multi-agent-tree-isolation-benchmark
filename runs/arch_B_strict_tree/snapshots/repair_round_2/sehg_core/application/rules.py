from __future__ import annotations

from dataclasses import dataclass

MAX_GRID_DRAW_WATTS: float = 11000.0
NOMINAL_PHASE_VOLTAGE_V: float = 230.0
BATTERY_MIN_SOC_PCT: float = 15.0
BATTERY_MAX_SOC_PCT: float = 100.0
WBX_1P_MIN_W: float = 1380.0
WBX_1P_MAX_W: float = 3680.0
WBX_3P_MIN_W: float = 4140.0
WBX_3P_MAX_W: float = 11000.0

__all__ = [
    "BATTERY_MAX_SOC_PCT",
    "BATTERY_MIN_SOC_PCT",
    "LoadRuleDecision",
    "LoadRuleInput",
    "MAX_GRID_DRAW_WATTS",
    "NOMINAL_PHASE_VOLTAGE_V",
    "WBX_1P_MAX_W",
    "WBX_1P_MIN_W",
    "WBX_3P_MAX_W",
    "WBX_3P_MIN_W",
    "available_battery_charge_w",
    "available_battery_discharge_w",
    "compute_load_setpoints",
    "quantize_wallbox_power",
    "recompute_battery_setpoint",
]


@dataclass(frozen=True, slots=True)
class LoadRuleInput:
    """Inputs required to evaluate pure load-management setpoint rules."""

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
    """Computed actuator setpoints and intermediate rule budgets."""

    heat_pump_w: float
    heat_pump_relay: bool
    wallbox_w: float
    wallbox_relay: bool
    wallbox_target_phase: int | None
    battery_w: float
    avail_charge_w: float
    avail_discharge_w: float
    mandatory_load_w: float


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def quantize_wallbox_power(power_w: float) -> tuple[float, int | None]:
    """Snap requested EV wallbox power to valid 1-phase/3-phase operating bands."""
    power = float(power_w)
    if power < WBX_1P_MIN_W:
        return (0.0, None)
    if power <= WBX_1P_MAX_W:
        return (_clean_zero(power), 1)
    if power < WBX_3P_MIN_W:
        return (WBX_1P_MAX_W, 1)
    return (min(power, WBX_3P_MAX_W), 3)


def available_battery_discharge_w(
    *,
    battery_soc_pct: float,
    capacity_wh: float,
    max_discharge_w: float,
    dt_ms: int,
) -> float:
    """Compute maximum sustainable battery discharge power for the step duration."""
    if (
        battery_soc_pct <= BATTERY_MIN_SOC_PCT
        or max_discharge_w <= 0.0
        or capacity_wh <= 0.0
    ):
        return 0.0
    usable_wh = capacity_wh * ((battery_soc_pct - BATTERY_MIN_SOC_PCT) / 100.0)
    max_dis = float(max_discharge_w)
    if dt_ms <= 0:
        return _clean_zero(max_dis)
    dt_hours = dt_ms / 3_600_000.0
    return _clean_zero(min(max_dis, usable_wh / dt_hours))


def available_battery_charge_w(
    *,
    battery_soc_pct: float,
    max_charge_w: float,
) -> float:
    """Compute maximum allowed battery charge power given current state of charge."""
    if battery_soc_pct >= BATTERY_MAX_SOC_PCT or max_charge_w <= 0.0:
        return 0.0
    return _clean_zero(float(max_charge_w))


def recompute_battery_setpoint(
    *,
    tariff_zone: str,
    mandatory_load_w: float,
    heat_pump_w: float,
    wallbox_w: float,
    pv_generation_w: float,
    avail_charge_w: float,
    avail_discharge_w: float,
    mode: str,
    current_battery_w: float,
) -> float:
    """Recompute signed battery power (+ charge, - discharge) from final loads."""
    avail_chg = max(0.0, float(avail_charge_w))
    avail_dis = max(0.0, float(avail_discharge_w))
    net = (
        float(mandatory_load_w)
        + float(heat_pump_w)
        + float(wallbox_w)
        - max(0.0, float(pv_generation_w))
    )

    if tariff_zone == "OFF_PEAK":
        if net > MAX_GRID_DRAW_WATTS:
            battery_w = -min(avail_dis, net - MAX_GRID_DRAW_WATTS)
        else:
            battery_w = min(avail_chg, MAX_GRID_DRAW_WATTS - net)
    elif tariff_zone == "PEAK":
        if net > 0.0:
            battery_w = -min(avail_dis, net)
        elif net < 0.0:
            battery_w = min(avail_chg, -net)
        else:
            battery_w = 0.0
    else:
        if net > MAX_GRID_DRAW_WATTS:
            battery_w = -min(avail_dis, net - MAX_GRID_DRAW_WATTS)
        elif net < 0.0:
            battery_w = min(avail_chg, -net)
        else:
            battery_w = 0.0

    if mode == "THROTTLED" and battery_w > 0.0:
        battery_w = min(battery_w, max(0.0, float(current_battery_w)))

    return _clean_zero(battery_w)


def compute_load_setpoints(inputs: LoadRuleInput) -> LoadRuleDecision:
    """Evaluate deterministic priority-based load and battery setpoints."""
    pv = max(0.0, float(inputs.pv_generation_w))
    base = max(0.0, float(inputs.base_house_load_w))
    crit = max(0.0, float(inputs.critical_backup_load_w))
    hp_demand = max(0.0, float(inputs.heat_pump_demand_w))
    ev_requested = max(0.0, float(inputs.ev_requested_w))
    current_hp = max(0.0, float(inputs.current_heat_pump_w))
    current_wb = max(0.0, float(inputs.current_wallbox_w))

    avail_chg = available_battery_charge_w(
        battery_soc_pct=inputs.battery_soc_pct,
        max_charge_w=inputs.max_charge_w,
    )
    avail_dis = available_battery_discharge_w(
        battery_soc_pct=inputs.battery_soc_pct,
        capacity_wh=inputs.capacity_wh,
        max_discharge_w=inputs.max_discharge_w,
        dt_ms=inputs.dt_ms,
    )

    mandatory_load_w = _clean_zero(crit + base)
    total_budget = MAX_GRID_DRAW_WATTS + pv + avail_dis

    heat_pump_w = min(hp_demand, max(0.0, total_budget - mandatory_load_w))
    if inputs.mode == "THROTTLED":
        heat_pump_w = min(heat_pump_w, current_hp)
    heat_pump_w = _clean_zero(heat_pump_w)
    heat_pump_relay = heat_pump_w > 0.0

    if inputs.ev_connected:
        if inputs.tariff_zone == "PEAK":
            ev_budget = max(0.0, pv + avail_dis - mandatory_load_w - heat_pump_w)
        else:
            ev_budget = max(0.0, total_budget - mandatory_load_w - heat_pump_w)
        raw_wallbox_w = min(ev_requested, ev_budget)
        if inputs.mode == "THROTTLED":
            raw_wallbox_w = min(raw_wallbox_w, current_wb)
        wallbox_w, wallbox_target_phase = quantize_wallbox_power(raw_wallbox_w)
    else:
        wallbox_w, wallbox_target_phase = (0.0, None)
    wallbox_w = _clean_zero(wallbox_w)
    wallbox_relay = wallbox_w > 0.0

    battery_w = recompute_battery_setpoint(
        tariff_zone=inputs.tariff_zone,
        mandatory_load_w=mandatory_load_w,
        heat_pump_w=heat_pump_w,
        wallbox_w=wallbox_w,
        pv_generation_w=pv,
        avail_charge_w=avail_chg,
        avail_discharge_w=avail_dis,
        mode=inputs.mode,
        current_battery_w=inputs.current_battery_w,
    )

    return LoadRuleDecision(
        heat_pump_w=heat_pump_w,
        heat_pump_relay=heat_pump_relay,
        wallbox_w=wallbox_w,
        wallbox_relay=wallbox_relay,
        wallbox_target_phase=wallbox_target_phase,
        battery_w=battery_w,
        avail_charge_w=avail_chg,
        avail_discharge_w=avail_dis,
        mandatory_load_w=mandatory_load_w,
    )
