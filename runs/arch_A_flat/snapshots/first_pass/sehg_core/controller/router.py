"""Command routing, authoritative unit conversion/validation, rate limiting, and rollback."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sehg_core.driver.bus_hal import (
    ActuatorHardwareSnapshot,
    BusHAL,
    BusWriteResult,
    CanBmsRegisters,
    ModbusMeterRegisters,
    RelayHalStatus,
)

NOMINAL_PHASE_VOLTAGE_V: float = 230.0
MAX_GRID_DRAW_WATTS: float = 11000.0
WALLBOX_1P_MIN_WATTS: float = 1380.0
WALLBOX_1P_MAX_WATTS: float = 3680.0
WALLBOX_3P_MIN_WATTS: float = 4140.0
WALLBOX_MAX_WATTS: float = 11000.0
HEAT_PUMP_MAX_WATTS: float = 11000.0
BATTERY_RESERVE_SOC_PCT: float = 15.0

PHASE_SWITCH_DEAD_TIME_MS: int = 3000
BACKPRESSURE_COOLDOWN_MS: int = 5000
RATE_LIMIT_WINDOW_MS: int = 1000
RATE_LIMIT_MAX_COMMANDS: int = 5

VALID_MANUAL_TARGETS: frozenset[str] = frozenset({"WALLBOX", "HEAT_PUMP", "BATTERY"})

CODE_TO_TARIFF: dict[int, str] = {
    0: "OFF_PEAK",
    1: "NORMAL",
    2: "PEAK",
}


# ----------------------------------------------------------------------
# Authoritative Unit-Conversion Boundary (Application W/A <-> Driver mW/mA)
# ----------------------------------------------------------------------


def watts_to_mw(watts: float) -> int:
    """Convert finite Watts (float) to Driver integer milliwatts (mW)."""
    if not isinstance(watts, (int, float)) or isinstance(watts, bool) or not math.isfinite(watts):
        raise ValueError(f"Non-finite watt value cannot be converted to mW: {watts!r}")
    return int(round(float(watts) * 1000.0))


def mw_to_watts(mw: int) -> float:
    """Convert Driver integer milliwatts (mW) to Application Watts (float)."""
    return float(mw) / 1000.0


def watts_to_ma(watts: float, phases: int = 1) -> int:
    """Convert finite Watts (float) to Driver integer milliamperes (mA) at 230.0 V/phase."""
    if not isinstance(watts, (int, float)) or isinstance(watts, bool) or not math.isfinite(watts):
        raise ValueError(f"Non-finite watt value cannot be converted to mA: {watts!r}")
    if phases not in (1, 3):
        raise ValueError(f"Invalid phase count for current conversion: {phases!r}")
    amps = float(watts) / (NOMINAL_PHASE_VOLTAGE_V * float(phases))
    return int(round(amps * 1000.0))


def ma_to_amps(ma: int) -> float:
    """Convert Driver integer milliamperes (mA) to Application Amperes (float)."""
    return float(ma) / 1000.0


def mv_to_volts(mv: int) -> float:
    """Convert Driver integer millivolts (mV) to Application Volts (float)."""
    return float(mv) / 1000.0


def milli_pct_to_pct(milli_pct: int) -> float:
    """Convert Driver integer milli-percent SoC to Application percent (0.0..100.0)."""
    return float(milli_pct) / 1000.0


def resolve_wallbox_operating_point(desired_w: float) -> tuple[float, int, bool]:
    """Map desired Wallbox power (W) to a valid (power_w, target_phases, relay_closed) tuple.

    target_phases == 0 indicates charging off (keep current contactor phase).
    """
    if desired_w < WALLBOX_1P_MIN_WATTS:
        return 0.0, 0, False
    if desired_w <= WALLBOX_1P_MAX_WATTS:
        return desired_w, 1, True
    if desired_w < WALLBOX_3P_MIN_WATTS:
        return WALLBOX_1P_MAX_WATTS, 1, True
    return min(desired_w, WALLBOX_MAX_WATTS), 3, True


# ----------------------------------------------------------------------
# Controller <-> Application Typed Data Contracts (Strictly W, A, V, %)
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class SystemTelemetry:
    """Validated Application-layer telemetry snapshot strictly in W, A, V, and %."""

    pv_generation_w: float
    base_house_load_w: float
    critical_backup_load_w: float
    net_grid_import_w: float
    ev_connected: bool
    ev_requested_w: float
    heat_pump_demand_w: float
    wallbox_power_w: float
    wallbox_current_a: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_current_a: float
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    control_bus_voltage_v: float
    battery_power_w: float
    battery_current_a: float
    battery_soc_pct: float
    battery_max_charge_w: float
    battery_max_discharge_w: float
    tariff_zone: str
    bus_backpressure_active: bool
    contact_bounce_remaining_ms: int
    zero_current_elapsed_ms: int
    contactor_welded: bool
    load_request_version: int


@dataclass(frozen=True)
class ControlPlan:
    """Application-layer control setpoints strictly in Watts (W)."""

    heat_pump_target_w: float
    wallbox_target_w: float
    battery_target_w: float


@dataclass(frozen=True)
class _ManualOverride:
    """Tracks an active manual target tied to the simulator's load_request_version."""

    power_w: float
    load_request_version: int


