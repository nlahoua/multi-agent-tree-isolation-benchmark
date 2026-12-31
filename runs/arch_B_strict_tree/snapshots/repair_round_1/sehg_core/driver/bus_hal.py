from __future__ import annotations

from typing import Optional, Tuple, TypedDict

from sehg_core.driver.fault_sim import PhysicsFaultSimulator


class HALTelemetryFrame(TypedDict):
    ok: bool
    error_code: Optional[str]
    timestamp_ms: int
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    battery_power_w: float
    battery_soc_pct: float
    net_grid_import_w: float
    control_bus_voltage_v: float
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    elapsed_zero_current_ms: int


class HALActuatorResult(TypedDict):
    ok: bool
    error_code: Optional[str]
    applied_power_w: float
    relay_closed: bool
    active_phases: int
    contactor_welded: bool
    bus_backpressure_active: bool


class HALBusHealth(TypedDict):
    control_bus_voltage_v: float
    bus_backpressure_active: bool
    contactor_welded: bool
    consecutive_crc_errors: int
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    active_wallbox_phases: int
    elapsed_zero_current_ms: int


class HALBatterySpecs(TypedDict):
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float


class MeterRegisters(TypedDict):
    pv_generation_w: float
    base_house_load_w: float
    net_grid_import_w: float
    timestamp_ms: int


class BMSRegisters(TypedDict):
    battery_power_w: float
    battery_soc_pct: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float


class RelayStatusRegisters(TypedDict):
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool


class ActuatorRegisterSnapshot(TypedDict):
    wallbox_power_w: float
    wallbox_coil_energized: bool
    wallbox_phases: int
    heat_pump_power_w: float
    heat_pump_coil_energized: bool
    battery_power_w: float
    emergency_backup_coil_energized: bool


BMSLimitsRegisters = HALBatterySpecs
BusTelemetryResult = HALTelemetryFrame
BusSafetyStatusResult = HALBusHealth
BusWriteResult = HALActuatorResult


__all__ = [
    "HALTelemetryFrame",
    "HALActuatorResult",
    "HALBusHealth",
    "HALBatterySpecs",
    "MeterRegisters",
    "BMSRegisters",
    "RelayStatusRegisters",
    "BMSLimitsRegisters",
    "ActuatorRegisterSnapshot",
    "BusTelemetryResult",
    "BusSafetyStatusResult",
    "BusWriteResult",
    "BusHAL",
]


def _evaluate_write_status(
    bus_backpressure_active: bool,
    contactor_welded: bool,
    consecutive_crc_errors: int,
) -> Tuple[bool, Optional[str]]:
    if bus_backpressure_active:
        return False, "BUS_BACKPRESSURE"
    if contactor_welded:
        return False, "CONTACTOR_WELDED"
    if consecutive_crc_errors > 0:
        return False, "CRC_ERROR"
    return True, None


def _build_actuator_result(
    ok: bool,
    error_code: Optional[str],
    applied_power_w: float,
    relay_closed: bool,
    active_phases: int,
    contactor_welded: bool,
    bus_backpressure_active: bool,
) -> HALActuatorResult:
    return {
        "ok": ok,
        "error_code": error_code,
        "applied_power_w": applied_power_w,
        "relay_closed": relay_closed,
        "active_phases": active_phases,
        "contactor_welded": contactor_welded,
        "bus_backpressure_active": bus_backpressure_active,
    }


