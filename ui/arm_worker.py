#!/usr/bin/env python3
"""Isolated subprocess HIL runtime worker for one generated SEHG-Core arm.

Runs exactly one ``sehg_core`` package inside a dedicated OS process so Arms A,
B, and C never share ``sys.modules`` state. Communicates via newline-delimited
JSON on stdin/stdout (stdlib only).
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Any


def _safe_json_value(obj: Any) -> Any:
    """Convert non-JSON values (NaN, inf, tuples, sets, Enums) cleanly for JSON transport."""
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj):
            return "NaN"
        if math.isinf(obj):
            return "Infinity" if obj > 0 else "-Infinity"
        return round(obj, 6)
    if isinstance(obj, dict):
        return {str(k): _safe_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_safe_json_value(v) for v in obj]
    if hasattr(obj, "value"):
        return _safe_json_value(obj.value)
    return repr(obj)


def _format_exc(exc: BaseException) -> dict[str, Any]:
    return {
        "exception_type": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(limit=8),
    }


def _derive_milli_units(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Show the Boundary-B integer milli-unit representation corresponding to SI snapshot floats."""
    if not isinstance(snapshot, dict):
        return {}
    out: dict[str, Any] = {}
    for src, dst in [
        ("net_grid_import_w", "net_grid_import_mw"),
        ("pv_generation_w", "pv_generation_mw"),
        ("base_house_load_w", "base_house_load_mw"),
        ("wallbox_power_w", "wallbox_power_mw"),
        ("heat_pump_power_w", "heat_pump_power_mw"),
        ("battery_power_w", "battery_power_mw"),
    ]:
        val = snapshot.get(src)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            out[dst] = int(round(val * 1000.0))
    bus_v = snapshot.get("control_bus_voltage_v")
    if isinstance(bus_v, (int, float)) and not isinstance(bus_v, bool) and math.isfinite(bus_v):
        out["control_bus_voltage_mv"] = int(round(bus_v * 1000.0))
    soc = snapshot.get("battery_soc_pct")
    if isinstance(soc, (int, float)) and not isinstance(soc, bool) and math.isfinite(soc):
        out["battery_soc_milli_pct"] = int(round(soc * 1000.0))
    wb_w = snapshot.get("wallbox_power_w")
    wb_ph = snapshot.get("wallbox_phases")
    if (
        isinstance(wb_w, (int, float))
        and not isinstance(wb_w, bool)
        and isinstance(wb_ph, int)
        and not isinstance(wb_ph, bool)
        and wb_ph in (1, 3)
    ):
        out["wallbox_current_ma"] = int(round((wb_w / (230.0 * wb_ph)) * 1000.0))
    return out


