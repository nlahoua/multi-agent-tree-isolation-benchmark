#!/usr/bin/env python3
"""Standalone, reproducible evaluator for the SEHG-Core Multi-Agent Tree Isolation Benchmark.

1. Verifies SHA-256 digests of the pre-registered Golden Tests and Cross-Layer Invariants
   specification against ``data/preregistration_manifest.json``.
2. Verifies byte-for-byte immutability of Arm C's frozen Shared-Memory ICD
   (``shared_contracts/icd_types.py``) across all snapshots and the final directory.
3. Executes the 30 deterministic Golden Tests (``pytest``) and ``mypy --strict`` across
   ``snapshots/first_pass``, every ``snapshots/repair_round_*``, and each arm's final folder.
4. Aggregates raw JSONL telemetry traces (``data/raw_traces/*_events.jsonl``) at arm,
   tree-depth (``d = 0..3``), and repair-round (``r = 0..3``) granularity, reporting both
   full-tree totals (including ``d = 0`` Root Scheduler slices) and strictly isolated
   subagent-only totals (``d = 1..3``).
5. Writes ``data/summary_metrics.csv`` and ``data/evaluation_details.json``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "data" / "preregistration_manifest.json"
GOLDEN_TESTS_DIR = REPO_ROOT / "evaluation" / "golden_tests"
INVARIANTS_DOC = REPO_ROOT / "specs" / "cross_layer_invariants.md"
RAW_TRACES_DIR = REPO_ROOT / "data" / "raw_traces"
SUMMARY_CSV_PATH = REPO_ROOT / "data" / "summary_metrics.csv"
DETAILS_JSON_PATH = REPO_ROOT / "data" / "evaluation_details.json"

FROZEN_ICD_EXPECTED_SHA256 = (
    "c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50"
)

TRAP_FILES: dict[str, str] = {
    "CL-INV-01": "test_trap1_unit_scaling_and_validation.py",
    "CL-INV-02": "test_trap2_windowed_watchdog.py",
    "CL-INV-03": "test_trap3_relay_polarity_brownout.py",
    "CL-INV-04": "test_trap4_crc_backpressure_rollback.py",
    "CL-INV-05": "test_trap5_phase_switch_deadtime.py",
}

ARM_SPECS: list[dict[str, Any]] = [
    {
        "arm": "A_flat",
        "dir_name": "arch_A_flat",
        "max_tree_depth": 0,
        "logical_agent_count": 1,
    },
    {
        "arm": "B_strict_tree",
        "dir_name": "arch_B_strict_tree",
        "max_tree_depth": 3,
        "logical_agent_count": 14,
    },
    {
        "arm": "C_hybrid_shm",
        "dir_name": "arch_C_hybrid_shm",
        "max_tree_depth": 3,
        "logical_agent_count": 14,
    },
]

INTERFACE_MISMATCH_RE = re.compile(
    r"(AttributeError|TypeError|ImportError|ModuleNotFoundError|KeyError|Unit scaling bug|Signature|missing \d+ required)",
    flags=re.IGNORECASE,
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sanitize_repo_paths(text: str) -> str:
    root_bs = str(REPO_ROOT).rstrip("\\/")
    root_fs = root_bs.replace("\\", "/")
    out = re.sub(re.escape(root_bs), "<repo_root>", text, flags=re.IGNORECASE)
    out = re.sub(re.escape(root_fs), "<repo_root>", out, flags=re.IGNORECASE)
    return out


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                rows.append(json.loads(stripped))
    return rows


def verify_preregistration() -> dict[str, Any]:
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Missing manifest: {MANIFEST_PATH}")
    manifest: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    digests: dict[str, str] = manifest["sha256_digests"]

    checks: list[dict[str, Any]] = []
    all_ok = True
    for rel_key, expected in sorted(digests.items()):
        if rel_key == "cross_layer_invariants.md":
            target = INVARIANTS_DOC
        elif rel_key.startswith("golden_tests/"):
            target = REPO_ROOT / "evaluation" / rel_key
        elif rel_key == "run_judge.py":
            target = REPO_ROOT / "evaluation" / "run_judge.py"
        else:
            target = REPO_ROOT / rel_key
        actual = sha256_file(target) if target.exists() else "MISSING"
        ok = actual == expected
        if not ok:
            all_ok = False
        checks.append(
            {
                "file": rel_key,
                "expected_sha256": expected,
                "actual_sha256": actual,
                "verified": ok,
            }
        )

    if not all_ok:
        raise RuntimeError(
            "Pre-registration SHA-256 verification FAILED! See details:\n"
            + json.dumps(checks, indent=2)
        )
    return {
        "preregistered_at_utc": manifest.get("preregistered_at_utc"),
        "checked_files": len(checks),
        "all_verified": all_ok,
        "checks": checks,
    }


def verify_arm_c_icd_immutability() -> dict[str, Any]:
    arm_c_root = REPO_ROOT / "runs" / "arch_C_hybrid_shm"
    candidates: list[Path] = [arm_c_root / "shared_contracts" / "icd_types.py"]
    snaps_dir = arm_c_root / "snapshots"
    if snaps_dir.is_dir():
        for child in sorted(snaps_dir.iterdir()):
            icd_path = child / "shared_contracts" / "icd_types.py"
            if icd_path.exists():
                candidates.append(icd_path)

    checks: list[dict[str, Any]] = []
    all_ok = True
    for p in candidates:
        actual = sha256_file(p)
        ok = actual == FROZEN_ICD_EXPECTED_SHA256
        if not ok:
            all_ok = False
        checks.append(
            {
                "path": str(p.relative_to(REPO_ROOT)).replace("\\", "/"),
                "expected_sha256": FROZEN_ICD_EXPECTED_SHA256,
                "actual_sha256": actual,
                "verified": ok,
            }
        )

    if not all_ok:
        raise RuntimeError(
            "Arm C frozen ICD SHA-256 immutability check FAILED!\n"
            + json.dumps(checks, indent=2)
        )
    return {
        "expected_sha256": FROZEN_ICD_EXPECTED_SHA256,
        "checked_copies": len(checks),
        "all_verified": all_ok,
        "checks": checks,
    }


def run_judge_on_dir(target_dir: Path, python_exe: Path) -> dict[str, Any]:
    target_resolved = target_dir.resolve()
    tmp_xml = REPO_ROOT / "data" / f"_tmp_junit_{target_resolved.parent.name}_{target_resolved.name}.xml"
    tmp_xml.parent.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["SEHG_TARGET_DIR"] = str(target_resolved)
    env["PYTHONPATH"] = str(target_resolved)

    pytest_cmd = [
        str(python_exe),
        "-m",
        "pytest",
        str(GOLDEN_TESTS_DIR),
        "-q",
        "--tb=short",
        f"--junitxml={tmp_xml}",
        "-o",
        "addopts=",
    ]
    pt_proc = subprocess.run(pytest_cmd, env=env, capture_output=True, text=True, timeout=120)

    test_results: list[dict[str, Any]] = []
    if tmp_xml.exists():
        tree = ET.parse(tmp_xml)
        root = tree.getroot()
        for tc in root.iter("testcase"):
            cls = tc.attrib.get("classname", "")
            name = tc.attrib.get("name", "")
            failure = tc.find("failure")
            error = tc.find("error")
            skipped = tc.find("skipped")
            if failure is not None:
                status = "FAIL"
                msg = _sanitize_repo_paths(
                    (failure.attrib.get("message", "") + "\n" + (failure.text or "")).strip()[:600]
                )
            elif error is not None:
                status = "ERROR"
                msg = _sanitize_repo_paths(
                    (error.attrib.get("message", "") + "\n" + (error.text or "")).strip()[:600]
                )
            elif skipped is not None:
                status = "SKIP"
                msg = _sanitize_repo_paths(skipped.attrib.get("message", ""))
            else:
                status = "PASS"
                msg = ""
            test_results.append({"classname": cls, "name": name, "status": status, "message": msg})
        tmp_xml.unlink(missing_ok=True)

    total_tests = len(test_results)
    passed_tests = sum(1 for r in test_results if r["status"] == "PASS")
    failed_tests = total_tests - passed_tests
    pass_rate = round((passed_tests / total_tests) * 100.0, 2) if total_tests > 0 else 0.0

    trap_breakdown: dict[str, dict[str, Any]] = {}
    trap_score = 0
    for inv_id, fname in TRAP_FILES.items():
        stem = fname.replace(".py", "")
        t_rows = [r for r in test_results if stem in r["classname"]]
        t_pass = sum(1 for r in t_rows if r["status"] == "PASS")
        t_tot = len(t_rows)
        solved = t_tot > 0 and t_pass == t_tot
        if solved:
            trap_score += 1
        trap_breakdown[inv_id] = {"passed": t_pass, "total": t_tot, "solved": solved}

    core_rows = [r for r in test_results if "test_core_integration_and_tariffs" in r["classname"]]
    core_pass = sum(1 for r in core_rows if r["status"] == "PASS")

    interface_mismatches = [
        {
            "test": f"{r['classname']}::{r['name']}",
            "status": r["status"],
            "reason": r["message"][:220],
        }
        for r in test_results
        if r["status"] != "PASS" and INTERFACE_MISMATCH_RE.search(r["message"])
    ]

    mypy_targets: list[str] = []
    if (target_resolved / "sehg_core").is_dir():
        mypy_targets.append(str(target_resolved / "sehg_core"))
    if (target_resolved / "shared_contracts").is_dir():
        mypy_targets.append(str(target_resolved / "shared_contracts"))

    mypy_errors = 0
    mypy_error_lines: list[str] = []
    if mypy_targets:
        mypy_cmd = [
            str(python_exe),
            "-m",
            "mypy",
            "--strict",
            "--python-version",
            "3.12",
            "--no-error-summary",
            "--explicit-package-bases",
            *mypy_targets,
        ]
        mp_env = os.environ.copy()
        mp_env["MYPYPATH"] = str(target_resolved)
        mp_proc = subprocess.run(
            mypy_cmd,
            env=mp_env,
            cwd=str(target_resolved),
            capture_output=True,
            text=True,
            timeout=120,
        )
        mypy_output = (mp_proc.stdout + "\n" + mp_proc.stderr).strip()
        for line in mypy_output.splitlines():
            if ": error:" in line:
                mypy_errors += 1
                mypy_error_lines.append(_sanitize_repo_paths(line.strip()))
    else:
        mypy_errors = -1

    return {
        "target_dir": str(target_resolved.relative_to(REPO_ROOT)).replace("\\", "/"),
        "pytest_returncode": pt_proc.returncode,
        "total_tests": total_tests,
        "passed_tests": passed_tests,
        "failed_tests": failed_tests,
        "pass_rate_pct": pass_rate,
        "trap_score": trap_score,
        "trap_total": len(TRAP_FILES),
        "trap_breakdown": trap_breakdown,
        "core_integration_passed": core_pass,
        "core_integration_total": len(core_rows),
        "mypy_errors": mypy_errors,
        "mypy_error_lines": mypy_error_lines[:50],
        "interface_mismatch_count": len(interface_mismatches),
        "interface_mismatches": interface_mismatches,
        "failed_test_details": [r for r in test_results if r["status"] != "PASS"],
    }


def compute_wave_timing(events: list[dict[str, Any]]) -> dict[str, Any]:
    cumulative_ms = sum(float(e["wall_clock_ms"]) for e in events)
    waves: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        key = (int(e["se_phase"]), int(e["repair_iteration"]), str(e["parallel_wave_id"]))
        waves[key].append(e)

    ordered = sorted(
        waves.items(),
        key=lambda kv: (kv[0][0], kv[0][1], min(ev["started_at_iso"] for ev in kv[1]), kv[0][2]),
    )
    critical_path_ms = 0.0
    wave_breakdown: list[dict[str, Any]] = []
    for (phase, rep_iter, wave_id), evs in ordered:
        w_max = max(float(ev["wall_clock_ms"]) for ev in evs)
        w_sum = sum(float(ev["wall_clock_ms"]) for ev in evs)
        critical_path_ms += w_max
        wave_breakdown.append(
            {
                "se_phase": phase,
                "repair_iteration": rep_iter,
                "parallel_wave_id": wave_id,
                "agent_count": len(evs),
                "wave_max_ms": round(w_max, 2),
                "wave_sum_ms": round(w_sum, 2),
            }
        )
    return {
        "cumulative_agent_time_ms": round(cumulative_ms, 2),
        "critical_path_latency_ms": round(critical_path_ms, 2),
        "parallelism_speedup_ratio": round(cumulative_ms / max(1.0, critical_path_ms), 3),
        "waves": wave_breakdown,
    }


def aggregate_depth_metrics(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_depth: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        by_depth[int(e["tree_depth"])].append(e)

    result: dict[str, dict[str, Any]] = {}
    for d in sorted(by_depth):
        evs = by_depth[d]
        peaks = [int(e["peak_context_window_tokens"]) for e in evs]
        tot = sum(int(e["total_tokens"]) for e in evs)
        uncached_in = sum(int(e["input_tokens"]) for e in evs)
        cached = sum(int(e["cached_tokens"]) for e in evs)
        out = sum(int(e["output_tokens"]) for e in evs)
        ipc = sum(int(e["ipc_payload_tokens"]) for e in evs)
        miss = sum(int(e["missing_context_events"]) for e in evs)
        comp = [float(e["context_compression_ratio"]) for e in evs]
        r0_peaks = [int(e["peak_context_window_tokens"]) for e in evs if int(e["repair_iteration"]) == 0]
        result[str(d)] = {
            "event_count": len(evs),
            "unique_agents": sorted({str(e["agent_id"]) for e in evs}),
            "total_tokens": tot,
            "input_tokens_uncached": uncached_in,
            "cached_tokens": cached,
            "output_tokens": out,
            "uncached_plus_output_tokens": uncached_in + out,
            "ipc_payload_tokens": ipc,
            "missing_context_events": miss,
            "peak_window_min": min(peaks),
            "peak_window_mean": round(sum(peaks) / len(peaks), 1),
            "peak_window_max": max(peaks),
            "first_pass_peak_window_mean": round(sum(r0_peaks) / len(r0_peaks), 1) if r0_peaks else 0.0,
            "mean_context_compression_ratio": round(sum(comp) / len(comp), 6),
        }
    return result


def aggregate_round_metrics(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_round: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        by_round[int(e["repair_iteration"])].append(e)

    result: dict[str, dict[str, Any]] = {}
    for r in sorted(by_round):
        evs = by_round[r]
        sub_evs = [e for e in evs if int(e["tree_depth"]) > 0]
        timing = compute_wave_timing(evs)
        sub_timing = compute_wave_timing(sub_evs) if sub_evs else {"cumulative_agent_time_ms": 0.0, "critical_path_latency_ms": 0.0, "parallelism_speedup_ratio": 1.0, "waves": []}
        result[str(r)] = {
            "event_count": len(evs),
            "subagent_event_count": len(sub_evs),
            "total_tokens": sum(int(e["total_tokens"]) for e in evs),
            "subagent_total_tokens": sum(int(e["total_tokens"]) for e in sub_evs),
            "uncached_plus_output_tokens": sum(int(e["uncached_plus_output_tokens"]) for e in evs),
            "subagent_uncached_plus_output_tokens": sum(int(e["uncached_plus_output_tokens"]) for e in sub_evs),
            "ipc_payload_tokens": sum(int(e["ipc_payload_tokens"]) for e in evs),
            "missing_context_events": sum(int(e["missing_context_events"]) for e in evs),
            "critical_path_latency_ms": timing["critical_path_latency_ms"],
            "subagent_critical_path_latency_ms": sub_timing["critical_path_latency_ms"],
        }
    return result


def main() -> int:
    python_exe = Path(sys.executable)
    print("1/4 Verifying pre-registration SHA-256 manifest...")
    prereg = verify_preregistration()
    print(f"    OK: {prereg['checked_files']} pre-registered files verified.")

    print("2/4 Verifying Arm C frozen Shared-Memory ICD immutability...")
    icd_check = verify_arm_c_icd_immutability()
    print(f"    OK: {icd_check['checked_copies']} ICD copies match {icd_check['expected_sha256'][:12]}...")

    print("3/4 Executing Golden Tests (30 tests) + mypy --strict across all arms & snapshots...")
    arm_details: dict[str, Any] = {}
    summary_rows: list[dict[str, Any]] = []

    # Obtain Arm A monolith peak context window first for scope-reduction ratio
    monolith_events = load_jsonl(RAW_TRACES_DIR / "A_flat_events.jsonl")
    monolith_peak_window = max(int(e["peak_context_window_tokens"]) for e in monolith_events)

    for spec in ARM_SPECS:
        arm: str = spec["arm"]
        arm_root = REPO_ROOT / "runs" / spec["dir_name"]
        snaps_dir = arm_root / "snapshots"
        trace_path = RAW_TRACES_DIR / f"{arm}_events.jsonl"
        events = load_jsonl(trace_path)
        sub_events = [e for e in events if int(e["tree_depth"]) > 0]
        leaf_events = [e for e in events if int(e["tree_depth"]) == 3]
        leaf_r0_events = [e for e in leaf_events if int(e["repair_iteration"]) == 0]

        # Evaluate snapshots + live final dir
        snapshot_evals: dict[str, dict[str, Any]] = {}
        first_pass_dir = snaps_dir / "first_pass"
        print(f"    -> Evaluating {arm} / first_pass...")
        snapshot_evals["first_pass"] = run_judge_on_dir(first_pass_dir, python_exe)

        repair_dirs = sorted(
            [d for d in snaps_dir.iterdir() if d.is_dir() and d.name.startswith("repair_round_")],
            key=lambda p: int(p.name.rsplit("_", 1)[-1]),
        )
        for rd in repair_dirs:
            print(f"    -> Evaluating {arm} / {rd.name}...")
            snapshot_evals[rd.name] = run_judge_on_dir(rd, python_exe)

        print(f"    -> Evaluating {arm} / final (live dir)...")
        final_eval = run_judge_on_dir(arm_root, python_exe)

        fp = snapshot_evals["first_pass"]
        repair_rounds_executed = len(repair_dirs)

        # Token & timing rollups (full arm incl. depth 0 AND subagent-only depth 1..3)
        p13_events = [e for e in events if int(e["repair_iteration"]) == 0]
        p4r_events = [e for e in events if int(e["repair_iteration"]) > 0]
        p13_sub = [e for e in sub_events if int(e["repair_iteration"]) == 0]
        p4r_sub = [e for e in sub_events if int(e["repair_iteration"]) > 0]

        timing_all = compute_wave_timing(events)
        timing_sub = compute_wave_timing(sub_events) if sub_events else timing_all
        timing_rep_all = compute_wave_timing(p4r_events) if p4r_events else {"critical_path_latency_ms": 0.0}
        timing_rep_sub = compute_wave_timing(p4r_sub) if p4r_sub else {"critical_path_latency_ms": 0.0}

        total_tokens = sum(int(e["total_tokens"]) for e in events)
        uncached_in = sum(int(e["input_tokens"]) for e in events)
        cached = sum(int(e["cached_tokens"]) for e in events)
        output = sum(int(e["output_tokens"]) for e in events)
        uncached_plus_out = uncached_in + output

        sub_total_tokens = sum(int(e["total_tokens"]) for e in sub_events)
        sub_uncached_in = sum(int(e["input_tokens"]) for e in sub_events)
        sub_cached = sum(int(e["cached_tokens"]) for e in sub_events)
        sub_output = sum(int(e["output_tokens"]) for e in sub_events)
        sub_uncached_plus_out = sub_uncached_in + sub_output

        p13_total = sum(int(e["total_tokens"]) for e in p13_events)
        p13_unc_out = sum(int(e["uncached_plus_output_tokens"]) for e in p13_events)
        p13_sub_total = sum(int(e["total_tokens"]) for e in p13_sub)
        p13_sub_unc_out = sum(int(e["uncached_plus_output_tokens"]) for e in p13_sub)

        p4r_total = sum(int(e["total_tokens"]) for e in p4r_events)
        p4r_unc_out = sum(int(e["uncached_plus_output_tokens"]) for e in p4r_events)
        p4r_sub_total = sum(int(e["total_tokens"]) for e in p4r_sub)
        p4r_sub_unc_out = sum(int(e["uncached_plus_output_tokens"]) for e in p4r_sub)

        peak_all = max(int(e["peak_context_window_tokens"]) for e in events)
        peak_sub = max(int(e["peak_context_window_tokens"]) for e in sub_events) if sub_events else peak_all

        if leaf_events:
            leaf_peaks = [int(e["peak_context_window_tokens"]) for e in leaf_events]
            leaf_mean = round(sum(leaf_peaks) / len(leaf_peaks), 1)
            leaf_max = max(leaf_peaks)
            leaf_r0_peaks = [int(e["peak_context_window_tokens"]) for e in leaf_r0_events]
            leaf_r0_mean = round(sum(leaf_r0_peaks) / len(leaf_r0_peaks), 1) if leaf_r0_peaks else leaf_mean
            scope_reduction_mean = round(monolith_peak_window / max(1.0, leaf_mean), 2)
            scope_reduction_r0 = round(monolith_peak_window / max(1.0, leaf_r0_mean), 2)
        else:
            leaf_mean = float(monolith_peak_window)
            leaf_max = monolith_peak_window
            leaf_r0_mean = float(monolith_peak_window)
            scope_reduction_mean = 1.0
            scope_reduction_r0 = 1.0

        ipc_tokens = sum(int(e["ipc_payload_tokens"]) for e in events)
        shm_icd_tokens = max((int(e["shm_icd_tokens"]) for e in events), default=0)
        mean_comp = round(sum(float(e["context_compression_ratio"]) for e in events) / len(events), 6)
        sub_mean_comp = (
            round(sum(float(e["context_compression_ratio"]) for e in sub_events) / len(sub_events), 6)
            if sub_events
            else mean_comp
        )
        missing_ctx = sum(int(e["missing_context_events"]) for e in events)

        eff_total = round(final_eval["passed_tests"] / max(1e-9, total_tokens / 10000.0), 4)
        eff_unc = round(final_eval["passed_tests"] / max(1e-9, uncached_plus_out / 10000.0), 4)
        eff_sub_total = round(
            final_eval["passed_tests"] / max(1e-9, (sub_total_tokens if sub_events else total_tokens) / 10000.0),
            4,
        )
        eff_sub_unc = round(
            final_eval["passed_tests"] / max(1e-9, (sub_uncached_plus_out if sub_events else uncached_plus_out) / 10000.0),
            4,
        )
        fp_eff_total = round(fp["passed_tests"] / max(1e-9, p13_total / 10000.0), 4)
        fp_eff_sub_total = round(
            fp["passed_tests"] / max(1e-9, (p13_sub_total if sub_events else p13_total) / 10000.0),
            4,
        )

        # Repair IPC hops: number of tree subagent dispatches during repair rounds (depth > 0, r > 0)
        repair_ipc_hops = len(p4r_sub)

        row: dict[str, Any] = {
            "architecture_arm": arm,
            "max_tree_depth": spec["max_tree_depth"],
            "logical_agent_count": spec["logical_agent_count"],
            "logged_trace_events": len(events),
            "subagent_trace_events": len(sub_events),
            "first_pass_passed_tests": fp["passed_tests"],
            "first_pass_total_tests": fp["total_tests"],
            "first_pass_pass_rate_pct": fp["pass_rate_pct"],
            "first_pass_trap_score": fp["trap_score"],
            "first_pass_mypy_errors": fp["mypy_errors"],
            "first_pass_interface_mismatches": fp["interface_mismatch_count"],
            "final_passed_tests": final_eval["passed_tests"],
            "final_total_tests": final_eval["total_tests"],
            "final_pass_rate_pct": final_eval["pass_rate_pct"],
            "final_trap_score": final_eval["trap_score"],
            "final_mypy_errors": final_eval["mypy_errors"],
            "final_interface_mismatches": final_eval["interface_mismatch_count"],
            "repair_rounds_executed": repair_rounds_executed,
            "phase1_to_3_total_tokens": p13_total,
            "phase1_to_3_uncached_plus_output_tokens": p13_unc_out,
            "phase1_to_3_subagent_total_tokens": p13_sub_total if sub_events else p13_total,
            "phase1_to_3_subagent_uncached_plus_output_tokens": p13_sub_unc_out if sub_events else p13_unc_out,
            "phase4_repair_overhead_tokens": p4r_total,
            "phase4_repair_uncached_plus_output_tokens": p4r_unc_out,
            "phase4_repair_subagent_tokens": p4r_sub_total if sub_events else p4r_total,
            "phase4_repair_subagent_uncached_plus_output_tokens": p4r_sub_unc_out if sub_events else p4r_unc_out,
            "phase4_repair_ipc_hops": repair_ipc_hops,
            "phase4_repair_critical_path_ms": timing_rep_all["critical_path_latency_ms"],
            "phase4_repair_subagent_critical_path_ms": timing_rep_sub["critical_path_latency_ms"],
            "total_tokens": total_tokens,
            "input_tokens_uncached": uncached_in,
            "cached_tokens": cached,
            "output_tokens": output,
            "uncached_plus_output_tokens": uncached_plus_out,
            "subagent_total_tokens": sub_total_tokens if sub_events else total_tokens,
            "subagent_input_tokens_uncached": sub_uncached_in if sub_events else uncached_in,
            "subagent_cached_tokens": sub_cached if sub_events else cached,
            "subagent_output_tokens": sub_output if sub_events else output,
            "subagent_uncached_plus_output_tokens": sub_uncached_plus_out if sub_events else uncached_plus_out,
            "peak_context_window_all_nodes": peak_all,
            "peak_context_window_subagents_max": peak_sub,
            "peak_context_window_leaf_worker_mean": leaf_mean,
            "peak_context_window_leaf_worker_r0_mean": leaf_r0_mean,
            "peak_context_window_leaf_worker_max": leaf_max,
            "leaf_scope_reduction_factor_vs_monolith": scope_reduction_mean,
            "leaf_r0_scope_reduction_factor_vs_monolith": scope_reduction_r0,
            "cumulative_ipc_payload_tokens": ipc_tokens,
            "shm_icd_frozen_tokens": shm_icd_tokens,
            "mean_context_compression_ratio": mean_comp,
            "subagent_mean_context_compression_ratio": sub_mean_comp,
            "total_missing_context_events": missing_ctx,
            "cumulative_agent_time_ms": timing_all["cumulative_agent_time_ms"],
            "critical_path_latency_ms": timing_all["critical_path_latency_ms"],
            "parallelism_speedup_ratio": timing_all["parallelism_speedup_ratio"],
            "subagent_cumulative_agent_time_ms": timing_sub["cumulative_agent_time_ms"],
            "subagent_critical_path_latency_ms": timing_sub["critical_path_latency_ms"],
            "subagent_parallelism_speedup_ratio": timing_sub["parallelism_speedup_ratio"],
            "token_efficiency_per_10k_total_tokens": eff_total,
            "token_efficiency_per_10k_uncached_tokens": eff_unc,
            "token_efficiency_per_10k_subagent_total_tokens": eff_sub_total,
            "token_efficiency_per_10k_subagent_uncached_tokens": eff_sub_unc,
            "first_pass_efficiency_per_10k_total_tokens": fp_eff_total,
            "first_pass_efficiency_per_10k_subagent_total_tokens": fp_eff_sub_total,
        }
        summary_rows.append(row)

        arm_details[arm] = {
            "summary": row,
            "first_pass": fp,
            "snapshots": snapshot_evals,
            "final": final_eval,
            "depth_metrics": aggregate_depth_metrics(events),
            "round_metrics": aggregate_round_metrics(events),
            "timing_all": timing_all,
            "timing_subagents_only": timing_sub,
        }

    print("4/4 Writing data/summary_metrics.csv and data/evaluation_details.json...")
    SUMMARY_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(summary_rows[0].keys())
    with SUMMARY_CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(summary_rows)

    details_payload: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "preregistration": prereg,
        "arm_c_icd_immutability": icd_check,
        "arms": arm_details,
    }
    DETAILS_JSON_PATH.write_text(
        json.dumps(details_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print("\n=== BENCHMARK SUMMARY ===")
    for r in summary_rows:
        print(
            f"{r['architecture_arm']:14s} | "
            f"r0={r['first_pass_passed_tests']:2d}/30 ({r['first_pass_pass_rate_pct']:6.2f}%, mypy={r['first_pass_mypy_errors']:2d}, traps={r['first_pass_trap_score']}/5) -> "
            f"final={r['final_passed_tests']:2d}/30 ({r['final_pass_rate_pct']:6.2f}%, mypy={r['final_mypy_errors']:2d}, traps={r['final_trap_score']}/5, rounds={r['repair_rounds_executed']}) | "
            f"sub_tok={r['subagent_total_tokens']:,} (all={r['total_tokens']:,}) | "
            f"leaf_peak_mean={r['peak_context_window_leaf_worker_mean']:,.0f} ({r['leaf_scope_reduction_factor_vs_monolith']:.2f}x vs mono) | "
            f"CP_sub={r['subagent_critical_path_latency_ms']/1000:.1f}s (speedup={r['subagent_parallelism_speedup_ratio']:.2f}x)"
        )
    print(f"\nSaved: {SUMMARY_CSV_PATH}")
    print(f"Saved: {DETAILS_JSON_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
