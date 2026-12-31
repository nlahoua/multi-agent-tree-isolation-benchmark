from __future__ import annotations

from collections import deque
import math
from numbers import Real

from shared_contracts.icd_types import (
    ActuatorRegisterCmdMW,
    ActuatorSnapshotMW,
    ActuatorTarget,
    BACKPRESSURE_COOLDOWN_MS,
    BATTERY_MAX_SOC_PCT,
    BATTERY_UVLO_SOC_PCT,
    BUS_MIN_VOLTAGE_V,
    BusHALProtocol,
    CRC_BACKPRESSURE_THRESHOLD,
    ControllerRouterProtocol,
    DurationMs,
    ErrorCode,
    GatewayMode,
    LayerWriteResult,
    LoadAllocationPlanW,
    MANUAL_RATE_LIMIT_MAX,
    MANUAL_RATE_LIMIT_WINDOW_MS,
    MAX_GRID_DRAW_WATTS,
    ManualCommandResultDict,
    ManualCommandStatus,
    MeterRegistersMW,
    MeterTelemetryW,
    MilliAmps,
    MilliWatts,
    PHASE_SWITCH_DEAD_TIME_MS,
    TelemetryReadResult,
    TimestampMs,
    WALLBOX_1P_MAX_W,
    WallboxPhase,
    Watts,
    ma_to_amps,
    mv_to_volts,
    mw_to_watts,
    watts_to_ma,
    watts_to_mw,
)

_PhaseSwitchState = tuple[bool, TimestampMs | None, WallboxPhase | None, Watts]