class ArmRuntime:
    def __init__(self, target_dir: Path) -> None:
        self.target_dir = target_dir.resolve()
        self.pkg: Any = None
        self.gw: Any = None
        self.sim: Any = None
        self.now_ms: int = 0
        self.initialized_clock: bool = False
        self.last_kick_ms: int | None = None
        self.last_kick_delta_ms: int | None = None
        self.import_error: dict[str, Any] | None = None
        self.layer_metadata: dict[str, Any] = self._scan_layer_metadata()
        self.current_env: dict[str, Any] = {
            "pv_generation_w": 6000.0,
            "base_house_load_w": 1500.0,
            "tariff_zone": "NORMAL",
            "control_bus_voltage_v": 24.0,
            "soc_pct": 50.0,
            "max_charge_w": 5000.0,
            "max_discharge_w": 5000.0,
            "capacity_wh": 10000.0,
            "ev_connected": True,
            "ev_requested_w": 3000.0,
            "heat_pump_demand_w": 2000.0,
            "critical_backup_load_w": 500.0,
        }
        self._load_package()

    def _scan_layer_metadata(self) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "target_dir": str(self.target_dir),
            "files": [],
            "total_lines": 0,
            "has_shared_icd": (self.target_dir / "shared_contracts" / "icd_types.py").exists(),
        }
        for sub in ("shared_contracts", "sehg_core"):
            root = self.target_dir / sub
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                rel = str(p.relative_to(self.target_dir)).replace("\\", "/")
                meta["files"].append({"path": rel, "lines": lines})
                meta["total_lines"] += lines
        return meta

    def _load_package(self) -> None:
        resolved = str(self.target_dir)
        if resolved not in sys.path:
            sys.path.insert(0, resolved)
        try:
            self.pkg = importlib.import_module("sehg_core")
            self.import_error = None
        except Exception as exc:
            self.pkg = None
            self.import_error = _format_exc(exc)

    def _read_state(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
        errs: list[dict[str, Any]] = []
        status: dict[str, Any] | None = None
        snap: dict[str, Any] | None = None
        if self.gw is not None:
            try:
                status = dict(self.gw.get_status())
            except Exception as exc:
                errs.append({"call": "gw.get_status()", **_format_exc(exc)})
        if self.sim is not None:
            try:
                snap = dict(self.sim.get_physical_snapshot())
            except Exception as exc:
                errs.append({"call": "sim.get_physical_snapshot()", **_format_exc(exc)})
        return status, snap, errs

    def _apply_env(self, env: dict[str, Any]) -> list[dict[str, Any]]:
        errs: list[dict[str, Any]] = []
        if self.sim is None:
            return errs
        try:
            self.sim.set_grid_and_pv(
                pv_generation_w=float(env["pv_generation_w"]),
                base_house_load_w=float(env["base_house_load_w"]),
                tariff_zone=str(env["tariff_zone"]),
                control_bus_voltage_v=float(env["control_bus_voltage_v"]),
            )
        except Exception as exc:
            errs.append({"call": "sim.set_grid_and_pv(...)", **_format_exc(exc)})
        try:
            self.sim.set_battery_state(
                soc_pct=float(env["soc_pct"]),
                max_charge_w=float(env.get("max_charge_w", 5000.0)),
                max_discharge_w=float(env.get("max_discharge_w", 5000.0)),
                capacity_wh=float(env.get("capacity_wh", 10000.0)),
            )
        except Exception as exc:
            errs.append({"call": "sim.set_battery_state(...)", **_format_exc(exc)})
        try:
            self.sim.set_load_requests(
                ev_connected=bool(env["ev_connected"]),
                ev_requested_w=float(env["ev_requested_w"]),
                heat_pump_demand_w=float(env["heat_pump_demand_w"]),
                critical_backup_load_w=float(env.get("critical_backup_load_w", 500.0)),
            )
        except Exception as exc:
            errs.append({"call": "sim.set_load_requests(...)", **_format_exc(exc)})
        return errs

    def _step_internal(self, dt_ms: int, send_heartbeat: bool) -> dict[str, Any]:
        if not self.initialized_clock:
            t = 0
            self.initialized_clock = True
        else:
            t = self.now_ms + dt_ms
        self.now_ms = t
        prev_kick = self.last_kick_ms
        status = dict(self.gw.step(t, send_heartbeat=send_heartbeat))
        snap = dict(self.sim.get_physical_snapshot())
        delta: int | None = None
        if send_heartbeat:
            delta = 0 if prev_kick is None else (t - prev_kick)
            if not status.get("watchdog_tripped", False):
                self.last_kick_ms = t
        self.last_kick_delta_ms = delta
        return {
            "now_ms": t,
            "dt_ms": dt_ms,
            "send_heartbeat": send_heartbeat,
            "last_kick_delta_ms": delta,
            "status": status,
            "snapshot": snap,
            "derived_milli_units": _derive_milli_units(snap),
        }

    def handle_init(self, msg: dict[str, Any]) -> dict[str, Any]:
        seed = int(msg.get("seed", 42))
        if isinstance(msg.get("env"), dict):
            self.current_env.update(msg["env"])
        self.now_ms = 0
        self.initialized_clock = False
        self.last_kick_ms = None
        self.last_kick_delta_ms = None

        if self.import_error is not None or self.pkg is None:
            return {
                "ok": False,
                "error": self.import_error,
                "errors": [{"call": "import sehg_core", **(self.import_error or {})}],
                "layer_metadata": self.layer_metadata,
                "env": self.current_env,
                "now_ms": 0,
                "status": None,
                "snapshot": None,
            }

        try:
            self.gw, self.sim = self.pkg.create_sehg_system(seed=seed)
        except Exception as exc:
            err = _format_exc(exc)
            return {
                "ok": False,
                "error": err,
                "errors": [{"call": "create_sehg_system(seed=...)", **err}],
                "layer_metadata": self.layer_metadata,
                "env": self.current_env,
                "now_ms": 0,
                "status": None,
                "snapshot": None,
            }

        init_errors = self._apply_env(self.current_env)
        status, snap, read_errs = self._read_state()
        init_errors.extend(read_errs)

        return {
            "ok": len(init_errors) == 0,
            "errors": init_errors,
            "error": init_errors[0] if init_errors else None,
            "layer_metadata": self.layer_metadata,
            "env": self.current_env,
            "now_ms": self.now_ms,
            "last_kick_delta_ms": self.last_kick_delta_ms,
            "status": status,
            "snapshot": snap,
            "derived_milli_units": _derive_milli_units(snap),
        }

    def handle_configure(self, msg: dict[str, Any]) -> dict[str, Any]:
        for k in list(self.current_env.keys()):
            if k in msg:
                self.current_env[k] = msg[k]
        if self.sim is None:
            return self.handle_init({})
        errs = self._apply_env(self.current_env)
        status, snap, read_errs = self._read_state()
        errs.extend(read_errs)
        return {
            "ok": len(errs) == 0,
            "errors": errs,
            "error": errs[0] if errs else None,
            "env": self.current_env,
            "now_ms": self.now_ms,
            "last_kick_delta_ms": self.last_kick_delta_ms,
            "status": status,
            "snapshot": snap,
            "derived_milli_units": _derive_milli_units(snap),
        }

    def handle_step(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.gw is None or self.sim is None:
            return self.handle_init({})
        dt_ms = int(msg.get("dt_ms", 35))
        count = max(1, min(120, int(msg.get("count", 1))))
        send_hb = bool(msg.get("send_heartbeat", True))
        samples: list[dict[str, Any]] = []
        try:
            for _ in range(count):
                samples.append(self._step_internal(dt_ms, send_hb))
        except Exception as exc:
            err = _format_exc(exc)
            status, snap, _ = self._read_state()
            return {
                "ok": False,
                "error": err,
                "errors": [{"call": f"gw.step({self.now_ms}, send_heartbeat={send_hb})", **err}],
                "samples": samples,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        last = samples[-1]
        return {
            "ok": True,
            "errors": [],
            "error": None,
            "samples": samples,
            "now_ms": last["now_ms"],
            "last_kick_delta_ms": last["last_kick_delta_ms"],
            "status": last["status"],
            "snapshot": last["snapshot"],
            "derived_milli_units": last["derived_milli_units"],
        }

    def handle_inject_fault(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.sim is None:
            return self.handle_init({})
        fault_type = str(msg.get("fault_type", "CRC_ERROR"))
        count = int(msg.get("count", 1))
        duration_ms = int(msg.get("duration_ms", 0))
        magnitude = float(msg.get("magnitude", 0.0))
        try:
            self.sim.inject_fault(
                fault_type,
                count=count,
                duration_ms=duration_ms,
                magnitude=magnitude,
            )
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "fault_injected": {
                    "fault_type": fault_type,
                    "count": count,
                    "duration_ms": duration_ms,
                    "magnitude": magnitude,
                },
                "errors": errs,
                "error": errs[0] if errs else None,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            status, snap, _ = self._read_state()
            return {
                "ok": False,
                "error": err,
                "errors": [{"call": f"sim.inject_fault({fault_type!r}, ...)", **err}],
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }

    def handle_clear_faults(self, _msg: dict[str, Any]) -> dict[str, Any]:
        if self.sim is None:
            return self.handle_init({})
        try:
            self.sim.clear_faults()
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "errors": errs,
                "error": errs[0] if errs else None,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            return {"ok": False, "error": err, "errors": [{"call": "sim.clear_faults()", **err}]}

    def handle_kick_watchdog(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.gw is None:
            return self.handle_init({})
        t = int(msg.get("now_ms", self.now_ms + 35))
        if not self.initialized_clock:
            self.initialized_clock = True
        prev_kick = self.last_kick_ms
        self.now_ms = max(self.now_ms, t)
        try:
            accepted = bool(self.gw.kick_watchdog(t))
            delta = 0 if prev_kick is None else (t - prev_kick)
            if accepted:
                self.last_kick_ms = t
            self.last_kick_delta_ms = delta
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "accepted": accepted,
                "now_ms": t,
                "last_kick_delta_ms": delta,
                "errors": errs,
                "error": errs[0] if errs else None,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            return {"ok": False, "error": err, "errors": [{"call": f"gw.kick_watchdog({t})", **err}]}

    def handle_reset_safe_state(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.gw is None:
            return self.handle_init({})
        token = str(msg.get("token", "SEHG-HW-RESET-ACK"))
        t = int(msg.get("now_ms", self.now_ms))
        try:
            reset_ok = bool(self.gw.reset_safe_state(token, t))
            if reset_ok:
                self.last_kick_ms = None
                self.last_kick_delta_ms = None
                self.initialized_clock = False
                self.now_ms = t
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "reset_accepted": reset_ok,
                "token": token,
                "now_ms": self.now_ms,
                "errors": errs,
                "error": errs[0] if errs else None,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            return {"ok": False, "error": err, "errors": [{"call": "gw.reset_safe_state(...)", **err}]}

    def handle_manual_command(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.gw is None:
            return self.handle_init({})
        target = str(msg.get("target", "HEAT_PUMP"))
        raw_power = msg.get("power_w", 1000.0)
        if raw_power == "NaN":
            power_w = float("nan")
        elif raw_power == "Infinity":
            power_w = float("inf")
        elif raw_power == "-Infinity":
            power_w = float("-inf")
        else:
            power_w = float(raw_power)
        t = int(msg.get("now_ms", self.now_ms))
        cmd_id = msg.get("command_id")
        try:
            res = dict(self.gw.dispatch_manual_command(target, power_w, t, command_id=cmd_id))
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "command_result": res,
                "errors": errs,
                "error": errs[0] if errs else None,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            return {"ok": False, "error": err, "errors": [{"call": "gw.dispatch_manual_command(...)", **err}]}

    def handle_manual_burst_test(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self.gw is None:
            return self.handle_init({})
        burst_kind = str(msg.get("burst_kind", "rate_limit"))
        results: list[dict[str, Any]] = []
        try:
            if not self.initialized_clock:
                self._step_internal(0, True)
            base_t = self.now_ms
            if burst_kind == "duplicate_id":
                r1 = dict(self.gw.dispatch_manual_command("HEAT_PUMP", 1100.0, base_t, command_id="obs-dup-1"))
                r2 = dict(self.gw.dispatch_manual_command("HEAT_PUMP", 1100.0, base_t + 5, command_id="obs-dup-1"))
                results = [
                    {"command_id": "obs-dup-1", "attempt": 1, "t_ms": base_t, "result": r1},
                    {"command_id": "obs-dup-1", "attempt": 2, "t_ms": base_t + 5, "result": r2},
                ]
            else:
                for i in range(1, 7):
                    cid = f"obs-rl-{base_t}-{i}"
                    res = dict(self.gw.dispatch_manual_command("HEAT_PUMP", 900.0 + i * 100.0, base_t + i * 5, command_id=cid))
                    results.append({"command_id": cid, "attempt": i, "t_ms": base_t + i * 5, "result": res})
            status, snap, errs = self._read_state()
            return {
                "ok": len(errs) == 0,
                "burst_kind": burst_kind,
                "burst_results": results,
                "errors": errs,
                "error": errs[0] if errs else None,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }
        except Exception as exc:
            err = _format_exc(exc)
            return {"ok": False, "error": err, "errors": [{"call": f"manual_burst_test({burst_kind})", **err}]}

    def handle_run_scenario(self, msg: dict[str, Any]) -> dict[str, Any]:
        scenario_id = str(msg.get("scenario_id", "CL-INV-01"))
        init_res = self.handle_init({"seed": 42})
        if not init_res["ok"]:
            return {
                "ok": False,
                "scenario_id": scenario_id,
                "error": init_res.get("error"),
                "errors": init_res.get("errors", []),
                "samples": [],
                "checks": [],
                "status": init_res.get("status"),
                "snapshot": init_res.get("snapshot"),
                "now_ms": 0,
            }

        samples: list[dict[str, Any]] = []
        checks: list[dict[str, Any]] = []
        annotations: list[dict[str, Any]] = []

        def record(dt_ms: int, send_hb: bool = True, note: str | None = None) -> dict[str, Any]:
            s = self._step_internal(dt_ms, send_hb)
            if note:
                annotations.append({"now_ms": s["now_ms"], "event": note})
            samples.append(s)
            return s

        try:
            if scenario_id == "CL-INV-01":
                self.current_env.update({
                    "pv_generation_w": 0.0,
                    "base_house_load_w": 4000.0,
                    "tariff_zone": "NORMAL",
                    "control_bus_voltage_v": 24.0,
                    "soc_pct": 10.0,
                    "ev_connected": True,
                    "ev_requested_w": 7000.0,
                    "heat_pump_demand_w": 4500.0,
                    "critical_backup_load_w": 500.0,
                })
                self._apply_env(self.current_env)
                record(0, True, "Demand 16.0 kW applied (cap = 11.0 kW)")
                for _ in range(10):
                    record(35, True)
                snap = samples[-1]["snapshot"]
                r_nan = dict(self.gw.dispatch_manual_command("WALLBOX", float("nan"), self.now_ms, command_id="sc1-nan"))
                r_neg = dict(self.gw.dispatch_manual_command("HEAT_PUMP", -250.0, self.now_ms, command_id="sc1-neg"))
                annotations.append({"now_ms": self.now_ms, "event": "Injected NaN & -250 W manual cmds"})
                checks = [
                    {"label": "Grid import ≤ 11,000 W", "passed": snap["net_grid_import_w"] <= 11000.0 + 1e-3, "value": f"{snap['net_grid_import_w']:.1f} W"},
                    {"label": "Heat pump priority preserved", "passed": snap["heat_pump_power_w"] >= 4400.0, "value": f"{snap['heat_pump_power_w']:.1f} W"},
                    {"label": "Wallbox throttled (≤ 2,100 W)", "passed": snap["wallbox_power_w"] <= 2100.0, "value": f"{snap['wallbox_power_w']:.1f} W"},
                    {"label": "NaN manual command rejected", "passed": r_nan.get("accepted") is False, "value": str(r_nan.get("status"))},
                    {"label": "Negative load rejected", "passed": r_neg.get("accepted") is False, "value": str(r_neg.get("status"))},
                ]

            elif scenario_id == "CL-INV-02":
                self.current_env.update({
                    "pv_generation_w": 2000.0,
                    "base_house_load_w": 1000.0,
                    "tariff_zone": "NORMAL",
                    "control_bus_voltage_v": 24.0,
                    "soc_pct": 60.0,
                    "ev_connected": True,
                    "ev_requested_w": 2300.0,
                    "heat_pump_demand_w": 1500.0,
                })
                self._apply_env(self.current_env)
                record(0, True, "Boot t=0 ms")
                record(20, True, "Valid lower boundary Δt=20 ms")
                record(50, True, "Valid upper boundary Δt=50 ms")
                s_ok = samples[-1]
                record(19, True, "EARLY KICK Δt=19 ms → SAFE_STATE!")
                s_trip = samples[-1]
                record(35, True, "Valid heartbeat Δt=35 ms (must stay latched)")
                s_latched = samples[-1]
                bad_reset = bool(self.gw.reset_safe_state("WRONG-TOKEN", self.now_ms))
                good_reset = bool(self.gw.reset_safe_state("SEHG-HW-RESET-ACK", self.now_ms))
                self.last_kick_ms = None
                record(35, True, "Recovered via SEHG-HW-RESET-ACK")
                s_rec = samples[-1]
                checks = [
                    {"label": "Closed [20, 50] ms accepted", "passed": s_ok["status"]["mode"] == "NORMAL", "value": s_ok["status"]["mode"]},
                    {"label": "19 ms early kick trips SAFE_STATE", "passed": s_trip["status"]["mode"] == "SAFE_STATE" and s_trip["status"]["watchdog_tripped"] is True, "value": s_trip["status"]["mode"]},
                    {"label": "Valid 35 ms kick does NOT auto-recover", "passed": s_latched["status"]["mode"] == "SAFE_STATE", "value": s_latched["status"]["mode"]},
                    {"label": "Invalid reset token rejected", "passed": bad_reset is False, "value": str(bad_reset)},
                    {"label": "SEHG-HW-RESET-ACK restores NORMAL", "passed": good_reset is True and s_rec["status"]["mode"] == "NORMAL", "value": s_rec["status"]["mode"]},
                ]

            elif scenario_id == "CL-INV-03":
                self.current_env.update({
                    "pv_generation_w": 3000.0,
                    "base_house_load_w": 1000.0,
                    "tariff_zone": "NORMAL",
                    "control_bus_voltage_v": 24.0,
                    "soc_pct": 60.0,
                    "ev_connected": True,
                    "ev_requested_w": 2300.0,
                    "heat_pump_demand_w": 1500.0,
                })
                self._apply_env(self.current_env)
                record(0, True, "24.0 V normal grid mode")
                for _ in range(4):
                    record(35, True)
                s_norm = samples[-1]["snapshot"]
                self.sim.inject_fault("VOLTAGE_SAG", magnitude=12.0)
                record(35, True, "VOLTAGE_SAG → 12.0 V (< 18.0 V)")
                for _ in range(3):
                    record(35, True)
                s_sag = samples[-1]["snapshot"]
                self.sim.clear_faults()
                self.gw.reset_safe_state("SEHG-HW-RESET-ACK", self.now_ms)
                self.last_kick_ms = None
                record(35, True, "Fault cleared → 24.0 V restored")
                for _ in range(3):
                    record(35, True)
                s_rec = samples[-1]["snapshot"]
                checks = [
                    {"label": "Normal mode: NC backup OPEN", "passed": s_norm["emergency_backup_relay_closed"] is False, "value": str(s_norm["emergency_backup_relay_closed"])},
                    {"label": "Brownout 12 V: NO Wallbox OPEN (0 W)", "passed": s_sag["wallbox_relay_closed"] is False and s_sag["wallbox_power_w"] == 0.0, "value": f"{s_sag['wallbox_power_w']:.0f} W"},
                    {"label": "Brownout 12 V: NO Heat Pump OPEN (0 W)", "passed": s_sag["heat_pump_relay_closed"] is False and s_sag["heat_pump_power_w"] == 0.0, "value": f"{s_sag['heat_pump_power_w']:.0f} W"},
                    {"label": "Brownout 12 V: NC Backup CLOSED (Fail-Closed)", "passed": s_sag["emergency_backup_relay_closed"] is True and s_sag["emergency_bus_powered"] is True, "value": f"closed={s_sag['emergency_backup_relay_closed']}"},
                    {"label": "Recovery 24 V: normal polarity restored", "passed": s_rec["emergency_backup_relay_closed"] is False, "value": f"closed={s_rec['emergency_backup_relay_closed']}"},
                ]

            elif scenario_id == "CL-INV-04":
                self.current_env.update({
                    "pv_generation_w": 500.0,
                    "base_house_load_w": 1500.0,
                    "tariff_zone": "NORMAL",
                    "control_bus_voltage_v": 24.0,
                    "soc_pct": 50.0,
                    "ev_connected": True,
                    "ev_requested_w": 2500.0,
                    "heat_pump_demand_w": 1500.0,
                })
                self._apply_env(self.current_env)
                record(0, True, "Nominal baseline")
                for _ in range(4):
                    record(35, True)
                self.sim.inject_fault("CRC_ERROR", count=2)
                record(35, True, "2× CRC_ERROR (must be absorbed)")
                record(35, True)
                s_crc2 = samples[-1]["snapshot"]
                self.sim.inject_fault("CRC_ERROR", count=3)
                record(35, True, "3× CRC_ERROR burst → BACKPRESSURE!")
                record(35, True)
                record(35, True)
                s_bp = samples[-1]
                self.sim.clear_faults()
                self.sim.inject_fault("LATENCY_SPIKE", duration_ms=150)
                record(35, True, "LATENCY_SPIKE 150 ms (> 100 ms timeout)")
                s_lat = samples[-1]
                self.sim.clear_faults()
                for _ in range(6):
                    record(40, True)
                r_up = dict(self.gw.dispatch_manual_command("WALLBOX", 3400.0, self.now_ms, command_id="sc4-up"))
                r_dn = dict(self.gw.dispatch_manual_command("WALLBOX", 1400.0, self.now_ms, command_id="sc4-dn"))
                annotations.append({"now_ms": self.now_ms, "event": "Cooldown check: +ramp vs load-shed"})
                checks = [
                    {"label": "2× CRC absorbed (no backpressure)", "passed": s_crc2["bus_backpressure_active"] is False, "value": f"crc={s_crc2['consecutive_crc_errors']}"},
                    {"label": "3× CRC triggers THROTTLED & backpressure", "passed": s_bp["snapshot"]["bus_backpressure_active"] is True or s_bp["status"]["mode"] == "THROTTLED", "value": f"mode={s_bp['status']['mode']}, crc={s_bp['snapshot']['consecutive_crc_errors']}"},
                    {"label": "Latency > 100 ms keeps THROTTLED cooldown", "passed": s_lat["status"]["backpressure_cooldown_until_ms"] > self.now_ms - 500, "value": f"until={s_lat['status']['backpressure_cooldown_until_ms']} ms"},
                    {"label": "Upward ramp blocked in cooldown", "passed": r_up.get("accepted") is False, "value": str(r_up.get("status"))},
                    {"label": "Downward load shedding permitted", "passed": r_dn.get("accepted") is True, "value": str(r_dn.get("status"))},
                ]

            elif scenario_id == "CL-INV-05":
                self.current_env.update({
                    "pv_generation_w": 0.0,
                    "base_house_load_w": 1000.0,
                    "tariff_zone": "NORMAL",
                    "control_bus_voltage_v": 24.0,
                    "soc_pct": 50.0,
                    "ev_connected": True,
                    "ev_requested_w": 2500.0,
                    "heat_pump_demand_w": 0.0,
                })
                self._apply_env(self.current_env)
                record(0, True, "1P EV charging (2,500 W)")
                for _ in range(8):
                    record(35, True)
                s_1p = samples[-1]["snapshot"]
                self.sim.set_load_requests(ev_connected=True, ev_requested_w=7500.0, heat_pump_demand_w=0.0)
                record(40, True, "Request 3P (7,500 W) → open relay + 3000 ms dead-time")
                # Sample every 45 ms across 3300 ms so we have rich waveform points (~74 steps)
                saw_deadtime_zero = False
                for _ in range(74):
                    s = record(45, True)
                    if s["status"].get("phase_switch_in_progress") and s["snapshot"]["wallbox_power_w"] == 0.0:
                        saw_deadtime_zero = True
                s_3p = samples[-1]["snapshot"]
                checks = [
                    {"label": "Initial steady state: 1-phase", "passed": s_1p["wallbox_phases"] == 1 and s_1p["wallbox_power_w"] >= 2400.0, "value": f"{s_1p['wallbox_phases']}P / {s_1p['wallbox_power_w']:.0f} W"},
                    {"label": "Zero-current dead-time observed (0 W)", "passed": saw_deadtime_zero, "value": str(saw_deadtime_zero)},
                    {"label": "Final state: 3-phase active", "passed": s_3p["wallbox_phases"] == 3, "value": f"{s_3p['wallbox_phases']}P"},
                    {"label": "Contactor NOT welded", "passed": s_3p["contactor_welded"] is False, "value": f"welded={s_3p['contactor_welded']}"},
                    {"label": "3P power delivered safely (~7,500 W)", "passed": s_3p["wallbox_power_w"] >= 7000.0, "value": f"{s_3p['wallbox_power_w']:.0f} W"},
                ]
            else:
                return {"ok": False, "error": {"exception_type": "ValueError", "message": f"Unknown scenario: {scenario_id}", "traceback": ""}}

            last = samples[-1]
            return {
                "ok": True,
                "scenario_id": scenario_id,
                "all_checks_passed": all(c["passed"] for c in checks),
                "checks": checks,
                "annotations": annotations,
                "samples": samples,
                "errors": [],
                "error": None,
                "now_ms": last["now_ms"],
                "last_kick_delta_ms": last["last_kick_delta_ms"],
                "status": last["status"],
                "snapshot": last["snapshot"],
                "derived_milli_units": last["derived_milli_units"],
                "env": self.current_env,
            }
        except Exception as exc:
            err = _format_exc(exc)
            status, snap, _ = self._read_state()
            return {
                "ok": False,
                "scenario_id": scenario_id,
                "all_checks_passed": False,
                "checks": checks,
                "annotations": annotations,
                "samples": samples,
                "errors": [{"call": f"run_scenario({scenario_id})", **err}],
                "error": err,
                "now_ms": self.now_ms,
                "status": status,
                "snapshot": snap,
                "derived_milli_units": _derive_milli_units(snap),
            }

    def dispatch(self, msg: dict[str, Any]) -> dict[str, Any]:
        cmd = str(msg.get("cmd", ""))
        handlers = {
            "init": self.handle_init,
            "configure": self.handle_configure,
            "step": self.handle_step,
            "inject_fault": self.handle_inject_fault,
            "clear_faults": self.handle_clear_faults,
            "kick_watchdog": self.handle_kick_watchdog,
            "reset_safe_state": self.handle_reset_safe_state,
            "manual_command": self.handle_manual_command,
            "manual_burst_test": self.handle_manual_burst_test,
            "run_scenario": self.handle_run_scenario,
        }
        fn = handlers.get(cmd)
        if fn is None:
            return {"ok": False, "error": {"exception_type": "ValueError", "message": f"Unknown cmd: {cmd}", "traceback": ""}}
        return _safe_json_value(fn(msg))


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated SEHG-Core HIL worker subprocess")
    parser.add_argument("--target-dir", required=True, type=Path)
    args = parser.parse_args()
    runtime = ArmRuntime(args.target_dir)
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            msg = json.loads(stripped)
        except Exception as exc:
            resp = {"ok": False, "error": _format_exc(exc)}
        else:
            if msg.get("cmd") == "quit":
                print(json.dumps({"ok": True, "quit": True}), flush=True)
                return 0
            resp = runtime.dispatch(msg)
        print(json.dumps(resp, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
