from __future__ import annotations

from collections import deque
import math
import random

from shared_contracts.icd_types import (
    BATTERY_MAX_SOC_PCT,
    BATTERY_UVLO_SOC_PCT,
    BUS_MIN_VOLTAGE_V,
    CRC_BACKPRESSURE_THRESHOLD,
    DEFAULT_BATTERY_CAPACITY_WH,
    DEFAULT_BATTERY_MAX_CHARGE_W,
    DEFAULT_BATTERY_MAX_DISCHARGE_W,
    DEFAULT_CRITICAL_BACKUP_LOAD_W,
    LATENCY_TIMEOUT_MS,
    MS_PER_HOUR,
    NOMINAL_BUS_VOLTAGE_V,
    NOMINAL_PHASE_VOLTAGE_V,
    PHASE_SWITCH_DEAD_TIME_MS,
    ActuatorRegisterCmdMW,
    ActuatorSnapshotMW,
    ActuatorTarget,
    BusHALProtocol,
    BusReadResult,
    DurationMs,
    ErrorCode,
    FaultType,
    LayerWriteResult,
    MeterRegistersMW,
    MilliAmps,
    MilliVolts,
    MilliWatts,
    PhysicalSnapshotDict,
    TariffZone,
    TimestampMs,
    WallboxPhase,
    mv_to_volts,
    mw_to_ma,
    mw_to_watts,
    volts_to_mv,
    watts_to_mw,
)


def _validate_finite(value: float, name: str) -> float:
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return fval


def _validate_non_negative_finite(value: float, name: str) -> float:
    fval = _validate_finite(value, name)
    if fval < 0.0:
        raise ValueError(f"{name} must be non-negative, got {value!r}")
    return fval