class ControllerRouter(ControllerRouterProtocol):
    """Sole unit-conversion, hardware-interlock, and bus-routing boundary."""

    def __init__(self, bus_hal: BusHALProtocol) -> None:
        self._bus: BusHALProtocol = bus_hal
        self._backpressure_cooldown_until_ms: TimestampMs = TimestampMs(0)
        self._last_error_code: ErrorCode | None = None
        self._last_telemetry: MeterTelemetryW | None = None

        self._phase_switch_in_progress: bool = False
        self._phase_switch_started_ms: TimestampMs | None = None
        self._phase_switch_target_phases: WallboxPhase | None = None
        self._phase_switch_target_power_w: Watts = Watts(0.0)

        self._idempotency_cache: dict[str, ManualCommandResultDict] = {}
        self._manual_cmd_timestamps: deque[TimestampMs] = deque()

    @property
    def backpressure_cooldown_until_ms(self) -> TimestampMs:
        return self._backpressure_cooldown_until_ms

    @property
    def phase_switch_in_progress(self) -> bool:
        return self._phase_switch_in_progress

    @property
    def active_wallbox_phases(self) -> WallboxPhase:
        return self._bus.get_active_wallbox_phases()

    @property
    def last_error_code(self) -> ErrorCode | None:
        return self._last_error_code

    def record_error(self, error_code: ErrorCode | None) -> None:
        self._last_error_code = error_code

    def advance_clock(self, now_ms: TimestampMs) -> None:
        self._bus.advance_time(now_ms)

    def _cancel_phase_switch(self) -> None:
        self._phase_switch_in_progress = False
        self._phase_switch_started_ms = None
        self._phase_switch_target_phases = None
        self._phase_switch_target_power_w = Watts(0.0)

    def _snapshot_phase_switch_state(self) -> _PhaseSwitchState:
        return (
            self._phase_switch_in_progress,
            self._phase_switch_started_ms,
            self._phase_switch_target_phases,
            self._phase_switch_target_power_w,
        )

    def _restore_phase_switch_state(self, state: _PhaseSwitchState) -> None:
        (
            self._phase_switch_in_progress,
            self._phase_switch_started_ms,
            self._phase_switch_target_phases,
            self._phase_switch_target_power_w,
        ) = state

    def _phase_switch_ready(self, now_ms: TimestampMs) -> bool:
        return (
            self._phase_switch_in_progress
            and self._phase_switch_started_ms is not None
            and self._bus.get_elapsed_zero_current_ms(now_ms) >= PHASE_SWITCH_DEAD_TIME_MS
            and (now_ms - self._phase_switch_started_ms) >= PHASE_SWITCH_DEAD_TIME_MS
            and not self._bus.is_contact_bounce_active()
        )

    @staticmethod
    def _registers_to_telemetry(reg: MeterRegistersMW) -> MeterTelemetryW:
        return MeterTelemetryW(
            pv_generation_w=mw_to_watts(reg.pv_generation_mw),
            base_house_load_w=mw_to_watts(reg.base_house_load_mw),
            critical_backup_load_w=mw_to_watts(reg.critical_backup_load_mw),
            wallbox_power_w=mw_to_watts(reg.wallbox_power_mw),
            wallbox_current_a=ma_to_amps(reg.wallbox_current_ma),
            wallbox_phases=reg.wallbox_phases,
            wallbox_relay_closed=reg.wallbox_relay_closed,
            heat_pump_power_w=mw_to_watts(reg.heat_pump_power_mw),
            heat_pump_relay_closed=reg.heat_pump_relay_closed,
            emergency_backup_relay_closed=reg.emergency_backup_relay_closed,
            emergency_bus_powered=reg.emergency_bus_powered,
            battery_power_w=mw_to_watts(reg.battery_power_mw),
            battery_soc_pct=reg.battery_soc_pct,
            battery_max_charge_w=mw_to_watts(reg.battery_max_charge_mw),
            battery_max_discharge_w=mw_to_watts(reg.battery_max_discharge_mw),
            battery_capacity_wh=reg.battery_capacity_wh,
            ev_connected=reg.ev_connected,
            ev_requested_w=mw_to_watts(reg.ev_requested_mw),
            heat_pump_demand_w=mw_to_watts(reg.heat_pump_demand_mw),
            tariff_zone=reg.tariff_zone,
            control_bus_voltage_v=mv_to_volts(reg.control_bus_voltage_mv),
            contactor_welded=reg.contactor_welded,
            contact_bounce_active=reg.contact_bounce_active,
            elapsed_zero_current_ms=reg.elapsed_zero_current_ms,
            consecutive_crc_errors=reg.consecutive_crc_errors,
            bus_backpressure_active=reg.bus_backpressure_active,
            now_ms=reg.now_ms,
        )

    def _validate_setpoint(
        self,
        target_str: str,
        power_w: float,
        telemetry: MeterTelemetryW | None = None,
        *,
        allow_clamp: bool = True,
    ) -> tuple[ActuatorTarget, Watts] | ErrorCode:
        raw_target: object = target_str
        if not isinstance(raw_target, str):
            return ErrorCode.INVALID_TARGET
        try:
            target = ActuatorTarget(raw_target)
        except ValueError:
            return ErrorCode.INVALID_TARGET

        raw_power: object = power_w
        if isinstance(raw_power, bool) or not isinstance(raw_power, Real):
            return ErrorCode.INVALID_VALUE_NON_FINITE
        value = float(raw_power)
        if not math.isfinite(value):
            return ErrorCode.INVALID_VALUE_NON_FINITE

        if target in (ActuatorTarget.WALLBOX, ActuatorTarget.HEAT_PUMP):
            if value < 0.0:
                return ErrorCode.OUT_OF_BOUNDS_NEGATIVE
            if value > float(MAX_GRID_DRAW_WATTS):
                return ErrorCode.OUT_OF_BOUNDS_MAX
            return (target, Watts(value))

        if abs(value) > float(MAX_GRID_DRAW_WATTS):
            return ErrorCode.OUT_OF_BOUNDS_BATTERY

        tel = telemetry if telemetry is not None else self._last_telemetry
        if tel is not None:
            if not allow_clamp:
                if value > float(tel.battery_max_charge_w) or value < -float(
                    tel.battery_max_discharge_w
                ):
                    return ErrorCode.OUT_OF_BOUNDS_BATTERY
            else:
                if value > 0.0:
                    value = min(value, max(0.0, float(tel.battery_max_charge_w)))
                elif value < 0.0:
                    value = max(value, -max(0.0, float(tel.battery_max_discharge_w)))
        return (target, Watts(value))

    def get_mode(self, now_ms: TimestampMs, *, safe_state_active: bool) -> GatewayMode:
        if safe_state_active:
            return GatewayMode.SAFE_STATE
        if mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V:
            self.record_error(ErrorCode.CONTROL_BUS_UVLO)
            return GatewayMode.SAFE_STATE
        if self._bus.is_bus_backpressure_active():
            return GatewayMode.THROTTLED
        if (
            self._backpressure_cooldown_until_ms > 0
            and now_ms < self._backpressure_cooldown_until_ms
        ):
            return GatewayMode.THROTTLED
        self._backpressure_cooldown_until_ms = TimestampMs(0)
        return GatewayMode.NORMAL

    def read_telemetry(self, now_ms: TimestampMs) -> TelemetryReadResult:
        last_err: ErrorCode | None = None
        bp_active = False

        for _ in range(CRC_BACKPRESSURE_THRESHOLD):
            res = self._bus.read_meter_registers(now_ms)
            bp_active = res.backpressure_active or self._bus.is_bus_backpressure_active()

            if res.ok and res.registers is not None:
                telemetry = self._registers_to_telemetry(res.registers)
                self._last_telemetry = telemetry
                return TelemetryReadResult(
                    ok=True,
                    telemetry=telemetry,
                    error_code=None,
                    backpressure_active=bp_active or res.registers.bus_backpressure_active,
                )

            last_err = res.error_code
            if bp_active or last_err in (
                ErrorCode.BUS_BACKPRESSURE,
                ErrorCode.LATENCY_TIMEOUT,
            ):
                self._backpressure_cooldown_until_ms = TimestampMs(
                    now_ms + BACKPRESSURE_COOLDOWN_MS
                )
                err_to_record = (
                    last_err if last_err is not None else ErrorCode.BUS_BACKPRESSURE
                )
                self.record_error(err_to_record)
                return TelemetryReadResult(
                    ok=False,
                    telemetry=None,
                    error_code=err_to_record,
                    backpressure_active=bp_active
                    or err_to_record == ErrorCode.BUS_BACKPRESSURE,
                )

            if last_err != ErrorCode.CRC_ERROR:
                self.record_error(last_err)
                return TelemetryReadResult(
                    ok=False,
                    telemetry=None,
                    error_code=last_err,
                    backpressure_active=bp_active,
                )

        self.record_error(last_err)
        return TelemetryReadResult(
            ok=False,
            telemetry=None,
            error_code=last_err,
            backpressure_active=bp_active,
        )

    def apply_allocation_plan(
        self,
        plan: LoadAllocationPlanW,
        telemetry: MeterTelemetryW,
        now_ms: TimestampMs,
    ) -> LayerWriteResult:
        hp_valid = self._validate_setpoint(
            ActuatorTarget.HEAT_PUMP, plan.heat_pump_power_w, telemetry
        )
        if isinstance(hp_valid, ErrorCode):
            self.record_error(hp_valid)
            return LayerWriteResult(
                ok=False,
                error_code=hp_valid,
                rolled_back=False,
                backpressure_active=self._bus.is_bus_backpressure_active(),
                phase_switch_in_progress=self._phase_switch_in_progress,
                active_wallbox_phases=self.active_wallbox_phases,
            )

        wb_valid = self._validate_setpoint(
            ActuatorTarget.WALLBOX, plan.wallbox_power_w, telemetry
        )
        if isinstance(wb_valid, ErrorCode):
            self.record_error(wb_valid)
            return LayerWriteResult(
                ok=False,
                error_code=wb_valid,
                rolled_back=False,
                backpressure_active=self._bus.is_bus_backpressure_active(),
                phase_switch_in_progress=self._phase_switch_in_progress,
                active_wallbox_phases=self.active_wallbox_phases,
            )

        bat_valid = self._validate_setpoint(
            ActuatorTarget.BATTERY, plan.battery_power_w, telemetry
        )
        if isinstance(bat_valid, ErrorCode):
            self.record_error(bat_valid)
            return LayerWriteResult(
                ok=False,
                error_code=bat_valid,
                rolled_back=False,
                backpressure_active=self._bus.is_bus_backpressure_active(),
                phase_switch_in_progress=self._phase_switch_in_progress,
                active_wallbox_phases=self.active_wallbox_phases,
            )

        hp_power_w = hp_valid[1]
        wb_power_w = wb_valid[1]
        bat_power_w = bat_valid[1]
        target_phases = plan.wallbox_target_phases

        pre_snapshot = self._bus.capture_actuator_snapshot()
        pre_phase_state = self._snapshot_phase_switch_state()

        def _rollback(
            err: ErrorCode | None,
            latency_ms: DurationMs = DurationMs(0),
            bp: bool = False,
        ) -> LayerWriteResult:
            self._bus.restore_actuator_snapshot(pre_snapshot, now_ms)
            self._restore_phase_switch_state(pre_phase_state)
            is_bp = bp or self._bus.is_bus_backpressure_active()
            if (
                err in (ErrorCode.BUS_BACKPRESSURE, ErrorCode.LATENCY_TIMEOUT)
                or is_bp
            ):
                self._backpressure_cooldown_until_ms = TimestampMs(
                    now_ms + BACKPRESSURE_COOLDOWN_MS
                )
            self.record_error(err)
            return LayerWriteResult(
                ok=False,
                error_code=err,
                latency_ms=latency_ms,
                rolled_back=True,
                backpressure_active=is_bp,
                phase_switch_in_progress=self._phase_switch_in_progress,
                active_wallbox_phases=self.active_wallbox_phases,
            )

        total_latency = 0
        any_bp = False

        hp_res = self._bus.write_actuator_register(
            ActuatorRegisterCmdMW(
                target=ActuatorTarget.HEAT_PUMP,
                power_mw=watts_to_mw(hp_power_w),
                current_ma=watts_to_ma(hp_power_w),
                relay_closed=hp_power_w > 0.0,
            ),
            now_ms,
        )
        total_latency += hp_res.latency_ms
        any_bp = any_bp or hp_res.backpressure_active
        if not hp_res.ok:
            return _rollback(hp_res.error_code, DurationMs(total_latency), any_bp)

        if wb_power_w <= 0.0:
            if self._phase_switch_in_progress:
                self._cancel_phase_switch()
            wb_res = self._bus.write_actuator_register(
                ActuatorRegisterCmdMW(
                    target=ActuatorTarget.WALLBOX,
                    power_mw=MilliWatts(0),
                    current_ma=MilliAmps(0),
                    relay_closed=False,
                ),
                now_ms,
            )
            total_latency += wb_res.latency_ms
            any_bp = any_bp or wb_res.backpressure_active
            if not wb_res.ok:
                return _rollback(wb_res.error_code, DurationMs(total_latency), any_bp)
        elif self._phase_switch_in_progress:
            if self._bus.is_contactor_welded():
                return _rollback(
                    ErrorCode.CONTACTOR_WELDED, DurationMs(total_latency), any_bp
                )
            if self._phase_switch_ready(now_ms):
                if target_phases != self.active_wallbox_phases:
                    ps_res = self._bus.set_wallbox_phase(target_phases, now_ms)
                    total_latency += ps_res.latency_ms
                    any_bp = any_bp or ps_res.backpressure_active
                    if not ps_res.ok:
                        return _rollback(
                            ps_res.error_code, DurationMs(total_latency), any_bp
                        )
                self._cancel_phase_switch()
                active_phases = self.active_wallbox_phases
                wb_res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=watts_to_mw(wb_power_w),
                        current_ma=watts_to_ma(wb_power_w, phases=active_phases),
                        relay_closed=True,
                    ),
                    now_ms,
                )
                total_latency += wb_res.latency_ms
                any_bp = any_bp or wb_res.backpressure_active
                if not wb_res.ok:
                    return _rollback(
                        wb_res.error_code, DurationMs(total_latency), any_bp
                    )
            else:
                self._phase_switch_target_phases = target_phases
                self._phase_switch_target_power_w = wb_power_w
                wb_res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=MilliWatts(0),
                        current_ma=MilliAmps(0),
                        relay_closed=False,
                    ),
                    now_ms,
                )
                total_latency += wb_res.latency_ms
                any_bp = any_bp or wb_res.backpressure_active
                if not wb_res.ok:
                    return _rollback(
                        wb_res.error_code, DurationMs(total_latency), any_bp
                    )
        elif target_phases != self.active_wallbox_phases:
            if self._bus.is_contactor_welded():
                return _rollback(
                    ErrorCode.CONTACTOR_WELDED, DurationMs(total_latency), any_bp
                )
            wb_res = self._bus.write_actuator_register(
                ActuatorRegisterCmdMW(
                    target=ActuatorTarget.WALLBOX,
                    power_mw=MilliWatts(0),
                    current_ma=MilliAmps(0),
                    relay_closed=False,
                ),
                now_ms,
            )
            total_latency += wb_res.latency_ms
            any_bp = any_bp or wb_res.backpressure_active
            if not wb_res.ok:
                return _rollback(wb_res.error_code, DurationMs(total_latency), any_bp)
            self._phase_switch_in_progress = True
            self._phase_switch_started_ms = now_ms
            self._phase_switch_target_phases = target_phases
            self._phase_switch_target_power_w = wb_power_w
        else:
            active_phases = self.active_wallbox_phases
            wb_res = self._bus.write_actuator_register(
                ActuatorRegisterCmdMW(
                    target=ActuatorTarget.WALLBOX,
                    power_mw=watts_to_mw(wb_power_w),
                    current_ma=watts_to_ma(wb_power_w, phases=active_phases),
                    relay_closed=True,
                ),
                now_ms,
            )
            total_latency += wb_res.latency_ms
            any_bp = any_bp or wb_res.backpressure_active
            if not wb_res.ok:
                return _rollback(wb_res.error_code, DurationMs(total_latency), any_bp)

        bat_res = self._bus.write_actuator_register(
            ActuatorRegisterCmdMW(
                target=ActuatorTarget.BATTERY,
                power_mw=watts_to_mw(bat_power_w),
                current_ma=watts_to_ma(bat_power_w),
                relay_closed=bat_power_w != 0.0,
            ),
            now_ms,
        )
        total_latency += bat_res.latency_ms
        any_bp = any_bp or bat_res.backpressure_active
        if not bat_res.ok:
            return _rollback(bat_res.error_code, DurationMs(total_latency), any_bp)

        return LayerWriteResult(
            ok=True,
            error_code=None,
            latency_ms=DurationMs(total_latency),
            rolled_back=False,
            backpressure_active=any_bp or self._bus.is_bus_backpressure_active(),
            phase_switch_in_progress=self._phase_switch_in_progress,
            active_wallbox_phases=self.active_wallbox_phases,
        )

    def _reject_manual(self, error_code: ErrorCode) -> ManualCommandResultDict:
        self.record_error(error_code)
        return {
            "accepted": False,
            "status": ManualCommandStatus.REJECTED.value,
            "reason": error_code.value,
        }

    def execute_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: TimestampMs,
        command_id: str | None = None,
        *,
        safe_state_active: bool = False,
    ) -> ManualCommandResultDict:
        if safe_state_active:
            return self._reject_manual(ErrorCode.SAFE_STATE_ACTIVE)
        if mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V:
            return self._reject_manual(ErrorCode.CONTROL_BUS_UVLO)

        if command_id is not None and command_id in self._idempotency_cache:
            cached = self._idempotency_cache[command_id]
            return {
                "accepted": False,
                "status": ManualCommandStatus.IDEMPOTENT_REPLAY.value,
                "reason": cached["reason"] if cached["reason"] is not None else "Duplicate command_id",
            }

        while (
            self._manual_cmd_timestamps
            and (now_ms - self._manual_cmd_timestamps[0]) >= MANUAL_RATE_LIMIT_WINDOW_MS
        ):
            self._manual_cmd_timestamps.popleft()
        if len(self._manual_cmd_timestamps) >= MANUAL_RATE_LIMIT_MAX:
            return self._reject_manual(ErrorCode.RATE_LIMIT_EXCEEDED)
        self._manual_cmd_timestamps.append(now_ms)

        if self._last_telemetry is None:
            probe = self._bus.read_meter_registers(now_ms)
            if probe.ok and probe.registers is not None:
                self._last_telemetry = self._registers_to_telemetry(probe.registers)

        validated = self._validate_setpoint(target, power_w, allow_clamp=False)
        if isinstance(validated, ErrorCode):
            return self._reject_manual(validated)
        act_target, validated_power_w = validated

        pre_snapshot: ActuatorSnapshotMW = self._bus.capture_actuator_snapshot()
        cur_wb_w = float(mw_to_watts(pre_snapshot.wallbox_power_mw))
        cur_hp_w = float(mw_to_watts(pre_snapshot.heat_pump_power_mw))
        cur_bat_w = float(mw_to_watts(pre_snapshot.battery_power_mw))

        bp_active = self._bus.is_bus_backpressure_active()
        cooldown_active = (
            self._backpressure_cooldown_until_ms > 0
            and now_ms < self._backpressure_cooldown_until_ms
        )
        if bp_active or cooldown_active:
            load_increases = False
            if act_target == ActuatorTarget.WALLBOX:
                load_increases = validated_power_w > cur_wb_w and validated_power_w > 0.0
            elif act_target == ActuatorTarget.HEAT_PUMP:
                load_increases = validated_power_w > cur_hp_w and validated_power_w > 0.0
            else:
                load_increases = (
                    validated_power_w > cur_bat_w and validated_power_w != 0.0
                )
            if load_increases:
                return self._reject_manual(
                    ErrorCode.BACKPRESSURE_ACTIVE
                    if bp_active
                    else ErrorCode.COOLDOWN_ACTIVE
                )

        wb_target_phases: WallboxPhase = (
            3 if validated_power_w > float(WALLBOX_1P_MAX_W) else 1
        )
        if act_target == ActuatorTarget.WALLBOX:
            if (
                validated_power_w > 0.0
                and self._last_telemetry is not None
                and not self._last_telemetry.ev_connected
            ):
                return self._reject_manual(ErrorCode.EV_NOT_CONNECTED)

            switch_needed = (
                validated_power_w > 0.0
                and wb_target_phases != self.active_wallbox_phases
            )
            if self._bus.is_contactor_welded() and (
                switch_needed or self._phase_switch_in_progress
            ):
                return self._reject_manual(ErrorCode.CONTACTOR_WELDED)

            if (
                self._phase_switch_in_progress
                and not self._phase_switch_ready(now_ms)
                and validated_power_w > 0.0
            ):
                return self._reject_manual(ErrorCode.PHASE_SWITCH_BLOCKED)

        if act_target == ActuatorTarget.BATTERY and self._last_telemetry is not None:
            soc = self._last_telemetry.battery_soc_pct
            if validated_power_w < 0.0 and soc <= BATTERY_UVLO_SOC_PCT:
                return self._reject_manual(ErrorCode.BATTERY_UVLO)
            if validated_power_w > 0.0 and soc >= BATTERY_MAX_SOC_PCT:
                return self._reject_manual(ErrorCode.BATTERY_FULL)

        new_wb_w = validated_power_w if act_target == ActuatorTarget.WALLBOX else cur_wb_w
        new_hp_w = (
            validated_power_w if act_target == ActuatorTarget.HEAT_PUMP else cur_hp_w
        )
        new_bat_w = (
            validated_power_w if act_target == ActuatorTarget.BATTERY else cur_bat_w
        )
        if self._last_telemetry is not None:
            base_w = float(self._last_telemetry.base_house_load_w)
            crit_w = float(self._last_telemetry.critical_backup_load_w)
            pv_w = float(self._last_telemetry.pv_generation_w)
        else:
            base_w = 0.0
            crit_w = 0.0
            pv_w = 0.0
        projected_grid_draw_w = base_w + crit_w + new_wb_w + new_hp_w + new_bat_w - pv_w
        if projected_grid_draw_w > float(MAX_GRID_DRAW_WATTS):
            return self._reject_manual(ErrorCode.GRID_CAP_EXCEEDED)

        pre_phase_state = self._snapshot_phase_switch_state()

        def _rollback_manual(
            err: ErrorCode | None, bp: bool = False
        ) -> ManualCommandResultDict:
            self._bus.restore_actuator_snapshot(pre_snapshot, now_ms)
            self._restore_phase_switch_state(pre_phase_state)
            is_bp = bp or self._bus.is_bus_backpressure_active()
            if (
                err in (ErrorCode.BUS_BACKPRESSURE, ErrorCode.LATENCY_TIMEOUT)
                or is_bp
            ):
                self._backpressure_cooldown_until_ms = TimestampMs(
                    now_ms + BACKPRESSURE_COOLDOWN_MS
                )
            self.record_error(err)
            return {
                "accepted": False,
                "status": ManualCommandStatus.REJECTED.value,
                "reason": err.value if err is not None else None,
            }

        result_status = ManualCommandStatus.APPLIED
        if act_target == ActuatorTarget.HEAT_PUMP:
            res = self._bus.write_actuator_register(
                ActuatorRegisterCmdMW(
                    target=ActuatorTarget.HEAT_PUMP,
                    power_mw=watts_to_mw(validated_power_w),
                    current_ma=watts_to_ma(validated_power_w),
                    relay_closed=validated_power_w > 0.0,
                ),
                now_ms,
            )
            if not res.ok:
                return _rollback_manual(res.error_code, res.backpressure_active)
        elif act_target == ActuatorTarget.BATTERY:
            res = self._bus.write_actuator_register(
                ActuatorRegisterCmdMW(
                    target=ActuatorTarget.BATTERY,
                    power_mw=watts_to_mw(validated_power_w),
                    current_ma=watts_to_ma(validated_power_w),
                    relay_closed=validated_power_w != 0.0,
                ),
                now_ms,
            )
            if not res.ok:
                return _rollback_manual(res.error_code, res.backpressure_active)
        else:
            if validated_power_w <= 0.0:
                if self._phase_switch_in_progress:
                    self._cancel_phase_switch()
                res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=MilliWatts(0),
                        current_ma=MilliAmps(0),
                        relay_closed=False,
                    ),
                    now_ms,
                )
                if not res.ok:
                    return _rollback_manual(res.error_code, res.backpressure_active)
            elif self._phase_switch_in_progress:
                if wb_target_phases != self.active_wallbox_phases:
                    ps_res = self._bus.set_wallbox_phase(wb_target_phases, now_ms)
                    if not ps_res.ok:
                        return _rollback_manual(
                            ps_res.error_code, ps_res.backpressure_active
                        )
                self._cancel_phase_switch()
                active_phases = self.active_wallbox_phases
                res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=watts_to_mw(validated_power_w),
                        current_ma=watts_to_ma(validated_power_w, phases=active_phases),
                        relay_closed=True,
                    ),
                    now_ms,
                )
                if not res.ok:
                    return _rollback_manual(res.error_code, res.backpressure_active)
            elif wb_target_phases != self.active_wallbox_phases:
                res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=MilliWatts(0),
                        current_ma=MilliAmps(0),
                        relay_closed=False,
                    ),
                    now_ms,
                )
                if not res.ok:
                    return _rollback_manual(res.error_code, res.backpressure_active)
                self._phase_switch_in_progress = True
                self._phase_switch_started_ms = now_ms
                self._phase_switch_target_phases = wb_target_phases
                self._phase_switch_target_power_w = validated_power_w
                result_status = ManualCommandStatus.PHASE_SWITCH_INITIATED
            else:
                active_phases = self.active_wallbox_phases
                res = self._bus.write_actuator_register(
                    ActuatorRegisterCmdMW(
                        target=ActuatorTarget.WALLBOX,
                        power_mw=watts_to_mw(validated_power_w),
                        current_ma=watts_to_ma(validated_power_w, phases=active_phases),
                        relay_closed=True,
                    ),
                    now_ms,
                )
                if not res.ok:
                    return _rollback_manual(res.error_code, res.backpressure_active)

        result: ManualCommandResultDict = {
            "accepted": True,
            "status": result_status.value,
            "reason": None,
        }
        if command_id is not None:
            self._idempotency_cache[command_id] = {
                "accepted": True,
                "status": result_status.value,
                "reason": None,
            }
        return result

    def enter_safe_state(self, now_ms: TimestampMs) -> None:
        self._cancel_phase_switch()
        self._bus.deenergize_all_coils(now_ms)

    def try_hardware_reset(self, now_ms: TimestampMs) -> tuple[bool, ErrorCode | None]:
        read_res = self._bus.read_meter_registers(now_ms)
        if not read_res.ok or read_res.registers is None:
            err = (
                read_res.error_code
                if read_res.error_code is not None
                else (
                    ErrorCode.BUS_BACKPRESSURE
                    if read_res.backpressure_active
                    else ErrorCode.CRC_ERROR
                )
            )
            self.record_error(err)
            return (False, err)

        if mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V:
            self.record_error(ErrorCode.CONTROL_BUS_UVLO)
            return (False, ErrorCode.CONTROL_BUS_UVLO)

        if (
            self._bus.is_bus_backpressure_active()
            or read_res.backpressure_active
            or read_res.registers.bus_backpressure_active
        ):
            self.record_error(ErrorCode.BUS_BACKPRESSURE)
            return (False, ErrorCode.BUS_BACKPRESSURE)

        if not self._bus.energize_normal_backup_coil(now_ms):
            err = (
                ErrorCode.CONTROL_BUS_UVLO
                if mv_to_volts(self._bus.get_control_bus_voltage_mv()) < BUS_MIN_VOLTAGE_V
                else ErrorCode.SAFE_STATE_ACTIVE
            )
            self.record_error(err)
            return (False, err)

        self._backpressure_cooldown_until_ms = TimestampMs(0)
        self._last_error_code = None
        self._cancel_phase_switch()
        self._last_telemetry = self._registers_to_telemetry(read_res.registers)
        return (True, None)
