"""Command router, bus HAL protocol, telemetry conversion, and safety state machine."""

from collections import deque
import math
from typing import Literal, Protocol, TypedDict

from sehg_core.controller.watchdog import HardwareWatchdog

RESET_TOKEN = "SEHG-HW-RESET-ACK"
MIN_SAFE_BUS_VOLTAGE_V = 18.0
BACKPRESSURE_COOLDOWN_MS = 5000
NOMINAL_LINE_VOLTAGE_V = 230.0
MAX_WALLBOX_POWER_W = 11000.0
MAX_HEAT_PUMP_POWER_W = 11000.0
WALLBOX_MIN_1P_W = 1380.0
WALLBOX_MAX_1P_W = 3680.0
WALLBOX_MIN_3P_W = 4140.0
MANUAL_RATE_LIMIT_MAX_COMMANDS = 5
MANUAL_RATE_LIMIT_WINDOW_MS = 1000
BACKPRESSURE_ERROR_CODES: frozenset[str] = frozenset({"BUS_BACKPRESSURE", "BUS_TIMEOUT"})
VALID_MANUAL_TARGETS: frozenset[str] = frozenset({"wallbox", "heat_pump", "battery"})


class MeterRegisters(TypedDict):
    """Raw integer-scaled meter registers returned by the bus HAL."""

    pv_generation_mw: int
    base_house_load_mw: int
    critical_backup_load_mw: int
    net_grid_import_mw: int
    wallbox_power_mw: int
    wallbox_current_ma: int
    heat_pump_power_mw: int
    heat_pump_current_ma: int
    ev_requested_mw: int
    heat_pump_demand_mw: int
    ev_connected: bool
    tariff_zone: str
    control_bus_voltage_mv: int


class BMSRegisters(TypedDict):
    """Raw integer-scaled battery management registers returned by the bus HAL."""

    battery_power_mw: int
    battery_current_ma: int
    max_charge_mw: int
    max_discharge_mw: int
    capacity_mwh: int
    soc_millipct: int


class RelayStatusRegisters(TypedDict):
    """Raw relay, contactor, and bus status registers returned by the bus HAL."""

    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool
    elapsed_zero_current_ms: int
    contact_bounce_remaining_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class BMSLimitsRegisters(TypedDict):
    """Fault-free snapshot of BMS limits and current actuator powers."""

    max_charge_mw: int
    max_discharge_mw: int
    current_wallbox_power_mw: int
    current_heat_pump_power_mw: int
    current_battery_power_mw: int
    wallbox_phases: int
    bus_backpressure_active: bool


class ActuatorRegisterSnapshot(TypedDict):
    """Captured actuator register state used for atomic rollback."""

    heat_pump_power_mw: int
    heat_pump_coil_energized: bool
    wallbox_power_mw: int
    wallbox_coil_energized: bool
    wallbox_phases: int
    battery_power_mw: int
    emergency_backup_coil_energized: bool


class BusTelemetryResult(TypedDict):
    """Result returned by BusHALProtocol.read_bus_telemetry."""

    ok: bool
    error_code: str | None
    meter: MeterRegisters | None
    bms: BMSRegisters | None
    relay: RelayStatusRegisters | None


class BusSafetyStatusResult(TypedDict):
    """Result returned by BusHALProtocol.read_hardware_safety_status."""

    ok: bool
    error_code: str | None
    control_bus_voltage_mv: int
    bus_backpressure_active: bool


class BusWriteResult(TypedDict):
    """Result returned by BusHALProtocol write operations."""

    ok: bool
    error_code: str | None


class BusHALProtocol(Protocol):
    """Hardware abstraction boundary between controller and bus driver."""

    def advance_clock(self, now_ms: int) -> None: ...

    def read_bus_telemetry(self) -> BusTelemetryResult: ...

    def read_hardware_safety_status(self) -> BusSafetyStatusResult: ...

    def read_bms_limits_no_fault(self) -> BMSLimitsRegisters: ...

    def write_heat_pump_register(
        self,
        power_mw: int,
        current_ma: int,
        coil_energized: bool,
        now_ms: int,
    ) -> BusWriteResult: ...

    def write_wallbox_register(
        self,
        power_mw: int,
        current_ma: int,
        coil_energized: bool,
        now_ms: int,
    ) -> BusWriteResult: ...

    def write_wallbox_phase(self, phases: int, now_ms: int) -> BusWriteResult: ...

    def write_battery_register(
        self,
        power_mw: int,
        current_ma: int,
        now_ms: int,
    ) -> BusWriteResult: ...

    def write_emergency_backup_coil(
        self,
        energized: bool,
        now_ms: int,
    ) -> BusWriteResult: ...

    def deenergize_all_coils(self) -> None: ...

    def capture_actuator_state(self) -> ActuatorRegisterSnapshot: ...

    def rollback_actuators(self, snapshot: ActuatorRegisterSnapshot) -> None: ...