class BusHAL:
    """Hardware Abstraction Layer wrapping PhysicsFaultSimulator over Frozen Boundary B."""

    def __init__(self, sim: PhysicsFaultSimulator) -> None:
        self._sim: PhysicsFaultSimulator = sim
        self._rollback_snapshot: ActuatorRegisterSnapshot = self._capture_rollback_snapshot()

    def _capture_rollback_snapshot(self) -> ActuatorRegisterSnapshot:
        snap = self._sim.get_physical_snapshot()
        return {
            "wallbox_power_w": float(snap["wallbox_power_w"]),
            "wallbox_coil_energized": bool(snap["wallbox_relay_closed"]),
            "wallbox_phases": int(snap["wallbox_phases"]),
            "heat_pump_power_w": float(snap["heat_pump_power_w"]),
            "heat_pump_coil_energized": bool(snap["heat_pump_relay_closed"]),
            "battery_power_w": float(snap["battery_power_w"]),
            "emergency_backup_coil_energized": bool(snap["emergency_backup_relay_closed"]),
        }

    def advance_clock(self, now_ms: int) -> None:
        self._sim.advance_clock(now_ms)

    def read_telemetry(self, now_ms: int) -> HALTelemetryFrame:
        self._sim.advance_clock(now_ms)
        snap = self._sim.get_physical_snapshot()

        wallbox_relay_closed = bool(snap["wallbox_relay_closed"])
        heat_pump_relay_closed = bool(snap["heat_pump_relay_closed"])

        pv_generation_w = self._sim.sample_sensor_power_w(
            float(snap["pv_generation_w"]),
            unidirectional=True,
            relay_closed=True,
        )
        base_house_load_w = self._sim.sample_sensor_power_w(
            float(snap["base_house_load_w"]),
            unidirectional=True,
            relay_closed=True,
        )
        wallbox_power_w = self._sim.sample_sensor_power_w(
            float(snap["wallbox_power_w"]),
            unidirectional=True,
            relay_closed=wallbox_relay_closed,
        )
        heat_pump_power_w = self._sim.sample_sensor_power_w(
            float(snap["heat_pump_power_w"]),
            unidirectional=True,
            relay_closed=heat_pump_relay_closed,
        )
        battery_power_w = self._sim.sample_sensor_power_w(
            float(snap["battery_power_w"]),
            unidirectional=False,
            relay_closed=True,
        )
        net_grid_import_w = self._sim.sample_sensor_power_w(
            float(snap["net_grid_import_w"]),
            unidirectional=False,
            relay_closed=True,
        )

        snap_after = self._sim.get_physical_snapshot()
        bus_backpressure_active = bool(snap_after["bus_backpressure_active"])
        contactor_welded = bool(snap_after["contactor_welded"])
        consecutive_crc_errors = int(snap_after["consecutive_crc_errors"])
        elapsed_zero_current_ms = int(self._sim.get_elapsed_zero_current_ms())

        ok = (not bus_backpressure_active) and (consecutive_crc_errors == 0)
        error_code: Optional[str] = None
        if bus_backpressure_active:
            error_code = "BUS_BACKPRESSURE"
        elif consecutive_crc_errors > 0:
            error_code = "CRC_ERROR"

        if ok and not contactor_welded:
            self._rollback_snapshot = {
                "wallbox_power_w": float(snap_after["wallbox_power_w"]),
                "wallbox_coil_energized": bool(snap_after["wallbox_relay_closed"]),
                "wallbox_phases": int(snap_after["wallbox_phases"]),
                "heat_pump_power_w": float(snap_after["heat_pump_power_w"]),
                "heat_pump_coil_energized": bool(snap_after["heat_pump_relay_closed"]),
                "battery_power_w": float(snap_after["battery_power_w"]),
                "emergency_backup_coil_energized": bool(snap_after["emergency_backup_relay_closed"]),
            }

        return {
            "ok": ok,
            "error_code": error_code,
            "timestamp_ms": int(snap_after["now_ms"]),
            "pv_generation_w": pv_generation_w,
            "base_house_load_w": base_house_load_w,
            "wallbox_power_w": wallbox_power_w,
            "wallbox_phases": int(snap_after["wallbox_phases"]),
            "wallbox_relay_closed": bool(snap_after["wallbox_relay_closed"]),
            "heat_pump_power_w": heat_pump_power_w,
            "heat_pump_relay_closed": bool(snap_after["heat_pump_relay_closed"]),
            "battery_power_w": battery_power_w,
            "battery_soc_pct": float(snap_after["battery_soc_pct"]),
            "net_grid_import_w": net_grid_import_w,
            "control_bus_voltage_v": float(snap_after["control_bus_voltage_v"]),
            "emergency_backup_relay_closed": bool(snap_after["emergency_backup_relay_closed"]),
            "emergency_bus_powered": bool(snap_after["emergency_bus_powered"]),
            "bus_backpressure_active": bus_backpressure_active,
            "contactor_welded": contactor_welded,
            "consecutive_crc_errors": consecutive_crc_errors,
            "elapsed_zero_current_ms": elapsed_zero_current_ms,
        }

    def read_bus_health(self) -> HALBusHealth:
        snap = self._sim.get_physical_snapshot()
        return {
            "control_bus_voltage_v": float(snap["control_bus_voltage_v"]),
            "bus_backpressure_active": bool(snap["bus_backpressure_active"]),
            "contactor_welded": bool(snap["contactor_welded"]),
            "consecutive_crc_errors": int(snap["consecutive_crc_errors"]),
            "emergency_backup_relay_closed": bool(snap["emergency_backup_relay_closed"]),
            "emergency_bus_powered": bool(snap["emergency_bus_powered"]),
            "active_wallbox_phases": int(snap["wallbox_phases"]),
            "elapsed_zero_current_ms": int(self._sim.get_elapsed_zero_current_ms()),
        }

    def get_battery_specs(self) -> HALBatterySpecs:
        return {
            "max_charge_w": float(self._sim.battery_max_charge_w),
            "max_discharge_w": float(self._sim.battery_max_discharge_w),
            "capacity_wh": float(self._sim.battery_capacity_wh),
        }

    def write_heat_pump(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        snap_before = self._sim.get_physical_snapshot()
        if bool(snap_before["bus_backpressure_active"]):
            return _build_actuator_result(
                ok=False,
                error_code="BUS_BACKPRESSURE",
                applied_power_w=float(snap_before["heat_pump_power_w"]),
                relay_closed=bool(snap_before["heat_pump_relay_closed"]),
                active_phases=int(snap_before["wallbox_phases"]),
                contactor_welded=bool(snap_before["contactor_welded"]),
                bus_backpressure_active=True,
            )

        self._sim.set_heat_pump_actuator(power_w, relay_closed)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=float(snap["heat_pump_power_w"]),
            relay_closed=bool(snap["heat_pump_relay_closed"]),
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def write_wallbox(self, power_w: float, relay_closed: bool, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        snap_before = self._sim.get_physical_snapshot()
        if bool(snap_before["bus_backpressure_active"]):
            return _build_actuator_result(
                ok=False,
                error_code="BUS_BACKPRESSURE",
                applied_power_w=float(snap_before["wallbox_power_w"]),
                relay_closed=bool(snap_before["wallbox_relay_closed"]),
                active_phases=int(snap_before["wallbox_phases"]),
                contactor_welded=bool(snap_before["contactor_welded"]),
                bus_backpressure_active=True,
            )

        self._sim.set_wallbox_actuator(power_w, relay_closed)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=float(snap["wallbox_power_w"]),
            relay_closed=bool(snap["wallbox_relay_closed"]),
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def switch_wallbox_phases(self, phases: int, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        snap_before = self._sim.get_physical_snapshot()
        if bool(snap_before["bus_backpressure_active"]):
            return _build_actuator_result(
                ok=False,
                error_code="BUS_BACKPRESSURE",
                applied_power_w=float(snap_before["wallbox_power_w"]),
                relay_closed=bool(snap_before["wallbox_relay_closed"]),
                active_phases=int(snap_before["wallbox_phases"]),
                contactor_welded=bool(snap_before["contactor_welded"]),
                bus_backpressure_active=True,
            )

        self._sim.set_wallbox_phases(phases)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        active_phases = int(snap["wallbox_phases"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        if ok and active_phases != phases:
            ok = False
            error_code = "PHASE_SWITCH_REJECTED"
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=float(snap["wallbox_power_w"]),
            relay_closed=bool(snap["wallbox_relay_closed"]),
            active_phases=active_phases,
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def write_battery(self, power_w: float, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        snap_before = self._sim.get_physical_snapshot()
        if bool(snap_before["bus_backpressure_active"]):
            return _build_actuator_result(
                ok=False,
                error_code="BUS_BACKPRESSURE",
                applied_power_w=float(snap_before["battery_power_w"]),
                relay_closed=True,
                active_phases=int(snap_before["wallbox_phases"]),
                contactor_welded=bool(snap_before["contactor_welded"]),
                bus_backpressure_active=True,
            )

        self._sim.set_battery_actuator(power_w)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=float(snap["battery_power_w"]),
            relay_closed=True,
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def set_emergency_backup_coil(self, energized: bool, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        snap_before = self._sim.get_physical_snapshot()
        if bool(snap_before["bus_backpressure_active"]):
            return _build_actuator_result(
                ok=False,
                error_code="BUS_BACKPRESSURE",
                applied_power_w=0.0,
                relay_closed=bool(snap_before["emergency_backup_relay_closed"]),
                active_phases=int(snap_before["wallbox_phases"]),
                contactor_welded=bool(snap_before["contactor_welded"]),
                bus_backpressure_active=True,
            )

        self._sim.set_emergency_backup_coil(energized)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=0.0,
            relay_closed=bool(snap["emergency_backup_relay_closed"]),
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def enter_safe_state(self, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        self._sim.deenergize_all_coils(now_ms)
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        crc_errors = int(snap["consecutive_crc_errors"])
        any_relay_closed = (
            bool(snap["wallbox_relay_closed"])
            or bool(snap["heat_pump_relay_closed"])
            or bool(snap["emergency_backup_relay_closed"])
        )
        ok, error_code = _evaluate_write_status(bus_backpressure, contactor_welded, crc_errors)
        if ok and any_relay_closed:
            ok = False
            error_code = "RELAY_NOT_OPEN"
        total_power_w = (
            float(snap["wallbox_power_w"])
            + float(snap["heat_pump_power_w"])
            + float(snap["battery_power_w"])
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=total_power_w,
            relay_closed=any_relay_closed,
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def rollback_actuators(self, now_ms: int) -> HALActuatorResult:
        self._sim.advance_clock(now_ms)
        rb = self._rollback_snapshot
        self._sim.apply_actuator_rollback(
            wallbox_power_w=rb["wallbox_power_w"],
            wallbox_coil_energized=rb["wallbox_coil_energized"],
            wallbox_phases=rb["wallbox_phases"],
            heat_pump_power_w=rb["heat_pump_power_w"],
            heat_pump_coil_energized=rb["heat_pump_coil_energized"],
            battery_power_w=rb["battery_power_w"],
            emergency_backup_coil_energized=rb["emergency_backup_coil_energized"],
            now_ms=now_ms,
        )
        snap = self._sim.get_physical_snapshot()
        bus_backpressure = bool(snap["bus_backpressure_active"])
        contactor_welded = bool(snap["contactor_welded"])
        ok, error_code = _evaluate_write_status(
            bus_backpressure,
            contactor_welded,
            int(snap["consecutive_crc_errors"]),
        )
        any_relay_closed = (
            bool(snap["wallbox_relay_closed"])
            or bool(snap["heat_pump_relay_closed"])
            or bool(snap["emergency_backup_relay_closed"])
        )
        total_power_w = (
            float(snap["wallbox_power_w"])
            + float(snap["heat_pump_power_w"])
            + float(snap["battery_power_w"])
        )
        return _build_actuator_result(
            ok=ok,
            error_code=error_code,
            applied_power_w=total_power_w,
            relay_closed=any_relay_closed,
            active_phases=int(snap["wallbox_phases"]),
            contactor_welded=contactor_welded,
            bus_backpressure_active=bus_backpressure,
        )

    def clear_faults(self, now_ms: int) -> bool:
        self._sim.advance_clock(now_ms)
        self._sim.clear_faults()
        snap = self._sim.get_physical_snapshot()
        return (
            (not bool(snap["contactor_welded"]))
            and (not bool(snap["bus_backpressure_active"]))
            and (int(snap["consecutive_crc_errors"]) == 0)
        )
