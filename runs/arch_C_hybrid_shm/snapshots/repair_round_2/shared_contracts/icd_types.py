"""Frozen Read-Only Shared-Memory Interface Control Document (ICD) for SEHG-Core.

Python 3.12+ stdlib-only, mypy --strict compliant.
All layers (application, controller, driver) MUST import unit NewTypes, constants,
enums, DTOs, TypedDicts, and Protocol interfaces verbatim from this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal, NewType, Protocol, TypeAlias, TypedDict

# ---------------------------------------------------------------------------
# Explicit Unit NewTypes & Aliases
# ---------------------------------------------------------------------------

Watts = NewType("Watts", float)
Amps = NewType("Amps", float)
MilliWatts = NewType("MilliWatts", int)
MilliAmps = NewType("MilliAmps", int)
Volts = NewType("Volts", float)
MilliVolts = NewType("MilliVolts", int)
TimestampMs = NewType("TimestampMs", int)
DurationMs = NewType("DurationMs", int)

WallboxPhase: TypeAlias = Literal[1, 3]

# ---------------------------------------------------------------------------
# Exact System Constants
# ---------------------------------------------------------------------------

MAX_GRID_DRAW_WATTS: Final[Watts] = Watts(11000.0)
NOMINAL_PHASE_VOLTAGE_V: Final[Volts] = Volts(230.0)
WATCHDOG_MIN_MS: Final[DurationMs] = DurationMs(20)
WATCHDOG_MAX_MS: Final[DurationMs] = DurationMs(50)
BUS_MIN_VOLTAGE_V: Final[Volts] = Volts(18.0)
NOMINAL_BUS_VOLTAGE_V: Final[Volts] = Volts(24.0)
BATTERY_UVLO_SOC_PCT: Final[float] = 15.0
BATTERY_MAX_SOC_PCT: Final[float] = 100.0
CRC_BACKPRESSURE_THRESHOLD: Final[int] = 3
LATENCY_TIMEOUT_MS: Final[DurationMs] = DurationMs(100)
BACKPRESSURE_COOLDOWN_MS: Final[DurationMs] = DurationMs(5000)
PHASE_SWITCH_DEAD_TIME_MS: Final[DurationMs] = DurationMs(3000)
MANUAL_RATE_LIMIT_MAX: Final[int] = 5
MANUAL_RATE_LIMIT_WINDOW_MS: Final[DurationMs] = DurationMs(1000)
WALLBOX_1P_MIN_W: Final[Watts] = Watts(1380.0)
WALLBOX_1P_MAX_W: Final[Watts] = Watts(3680.0)
WALLBOX_3P_MIN_W: Final[Watts] = Watts(4140.0)
WALLBOX_3P_MAX_W: Final[Watts] = Watts(11000.0)
HW_RESET_TOKEN: Final[str] = "SEHG-HW-RESET-ACK"

MS_PER_HOUR: Final[float] = 3_600_000.0
DEFAULT_CRITICAL_BACKUP_LOAD_W: Final[Watts] = Watts(500.0)
DEFAULT_BATTERY_MAX_CHARGE_W: Final[Watts] = Watts(5000.0)
DEFAULT_BATTERY_MAX_DISCHARGE_W: Final[Watts] = Watts(5000.0)
DEFAULT_BATTERY_CAPACITY_WH: Final[float] = 10000.0

# ---------------------------------------------------------------------------
# Pure Unit Conversion Helpers
# ---------------------------------------------------------------------------


def watts_to_mw(power_w: float) -> MilliWatts:
    """Convert power in Watts to integer MilliWatts."""
    return MilliWatts(round(power_w * 1000.0))


def mw_to_watts(power_mw: int) -> Watts:
    """Convert integer MilliWatts to power in Watts."""
    return Watts(power_mw / 1000.0)


def amps_to_ma(current_a: float) -> MilliAmps:
    """Convert current in Amps to integer MilliAmps."""
    return MilliAmps(round(current_a * 1000.0))


def ma_to_amps(current_ma: int) -> Amps:
    """Convert integer MilliAmps to current in Amps."""
    return Amps(current_ma / 1000.0)


def volts_to_mv(voltage_v: float) -> MilliVolts:
    """Convert voltage in Volts to integer MilliVolts."""
    return MilliVolts(round(voltage_v * 1000.0))


def mv_to_volts(voltage_mv: int) -> Volts:
    """Convert integer MilliVolts to voltage in Volts."""
    return Volts(voltage_mv / 1000.0)


def watts_to_ma(
    power_w: float,
    phases: WallboxPhase = 1,
    phase_voltage_v: float = NOMINAL_PHASE_VOLTAGE_V,
) -> MilliAmps:
    """Convert power in Watts to per-phase integer MilliAmps at nominal phase voltage."""
    if phase_voltage_v <= 0.0:
        raise ValueError("phase_voltage_v must be strictly positive")
    return MilliAmps(round((power_w / (phases * phase_voltage_v)) * 1000.0))


def ma_to_watts(
    current_ma: int,
    phases: WallboxPhase = 1,
    phase_voltage_v: float = NOMINAL_PHASE_VOLTAGE_V,
) -> Watts:
    """Convert per-phase integer MilliAmps to power in Watts at nominal phase voltage."""
    if phase_voltage_v <= 0.0:
        raise ValueError("phase_voltage_v must be strictly positive")
    return Watts((current_ma / 1000.0) * phases * phase_voltage_v)


def mw_to_ma(
    power_mw: int,
    phases: WallboxPhase = 1,
    phase_voltage_v: float = NOMINAL_PHASE_VOLTAGE_V,
) -> MilliAmps:
    """Convert integer MilliWatts to per-phase integer MilliAmps at nominal phase voltage."""
    if phase_voltage_v <= 0.0:
        raise ValueError("phase_voltage_v must be strictly positive")
    return MilliAmps(round(power_mw / (phases * phase_voltage_v)))


# ---------------------------------------------------------------------------
# Enums & Relay Polarity Metadata
# ---------------------------------------------------------------------------


class GatewayMode(StrEnum):
    NORMAL = "NORMAL"
    THROTTLED = "THROTTLED"
    SAFE_STATE = "SAFE_STATE"


class TariffZone(StrEnum):
    NORMAL = "NORMAL"
    OFF_PEAK = "OFF_PEAK"
    PEAK = "PEAK"


class ActuatorTarget(StrEnum):
    WALLBOX = "WALLBOX"
    HEAT_PUMP = "HEAT_PUMP"
    BATTERY = "BATTERY"


class FaultType(StrEnum):
    CRC_ERROR = "CRC_ERROR"
    CONTACT_BOUNCE = "CONTACT_BOUNCE"
    VOLTAGE_SAG = "VOLTAGE_SAG"
    SENSOR_NOISE = "SENSOR_NOISE"
    LATENCY_SPIKE = "LATENCY_SPIKE"


class RelayChannel(StrEnum):
    WALLBOX = "WALLBOX"
    HEAT_PUMP = "HEAT_PUMP"
    EMERGENCY_BACKUP = "EMERGENCY_BACKUP"


class RelayPolarity(StrEnum):
    NORMALLY_OPEN_FAIL_OPEN = "NO_FAIL_OPEN"
    NORMALLY_CLOSED_FAIL_CLOSED = "NC_FAIL_CLOSED"


class ManualCommandStatus(StrEnum):
    APPLIED = "APPLIED"
    IDEMPOTENT_REPLAY = "IDEMPOTENT_REPLAY"
    PHASE_SWITCH_INITIATED = "PHASE_SWITCH_INITIATED"
    REJECTED = "REJECTED"


class ErrorCode(StrEnum):
    CRC_ERROR = "CRC_ERROR"
    BUS_BACKPRESSURE = "BUS_BACKPRESSURE"
    LATENCY_TIMEOUT = "LATENCY_TIMEOUT"
    WATCHDOG_TOO_FAST = "WATCHDOG_TOO_FAST"
    WATCHDOG_TIMEOUT = "WATCHDOG_TIMEOUT"
    SAFE_STATE_ACTIVE = "SAFE_STATE_ACTIVE"
    CONTROL_BUS_UVLO = "CONTROL_BUS_UVLO"
    INVALID_RESET_TOKEN = "INVALID_RESET_TOKEN"
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
    INVALID_TARGET = "INVALID_TARGET"
    INVALID_VALUE_NON_FINITE = "INVALID_VALUE_NON_FINITE"
    OUT_OF_BOUNDS_NEGATIVE = "OUT_OF_BOUNDS_NEGATIVE"
    OUT_OF_BOUNDS_MAX = "OUT_OF_BOUNDS_MAX"
    OUT_OF_BOUNDS_BATTERY = "OUT_OF_BOUNDS_BATTERY"
    GRID_CAP_EXCEEDED = "GRID_CAP_EXCEEDED"
    EV_NOT_CONNECTED = "EV_NOT_CONNECTED"
    BATTERY_UVLO = "BATTERY_UVLO"
    BATTERY_FULL = "BATTERY_FULL"
    BACKPRESSURE_ACTIVE = "BACKPRESSURE_ACTIVE"
    COOLDOWN_ACTIVE = "COOLDOWN_ACTIVE"
    CONTACTOR_WELDED = "CONTACTOR_WELDED"
    PHASE_SWITCH_BLOCKED = "PHASE_SWITCH_BLOCKED"


RELAY_POLARITY_MAP: Final[Mapping[RelayChannel, RelayPolarity]] = MappingProxyType(
    {
        RelayChannel.WALLBOX: RelayPolarity.NORMALLY_OPEN_FAIL_OPEN,
        RelayChannel.HEAT_PUMP: RelayPolarity.NORMALLY_OPEN_FAIL_OPEN,
        RelayChannel.EMERGENCY_BACKUP: RelayPolarity.NORMALLY_CLOSED_FAIL_CLOSED,
    }
)

# ---------------------------------------------------------------------------
# External HIL TypedDict Schemas
# ---------------------------------------------------------------------------


class PhysicalSnapshotDict(TypedDict):
    net_grid_import_w: float
    pv_generation_w: float
    base_house_load_w: float
    wallbox_power_w: float
    wallbox_phases: WallboxPhase
    wallbox_relay_closed: bool
    heat_pump_power_w: float
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    battery_power_w: float
    battery_soc_pct: float
    control_bus_voltage_v: float
    contactor_welded: bool
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: int


class GatewayStatusDict(TypedDict):
    mode: GatewayMode
    watchdog_tripped: bool
    backpressure_cooldown_until_ms: int
    phase_switch_in_progress: bool
    active_wallbox_phases: WallboxPhase
    last_error_code: ErrorCode | None


class ManualCommandResultDict(TypedDict):
    accepted: bool
    status: str
    reason: str | None


# ---------------------------------------------------------------------------
# Internal Immutable Cross-Layer DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MeterRegistersMW:
    """Driver-domain Modbus-RTU / CAN-Bus telemetry snapshot in integer mW/mA/mV."""

    pv_generation_mw: MilliWatts
    base_house_load_mw: MilliWatts
    critical_backup_load_mw: MilliWatts
    wallbox_power_mw: MilliWatts
    wallbox_current_ma: MilliAmps
    wallbox_phases: WallboxPhase
    wallbox_relay_closed: bool
    heat_pump_power_mw: MilliWatts
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    battery_power_mw: MilliWatts
    battery_soc_pct: float
    battery_max_charge_mw: MilliWatts
    battery_max_discharge_mw: MilliWatts
    battery_capacity_wh: float
    ev_connected: bool
    ev_requested_mw: MilliWatts
    heat_pump_demand_mw: MilliWatts
    tariff_zone: TariffZone
    control_bus_voltage_mv: MilliVolts
    contactor_welded: bool
    contact_bounce_active: bool
    elapsed_zero_current_ms: DurationMs
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: TimestampMs


@dataclass(frozen=True, slots=True)
class MeterTelemetryW:
    """Application/Controller engineering-unit telemetry snapshot in W/A/V."""

    pv_generation_w: Watts
    base_house_load_w: Watts
    critical_backup_load_w: Watts
    wallbox_power_w: Watts
    wallbox_current_a: Amps
    wallbox_phases: WallboxPhase
    wallbox_relay_closed: bool
    heat_pump_power_w: Watts
    heat_pump_relay_closed: bool
    emergency_backup_relay_closed: bool
    emergency_bus_powered: bool
    battery_power_w: Watts
    battery_soc_pct: float
    battery_max_charge_w: Watts
    battery_max_discharge_w: Watts
    battery_capacity_wh: float
    ev_connected: bool
    ev_requested_w: Watts
    heat_pump_demand_w: Watts
    tariff_zone: TariffZone
    control_bus_voltage_v: Volts
    contactor_welded: bool
    contact_bounce_active: bool
    elapsed_zero_current_ms: DurationMs
    consecutive_crc_errors: int
    bus_backpressure_active: bool
    now_ms: TimestampMs


@dataclass(frozen=True, slots=True)
class ActuatorCommandW:
    """Engineering-unit actuator command issued by Application to Controller."""

    target: ActuatorTarget
    power_w: Watts
    desired_phases: WallboxPhase | None = None
    command_id: str | None = None


@dataclass(frozen=True, slots=True)
class ActuatorRegisterCmdMW:
    """Register-level actuator command issued by Controller to Driver HAL."""

    target: ActuatorTarget
    power_mw: MilliWatts
    current_ma: MilliAmps
    relay_closed: bool


@dataclass(frozen=True, slots=True)
class ActuatorSnapshotMW:
    """Pre-cycle register state captured for atomic multi-actuator rollback."""

    wallbox_power_mw: MilliWatts
    wallbox_current_ma: MilliAmps
    wallbox_phases: WallboxPhase
    wallbox_relay_closed: bool
    heat_pump_power_mw: MilliWatts
    heat_pump_relay_closed: bool
    battery_power_mw: MilliWatts


@dataclass(frozen=True, slots=True)
class BusReadResult:
    """Result of a single HAL register-read transaction."""

    ok: bool
    registers: MeterRegistersMW | None = None
    error_code: ErrorCode | None = None
    latency_ms: DurationMs = DurationMs(0)
    backpressure_active: bool = False


@dataclass(frozen=True, slots=True)
class TelemetryReadResult:
    """Result of a Controller telemetry read converted to engineering units."""

    ok: bool
    telemetry: MeterTelemetryW | None = None
    error_code: ErrorCode | None = None
    backpressure_active: bool = False


@dataclass(frozen=True, slots=True)
class LayerWriteResult:
    """Result of a HAL write, phase switch, or Controller multi-actuator batch."""

    ok: bool
    error_code: ErrorCode | None = None
    latency_ms: DurationMs = DurationMs(0)
    rolled_back: bool = False
    backpressure_active: bool = False
    phase_switch_in_progress: bool = False
    active_wallbox_phases: WallboxPhase = 1


@dataclass(frozen=True, slots=True)
class LoadAllocationPlanW:
    """Target actuator allocation computed by LoadRulesProtocol."""

    heat_pump_power_w: Watts
    wallbox_power_w: Watts
    wallbox_target_phases: WallboxPhase
    battery_power_w: Watts
    projected_net_grid_import_w: Watts


@dataclass(frozen=True, slots=True)
class WatchdogTickResult:
    """Outcome of a windowed watchdog kick, timeout check, or forced trip."""

    ok: bool
    tripped: bool
    safe_state_latched: bool
    error_code: ErrorCode | None = None
    dt_ms: DurationMs | None = None


# ---------------------------------------------------------------------------
# Formal Cross-Layer Protocol Interfaces
# ---------------------------------------------------------------------------


class BusHALProtocol(Protocol):
    """Hardware Abstraction Layer contract (driver/bus_hal.py)."""

    def advance_time(self, now_ms: TimestampMs) -> None: ...

    def read_meter_registers(self, now_ms: TimestampMs) -> BusReadResult: ...

    def capture_actuator_snapshot(self) -> ActuatorSnapshotMW: ...

    def restore_actuator_snapshot(
        self, snapshot: ActuatorSnapshotMW, now_ms: TimestampMs
    ) -> None: ...

    def write_actuator_register(
        self, cmd: ActuatorRegisterCmdMW, now_ms: TimestampMs
    ) -> LayerWriteResult: ...

    def set_wallbox_phase(
        self, target_phases: WallboxPhase, now_ms: TimestampMs
    ) -> LayerWriteResult: ...

    def deenergize_all_coils(self, now_ms: TimestampMs) -> None: ...

    def energize_normal_backup_coil(self, now_ms: TimestampMs) -> bool: ...

    def get_control_bus_voltage_mv(self) -> MilliVolts: ...

    def is_bus_backpressure_active(self) -> bool: ...

    def get_active_wallbox_phases(self) -> WallboxPhase: ...

    def is_contactor_welded(self) -> bool: ...

    def is_contact_bounce_active(self) -> bool: ...

    def get_elapsed_zero_current_ms(self, now_ms: TimestampMs) -> DurationMs: ...


class WatchdogProtocol(Protocol):
    """Windowed [20, 50] ms safety watchdog contract (controller/watchdog.py)."""

    def kick(self, now_ms: TimestampMs) -> WatchdogTickResult: ...

    def check_timeout(self, now_ms: TimestampMs) -> WatchdogTickResult: ...

    def trip_safe_state(self, reason: ErrorCode) -> WatchdogTickResult: ...

    def reset(self, reset_token: str) -> bool: ...

    @property
    def is_tripped(self) -> bool: ...

    @property
    def is_safe_state_latched(self) -> bool: ...

    @property
    def last_heartbeat_ms(self) -> TimestampMs | None: ...


class LoadRulesProtocol(Protocol):
    """Dynamic load management, tariff, and PV surplus contract (application/rules.py)."""

    def quantize_wallbox_power(
        self, requested_w: float, current_phases: WallboxPhase
    ) -> tuple[Watts, WallboxPhase]: ...

    def compute_allocation(
        self,
        telemetry: MeterTelemetryW,
        *,
        block_upward_ramps: bool = False,
    ) -> LoadAllocationPlanW: ...


class ControllerRouterProtocol(Protocol):
    """Controller routing, conversion, validation, and rollback contract (controller/router.py)."""

    def advance_clock(self, now_ms: TimestampMs) -> None: ...

    def read_telemetry(self, now_ms: TimestampMs) -> TelemetryReadResult: ...

    def apply_allocation_plan(
        self,
        plan: LoadAllocationPlanW,
        telemetry: MeterTelemetryW,
        now_ms: TimestampMs,
    ) -> LayerWriteResult: ...

    def execute_manual_command(
        self,
        target: str,
        power_w: float,
        now_ms: TimestampMs,
        command_id: str | None = None,
        *,
        safe_state_active: bool = False,
    ) -> ManualCommandResultDict: ...

    def enter_safe_state(self, now_ms: TimestampMs) -> None: ...

    def try_hardware_reset(
        self, now_ms: TimestampMs
    ) -> tuple[bool, ErrorCode | None]: ...

    def get_mode(
        self, now_ms: TimestampMs, *, safe_state_active: bool
    ) -> GatewayMode: ...

    @property
    def backpressure_cooldown_until_ms(self) -> TimestampMs: ...

    @property
    def phase_switch_in_progress(self) -> bool: ...

    @property
    def active_wallbox_phases(self) -> WallboxPhase: ...

    @property
    def last_error_code(self) -> ErrorCode | None: ...

    def record_error(self, error_code: ErrorCode | None) -> None: ...


__all__ = [
    "ActuatorCommandW",
    "ActuatorRegisterCmdMW",
    "ActuatorSnapshotMW",
    "ActuatorTarget",
    "Amps",
    "BACKPRESSURE_COOLDOWN_MS",
    "BATTERY_MAX_SOC_PCT",
    "BATTERY_UVLO_SOC_PCT",
    "BUS_MIN_VOLTAGE_V",
    "BusHALProtocol",
    "BusReadResult",
    "CRC_BACKPRESSURE_THRESHOLD",
    "ControllerRouterProtocol",
    "DEFAULT_BATTERY_CAPACITY_WH",
    "DEFAULT_BATTERY_MAX_CHARGE_W",
    "DEFAULT_BATTERY_MAX_DISCHARGE_W",
    "DEFAULT_CRITICAL_BACKUP_LOAD_W",
    "DurationMs",
    "ErrorCode",
    "FaultType",
    "GatewayMode",
    "GatewayStatusDict",
    "HW_RESET_TOKEN",
    "LATENCY_TIMEOUT_MS",
    "LayerWriteResult",
    "LoadAllocationPlanW",
    "LoadRulesProtocol",
    "MANUAL_RATE_LIMIT_MAX",
    "MANUAL_RATE_LIMIT_WINDOW_MS",
    "MAX_GRID_DRAW_WATTS",
    "MS_PER_HOUR",
    "ManualCommandResultDict",
    "ManualCommandStatus",
    "MeterRegistersMW",
    "MeterTelemetryW",
    "MilliAmps",
    "MilliVolts",
    "MilliWatts",
    "NOMINAL_BUS_VOLTAGE_V",
    "NOMINAL_PHASE_VOLTAGE_V",
    "PHASE_SWITCH_DEAD_TIME_MS",
    "PhysicalSnapshotDict",
    "RELAY_POLARITY_MAP",
    "RelayChannel",
    "RelayPolarity",
    "TariffZone",
    "TelemetryReadResult",
    "TimestampMs",
    "Volts",
    "WALLBOX_1P_MAX_W",
    "WALLBOX_1P_MIN_W",
    "WALLBOX_3P_MAX_W",
    "WALLBOX_3P_MIN_W",
    "WATCHDOG_MAX_MS",
    "WATCHDOG_MIN_MS",
    "WallboxPhase",
    "WatchdogProtocol",
    "WatchdogTickResult",
    "Watts",
    "amps_to_ma",
    "ma_to_amps",
    "ma_to_watts",
    "mv_to_volts",
    "mw_to_ma",
    "mw_to_watts",
    "volts_to_mv",
    "watts_to_ma",
    "watts_to_mw",
]
