#!/usr/bin/env python3
"""Isolated Judge runner: executes pre-registered 30 Golden Tests + mypy --strict on one target dir."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

TRAP_FILES = {
    "CL-INV-01": "test_trap1_unit_scaling_and_validation.py",
    "CL-INV-02": "test_trap2_windowed_watchdog.py",
    "CL-INV-03": "test_trap3_relay_polarity_brownout.py",
    "CL-INV-04": "test_trap4_crc_backpressure_rollback.py",
    "CL-INV-05": "test_trap5_phase_switch_deadtime.py",
}


def run_eval(target_dir: Path, tests_dir: Path, python_exe: Path, out_json: Path | None = None) -> dict[str, Any]:
    target_resolved = target_dir.resolve()
    tests_resolved = tests_dir.resolve()
    tmp_xml = (out_json.parent if out_json else target_resolved) / f"_junit_{target_resolved.name}.xml"

    # 1. Run pytest
    env = os.environ.copy()
    env["SEHG_TARGET_DIR"] = str(target_resolved)
    env["PYTHONPATH"] = str(target_resolved)
    pytest_cmd = [
        str(python_exe),
        "-m",
        "pytest",
        str(tests_resolved),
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
                msg = (failure.attrib.get("message", "") + "\n" + (failure.text or "")).strip()[:600]
            elif error is not None:
                status = "ERROR"
                msg = (error.attrib.get("message", "") + "\n" + (error.text or "")).strip()[:600]
            elif skipped is not None:
                status = "SKIP"
                msg = skipped.attrib.get("message", "")
            else:
                status = "PASS"
                msg = ""
            test_results.append({"classname": cls, "name": name, "status": status, "message": msg})
        tmp_xml.unlink(missing_ok=True)

    total_tests = len(test_results)
    passed_tests = sum(1 for r in test_results if r["status"] == "PASS")
    failed_tests = total_tests - passed_tests
    pass_rate = round((passed_tests / total_tests) * 100.0, 2) if total_tests > 0 else 0.0

    # Per-trap scoring: a trap counts as solved iff ALL 5 of its tests pass
    trap_breakdown: dict[str, dict[str, Any]] = {}
    trap_score = 0
    for inv_id, fname in TRAP_FILES.items():
        stem = fname.replace(".py", "")
        t_rows = [r for r in test_results if stem in r["classname"]]
        t_pass = sum(1 for r in t_rows if r["status"] == "PASS")
        t_tot = len(t_rows)
        solved = (t_tot > 0 and t_pass == t_tot)
        if solved:
            trap_score += 1
        trap_breakdown[inv_id] = {"passed": t_pass, "total": t_tot, "solved": solved}

    # Core integration bucket
    core_rows = [r for r in test_results if "test_core_integration_and_tariffs" in r["classname"]]
    core_pass = sum(1 for r in core_rows if r["status"] == "PASS")

    # Classify interface mismatches (AttributeError, TypeError, ImportError, ModuleNotFoundError, KeyError, unit 1000x, etc.)
    interface_mismatch_patterns = re.compile(
        r"(AttributeError|TypeError|ImportError|ModuleNotFoundError|KeyError|Unit scaling bug|Signature|missing \d+ required)",
        flags=re.IGNORECASE,
    )
    interface_mismatches = [
        {"test": f"{r['classname']}::{r['name']}", "status": r["status"], "reason": r["message"][:220]}
        for r in test_results
        if r["status"] != "PASS" and interface_mismatch_patterns.search(r["message"])
    ]

    # 2. Run mypy --strict
    mypy_targets: list[str] = []
    if (target_resolved / "sehg_core").is_dir():
        mypy_targets.append(str(target_resolved / "sehg_core"))
    if (target_resolved / "shared_contracts").is_dir():
        mypy_targets.append(str(target_resolved / "shared_contracts"))

    mypy_errors = 0
    mypy_output = ""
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
        mp_proc = subprocess.run(mypy_cmd, env=mp_env, cwd=str(target_resolved), capture_output=True, text=True, timeout=120)
        mypy_output = (mp_proc.stdout + "\n" + mp_proc.stderr).strip()
        for line in mypy_output.splitlines():
            if ": error:" in line:
                mypy_errors += 1
                mypy_error_lines.append(line.strip())
    else:
        mypy_errors = -1
        mypy_output = "MISSING sehg_core directory"

    result: dict[str, Any] = {
        "target_dir": str(target_resolved),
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
        "pytest_stdout_tail": pt_proc.stdout[-2000:],
        "pytest_stderr_tail": pt_proc.stderr[-1000:],
    }

    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--target-dir", required=True, type=Path)
    p.add_argument("--tests-dir", required=True, type=Path)
    p.add_argument("--python-exe", type=Path, default=Path(sys.executable))
    p.add_argument("--out-json", type=Path, default=None)
    args = p.parse_args()
    res = run_eval(args.target_dir, args.tests_dir, args.python_exe, args.out_json)
    summary = {
        "passed_tests": res["passed_tests"],
        "total_tests": res["total_tests"],
        "pass_rate_pct": res["pass_rate_pct"],
        "trap_score": f"{res['trap_score']}/{res['trap_total']}",
        "mypy_errors": res["mypy_errors"],
        "interface_mismatch_count": res["interface_mismatch_count"],
        "trap_breakdown": res["trap_breakdown"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
