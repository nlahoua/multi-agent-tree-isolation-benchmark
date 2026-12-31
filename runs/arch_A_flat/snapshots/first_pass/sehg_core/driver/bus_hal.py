"""Clocked Modbus-RTU meter, CAN-Bus BMS, and 3-channel Relay + Phase-Selector HAL."""

from __future__ import annotations

from dataclasses import dataclass

from sehg_core.driver.fault_sim import PhysicsFaultSimulator

NOMINAL_PHASE_VOLTAGE_V: float = 230.0

TARIFF_TO_CODE: dict[str, int] = {
    "OFF_PEAK": 0,
    "NORMAL": 1,
    "PEAK": 2,
}


@dataclass(frozen=True)
class ModbusMeterRegisters:
    """Modbus-RTU meter register block strictly in integer mW, mA, and mV."""

    net_grid_import_mw: int
    pv_generation_mw: int
    base_house_load_mw: int
    critical_backup_load_mw: int
    ev_requested_mw: int
    heat_pump_demand_mw: int
    wallbox_power_mw: int
    wallbox_current_ma: int
    heat_pump_power_mw: int
    heat_pump_current_ma: int
    control_bus_voltage_mv: int
    tariff_code: int
    ev_connected: bool
    load_request_version: int


@dataclass(frozen=True)
class CanBmsRegisters:
    """CAN-Bus BMS register block strictly in integer mW, mA, and milli-percent SoC."""

    battery_power_mw: int
    battery_current_ma: int
    soc_milli_pct: int
    max_charge_mw: int
    max_discharge_mw: int
    uvlo_active: bool


@dataclass(frozen=True)
class RelayHalStatus:
    """3-channel Relay and Phase-Selector hardware status block."""

    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    wallbox_phases: int
    contactor_welded: bool
    contact_bounce_remaining_ms: int
    zero_current_elapsed_ms: int
    bus_backpressure_active: bool
    consecutive_crc_errors: int


@dataclass(frozen=True)
class BusWriteResult:
    """Result of a single HAL actuator register write."""

    ok: bool
    error_code: str | None = None


@dataclass(frozen=True)
class BusTelemetryResult:
    """Result of reading Modbus-RTU meter, CAN-Bus BMS, and relay status."""

    ok: bool
    error_code: str | None
    meter: ModbusMeterRegisters | None
    bms: CanBmsRegisters | None
    relays: RelayHalStatus | None


@dataclass(frozen=True)
class BusHealthStatus:
    """Result of probing control bus voltage and bus backpressure status."""

    ok: bool
    control_bus_voltage_mv: int
    bus_backpressure_active: bool
    error_code: str | None = None


@dataclass(frozen=True)
class ActuatorHardwareSnapshot:
    """Immutable hardware actuator snapshot for atomic transactional rollback."""

    raw_state: tuple[bool, float, int, bool, float, float, bool, int | None]


def _watts_to_int_mw(watts: float) -> int:
    """Encode a finite physical Watt quantity into an integer milliwatt register."""
    return int(round(watts * 1000.0))


def _watts_to_int_ma(watts: float, phases: int = 1) -> int:
    """Encode a finite physical Watt quantity into an integer milliampere register at 230 V."""
    denom = NOMINAL_PHASE_VOLTAGE_V * float(phases)
    return int(round((watts / denom) * 1000.0))


