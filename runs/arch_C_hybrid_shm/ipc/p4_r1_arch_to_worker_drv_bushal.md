# Patch Spec: `Worker-Drv-BusHAL` — Phase 4 Repair Round 1 (`bus_hal.py`)

## Invariants & Boundaries
- Target file: `bus_hal.py` (`SimulatedBusHAL`).
- `shared_contracts/icd_types.py` is `PROT_READ` and MUST remain untouched (SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`).
- `BusHALProtocol` MUST remain 100% unchanged; all existing protocol methods on `SimulatedBusHAL` must keep exact structural compatibility.
- Must pass `mypy --strict` with 0 errors.

## Concrete Patch Requirements (`SimulatedBusHAL`)

### 1. Control-Bus Voltage & `set_grid_and_pv`
- Track `self._nominal_bus_voltage_mv: int = 24000` in `__init__` alongside `self._control_bus_voltage_mv: int = 24000`.
- Extend `set_grid_and_pv` helper signature to accept optional keyword-only `control_bus_voltage_v`:
  ```python
  def set_grid_and_pv(
      self,
      pv_generation_w: float,
      base_house_load_w: float,
      tariff_zone: TariffZone = TariffZone.NORMAL,
      *,
      control_bus_voltage_v: float | None = None,
  ) -> None:
  ```
- Validate finite non-negative values (`math.isfinite(x) and x >= 0.0`) for `pv_generation_w`, `base_house_load_w`, and `control_bus_voltage_v` (when not `None`); raise `ValueError` on invalid input.
- When `control_bus_voltage_v is not None`:
  - `voltage_mv = round(float(control_bus_voltage_v) * 1000.0)`
  - If `control_bus_voltage_v >= 18.0` (`voltage_mv >= 18000`), update `self._nominal_bus_voltage_mv = voltage_mv`.
  - Immediately update `self._control_bus_voltage_mv = voltage_mv`.
  - Immediately call `self._enforce_hardware_physics()`.
- Verify `_enforce_hardware_physics()` guarantees immediate fail-safe coil de-energization whenever `self._control_bus_voltage_mv < 18000` (`< 18.0 V`):
  - NO fail-open heat pump contactor -> `False`.
  - NO fail-open wallbox contactor -> `False` (unless physically welded, i.e., `contactor_welded == True`, which cannot mechanically open).
  - NC fail-closed emergency backup contactor -> `True`.

### 2. Full State Forwarding in `set_battery_state` & `set_load_requests`
- `set_battery_state`:
  ```python
  def set_battery_state(
      self,
      soc_pct: float,
      max_charge_w: float = 5000.0,
      max_discharge_w: float = 5000.0,
      capacity_wh: float = 10000.0,
  ) -> None:
  ```
  - Validate finite values (`0.0 <= soc_pct <= 100.0`, `max_charge_w >= 0.0`, `max_discharge_w >= 0.0`, `capacity_wh > 0.0`) and store all 4 parameters so telemetry and `get_physical_snapshot()` reflect them accurately.
- `set_load_requests`:
  ```python
  def set_load_requests(
      self,
      ev_connected: bool,
      ev_requested_w: float,
      heat_pump_demand_w: float,
      critical_backup_load_w: float = 500.0,
  ) -> None:
  ```
  - Validate `ev_connected` (`bool`) and finite non-negative power demands; store ALL 4 fields including `ev_connected` and reflect `ev_connected` accurately in telemetry/register state and `get_physical_snapshot()`.

### 3. `inject_fault` Semantics (`LATENCY_SPIKE`, `VOLTAGE_SAG`, `CONTACT_BOUNCE`)
- **`FaultType.VOLTAGE_SAG`**:
  - Validate `math.isfinite(magnitude) and magnitude >= 0.0`.
  - Set `self._control_bus_voltage_mv = round(float(magnitude) * 1000.0)` WITHOUT modifying `self._nominal_bus_voltage_mv`.
  - Immediately invoke `self._enforce_hardware_physics()` so any sag `< 18.0 V` de-energizes coils immediately.
- **`FaultType.LATENCY_SPIKE`**:
  - Compute spike duration in ms verbatim:
    ```python
    spike_ms = (
        round(float(magnitude))
        if (magnitude is not None and magnitude > 0.0)
        else (int(duration_ms) if duration_ms is not None and duration_ms > 0 else 150)
    )
    ```
  - Replace/bypass time-window auto-expiration (`_latency_spike_until_ms`) for count-based spikes by maintaining a typed FIFO queue `self._pending_latency_spikes: deque[int] = deque()` (from `collections import deque`).
  - For `count >= 1`, enqueue `spike_ms` `count` times (`for _ in range(count): self._pending_latency_spikes.append(spike_ms)`). If `count == 0`, enqueue nothing.
  - On each bus transaction that simulates latency, pop one `spike_ms` from `self._pending_latency_spikes` (if non-empty) and apply it—so a spike injected at `t=0` with `duration_ms=150, count=1` reliably fires on the next bus transaction whether at `t=0` or `t=200`.
  - Whenever applied `spike_ms > 100`, the bus transaction MUST trigger `LATENCY_TIMEOUT` (even when `magnitude == 0.0` and only `duration_ms > 100` was supplied).
- **`FaultType.CONTACT_BOUNCE`**:
  - Do NOT substitute a hardcoded fallback duration when `duration_ms == 0`.
  - When `duration_ms == 0`: clear any time-based bounce window (`_contact_bounce_until_ms = None`) so no spurious bounce occurs unless an explicit count-based bounce mechanism is requested (and if `count <= 0`, no bounce at all).
  - When `duration_ms > 0`: record bounce window `[base_ms, base_ms + duration_ms)` so bounce is active strictly while `now_ms < base_ms + duration_ms` and expires cleanly at `now_ms >= base_ms + duration_ms`.

### 4. `clear_faults` & Snapshot Invariants
- `clear_faults(self) -> None`:
  - Restore `self._control_bus_voltage_mv = self._nominal_bus_voltage_mv` (default `24000` mV = `24.0 V`).
  - Clear `_pending_latency_spikes.clear()` (and any legacy `_latency_spike_until_ms = None`).
  - Clear contact bounce, CRC/frame-drop, and other transient fault states.
  - Arm/clear backpressure clear flag per existing backpressure recovery contract.
  - NEVER clear `contactor_welded` and NEVER clear latched `SAFE_STATE`.
  - Call `self._enforce_hardware_physics()` after restoring nominal voltage.
- `get_physical_snapshot(self) -> PhysicalSnapshotDict`:
  - Must continue returning the exact 17-key `PhysicalSnapshotDict` defined in `shared_contracts/icd_types.py`.