class CommandRouter:
    """Controller-layer router enforcing unit conversion, bounds, rate limits, phase FSM, and rollback."""

    def __init__(self, bus_hal: BusHAL) -> None:
        self._bus_hal: BusHAL = bus_hal

        # Backpressure & throttle cooldown state
        self._backpressure_cooldown_until_ms: int = 0
        self._bus_backpressure_active: bool = False
        self._last_error_code: str | None = None

        # Wallbox 1P/3P atomic phase-switch state machine
        self._phase_switch_in_progress: bool = False
        self._phase_switch_target: int | None = None
        self._active_wallbox_phases: int = 1

        # Manual command idempotency, rate limiting, and active overrides
        self._seen_command_ids: set[str] = set()
        self._rate_limit_timestamps_ms: list[int] = []
        self._manual_overrides: dict[str, _ManualOverride] = {}

    # ------------------------------------------------------------------
    # Status Accessors
    # ------------------------------------------------------------------

    @property
    def backpressure_cooldown_until_ms(self) -> int:
        return self._backpressure_cooldown_until_ms

    @property
    def bus_backpressure_active(self) -> bool:
        return self._bus_backpressure_active

    @property
    def phase_switch_in_progress(self) -> bool:
        return self._phase_switch_in_progress

    @property
    def active_wallbox_phases(self) -> int:
        return self._active_wallbox_phases

    @property
    def last_error_code(self) -> str | None:
        return self._last_error_code

    def set_last_error_code(self, error_code: str | None) -> None:
        """Record an error code (e.g., watchdog fault)."""
        self._last_error_code = error_code

    def is_throttled(self, now_ms: int) -> bool:
        """True if bus backpressure is active or ramp-up cooldown has not elapsed."""
        if self._bus_backpressure_active:
            return True
        return self._backpressure_cooldown_until_ms > 0 and now_ms < self._backpressure_cooldown_until_ms

    def get_manual_override(self, target: str, current_load_version: int) -> float | None:
        """Return active manual override power (W) if not superseded by new load requests."""
        override = self._manual_overrides.get(target)
        if override is None:
            return None
        if override.load_request_version != current_load_version:
            del self._manual_overrides[target]
            return None
        return override.power_w

    def clear_manual_overrides(self) -> None:
        """Clear all active manual overrides (e.g., on SAFE_STATE entry)."""
        self._manual_overrides.clear()

    # ------------------------------------------------------------------
    # Clocking, Telemetry & Safe-State Hardware Coordination
    # ------------------------------------------------------------------

    def advance_clock(self, now_ms: int) -> None:
        """Advance driver simulated clock."""
        self._bus_hal.advance_clock(now_ms)

    def begin_cycle(self, now_ms: int) -> None:
        """Begin a clocked bus control cycle."""
        self._bus_hal.begin_cycle(now_ms)

    def end_cycle(self) -> None:
        """Complete a clean bus control cycle."""
        self._bus_hal.end_cycle()

    def read_telemetry(self, now_ms: int) -> tuple[SystemTelemetry | None, str | None]:
        """Read Driver registers (mW/mA/mV) and convert to Application SystemTelemetry (W/A/V)."""
        raw = self._bus_hal.read_telemetry(now_ms)
        relay_direct = self._bus_hal.read_relay_status_direct()
        self._active_wallbox_phases = relay_direct.wallbox_phases

        if not raw.ok or raw.meter is None or raw.bms is None or raw.relays is None:
            self._bus_backpressure_active = relay_direct.bus_backpressure_active
            err = raw.error_code or "TELEMETRY_READ_ERROR"
            self.enter_throttled(now_ms, err)
            return None, err

        telemetry = self._convert_registers_to_telemetry(raw.meter, raw.bms, raw.relays)
        self._update_cooldown_state(now_ms, telemetry.bus_backpressure_active)
        return telemetry, None

    def probe_reset_preconditions(self, now_ms: int) -> tuple[float, bool]:
        """Probe control bus voltage (V) and bus backpressure status for reset_safe_state."""
        health = self._bus_hal.probe_bus_health(now_ms)
        self._bus_backpressure_active = health.bus_backpressure_active
        return mv_to_volts(health.control_bus_voltage_mv), health.bus_backpressure_active

    def enter_safe_state_hardware(self, now_ms: int, error_code: str | None) -> None:
        """Immediately de-energize all coils via hardware emergency line and clear FSMs."""
        self._bus_hal.emergency_safe_state_deenergize(now_ms)
        self._phase_switch_in_progress = False
        self._phase_switch_target = None
        self._manual_overrides.clear()
        if error_code is not None:
            self._last_error_code = error_code

    def restore_normal_grid_mode(self, now_ms: int) -> None:
        """Restore NC emergency backup relay coil energization and clear throttle state on reset."""
        self._bus_hal.write_emergency_relay_coil(True, now_ms, emergency=True)
        self._backpressure_cooldown_until_ms = 0
        self._bus_backpressure_active = False
        self._last_error_code = None
        self._phase_switch_in_progress = False
        self._phase_switch_target = None
        self._manual_overrides.clear()

    def enter_throttled(self, now_ms: int, error_code: str) -> None:
        """Enter THROTTLED mode with a 5000 ms upward ramp-up cooldown."""
        self._backpressure_cooldown_until_ms = now_ms + BACKPRESSURE_COOLDOWN_MS
        self._last_error_code = error_code

    # ------------------------------------------------------------------
    # Multi-Actuator Transactional Control Cycle
    # ------------------------------------------------------------------

    def apply_control_plan(
        self,
        plan: ControlPlan,
        telemetry: SystemTelemetry,
        now_ms: int,
    ) -> tuple[bool, str | None]:
        """Validate, convert (W->mW/mA), and atomically apply a control plan with rollback."""
        # Validate outbound Application setpoints before any hardware interaction
        val_err = self._validate_control_plan(plan, telemetry)
        if val_err is not None:
            self._last_error_code = val_err
            return False, val_err

        throttled = self.is_throttled(now_ms)
        hp_target_w = plan.heat_pump_target_w
        wb_target_w = plan.wallbox_target_w
        batt_target_w = plan.battery_target_w

        # Enforce upward ramp-up block while throttled or under backpressure
        if throttled:
            hp_target_w = min(hp_target_w, telemetry.heat_pump_power_w)
            wb_target_w = min(wb_target_w, telemetry.wallbox_power_w)
            if batt_target_w > telemetry.battery_power_w and batt_target_w > 0.0:
                batt_target_w = max(0.0, telemetry.battery_power_w)

        # Determine if protective downward load shedding is needed for > 11000 W overload
        crit_grid_w = 0.0 if telemetry.emergency_backup_relay_closed else telemetry.critical_backup_load_w
        pre_net_w = (
            telemetry.base_house_load_w
            + crit_grid_w
            + telemetry.wallbox_power_w
            + telemetry.heat_pump_power_w
            + telemetry.battery_power_w
            - telemetry.pv_generation_w
        )
        over_grid_cap = pre_net_w > MAX_GRID_DRAW_WATTS

        hp_protective = over_grid_cap and (hp_target_w < telemetry.heat_pump_power_w)
        wb_protective = over_grid_cap and (wb_target_w < telemetry.wallbox_power_w)
        batt_protective = over_grid_cap and (batt_target_w < telemetry.battery_power_w)

        # Snapshot hardware & phase FSM state for atomic transactional rollback
        pre_hw = self._bus_hal.capture_actuator_snapshot()
        pre_fsm = (
            self._phase_switch_in_progress,
            self._phase_switch_target,
            self._active_wallbox_phases,
        )

        # During active backpressure + overload, write only actuators actually shedding
        # so unchanged actuators do not trigger a rollback of protective shedding.
        shed_only_mode = telemetry.bus_backpressure_active and over_grid_cap

        # 1. Heat Pump write
        if not shed_only_mode or hp_protective:
            hp_res = self._write_heat_pump(
                hp_target_w,
                now_ms,
                protective_shed=hp_protective,
            )
            if not hp_res.ok:
                return self._rollback_cycle(pre_hw, pre_fsm, now_ms, hp_res.error_code)

        # 2. Wallbox write (with 1P/3P atomic phase-switch state machine)
        if not shed_only_mode or wb_protective:
            wb_res = self._apply_wallbox_target(
                wb_target_w,
                telemetry,
                now_ms,
                protective_shed=wb_protective,
            )
            if not wb_res.ok:
                return self._rollback_cycle(pre_hw, pre_fsm, now_ms, wb_res.error_code)

        # 3. Battery write
        if not shed_only_mode or batt_protective:
            batt_res = self._write_battery(
                batt_target_w,
                now_ms,
                protective_shed=batt_protective,
            )
            if not batt_res.ok:
                return self._rollback_cycle(pre_hw, pre_fsm, now_ms, batt_res.error_code)

        self._bus_hal.end_cycle()
        relays_after = self._bus_hal.read_relay_status_direct()
        self._active_wallbox_phases = relays_after.wallbox_phases
        self._update_cooldown_state(now_ms, relays_after.bus_backpressure_active)
        return True, None

    # ------------------------------------------------------------------
    # Manual Command Dispatch (Validation, Idempotency, Rate Limit)
    # ------------------------------------------------------------------

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None,
        is_safe_state: bool,
    ) -> dict[str, Any]:
        """Validate and execute a single manual actuator command."""
        self._bus_hal.advance_clock(now_ms)

        # 1. SAFE_STATE rejection
        if is_safe_state:
            return {
                "accepted": False,
                "status": "REJECTED_SAFE_STATE",
                "reason": "Gateway is latched in SAFE_STATE",
            }

        # 2. command_id idempotency deduplication
        if command_id is not None and command_id in self._seen_command_ids:
            return {
                "accepted": False,
                "status": "DUPLICATE",
                "reason": f"Duplicate command_id: {command_id}",
            }

        # 3. Sliding-window rate limiter (max 5 commands per 1000 ms)
        self._rate_limit_timestamps_ms = [
            ts for ts in self._rate_limit_timestamps_ms if (now_ms - ts) < RATE_LIMIT_WINDOW_MS
        ]
        if len(self._rate_limit_timestamps_ms) >= RATE_LIMIT_MAX_COMMANDS:
            return {
                "accepted": False,
                "status": "RATE_LIMITED",
                "reason": "Sliding-window rate limit exceeded (max 5 commands per 1000 ms)",
            }

        # 4. Target schema validation
        if target not in VALID_MANUAL_TARGETS:
            return {
                "accepted": False,
                "status": "INVALID_TARGET",
                "reason": f"Unsupported target: {target!r}",
            }

        # 5. Numeric finiteness check
        if (
            not isinstance(power_w, (int, float))
            or isinstance(power_w, bool)
            or not math.isfinite(power_w)
        ):
            return {
                "accepted": False,
                "status": "INVALID_VALUE",
                "reason": f"Non-finite power_w value: {power_w!r}",
            }

        power_f = float(power_w)

        # 6. Pre-bus physical actuator range validation for unidirectional loads
        if target == "WALLBOX" and (power_f < 0.0 or power_f > WALLBOX_MAX_WATTS):
            return {
                "accepted": False,
                "status": "OUT_OF_RANGE",
                "reason": f"WALLBOX power_w must be in [0.0, {WALLBOX_MAX_WATTS}] W",
            }
        if target == "HEAT_PUMP" and (power_f < 0.0 or power_f > HEAT_PUMP_MAX_WATTS):
            return {
                "accepted": False,
                "status": "OUT_OF_RANGE",
                "reason": f"HEAT_PUMP power_w must be in [0.0, {HEAT_PUMP_MAX_WATTS}] W",
            }

        # 7. Read live telemetry over bus to validate battery limits, grid cap, and throttle state
        self._bus_hal.begin_cycle(now_ms)
        telemetry, read_err = self.read_telemetry(now_ms)
        if telemetry is None:
            return {
                "accepted": False,
                "status": "BUS_FAULT",
                "reason": read_err or "Bus read error",
            }

        # 8. Battery physical bounds & SoC reserve validation
        if target == "BATTERY":
            if (
                power_f < -telemetry.battery_max_discharge_w
                or power_f > telemetry.battery_max_charge_w
            ):
                return {
                    "accepted": False,
                    "status": "OUT_OF_RANGE",
                    "reason": (
                        f"BATTERY power_w must be in "
                        f"[{-telemetry.battery_max_discharge_w}, {telemetry.battery_max_charge_w}] W"
                    ),
                }
            if power_f < 0.0 and telemetry.battery_soc_pct <= BATTERY_RESERVE_SOC_PCT:
                return {
                    "accepted": False,
                    "status": "SOC_RESERVE_FLOOR",
                    "reason": "Battery discharge blocked at or below 15.0% SoC reserve floor",
                }

        # 9. THROTTLED / backpressure upward ramp-up block
        throttled = self.is_throttled(now_ms)
        if throttled:
            if target == "WALLBOX" and power_f > telemetry.wallbox_power_w:
                return {
                    "accepted": False,
                    "status": "THROTTLED",
                    "reason": "Upward WALLBOX ramp-up blocked during throttle/cooldown",
                }
            if target == "HEAT_PUMP" and power_f > telemetry.heat_pump_power_w:
                return {
                    "accepted": False,
                    "status": "THROTTLED",
                    "reason": "Upward HEAT_PUMP ramp-up blocked during throttle/cooldown",
                }
            if target == "BATTERY" and power_f > telemetry.battery_power_w and power_f > 0.0:
                return {
                    "accepted": False,
                    "status": "THROTTLED",
                    "reason": "Upward BATTERY charging ramp-up blocked during throttle/cooldown",
                }

        # 10. Enforce 11000.0 W grid import cap
        effective_power_w = power_f
        was_clamped = False
        crit_grid_w = 0.0 if telemetry.emergency_backup_relay_closed else telemetry.critical_backup_load_w

        if target == "WALLBOX":
            other_net = (
                telemetry.base_house_load_w
                + crit_grid_w
                + telemetry.heat_pump_power_w
                + telemetry.battery_power_w
                - telemetry.pv_generation_w
            )
            headroom = max(0.0, MAX_GRID_DRAW_WATTS - other_net)
            if effective_power_w > headroom:
                clamped_w, _, _ = resolve_wallbox_operating_point(headroom)
                if clamped_w <= 0.0 and power_f > 0.0:
                    return {
                        "accepted": False,
                        "status": "GRID_CAP_EXCEEDED",
                        "reason": "WALLBOX command exceeds 11000.0 W grid import cap",
                    }
                effective_power_w = clamped_w
                was_clamped = True
        elif target == "HEAT_PUMP":
            other_net = (
                telemetry.base_house_load_w
                + crit_grid_w
                + telemetry.wallbox_power_w
                + telemetry.battery_power_w
                - telemetry.pv_generation_w
            )
            headroom = max(0.0, MAX_GRID_DRAW_WATTS - other_net)
            if effective_power_w > headroom:
                if headroom <= 0.0 and power_f > 0.0:
                    return {
                        "accepted": False,
                        "status": "GRID_CAP_EXCEEDED",
                        "reason": "HEAT_PUMP command exceeds 11000.0 W grid import cap",
                    }
                effective_power_w = headroom
                was_clamped = True
        elif target == "BATTERY" and effective_power_w > 0.0:
            other_net = (
                telemetry.base_house_load_w
                + crit_grid_w
                + telemetry.wallbox_power_w
                + telemetry.heat_pump_power_w
                - telemetry.pv_generation_w
            )
            headroom = max(0.0, MAX_GRID_DRAW_WATTS - other_net)
            if effective_power_w > headroom:
                if headroom <= 0.0:
                    return {
                        "accepted": False,
                        "status": "GRID_CAP_EXCEEDED",
                        "reason": "BATTERY charging command exceeds 11000.0 W grid import cap",
                    }
                effective_power_w = headroom
                was_clamped = True

        # 11. Determine if this manual command is a protective downward shed
        pre_net_w = (
            telemetry.base_house_load_w
            + crit_grid_w
            + telemetry.wallbox_power_w
            + telemetry.heat_pump_power_w
            + telemetry.battery_power_w
            - telemetry.pv_generation_w
        )
        over_grid_cap = pre_net_w > MAX_GRID_DRAW_WATTS

        # 12. Execute atomic hardware write with rollback protection
        pre_hw = self._bus_hal.capture_actuator_snapshot()
        pre_fsm = (
            self._phase_switch_in_progress,
            self._phase_switch_target,
            self._active_wallbox_phases,
        )

        if target == "WALLBOX":
            protective = over_grid_cap and (effective_power_w < telemetry.wallbox_power_w)
            res = self._apply_wallbox_target(
                effective_power_w,
                telemetry,
                now_ms,
                protective_shed=protective,
            )
        elif target == "HEAT_PUMP":
            protective = over_grid_cap and (effective_power_w < telemetry.heat_pump_power_w)
            res = self._write_heat_pump(
                effective_power_w,
                now_ms,
                protective_shed=protective,
            )
        else:
            protective = over_grid_cap and (effective_power_w < telemetry.battery_power_w)
            res = self._write_battery(
                effective_power_w,
                now_ms,
                protective_shed=protective,
            )

        if not res.ok:
            _, err = self._rollback_cycle(pre_hw, pre_fsm, now_ms, res.error_code)
            return {
                "accepted": False,
                "status": "BUS_FAULT",
                "reason": err,
            }

        self._bus_hal.end_cycle()
        relays_after = self._bus_hal.read_relay_status_direct()
        self._active_wallbox_phases = relays_after.wallbox_phases
        self._update_cooldown_state(now_ms, relays_after.bus_backpressure_active)

        # Record accepted command in rate limiter, idempotency set, and active override map
        self._rate_limit_timestamps_ms.append(now_ms)
        if command_id is not None:
            self._seen_command_ids.add(command_id)
        self._manual_overrides[target] = _ManualOverride(
            power_w=effective_power_w,
            load_request_version=telemetry.load_request_version,
        )

        return {
            "accepted": True,
            "status": "ACCEPTED_CLAMPED" if was_clamped else "ACCEPTED",
            "reason": None,
        }

    # ------------------------------------------------------------------
    # Internal Helpers: Validation, Writes, Phase FSM, Rollback
    # ------------------------------------------------------------------

    def _convert_registers_to_telemetry(
        self,
        meter: ModbusMeterRegisters,
        bms: CanBmsRegisters,
        relays: RelayHalStatus,
    ) -> SystemTelemetry:
        return SystemTelemetry(
            pv_generation_w=mw_to_watts(meter.pv_generation_mw),
            base_house_load_w=mw_to_watts(meter.base_house_load_mw),
            critical_backup_load_w=mw_to_watts(meter.critical_backup_load_mw),
            net_grid_import_w=mw_to_watts(meter.net_grid_import_mw),
            ev_connected=meter.ev_connected,
            ev_requested_w=mw_to_watts(meter.ev_requested_mw),
            heat_pump_demand_w=mw_to_watts(meter.heat_pump_demand_mw),
            wallbox_power_w=mw_to_watts(meter.wallbox_power_mw),
            wallbox_current_a=ma_to_amps(meter.wallbox_current_ma),
            wallbox_phases=relays.wallbox_phases,
            wallbox_relay_closed=relays.wallbox_relay_closed,
            heat_pump_power_w=mw_to_watts(meter.heat_pump_power_mw),
            heat_pump_current_a=ma_to_amps(meter.heat_pump_current_ma),
            heat_pump_relay_closed=relays.heat_pump_relay_closed,
            emergency_backup_relay_closed=relays.emergency_backup_relay_closed,
            control_bus_voltage_v=mv_to_volts(meter.control_bus_voltage_mv),
            battery_power_w=mw_to_watts(bms.battery_power_mw),
            battery_current_a=ma_to_amps(bms.battery_current_ma),
            battery_soc_pct=milli_pct_to_pct(bms.soc_milli_pct),
            battery_max_charge_w=mw_to_watts(bms.max_charge_mw),
            battery_max_discharge_w=mw_to_watts(bms.max_discharge_mw),
            tariff_zone=CODE_TO_TARIFF.get(meter.tariff_code, "NORMAL"),
            bus_backpressure_active=relays.bus_backpressure_active,
            contact_bounce_remaining_ms=relays.contact_bounce_remaining_ms,
            zero_current_elapsed_ms=relays.zero_current_elapsed_ms,
            contactor_welded=relays.contactor_welded,
            load_request_version=meter.load_request_version,
        )

    def _validate_control_plan(
        self,
        plan: ControlPlan,
        telemetry: SystemTelemetry,
    ) -> str | None:
        for val in (plan.heat_pump_target_w, plan.wallbox_target_w, plan.battery_target_w):
            if not math.isfinite(val):
                return "INVALID_CONTROL_PLAN_NON_FINITE"
        if plan.heat_pump_target_w < 0.0 or plan.heat_pump_target_w > HEAT_PUMP_MAX_WATTS:
            return "HEAT_PUMP_OUT_OF_RANGE"
        if plan.wallbox_target_w < 0.0 or plan.wallbox_target_w > WALLBOX_MAX_WATTS:
            return "WALLBOX_OUT_OF_RANGE"
        if (
            plan.battery_target_w < -telemetry.battery_max_discharge_w - 1e-6
            or plan.battery_target_w > telemetry.battery_max_charge_w + 1e-6
        ):
            return "BATTERY_OUT_OF_RANGE"
        return None

    def _write_heat_pump(
        self,
        power_w: float,
        now_ms: int,
        *,
        protective_shed: bool,
    ) -> BusWriteResult:
        relay_energized = power_w > 0.0
        power_mw = watts_to_mw(power_w) if relay_energized else 0
        current_ma = watts_to_ma(power_w, phases=1) if relay_energized else 0
        return self._bus_hal.write_heat_pump_setpoint(
            power_mw=power_mw,
            current_ma=current_ma,
            relay_energized=relay_energized,
            now_ms=now_ms,
            protective_shed=protective_shed,
        )

    def _write_battery(
        self,
        power_w: float,
        now_ms: int,
        *,
        protective_shed: bool,
    ) -> BusWriteResult:
        power_mw = watts_to_mw(power_w)
        current_ma = watts_to_ma(power_w, phases=1)
        return self._bus_hal.write_battery_setpoint(
            power_mw=power_mw,
            current_ma=current_ma,
            now_ms=now_ms,
            protective_shed=protective_shed,
        )

    def _apply_wallbox_target(
        self,
        desired_w: float,
        telemetry: SystemTelemetry,
        now_ms: int,
        *,
        protective_shed: bool,
    ) -> BusWriteResult:
        """Apply Wallbox power with 1P/3P atomic phase-switch & contact-bounce interlock."""
        target_power_w, target_phases, want_relay = resolve_wallbox_operating_point(desired_w)
        current_phases = telemetry.wallbox_phases
        self._active_wallbox_phases = current_phases

        # Charging off (< 1380.0 W): open relay, cancel any pending phase switch
        if not want_relay or target_phases == 0:
            self._phase_switch_in_progress = False
            self._phase_switch_target = None
            return self._bus_hal.write_wallbox_setpoint(
                power_mw=0,
                current_ma=0,
                relay_energized=False,
                now_ms=now_ms,
                protective_shed=protective_shed,
            )

        # Phase switch required (1P <-> 3P)
        if target_phases != current_phases:
            if telemetry.contactor_welded:
                self._phase_switch_in_progress = False
                self._phase_switch_target = None
                return self._bus_hal.write_wallbox_setpoint(
                    power_mw=0,
                    current_ma=0,
                    relay_energized=False,
                    now_ms=now_ms,
                    protective_shed=protective_shed,
                )

            # Step 1: Must de-energize and open relay first if currently energized
            if telemetry.wallbox_relay_closed or telemetry.wallbox_power_w > 0.0:
                self._phase_switch_in_progress = True
                self._phase_switch_target = target_phases
                return self._bus_hal.write_wallbox_setpoint(
                    power_mw=0,
                    current_ma=0,
                    relay_energized=False,
                    now_ms=now_ms,
                    protective_shed=protective_shed,
                )

            # Step 2: Wait until BOTH 3000 ms zero-current dead-time AND contact bounce finish
            ready_to_switch = (
                telemetry.zero_current_elapsed_ms >= PHASE_SWITCH_DEAD_TIME_MS
                and telemetry.contact_bounce_remaining_ms == 0
            )
            if not ready_to_switch:
                self._phase_switch_in_progress = True
                self._phase_switch_target = target_phases
                return self._bus_hal.write_wallbox_setpoint(
                    power_mw=0,
                    current_ma=0,
                    relay_energized=False,
                    now_ms=now_ms,
                    protective_shed=protective_shed,
                )

            # Step 3: Safe to toggle physical phase contactor, then energize at new target
            phase_res = self._bus_hal.write_wallbox_phases(
                target_phases,
                now_ms,
                protective_shed=protective_shed,
            )
            if not phase_res.ok:
                return phase_res

            self._active_wallbox_phases = target_phases
            self._phase_switch_in_progress = False
            self._phase_switch_target = None
            return self._bus_hal.write_wallbox_setpoint(
                power_mw=watts_to_mw(target_power_w),
                current_ma=watts_to_ma(target_power_w, phases=target_phases),
                relay_energized=True,
                now_ms=now_ms,
                protective_shed=protective_shed,
            )

        # Already on the desired phase: clear any stale switch flag and set power
        self._phase_switch_in_progress = False
        self._phase_switch_target = None
        return self._bus_hal.write_wallbox_setpoint(
            power_mw=watts_to_mw(target_power_w),
            current_ma=watts_to_ma(target_power_w, phases=current_phases),
            relay_energized=True,
            now_ms=now_ms,
            protective_shed=protective_shed,
        )

    def _rollback_cycle(
        self,
        pre_hw: ActuatorHardwareSnapshot,
        pre_fsm: tuple[bool, int | None, int],
        now_ms: int,
        error_code: str | None,
    ) -> tuple[bool, str | None]:
        """Atomically restore pre-cycle hardware & FSM state and enter THROTTLED mode."""
        self._bus_hal.restore_actuator_snapshot(pre_hw)
        (
            self._phase_switch_in_progress,
            self._phase_switch_target,
            self._active_wallbox_phases,
        ) = pre_fsm
        err = error_code or "BUS_WRITE_ERROR"
        self.enter_throttled(now_ms, err)
        relays = self._bus_hal.read_relay_status_direct()
        self._bus_backpressure_active = relays.bus_backpressure_active
        return False, err

    def _update_cooldown_state(self, now_ms: int, bus_backpressure_active: bool) -> None:
        self._bus_backpressure_active = bus_backpressure_active
        if (
            not bus_backpressure_active
            and self._backpressure_cooldown_until_ms > 0
            and now_ms >= self._backpressure_cooldown_until_ms
        ):
            self._backpressure_cooldown_until_ms = 0
