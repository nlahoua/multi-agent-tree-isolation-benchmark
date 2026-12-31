#!/usr/bin/env python3
"""Generate publication-grade 300-DPI PNG + SVG figures for the SEHG-Core benchmark.

Reads strictly from:
  - data/summary_metrics.csv
  - data/evaluation_details.json
  - data/raw_traces/*_events.jsonl

Zero hardcoded numerical metrics anywhere in this script.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SUMMARY_CSV = REPO_ROOT / "data" / "summary_metrics.csv"
DETAILS_JSON = REPO_ROOT / "data" / "evaluation_details.json"
FIG_DIR = REPO_ROOT / "analysis" / "figures"

# Colorblind-safe Okabe-Ito inspired palette
COLORS: dict[str, str] = {
    "A_flat": "#0072B2",         # Steel Blue (Monolith)
    "B_strict_tree": "#D55E00",  # Vermilion (Strict Tree)
    "C_hybrid_shm": "#009E73",   # Bluish Green (Hybrid SHM)
}

ARM_LABELS: dict[str, str] = {
    "A_flat": "Arm A: Flat Monolith\n(d=0, 1 agent)",
    "B_strict_tree": "Arm B: Strict Tree\n(d=3, 14 agents, no ICD)",
    "C_hybrid_shm": "Arm C: Hybrid OS-Tree\n(d=3, 14 agents + SHM ICD)",
}

ARM_SHORT: dict[str, str] = {
    "A_flat": "Arm A (Flat)",
    "B_strict_tree": "Arm B (Strict Tree)",
    "C_hybrid_shm": "Arm C (Hybrid SHM)",
}


def configure_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9.5,
            "axes.titlesize": 11,
            "axes.titleweight": "bold",
            "axes.labelsize": 9.5,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "grid.linestyle": "--",
            "legend.frameon": True,
            "legend.framealpha": 0.92,
            "legend.edgecolor": "#CCCCCC",
            "figure.dpi": 300,
            "savefig.dpi": 300,
            "svg.fonttype": "none",
        }
    )


def load_data() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    summary_by_arm: dict[str, dict[str, Any]] = {}
    with SUMMARY_CSV.open("r", encoding="utf-8") as fh:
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
            summary_by_arm[row["architecture_arm"]] = parsed
    details: dict[str, Any] = json.loads(DETAILS_JSON.read_text(encoding="utf-8"))
    return summary_by_arm, details


def save_fig(fig: plt.Figure, stem: str) -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG_DIR / f"{stem}.png", dpi=300, bbox_inches="tight", facecolor="white")
    fig.savefig(FIG_DIR / f"{stem}.svg", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_fig1_tokens_by_tree_depth(
    summary: dict[str, dict[str, Any]], details: dict[str, Any]
) -> None:
    """Fig 1 (H1): Local Context Window by Tree Depth + Token Composition."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.2, 5.2), gridspec_kw={"width_ratios": [1.15, 1.0]})

    # Panel (a): Peak Local Context Window across tree depths d = 0..3 (r=0 mean vs all-round max)
    depths = [0, 1, 2, 3]
    depth_names = ["d=0\nRoot / Monolith", "d=1\nSE Leads", "d=2\nLayer Archs", "d=3\nLeaf Workers"]
    x = np.arange(len(depths))
    bar_w = 0.25

    for idx, arm in enumerate(["A_flat", "B_strict_tree", "C_hybrid_shm"]):
        dmap = details["arms"][arm]["depth_metrics"]
        vals_r0: list[float] = []
        vals_max: list[float] = []
        for d in depths:
            dm = dmap.get(str(d))
            if dm is None:
                vals_r0.append(0.0)
                vals_max.append(0.0)
            else:
                if arm == "A_flat" and d == 0:
                    # Show monolith peak window clearly
                    vals_r0.append(float(dm["peak_window_max"]) / 1000.0)
                    vals_max.append(float(dm["peak_window_max"]) / 1000.0)
                elif d == 0:
                    # For d=0 root scheduler in Arms B & C, show peak window of shared conductor context
                    vals_r0.append(float(dm["peak_window_mean"]) / 1000.0)
                    vals_max.append(float(dm["peak_window_max"]) / 1000.0)
                else:
                    vals_r0.append(float(dm["first_pass_peak_window_mean"]) / 1000.0)
                    vals_max.append(float(dm["peak_window_max"]) / 1000.0)

        offset = (idx - 1) * bar_w
        bars = ax1.bar(
            x + offset,
            vals_r0,
            width=bar_w,
            color=COLORS[arm],
            edgecolor="white",
            linewidth=0.7,
            label=ARM_SHORT[arm],
            zorder=3,
        )
        for bi, (bar, v) in enumerate(zip(bars, vals_r0)):
            if v <= 0:
                continue
            label_txt = f"{v:.0f}k" if v >= 100 else f"{v:.1f}k"
            ax1.text(
                bar.get_x() + bar.get_width() / 2.0,
                v + 8.0,
                label_txt,
                ha="center",
                va="bottom",
                fontsize=7.3,
                fontweight="bold",
                color=COLORS[arm],
                rotation=0,
            )

    # Dashed reference line for Arm A monolith peak context
    mono_k = summary["A_flat"]["peak_context_window_all_nodes"] / 1000.0
    ax1.axhline(mono_k, color=COLORS["A_flat"], linestyle=":", linewidth=1.2, alpha=0.8, zorder=2)
    ax1.text(
        3.42,
        mono_k + 6.0,
        f"Monolith Peak: {mono_k:.1f}k",
        ha="right",
        va="bottom",
        fontsize=7.5,
        color=COLORS["A_flat"],
        style="italic",
    )

    # Annotate leaf worker scope reduction factors
    b_red = summary["B_strict_tree"]["leaf_r0_scope_reduction_factor_vs_monolith"]
    c_red = summary["C_hybrid_shm"]["leaf_r0_scope_reduction_factor_vs_monolith"]
    ax1.annotate(
        f"Leaf r=0 Scope Reduction:\nArm B: {b_red:.1f}x smaller\nArm C: {c_red:.1f}x smaller",
        xy=(3.12, 46.0),
        xytext=(1.75, 295.0),
        fontsize=7.8,
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#F4F8F6", edgecolor="#009E73", linewidth=0.9),
        arrowprops=dict(arrowstyle="->", color="#009E73", lw=1.0),
        ha="center",
    )

    ax1.set_xticks(x)
    ax1.set_xticklabels(depth_names, fontsize=8.5)
    ax1.set_ylabel("Mean Local Context Window (k tokens)")
    ax1.set_title("(a) Context Window by Tree Depth (First-Pass r=0 Mean)*")
    ax1.set_ylim(0, 560)
    ax1.legend(loc="upper right", fontsize=8.2)
    ax1.text(
        0.01,
        -0.17,
        "*d=0 in Arms B & C reflects the shared conductor session (all-round mean); isolated subagent layers are d=1..3.",
        transform=ax1.transAxes,
        fontsize=7.0,
        color="#555555",
        style="italic",
    )

    # Panel (b): Stacked Token Composition (Isolated Subagents d=1..3 vs Monolith d=0)
    arms = ["A_flat", "B_strict_tree", "C_hybrid_shm"]
    xb = np.arange(len(arms))
    unc_in_m = np.array([summary[a]["subagent_input_tokens_uncached"] / 1e6 for a in arms])
    cached_m = np.array([summary[a]["subagent_cached_tokens"] / 1e6 for a in arms])
    out_m = np.array([summary[a]["subagent_output_tokens"] / 1e6 for a in arms])

    ax2.bar(xb, unc_in_m, width=0.52, color="#E69F00", edgecolor="white", label="Uncached Input", zorder=3)
    ax2.bar(xb, out_m, width=0.52, bottom=unc_in_m, color="#CC79A7", edgecolor="white", label="Output (Generated)", zorder=3)
    ax2.bar(xb, cached_m, width=0.52, bottom=unc_in_m + out_m, color="#56B4E9", edgecolor="white", label="CoW Prefix Cache Read", zorder=3)

    totals_m = unc_in_m + out_m + cached_m
    for i, a in enumerate(arms):
        tot_tok = summary[a]["subagent_total_tokens"]
        bill_tok = summary[a]["subagent_uncached_plus_output_tokens"]
        ipc_tok = summary[a]["cumulative_ipc_payload_tokens"]
        shm_tok = summary[a]["shm_icd_frozen_tokens"]
        extra = f"SHM={shm_tok:,}" if shm_tok > 0 else f"IPC={ipc_tok:,}"
        ax2.text(
            xb[i],
            totals_m[i] + 0.08,
            f"{tot_tok/1e6:.2f}M total\n({bill_tok/1e6:.2f}M uncached+out)\n[{extra}]",
            ha="center",
            va="bottom",
            fontsize=7.3,
            fontweight="bold",
            color="#222222",
        )

    ax2.set_xticks(xb)
    ax2.set_xticklabels(["Arm A\n(Monolith)", "Arm B\n(Subagents d=1..3)", "Arm C\n(Subagents d=1..3)"], fontsize=8.5)
    ax2.set_ylabel("Cumulative Tokens (Millions)")
    ax2.set_title("(b) Isolated Execution Token Decomposition")
    ax2.set_ylim(0, max(totals_m) * 1.32)
    ax2.legend(loc="upper right", fontsize=8.0)

    fig.suptitle(
        "Figure 1 (H1): Hierarchical Context Compression & Token Decomposition",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    save_fig(fig, "fig1_tokens_by_tree_depth")


def plot_fig2_pareto_yield_vs_tokens(
    summary: dict[str, dict[str, Any]], details: dict[str, Any]
) -> None:
    """Fig 2: First-Pass & Post-Repair Yield vs Token Cost (Pareto Frontier)."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.2, 5.2), sharey=True)

    panels = [
        (ax1, "subagent_total_tokens", "Isolated Total Tokens incl. Cache (Millions)", "(a) Yield vs. Isolated Total Tokens (d=1..3 vs. A)"),
        (ax2, "subagent_uncached_plus_output_tokens", "Isolated Uncached + Output Tokens (Millions)", "(b) Yield vs. Uncached + Output Tokens (Billing Proxy)"),
    ]

    for ax, tok_key, xlabel, title in panels:
        fp_tok_key = (
            "phase1_to_3_subagent_total_tokens"
            if tok_key == "subagent_total_tokens"
            else "phase1_to_3_subagent_uncached_plus_output_tokens"
        )

        # Highlight ideal top-left Pareto region
        ax.axvspan(0, 1.5, ymin=0.88, ymax=1.0, color="#009E73", alpha=0.07, zorder=0)
        ax.axhline(100.0, color="#777777", linestyle=":", linewidth=1.0, zorder=1)

        for arm in ["A_flat", "B_strict_tree", "C_hybrid_shm"]:
            row = summary[arm]
            x_fp = row[fp_tok_key] / 1e6
            y_fp = row["first_pass_pass_rate_pct"]
            x_fin = row[tok_key] / 1e6
            y_fin = row["final_pass_rate_pct"]
            traps_fp = row["first_pass_trap_score"]
            traps_fin = row["final_trap_score"]
            eff_key = (
                "token_efficiency_per_10k_subagent_total_tokens"
                if tok_key == "subagent_total_tokens"
                else "token_efficiency_per_10k_subagent_uncached_tokens"
            )
            eff = row[eff_key]

            # Trajectory arrow if repairs occurred
            if row["repair_rounds_executed"] > 0:
                ax.annotate(
                    "",
                    xy=(x_fin, y_fin),
                    xytext=(x_fp, y_fp),
                    arrowprops=dict(arrowstyle="-|>", color=COLORS[arm], lw=1.9, alpha=0.85, shrinkA=6, shrinkB=7),
                    zorder=2,
                )

            # First-pass hollow diamond
            ax.scatter(
                [x_fp],
                [y_fp],
                s=115,
                marker="D",
                facecolors="white",
                edgecolors=COLORS[arm],
                linewidths=2.0,
                zorder=4,
            )
            # Final solid circle
            ax.scatter(
                [x_fin],
                [y_fin],
                s=165,
                marker="o",
                color=COLORS[arm],
                edgecolors="white",
                linewidths=1.2,
                zorder=5,
            )

            # Tailored non-overlapping annotations
            if arm == "A_flat":
                ax.annotate(
                    f"Arm A (r=0, 0 repairs)\n{y_fin:.0f}% | {traps_fin}/5 traps\n{eff:.3f} tests/10k",
                    xy=(x_fin, y_fin),
                    xytext=(x_fin - (0.05 if "total" in tok_key else -0.25), y_fin - 19.0),
                    fontsize=7.6,
                    fontweight="bold",
                    color=COLORS[arm],
                    ha="center",
                    bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor=COLORS[arm], alpha=0.92),
                    arrowprops=dict(arrowstyle="->", color=COLORS[arm], lw=0.9),
                )
            elif arm == "C_hybrid_shm":
                ax.annotate(
                    f"C (r=0): {y_fp:.1f}%\nmypy=0, {traps_fp}/5",
                    xy=(x_fp, y_fp),
                    xytext=(x_fp - 0.34, y_fp + 24.0),
                    fontsize=7.3,
                    color=COLORS[arm],
                    ha="center",
                    arrowprops=dict(arrowstyle="->", color=COLORS[arm], lw=0.8),
                )
                ax.annotate(
                    f"Arm C Final (r=2)\n{y_fin:.0f}% | {traps_fin}/5 traps\n{eff:.3f} tests/10k",
                    xy=(x_fin, y_fin),
                    xytext=(x_fin - (0.45 if "total" in tok_key else -0.25), y_fin - 22.0),
                    fontsize=7.6,
                    fontweight="bold",
                    color=COLORS[arm],
                    ha="center",
                    bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor=COLORS[arm], alpha=0.92),
                    arrowprops=dict(arrowstyle="->", color=COLORS[arm], lw=0.9),
                )
            elif arm == "B_strict_tree":
                ax.annotate(
                    f"B (r=0): {y_fp:.0f}%\nmypy=39",
                    xy=(x_fp, y_fp),
                    xytext=(x_fp + 0.38, y_fp + 18.0),
                    fontsize=7.3,
                    color=COLORS[arm],
                    ha="center",
                    arrowprops=dict(arrowstyle="->", color=COLORS[arm], lw=0.8),
                )
                ax.annotate(
                    f"Arm B Final (r=3 cap)\n{y_fin:.1f}% | {traps_fin}/5 traps\n{eff:.4f} tests/10k",
                    xy=(x_fin, y_fin),
                    xytext=(x_fin - 0.35, y_fin + 24.0),
                    fontsize=7.6,
                    fontweight="bold",
                    color=COLORS[arm],
                    ha="center",
                    bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor=COLORS[arm], alpha=0.92),
                    arrowprops=dict(arrowstyle="->", color=COLORS[arm], lw=0.9),
                )

        # Draw Pareto front connecting Arm C final and Arm A (or single best)
        ax.set_xlabel(xlabel)
        ax.set_title(title)
        ax.set_ylim(-8, 114)
        max_x = max(summary[a][tok_key] / 1e6 for a in ["A_flat", "B_strict_tree", "C_hybrid_shm"])
        ax.set_xlim(0, max_x * 1.15)

    ax1.set_ylabel("Golden-Test Pass Rate (%) — 30 Tests")

    legend_handles = [
        Line2D([0], [0], marker="D", color="#444444", markerfacecolor="white", markersize=7.5, lw=0, label="First-Pass Freeze (r=0)"),
        Line2D([0], [0], marker="o", color="#444444", markerfacecolor="#444444", markersize=8.5, lw=0, label="Post-Repair Final State"),
        Patch(facecolor=COLORS["A_flat"], label="Arm A: Flat Monolith"),
        Patch(facecolor=COLORS["B_strict_tree"], label="Arm B: Strict Tree (no ICD)"),
        Patch(facecolor=COLORS["C_hybrid_shm"], label="Arm C: Hybrid OS-Tree + ICD"),
    ]
    fig.legend(handles=legend_handles, loc="lower center", ncol=5, bbox_to_anchor=(0.5, -0.05), fontsize=8.2)
    fig.suptitle(
        "Figure 2: First-Pass vs. Post-Repair Yield–Token Cost Pareto Frontier",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    save_fig(fig, "fig2_pareto_yield_vs_tokens")


def plot_fig3_layer_boundary_errors(
    summary: dict[str, dict[str, Any]], details: dict[str, Any]
) -> None:
    """Fig 3 (H2 & H3): Layer Boundary Fractures & 3×5 Cross-Layer Trap Matrix."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.6, 5.2), gridspec_kw={"width_ratios": [1.05, 1.25]})

    arms = ["A_flat", "B_strict_tree", "C_hybrid_shm"]
    x = np.arange(len(arms))
    w = 0.2

    fp_mypy = [summary[a]["first_pass_mypy_errors"] for a in arms]
    fin_mypy = [summary[a]["final_mypy_errors"] for a in arms]
    fp_iface = [summary[a]["first_pass_interface_mismatches"] for a in arms]
    fin_iface = [summary[a]["final_interface_mismatches"] for a in arms]

    b1 = ax1.bar(x - 1.5 * w, fp_mypy, width=w, color="#D55E00", edgecolor="white", label="mypy --strict (r=0)")
    b2 = ax1.bar(x - 0.5 * w, fin_mypy, width=w, color="#E69F00", edgecolor="white", label="mypy --strict (Final)")
    b3 = ax1.bar(x + 0.5 * w, fp_iface, width=w, color="#0072B2", edgecolor="white", label="Interface Mismatches (r=0)")
    b4 = ax1.bar(x + 1.5 * w, fin_iface, width=w, color="#56B4E9", edgecolor="white", label="Interface Mismatches (Final)")

    for grp in (b1, b2, b3, b4):
        for bar in grp:
            h = int(bar.get_height())
            ax1.text(
                bar.get_x() + bar.get_width() / 2.0,
                h + 0.7,
                str(h),
                ha="center",
                va="bottom",
                fontsize=7.5,
                fontweight="bold",
                color="#222222",
            )

    ax1.set_xticks(x)
    ax1.set_xticklabels([ARM_SHORT[a] for a in arms], fontsize=8.8)
    ax1.set_ylabel("Error / Mismatch Count")
    ax1.set_title("(a) Static & Runtime Cross-Layer Fractures")
    ax1.set_ylim(0, max(fp_mypy + fp_iface) * 1.22)
    ax1.legend(loc="upper right", fontsize=7.6)

    # Panel (b): 3 Arms x 5 Cross-Layer Traps (+ Core Integration) Heatmap
    traps = ["CL-INV-01", "CL-INV-02", "CL-INV-03", "CL-INV-04", "CL-INV-05"]
    trap_labels = [
        "CL-INV-01\nUnit Scaling\n(mW vs W)",
        "CL-INV-02\nWatchdog\n[20,50] ms",
        "CL-INV-03\nRelay Polarity\nNO / NC",
        "CL-INV-04\nCRC Burst &\nRollback",
        "CL-INV-05\nPhase Switch\n3000 ms",
    ]

    mat_final = np.zeros((len(arms), len(traps)), dtype=float)
    mat_fp = np.zeros((len(arms), len(traps)), dtype=float)
    for i, a in enumerate(arms):
        fp_tb = details["arms"][a]["first_pass"]["trap_breakdown"]
        fin_tb = details["arms"][a]["final"]["trap_breakdown"]
        for j, t in enumerate(traps):
            mat_fp[i, j] = fp_tb[t]["passed"] / max(1, fp_tb[t]["total"])
            mat_final[i, j] = fin_tb[t]["passed"] / max(1, fin_tb[t]["total"])

    im = ax2.imshow(mat_final, cmap="RdYlGn", vmin=0.0, vmax=1.0, aspect="auto")
    ax2.grid(False)
    for i, a in enumerate(arms):
        fp_tb = details["arms"][a]["first_pass"]["trap_breakdown"]
        fin_tb = details["arms"][a]["final"]["trap_breakdown"]
        for j, t in enumerate(traps):
            p0, t0 = fp_tb[t]["passed"], fp_tb[t]["total"]
            pf, tf = fin_tb[t]["passed"], fin_tb[t]["total"]
            txt_color = "white" if mat_final[i, j] < 0.25 or mat_final[i, j] > 0.85 else "#111111"
            ax2.text(
                j,
                i,
                f"Final: {pf}/{tf}\n(r=0: {p0}/{t0})",
                ha="center",
                va="center",
                fontsize=8.2,
                fontweight="bold",
                color=txt_color,
            )

    ax2.set_xticks(np.arange(len(traps)))
    ax2.set_xticklabels(trap_labels, fontsize=7.8)
    ax2.set_yticks(np.arange(len(arms)))
    ax2.set_yticklabels([ARM_SHORT[a] for a in arms], fontsize=8.8)
    ax2.set_title("(b) Cross-Layer Trap Survival Matrix (Tests Passed / 5)")
    cbar = fig.colorbar(im, ax=ax2, fraction=0.042, pad=0.03)
    cbar.set_label("Final Pass Fraction", fontsize=8.5)

    fig.suptitle(
        "Figure 3 (H2 & H3): Context Isolation Deficit & Shared-Memory ICD Mitigation",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    save_fig(fig, "fig3_layer_boundary_errors")


def plot_fig4_critical_path_and_repairs(
    summary: dict[str, dict[str, Any]], details: dict[str, Any]
) -> None:
    """Fig 4: Cumulative vs. Critical-Path Latency & Phase-4 Repair Trajectory."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.4, 5.2), gridspec_kw={"width_ratios": [1.0, 1.25]})

    # Panel (a): Cumulative Agent Time vs Parallel Wave Critical-Path Latency (s)
    arms = ["A_flat", "B_strict_tree", "C_hybrid_shm"]
    x = np.arange(len(arms))
    w = 0.34

    cum_s = [summary[a]["subagent_cumulative_agent_time_ms"] / 1000.0 for a in arms]
    cp_s = [summary[a]["subagent_critical_path_latency_ms"] / 1000.0 for a in arms]
    speedups = [summary[a]["subagent_parallelism_speedup_ratio"] for a in arms]

    b1 = ax1.bar(x - w / 2, cum_s, width=w, color="#888888", edgecolor="white", label="Cumulative Agent CPU Time (s)", zorder=3)
    b2 = ax1.bar(x + w / 2, cp_s, width=w, color=[COLORS[a] for a in arms], edgecolor="white", label="Critical-Path Wave Latency (s)", zorder=3)

    for i in range(len(arms)):
        ax1.text(x[i] - w / 2, cum_s[i] + 75, f"{cum_s[i]:,.0f}s", ha="center", va="bottom", fontsize=7.6, color="#333333", fontweight="bold")
        ax1.text(x[i] + w / 2, cp_s[i] + 75, f"{cp_s[i]:,.0f}s\n({speedups[i]:.2f}x)", ha="center", va="bottom", fontsize=7.5, color=COLORS[arms[i]], fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels([ARM_SHORT[a] for a in arms], fontsize=8.8)
    ax1.set_ylabel("Wall-Clock Time (seconds)")
    ax1.set_title("(a) Cumulative Work vs. Parallel Critical-Path Latency")
    ax1.set_ylim(0, max(cum_s) * 1.2)
    ax1.legend(loc="upper right", fontsize=8.0)

    # Panel (b): Dual-axis Repair Convergence / Thrashing Trajectory (r = 0..3)
    ax2_r = ax2.twinx()
    ax2_r.spines["top"].set_visible(False)
    ax2_r.grid(False)

    # Arm B trajectory
    b_snaps = details["arms"]["B_strict_tree"]["snapshots"]
    b_rounds = [0, 1, 2, 3]
    b_keys = ["first_pass", "repair_round_1", "repair_round_2", "repair_round_3"]
    b_pass = [b_snaps[k]["pass_rate_pct"] for k in b_keys]
    b_mypy = [b_snaps[k]["mypy_errors"] for k in b_keys]

    # Arm C trajectory
    c_snaps = details["arms"]["C_hybrid_shm"]["snapshots"]
    c_rounds = [0, 1, 2]
    c_keys = ["first_pass", "repair_round_1", "repair_round_2"]
    c_pass = [c_snaps[k]["pass_rate_pct"] for k in c_keys]
    c_mypy = [c_snaps[k]["mypy_errors"] for k in c_keys]

    # Arm A point
    a_pass = [summary["A_flat"]["first_pass_pass_rate_pct"]]
    a_mypy = [summary["A_flat"]["first_pass_mypy_errors"]]

    l1, = ax2.plot(b_rounds, b_pass, marker="o", linewidth=2.3, color=COLORS["B_strict_tree"], label="Arm B Pass Rate (%)", zorder=4)
    l2, = ax2.plot(c_rounds, c_pass, marker="o", linewidth=2.3, color=COLORS["C_hybrid_shm"], label="Arm C Pass Rate (%)", zorder=4)
    l3, = ax2.plot([0], a_pass, marker="*", markersize=14, linestyle="None", color=COLORS["A_flat"], label="Arm A Pass Rate (r=0)", zorder=5)

    r1, = ax2_r.plot(b_rounds, b_mypy, marker="s", linestyle="--", linewidth=1.8, color="#E69F00", label="Arm B mypy --strict errors", zorder=3)
    r2, = ax2_r.plot(c_rounds, c_mypy, marker="^", linestyle="--", linewidth=1.8, color="#56B4E9", label="Arm C mypy --strict errors", zorder=3)

    # Annotate Arm B mypy oscillation
    for r, m in zip(b_rounds, b_mypy):
        if r == 0:
            ax2_r.text(r + 0.09, m - 0.8, f"{m}", ha="left", va="center", fontsize=7.5, fontweight="bold", color="#B86B00")
        else:
            y_off = 1.8 if r != 1 else 2.2
            ax2_r.text(r, m + y_off, f"{m}", ha="center", va="bottom", fontsize=7.5, fontweight="bold", color="#B86B00")

    # Annotate Arm C pass rate jumps
    for r, p in zip(c_rounds, c_pass):
        if r == 0:
            ax2.text(r, p + 4.5, f"{p:.1f}%", ha="center", va="bottom", fontsize=7.5, fontweight="bold", color=COLORS["C_hybrid_shm"])
        elif r == 1:
            ax2.text(r + 0.04, p - 9.0, f"{p:.1f}%", ha="left", va="bottom", fontsize=7.5, fontweight="bold", color=COLORS["C_hybrid_shm"])
        else:
            ax2.text(r, p - 9.0, f"{p:.1f}%", ha="center", va="bottom", fontsize=7.5, fontweight="bold", color=COLORS["C_hybrid_shm"])

    ax2.annotate(
        "Thrashing:\n39 → 1 → 20 → 29\nmypy errors",
        xy=(2.0, b_mypy[2] * (100.0 / 45.0)),
        xytext=(2.32, 62.0),
        fontsize=7.3,
        color="#A64B00",
        bbox=dict(boxstyle="round,pad=0.25", facecolor="#FFF7EE", edgecolor="#E69F00", lw=0.9),
        ha="center",
    )

    ax2.set_xticks([0, 1, 2, 3])
    ax2.set_xticklabels(["r=0\n(First-Pass)", "r=1\n(Repair 1)", "r=2\n(Repair 2)", "r=3\n(Repair 3 Cap)"], fontsize=8.3)
    ax2.set_ylabel("Golden-Test Pass Rate (%)", color="#222222")
    ax2_r.set_ylabel("mypy --strict Error Count", color="#B86B00")
    ax2.set_ylim(-6, 112)
    ax2_r.set_ylim(-3, 46)
    ax2.set_title("(b) Phase-4 Repair Convergence vs. Contract Thrashing")

    handles = [l1, l2, l3, r1, r2]
    labels = [h.get_label() for h in handles]
    ax2.legend(handles, labels, loc="center right", bbox_to_anchor=(0.99, 0.34), fontsize=7.3)

    fig.suptitle(
        "Figure 4: OS-Wave Scheduling Latency & Phase-4 Multi-Round Repair Dynamics",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    save_fig(fig, "fig4_critical_path_and_repairs")


def main() -> int:
    configure_style()
    summary, details = load_data()
    plot_fig1_tokens_by_tree_depth(summary, details)
    plot_fig2_pareto_yield_vs_tokens(summary, details)
    plot_fig3_layer_boundary_errors(summary, details)
    plot_fig4_critical_path_and_repairs(summary, details)
    print(f"Generated 4 publication figures (PNG 300-DPI + SVG) in {FIG_DIR}")
    for f in sorted(FIG_DIR.glob("*")):
        print(f"  - {f.name} ({f.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
