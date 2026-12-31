from __future__ import annotations

from collections import deque
import math
import random
from typing import Any

__all__ = ["PhysicsFaultSimulator"]

_MIN_COIL_VOLTAGE_V = 18.0
_NOMINAL_BUS_VOLTAGE_V = 24.0
_MIN_BACKUP_SOC_PCT = 15.0
_MAX_SOC_PCT = 100.0
_MIN_PHASE_SWITCH_ZERO_CURRENT_MS = 3000
_BUS_TIMEOUT_THRESHOLD_MS = 100
_CRC_BACKPRESSURE_THRESHOLD = 3
_MS_PER_HOUR = 3_600_000.0


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


class PhysicsFaultSimulator:
    """Deterministic hardware-in-the-loop physics and fault simulator."""

    def __init__(self, seed: int = 42) -> None:
        _require_int(seed, "seed")
        self._rng: random.Random = random.Random(seed)

        self.now_ms: int = 0
        self.pv_generation_w: float = 0.0
        self.base_house_load_w: float = 0.0
        self.tariff_zone: str = "NORMAL"
        self.control_bus_voltage_v: float = _NOMINAL_BUS_VOLTAGE_V
        self.battery_soc_pct: float = 50.0
        self.battery_max_charge_w: float = 5000.0
        self.battery_max_discharge_w: float = 5000.0
        self.battery_capacity_wh: float = 10000.0
        self.ev_connected: bool = False
        self.ev_requested_w: float = 0.0
        self.heat_pump_demand_w: float = 0.0
        self.critical_backup_load_w: float = 500.0
        self.wallbox_phases: int = 1
        self.wallbox_power_w: float = 0.0
        self.heat_pump_power_w: float = 0.0
        self.battery_power_w: float = 0.0
        self.wallbox_coil_energized: bool = False
        self.heat_pump_coil_energized: bool = False
        self.emergency_backup_coil_energized: bool = True
        self.contactor_welded: bool = False
        self.consecutive_crc_errors: int = 0
        self.bus_backpressure_active: bool = False
        self.contact_bounce_remaining_ms: int = 0

        self._pending_crc_errors: int = 0
        self._pending_latency_spikes_ms: deque[int] = deque()
        self._backpressure_clear_allowed: bool = False
        self._nominal_control_bus_voltage_v: float = _NOMINAL_BUS_VOLTAGE_V
        self._voltage_sag_expires_at_ms: int | None = None
        self._sensor_noise_magnitude_w: float = 0.0
        self._sensor_noise_expires_at_ms: int | None = None
        self._wallbox_zero_current_since_ms: int = 0

        self._wallbox_contactor_closed: bool = False
        self._heat_pump_contactor_closed: bool = False
        self._emergency_backup_contactor_closed: bool = False
        self._emergency_backup_powered: bool = True
        self._net_grid_power_w: float = 0.0

        self._recompute_physics()

    def _recompute_physics(self) -> None:
        coil_ok = self.control_bus_voltage_v >= _MIN_COIL_VOLTAGE_V

        wb_closed = True if self.contactor_welded else (self.wallbox_coil_energized and coil_ok)
        if not wb_closed:
            self.wallbox_power_w = 0.0

        hp_closed = self.heat_pump_coil_energized and coil_ok
        if not hp_closed:
            self.heat_pump_power_w = 0.0

        em_closed = not (self.emergency_backup_coil_energized and coil_ok)

        if not em_closed:
            em_powered = True
            net_grid = (
                self.critical_backup_load_w
                + self.base_house_load_w
                + self.heat_pump_power_w
                + self.wallbox_power_w
                + self.battery_power_w
                - self.pv_generation_w
            )
        else:
            em_powered = self.battery_soc_pct >= _MIN_BACKUP_SOC_PCT
            self.battery_power_w = (
                -min(self.critical_backup_load_w, self.battery_max_discharge_w)
                if em_powered
                else 0.0
            )
            net_grid = (
                self.base_house_load_w
                + self.heat_pump_power_w
                + self.wallbox_power_w
                - self.pv_generation_w
            )

        if self.wallbox_power_w > 0.0:
            self._wallbox_zero_current_since_ms = self.now_ms

        self._wallbox_contactor_closed = wb_closed
        self._heat_pump_contactor_closed = hp_closed
        self._emergency_backup_contactor_closed = em_closed
        self._emergency_backup_powered = em_powered
        self._net_grid_power_w = net_grid

    def advance_clock(self, now_ms: int) -> None:
        target_ms = _require_int(now_ms, "now_ms")
        if target_ms < self.now_ms:
            raise ValueError(f"now_ms cannot move backwards: {target_ms} < {self.now_ms}")

        dt_ms = target_ms - self.now_ms
        if dt_ms > 0:
            if self.battery_capacity_wh > 0.0 and self.battery_power_w != 0.0:
                delta_wh = self.battery_power_w * (dt_ms / _MS_PER_HOUR)
                delta_soc_pct = (delta_wh / self.battery_capacity_wh) * 100.0
                if delta_wh >= 0.0:
                    self.battery_soc_pct = min(_MAX_SOC_PCT, self.battery_soc_pct + delta_soc_pct)
                else:
                    floor_pct = (
                        _MIN_BACKUP_SOC_PCT
                        if self.battery_soc_pct >= _MIN_BACKUP_SOC_PCT
                        else self.battery_soc_pct
                    )
                    self.battery_soc_pct = max(
                        floor_pct, min(_MAX_SOC_PCT, self.battery_soc_pct + delta_soc_pct)
                    )

            if self.contact_bounce_remaining_ms > 0:
                self.contact_bounce_remaining_ms = max(
                    0, self.contact_bounce_remaining_ms - dt_ms
                )

        self.now_ms = target_ms

        if (
            self._voltage_sag_expires_at_ms is not None
            and self.now_ms >= self._voltage_sag_expires_at_ms
        ):
            self.control_bus_voltage_v = self._nominal_control_bus_voltage_v
            self._voltage_sag_expires_at_ms = None

        if (
            self._sensor_noise_expires_at_ms is not None
            and self.now_ms >= self._sensor_noise_expires_at_ms
        ):
            self._sensor_noise_magnitude_w = 0.0
            self._sensor_noise_expires_at_ms = None

        self._recompute_physics()

    def set_grid_and_pv(
        self,
        pv_generation_w: float,
        base_house_load_w: float,
        tariff_zone: str = "NORMAL",
        control_bus_voltage_v: float = 24.0,
    ) -> None:
        pv_w = _require_finite_float(pv_generation_w, "pv_generation_w")
        base_w = _require_finite_float(base_house_load_w, "base_house_load_w")
        bus_v = _require_finite_float(control_bus_voltage_v, "control_bus_voltage_v")
        if pv_w < 0.0:
            raise ValueError("pv_generation_w must be non-negative")
        if base_w < 0.0:
            raise ValueError("base_house_load_w must be non-negative")
        if bus_v < 0.0:
            raise ValueError("control_bus_voltage_v must be non-negative")

        self.pv_generation_w = pv_w
        self.base_house_load_w = base_w
        self.tariff_zone = str(tariff_zone)
        self._nominal_control_bus_voltage_v = bus_v
        self.control_bus_voltage_v = bus_v
        self._voltage_sag_expires_at_ms = None
        self._recompute_physics()

    def set_battery_state(
        self,
        soc_pct: float,
        max_charge_w: float = 5000.0,
        max_discharge_w: float = 5000.0,
        capacity_wh: float = 10000.0,
    ) -> None:
        soc = _require_finite_float(soc_pct, "soc_pct")
        max_chg = _require_finite_float(max_charge_w, "max_charge_w")
        max_dis = _require_finite_float(max_discharge_w, "max_discharge_w")
        cap_wh = _require_finite_float(capacity_wh, "capacity_wh")
        if not (0.0 <= soc <= _MAX_SOC_PCT):
            raise ValueError("soc_pct must be between 0.0 and 100.0")
        if max_chg < 0.0:
            raise ValueError("max_charge_w must be non-negative")
        if max_dis < 0.0:
            raise ValueError("max_discharge_w must be non-negative")
        if cap_wh <= 0.0:
            raise ValueError("capacity_wh must be positive")

        self.battery_soc_pct = soc
        self.battery_max_charge_w = max_chg
        self.battery_max_discharge_w = max_dis
        self.battery_capacity_wh = cap_wh
        self._recompute_physics()

    def set_load_requests(
        self,
        ev_connected: bool,
        ev_requested_w: float,
        heat_pump_demand_w: float,
        critical_backup_load_w: float = 500.0,
    ) -> None:
        ev_w = _require_finite_float(ev_requested_w, "ev_requested_w")
        hp_w = _require_finite_float(heat_pump_demand_w, "heat_pump_demand_w")
        crit_w = _require_finite_float(critical_backup_load_w, "critical_backup_load_w")
        if ev_w < 0.0:
            raise ValueError("ev_requested_w must be non-negative")
        if hp_w < 0.0:
            raise ValueError("heat_pump_demand_w must be non-negative")
        if crit_w < 0.0:
            raise ValueError("critical_backup_load_w must be non-negative")

        self.ev_connected = bool(ev_connected)
        self.ev_requested_w = ev_w
        self.heat_pump_demand_w = hp_w
        self.critical_backup_load_w = crit_w
        self._recompute_physics()

    def inject_fault(
        self,
        fault_type: str,
        *,
        count: int = 1,
        duration_ms: int = 0,
        magnitude: float = 0.0,
    ) -> None:
        cnt = _require_int(count, "count")
        dur_ms = _require_int(duration_ms, "duration_ms")
        mag = _require_finite_float(magnitude, "magnitude")
        if cnt < 0:
            raise ValueError("count must be non-negative")
        if dur_ms < 0:
            raise ValueError("duration_ms must be non-negative")

        if fault_type == "CRC_ERROR":
            self._pending_crc_errors += cnt
        elif fault_type == "CONTACT_BOUNCE":
            self.contact_bounce_remaining_ms += dur_ms
        elif fault_type == "VOLTAGE_SAG":
            if mag < 0.0:
                raise ValueError("magnitude for VOLTAGE_SAG must be non-negative")
            self.control_bus_voltage_v = mag
            self._voltage_sag_expires_at_ms = (
                self.now_ms + dur_ms if dur_ms > 0 else None
            )
            self._recompute_physics()
        elif fault_type == "SENSOR_NOISE":
            if mag < 0.0:
                raise ValueError("magnitude for SENSOR_NOISE must be non-negative")
            self._sensor_noise_magnitude_w = mag
            self._sensor_noise_expires_at_ms = (
                self.now_ms + dur_ms if dur_ms > 0 else None
            )
        elif fault_type == "LATENCY_SPIKE":
            if mag < 0.0:
                raise ValueError("magnitude for LATENCY_SPIKE must be non-negative")
            spike_ms = int(round(mag)) if mag > 0.0 else dur_ms
            for _ in range(cnt):
                self._pending_latency_spikes_ms.append(spike_ms)
        else:
            raise ValueError(f"Unsupported fault_type: {fault_type!r}")

    def clear_faults(self) -> None:
        self._pending_crc_errors = 0
        self._pending_latency_spikes_ms.clear()
        self.contact_bounce_remaining_ms = 0
        self._sensor_noise_magnitude_w = 0.0
        self._sensor_noise_expires_at_ms = None
        self._voltage_sag_expires_at_ms = None
        self._nominal_control_bus_voltage_v = _NOMINAL_BUS_VOLTAGE_V
        self.control_bus_voltage_v = _NOMINAL_BUS_VOLTAGE_V
        self._backpressure_clear_allowed = self.bus_backpressure_active
        self._recompute_physics()

    def get_physical_snapshot(self) -> dict[str, Any]:
        return {
            "net_grid_import_w": float(self._net_grid_power_w),
            "pv_generation_w": float(self.pv_generation_w),
            "base_house_load_w": float(self.base_house_load_w),
            "wallbox_power_w": float(self.wallbox_power_w),
            "wallbox_phases": int(self.wallbox_phases),
            "wallbox_relay_closed": bool(self._wallbox_contactor_closed),
            "heat_pump_power_w": float(self.heat_pump_power_w),
            "heat_pump_relay_closed": bool(self._heat_pump_contactor_closed),
            "emergency_backup_relay_closed": bool(self._emergency_backup_contactor_closed),
            "emergency_bus_powered": bool(self._emergency_backup_powered),
            "battery_power_w": float(self.battery_power_w),
            "battery_soc_pct": float(self.battery_soc_pct),
            "control_bus_voltage_v": float(self.control_bus_voltage_v),
            "contactor_welded": bool(self.contactor_welded),
            "consecutive_crc_errors": int(self.consecutive_crc_errors),
            "bus_backpressure_active": bool(self.bus_backpressure_active),
            "now_ms": int(self.now_ms),
        }

    def consume_bus_transaction(self, now_ms: int) -> tuple[bool, str | None]:
        target_ms = _require_int(now_ms, "now_ms")
        if target_ms > self.now_ms:
            self.advance_clock(target_ms)

        if self.bus_backpressure_active and not self._backpressure_clear_allowed:
            return (False, "BUS_BACKPRESSURE")

        if self._pending_latency_spikes_ms:
            spike_ms = self._pending_latency_spikes_ms.popleft()
            if spike_ms > _BUS_TIMEOUT_THRESHOLD_MS:
                return (False, "BUS_TIMEOUT")

        if self._pending_crc_errors > 0:
            self._pending_crc_errors -= 1
            self.consecutive_crc_errors += 1
            if self.consecutive_crc_errors >= _CRC_BACKPRESSURE_THRESHOLD:
                self.bus_backpressure_active = True
                self._backpressure_clear_allowed = False
                return (False, "BUS_BACKPRESSURE")
            return (False, "CRC_ERROR")

        if self.bus_backpressure_active:
            if self._backpressure_clear_allowed:
                self.bus_backpressure_active = False
                self._backpressure_clear_allowed = False
                self.consecutive_crc_errors = 0
                return (True, None)
            return (False, "BUS_BACKPRESSURE")

        self.consecutive_crc_errors = 0
        return (True, None)

    def sample_sensor_power_w(
        self,
        true_power_w: float,
        *,
        unidirectional: bool,
        relay_closed: bool = True,
    ) -> float:
        power_w = _require_finite_float(true_power_w, "true_power_w")
        effective_w = power_w if relay_closed else 0.0
        if self._sensor_noise_magnitude_w > 0.0:
            effective_w += self._rng.uniform(
                -self._sensor_noise_magnitude_w, self._sensor_noise_magnitude_w
            )
        if unidirectional:
            return max(0.0, effective_w)
        return effective_w

    def get_elapsed_zero_current_ms(self) -> int:
        if self.wallbox_power_w > 0.0:
            return 0
        return max(0, self.now_ms - self._wallbox_zero_current_since_ms)

    def set_heat_pump_actuator(self, power_w: float, relay_coil_energized: bool) -> None:
        hp_w = _require_finite_float(power_w, "power_w")
        if hp_w < 0.0:
            raise ValueError("power_w must be non-negative")
        self.heat_pump_coil_energized = bool(relay_coil_energized)
        self.heat_pump_power_w = hp_w
        self._recompute_physics()

    def set_wallbox_actuator(self, power_w: float, relay_coil_energized: bool) -> None:
        wb_w = _require_finite_float(power_w, "power_w")
        if wb_w < 0.0:
            raise ValueError("power_w must be non-negative")
        if self.wallbox_power_w > 0.0:
            self._wallbox_zero_current_since_ms = self.now_ms
        self.wallbox_coil_energized = bool(relay_coil_energized)
        self.wallbox_power_w = wb_w
        self._recompute_physics()

    def set_wallbox_phases(self, phases: int) -> None:
        phase_count = _require_int(phases, "phases")
        if phase_count not in (1, 3):
            raise ValueError(f"phases must be 1 or 3, got {phase_count}")

        coil_ok = self.control_bus_voltage_v >= _MIN_COIL_VOLTAGE_V
        wb_closed = True if self.contactor_welded else (self.wallbox_coil_energized and coil_ok)
        elapsed_zero_ms = self.get_elapsed_zero_current_ms()

        if (
            self.wallbox_power_w > 0.0
            or wb_closed
            or elapsed_zero_ms < _MIN_PHASE_SWITCH_ZERO_CURRENT_MS
            or self.contact_bounce_remaining_ms > 0
        ):
            self.contactor_welded = True
            self._recompute_physics()
            return

        self.wallbox_phases = phase_count
        self._recompute_physics()

    def set_battery_actuator(self, power_w: float) -> None:
        bat_w = _require_finite_float(power_w, "power_w")
        clamped_w = max(-self.battery_max_discharge_w, min(self.battery_max_charge_w, bat_w))
        self.battery_power_w = clamped_w
        self._recompute_physics()

    def set_emergency_backup_coil(self, relay_coil_energized: bool) -> None:
        self.emergency_backup_coil_energized = bool(relay_coil_energized)
        self._recompute_physics()

    def deenergize_all_coils(self, now_ms: int) -> None:
        target_ms = _require_int(now_ms, "now_ms")
        if target_ms > self.now_ms:
            self.advance_clock(target_ms)
        if self.wallbox_power_w > 0.0:
            self._wallbox_zero_current_since_ms = self.now_ms
        self.wallbox_coil_energized = False
        self.heat_pump_coil_energized = False
        self.emergency_backup_coil_energized = False
        self._recompute_physics()

    def apply_actuator_rollback(
        self,
        *,
        wallbox_power_w: float,
        wallbox_coil_energized: bool,
        wallbox_phases: int,
        heat_pump_power_w: float,
        heat_pump_coil_energized: bool,
        battery_power_w: float,
        emergency_backup_coil_energized: bool,
        now_ms: int,
    ) -> None:
        target_ms = _require_int(now_ms, "now_ms")
        wb_w = _require_finite_float(wallbox_power_w, "wallbox_power_w")
        hp_w = _require_finite_float(heat_pump_power_w, "heat_pump_power_w")
        bat_w = _require_finite_float(battery_power_w, "battery_power_w")
        phase_count = _require_int(wallbox_phases, "wallbox_phases")
        if wb_w < 0.0 or hp_w < 0.0:
            raise ValueError("wallbox_power_w and heat_pump_power_w must be non-negative")
        if phase_count not in (1, 3):
            raise ValueError(f"wallbox_phases must be 1 or 3, got {phase_count}")

        if target_ms > self.now_ms:
            self.advance_clock(target_ms)

        if self.wallbox_power_w > 0.0 and wb_w <= 0.0:
            self._wallbox_zero_current_since_ms = self.now_ms

        self.wallbox_power_w = wb_w
        self.wallbox_coil_energized = bool(wallbox_coil_energized)
        if not self.contactor_welded:
            self.wallbox_phases = phase_count
        self.heat_pump_power_w = hp_w
        self.heat_pump_coil_energized = bool(heat_pump_coil_energized)
        self.battery_power_w = max(
            -self.battery_max_discharge_w, min(self.battery_max_charge_w, bat_w)
        )
        self.emergency_backup_coil_energized = bool(emergency_backup_coil_energized)
        self._recompute_physics()
