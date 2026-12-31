from __future__ import annotations

import math
import random
from collections.abc import Mapping

__all__: list[str] = ["PhysicsFaultSimulator"]


class PhysicsFaultSimulator:
    """Deterministic physical plant and fault simulator for the SEHG driver."""

    CONTROL_BUS_UVLO_V: float = 18.0
    BMS_UVLO_SOC_PCT: float = 15.0
    PHASE_SWITCH_MIN_ZERO_CURRENT_MS: int = 3000
    BUS_TIMEOUT_THRESHOLD_MS: int = 100
    CRC_BACKPRESSURE_THRESHOLD: int = 3

    _SENSOR_CHANNELS: frozenset[str] = frozenset(
        {
            "net_grid_import_w",
            "pv_generation_w",
            "base_house_load_w",
            "wallbox_power_w",
            "heat_pump_power_w",
            "battery_power_w",
        }
    )

    def __init__(
        self,
        seed: int = 42,
        *,
        now_ms: int = 0,
        control_bus_voltage_v: float = 24.0,
        battery_soc_pct: float = 80.0,
        battery_max_charge_w: float = 5000.0,
        battery_max_discharge_w: float = 5000.0,
        battery_capacity_wh: float = 10000.0,
        wallbox_phases: int = 3,
    ) -> None:
        validated_seed = self._require_int(seed, "seed")
        validated_now = self._require_int(now_ms, "now_ms", minimum=0)
        validated_bus_v = self._require_finite_float(
            control_bus_voltage_v, "control_bus_voltage_v", minimum=0.0
        )
        validated_soc = self._require_finite_float(
            battery_soc_pct, "battery_soc_pct", minimum=0.0, maximum=100.0
        )
        validated_max_chg = self._require_finite_float(
            battery_max_charge_w, "battery_max_charge_w", minimum=0.0
        )
        validated_max_dis = self._require_finite_float(
            battery_max_discharge_w, "battery_max_discharge_w", minimum=0.0
        )
        validated_cap = self._require_finite_float(
            battery_capacity_wh, "battery_capacity_wh", minimum=0.0
        )
        validated_phases = self._require_int(wallbox_phases, "wallbox_phases")
        if validated_phases not in (1, 3):
            raise ValueError(f"wallbox_phases must be 1 or 3, got {validated_phases}")

        self.seed: int = validated_seed
        self._rng: random.Random = random.Random(validated_seed)

        self.now_ms: int = validated_now
        self.control_bus_voltage_v: float = validated_bus_v
        self.battery_soc_pct: float = validated_soc
        self.battery_max_charge_w: float = validated_max_chg
        self.battery_max_discharge_w: float = validated_max_dis
        self.battery_capacity_wh: float = validated_cap

        self.pv_generation_w: float = 0.0
        self.base_house_load_w: float = 0.0
        self.net_grid_import_w: float = 0.0

        self.wallbox_requested_w: float = 0.0
        self.wallbox_power_w: float = 0.0
        self.wallbox_phases: int = validated_phases
        self.wallbox_coil_energized: bool = False
        self.wallbox_relay_closed: bool = False
        self._wallbox_target_power_w: float = 0.0
        self._wallbox_zero_current_since_ms: int | None = validated_now

        self.heat_pump_requested_w: float = 0.0
        self.heat_pump_power_w: float = 0.0
        self.heat_pump_coil_energized: bool = False
        self.heat_pump_relay_closed: bool = False
        self._heat_pump_target_power_w: float = 0.0

        self.emergency_backup_coil_energized: bool = False
        self.emergency_backup_relay_closed: bool = True
        self.emergency_bus_powered: bool = True

        self.battery_power_w: float = 0.0
        self._battery_target_power_w: float = 0.0

        self.contactor_welded: bool = False
        self.contact_bounce_remaining_ms: int = 0
        self.consecutive_crc_errors: int = 0
        self.bus_backpressure_active: bool = False
        self._backpressure_clear_allowed: bool = False

        self._latency_spike_ms: int = 0
        self._latency_spike_remaining_ms: int | None = None
        self._crc_error_active: bool = False
        self._crc_error_remaining_ms: int | None = None
        self._crc_burst_remaining: int | None = None
        self._uvlo_fault_active: bool = False
        self._uvlo_fault_remaining_ms: int | None = None
        self._pre_uvlo_bus_voltage_v: float | None = None
        self._sensor_offset_w: float = 0.0
        self._sensor_offset_remaining_ms: int | None = None
        self._sensor_freeze_active: bool = False
        self._sensor_freeze_remaining_ms: int | None = None
        self._sensor_frozen_values: dict[str, float] = {}

        self._recompute_physics()

    @staticmethod
    def _require_int(
        value: object,
        name: str,
        *,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be a non-bool int, got {type(value).__name__}")
        if minimum is not None and value < minimum:
            raise ValueError(f"{name} must be >= {minimum}, got {value}")
        if maximum is not None and value > maximum:
            raise ValueError(f"{name} must be <= {maximum}, got {value}")
        return value

    @staticmethod
    def _require_finite_float(
        value: object,
        name: str,
        *,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"{name} must be a non-bool finite float, got {type(value).__name__}"
            )
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError(f"{name} must be finite, got {value}")
        if minimum is not None and fval < minimum:
            raise ValueError(f"{name} must be >= {minimum}, got {fval}")
        if maximum is not None and fval > maximum:
            raise ValueError(f"{name} must be <= {maximum}, got {fval}")
        return fval

    def _read_sensor_channel(self, sensor_name: str) -> float:
        if sensor_name == "net_grid_import_w":
            return self.net_grid_import_w
        if sensor_name == "pv_generation_w":
            return self.pv_generation_w
        if sensor_name == "base_house_load_w":
            return self.base_house_load_w
        if sensor_name == "wallbox_power_w":
            return self.wallbox_power_w
        if sensor_name == "heat_pump_power_w":
            return self.heat_pump_power_w
        if sensor_name == "battery_power_w":
            return self.battery_power_w
        raise ValueError(f"Unsupported sensor channel: {sensor_name!r}")

    def _recompute_physics(self) -> None:
        coil_ok = self.control_bus_voltage_v >= self.CONTROL_BUS_UVLO_V

        wb_closed = self.contactor_welded or (self.wallbox_coil_energized and coil_ok)
        if not wb_closed and self.wallbox_power_w > 0.0:
            self._wallbox_zero_current_since_ms = self.now_ms
        self.wallbox_relay_closed = wb_closed
        if wb_closed:
            self.wallbox_power_w = self._wallbox_target_power_w
            if self.wallbox_power_w > 0.0:
                self._wallbox_zero_current_since_ms = None
            elif self._wallbox_zero_current_since_ms is None:
                self._wallbox_zero_current_since_ms = self.now_ms
        else:
            self.wallbox_power_w = 0.0
            if self._wallbox_zero_current_since_ms is None:
                self._wallbox_zero_current_since_ms = self.now_ms

        hp_closed = self.heat_pump_coil_energized and coil_ok
        self.heat_pump_relay_closed = hp_closed
        self.heat_pump_power_w = self._heat_pump_target_power_w if hp_closed else 0.0

        self.emergency_backup_relay_closed = not (
            self.emergency_backup_coil_energized and coil_ok
        )
        self.emergency_bus_powered = self.battery_soc_pct >= self.BMS_UVLO_SOC_PCT

        bat_w = self._battery_target_power_w
        if bat_w > self.battery_max_charge_w:
            bat_w = self.battery_max_charge_w
        elif bat_w < -self.battery_max_discharge_w:
            bat_w = -self.battery_max_discharge_w
        if self.battery_soc_pct >= 100.0 and bat_w > 0.0:
            bat_w = 0.0
        if self.battery_soc_pct <= 0.0 and bat_w < 0.0:
            bat_w = 0.0
        self.battery_power_w = bat_w

        self.net_grid_import_w = (
            self.base_house_load_w
            + self.wallbox_power_w
            + self.heat_pump_power_w
            + self.battery_power_w
            - self.pv_generation_w
        )

    def get_physical_snapshot(self) -> dict[str, object]:
        return {
            "net_grid_import_w": self.net_grid_import_w,
            "pv_generation_w": self.pv_generation_w,
            "base_house_load_w": self.base_house_load_w,
            "wallbox_power_w": self.wallbox_power_w,
            "wallbox_phases": self.wallbox_phases,
            "wallbox_relay_closed": self.wallbox_relay_closed,
            "heat_pump_power_w": self.heat_pump_power_w,
            "heat_pump_relay_closed": self.heat_pump_relay_closed,
            "emergency_backup_relay_closed": self.emergency_backup_relay_closed,
            "emergency_bus_powered": self.emergency_bus_powered,
            "battery_power_w": self.battery_power_w,
            "battery_soc_pct": self.battery_soc_pct,
            "control_bus_voltage_v": self.control_bus_voltage_v,
            "contactor_welded": self.contactor_welded,
            "consecutive_crc_errors": self.consecutive_crc_errors,
            "bus_backpressure_active": self.bus_backpressure_active,
            "now_ms": self.now_ms,
        }

    def advance_clock(self, now_ms: int) -> None:
        target_ms = self._require_int(now_ms, "now_ms", minimum=0)
        if target_ms < self.now_ms:
            raise ValueError(
                f"now_ms must be monotonic (>= {self.now_ms}), got {target_ms}"
            )
        dt_ms = target_ms - self.now_ms
        self.now_ms = target_ms
        if dt_ms == 0:
            return

        if self.contact_bounce_remaining_ms > 0:
            self.contact_bounce_remaining_ms = max(
                0, self.contact_bounce_remaining_ms - dt_ms
            )

        if self._latency_spike_remaining_ms is not None:
            self._latency_spike_remaining_ms = max(
                0, self._latency_spike_remaining_ms - dt_ms
            )
            if self._latency_spike_remaining_ms == 0:
                self._latency_spike_ms = 0
                self._latency_spike_remaining_ms = None

        if self._crc_error_remaining_ms is not None:
            self._crc_error_remaining_ms = max(
                0, self._crc_error_remaining_ms - dt_ms
            )
            if self._crc_error_remaining_ms == 0:
                self._crc_error_active = False
                self._crc_error_remaining_ms = None
                self._crc_burst_remaining = None
                self._backpressure_clear_allowed = self.bus_backpressure_active

        if self._sensor_offset_remaining_ms is not None:
            self._sensor_offset_remaining_ms = max(
                0, self._sensor_offset_remaining_ms - dt_ms
            )
            if self._sensor_offset_remaining_ms == 0:
                self._sensor_offset_w = 0.0
                self._sensor_offset_remaining_ms = None

        if self._sensor_freeze_remaining_ms is not None:
            self._sensor_freeze_remaining_ms = max(
                0, self._sensor_freeze_remaining_ms - dt_ms
            )
            if self._sensor_freeze_remaining_ms == 0:
                self._sensor_freeze_active = False
                self._sensor_freeze_remaining_ms = None
                self._sensor_frozen_values.clear()

        if self._uvlo_fault_remaining_ms is not None:
            self._uvlo_fault_remaining_ms = max(
                0, self._uvlo_fault_remaining_ms - dt_ms
            )
            if self._uvlo_fault_remaining_ms == 0:
                self._uvlo_fault_active = False
                self._uvlo_fault_remaining_ms = None
                if self._pre_uvlo_bus_voltage_v is not None:
                    self.control_bus_voltage_v = self._pre_uvlo_bus_voltage_v
                    self._pre_uvlo_bus_voltage_v = None

        if self.battery_capacity_wh > 0.0 and self.battery_power_w != 0.0:
            dt_hours = dt_ms / 3_600_000.0
            delta_soc_pct = (
                (self.battery_power_w * dt_hours) / self.battery_capacity_wh
            ) * 100.0
            self.battery_soc_pct = max(
                0.0, min(100.0, self.battery_soc_pct + delta_soc_pct)
            )

        self._recompute_physics()

    def set_grid_and_pv(
        self,
        pv_generation_w: float | None = None,
        control_bus_voltage_v: float | None = None,
        *,
        base_house_load_w: float | None = None,
    ) -> None:
        new_pv = (
            self._require_finite_float(pv_generation_w, "pv_generation_w", minimum=0.0)
            if pv_generation_w is not None
            else None
        )
        new_bus_v = (
            self._require_finite_float(
                control_bus_voltage_v, "control_bus_voltage_v", minimum=0.0
            )
            if control_bus_voltage_v is not None
            else None
        )
        new_base = (
            self._require_finite_float(
                base_house_load_w, "base_house_load_w", minimum=0.0
            )
            if base_house_load_w is not None
            else None
        )

        if new_pv is not None:
            self.pv_generation_w = new_pv
        if new_bus_v is not None:
            self.control_bus_voltage_v = new_bus_v
        if new_base is not None:
            self.base_house_load_w = new_base
        self._recompute_physics()

    def set_battery_state(
        self,
        battery_soc_pct: float,
        battery_power_w: float | None = None,
    ) -> None:
        new_soc = self._require_finite_float(
            battery_soc_pct, "battery_soc_pct", minimum=0.0, maximum=100.0
        )
        new_power = (
            self._require_finite_float(battery_power_w, "battery_power_w")
            if battery_power_w is not None
            else None
        )
        self.battery_soc_pct = new_soc
        if new_power is not None:
            self._battery_target_power_w = new_power
        self._recompute_physics()

    def set_load_requests(
        self,
        base_house_load_w: float | None = None,
        wallbox_request_w: float | None = None,
        heat_pump_request_w: float | None = None,
    ) -> None:
        new_base = (
            self._require_finite_float(
                base_house_load_w, "base_house_load_w", minimum=0.0
            )
            if base_house_load_w is not None
            else None
        )
        new_wb = (
            self._require_finite_float(
                wallbox_request_w, "wallbox_request_w", minimum=0.0
            )
            if wallbox_request_w is not None
            else None
        )
        new_hp = (
            self._require_finite_float(
                heat_pump_request_w, "heat_pump_request_w", minimum=0.0
            )
            if heat_pump_request_w is not None
            else None
        )

        if new_base is not None:
            self.base_house_load_w = new_base
        if new_wb is not None:
            self.wallbox_requested_w = new_wb
        if new_hp is not None:
            self.heat_pump_requested_w = new_hp
        self._recompute_physics()

    def inject_fault(
        self,
        fault_type: str,
        duration_ms: int = 0,
        magnitude: float = 0.0,
    ) -> None:
        if not isinstance(fault_type, str) or not fault_type.strip():
            raise ValueError("fault_type must be a non-empty string")
        kind = fault_type.strip().upper()
        dur_ms = self._require_int(duration_ms, "duration_ms", minimum=0)
        mag = self._require_finite_float(magnitude, "magnitude")

        if kind == "LATENCY_SPIKE":
            if mag < 0.0:
                raise ValueError(f"LATENCY_SPIKE magnitude must be >= 0.0, got {mag}")
            spike_ms = int(round(mag)) if mag > 0.0 else dur_ms
            self._latency_spike_ms = spike_ms
            self._latency_spike_remaining_ms = dur_ms if dur_ms > 0 else None
        elif kind in ("CRC_ERROR", "CRC_BURST"):
            if mag < 0.0:
                raise ValueError(f"{kind} magnitude must be >= 0.0, got {mag}")
            self._crc_error_active = True
            self._crc_error_remaining_ms = dur_ms if dur_ms > 0 else None
            self._backpressure_clear_allowed = False
            if kind == "CRC_BURST":
                self._crc_burst_remaining = (
                    int(round(mag)) if mag >= 1.0 else self.CRC_BACKPRESSURE_THRESHOLD
                )
            elif mag >= 1.0:
                self._crc_burst_remaining = int(round(mag))
            else:
                self._crc_burst_remaining = None
        elif kind in ("CONTROL_BUS_UVLO", "CONTROL_BUS_UNDERVOLTAGE", "BUS_UNDERVOLTAGE", "UVLO"):
            if mag < 0.0:
                raise ValueError(f"{kind} magnitude must be >= 0.0, got {mag}")
            uvlo_v = mag if mag > 0.0 else 12.0
            if not self._uvlo_fault_active:
                self._pre_uvlo_bus_voltage_v = self.control_bus_voltage_v
            self._uvlo_fault_active = True
            self._uvlo_fault_remaining_ms = dur_ms if dur_ms > 0 else None
            self.control_bus_voltage_v = uvlo_v
            self._recompute_physics()
        elif kind == "CONTACT_BOUNCE":
            if mag < 0.0:
                raise ValueError(f"CONTACT_BOUNCE magnitude must be >= 0.0, got {mag}")
            bounce_ms = (
                int(round(mag)) if mag > 0.0 else (dur_ms if dur_ms > 0 else 500)
            )
            self.contact_bounce_remaining_ms = max(
                self.contact_bounce_remaining_ms, bounce_ms
            )
        elif kind == "CONTACTOR_WELD":
            self.contactor_welded = True
            self._recompute_physics()
        elif kind in ("SENSOR_OFFSET", "SENSOR_BIAS", "SENSOR_SPIKE"):
            if kind == "SENSOR_SPIKE" and mag < 0.0:
                raise ValueError(f"SENSOR_SPIKE magnitude must be >= 0.0, got {mag}")
            self._sensor_offset_w = mag
            self._sensor_offset_remaining_ms = dur_ms if dur_ms > 0 else None
        elif kind == "SENSOR_FREEZE":
            self._sensor_freeze_active = True
            self._sensor_freeze_remaining_ms = dur_ms if dur_ms > 0 else None
            self._sensor_frozen_values = {
                ch: self._read_sensor_channel(ch) for ch in self._SENSOR_CHANNELS
            }
        else:
            raise ValueError(f"Unsupported fault_type: {fault_type}")

    def clear_faults(self) -> None:
        self._latency_spike_ms = 0
        self._latency_spike_remaining_ms = None
        self._crc_error_active = False
        self._crc_error_remaining_ms = None
        self._crc_burst_remaining = None
        self._backpressure_clear_allowed = self.bus_backpressure_active
        self.contact_bounce_remaining_ms = 0
        self._sensor_offset_w = 0.0
        self._sensor_offset_remaining_ms = None
        self._sensor_freeze_active = False
        self._sensor_freeze_remaining_ms = None
        self._sensor_frozen_values.clear()
        if self._uvlo_fault_active:
            self._uvlo_fault_active = False
            self._uvlo_fault_remaining_ms = None
            if self._pre_uvlo_bus_voltage_v is not None:
                self.control_bus_voltage_v = self._pre_uvlo_bus_voltage_v
                self._pre_uvlo_bus_voltage_v = None
        self._recompute_physics()

    def consume_bus_transaction(
        self,
        *,
        crc_ok: bool = True,
        latency_ms: int | None = None,
    ) -> dict[str, object]:
        if not isinstance(crc_ok, bool):
            raise ValueError(f"crc_ok must be a bool, got {type(crc_ok).__name__}")
        extra_latency = (
            self._require_int(latency_ms, "latency_ms", minimum=0)
            if latency_ms is not None
            else 0
        )

        effective_latency_ms = max(self._latency_spike_ms, extra_latency)
        timed_out = effective_latency_ms > self.BUS_TIMEOUT_THRESHOLD_MS

        crc_fault = (not crc_ok) or self._crc_error_active
        if self._crc_burst_remaining is not None:
            if self._crc_burst_remaining > 0:
                crc_fault = True
                self._crc_burst_remaining -= 1
                if self._crc_burst_remaining == 0:
                    self._crc_burst_remaining = None
                    self._crc_error_active = False
                    self._backpressure_clear_allowed = self.bus_backpressure_active

        if crc_fault:
            self.consecutive_crc_errors += 1
            if self.consecutive_crc_errors >= self.CRC_BACKPRESSURE_THRESHOLD:
                self.bus_backpressure_active = True
            self._backpressure_clear_allowed = False
        elif not timed_out:
            if self._backpressure_clear_allowed or not self.bus_backpressure_active:
                self.consecutive_crc_errors = 0
                self.bus_backpressure_active = False
                self._backpressure_clear_allowed = False

        ok = (not timed_out) and (not crc_fault) and (not self.bus_backpressure_active)
        return {
            "ok": ok,
            "timed_out": timed_out,
            "latency_ms": effective_latency_ms,
            "crc_error": crc_fault,
            "consecutive_crc_errors": self.consecutive_crc_errors,
            "bus_backpressure_active": self.bus_backpressure_active,
        }

    def sample_sensor_power_w(self, sensor_name: str = "net_grid_import_w") -> float:
        if not isinstance(sensor_name, str) or sensor_name not in self._SENSOR_CHANNELS:
            raise ValueError(f"Unsupported sensor channel: {sensor_name!r}")
        if self._sensor_freeze_active and sensor_name in self._sensor_frozen_values:
            base = self._sensor_frozen_values[sensor_name]
        else:
            base = self._read_sensor_channel(sensor_name)
        return base + self._sensor_offset_w

    def get_elapsed_zero_current_ms(self) -> int:
        if self.wallbox_power_w > 0.0 or self._wallbox_zero_current_since_ms is None:
            return 0
        return max(0, self.now_ms - self._wallbox_zero_current_since_ms)

    def set_heat_pump_actuator(
        self,
        coil_energized: bool,
        power_w: float = 0.0,
    ) -> None:
        if not isinstance(coil_energized, bool):
            raise ValueError(
                f"coil_energized must be a bool, got {type(coil_energized).__name__}"
            )
        validated_power = self._require_finite_float(power_w, "power_w", minimum=0.0)
        self.heat_pump_coil_energized = coil_energized
        self._heat_pump_target_power_w = validated_power if coil_energized else 0.0
        self._recompute_physics()

    def set_wallbox_actuator(
        self,
        coil_energized: bool,
        power_w: float = 0.0,
    ) -> None:
        if not isinstance(coil_energized, bool):
            raise ValueError(
                f"coil_energized must be a bool, got {type(coil_energized).__name__}"
            )
        validated_power = self._require_finite_float(power_w, "power_w", minimum=0.0)
        prev_power = self.wallbox_power_w
        prev_coil = self.wallbox_coil_energized

        self.wallbox_coil_energized = coil_energized
        self._wallbox_target_power_w = (
            validated_power if (coil_energized or self.contactor_welded) else 0.0
        )
        self._recompute_physics()

        wb_w = self.wallbox_power_w
        if wb_w == 0.0 and ((prev_power > 0.0) or (prev_coil and not coil_energized)):
            self._wallbox_zero_current_since_ms = self.now_ms

    def set_wallbox_phases(self, phases: int) -> None:
        validated = self._require_int(phases, "phases")
        if validated not in (1, 3):
            raise ValueError(f"phases must be 1 or 3, got {validated}")
        if validated == self.wallbox_phases:
            return
        if self.contactor_welded:
            self._recompute_physics()
            return
        unsafe = (
            self.wallbox_power_w > 0.0
            or self.wallbox_relay_closed
            or self.get_elapsed_zero_current_ms() < self.PHASE_SWITCH_MIN_ZERO_CURRENT_MS
            or self.contact_bounce_remaining_ms > 0
        )
        if unsafe:
            self.contactor_welded = True
            self._recompute_physics()
            return
        self.wallbox_phases = validated
        self._recompute_physics()

    def set_battery_actuator(self, power_w: float) -> None:
        validated_power = self._require_finite_float(power_w, "power_w")
        self._battery_target_power_w = validated_power
        self._recompute_physics()

    def set_emergency_backup_coil(self, coil_energized: bool) -> None:
        if not isinstance(coil_energized, bool):
            raise ValueError(
                f"coil_energized must be a bool, got {type(coil_energized).__name__}"
            )
        self.emergency_backup_coil_energized = coil_energized
        self._recompute_physics()

    def deenergize_all_coils(self) -> None:
        prev_wb_power = self.wallbox_power_w
        prev_wb_coil = self.wallbox_coil_energized
        self.wallbox_coil_energized = False
        self.heat_pump_coil_energized = False
        self.emergency_backup_coil_energized = False
        if not self.contactor_welded:
            self._wallbox_target_power_w = 0.0
        self._heat_pump_target_power_w = 0.0
        self._recompute_physics()
        if self.wallbox_power_w == 0.0 and (prev_wb_power > 0.0 or prev_wb_coil):
            self._wallbox_zero_current_since_ms = self.now_ms

    def apply_actuator_rollback(
        self,
        snapshot: Mapping[str, object] | None = None,
    ) -> None:
        if snapshot is None:
            self._battery_target_power_w = 0.0
            self.deenergize_all_coils()
            return
        if not isinstance(snapshot, Mapping):
            raise ValueError(
                f"snapshot must be a Mapping or None, got {type(snapshot).__name__}"
            )

        wb_coil: bool | None = None
        if "wallbox_relay_closed" in snapshot:
            val = snapshot["wallbox_relay_closed"]
            if not isinstance(val, bool):
                raise ValueError("snapshot['wallbox_relay_closed'] must be a bool")
            wb_coil = val

        wb_power: float | None = None
        if "wallbox_power_w" in snapshot:
            wb_power = self._require_finite_float(
                snapshot["wallbox_power_w"], "snapshot['wallbox_power_w']", minimum=0.0
            )

        wb_phases: int | None = None
        if "wallbox_phases" in snapshot:
            wb_phases = self._require_int(
                snapshot["wallbox_phases"], "snapshot['wallbox_phases']"
            )
            if wb_phases not in (1, 3):
                raise ValueError(
                    f"snapshot['wallbox_phases'] must be 1 or 3, got {wb_phases}"
                )

        hp_coil: bool | None = None
        if "heat_pump_relay_closed" in snapshot:
            val = snapshot["heat_pump_relay_closed"]
            if not isinstance(val, bool):
                raise ValueError("snapshot['heat_pump_relay_closed'] must be a bool")
            hp_coil = val

        hp_power: float | None = None
        if "heat_pump_power_w" in snapshot:
            hp_power = self._require_finite_float(
                snapshot["heat_pump_power_w"],
                "snapshot['heat_pump_power_w']",
                minimum=0.0,
            )

        eb_coil: bool | None = None
        if "emergency_backup_relay_closed" in snapshot:
            val = snapshot["emergency_backup_relay_closed"]
            if not isinstance(val, bool):
                raise ValueError(
                    "snapshot['emergency_backup_relay_closed'] must be a bool"
                )
            eb_coil = not val

        bat_power: float | None = None
        if "battery_power_w" in snapshot:
            bat_power = self._require_finite_float(
                snapshot["battery_power_w"], "snapshot['battery_power_w']"
            )

        prev_wb_power = self.wallbox_power_w
        prev_wb_coil = self.wallbox_coil_energized

        if wb_coil is not None:
            self.wallbox_coil_energized = wb_coil
        if wb_power is not None:
            self._wallbox_target_power_w = wb_power
        if wb_phases is not None and not self.contactor_welded:
            self.wallbox_phases = wb_phases
        if hp_coil is not None:
            self.heat_pump_coil_energized = hp_coil
        if hp_power is not None:
            self._heat_pump_target_power_w = hp_power
        if eb_coil is not None:
            self.emergency_backup_coil_energized = eb_coil
        if bat_power is not None:
            self._battery_target_power_w = bat_power

        # Permanent contactor_welded and bus diagnostics (consecutive_crc_errors,
        # bus_backpressure_active) are intentionally preserved across rollback.
        self._recompute_physics()
        if self.wallbox_power_w == 0.0 and (
            prev_wb_power > 0.0
            or (prev_wb_coil and not self.wallbox_coil_energized)
        ):
            self._wallbox_zero_current_since_ms = self.now_ms
