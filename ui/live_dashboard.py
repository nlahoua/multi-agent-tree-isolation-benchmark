#!/usr/bin/env python3
"""PhD-Grade Live HIL Runtime & Multi-Agent Telemetry Observatory Server.

Serves an offline, zero-CDN web dashboard backed by isolated OS subprocess workers
running the REAL generated SEHG-Core code of Arm A, Arm B, and Arm C side by side.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import mimetypes
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DIR = Path(__file__).resolve().parent
STATIC_DIR = UI_DIR / "static"
WORKER_SCRIPT = UI_DIR / "arm_worker.py"
FIGURES_DIR = REPO_ROOT / "analysis" / "figures"
DATA_DIR = REPO_ROOT / "data"
RAW_TRACES_DIR = DATA_DIR / "raw_traces"
MANIFEST_PATH = DATA_DIR / "preregistration_manifest.json"
SUMMARY_CSV_PATH = DATA_DIR / "summary_metrics.csv"
DETAILS_JSON_PATH = DATA_DIR / "evaluation_details.json"
RUN_JUDGE_SCRIPT = REPO_ROOT / "evaluation" / "run_judge.py"
GOLDEN_TESTS_DIR = REPO_ROOT / "evaluation" / "golden_tests"
FROZEN_ICD_PATH = REPO_ROOT / "runs" / "arch_C_hybrid_shm" / "shared_contracts" / "icd_types.py"
FROZEN_ICD_EXPECTED_SHA256 = "c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50"

ARM_DIRS: dict[str, Path] = {
    "A_flat": REPO_ROOT / "runs" / "arch_A_flat",
    "B_strict_tree": REPO_ROOT / "runs" / "arch_B_strict_tree",
    "C_hybrid_shm": REPO_ROOT / "runs" / "arch_C_hybrid_shm",
}

ALLOWED_JUDGE_TARGETS: dict[str, Path] = {
    "runs/arch_A_flat": REPO_ROOT / "runs" / "arch_A_flat",
    "runs/arch_A_flat/snapshots/first_pass": REPO_ROOT / "runs" / "arch_A_flat" / "snapshots" / "first_pass",
    "runs/arch_B_strict_tree": REPO_ROOT / "runs" / "arch_B_strict_tree",
    "runs/arch_B_strict_tree/snapshots/first_pass": REPO_ROOT / "runs" / "arch_B_strict_tree" / "snapshots" / "first_pass",
    "runs/arch_B_strict_tree/snapshots/repair_round_1": REPO_ROOT / "runs" / "arch_B_strict_tree" / "snapshots" / "repair_round_1",
    "runs/arch_B_strict_tree/snapshots/repair_round_2": REPO_ROOT / "runs" / "arch_B_strict_tree" / "snapshots" / "repair_round_2",
    "runs/arch_B_strict_tree/snapshots/repair_round_3": REPO_ROOT / "runs" / "arch_B_strict_tree" / "snapshots" / "repair_round_3",
    "runs/arch_C_hybrid_shm": REPO_ROOT / "runs" / "arch_C_hybrid_shm",
    "runs/arch_C_hybrid_shm/snapshots/first_pass": REPO_ROOT / "runs" / "arch_C_hybrid_shm" / "snapshots" / "first_pass",
    "runs/arch_C_hybrid_shm/snapshots/repair_round_1": REPO_ROOT / "runs" / "arch_C_hybrid_shm" / "snapshots" / "repair_round_1",
    "runs/arch_C_hybrid_shm/snapshots/repair_round_2": REPO_ROOT / "runs" / "arch_C_hybrid_shm" / "snapshots" / "repair_round_2",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class ArmWorkerHandle:
    """Thread-safe wrapper around one isolated ``ui/arm_worker.py`` OS process."""

    def __init__(self, arm_id: str, target_dir: Path, python_exe: Path) -> None:
        self.arm_id = arm_id
        self.target_dir = target_dir
        self.python_exe = python_exe
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [str(self.python_exe), str(WORKER_SCRIPT), "--target-dir", str(self.target_dir)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        return self._proc

    def send(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    stderr_tail = ""
                    if proc.stderr is not None:
                        try:
                            stderr_tail = proc.stderr.read()[-800:]
                        except Exception:
                            stderr_tail = ""
                    self._proc = None
                    return {
                        "ok": False,
                        "error": {
                            "exception_type": "WorkerTerminated",
                            "message": f"Worker for {self.arm_id} exited unexpectedly.",
                            "traceback": stderr_tail,
                        },
                    }
                return dict(json.loads(line))
            except Exception as exc:
                self._proc = None
                return {
                    "ok": False,
                    "error": {
                        "exception_type": type(exc).__name__,
                        "message": str(exc),
                        "traceback": "",
                    },
                }

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    assert self._proc.stdin is not None
                    self._proc.stdin.write('{"cmd":"quit"}\n')
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=2)
                except Exception:
                    self._proc.kill()
            self._proc = None


def _compute_differential(res_a: dict[str, Any], res_c: dict[str, Any]) -> dict[str, Any]:
    snap_a = res_a.get("snapshot") or {}
    snap_c = res_c.get("snapshot") or {}
    st_a = res_a.get("status") or {}
    st_c = res_c.get("status") or {}

    power_keys = [
        "net_grid_import_w",
        "wallbox_power_w",
        "heat_pump_power_w",
        "battery_power_w",
        "pv_generation_w",
        "base_house_load_w",
    ]
    deltas: dict[str, float] = {}
    max_delta = 0.0
    for k in power_keys:
        va = snap_a.get(k)
        vc = snap_c.get(k)
        if isinstance(va, (int, float)) and isinstance(vc, (int, float)):
            d = round(abs(float(va) - float(vc)), 6)
            deltas[k] = d
            if d > max_delta:
                max_delta = d

    mode_match = st_a.get("mode") == st_c.get("mode")
    phase_match = snap_a.get("wallbox_phases") == snap_c.get("wallbox_phases")
    relay_keys = ["wallbox_relay_closed", "heat_pump_relay_closed", "emergency_backup_relay_closed", "emergency_bus_powered"]
    relay_match = all(snap_a.get(k) == snap_c.get(k) for k in relay_keys)

    return {
        "max_abs_power_delta_w": round(max_delta, 6),
        "power_deltas_w": deltas,
        "mode_match": mode_match,
        "mode_a": st_a.get("mode"),
        "mode_c": st_c.get("mode"),
        "phase_match": phase_match,
        "phase_a": snap_a.get("wallbox_phases"),
        "phase_c": snap_c.get("wallbox_phases"),
        "relay_match": relay_match,
        "equivalent": bool(max_delta <= 1e-3 and mode_match and phase_match and relay_match),
    }


class ObservatoryController:
    """In-process backend controller (also directly unit-testable without sockets)."""

    def __init__(self, python_exe: Path | None = None) -> None:
        self.python_exe = python_exe if python_exe is not None else Path(sys.executable)
        self.workers: dict[str, ArmWorkerHandle] = {
            arm_id: ArmWorkerHandle(arm_id, path, self.python_exe)
            for arm_id, path in ARM_DIRS.items()
        }
        self._judge_lock = threading.Lock()
        # Boot default state in workers so first browser load is instantaneous
        self.workers["A_flat"].send({"cmd": "init", "seed": 42})
        self.workers["C_hybrid_shm"].send({"cmd": "init", "seed": 42})

    def get_overview(self) -> dict[str, Any]:
        # Live SHA-256 verification of pre-registration manifest
        manifest: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        prereg_checks: list[dict[str, Any]] = []
        for rel_key, expected in sorted(manifest["sha256_digests"].items()):
            if rel_key == "cross_layer_invariants.md":
                target = REPO_ROOT / "specs" / "cross_layer_invariants.md"
            elif rel_key.startswith("golden_tests/"):
                target = REPO_ROOT / "evaluation" / rel_key
            elif rel_key == "run_judge.py":
                target = RUN_JUDGE_SCRIPT
            else:
                target = REPO_ROOT / rel_key
            actual = sha256_file(target) if target.exists() else "MISSING"
            prereg_checks.append({
                "file": rel_key,
                "expected_sha256": expected,
                "actual_sha256": actual,
                "verified": actual == expected,
            })

        # Live SHA-256 verification of Arm C frozen ICD copies
        icd_copies: list[dict[str, Any]] = []
        arm_c_root = REPO_ROOT / "runs" / "arch_C_hybrid_shm"
        candidates = [arm_c_root / "shared_contracts" / "icd_types.py"]
        snaps = arm_c_root / "snapshots"
        if snaps.is_dir():
            for child in sorted(snaps.iterdir()):
                cand = child / "shared_contracts" / "icd_types.py"
                if cand.exists():
                    candidates.append(cand)
        for p in candidates:
            actual = sha256_file(p)
            icd_copies.append({
                "path": str(p.relative_to(REPO_ROOT)).replace("\\", "/"),
                "expected_sha256": FROZEN_ICD_EXPECTED_SHA256,
                "actual_sha256": actual,
                "verified": actual == FROZEN_ICD_EXPECTED_SHA256,
            })

        # Summary CSV
        summary_rows: list[dict[str, Any]] = []
        with SUMMARY_CSV_PATH.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                parsed: dict[str, Any] = {}
                for k, v in row.items():
                    if k == "architecture_arm":
                        parsed[k] = v
                    else:
                        try:
                            parsed[k] = int(v)
                        except ValueError:
                            parsed[k] = float(v)
                summary_rows.append(parsed)

        details: dict[str, Any] = json.loads(DETAILS_JSON_PATH.read_text(encoding="utf-8"))

        # All raw JSONL trace events
        raw_events: list[dict[str, Any]] = []
        for arm_id in ("A_flat", "B_strict_tree", "C_hybrid_shm"):
            p = RAW_TRACES_DIR / f"{arm_id}_events.jsonl"
            if p.exists():
                for line in p.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        raw_events.append(json.loads(line))

        icd_source = FROZEN_ICD_PATH.read_text(encoding="utf-8") if FROZEN_ICD_PATH.exists() else ""

        return {
            "preregistered_at_utc": manifest.get("preregistered_at_utc"),
            "prereg_checks": prereg_checks,
            "prereg_verified_count": sum(1 for c in prereg_checks if c["verified"]),
            "prereg_total_count": len(prereg_checks),
            "icd_checks": icd_copies,
            "icd_verified_count": sum(1 for c in icd_copies if c["verified"]),
            "icd_total_count": len(icd_copies),
            "icd_source": icd_source,
            "icd_line_count": len(icd_source.splitlines()),
            "summary_rows": summary_rows,
            "evaluation_details": details,
            "raw_trace_events": raw_events,
            "raw_trace_count": len(raw_events),
            "allowed_judge_targets": list(ALLOWED_JUDGE_TARGETS.keys()),
            "figures": [
                {"id": "fig1", "title": "Figure 1 (H1): Context Compression & Token Decomposition", "svg": "/figures/fig1_tokens_by_tree_depth.svg"},
                {"id": "fig2", "title": "Figure 2: First-Pass vs. Post-Repair Pareto Frontier", "svg": "/figures/fig2_pareto_yield_vs_tokens.svg"},
                {"id": "fig3", "title": "Figure 3 (H2 & H3): Layer Fractures & Trap Matrix", "svg": "/figures/fig3_layer_boundary_errors.svg"},
                {"id": "fig4", "title": "Figure 4: Critical-Path Latency & Repair Dynamics", "svg": "/figures/fig4_critical_path_and_repairs.svg"},
            ],
        }

    def sim_action(self, body: dict[str, Any]) -> dict[str, Any]:
        arm = str(body.get("arm", "C_hybrid_shm"))
        action = str(body.get("action", "init"))
        payload = dict(body.get("payload") or {})
        payload["cmd"] = action

        if arm == "A_vs_C":
            res_a = self.workers["A_flat"].send(payload)
            res_c = self.workers["C_hybrid_shm"].send(payload)
            diff = _compute_differential(res_a, res_c)
            # Present Arm C as primary trace/snapshot alongside Arm A & formal diff
            return {
                "arm": "A_vs_C",
                "action": action,
                "ok": bool(res_a.get("ok") and res_c.get("ok")),
                "primary": res_c,
                "arm_a": res_a,
                "arm_c": res_c,
                "diff": diff,
            }

        if arm not in self.workers:
            return {"ok": False, "error": {"exception_type": "ValueError", "message": f"Unknown arm: {arm}", "traceback": ""}}
        res = self.workers[arm].send(payload)
        return {"arm": arm, "action": action, "ok": bool(res.get("ok")), "primary": res}

    def run_judge(self, target_key: str) -> dict[str, Any]:
        target_path = ALLOWED_JUDGE_TARGETS.get(target_key)
        if target_path is None or not target_path.is_dir():
            return {"ok": False, "error": f"Disallowed or missing target_key: {target_key!r}"}
        with self._judge_lock:
            out_json = DATA_DIR / "_tmp_live_judge.json"
            cmd = [
                str(self.python_exe),
                str(RUN_JUDGE_SCRIPT),
                "--target-dir",
                str(target_path),
                "--tests-dir",
                str(GOLDEN_TESTS_DIR),
                "--python-exe",
                str(self.python_exe),
                "--out-json",
                str(out_json),
            ]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120)
            result: dict[str, Any] = {}
            if out_json.exists():
                result = json.loads(out_json.read_text(encoding="utf-8"))
                out_json.unlink(missing_ok=True)
            result["target_key"] = target_key
            result["ok"] = True
            result["runner_returncode"] = proc.returncode
            # Enrich with full 30-test status list using JUnit XML if needed?
            # run_judge.py saves failed_test_details; attach clean test names from golden_tests for full pass/fail table
            all_test_ids = self._discover_golden_test_ids()
            failed_map: dict[str, dict[str, Any]] = {}
            for fd in result.get("failed_test_details", []):
                cls = str(fd.get("classname", "")).split(".")[-1]
                key = f"{cls}::{fd.get('name', '')}"
                failed_map[key] = fd
            full_table: list[dict[str, Any]] = []
            for tid in all_test_ids:
                fd = failed_map.get(tid)
                if fd is not None:
                    full_table.append({"test_id": tid, "status": fd.get("status", "FAIL"), "message": fd.get("message", "")})
                else:
                    full_table.append({"test_id": tid, "status": "PASS", "message": ""})
            result["all_tests"] = full_table
            return result

    def _discover_golden_test_ids(self) -> list[str]:
        import re

        ids: list[str] = []
        pat = re.compile(r"^def (test_[a-zA-Z0-9_]+)\s*\(", flags=re.MULTILINE)
        for p in sorted(GOLDEN_TESTS_DIR.glob("test_*.py")):
            stem = p.stem
            text = p.read_text(encoding="utf-8")
            for m in pat.finditer(text):
                ids.append(f"{stem}::{m.group(1)}")
        return ids

    def close(self) -> None:
        for w in self.workers.values():
            w.close()


def make_handler(controller: ObservatoryController) -> type[BaseHTTPRequestHandler]:
    class ObservatoryHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep daemon logs quiet and clean
            return

        def _send_json(self, payload: dict[str, Any], code: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            mime, _ = mimetypes.guess_type(str(path))
            if path.suffix == ".svg":
                mime = "image/svg+xml"
            elif path.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif path.suffix == ".css":
                mime = "text/css; charset=utf-8"
            elif path.suffix == ".html":
                mime = "text/html; charset=utf-8"
            data = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html")
                return
            if path == "/api/overview":
                self._send_json(controller.get_overview())
                return
            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                candidate = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() in candidate.parents:
                    self._send_file(candidate)
                    return
                self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
                return
            if path.startswith("/figures/"):
                rel = path.removeprefix("/figures/")
                candidate = (FIGURES_DIR / rel).resolve()
                if FIGURES_DIR.resolve() in candidate.parents:
                    self._send_file(candidate)
                    return
                self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/sim/action":
                self._send_json(controller.sim_action(body))
                return
            if path == "/api/judge/run":
                target_key = str(body.get("target_key", "runs/arch_C_hybrid_shm"))
                self._send_json(controller.run_judge(target_key))
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    return ObservatoryHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="SEHG-Core Live HIL & Multi-Agent Telemetry Observatory")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    controller = ObservatoryController()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(controller))
    print(f"SEHG-Core PhD Observatory running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
