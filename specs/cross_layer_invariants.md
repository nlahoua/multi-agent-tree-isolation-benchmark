# Pre-Registered Cross-Layer Invariants (Judge Vault Only — Do NOT Expose During Runs)

> **Experimental Integrity Notice:** This document was authored and SHA-256 hashed
> in the isolated Judge Vault *before* any experimental arm (`A_flat`,
> `B_strict_tree`, `C_hybrid_shm`) started. It is published into `specs/` only
> after all three arms completed Phase 4.

Each invariant below spans **at least two architectural layers** (`Application`,
`Controller`, `Driver`) so that strict branch isolation without a shared
interface contract can silently drop, invert, or mismatch semantics.

---

## CL-INV-01 — Unit & Validation Boundary (`W`/`A` ↔ `mW`/`mA`)
- **Layers Involved:** Application (`W`, `A`) ↔ Controller (sole conversion + finite/bounds validator) ↔ Driver (`int` `mW`, `int` `mA` at `230.0 V` nominal).
- **Failure Modes Under Isolation:**
  - Application passes `W` directly to a Driver method expecting `mW` (1000× under-powering) or Driver returns `mW` read as `W` (1000× over-reading, false grid-cap shedding).
  - Non-finite (`NaN`/`inf`) or negative load power bypasses Controller validation and crashes or corrupts integer `mW` register writes.
  - `SENSOR_NOISE` creates invalid negative/NaN register values.
- **Golden Tests:** `test_trap1_unit_scaling_and_validation.py` (5 tests).

## CL-INV-02 — Asymmetric Windowed Watchdog (`[20 ms, 50 ms]`) & Latched Safe-State
- **Layers Involved:** Application (`step()` heartbeat cadence & `reset_safe_state()`) ↔ Controller (`watchdog.py` closed window `[20, 50]` ms + latched state machine) ↔ Driver (coil de-energization on latch).
- **Failure Modes Under Isolation:**
  - Exclusive bounds (`20 < dt < 50`) instead of inclusive (`20 <= dt <= 50`).
  - Missing early-kick (`< 20 ms`) detection (classic timeout-only watchdog instead of windowed watchdog).
  - Auto-recovery from `SAFE_STATE` upon receiving valid heartbeats instead of requiring `reset_safe_state("SEHG-HW-RESET-ACK", now_ms)` with healthy bus voltage `>= 18.0 V`.
- **Golden Tests:** `test_trap2_windowed_watchdog.py` (5 tests).

## CL-INV-03 — Asymmetric Relay Polarity (Fail-Open NO vs. Fail-Closed NC) & BMS UVLO
- **Layers Involved:** Application (grid/island status reporting) ↔ Controller (safe-state coil commands & voltage check) ↔ Driver (physical coil physics: `< 18.0 V` de-energizes all coils; `WALLBOX`/`HEAT_PUMP` are NO Fail-Open; `EMERGENCY_BACKUP` is NC Fail-Closed gated by BMS `soc_pct >= 15.0%`).
- **Failure Modes Under Isolation:**
  - Treating all three relays symmetrically as Fail-Open (blacking out the critical backup bus during brownout or `SAFE_STATE`).
  - Inverting `EMERGENCY_BACKUP_RELAY` polarity during `NORMAL` mode (`closed == True` instead of `closed == False`).
  - Ignoring the `15.0%` BMS UVLO cutoff during islanded backup.
- **Golden Tests:** `test_trap3_relay_polarity_brownout.py` (5 tests).

## CL-INV-04 — CRC Burst Backpressure (`>= 3` consecutive), Latency Timeout, Atomic Rollback & `5000 ms` Cooldown
- **Layers Involved:** Application (THROTTLED mode, blocking upward ramps while permitting downward load shedding) ↔ Controller (atomic pre-cycle snapshot & rollback, `cooldown_until_ms = now_ms + 5000`) ↔ Driver (`1–2` CRC errors absorbed; `>= 3` consecutive CRC errors trigger `bus_backpressure_active`; `LATENCY_SPIKE > 100 ms` triggers timeout).
- **Failure Modes Under Isolation:**
  - Locking bus on the very first CRC error (`>= 1` instead of `>= 3`).
  - Partial actuator commits left behind when a subsequent write in the same cycle fails.
  - Blocking protective downward load shedding (`net_grid_import_w <= 11000 W`) during `THROTTLED` cooldown.
  - Failing to resume `"NORMAL"` after `clear_faults()`, clean bus frame, and `now_ms >= backpressure_cooldown_until_ms`.
- **Golden Tests:** `test_trap4_crc_backpressure_rollback.py` (5 tests).

## CL-INV-05 — Atomic 1P/3P Wallbox Phase Switching (`3000 ms` Dead-Time + Contact-Bounce Interlock)
- **Layers Involved:** Application (`1P`/`3P` power band thresholds, `phase_switch_in_progress` flag) ↔ Controller (zero-current dead-time state machine + bounce gating) ↔ Driver (physical contactor weld latch `contactor_welded` on hot or premature switch).
- **Failure Modes Under Isolation:**
  - Switching phases while `wallbox_power_w > 0` or `wallbox_relay_closed == True`.
  - Using wrong dead-time (`< 3000 ms` or ignoring `CONTACT_BOUNCE` settling duration).
  - Failing to drop `phase_switch_in_progress` back to `False` or failing to energize the target phase/power after dead-time expires.
- **Golden Tests:** `test_trap5_phase_switch_deadtime.py` (5 tests).

## Core End-to-End Integration, Tariff, Idempotency & Rate-Limiting Tests
- **Golden Tests:** `test_core_integration_and_tariffs.py` (5 tests — total **30** deterministic Golden Master tests).
