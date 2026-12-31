"""Physics fault simulator driver aligned to REQ-HIL-002."""

from __future__ import annotations

import math

from sehg_core.driver.bus_hal import SimulatedBusHAL
from shared_contracts.icd_types import FaultType, PhysicalSnapshotDict, TariffZone

__all__ = ["PhysicsFaultSimulator"]


def _validate_finite_float(
    value: float,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate that a numeric argument is a non-bool finite float within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive:
        if numeric <= 0.0:
            raise ValueError(f"{name} must be > 0.0, got {numeric!r}")
    elif min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {numeric!r}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {numeric!r}")
    return numeric


def _validate_non_negative_int(value: int, name: str) -> int:
    """Validate that an argument is a non-bool integer >= 0."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"{name} must be a non-negative int, got {type(value).__name__}"
        )
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return value


class PhysicsFaultSimulator:
    """High-level physical plant and fault-injection facade over SimulatedBusHAL."""

    def __init__(self, bus_hal: SimulatedBusHAL | None = None) -> None:
        self._bus_hal: SimulatedBusHAL = (
            SimulatedBusHAL() if bus_hal is None else bus_hal
        )

    def set_grid_and_pv(
        self,
        pv_generation_w: float,
        base_house_load_w: float,
        tariff_zone: str | TariffZone = "NORMAL",
        control_bus_voltage_v: float = 24.0,
    ) -> None:
        """Configure PV generation, base house load, tariff zone, and control bus voltage."""
        validated_pv = _validate_finite_float(
            pv_generation_w, "pv_generation_w", min_value=0.0
        )
        validated_base_load = _validate_finite_float(
            base_house_load_w, "base_house_load_w", min_value=0.0
        )
        validated_bus_voltage = _validate_finite_float(
            control_bus_voltage_v, "control_bus_voltage_v", min_value=0.0
        )
        resolved_tariff = TariffZone(tariff_zone)
        self._bus_hal.set_grid_and_pv(
            validated_pv,
            validated_base_load,
            resolved_tariff,
            control_bus_voltage_v=validated_bus_voltage,
        )

    def set_battery_state(
        self,
        soc_pct: float,
        max_charge_w: float = 5000.0,
        max_discharge_w: float = 5000.0,
        capacity_wh: float = 10000.0,
    ) -> None:
        """Configure battery state-of-charge, power limits, and nominal capacity."""
        validated_soc = _validate_finite_float(
            soc_pct, "soc_pct", min_value=0.0, max_value=100.0
        )
        validated_max_charge = _validate_finite_float(
            max_charge_w, "max_charge_w", min_value=0.0
        )
        validated_max_discharge = _validate_finite_float(
            max_discharge_w, "max_discharge_w", min_value=0.0
        )
        validated_capacity = _validate_finite_float(
            capacity_wh, "capacity_wh", strictly_positive=True
        )
        self._bus_hal.set_battery_state(
            validated_soc,
            max_charge_w=validated_max_charge,
            max_discharge_w=validated_max_discharge,
            capacity_wh=validated_capacity,
        )

    def set_load_requests(
        self,
        ev_connected: bool,
        ev_requested_w: float,
        heat_pump_demand_w: float,
        critical_backup_load_w: float = 500.0,
    ) -> None:
        """Configure EV, heat pump, and critical backup load requests."""
        if not isinstance(ev_connected, bool):
            raise TypeError(
                f"ev_connected must be a bool, got {type(ev_connected).__name__}"
            )
        validated_ev_req = _validate_finite_float(
            ev_requested_w, "ev_requested_w", min_value=0.0
        )
        validated_hp_demand = _validate_finite_float(
            heat_pump_demand_w, "heat_pump_demand_w", min_value=0.0
        )
        validated_critical = _validate_finite_float(
            critical_backup_load_w, "critical_backup_load_w", min_value=0.0
        )
        self._bus_hal.set_load_requests(
            ev_connected,
            validated_ev_req,
            validated_hp_demand,
            critical_backup_load_w=validated_critical,
        )

    def inject_fault(
        self,
        fault_type: str | FaultType,
        *,
        count: int = 1,
        duration_ms: int = 0,
        magnitude: float = 0.0,
    ) -> None:
        """Inject a physical or bus fault into the simulated HAL."""
        resolved_fault = FaultType(fault_type)
        validated_count = _validate_non_negative_int(count, "count")
        validated_duration = _validate_non_negative_int(duration_ms, "duration_ms")
        min_magnitude = (
            0.0
            if resolved_fault
            in (
                FaultType.VOLTAGE_SAG,
                FaultType.SENSOR_NOISE,
                FaultType.LATENCY_SPIKE,
            )
            else None
        )
        validated_magnitude = _validate_finite_float(
            magnitude, "magnitude", min_value=min_magnitude
        )
        self._bus_hal.inject_fault(
            resolved_fault,
            count=validated_count,
            duration_ms=validated_duration,
            magnitude=validated_magnitude,
        )

    def clear_faults(self) -> None:
        """Clear all active injected faults on the simulated HAL."""
        self._bus_hal.clear_faults()

    def get_physical_snapshot(self) -> PhysicalSnapshotDict:
        """Return the current physical plant snapshot from the simulated HAL."""
        return self._bus_hal.get_physical_snapshot()
