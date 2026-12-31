from __future__ import annotations

import math

from sehg_core.driver.bus_hal import SimulatedBusHAL
from shared_contracts.icd_types import (
    FaultType,
    PhysicalSnapshotDict,
    TariffZone,
    TimestampMs,
)

__all__ = ["PhysicsFaultSimulator"]


class PhysicsFaultSimulator:
    """HIL test harness facade delegating physical state and fault injection to SimulatedBusHAL."""

    def __init__(self, bus_hal: SimulatedBusHAL) -> None:
        self._bus_hal: SimulatedBusHAL = bus_hal

    @staticmethod
    def _validate_optional_finite_float(
        value: float | None,
        name: str,
    ) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(
                f"{name} must be a finite float or None, got {type(value).__name__}"
            )
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError(f"{name} must be finite, got {value!r}")
        return numeric

    @staticmethod
    def _validate_non_negative_int(value: int, name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an int, got {type(value).__name__}")
        if value < 0:
            raise ValueError(f"{name} must be non-negative, got {value}")
        return value

    def set_grid_and_pv(
        self,
        pv_w: float | None = None,
        base_load_w: float | None = None,
        tariff_zone: TariffZone | None = None,
        critical_load_w: float | None = None,
        grid_voltage_v: float | None = None,
        grid_connected: bool | None = None,
    ) -> None:
        """Validate and delegate grid and PV state updates to the underlying HAL."""
        valid_pv_w = self._validate_optional_finite_float(pv_w, "pv_w")
        valid_base_load_w = self._validate_optional_finite_float(
            base_load_w, "base_load_w"
        )
        if tariff_zone is not None and not isinstance(tariff_zone, TariffZone):
            raise TypeError(
                f"tariff_zone must be a TariffZone or None, got {type(tariff_zone).__name__}"
            )
        valid_critical_load_w = self._validate_optional_finite_float(
            critical_load_w, "critical_load_w"
        )
        valid_grid_voltage_v = self._validate_optional_finite_float(
            grid_voltage_v, "grid_voltage_v"
        )
        if grid_connected is not None and not isinstance(grid_connected, bool):
            raise TypeError(
                f"grid_connected must be a bool or None, got {type(grid_connected).__name__}"
            )

        self._bus_hal.set_grid_and_pv(
            pv_w=valid_pv_w,
            base_load_w=valid_base_load_w,
            tariff_zone=tariff_zone,
            critical_load_w=valid_critical_load_w,
            grid_voltage_v=valid_grid_voltage_v,
            grid_connected=grid_connected,
        )

    def set_battery_state(
        self,
        soc_pct: float | None = None,
        max_charge_w: float | None = None,
        max_discharge_w: float | None = None,
        capacity_wh: float | None = None,
    ) -> None:
        """Validate and delegate battery parameter updates to the underlying HAL."""
        valid_soc_pct = self._validate_optional_finite_float(soc_pct, "soc_pct")
        valid_max_charge_w = self._validate_optional_finite_float(
            max_charge_w, "max_charge_w"
        )
        valid_max_discharge_w = self._validate_optional_finite_float(
            max_discharge_w, "max_discharge_w"
        )
        valid_capacity_wh = self._validate_optional_finite_float(
            capacity_wh, "capacity_wh"
        )

        self._bus_hal.set_battery_state(
            soc_pct=valid_soc_pct,
            max_charge_w=valid_max_charge_w,
            max_discharge_w=valid_max_discharge_w,
            capacity_wh=valid_capacity_wh,
        )

    def set_load_requests(
        self,
        wallbox_request_w: float | None = None,
        heat_pump_request_w: float | None = None,
        critical_load_w: float | None = None,
    ) -> None:
        """Validate and delegate load request updates to the underlying HAL."""
        valid_wallbox_request_w = self._validate_optional_finite_float(
            wallbox_request_w, "wallbox_request_w"
        )
        valid_heat_pump_request_w = self._validate_optional_finite_float(
            heat_pump_request_w, "heat_pump_request_w"
        )
        valid_critical_load_w = self._validate_optional_finite_float(
            critical_load_w, "critical_load_w"
        )

        self._bus_hal.set_load_requests(
            wallbox_request_w=valid_wallbox_request_w,
            heat_pump_request_w=valid_heat_pump_request_w,
            critical_load_w=valid_critical_load_w,
        )

    def inject_fault(
        self,
        fault_type: FaultType,
        magnitude: float | None = None,
        count: int = 1,
        duration_ms: int | None = None,
        now_ms: TimestampMs | None = None,
    ) -> None:
        """Validate and delegate physical or bus fault injection to the underlying HAL."""
        if not isinstance(fault_type, FaultType):
            raise TypeError(
                f"fault_type must be a FaultType, got {type(fault_type).__name__}"
            )
        valid_magnitude = self._validate_optional_finite_float(magnitude, "magnitude")
        valid_count = self._validate_non_negative_int(count, "count")
        valid_duration_ms: int | None = None
        if duration_ms is not None:
            valid_duration_ms = self._validate_non_negative_int(
                duration_ms, "duration_ms"
            )
        valid_now_ms: TimestampMs | None = None
        if now_ms is not None:
            valid_now_ms = TimestampMs(
                self._validate_non_negative_int(now_ms, "now_ms")
            )

        self._bus_hal.inject_fault(
            fault_type=fault_type,
            magnitude=valid_magnitude,
            count=valid_count,
            duration_ms=valid_duration_ms,
            now_ms=valid_now_ms,
        )

    def clear_faults(self) -> None:
        """Clear active injected faults on the underlying HAL."""
        self._bus_hal.clear_faults()

    def get_physical_snapshot(self) -> PhysicalSnapshotDict:
        """Return the current physical snapshot from the underlying HAL."""
        return self._bus_hal.get_physical_snapshot()
