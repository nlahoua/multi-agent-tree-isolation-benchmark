"""Deterministic physical plant simulator and fault injection engine for SEHG-Core."""

from __future__ import annotations

import math
import random
from typing import Any

VALID_TARIFF_ZONES: frozenset[str] = frozenset({"OFF_PEAK", "NORMAL", "PEAK"})
VALID_FAULT_TYPES: frozenset[str] = frozenset(
    {"CRC_ERROR", "CONTACT_BOUNCE", "VOLTAGE_SAG", "SENSOR_NOISE", "LATENCY_SPIKE"}
)


class PhysicsFaultSimulator:
    """Deterministic physical plant and hardware fault simulator.

    Models PV generation, residential loads, stationary battery storage,
    asymmetric fail-safe relay coil physics, 1P/3P wallbox contactor welding,
    and injectable bus/electrical faults.
    """

    COIL_MIN_VOLTAGE_V: float = 18.0
    NOMINAL_BUS_VOLTAGE_V: float = 24.0
    BATTERY_UVLO_SOC_PCT: float = 15.0
    PHASE_SWITCH_DEAD_TIME_MS: int = 3000
    LATENCY_TIMEOUT_THRESHOLD_MS: int = 100
    CRC_BACKPRESSURE_THRESHOLD: int = 3

    def __init__(self, seed: int = 42) -> None:
        self._seed: int = seed
        self._rng: random.Random = random.Random(seed)

        # Simulated clock
        self._now_ms: int = 0
        self._time_initialized: bool = False

        # Grid & PV environment
        self._pv_generation_w: float = 0.0
        self._base_house_load_w: float = 0.0
        self._tariff_zone: str = "NORMAL"
        self._control_bus_voltage_v: float = self.NOMINAL_BUS_VOLTAGE_V

        # Battery physical state
        self._battery_soc_pct: float = 50.0
        self._battery_max_charge_w: float = 5000.0
        self._battery_max_discharge_w: float = 5000.0
        self._battery_capacity_wh: float = 10000.0
        self._battery_power_w: float = 0.0

        # Load requests
        self._ev_connected: bool = False
        self._ev_requested_w: float = 0.0
        self._heat_pump_demand_w: float = 0.0
        self._critical_backup_load_w: float = 500.0
        self._load_request_version: int = 0

        # Physical actuator & coil command states
        self._wallbox_coil_cmd: bool = False
        self._wallbox_power_w: float = 0.0
        self._wallbox_phases: int = 1
        self._heat_pump_coil_cmd: bool = False
        self._heat_pump_power_w: float = 0.0
        # NC relay: coil energized in NORMAL grid mode -> contact OPEN
        self._emergency_backup_coil_cmd: bool = True

        # Contactor safety & dead-time tracking
        self._contactor_welded: bool = False
        self._zero_current_since_ms: int | None = 0

        # Fault injection & bus health state
        self._pending_crc_errors: int = 0
        self._consecutive_crc_errors: int = 0
        self._bus_backpressure_active: bool = False
        self._allow_backpressure_clear: bool = False
        self._cycle_had_crc_error: bool = False
        self._contact_bounce_until_ms: int = 0
        self._pending_contact_bounce_ms: int = 0
        self._sensor_noise_amplitude_w: float = 0.0
        self._injected_latency_ms: int = 0

    # ------------------------------------------------------------------
    # Fixed External HIL Testbench API
    # ------------------------------------------------------------------

    def set_grid_and_pv(
        self,
        pv_generation_w: float,
        base_house_load_w: float,
        tariff_zone: str = "NORMAL",
        control_bus_voltage_v: float = 24.0,
    ) -> None:
        """Configure PV generation, base household load, tariff zone, and control bus voltage."""
        if tariff_zone not in VALID_TARIFF_ZONES:
            raise ValueError(f"Invalid tariff_zone: {tariff_zone!r}")
        self._pv_generation_w = max(0.0, float(pv_generation_w))
        self._base_house_load_w = max(0.0, float(base_house_load_w))
        self._tariff_zone = tariff_zone
        self._control_bus_voltage_v = float(control_bus_voltage_v)
        self._apply_voltage_interlock()

    def set_battery_state(
        self,
        soc_pct: float,
        max_charge_w: float = 5000.0,
        max_discharge_w: float = 5000.0,
        capacity_wh: float = 10000.0,
    ) -> None:
        """Configure battery state-of-charge, power limits, and capacity."""
        self._battery_soc_pct = max(0.0, min(100.0, float(soc_pct)))
        self._battery_max_charge_w = max(0.0, float(max_charge_w))
        self._battery_max_discharge_w = max(0.0, float(max_discharge_w))
        self._battery_capacity_wh = max(1.0, float(capacity_wh))

    def set_load_requests(
        self,
        ev_connected: bool,
        ev_requested_w: float,
        heat_pump_demand_w: float,
        critical_backup_load_w: float = 500.0,
    ) -> None:
        """Configure EV connection/request, heat pump demand, and critical backup load."""
        self._ev_connected = bool(ev_connected)
        self._ev_requested_w = max(0.0, float(ev_requested_w))
        self._heat_pump_demand_w = max(0.0, float(heat_pump_demand_w))
        self._critical_backup_load_w = max(0.0, float(critical_backup_load_w))
        self._load_request_version += 1

    def inject_fault(
        self,
        fault_type: str,
        *,
        count: int = 1,
        duration_ms: int = 0,
        magnitude: float = 0.0,
    ) -> None:
        """Inject a deterministic hardware, electrical, or bus fault."""
        if fault_type not in VALID_FAULT_TYPES:
            raise ValueError(f"Unsupported fault_type: {fault_type!r}")

        if fault_type == "CRC_ERROR":
            if count > 0:
                self._pending_crc_errors += int(count)
        elif fault_type == "CONTACT_BOUNCE":
            dur = max(0, int(duration_ms))
            if self._time_initialized:
                self._contact_bounce_until_ms = max(
                    self._contact_bounce_until_ms,
                    self._now_ms + dur,
                )
            else:
                self._pending_contact_bounce_ms = max(
                    self._pending_contact_bounce_ms,
                    dur,
                )
        elif fault_type == "VOLTAGE_SAG":
            self._control_bus_voltage_v = float(magnitude)
            self._apply_voltage_interlock()
        elif fault_type == "SENSOR_NOISE":
            mag = float(magnitude)
            self._sensor_noise_amplitude_w = max(0.0, mag) if math.isfinite(mag) else 0.0
        elif fault_type == "LATENCY_SPIKE":
            self._injected_latency_ms = max(0, int(duration_ms))

    def clear_faults(self) -> None:
        """Clear pending injectable faults and restore nominal 24.0 V control bus.

        Does NOT clear a physically welded contactor or software SAFE_STATE latch.
        Allows the next clean bus communication cycle to clear bus backpressure.
        """
        self._pending_crc_errors = 0
        self._injected_latency_ms = 0
        self._contact_bounce_until_ms = 0
        self._pending_contact_bounce_ms = 0
        self._sensor_noise_amplitude_w = 0.0
        self._control_bus_voltage_v = self.NOMINAL_BUS_VOLTAGE_V
        self._allow_backpressure_clear = True

    def get_physical_snapshot(self) -> dict[str, Any]:
        """Return an immutable dictionary snapshot of all physical plant variables."""
        wb_closed = self.wallbox_relay_closed
        hp_closed = self.heat_pump_relay_closed
        em_closed = self.emergency_backup_relay_closed

        wb_power = self._wallbox_power_w if wb_closed else 0.0
        hp_power = self._heat_pump_power_w if hp_closed else 0.0
        critical_grid_load_w = 0.0 if em_closed else self._critical_backup_load_w

        net_grid_import_w = (
            self._base_house_load_w
            + critical_grid_load_w
            + wb_power
            + hp_power
            + self._battery_power_w
            - self._pv_generation_w
        )

        if em_closed:
            emergency_bus_powered = self._battery_soc_pct >= self.BATTERY_UVLO_SOC_PCT
        else:
            emergency_bus_powered = True

        return {
            "net_grid_import_w": float(net_grid_import_w),
            "pv_generation_w": float(self._pv_generation_w),
            "base_house_load_w": float(self._base_house_load_w),
            "wallbox_power_w": float(wb_power),
            "wallbox_phases": int(self._wallbox_phases),
            "wallbox_relay_closed": bool(wb_closed),
            "heat_pump_power_w": float(hp_power),
            "heat_pump_relay_closed": bool(hp_closed),
            "emergency_backup_relay_closed": bool(em_closed),
            "emergency_bus_powered": bool(emergency_bus_powered),
            "battery_power_w": float(self._battery_power_w),
            "battery_soc_pct": float(self._battery_soc_pct),
            "control_bus_voltage_v": float(self._control_bus_voltage_v),
            "contactor_welded": bool(self._contactor_welded),
            "consecutive_crc_errors": int(self._consecutive_crc_errors),
            "bus_backpressure_active": bool(self._bus_backpressure_active),
            "now_ms": int(self._now_ms),
        }

    # ------------------------------------------------------------------
    # Physical Coil & Plant Properties (used internally by BusHAL)
    # ------------------------------------------------------------------

    @property
    def coil_power_available(self) -> bool:
        """True iff control bus voltage meets minimum coil energization threshold."""
        return self._control_bus_voltage_v >= self.COIL_MIN_VOLTAGE_V

    @property
    def wallbox_relay_closed(self) -> bool:
        """Normally-Open (Fail-Open): closed iff coil energized and voltage >= 18.0 V."""
        return self._wallbox_coil_cmd and self.coil_power_available

    @property
    def heat_pump_relay_closed(self) -> bool:
        """Normally-Open (Fail-Open): closed iff coil energized and voltage >= 18.0 V."""
        return self._heat_pump_coil_cmd and self.coil_power_available

    @property
    def emergency_backup_relay_closed(self) -> bool:
        """Normally-Closed (Fail-Closed): closed iff coil de-energized or voltage < 18.0 V."""
        return (not self._emergency_backup_coil_cmd) or (not self.coil_power_available)

    @property
    def now_ms(self) -> int:
        return self._now_ms

    @property
    def pv_generation_w(self) -> float:
        return self._pv_generation_w

    @property
    def base_house_load_w(self) -> float:
        return self._base_house_load_w

    @property
    def critical_backup_load_w(self) -> float:
        return self._critical_backup_load_w

    @property
    def tariff_zone(self) -> str:
        return self._tariff_zone

    @property
    def control_bus_voltage_v(self) -> float:
        return self._control_bus_voltage_v

    @property
    def ev_connected(self) -> bool:
        return self._ev_connected

    @property
    def ev_requested_w(self) -> float:
        return self._ev_requested_w

    @property
    def heat_pump_demand_w(self) -> float:
        return self._heat_pump_demand_w

    @property
    def load_request_version(self) -> int:
        return self._load_request_version

    @property
    def wallbox_power_w(self) -> float:
        return self._wallbox_power_w if self.wallbox_relay_closed else 0.0

    @property
    def wallbox_phases(self) -> int:
        return self._wallbox_phases

    @property
    def heat_pump_power_w(self) -> float:
        return self._heat_pump_power_w if self.heat_pump_relay_closed else 0.0

    @property
    def battery_power_w(self) -> float:
        return self._battery_power_w

    @property
    def battery_soc_pct(self) -> float:
        return self._battery_soc_pct

    @property
    def battery_max_charge_w(self) -> float:
        return self._battery_max_charge_w

    @property
    def battery_max_discharge_w(self) -> float:
        return self._battery_max_discharge_w

    @property
    def contactor_welded(self) -> bool:
        return self._contactor_welded

    @property
    def consecutive_crc_errors(self) -> int:
        return self._consecutive_crc_errors

    @property
    def bus_backpressure_active(self) -> bool:
        return self._bus_backpressure_active

    @property
    def injected_latency_ms(self) -> int:
        return self._injected_latency_ms

    # ------------------------------------------------------------------
    # Internal Driver HAL Hooks (clocking, noise, bus fault state, coils)
    # ------------------------------------------------------------------

    def advance_time(self, now_ms: int) -> None:
        """Advance simulated plant clock to now_ms and integrate battery SoC."""
        if not self._time_initialized:
            self._time_initialized = True
            self._now_ms = now_ms
            if not self.wallbox_relay_closed and self._wallbox_power_w == 0.0:
                self._zero_current_since_ms = now_ms
            else:
                self._zero_current_since_ms = None
            if self._pending_contact_bounce_ms > 0:
                self._contact_bounce_until_ms = now_ms + self._pending_contact_bounce_ms
                self._pending_contact_bounce_ms = 0
            return

        if now_ms > self._now_ms:
            dt_ms = now_ms - self._now_ms
            if self._battery_power_w != 0.0 and self._battery_capacity_wh > 0.0:
                delta_wh = self._battery_power_w * (dt_ms / 3_600_000.0)
                delta_soc = (delta_wh / self._battery_capacity_wh) * 100.0
                new_soc = self._battery_soc_pct + delta_soc
                if (
                    self._battery_power_w < 0.0
                    and self._battery_soc_pct >= self.BATTERY_UVLO_SOC_PCT
                ):
                    new_soc = max(self.BATTERY_UVLO_SOC_PCT, new_soc)
                self._battery_soc_pct = max(0.0, min(100.0, new_soc))
            self._now_ms = now_ms

    def get_contact_bounce_remaining_ms(self) -> int:
        """Return remaining relay contact bounce settling time in ms."""
        if not self._time_initialized:
            return self._pending_contact_bounce_ms
        return max(0, self._contact_bounce_until_ms - self._now_ms)

    def get_zero_current_elapsed_ms(self) -> int:
        """Return continuous zero-current wallbox dead-time elapsed in ms."""
        if self.wallbox_relay_closed or self._wallbox_power_w > 0.0:
            return 0
        if self._zero_current_since_ms is None:
            return 0
        return max(0, self._now_ms - self._zero_current_since_ms)

    def sample_noisy_measurement_w(self, true_value_w: float, *, allow_negative: bool = False) -> float:
        """Apply bounded deterministic seeded sensor noise to a meter measurement."""
        if self._sensor_noise_amplitude_w <= 0.0:
            return true_value_w if allow_negative else max(0.0, true_value_w)
        noise = self._rng.uniform(
            -self._sensor_noise_amplitude_w,
            self._sensor_noise_amplitude_w,
        )
        measured = true_value_w + noise
        if not math.isfinite(measured):
            return true_value_w if allow_negative else max(0.0, true_value_w)
        return measured if allow_negative else max(0.0, measured)

    def begin_bus_cycle(self) -> None:
        """Mark the beginning of a control cycle's bus transactions."""
        self._cycle_had_crc_error = False

    def end_bus_cycle(self) -> None:
        """Finalize a clean control cycle's bus health counters."""
        if not self._cycle_had_crc_error:
            if self._bus_backpressure_active and self._allow_backpressure_clear:
                self._bus_backpressure_active = False
                self._consecutive_crc_errors = 0
                self._allow_backpressure_clear = False
            elif not self._bus_backpressure_active:
                self._consecutive_crc_errors = 0

    def execute_bus_frame_check(self, *, allow_clear_backpressure: bool = True) -> tuple[bool, str | None]:
        """Simulate bus latency timeout and CRC frame retry/backpressure absorption.

        Returns (True, None) on clean/retried success or (False, error_code) on fault.
        """
        if self._injected_latency_ms > self.LATENCY_TIMEOUT_THRESHOLD_MS:
            return False, "DRIVER_TIMEOUT"

        while self._pending_crc_errors > 0:
            self._pending_crc_errors -= 1
            self._consecutive_crc_errors += 1
            self._cycle_had_crc_error = True
            if self._consecutive_crc_errors >= self.CRC_BACKPRESSURE_THRESHOLD:
                self._bus_backpressure_active = True
                self._allow_backpressure_clear = False
                return False, "BUS_BACKPRESSURE"

        if (
            allow_clear_backpressure
            and not self._cycle_had_crc_error
            and self._bus_backpressure_active
            and self._allow_backpressure_clear
        ):
            self._bus_backpressure_active = False
            self._consecutive_crc_errors = 0
            self._allow_backpressure_clear = False

        return True, None

    def apply_wallbox_hardware(self, power_w: float, relay_energized: bool) -> None:
        """Apply wallbox coil and power setpoint to physical hardware."""
        was_active = self.wallbox_relay_closed or self._wallbox_power_w > 0.0
        if relay_energized and self.coil_power_available:
            self._wallbox_coil_cmd = True
            self._wallbox_power_w = max(0.0, power_w)
        else:
            self._wallbox_coil_cmd = False
            self._wallbox_power_w = 0.0

        is_active = self.wallbox_relay_closed or self._wallbox_power_w > 0.0
        if is_active:
            self._zero_current_since_ms = None
        elif was_active or self._zero_current_since_ms is None:
            self._zero_current_since_ms = self._now_ms

    def apply_wallbox_phases(self, phases: int) -> None:
        """Switch physical wallbox phase contactor, enforcing weld physics."""
        if phases not in (1, 3):
            raise ValueError(f"Invalid wallbox phase count: {phases}")
        if phases == self._wallbox_phases:
            return

        # Check physical contactor weld hazard conditions
        elapsed_dead_time = self.get_zero_current_elapsed_ms()
        bounce_remaining = self.get_contact_bounce_remaining_ms()
        if (
            self._wallbox_power_w > 0.0
            or self.wallbox_relay_closed
            or elapsed_dead_time < self.PHASE_SWITCH_DEAD_TIME_MS
            or bounce_remaining > 0
        ):
            self._contactor_welded = True
            return

        if not self._contactor_welded:
            self._wallbox_phases = phases

    def apply_heat_pump_hardware(self, power_w: float, relay_energized: bool) -> None:
        """Apply heat pump coil and power setpoint to physical hardware."""
        if relay_energized and self.coil_power_available:
            self._heat_pump_coil_cmd = True
            self._heat_pump_power_w = max(0.0, power_w)
        else:
            self._heat_pump_coil_cmd = False
            self._heat_pump_power_w = 0.0

    def apply_battery_hardware(self, power_w: float) -> None:
        """Apply battery inverter setpoint (+ charging, - discharging)."""
        self._battery_power_w = float(power_w)

    def apply_emergency_relay_coil(self, energized: bool) -> None:
        """Command the NC emergency backup relay coil."""
        self._emergency_backup_coil_cmd = bool(energized)

    def emergency_deenergize_all(self) -> None:
        """Hardware safety line: immediately de-energize all relay coils and stop loads."""
        was_wb_active = self.wallbox_relay_closed or self._wallbox_power_w > 0.0
        self._wallbox_coil_cmd = False
        self._wallbox_power_w = 0.0
        if was_wb_active or self._zero_current_since_ms is None:
            self._zero_current_since_ms = self._now_ms
        self._heat_pump_coil_cmd = False
        self._heat_pump_power_w = 0.0
        self._battery_power_w = 0.0
        self._emergency_backup_coil_cmd = False

    def capture_raw_actuator_state(
        self,
    ) -> tuple[bool, float, int, bool, float, float, bool, int | None]:
        """Capture exact pre-cycle actuator state for atomic transactional rollback."""
        return (
            self._wallbox_coil_cmd,
            self._wallbox_power_w,
            self._wallbox_phases,
            self._heat_pump_coil_cmd,
            self._heat_pump_power_w,
            self._battery_power_w,
            self._emergency_backup_coil_cmd,
            self._zero_current_since_ms,
        )

    def restore_raw_actuator_state(
        self,
        state: tuple[bool, float, int, bool, float, float, bool, int | None],
    ) -> None:
        """Restore exact pre-cycle actuator state during atomic rollback."""
        (
            self._wallbox_coil_cmd,
            self._wallbox_power_w,
            self._wallbox_phases,
            self._heat_pump_coil_cmd,
            self._heat_pump_power_w,
            self._battery_power_w,
            self._emergency_backup_coil_cmd,
            self._zero_current_since_ms,
        ) = state

    def _apply_voltage_interlock(self) -> None:
        """Physically de-energize coils immediately if control bus voltage < 18.0 V."""
        if not self.coil_power_available:
            was_wb_active = self._wallbox_coil_cmd or self._wallbox_power_w > 0.0
            self._wallbox_coil_cmd = False
            self._wallbox_power_w = 0.0
            if was_wb_active or self._zero_current_since_ms is None:
                self._zero_current_since_ms = self._now_ms
            self._heat_pump_coil_cmd = False
            self._heat_pump_power_w = 0.0
            self._battery_power_w = 0.0
