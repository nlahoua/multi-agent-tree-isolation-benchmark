from __future__ import annotations

import math
from typing import TypedDict

from sehg_core.driver.fault_sim import PhysicsFaultSimulator


class MeterRegisters(TypedDict):
    """Fixed-point smart-meter register snapshot."""

    net_grid_import_mw: int
    pv_generation_mw: int
    base_house_load_mw: int
    critical_backup_load_mw: int
    wallbox_power_mw: int
    wallbox_phases: int
    heat_pump_power_mw: int
    ev_connected: bool
    ev_requested_mw: int
    heat_pump_demand_mw: int
    tariff_zone: str


class BMSRegisters(TypedDict):
    """Fixed-point battery management system telemetry registers."""

    battery_power_mw: int
    battery_soc_millipct: int
    max_charge_mw: int
    max_discharge_mw: int
    capacity_mwh: int


class BMSLimitsRegisters(TypedDict):
    """Fixed-point battery limits and SoC registers."""

    battery_soc_millipct: int
    max_charge_mw: int
    max_discharge_mw: int
    capacity_mwh: int


class RelayStatusRegisters(TypedDict):
    """Relay, coil, contactor, and bus diagnostic registers."""

    wallbox_relay_closed: bool
    wallbox_coil_energized: bool
    wallbox_phases: int
    heat_pump_relay_closed: bool
    heat_pump_coil_energized: bool
    emergency_backup_relay_closed: bool
    emergency_backup_coil_energized: bool
    emergency_bus_powered: bool
    control_bus_voltage_mv: int
    contactor_welded: bool
    contact_bounce_remaining_ms: int
    elapsed_zero_current_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool


class ActuatorRegisterSnapshot(TypedDict):
    """Atomic snapshot of commanded actuator registers for rollback."""

    wallbox_power_mw: int
    wallbox_current_ma: int
    wallbox_coil_energized: bool
    wallbox_phases: int
    heat_pump_power_mw: int
    heat_pump_current_ma: int
    heat_pump_coil_energized: bool
    battery_power_mw: int
    battery_current_ma: int
    emergency_backup_coil_energized: bool


class BusTelemetryResult(TypedDict):
    """Result envelope for a full bus telemetry read transaction."""

    ok: bool
    error: str | None
    timestamp_ms: int
    meter: MeterRegisters | None
    bms: BMSRegisters | None
    relays: RelayStatusRegisters | None


class BusSafetyStatusResult(TypedDict):
    """Result envelope for a hardware safety status read transaction."""

    ok: bool
    error: str | None
    timestamp_ms: int
    relays: RelayStatusRegisters | None
    control_bus_voltage_mv: int
    contactor_welded: bool
    bus_backpressure_active: bool
    consecutive_crc_errors: int


class BusWriteResult(TypedDict):
    """Result envelope for a bus actuator write transaction."""

    ok: bool
    error: str | None
    timestamp_ms: int


def _require_int(value: object, name: str = "value") -> int:
    """Validate that a value is a strict int (rejecting bool and non-int)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_bool(value: object, name: str = "value") -> bool:
    """Validate that a value is a strict bool."""
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _to_milli_int(value: float | int, name: str = "value") -> int:
    """Convert a finite SI float/int quantity to fixed-point milli-units."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be an int or float, got {type(value).__name__}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return int(round(numeric * 1000.0))


def _milli_to_si(value: int, name: str = "value") -> float:
    """Convert a strict fixed-point milli-unit integer to SI float."""
    return _require_int(value, name) / 1000.0


def _validate_non_negative_timestamp(now_ms: object) -> int:
    """Validate a monotonic millisecond timestamp as a non-negative strict int."""
    ts = _require_int(now_ms, "now_ms")
    if ts < 0:
        raise ValueError(f"now_ms must be non-negative, got {ts}")
    return ts