ControllerMode = Literal["NORMAL", "THROTTLED", "SAFE_STATE"]


class ControllerTelemetry(TypedDict):
    """SI-unit telemetry exposed to upstream application logic."""

    pv_generation_w: float
    base_house_load_w: float
    critical_backup_load_w: float
    net_grid_import_w: float
    wallbox_power_w: float
    wallbox_current_a: float
    heat_pump_power_w: float
    heat_pump_current_a: float
    ev_requested_w: float
    heat_pump_demand_w: float
    ev_connected: bool
    tariff_zone: str
    control_bus_voltage_v: float
    battery_power_w: float
    battery_current_a: float
    max_charge_w: float
    max_discharge_w: float
    capacity_wh: float
    soc_pct: float
    wallbox_phases: int
    wallbox_relay_closed: bool
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    contactor_welded: bool
    elapsed_zero_current_ms: int
    contact_bounce_remaining_ms: int
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class ControllerTelemetryResult(TypedDict):
    """Result of CommandRouter.read_telemetry."""

    ok: bool
    error_code: str | None
    mode: ControllerMode
    telemetry: ControllerTelemetry | None


class ControllerApplyResult(TypedDict):
    """Result of CommandRouter.apply_setpoints."""

    ok: bool
    error_code: str | None
    mode: ControllerMode
    rolled_back: bool


class ManualCommandResult(TypedDict):
    """Result of CommandRouter.dispatch_manual_command."""

    accepted: bool
    status: str
    reason: str
    phase_switch_target: int | None
    effective_power_w: float | None


class ControllerStatus(TypedDict):
    """Diagnostic status snapshot of the controller."""

    mode: ControllerMode
    watchdog_tripped: bool
    watchdog_trip_reason: str | None
    last_error_code: str | None
    backpressure_cooldown_until_ms: int