class SimulatedBusHAL:
    def __init__(self, seed: int = 42) -> None:
        self._rng: random.Random = random.Random(seed)
        self._last_time_ms: TimestampMs | None = None
        self._nominal_bus_voltage_mv: MilliVolts = volts_to_mv(NOMINAL_BUS_VOLTAGE_V)
        self._control_bus_voltage_mv: MilliVolts = self._nominal_bus_voltage_mv
        self._coils_commanded_deenergized: bool = False
        self._emergency_backup_relay_closed: bool = False
        self._backup_bus_powered: bool = True
        self._grid_connected: bool = True
        self._grid_voltage_mv: MilliVolts = volts_to_mv(NOMINAL_PHASE_VOLTAGE_V)
        self._tariff_zone: TariffZone = TariffZone.NORMAL
        self._pv_generation_mw: MilliWatts = MilliWatts(0)
        self._base_load_mw: MilliWatts = MilliWatts(0)
        self._critical_backup_load_mw: MilliWatts = watts_to_mw(DEFAULT_CRITICAL_BACKUP_LOAD_W)
        self._wallbox_request_mw: MilliWatts = MilliWatts(0)
        self._heat_pump_request_mw: MilliWatts = MilliWatts(0)
        self._ev_connected: bool = False
        self._battery_soc_pct: float = 50.0
        self._battery_max_charge_mw: MilliWatts = watts_to_mw(DEFAULT_BATTERY_MAX_CHARGE_W)
        self._battery_max_discharge_mw: MilliWatts = watts_to_mw(DEFAULT_BATTERY_MAX_DISCHARGE_W)
        self._battery_capacity_wh: float = DEFAULT_BATTERY_CAPACITY_WH
        self._battery_power_mw: MilliWatts = MilliWatts(0)
        self._wallbox_phases: WallboxPhase = 1
        self._wallbox_power_mw: MilliWatts = MilliWatts(0)
        self._wallbox_relay_closed: bool = False
        self._heat_pump_power_mw: MilliWatts = MilliWatts(0)
        self._heat_pump_relay_closed: bool = False
        self._contactor_welded: bool = False
        self._zero_current_since_ms: TimestampMs | None = TimestampMs(0)
        self._pending_crc_errors: int = 0
        self._consecutive_crc_errors: int = 0
        self._bus_backpressure_active: bool = False
        self._backpressure_clear_armed: bool = False
        self._contact_bounce_remaining_steps: int = 0
        self._contact_bounce_until_ms: TimestampMs | None = None
        self._voltage_sag_until_ms: TimestampMs | None = None
        self._sensor_noise_magnitude: float = 0.0
        self._sensor_noise_until_ms: TimestampMs | None = None
        self._latency_spike_ms: DurationMs = DurationMs(0)
        self._latency_spike_until_ms: TimestampMs | None = None
        self._pending_latency_spikes: deque[int] = deque()
        self._last_tx_latency_ms: DurationMs = DurationMs(0)

    def _min_bus_voltage_mv(self) -> MilliVolts:
        return volts_to_mv(BUS_MIN_VOLTAGE_V)

    def _coils_ok(self) -> bool:
        return (
            self._control_bus_voltage_mv >= self._min_bus_voltage_mv()
            and not self._coils_commanded_deenergized
        )

    def _coil_failure_error(self) -> ErrorCode:
        if self._control_bus_voltage_mv < self._min_bus_voltage_mv():
            return ErrorCode.CONTROL_BUS_UVLO
        return ErrorCode.SAFE_STATE_ACTIVE

    def _active_phase_voltage_v(self) -> float:
        if self._grid_voltage_mv > 0:
            return float(mv_to_volts(self._grid_voltage_mv))
        return float(NOMINAL_PHASE_VOLTAGE_V)

    def _current_wallbox_ma(self) -> MilliAmps:
        return mw_to_ma(
            self._wallbox_power_mw,
            phases=self._wallbox_phases,
            phase_voltage_v=self._active_phase_voltage_v(),
        )

    def _current_latency_ms(self, now_ms: TimestampMs) -> DurationMs:
        if self._latency_spike_ms > 0 and (
            self._latency_spike_until_ms is None or now_ms < self._latency_spike_until_ms
        ):
            return self._latency_spike_ms
        return DurationMs(0)

    def _enforce_hardware_physics(self, now_ms: TimestampMs) -> None:
        if not self._coils_ok():
            self._wallbox_relay_closed = True if self._contactor_welded else False
            self._wallbox_power_mw = MilliWatts(0)
            self._heat_pump_relay_closed = False
            self._heat_pump_power_mw = MilliWatts(0)
            self._emergency_backup_relay_closed = True
            self._backup_bus_powered = self._battery_soc_pct >= BATTERY_UVLO_SOC_PCT
            if self._backup_bus_powered:
                discharge_mw = min(
                    int(self._critical_backup_load_mw),
                    int(self._battery_max_discharge_mw),
                )
                self._battery_power_mw = MilliWatts(-discharge_mw)
            else:
                self._battery_power_mw = MilliWatts(0)
        else:
            was_in_backup = self._emergency_backup_relay_closed
            self._emergency_backup_relay_closed = False
            self._backup_bus_powered = True
            if was_in_backup:
                self._battery_power_mw = MilliWatts(0)
            clamped_batt = max(
                -int(self._battery_max_discharge_mw),
                min(int(self._battery_max_charge_mw), int(self._battery_power_mw)),
            )
            if self._battery_soc_pct <= BATTERY_UVLO_SOC_PCT and clamped_batt < 0:
                clamped_batt = 0
            if self._battery_soc_pct >= BATTERY_MAX_SOC_PCT and clamped_batt > 0:
                clamped_batt = 0
            self._battery_power_mw = MilliWatts(clamped_batt)
            if self._contactor_welded:
                self._wallbox_relay_closed = True
            if not self._wallbox_relay_closed:
                self._wallbox_power_mw = MilliWatts(0)
            else:
                self._wallbox_power_mw = MilliWatts(max(0, int(self._wallbox_power_mw)))
            if not self._heat_pump_relay_closed:
                self._heat_pump_power_mw = MilliWatts(0)
            else:
                self._heat_pump_power_mw = MilliWatts(max(0, int(self._heat_pump_power_mw)))
        if self._wallbox_power_mw == 0:
            if self._zero_current_since_ms is None:
                self._zero_current_since_ms = now_ms
        else:
            self._zero_current_since_ms = None

    def _check_bus_transaction(self, now_ms: TimestampMs) -> ErrorCode | None:
        if self._pending_latency_spikes:
            spike_ms = self._pending_latency_spikes.popleft()
            self._last_tx_latency_ms = DurationMs(spike_ms)
            if spike_ms > LATENCY_TIMEOUT_MS:
                return ErrorCode.LATENCY_TIMEOUT
        else:
            self._last_tx_latency_ms = DurationMs(0)
            legacy_latency = self._current_latency_ms(now_ms)
            if legacy_latency > 0:
                self._last_tx_latency_ms = legacy_latency
                if legacy_latency > LATENCY_TIMEOUT_MS:
                    return ErrorCode.LATENCY_TIMEOUT

        if self._pending_crc_errors > 0:
            self._pending_crc_errors -= 1
            self._consecutive_crc_errors += 1
            if self._consecutive_crc_errors >= CRC_BACKPRESSURE_THRESHOLD:
                self._bus_backpressure_active = True
                self._backpressure_clear_armed = False
                return ErrorCode.BUS_BACKPRESSURE
            return ErrorCode.CRC_ERROR
        if not self._bus_backpressure_active:
            self._consecutive_crc_errors = 0
        elif self._backpressure_clear_armed:
            self._bus_backpressure_active = False
            self._backpressure_clear_armed = False
            self._consecutive_crc_errors = 0
        return None

    def _apply_noise_mw(self, value_mw: MilliWatts, *, now_ms: TimestampMs, unidirectional: bool) -> MilliWatts:
        if self._sensor_noise_magnitude <= 0.0 or (
            self._sensor_noise_until_ms is not None and now_ms >= self._sensor_noise_until_ms
        ):
            return value_mw
        noise_mw = float(watts_to_mw(self._sensor_noise_magnitude))
        noisy_val = round(float(value_mw) + self._rng.uniform(-noise_mw, noise_mw))
        if unidirectional:
            noisy_val = max(0, noisy_val)
        return MilliWatts(noisy_val)

    def set_grid_and_pv(
        self,
        pv_generation_w: float,
        base_house_load_w: float,
        tariff_zone: TariffZone = TariffZone.NORMAL,
        *,
        control_bus_voltage_v: float | None = None,
    ) -> None:
        pv_w = _validate_non_negative_finite(pv_generation_w, "pv_generation_w")
        house_w = _validate_non_negative_finite(base_house_load_w, "base_house_load_w")
        if control_bus_voltage_v is not None:
            bus_v = _validate_non_negative_finite(control_bus_voltage_v, "control_bus_voltage_v")
            bus_mv = volts_to_mv(bus_v)
            self._control_bus_voltage_mv = bus_mv
            if bus_v >= BUS_MIN_VOLTAGE_V:
                self._nominal_bus_voltage_mv = bus_mv

        self._pv_generation_mw = watts_to_mw(pv_w)
        self._base_load_mw = watts_to_mw(house_w)
        self._tariff_zone = tariff_zone
        self._enforce_hardware_physics(
            self._last_time_ms if self._last_time_ms is not None else TimestampMs(0)
        )

    def set_battery_state(
        self,
        soc_pct: float,
        max_charge_w: float = 5000.0,
        max_discharge_w: float = 5000.0,
        capacity_wh: float = 10000.0,
    ) -> None:
        soc = _validate_non_negative_finite(soc_pct, "soc_pct")
        if soc > float(BATTERY_MAX_SOC_PCT):
            raise ValueError(f"soc_pct must be <= {BATTERY_MAX_SOC_PCT}, got {soc_pct!r}")
        max_chg_w = _validate_non_negative_finite(max_charge_w, "max_charge_w")
        max_dis_w = _validate_non_negative_finite(max_discharge_w, "max_discharge_w")
        cap_wh = _validate_non_negative_finite(capacity_wh, "capacity_wh")
        if cap_wh <= 0.0:
            raise ValueError(f"capacity_wh must be > 0, got {capacity_wh!r}")

        self._battery_soc_pct = soc
        self._battery_max_charge_mw = watts_to_mw(max_chg_w)
        self._battery_max_discharge_mw = watts_to_mw(max_dis_w)
        self._battery_capacity_wh = cap_wh
        self._enforce_hardware_physics(
            self._last_time_ms if self._last_time_ms is not None else TimestampMs(0)
        )

    def set_load_requests(
        self,
        ev_connected: bool,
        ev_requested_w: float,
        heat_pump_demand_w: float,
        critical_backup_load_w: float = 500.0,
    ) -> None:
        ev_w = _validate_non_negative_finite(ev_requested_w, "ev_requested_w")
        hp_w = _validate_non_negative_finite(heat_pump_demand_w, "heat_pump_demand_w")
        crit_w = _validate_non_negative_finite(critical_backup_load_w, "critical_backup_load_w")

        self._ev_connected = bool(ev_connected)
        self._wallbox_request_mw = watts_to_mw(ev_w)
        self._heat_pump_request_mw = watts_to_mw(hp_w)
        self._critical_backup_load_mw = watts_to_mw(crit_w)
        self._enforce_hardware_physics(
            self._last_time_ms if self._last_time_ms is not None else TimestampMs(0)
        )

    def inject_fault(
        self,
        fault_type: FaultType,
        *,
        count: int = 1,
        duration_ms: int = 0,
        magnitude: float = 0.0,
        now_ms: TimestampMs | None = None,
    ) -> None:
        if count < 0:
            raise ValueError(f"count must be non-negative, got {count!r}")
        if duration_ms < 0:
            raise ValueError(f"duration_ms must be non-negative, got {duration_ms!r}")
        mag = _validate_finite(magnitude, "magnitude")
        base_ms: TimestampMs = (
            now_ms
            if now_ms is not None
            else (self._last_time_ms if self._last_time_ms is not None else TimestampMs(0))
        )

        if fault_type == FaultType.CRC_ERROR:
            self._pending_crc_errors += max(0, int(count))
            return

        if fault_type == FaultType.CONTACT_BOUNCE:
            if duration_ms > 0:
                self._contact_bounce_until_ms = TimestampMs(int(base_ms) + int(duration_ms))
            else:
                self._contact_bounce_until_ms = None
            self._contact_bounce_remaining_steps = 0
            return

        if fault_type == FaultType.VOLTAGE_SAG:
            self._control_bus_voltage_mv = volts_to_mv(max(0.0, mag))
            self._voltage_sag_until_ms = (
                TimestampMs(int(base_ms) + int(duration_ms)) if duration_ms > 0 else None
            )
            self._enforce_hardware_physics(base_ms)
            return

        if fault_type == FaultType.SENSOR_NOISE:
            self._sensor_noise_magnitude = max(0.0, mag)
            self._sensor_noise_until_ms = (
                TimestampMs(int(base_ms) + int(duration_ms)) if duration_ms > 0 else None
            )
            return

        if fault_type == FaultType.LATENCY_SPIKE:
            spike_ms = (
                round(mag)
                if mag > 0.0
                else (int(duration_ms) if duration_ms > 0 else 150)
            )
            for _ in range(max(0, int(count))):
                self._pending_latency_spikes.append(spike_ms)
            return

        raise ValueError(f"Unsupported fault_type: {fault_type!r}")

    def clear_faults(self) -> None:
        self._control_bus_voltage_mv = self._nominal_bus_voltage_mv
        self._voltage_sag_until_ms = None
        self._pending_latency_spikes.clear()
        self._latency_spike_ms = DurationMs(0)
        self._latency_spike_until_ms = None
        self._last_tx_latency_ms = DurationMs(0)
        self._contact_bounce_remaining_steps = 0
        self._contact_bounce_until_ms = None
        self._sensor_noise_magnitude = 0.0
        self._sensor_noise_until_ms = None
        self._pending_crc_errors = 0
        if self._bus_backpressure_active:
            self._backpressure_clear_armed = True
        self._enforce_hardware_physics(
            self._last_time_ms if self._last_time_ms is not None else TimestampMs(0)
        )

    def advance_time(self, now_ms: TimestampMs) -> None:
        dt_ms = 0 if self._last_time_ms is None else max(0, int(now_ms) - int(self._last_time_ms))
        self._last_time_ms = now_ms
        if dt_ms > 0 and self._battery_capacity_wh > 0.0 and self._battery_power_mw != 0:
            delta_wh = float(mw_to_watts(self._battery_power_mw)) * (dt_ms / MS_PER_HOUR)
            delta_soc_pct = (delta_wh / self._battery_capacity_wh) * 100.0
            new_soc = self._battery_soc_pct + delta_soc_pct
            if self._battery_power_mw < 0 and self._battery_soc_pct >= BATTERY_UVLO_SOC_PCT:
                new_soc = max(BATTERY_UVLO_SOC_PCT, new_soc)
            self._battery_soc_pct = max(0.0, min(BATTERY_MAX_SOC_PCT, new_soc))
        if self._contact_bounce_remaining_steps > 0:
            self._contact_bounce_remaining_steps -= 1
        if self._contact_bounce_until_ms is not None and now_ms >= self._contact_bounce_until_ms:
            self._contact_bounce_until_ms = None
        if self._voltage_sag_until_ms is not None and now_ms >= self._voltage_sag_until_ms:
            self._voltage_sag_until_ms = None
            self._control_bus_voltage_mv = self._nominal_bus_voltage_mv
        if self._sensor_noise_until_ms is not None and now_ms >= self._sensor_noise_until_ms:
            self._sensor_noise_until_ms = None
            self._sensor_noise_magnitude = 0.0
        if self._latency_spike_until_ms is not None and now_ms >= self._latency_spike_until_ms:
            self._latency_spike_until_ms = None
            self._latency_spike_ms = DurationMs(0)
        self._enforce_hardware_physics(now_ms)

    def read_meter_registers(self, now_ms: TimestampMs) -> BusReadResult:
        err = self._check_bus_transaction(now_ms)
        latency_ms = self._last_tx_latency_ms
        if err is not None:
            return BusReadResult(ok=False, registers=None, error_code=err, latency_ms=latency_ms, backpressure_active=self._bus_backpressure_active)
        pv_mw = self._apply_noise_mw(self._pv_generation_mw, now_ms=now_ms, unidirectional=True)
        base_mw = self._apply_noise_mw(self._base_load_mw, now_ms=now_ms, unidirectional=True)
        crit_mw = self._apply_noise_mw(self._critical_backup_load_mw, now_ms=now_ms, unidirectional=True)
        wb_mw = self._apply_noise_mw(self._wallbox_power_mw, now_ms=now_ms, unidirectional=True)
        hp_mw = self._apply_noise_mw(self._heat_pump_power_mw, now_ms=now_ms, unidirectional=True)
        batt_mw = self._apply_noise_mw(self._battery_power_mw, now_ms=now_ms, unidirectional=False)
        wb_ma = mw_to_ma(wb_mw, phases=self._wallbox_phases, phase_voltage_v=self._active_phase_voltage_v())
        registers = MeterRegistersMW(
            pv_generation_mw=pv_mw, base_house_load_mw=base_mw, critical_backup_load_mw=crit_mw,
            wallbox_power_mw=wb_mw, wallbox_current_ma=wb_ma, wallbox_phases=self._wallbox_phases,
            wallbox_relay_closed=self._wallbox_relay_closed, heat_pump_power_mw=hp_mw,
            heat_pump_relay_closed=self._heat_pump_relay_closed,
            emergency_backup_relay_closed=self._emergency_backup_relay_closed,
            emergency_bus_powered=self._backup_bus_powered, battery_power_mw=batt_mw,
            battery_soc_pct=self._battery_soc_pct, battery_max_charge_mw=self._battery_max_charge_mw,
            battery_max_discharge_mw=self._battery_max_discharge_mw, battery_capacity_wh=self._battery_capacity_wh,
            ev_connected=self._ev_connected, ev_requested_mw=self._wallbox_request_mw,
            heat_pump_demand_mw=self._heat_pump_request_mw, tariff_zone=self._tariff_zone,
            control_bus_voltage_mv=self._control_bus_voltage_mv, contactor_welded=self._contactor_welded,
            contact_bounce_active=self.is_contact_bounce_active(),
            elapsed_zero_current_ms=self.get_elapsed_zero_current_ms(now_ms),
            consecutive_crc_errors=self._consecutive_crc_errors,
            bus_backpressure_active=self._bus_backpressure_active, now_ms=now_ms,
        )
        return BusReadResult(ok=True, registers=registers, error_code=None, latency_ms=latency_ms, backpressure_active=self._bus_backpressure_active)

    def capture_actuator_snapshot(self) -> ActuatorSnapshotMW:
        return ActuatorSnapshotMW(
            wallbox_power_mw=self._wallbox_power_mw, wallbox_current_ma=self._current_wallbox_ma(),
            wallbox_phases=self._wallbox_phases, wallbox_relay_closed=self._wallbox_relay_closed,
            heat_pump_power_mw=self._heat_pump_power_mw, heat_pump_relay_closed=self._heat_pump_relay_closed,
            battery_power_mw=self._battery_power_mw,
        )

    def restore_actuator_snapshot(self, snapshot: ActuatorSnapshotMW, now_ms: TimestampMs) -> None:
        self._wallbox_power_mw = snapshot.wallbox_power_mw
        self._wallbox_phases = snapshot.wallbox_phases
        self._wallbox_relay_closed = snapshot.wallbox_relay_closed
        self._heat_pump_power_mw = snapshot.heat_pump_power_mw
        self._heat_pump_relay_closed = snapshot.heat_pump_relay_closed
        self._battery_power_mw = snapshot.battery_power_mw
        self._enforce_hardware_physics(now_ms)

    def write_actuator_register(self, cmd: ActuatorRegisterCmdMW, now_ms: TimestampMs) -> LayerWriteResult:
        err = self._check_bus_transaction(now_ms)
        latency_ms = self._last_tx_latency_ms
        if err is not None:
            return LayerWriteResult(ok=False, error_code=err, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        if not self._coils_ok():
            self._enforce_hardware_physics(now_ms)
            return LayerWriteResult(ok=False, error_code=self._coil_failure_error(), latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        if cmd.target == ActuatorTarget.WALLBOX:
            self._wallbox_relay_closed = cmd.relay_closed
            self._wallbox_power_mw = MilliWatts(max(0, int(cmd.power_mw))) if cmd.relay_closed else MilliWatts(0)
        elif cmd.target == ActuatorTarget.HEAT_PUMP:
            self._heat_pump_relay_closed = cmd.relay_closed
            self._heat_pump_power_mw = MilliWatts(max(0, int(cmd.power_mw))) if cmd.relay_closed else MilliWatts(0)
        elif cmd.target == ActuatorTarget.BATTERY:
            self._battery_power_mw = cmd.power_mw if cmd.relay_closed else MilliWatts(0)
        self._enforce_hardware_physics(now_ms)
        return LayerWriteResult(ok=True, error_code=None, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)

    def set_wallbox_phase(self, target_phases: WallboxPhase, now_ms: TimestampMs) -> LayerWriteResult:
        err = self._check_bus_transaction(now_ms)
        latency_ms = self._last_tx_latency_ms
        if err is not None:
            return LayerWriteResult(ok=False, error_code=err, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        if self._contactor_welded:
            return LayerWriteResult(ok=False, error_code=ErrorCode.CONTACTOR_WELDED, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        if target_phases == self._wallbox_phases:
            return LayerWriteResult(ok=True, error_code=None, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        if not self._coils_ok():
            self._enforce_hardware_physics(now_ms)
            return LayerWriteResult(ok=False, error_code=self._coil_failure_error(), latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        unsafe_to_switch = (
            self._wallbox_power_mw > 0
            or self._wallbox_relay_closed
            or self.get_elapsed_zero_current_ms(now_ms) < PHASE_SWITCH_DEAD_TIME_MS
            or self.is_contact_bounce_active()
        )
        if unsafe_to_switch:
            self._contactor_welded = True
            return LayerWriteResult(ok=False, error_code=ErrorCode.CONTACTOR_WELDED, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)
        self._wallbox_phases = target_phases
        return LayerWriteResult(ok=True, error_code=None, latency_ms=latency_ms, rolled_back=False, backpressure_active=self._bus_backpressure_active, phase_switch_in_progress=False, active_wallbox_phases=self._wallbox_phases)

    def deenergize_all_coils(self, now_ms: TimestampMs) -> None:
        self._coils_commanded_deenergized = True
        self._enforce_hardware_physics(now_ms)

    def energize_normal_backup_coil(self, now_ms: TimestampMs) -> bool:
        if self._control_bus_voltage_mv < self._min_bus_voltage_mv():
            self._enforce_hardware_physics(now_ms)
            return False
        was_in_backup = self._coils_commanded_deenergized or self._emergency_backup_relay_closed
        self._coils_commanded_deenergized = False
        if was_in_backup:
            self._battery_power_mw = MilliWatts(0)
        self._enforce_hardware_physics(now_ms)
        return True

    def get_control_bus_voltage_mv(self) -> MilliVolts:
        return self._control_bus_voltage_mv

    def is_bus_backpressure_active(self) -> bool:
        return self._bus_backpressure_active

    def get_active_wallbox_phases(self) -> WallboxPhase:
        return self._wallbox_phases

    def is_contactor_welded(self) -> bool:
        return self._contactor_welded

    def is_contact_bounce_active(self) -> bool:
        return self._contact_bounce_remaining_steps > 0 or (
            self._contact_bounce_until_ms is not None
            and (self._last_time_ms is None or self._last_time_ms < self._contact_bounce_until_ms)
        )

    def get_elapsed_zero_current_ms(self, now_ms: TimestampMs) -> DurationMs:
        if self._zero_current_since_ms is None or self._wallbox_power_mw > 0:
            return DurationMs(0)
        return DurationMs(max(0, int(now_ms) - int(self._zero_current_since_ms)))

    def get_physical_snapshot(self) -> PhysicalSnapshotDict:
        active_crit_mw = self._critical_backup_load_mw if self._backup_bus_powered else MilliWatts(0)
        net_grid_import_mw = MilliWatts(int(active_crit_mw) + int(self._base_load_mw) + int(self._wallbox_power_mw) + int(self._heat_pump_power_mw) + int(self._battery_power_mw) - int(self._pv_generation_mw)) if self._grid_connected else MilliWatts(0)
        return {
            "net_grid_import_w": float(mw_to_watts(net_grid_import_mw)),
            "pv_generation_w": float(mw_to_watts(self._pv_generation_mw)),
            "base_house_load_w": float(mw_to_watts(self._base_load_mw)),
            "wallbox_power_w": float(mw_to_watts(self._wallbox_power_mw)),
            "wallbox_phases": self._wallbox_phases,
            "wallbox_relay_closed": self._wallbox_relay_closed,
            "heat_pump_power_w": float(mw_to_watts(self._heat_pump_power_mw)),
            "heat_pump_relay_closed": self._heat_pump_relay_closed,
            "emergency_backup_relay_closed": self._emergency_backup_relay_closed,
            "emergency_bus_powered": self._backup_bus_powered,
            "battery_power_w": float(mw_to_watts(self._battery_power_mw)),
            "battery_soc_pct": self._battery_soc_pct,
            "control_bus_voltage_v": float(mv_to_volts(self._control_bus_voltage_mv)),
            "contactor_welded": self._contactor_welded,
            "consecutive_crc_errors": self._consecutive_crc_errors,
            "bus_backpressure_active": self._bus_backpressure_active,
            "now_ms": int(self._last_time_ms if self._last_time_ms is not None else 0),
        }

__all__ = ["SimulatedBusHAL"]