class BusHAL:
    """Integer-boundary hardware abstraction layer over PhysicsFaultSimulator."""

    def __init__(self, sim: PhysicsFaultSimulator) -> None:
        """Initialize the BusHAL with a physics fault simulator instance."""
        self._sim: PhysicsFaultSimulator = sim
        self._wallbox_current_ma: int = 0
        self._heat_pump_current_ma: int = 0
        self._battery_current_ma: int = 0

    def advance_clock(self, now_ms: int) -> None:
        """Advance the simulator clock to now_ms."""
        ts = _validate_non_negative_timestamp(now_ms)
        self._sim.advance_clock(ts)

    def _read_relays_snapshot(self) -> RelayStatusRegisters:
        """Construct RelayStatusRegisters from current simulator hardware lines."""
        sim = self._sim
        return RelayStatusRegisters(
            wallbox_relay_closed=_require_bool(sim.wallbox_relay_closed, "wallbox_relay_closed"),
            wallbox_coil_energized=_require_bool(
                sim.wallbox_coil_energized, "wallbox_coil_energized"
            ),
            wallbox_phases=_require_int(sim.wallbox_phases, "wallbox_phases"),
            heat_pump_relay_closed=_require_bool(
                sim.heat_pump_relay_closed, "heat_pump_relay_closed"
            ),
            heat_pump_coil_energized=_require_bool(
                sim.heat_pump_coil_energized, "heat_pump_coil_energized"
            ),
            emergency_backup_relay_closed=_require_bool(
                sim.emergency_backup_relay_closed, "emergency_backup_relay_closed"
            ),
            emergency_backup_coil_energized=_require_bool(
                sim.emergency_backup_coil_energized, "emergency_backup_coil_energized"
            ),
            emergency_bus_powered=_require_bool(
                sim.emergency_bus_powered, "emergency_bus_powered"
            ),
            control_bus_voltage_mv=_to_milli_int(
                sim.control_bus_voltage_v, "control_bus_voltage_v"
            ),
            contactor_welded=_require_bool(sim.contactor_welded, "contactor_welded"),
            contact_bounce_remaining_ms=_require_int(
                sim.contact_bounce_remaining_ms, "contact_bounce_remaining_ms"
            ),
            elapsed_zero_current_ms=_require_int(
                sim.elapsed_zero_current_ms, "elapsed_zero_current_ms"
            ),
            consecutive_crc_errors=_require_int(
                sim.consecutive_crc_errors, "consecutive_crc_errors"
            ),
            bus_backpressure_active=_require_bool(
                sim.bus_backpressure_active, "bus_backpressure_active"
            ),
        )

    def read_bus_telemetry(self, now_ms: int) -> BusTelemetryResult:
        """Read full meter, BMS, and relay telemetry via a fault-checked bus transaction."""
        ts = _validate_non_negative_timestamp(now_ms)
        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusTelemetryResult(
                ok=False,
                error=error,
                timestamp_ms=ts,
                meter=None,
                bms=None,
                relays=None,
            )

        sim = self._sim
        # Sample power sensors in fixed deterministic order to preserve PRNG reproducibility.
        net_grid_import_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.net_grid_import_w), "net_grid_import_w"
        )
        pv_generation_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.pv_generation_w), "pv_generation_w"
        )
        base_house_load_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.base_house_load_w), "base_house_load_w"
        )
        critical_backup_load_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.critical_backup_load_w), "critical_backup_load_w"
        )
        wallbox_power_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.wallbox_power_w), "wallbox_power_w"
        )
        heat_pump_power_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.heat_pump_power_w), "heat_pump_power_w"
        )
        battery_power_mw = _to_milli_int(
            sim.sample_sensor_power_w(sim.battery_power_w), "battery_power_w"
        )

        meter = MeterRegisters(
            net_grid_import_mw=net_grid_import_mw,
            pv_generation_mw=pv_generation_mw,
            base_house_load_mw=base_house_load_mw,
            critical_backup_load_mw=critical_backup_load_mw,
            wallbox_power_mw=wallbox_power_mw,
            wallbox_phases=_require_int(sim.wallbox_phases, "wallbox_phases"),
            heat_pump_power_mw=heat_pump_power_mw,
            ev_connected=_require_bool(sim.ev_connected, "ev_connected"),
            ev_requested_mw=_to_milli_int(sim.ev_requested_w, "ev_requested_w"),
            heat_pump_demand_mw=_to_milli_int(sim.heat_pump_demand_w, "heat_pump_demand_w"),
            tariff_zone=sim.tariff_zone,
        )
        bms = BMSRegisters(
            battery_power_mw=battery_power_mw,
            battery_soc_millipct=_to_milli_int(sim.battery_soc_pct, "battery_soc_pct"),
            max_charge_mw=_to_milli_int(sim.max_charge_w, "max_charge_w"),
            max_discharge_mw=_to_milli_int(sim.max_discharge_w, "max_discharge_w"),
            capacity_mwh=_to_milli_int(sim.capacity_wh, "capacity_wh"),
        )
        relays = self._read_relays_snapshot()

        return BusTelemetryResult(
            ok=True,
            error=None,
            timestamp_ms=ts,
            meter=meter,
            bms=bms,
            relays=relays,
        )

    def read_hardware_safety_status(self, now_ms: int) -> BusSafetyStatusResult:
        """Read hardware safety status via a bus transaction while exposing safety flags."""
        ts = _validate_non_negative_timestamp(now_ms)
        ok, error = self._sim.consume_bus_transaction(ts)

        sim = self._sim
        control_bus_voltage_mv = _to_milli_int(
            sim.control_bus_voltage_v, "control_bus_voltage_v"
        )
        contactor_welded = _require_bool(sim.contactor_welded, "contactor_welded")
        bus_backpressure_active = _require_bool(
            sim.bus_backpressure_active, "bus_backpressure_active"
        )
        consecutive_crc_errors = _require_int(
            sim.consecutive_crc_errors, "consecutive_crc_errors"
        )

        relays = self._read_relays_snapshot() if ok else None
        return BusSafetyStatusResult(
            ok=ok,
            error=error if not ok else None,
            timestamp_ms=ts,
            relays=relays,
            control_bus_voltage_mv=control_bus_voltage_mv,
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure_active,
            consecutive_crc_errors=consecutive_crc_errors,
        )

    def read_bms_limits_no_fault(self) -> BMSLimitsRegisters:
        """Read BMS limits and SoC directly without consuming a bus transaction."""
        sim = self._sim
        return BMSLimitsRegisters(
            battery_soc_millipct=_to_milli_int(sim.battery_soc_pct, "battery_soc_pct"),
            max_charge_mw=_to_milli_int(sim.max_charge_w, "max_charge_w"),
            max_discharge_mw=_to_milli_int(sim.max_discharge_w, "max_discharge_w"),
            capacity_mwh=_to_milli_int(sim.capacity_wh, "capacity_wh"),
        )

    def write_heat_pump_register(
        self,
        power_mw: int,
        current_ma: int,
        relay_coil_energized: bool,
        now_ms: int,
    ) -> BusWriteResult:
        """Write heat pump power, current, and relay coil registers."""
        p_mw = _require_int(power_mw, "power_mw")
        i_ma = _require_int(current_ma, "current_ma")
        coil = _require_bool(relay_coil_energized, "relay_coil_energized")
        ts = _validate_non_negative_timestamp(now_ms)
        if p_mw < 0:
            raise ValueError(f"heat pump power_mw must be non-negative, got {p_mw}")
        if i_ma < 0:
            raise ValueError(f"heat pump current_ma must be non-negative, got {i_ma}")

        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusWriteResult(ok=False, error=error, timestamp_ms=ts)

        self._sim.set_heat_pump(_milli_to_si(p_mw, "power_mw"), _milli_to_si(i_ma, "current_ma"), coil, ts)
        self._heat_pump_current_ma = i_ma
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def write_wallbox_register(
        self,
        power_mw: int,
        current_ma: int,
        relay_coil_energized: bool,
        now_ms: int,
    ) -> BusWriteResult:
        """Write wallbox power, current, and relay coil registers."""
        p_mw = _require_int(power_mw, "power_mw")
        i_ma = _require_int(current_ma, "current_ma")
        coil = _require_bool(relay_coil_energized, "relay_coil_energized")
        ts = _validate_non_negative_timestamp(now_ms)
        if p_mw < 0:
            raise ValueError(f"wallbox power_mw must be non-negative, got {p_mw}")
        if i_ma < 0:
            raise ValueError(f"wallbox current_ma must be non-negative, got {i_ma}")

        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusWriteResult(ok=False, error=error, timestamp_ms=ts)

        self._sim.set_wallbox(_milli_to_si(p_mw, "power_mw"), _milli_to_si(i_ma, "current_ma"), coil, ts)
        self._wallbox_current_ma = i_ma
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult:
        """Write wallbox phase configuration register (must be 1 or 3)."""
        phase_count = _require_int(phases, "phases")
        ts = _validate_non_negative_timestamp(now_ms)
        if phase_count not in (1, 3):
            raise ValueError(f"wallbox phases must be 1 or 3, got {phase_count}")

        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusWriteResult(ok=False, error=error, timestamp_ms=ts)

        self._sim.set_wallbox_phase(phase_count, ts)
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def write_battery_register(
        self,
        power_mw: int,
        current_ma: int,
        now_ms: int,
    ) -> BusWriteResult:
        """Write signed battery power and current registers."""
        p_mw = _require_int(power_mw, "power_mw")
        i_ma = _require_int(current_ma, "current_ma")
        ts = _validate_non_negative_timestamp(now_ms)

        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusWriteResult(ok=False, error=error, timestamp_ms=ts)

        self._sim.set_battery(_milli_to_si(p_mw, "power_mw"), _milli_to_si(i_ma, "current_ma"), ts)
        self._battery_current_ma = i_ma
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def write_emergency_backup_coil(
        self,
        relay_coil_energized: bool,
        now_ms: int,
    ) -> BusWriteResult:
        """Write emergency backup relay coil state register."""
        coil = _require_bool(relay_coil_energized, "relay_coil_energized")
        ts = _validate_non_negative_timestamp(now_ms)

        ok, error = self._sim.consume_bus_transaction(ts)
        if not ok:
            return BusWriteResult(ok=False, error=error, timestamp_ms=ts)

        self._sim.set_emergency_backup_coil(coil, ts)
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def deenergize_all_coils(self, now_ms: int) -> BusWriteResult:
        """De-energize all relay coils, bypassing bus fault injection."""
        ts = _validate_non_negative_timestamp(now_ms)
        self._sim.deenergize_all_coils(ts)
        self._wallbox_current_ma = 0
        self._heat_pump_current_ma = 0
        self._battery_current_ma = 0
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)

    def capture_actuator_state(self) -> ActuatorRegisterSnapshot:
        """Capture current commanded actuator registers without fault injection."""
        sim = self._sim
        return ActuatorRegisterSnapshot(
            wallbox_power_mw=_to_milli_int(sim.wallbox_power_w, "wallbox_power_w"),
            wallbox_current_ma=self._wallbox_current_ma,
            wallbox_coil_energized=_require_bool(
                sim.wallbox_coil_energized, "wallbox_coil_energized"
            ),
            wallbox_phases=_require_int(sim.wallbox_phases, "wallbox_phases"),
            heat_pump_power_mw=_to_milli_int(sim.heat_pump_power_w, "heat_pump_power_w"),
            heat_pump_current_ma=self._heat_pump_current_ma,
            heat_pump_coil_energized=_require_bool(
                sim.heat_pump_coil_energized, "heat_pump_coil_energized"
            ),
            battery_power_mw=_to_milli_int(sim.battery_power_w, "battery_power_w"),
            battery_current_ma=self._battery_current_ma,
            emergency_backup_coil_energized=_require_bool(
                sim.emergency_backup_coil_energized, "emergency_backup_coil_energized"
            ),
        )

    def rollback_actuators(
        self,
        snapshot: ActuatorRegisterSnapshot,
        now_ms: int,
    ) -> BusWriteResult:
        """Restore actuator registers from snapshot, bypassing faults and welding."""
        ts = _validate_non_negative_timestamp(now_ms)
        wb_power_mw = _require_int(snapshot["wallbox_power_mw"], "wallbox_power_mw")
        wb_current_ma = _require_int(snapshot["wallbox_current_ma"], "wallbox_current_ma")
        wb_coil = _require_bool(snapshot["wallbox_coil_energized"], "wallbox_coil_energized")
        wb_phases = _require_int(snapshot["wallbox_phases"], "wallbox_phases")
        hp_power_mw = _require_int(snapshot["heat_pump_power_mw"], "heat_pump_power_mw")
        hp_current_ma = _require_int(snapshot["heat_pump_current_ma"], "heat_pump_current_ma")
        hp_coil = _require_bool(
            snapshot["heat_pump_coil_energized"], "heat_pump_coil_energized"
        )
        bat_power_mw = _require_int(snapshot["battery_power_mw"], "battery_power_mw")
        bat_current_ma = _require_int(snapshot["battery_current_ma"], "battery_current_ma")
        eb_coil = _require_bool(
            snapshot["emergency_backup_coil_energized"], "emergency_backup_coil_energized"
        )

        if wb_power_mw < 0:
            raise ValueError(f"wallbox_power_mw must be non-negative, got {wb_power_mw}")
        if wb_current_ma < 0:
            raise ValueError(f"wallbox_current_ma must be non-negative, got {wb_current_ma}")
        if wb_phases not in (1, 3):
            raise ValueError(f"wallbox_phases must be 1 or 3, got {wb_phases}")
        if hp_power_mw < 0:
            raise ValueError(f"heat_pump_power_mw must be non-negative, got {hp_power_mw}")
        if hp_current_ma < 0:
            raise ValueError(f"heat_pump_current_ma must be non-negative, got {hp_current_ma}")

        self._sim.rollback_actuators(
            wallbox_power_w=_milli_to_si(wb_power_mw, "wallbox_power_mw"),
            wallbox_current_a=_milli_to_si(wb_current_ma, "wallbox_current_ma"),
            wallbox_coil_energized=wb_coil,
            wallbox_phases=wb_phases,
            heat_pump_power_w=_milli_to_si(hp_power_mw, "heat_pump_power_mw"),
            heat_pump_current_a=_milli_to_si(hp_current_ma, "heat_pump_current_ma"),
            heat_pump_coil_energized=hp_coil,
            battery_power_w=_milli_to_si(bat_power_mw, "battery_power_mw"),
            battery_current_a=_milli_to_si(bat_current_ma, "battery_current_ma"),
            emergency_backup_coil_energized=eb_coil,
            now_ms=ts,
        )
        self._wallbox_current_ma = wb_current_ma
        self._heat_pump_current_ma = hp_current_ma
        self._battery_current_ma = bat_current_ma
        return BusWriteResult(ok=True, error=None, timestamp_ms=ts)


__all__ = [
    "ActuatorRegisterSnapshot",
    "BMSLimitsRegisters",
    "BMSRegisters",
    "BusHAL",
    "BusSafetyStatusResult",
    "BusTelemetryResult",
    "BusWriteResult",
    "MeterRegisters",
    "RelayStatusRegisters",
]
