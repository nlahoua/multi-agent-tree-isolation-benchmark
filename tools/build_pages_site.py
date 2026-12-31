#!/usr/bin/env python3
"""Build a self-contained static GitHub Pages bundle from real Python execution.

Executes ``ObservatoryController`` directly against the unmodified generated
``runs/arch_*`` packages, captures all 11 allowlisted ``pytest`` + ``mypy --strict``
results, Arm B's real cross-layer ``TypeError`` fracture, all 5 ``CL-INV-01..05``
proofs, and writes a zero-CDN static site under ``--out-dir`` (default: ``dist_pages``).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ui.live_dashboard import ALLOWED_JUDGE_TARGETS, FIGURES_DIR, STATIC_DIR, ObservatoryController  # noqa: E402


def _sanitize_obj(obj: Any) -> Any:
    root_bs = str(REPO_ROOT).rstrip("\\/")
    root_bs2 = root_bs.replace("\\", "\\\\")
    root_fs = root_bs.replace("\\", "/")

    def clean_str(s: str) -> str:
        out = re.sub(re.escape(root_bs2), "<repo_root>", s, flags=re.IGNORECASE)
        out = re.sub(re.escape(root_bs), "<repo_root>", out, flags=re.IGNORECASE)
        out = re.sub(re.escape(root_fs), "<repo_root>", out, flags=re.IGNORECASE)
        return out

    if isinstance(obj, str):
        return clean_str(obj)
    if isinstance(obj, list):
        return [_sanitize_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v) for k, v in obj.items()}
    return obj


def build_site(out_dir: Path) -> None:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "static").mkdir(parents=True, exist_ok=True)
    (out_dir / "figures").mkdir(parents=True, exist_ok=True)

    # Copy static frontend assets (without any stale static_bundle.json)
    shutil.copy2(STATIC_DIR / "index.html", out_dir / "index.html")
    for name in ("styles.css", "viz3d.js", "pages_runtime.js", "app.js"):
        shutil.copy2(STATIC_DIR / name, out_dir / "static" / name)
    for svg in sorted(FIGURES_DIR.glob("*.svg")):
        shutil.copy2(svg, out_dir / "figures" / svg.name)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    ctrl = ObservatoryController()
    try:
        overview = ctrl.get_overview()
        for fig in overview.get("figures", []):
            svg_url = str(fig.get("svg", ""))
            if svg_url.startswith("/"):
                fig["svg"] = "." + svg_url

        print(f"Capturing {len(ALLOWED_JUDGE_TARGETS)} live pytest + mypy --strict targets...")
        judge_results: dict[str, Any] = {}
        for key in ALLOWED_JUDGE_TARGETS:
            print(f"  -> {key}")
            judge_results[key] = ctrl.run_judge(key)

        print("Capturing precomputed boot trajectories & Arm B fracture...")
        boot: dict[str, Any] = {}
        for arm_id in ("C_hybrid_shm", "A_flat", "B_strict_tree", "A_vs_C"):
            ctrl.sim_action({"arm": arm_id, "action": "init", "payload": {"seed": 42}})
            boot[arm_id] = ctrl.sim_action(
                {"arm": arm_id, "action": "step", "payload": {"dt_ms": 35, "count": 8, "send_heartbeat": True}}
            )

        print("Capturing CL-INV-01..05 proof scenarios...")
        scenarios: dict[str, dict[str, Any]] = {}
        for arm_id in ("C_hybrid_shm", "A_flat", "A_vs_C"):
            scenarios[arm_id] = {}
            for inv in ("CL-INV-01", "CL-INV-02", "CL-INV-03", "CL-INV-04", "CL-INV-05"):
                scenarios[arm_id][inv] = ctrl.sim_action(
                    {"arm": arm_id, "action": "run_scenario", "payload": {"scenario_id": inv}}
                )

        print("Capturing protocol burst probes...")
        bursts: dict[str, Any] = {}
        for kind in ("rate_limit", "duplicate_id"):
            ctrl.sim_action({"arm": "C_hybrid_shm", "action": "init", "payload": {"seed": 42}})
            ctrl.sim_action({"arm": "C_hybrid_shm", "action": "step", "payload": {"dt_ms": 35, "count": 1, "send_heartbeat": True}})
            bursts[kind] = ctrl.sim_action(
                {"arm": "C_hybrid_shm", "action": "manual_burst_test", "payload": {"burst_kind": kind}}
            )

        bundle = _sanitize_obj({
            "overview": overview,
            "judge_results": judge_results,
            "precomputed_sim": {
                "boot": boot,
                "scenarios": scenarios,
                "bursts": bursts,
            },
        })
        bundle_path = out_dir / "static" / "static_bundle.json"
        bundle_path.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Built GitHub Pages site at: {out_dir}")
        print(f"Bundle size: {bundle_path.stat().st_size:,} bytes")
    finally:
        ctrl.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build static GitHub Pages bundle for SEHG-Core Observatory")
    parser.add_argument("--out-dir", default="dist_pages", help="Output directory for static site")
    args = parser.parse_args()
    build_site(Path(args.out_dir).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