def _validate_finite_number(value: object) -> float | None:
    """Return float if value is a finite int/float (excluding bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    if not math.isfinite(fval):
        return None
    return fval


def _to_milli(power_w: float, phases: int) -> tuple[int, int]:
    """Convert power in W and active phases to integer (mW, mA)."""
    power_mw = int(round(power_w * 1000.0))
    current_ma = int(round((power_w / (phases * NOMINAL_LINE_VOLTAGE_V)) * 1000.0))
    return power_mw, current_ma


class CommandRouter:
    """Routes upstream setpoints and manual commands safely to the bus HAL."""

    def __init__(self, hal: BusHALProtocol, watchdog: HardwareWatchdog) -> None:
        self._hal: BusHALProtocol = hal
        self._watchdog: HardwareWatchdog = watchdog
        self._mode: ControllerMode = "NORMAL"
        self._last_error_code: str | None = None
        self._backpressure_cooldown_until_ms: int = 0
        self._manual_timestamps_ms: deque[int] = deque()
        self._idempotency_cache: dict[str, ManualCommandResult] = {}

    def _refresh_mode(
        self,
        now_ms: int,
        *,
        backpressure_active: bool = False,
    ) -> None:
        if self._mode == "SAFE_STATE" or self._watchdog.tripped:
            self._mode = "SAFE_STATE"
            return
        if backpressure_active:
            self._backpressure_cooldown_until_ms = max(
                self._backpressure_cooldown_until_ms,
                now_ms + BACKPRESSURE_COOLDOWN_MS,
            )
            self._mode = "THROTTLED"
        elif now_ms < self._backpressure_cooldown_until_ms:
            self._mode = "THROTTLED"
        else:
            self._mode = "NORMAL"

    def _record_bus_error(self, error_code: str | None, now_ms: int) -> None:
        if error_code is not None:
            self._last_error_code = error_code
        is_backpressure = (
            error_code is not None and error_code in BACKPRESSURE_ERROR_CODES
        )
        self._refresh_mode(now_ms, backpressure_active=is_backpressure)

    def _cache_manual_result(
        self,
        command_id: str | None,
        result: ManualCommandResult,
    ) -> ManualCommandResult:
        if command_id is not None:
            self._idempotency_cache[command_id] = result
        return result

    def advance_clock(self, now_ms: int) -> None:
        """Advance the bus HAL clock and refresh cooldown state."""
        self._hal.advance_clock(now_ms)
        self._refresh_mode(now_ms)

    def kick_watchdog(self, now_ms: int) -> None:
        """Feed the hardware watchdog at now_ms."""
        self._watchdog.kick(now_ms)

    def check_watchdog(self, now_ms: int) -> bool:
        """Check watchdog health; deenergize all coils and enter SAFE_STATE on trip."""
        if not self._watchdog.check(now_ms):
            self._hal.deenergize_all_coils()
            self._mode = "SAFE_STATE"
            self._last_error_code = self._watchdog.trip_reason
            return False
        return True

    def reset_safe_state(self, reset_token: str, now_ms: int) -> bool:
        """Attempt controlled recovery from SAFE_STATE after hardware safety checks."""
        if reset_token != RESET_TOKEN:
            self._last_error_code = "INVALID_RESET_TOKEN"
            return False

        safety = self._hal.read_hardware_safety_status()
        if not safety["ok"]:
            self._record_bus_error(
                safety["error_code"] or "SAFETY_STATUS_READ_FAILED",
                now_ms,
            )
            return False

        control_bus_voltage_v = safety["control_bus_voltage_mv"] / 1000.0
        if control_bus_voltage_v < MIN_SAFE_BUS_VOLTAGE_V:
            self._last_error_code = "LOW_CONTROL_BUS_VOLTAGE"
            return False

        if safety["bus_backpressure_active"]:
            self._record_bus_error("BUS_BACKPRESSURE", now_ms)
            return False

        self._watchdog.reset(now_ms)
        coil_res = self._hal.write_emergency_backup_coil(True, now_ms)
        if not coil_res["ok"]:
            self._record_bus_error(
                coil_res["error_code"] or "EMERGENCY_COIL_WRITE_FAILED",
                now_ms,
            )
            return False

        self._mode = (
            "THROTTLED" if now_ms < self._backpressure_cooldown_until_ms else "NORMAL"
        )
        return True

    def read_telemetry(self, now_ms: int) -> ControllerTelemetryResult:
        """Read raw HAL registers, update throttle state, and return SI telemetry."""
        raw = self._hal.read_bus_telemetry()
        if (
            not raw["ok"]
            or raw["meter"] is None
            or raw["bms"] is None
            or raw["relay"] is None
        ):
            err = raw["error_code"] or "TELEMETRY_READ_FAILED"
            self._record_bus_error(err, now_ms)
            return {
                "ok": False,
                "error_code": err,
                "mode": self._mode,
                "telemetry": None,
            }

        meter = raw["meter"]
        bms = raw["bms"]
        relay = raw["relay"]

        self._refresh_mode(
            now_ms,
            backpressure_active=relay["bus_backpressure_active"],
        )

        telemetry: ControllerTelemetry = {
            "pv_generation_w": meter["pv_generation_mw"] / 1000.0,
            "base_house_load_w": meter["base_house_load_mw"] / 1000.0,
            "critical_backup_load_w": meter["critical_backup_load_mw"] / 1000.0,
            "net_grid_import_w": meter["net_grid_import_mw"] / 1000.0,
            "wallbox_power_w": meter["wallbox_power_mw"] / 1000.0,
            "wallbox_current_a": meter["wallbox_current_ma"] / 1000.0,
            "heat_pump_power_w": meter["heat_pump_power_mw"] / 1000.0,
            "heat_pump_current_a": meter["heat_pump_current_ma"] / 1000.0,
            "ev_requested_w": meter["ev_requested_mw"] / 1000.0,
            "heat_pump_demand_w": meter["heat_pump_demand_mw"] / 1000.0,
            "ev_connected": meter["ev_connected"],
            "tariff_zone": meter["tariff_zone"],
            "control_bus_voltage_v": meter["control_bus_voltage_mv"] / 1000.0,
            "battery_power_w": bms["battery_power_mw"] / 1000.0,
            "battery_current_a": bms["battery_current_ma"] / 1000.0,
            "max_charge_w": bms["max_charge_mw"] / 1000.0,
            "max_discharge_w": bms["max_discharge_mw"] / 1000.0,
            "capacity_wh": bms["capacity_mwh"] / 1000.0,
            "soc_pct": bms["soc_millipct"] / 1000.0,
            "wallbox_phases": relay["wallbox_phases"],
            "wallbox_relay_closed": relay["wallbox_relay_closed"],
            "heat_pump_relay_closed": relay["heat_pump_relay_closed"],
            "emergency_backup_relay_closed": relay["emergency_backup_relay_closed"],
            "emergency_bus_powered": relay["emergency_bus_powered"],
            "contactor_welded": relay["contactor_welded"],
            "elapsed_zero_current_ms": relay["elapsed_zero_current_ms"],
            "contact_bounce_remaining_ms": relay["contact_bounce_remaining_ms"],
            "consecutive_crc_errors": relay["consecutive_crc_errors"],
            "bus_backpressure_active": relay["bus_backpressure_active"],
            "now_ms": relay["now_ms"],
        }
        return {
            "ok": True,
            "error_code": None,
            "mode": self._mode,
            "telemetry": telemetry,
        }

    def apply_setpoints(
        self,
        *,
        heat_pump_w: float,
        heat_pump_relay: bool,
        wallbox_w: float,
        wallbox_relay: bool,
        battery_w: float,
        now_ms: int,
        wallbox_phase_switch: int | None = None,
    ) -> ControllerApplyResult:
        """Validate and atomically apply actuator setpoints with rollback on failure."""
        if self._mode == "SAFE_STATE" or self._watchdog.tripped:
            self._mode = "SAFE_STATE"
            return {
                "ok": False,
                "error_code": "SAFE_STATE_ACTIVE",
                "mode": self._mode,
                "rolled_back": False,
            }

        limits = self._hal.read_bms_limits_no_fault()
        self._refresh_mode(
            now_ms,
            backpressure_active=limits["bus_backpressure_active"],
        )

        hp_w = _validate_finite_number(heat_pump_w)
        wb_w = _validate_finite_number(wallbox_w)
        bat_w = _validate_finite_number(battery_w)

        max_charge_w = limits["max_charge_mw"] / 1000.0
        max_discharge_w = limits["max_discharge_mw"] / 1000.0

        phase_switch_valid = wallbox_phase_switch is None or (
            not isinstance(wallbox_phase_switch, bool)
            and wallbox_phase_switch in (1, 3)
        )
        relays_valid = isinstance(heat_pump_relay, bool) and isinstance(
            wallbox_relay, bool
        )

        if (
            hp_w is None
            or wb_w is None
            or bat_w is None
            or not phase_switch_valid
            or not relays_valid
            or hp_w < 0.0
            or hp_w > MAX_HEAT_PUMP_POWER_W
            or wb_w < 0.0
            or wb_w > MAX_WALLBOX_POWER_W
            or bat_w < -max_discharge_w
            or bat_w > max_charge_w
        ):
            self._last_error_code = "INVALID_SETPOINT"
            return {
                "ok": False,
                "error_code": "INVALID_SETPOINT",
                "mode": self._mode,
                "rolled_back": False,
            }

        wb_phases = (
            wallbox_phase_switch
            if wallbox_phase_switch is not None
            else limits["wallbox_phases"]
        )
        hp_mw, hp_ma = _to_milli(hp_w, 1)
        wb_mw, wb_ma = _to_milli(wb_w, wb_phases)
        bat_mw, bat_ma = _to_milli(bat_w, 1)

        snapshot = self._hal.capture_actuator_state()

        writes: list[BusWriteResult] = []
        hp_res = self._hal.write_heat_pump_register(
            hp_mw, hp_ma, heat_pump_relay, now_ms
        )
        writes.append(hp_res)
        if hp_res["ok"] and wallbox_phase_switch is not None:
            phase_res = self._hal.write_wallbox_phase(wallbox_phase_switch, now_ms)
            writes.append(phase_res)
        if writes[-1]["ok"]:
            wb_res = self._hal.write_wallbox_register(
                wb_mw, wb_ma, wallbox_relay, now_ms
            )
            writes.append(wb_res)
        if writes[-1]["ok"]:
            bat_res = self._hal.write_battery_register(bat_mw, bat_ma, now_ms)
            writes.append(bat_res)

        last_res = writes[-1]
        if not last_res["ok"]:
            self._hal.rollback_actuators(snapshot)
            err = last_res["error_code"] or "BUS_WRITE_FAILED"
            self._record_bus_error(err, now_ms)
            return {
                "ok": False,
                "error_code": err,
                "mode": self._mode,
                "rolled_back": True,
            }

        return {
            "ok": True,
            "error_code": None,
            "mode": self._mode,
            "rolled_back": False,
        }

    def dispatch_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: int,
        command_id: str | None = None,
    ) -> ManualCommandResult:
        """Process a manual actuator command with idempotency, rate limit, and safety checks."""
        # 1. Idempotency check (does not consume rate-limit capacity).
        if command_id is not None and command_id in self._idempotency_cache:
            cached = self._idempotency_cache[command_id]
            return {
                "accepted": cached["accepted"],
                "status": "DUPLICATE",
                "reason": cached["reason"],
                "phase_switch_target": cached["phase_switch_target"],
                "effective_power_w": cached["effective_power_w"],
            }

        # 2. SAFE_STATE rejection.
        if self._mode == "SAFE_STATE" or self._watchdog.tripped:
            self._mode = "SAFE_STATE"
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": "Controller is in SAFE_STATE",
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )

        # 3. Sliding-window rate limit (5 commands per 1000 ms).
        while (
            self._manual_timestamps_ms
            and now_ms - self._manual_timestamps_ms[0] >= MANUAL_RATE_LIMIT_WINDOW_MS
        ):
            self._manual_timestamps_ms.popleft()

        if len(self._manual_timestamps_ms) >= MANUAL_RATE_LIMIT_MAX_COMMANDS:
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "RATE_LIMITED",
                    "reason": "Manual command rate limit exceeded",
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )
        self._manual_timestamps_ms.append(now_ms)

        # 4. Validate target and finite bounds.
        if target not in VALID_MANUAL_TARGETS:
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": f"Invalid manual target: {target}",
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )

        validated_power_w = _validate_finite_number(power_w)
        if validated_power_w is None:
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": "Power setpoint must be a finite number",
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )

        limits = self._hal.read_bms_limits_no_fault()
        self._refresh_mode(
            now_ms,
            backpressure_active=limits["bus_backpressure_active"],
        )

        max_charge_w = limits["max_charge_mw"] / 1000.0
        max_discharge_w = limits["max_discharge_mw"] / 1000.0
        required_phases: int | None = None

        if target == "heat_pump":
            if validated_power_w < 0.0 or validated_power_w > MAX_HEAT_PUMP_POWER_W:
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "REJECTED",
                        "reason": "Heat pump power out of bounds",
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            current_w = limits["current_heat_pump_power_mw"] / 1000.0
            ramp_blocked = (
                self._mode == "THROTTLED" and validated_power_w > current_w
            )
        elif target == "battery":
            if validated_power_w < -max_discharge_w or validated_power_w > max_charge_w:
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "REJECTED",
                        "reason": "Battery power out of BMS limits",
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            current_w = limits["current_battery_power_mw"] / 1000.0
            ramp_blocked = self._mode == "THROTTLED" and abs(validated_power_w) > abs(
                current_w
            )
        else:
            if validated_power_w == 0.0:
                required_phases = None
            elif WALLBOX_MIN_1P_W <= validated_power_w <= WALLBOX_MAX_1P_W:
                required_phases = 1
            elif WALLBOX_MIN_3P_W <= validated_power_w <= MAX_WALLBOX_POWER_W:
                required_phases = 3
            else:
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "REJECTED",
                        "reason": "Wallbox power outside valid 1P/3P operating bands",
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            current_w = limits["current_wallbox_power_mw"] / 1000.0
            ramp_blocked = (
                self._mode == "THROTTLED" and validated_power_w > current_w
            )

        # 5. Throttle upward-ramp block.
        if ramp_blocked:
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "REJECTED",
                    "reason": "Upward power ramp blocked while controller is THROTTLED",
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )

        # 6. Execute with snapshot rollback.
        snapshot = self._hal.capture_actuator_state()

        if target == "heat_pump":
            hp_mw, hp_ma = _to_milli(validated_power_w, 1)
            res = self._hal.write_heat_pump_register(
                hp_mw, hp_ma, validated_power_w > 0.0, now_ms
            )
            if not res["ok"]:
                self._hal.rollback_actuators(snapshot)
                err = res["error_code"] or "BUS_WRITE_FAILED"
                self._record_bus_error(err, now_ms)
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "FAILED",
                        "reason": err,
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": True,
                    "status": "APPLIED",
                    "reason": "Heat pump manual setpoint applied",
                    "phase_switch_target": None,
                    "effective_power_w": validated_power_w,
                },
            )

        if target == "battery":
            bat_mw, bat_ma = _to_milli(validated_power_w, 1)
            res = self._hal.write_battery_register(bat_mw, bat_ma, now_ms)
            if not res["ok"]:
                self._hal.rollback_actuators(snapshot)
                err = res["error_code"] or "BUS_WRITE_FAILED"
                self._record_bus_error(err, now_ms)
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "FAILED",
                        "reason": err,
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": True,
                    "status": "APPLIED",
                    "reason": "Battery manual setpoint applied",
                    "phase_switch_target": None,
                    "effective_power_w": validated_power_w,
                },
            )

        # Wallbox execution path.
        active_phases = limits["wallbox_phases"]
        if required_phases is not None and active_phases != required_phases:
            step1_res = self._hal.write_wallbox_register(0, 0, False, now_ms)
            if not step1_res["ok"]:
                self._hal.rollback_actuators(snapshot)
                err = step1_res["error_code"] or "BUS_WRITE_FAILED"
                self._record_bus_error(err, now_ms)
                return self._cache_manual_result(
                    command_id,
                    {
                        "accepted": False,
                        "status": "FAILED",
                        "reason": err,
                        "phase_switch_target": None,
                        "effective_power_w": None,
                    },
                )
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": True,
                    "status": "PHASE_SWITCH_REQUIRED",
                    "reason": "Wallbox opened at 0 W for safe phase switch",
                    "phase_switch_target": required_phases,
                    "effective_power_w": 0.0,
                },
            )

        wb_mw, wb_ma = _to_milli(validated_power_w, active_phases)
        res = self._hal.write_wallbox_register(
            wb_mw, wb_ma, validated_power_w > 0.0, now_ms
        )
        if not res["ok"]:
            self._hal.rollback_actuators(snapshot)
            err = res["error_code"] or "BUS_WRITE_FAILED"
            self._record_bus_error(err, now_ms)
            return self._cache_manual_result(
                command_id,
                {
                    "accepted": False,
                    "status": "FAILED",
                    "reason": err,
                    "phase_switch_target": None,
                    "effective_power_w": None,
                },
            )
        return self._cache_manual_result(
            command_id,
            {
                "accepted": True,
                "status": "APPLIED",
                "reason": "Wallbox manual setpoint applied",
                "phase_switch_target": None,
                "effective_power_w": validated_power_w,
            },
        )

    def record_error(self, error_code: str) -> None:
        """Record the most recent error code on the controller."""
        self._last_error_code = error_code

    def get_controller_status(self) -> ControllerStatus:
        """Return current mode, watchdog state, error code, and cooldown timestamp."""
        return {
            "mode": self._mode,
            "watchdog_tripped": self._watchdog.tripped,
            "watchdog_trip_reason": self._watchdog.trip_reason,
            "last_error_code": self._last_error_code,
            "backpressure_cooldown_until_ms": self._backpressure_cooldown_until_ms,
        }


__all__ = [
    "ActuatorRegisterSnapshot",
    "BACKPRESSURE_COOLDOWN_MS",
    "BACKPRESSURE_ERROR_CODES",
    "BMSLimitsRegisters",
    "BMSRegisters",
    "BusHALProtocol",
    "BusSafetyStatusResult",
    "BusTelemetryResult",
    "BusWriteResult",
    "CommandRouter",
    "ControllerApplyResult",
    "ControllerMode",
    "ControllerStatus",
    "ControllerTelemetry",
    "ControllerTelemetryResult",
    "MANUAL_RATE_LIMIT_MAX_COMMANDS",
    "MANUAL_RATE_LIMIT_WINDOW_MS",
    "MAX_HEAT_PUMP_POWER_W",
    "MAX_WALLBOX_POWER_W",
    "MIN_SAFE_BUS_VOLTAGE_V",
    "ManualCommandResult",
    "MeterRegisters",
    "NOMINAL_LINE_VOLTAGE_V",
    "RESET_TOKEN",
    "RelayStatusRegisters",
    "VALID_MANUAL_TARGETS",
    "WALLBOX_MAX_1P_W",
    "WALLBOX_MIN_1P_W",
    "WALLBOX_MIN_3P_W",
]