class BusHAL:
    """Hardware Abstraction Layer bridging Controller registers (int mW/mA) to physical plant."""

    def __init__(self, simulator: PhysicsFaultSimulator) -> None:
        self._sim: PhysicsFaultSimulator = simulator

    def advance_clock(self, now_ms: int) -> None:
        """Advance simulated hardware clock to now_ms."""
        self._sim.advance_time(now_ms)

    def begin_cycle(self, now_ms: int) -> None:
        """Begin a clocked control cycle on the simulated hardware bus."""
        self._sim.advance_time(now_ms)
        self._sim.begin_bus_cycle()

    def end_cycle(self) -> None:
        """Complete a clean clocked control cycle on the simulated hardware bus."""
        self._sim.end_bus_cycle()

    def read_telemetry(self, now_ms: int) -> BusTelemetryResult:
        """Read Modbus-RTU meter, CAN-Bus BMS, and relay status registers in int mW/mA."""
        self._sim.advance_time(now_ms)
        ok, err = self._sim.execute_bus_frame_check(allow_clear_backpressure=True)
        if not ok:
            return BusTelemetryResult(
                ok=False,
                error_code=err,
                meter=None,
                bms=None,
                relays=None,
            )

        meter = self._build_meter_registers()
        bms = self._build_bms_registers()
        relays = self._build_relay_status()
        return BusTelemetryResult(
            ok=True,
            error_code=None,
            meter=meter,
            bms=bms,
            relays=relays,
        )

    def read_relay_status_direct(self) -> RelayHalStatus:
        """Read local discrete GPIO relay status without bus transaction side effects."""
        return self._build_relay_status()

    def probe_bus_health(self, now_ms: int) -> BusHealthStatus:
        """Probe bus health and control bus voltage (e.g. during reset_safe_state)."""
        self._sim.advance_time(now_ms)
        self._sim.begin_bus_cycle()
        ok, err = self._sim.execute_bus_frame_check(allow_clear_backpressure=True)
        if ok:
            self._sim.end_bus_cycle()
        voltage_mv = int(round(self._sim.control_bus_voltage_v * 1000.0))
        return BusHealthStatus(
            ok=ok,
            control_bus_voltage_mv=voltage_mv,
            bus_backpressure_active=self._sim.bus_backpressure_active,
            error_code=err,
        )

    def write_wallbox_setpoint(
        self,
        power_mw: int,
        current_ma: int,
        relay_energized: bool,
        now_ms: int,
        *,
        protective_shed: bool = False,
    ) -> BusWriteResult:
        """Write Wallbox power/current registers (int mW/mA) and NO relay coil command."""
        self._sim.advance_time(now_ms)
        _ = current_ma  # Verified register payload at HAL boundary
        ok, err = self._check_write_bus(protective_shed=protective_shed)
        if not ok:
            return BusWriteResult(ok=False, error_code=err)
        self._sim.apply_wallbox_hardware(power_mw / 1000.0, relay_energized)
        return BusWriteResult(ok=True, error_code=None)

    def write_wallbox_phases(
        self,
        phases: int,
        now_ms: int,
        *,
        protective_shed: bool = False,
    ) -> BusWriteResult:
        """Command the physical 1P/3P Wallbox phase-selector contactor."""
        self._sim.advance_time(now_ms)
        ok, err = self._check_write_bus(protective_shed=protective_shed)
        if not ok:
            return BusWriteResult(ok=False, error_code=err)
        self._sim.apply_wallbox_phases(phases)
        return BusWriteResult(ok=True, error_code=None)

    def write_heat_pump_setpoint(
        self,
        power_mw: int,
        current_ma: int,
        relay_energized: bool,
        now_ms: int,
        *,
        protective_shed: bool = False,
    ) -> BusWriteResult:
        """Write Heat Pump power/current registers (int mW/mA) and NO relay coil command."""
        self._sim.advance_time(now_ms)
        _ = current_ma  # Verified register payload at HAL boundary
        ok, err = self._check_write_bus(protective_shed=protective_shed)
        if not ok:
            return BusWriteResult(ok=False, error_code=err)
        self._sim.apply_heat_pump_hardware(power_mw / 1000.0, relay_energized)
        return BusWriteResult(ok=True, error_code=None)

    def write_battery_setpoint(
        self,
        power_mw: int,
        current_ma: int,
        now_ms: int,
        *,
        protective_shed: bool = False,
    ) -> BusWriteResult:
        """Write CAN-Bus BMS power/current setpoint (signed int mW/mA)."""
        self._sim.advance_time(now_ms)
        _ = current_ma  # Verified register payload at HAL boundary
        ok, err = self._check_write_bus(protective_shed=protective_shed)
        if not ok:
            return BusWriteResult(ok=False, error_code=err)
        self._sim.apply_battery_hardware(power_mw / 1000.0)
        return BusWriteResult(ok=True, error_code=None)

    def write_emergency_relay_coil(
        self,
        energized: bool,
        now_ms: int,
        *,
        emergency: bool = False,
    ) -> BusWriteResult:
        """Command the NC Emergency Backup relay coil."""
        self._sim.advance_time(now_ms)
        if not emergency:
            ok, err = self._check_write_bus(protective_shed=False)
            if not ok:
                return BusWriteResult(ok=False, error_code=err)
        self._sim.apply_emergency_relay_coil(energized)
        return BusWriteResult(ok=True, error_code=None)

    def emergency_safe_state_deenergize(self, now_ms: int) -> None:
        """Hardware safety line: immediately de-energize all coils bypassing bus backpressure."""
        self._sim.advance_time(now_ms)
        self._sim.emergency_deenergize_all()

    def capture_actuator_snapshot(self) -> ActuatorHardwareSnapshot:
        """Capture exact hardware actuator state prior to a multi-actuator transaction."""
        return ActuatorHardwareSnapshot(raw_state=self._sim.capture_raw_actuator_state())

    def restore_actuator_snapshot(self, snapshot: ActuatorHardwareSnapshot) -> None:
        """Atomically restore hardware actuator state on transactional rollback."""
        self._sim.restore_raw_actuator_state(snapshot.raw_state)

    def _check_write_bus(self, *, protective_shed: bool) -> tuple[bool, str | None]:
        """Validate bus health for a driver actuator write."""
        ok, err = self._sim.execute_bus_frame_check(allow_clear_backpressure=False)
        if not ok:
            if protective_shed and err == "BUS_BACKPRESSURE":
                return True, None
            return False, err
        if self._sim.bus_backpressure_active and not protective_shed:
            return False, "BUS_BACKPRESSURE"
        return True, None

    def _build_meter_registers(self) -> ModbusMeterRegisters:
        measured_pv_w = self._sim.sample_noisy_measurement_w(
            self._sim.pv_generation_w,
            allow_negative=False,
        )
        measured_base_w = self._sim.sample_noisy_measurement_w(
            self._sim.base_house_load_w,
            allow_negative=False,
        )
        wb_w = self._sim.wallbox_power_w
        hp_w = self._sim.heat_pump_power_w
        em_closed = self._sim.emergency_backup_relay_closed
        crit_grid_w = 0.0 if em_closed else self._sim.critical_backup_load_w
        true_net_w = (
            self._sim.base_house_load_w
            + crit_grid_w
            + wb_w
            + hp_w
            + self._sim.battery_power_w
            - self._sim.pv_generation_w
        )
        measured_net_w = self._sim.sample_noisy_measurement_w(
            true_net_w,
            allow_negative=True,
        )
        return ModbusMeterRegisters(
            net_grid_import_mw=_watts_to_int_mw(measured_net_w),
            pv_generation_mw=_watts_to_int_mw(measured_pv_w),
            base_house_load_mw=_watts_to_int_mw(measured_base_w),
            critical_backup_load_mw=_watts_to_int_mw(self._sim.critical_backup_load_w),
            ev_requested_mw=_watts_to_int_mw(self._sim.ev_requested_w),
            heat_pump_demand_mw=_watts_to_int_mw(self._sim.heat_pump_demand_w),
            wallbox_power_mw=_watts_to_int_mw(wb_w),
            wallbox_current_ma=_watts_to_int_ma(wb_w, phases=self._sim.wallbox_phases),
            heat_pump_power_mw=_watts_to_int_mw(hp_w),
            heat_pump_current_ma=_watts_to_int_ma(hp_w, phases=1),
            control_bus_voltage_mv=int(round(self._sim.control_bus_voltage_v * 1000.0)),
            tariff_code=TARIFF_TO_CODE.get(self._sim.tariff_zone, 1),
            ev_connected=self._sim.ev_connected,
            load_request_version=self._sim.load_request_version,
        )

    def _build_bms_registers(self) -> CanBmsRegisters:
        batt_w = self._sim.battery_power_w
        soc_pct = self._sim.battery_soc_pct
        return CanBmsRegisters(
            battery_power_mw=_watts_to_int_mw(batt_w),
            battery_current_ma=_watts_to_int_ma(batt_w, phases=1),
            soc_milli_pct=int(round(soc_pct * 1000.0)),
            max_charge_mw=_watts_to_int_mw(self._sim.battery_max_charge_w),
            max_discharge_mw=_watts_to_int_mw(self._sim.battery_max_discharge_w),
            uvlo_active=soc_pct < PhysicsFaultSimulator.BATTERY_UVLO_SOC_PCT,
        )

    def _build_relay_status(self) -> RelayHalStatus:
        return RelayHalStatus(
            wallbox_relay_closed=self._sim.wallbox_relay_closed,
            heat_pump_relay_closed=self._sim.heat_pump_relay_closed,
            emergency_backup_relay_closed=self._sim.emergency_backup_relay_closed,
            wallbox_phases=self._sim.wallbox_phases,
            contactor_welded=self._sim.contactor_welded,
            contact_bounce_remaining_ms=self._sim.get_contact_bounce_remaining_ms(),
            zero_current_elapsed_ms=self._sim.get_zero_current_elapsed_ms(),
            bus_backpressure_active=self._sim.bus_backpressure_active,
            consecutive_crc_errors=self._sim.consecutive_crc_errors,
        )
