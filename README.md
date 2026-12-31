<div align="center">

# SEHG-Core — Hierarchical Context Isolation & OS-Thread-Scheduling in Multi-Agent Software Engineering

**Pre-registered empirical open-science benchmark comparing a Flat Monolith (`d=0`, 1 agent), a Strictly Isolated 3-Level Divide-and-Conquer Tree (`d=3`, 14 agents), and a Hybrid OS-Tree with a read-only `PROT_READ` Shared-Memory ICD (`d=3`, 14 agents + frozen `icd_types.py`) on a deterministic 3-layer Python 3.12+ Smart-Energy & Home-Automation HIL Gateway (`SEHG-Core`).**

[![CI](https://img.shields.io/github/actions/workflow/status/nlahoua/multi-agent-tree-isolation-benchmark/ci.yml?branch=main&style=flat-square&label=CI)](.github/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B%20Stdlib%20Target-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Typing: mypy --strict](https://img.shields.io/badge/Typing-mypy%20--strict-10B981?style=flat-square)](evaluation/run_judge.py)
[![Golden Tests](https://img.shields.io/badge/Golden%20Suite-30%20Pre--Registered%20Tests-009E73?style=flat-square)](evaluation/golden_tests/)
[![SHA-256 Sealed](https://img.shields.io/badge/SHA--256-9%2F9%20Sealed%20%C2%B7%204%2F4%20ICD-F59E0B?style=flat-square)](data/preregistration_manifest.json)
[![Raw Traces](https://img.shields.io/badge/Traces-74%20Validated%20JSONL-A78BFA?style=flat-square)](data/raw_traces/)
[![Live 3D UI](https://img.shields.io/badge/Live%203D%20UI-GitHub%20Pages%20Observatory-0EA5E9?style=flat-square&logo=github)](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)
[![Paper](https://img.shields.io/badge/Report-Full%20Benchmark%20Paper-EF4444?style=flat-square)](analysis/PAPER_REPORT.md)
[![License](https://img.shields.io/badge/License-MIT%20%7C%20CC--BY--4.0-64748B?style=flat-square)](LICENSE)

**[Live 3D Web Observatory](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)** · *Deutsche Zusammenfassung: [README_DE.md](README_DE.md) · Full Scientific Report: [analysis/PAPER_REPORT.md](analysis/PAPER_REPORT.md) · Metrics CSV: [data/summary_metrics.csv](data/summary_metrics.csv)*

</div>

> **Philosophy — *Expose failure modes instead of hiding them.***  
> Every experimental failure, un-contracted boundary, and cost trade-off is committed verbatim with raw trace evidence: **Arm B** collapsed under strict branch isolation and entered non-monotonic contract thrashing (**`39 → 1 → 20 → 29` `mypy --strict` errors**, terminating at **`1/30`**); **Arm C** eliminated 100% of static errors on First-Pass (`0` vs. `39`) while its single external HIL omission (`PhysicsFaultSimulator` left outside `icd_types.py`) acted as a natural within-arm causal control (**`24/25` `r=0` failures** → **`30/30` at `r=2`** in **`1,356,201` isolated tokens**, **`-34.2%`** vs. Arm A); and on *uncached+output* billing-proxy tokens, single-window Copy-on-Write prefix caching (**`87.7%`** hit rate) kept monolithic **Arm A** cheapest (**`252,565`** vs. **`1,091,864`** in Arm C).

---

## Live 3D HIL Runtime & Multi-Agent Telemetry Observatory

- **Online Demo (GitHub Pages, Zero-Install):** **[https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)** — interactive 4-tab 3D observatory displaying all **74 JSONL traces**, **9/9 + 4/4 SHA-256 audits**, CI-captured Python 3.12 outputs for all **11 `pytest` + `mypy --strict` targets**, Arm B's real `TypeError` fracture, and `CL-INV-01..05` proofs, paired with a deterministic client-side JS twin for interactive sliders and fault injection.
- **Local Live-Subprocess Mode (`http://127.0.0.1:8765`):** `.\start_dashboard.ps1` / `./start_dashboard.sh` executes every simulation tick and `pytest`/`mypy` verification live inside isolated Python 3.12 OS worker subprocesses ([`ui/arm_worker.py`](ui/arm_worker.py)).

A zero-CDN, offline Python stdlib HTTP + Canvas 3D workbench ([`ui/live_dashboard.py`](ui/live_dashboard.py), [`ui/arm_worker.py`](ui/arm_worker.py), [`ui/static/viz3d.js`](ui/static/viz3d.js)):

| Tab 1 · 3D Spatial Stack & `CL-INV-01` Proof (Arm C) | Tab 1 · Live Boundary-B Fracture Demo (Arm B) |
| :---: | :---: |
| ![Tab 1 3D Architecture Stack Arm C](docs/assets/ui_tab1_3d_architecture_arm_c.png) | ![Tab 1 Arm B Fracture Demo](docs/assets/ui_tab1_arm_b_fracture.png) |
| **Tab 2 · Live Golden-Master Runner (30 Tests + `mypy`)** | **Tab 3 · 3D OS-Tree, `PROT_READ` SHM & 3D Pareto Space** |
| ![Tab 2 Live Golden-Master Verification](docs/assets/ui_tab2_golden_judge.png) | ![Tab 3 3D Agent Tree and Pareto Space](docs/assets/ui_tab3_3d_tree_pareto.png) |

---

## Executive Verification & Epistemic Audit Matrix

Every claim below links directly to committed machine-readable artifacts. Basis tags denote provenance: **`[HASH]`** cryptographic digest verification · **`[TEST]`** deterministic `pytest` execution · **`[STATIC]`** `mypy --strict` compiler check · **`[MEAS]`** extracted from raw execution transcripts.

| Gate / Invariant | Verification Target | Measured / Verified Outcome | Basis | Committed Evidence |
| :--- | :--- | :--- | :---: | :--- |
| **Pre-Registration Seal** | 9 sealed spec/judge/test files prior to Arm A | **9 / 9 SHA-256 verified** (`2026-12-31T14:07:42Z`) | `[HASH]` | [`preregistration_manifest.json`](data/preregistration_manifest.json) |
| **Arm C Frozen ICD Immutability** | `shared_contracts/icd_types.py` (`608` L, `4,775` tok) | **4 / 4 byte-identical** (`c089b45ac431…`) across `r=0..2` + live | `[HASH]` | [`icd_types.py`](runs/arch_C_hybrid_shm/shared_contracts/icd_types.py) |
| **Trace Schema Validation** | Draft 2020-12 schema across all raw JSONL files | **74 / 74 valid events** (`A=2`, `B=46`, `C=26`) | `[MEAS]` | [`schema_trace_event.json`](telemetry/schema_trace_event.json) · [`raw_traces/`](data/raw_traces/) |
| **Arm A (`A_flat`, `d=0`)** | 30 Golden Tests + `mypy --strict` (`r=0`) | **`30/30` (`100.00%`)**, **`5/5` traps**, **`0` mypy**, **`0` repairs** | `[TEST]`/`[STATIC]` | [`summary_metrics.csv`](data/summary_metrics.csv) · [`arch_A_flat/`](runs/arch_A_flat/) |
| **Arm B (`B_strict_tree`, `d=3`)** | 30 Golden Tests + `mypy --strict` (`r=0..3` cap) | `r=0`: `0/30` (`39` mypy) → `r=3`: **`1/30` (`3.33%`)**, **`0/5` traps**, **`29` mypy** | `[TEST]`/`[STATIC]` | [`evaluation_details.json`](data/evaluation_details.json) · [`arch_B_strict_tree/`](runs/arch_B_strict_tree/) |
| **Arm C (`C_hybrid_shm`, `d=3`)** | 30 Golden Tests + `mypy --strict` (`r=0..2`) | `r=0`: `5/30` (`0` mypy) → `r=2`: **`30/30` (`100.00%`)**, **`5/5` traps**, **`0` mypy** | `[TEST]`/`[STATIC]` | [`evaluation_details.json`](data/evaluation_details.json) · [`arch_C_hybrid_shm/`](runs/arch_C_hybrid_shm/) |
| **Runtime Lockstep (`A ∥ C`)** | Differential subprocess equivalence (`seed=42`) | **`EQUIVALENT`**: `max |ΔP| = 0.0 W`, mode/relay/phase parity `TRUE` | `[TEST]` | [`live_dashboard.py`](ui/live_dashboard.py) · [CI](.github/workflows/ci.yml) |
| **Arm B Live Fracture Isolation** | Real subprocess execution of `arch_B_strict_tree` | Cleanly surfaces real `TypeError` signature drift without server crash | `[TEST]` | [`arm_worker.py`](ui/arm_worker.py) |

---

## Three-Arm Empirical Scorecard & Hypothesis Verdicts

All tables report **both** **Isolated Subagent Totals (`d=1..3` vs. `A_flat`)** and **Full-Tree Totals (including shared `d=0` conductor slices)** from [`data/summary_metrics.csv`](data/summary_metrics.csv):

| Metric | Arm A (`A_flat`, `d=0`, `1` agent) | Arm B (`B_strict_tree`, `d=3`, `14` agents) | Arm C (`C_hybrid_shm`, `d=3`, `14` agents) |
| :--- | ---: | ---: | ---: |
| **First-Pass Golden Tests (`r=0`)** | **30/30 (100.00%)** | 0/30 (0.00%) | 5/30 (16.67%)\* |
| **First-Pass `mypy --strict` Errors (`r=0`)** | **0** | 39 | **0** |
| **Repair Rounds Executed (Cap = 3)** | **0** | 3 *(hard stop)* | 2 *(converged)* |
| **Final Golden Tests / Traps Solved** | **30/30 (100.00%) · 5/5** | **1/30 (3.33%) · 0/5** | **30/30 (100.00%) · 5/5** |
| **Final `mypy --strict` / Interface Mismatches** | **0 / 0** | 29 / 29 | **0 / 0** |
| **Leaf `r=0` Peak Context Mean (vs. Monolith)** | 130,489 (`1.00×`) | 21,387 (`6.10×`) | **15,965 (`8.17×`)** |
| **All-Round Leaf Peak Mean / Max** | 130,489 / 130,489 | 26,266 / 53,089 (`4.97×`) | **25,243** / 67,069 (`5.17×`) |
| **Isolated Total Tokens (`d=1..3` vs. A)** | 2,060,397 | 2,694,111 | **1,356,201** *(-34.2% vs. A)* |
| **Isolated Uncached + Output (Billing Proxy)** | **252,565** *(87.7% cached)* | 2,465,507 *(8.5% cached)* | 1,091,864 *(19.5% cached)* |
| **Full-Tree Total Tokens (incl. shared `d=0`)** | 2,060,397 | 8,563,616 | 5,820,870 |
| **Full-Tree Uncached + Output (incl. `d=0`)** | 252,565 | 2,750,644 | 1,265,716 |
| **Cumulative IPC Payload Tokens (`o200k_base`)** | 4,893 | 141,136 | 64,768 |
| **Frozen Shared-Memory ICD Tokens** | 0 | 0 | **4,775** *(SHA-256 unchanged)* |
| **Repair IPC Hops (`d>0`, `r>0`)** | **0** | 29 | 10 |
| **Explicit Missing-Context Assumptions** | **11** | 220 | 78 |
| **Subagent CP Latency (Parallel Speedup)** | **642.0 s** (`1.00×`) | 2,515.0 s (`1.59×`) | 1,224.0 s (`1.34×`) |
| **Full-Tree CP Latency (incl. `d=0`)** | 642.0 s (`1.00×`) | 2,593.0 s (`1.57×`) | 1,297.0 s (`1.32×`) |
| **Efficiency (Tests / 10k Isolated Total)** | 0.1456 | 0.0037 | **0.2212** *(+51.9% vs. A)* |
| **Efficiency (Tests / 10k Isolated Uncached+Out)** | **1.1878** | 0.0041 | 0.2748 *(67.0× vs. B)* |

*\*24 of 25 First-Pass failures in Arm C occurred exclusively at the single external HIL test-harness boundary (`PhysicsFaultSimulator`) omitted from `icd_types.py` — a natural within-arm causal control. See [analysis/PAPER_REPORT.md](analysis/PAPER_REPORT.md) Section 6.2.*

### Hypothesis Verdicts (`H1`, `H2`, `H3`)
- **H1 (Token Scaling & Scope Reduction) — Confirmed:** 3-level trees shrink `r=0` leaf context windows by **6.10× (Arm B: `21,387`)** and **8.17× (Arm C: `15,965`)** relative to Arm A (`130,489`), while incurring measurable TCB system-prompt and IPC serialization overhead (`141,136` IPC tokens in Arm B vs. `64,768` in Arm C).
- **H2 (Context Isolation Deficit) — Confirmed:** Strict branch isolation without shared memory collapsed Arm B to **0/30 (`39` `mypy --strict` errors)** and induced **non-monotonic contract thrashing (`39 → 1 → 20 → 29`)** across 3 repair rounds (`29` hops, `220` assumptions), ending at **1/30 (`0/5` traps)**.
- **H3 (Hybrid Shared-Memory Mitigation) — Confirmed:** Freezing `shared_contracts/icd_types.py` (`608` lines, `4,775` tokens) eliminated **100% of static type errors on First-Pass (`0` vs. `39`)**, cut assumptions by **64.5% (`78` vs. `220`)**, converged monotonically (**`5/30 → 29/30 → 30/30`**, **5/5 traps** in 2 rounds), and achieved the **lowest isolated total token cost (`1,356,201`, `-34.2%` vs. Arm A, `-49.7%` vs. Arm B)**.

---

## Experimental Architectures & OS-Thread Isomorphism

```mermaid
flowchart TD
    subgraph A["Arm A: Flat Monolith (d=0, 1 Agent)"]
        A0["Agent-A-Monolith (Gemini 4 Neon)\nSingle CoW-Cached Context (87.7% hit)"]
    end

    subgraph B["Arm B: Strict Tree (d=3, 14 Agents, Pipe-Only IPC)"]
        B0["Root Scheduler (d=0)"] --> B1["4 SE Leads (d=1): Req, Arch, Dev, QA"]
        B1 --> B2["3 Layer Archs (d=2): App, Ctrl, Drv"]
        B2 --> B3["6 Hydrogen Leaf Workers (d=3)\nNO Shared Contract"]
    end

    subgraph C["Arm C: Hybrid OS-Tree + Shared-Memory ICD (d=3, 14 Agents)"]
        C0["Root Scheduler (d=0)"] --> C1["4 SE Leads (d=1): Req, Arch, Dev, QA"]
        C1 --> C2["3 Layer Archs (d=2): App, Ctrl, Drv"]
        C2 --> C3["6 Hydrogen Leaf Workers (d=3)"]
        ICD["PROT_READ Shared Memory\nshared_contracts/icd_types.py\n(608 lines, 4,775 tokens, frozen)"]
        ICD -. "read-only mount" .-> C2
        ICD -. "read-only mount" .-> C3
    end
```

| Concept | OS Analogue | Arm A (`A_flat`) | Arm B (`B_strict_tree`) | Arm C (`C_hybrid_shm`) |
| :--- | :--- | :--- | :--- | :--- |
| **Topology** | Process / Thread Model | Single-thread monolith (`d=0`) | Multi-process `fork()` tree (`d=3`) | Hierarchical thread pool (`d=3`) |
| **Memory Isolation** | Virtual Address Space | Shared flat heap & stack | Strict isolated VAS; zero shared pages | Isolated stacks + `mmap(PROT_READ)` page |
| **IPC Mechanism** | Inter-Process Comm. | In-process direct calls | Pipe-only text summaries / tickets | Pipe summaries + frozen `icd_types.py` |
| **Model Tiering** | Asymmetric Scheduling | `Gemini 4 Neon` | `Neon` (`d=0..2`) + `Hydrogen` (`d=3`) | `Neon` (`d=0..2`) + `Hydrogen` (`d=3`) |
| **Repair Routing** | Exception Path | In-place fix (`0` hops) | Blind tree ticket routing (`29` hops) | Targeted tree ticket routing (`10` hops) |

### Five Pre-Registered Cross-Layer Traps (`specs/cross_layer_invariants.md`)

1. **`CL-INV-01` (Unit & Validation Boundary):** SI `float` (`W`, `A`) in App vs. integer (`mW`, `mA`) HAL registers in Driver; Controller is the sole converter rejecting `NaN`, `inf`, `bool`, negative unidirectional loads, and over-limit commands.
2. **`CL-INV-02` (Windowed Watchdog `[20, 50]` ms):** Closed interval; `19 ms` early or `51 ms` late kick latches `SAFE_STATE`; recovery requires `SEHG-HW-RESET-ACK`, bus `≥ 18.0 V`, and zero active backpressure.
3. **`CL-INV-03` (Asymmetric Relay Polarity):** `WALLBOX` & `HEAT_PUMP` are NO (Fail-Open); `EMERGENCY_BACKUP` is NC (Fail-Closed on `< 18.0 V` brownout / `SAFE_STATE`), bounded by `15.0%` BMS UVLO.
4. **`CL-INV-04` (CRC Burst & Atomic Rollback):** `1–2` CRC errors absorbed; `≥ 3` latch `bus_backpressure_active` + `5000 ms` cooldown (upward ramps blocked, downward load shedding `≤ 11000 W` permitted); `LATENCY_SPIKE > 100 ms` triggers atomic rollback.
5. **`CL-INV-05` (Atomic 1P/3P Phase Switching):** Switching 1P ↔ 3P requires `0.0 W`, open relay, `≥ 3000 ms` zero-current dead-time, and `0 ms` `CONTACT_BOUNCE`; violation permanently latches `contactor_welded = True`.

---

## Publication Figures (300 DPI)

| Figure 1 — Context Compression & Tokens (H1) | Figure 2 — Yield vs. Token Pareto Frontier |
| :---: | :---: |
| ![Figure 1](analysis/figures/fig1_tokens_by_tree_depth.png) | ![Figure 2](analysis/figures/fig2_pareto_yield_vs_tokens.png) |
| **Figure 3 — Layer Fractures & Trap Matrix (H2/H3)** | **Figure 4 — Critical Path & Repair Thrashing** |
| ![Figure 3](analysis/figures/fig3_layer_boundary_errors.png) | ![Figure 4](analysis/figures/fig4_critical_path_and_repairs.png) |

Vector SVGs and full 300-DPI PNGs are stored in [`analysis/figures/`](analysis/figures/).

---

## What Actually Broke (Forensic Highlights)

- **Arm B Non-Monotonic Thrashing (`39 → 1 → 20 → 29`):** Round 1 superficially dropped `mypy` errors from `39 → 1` while silently introducing semantic drift (SI floats crossing Boundary B, inverted watchdog polarity, `PHASE_SWITCH_ZERO_CURRENT_MS = 500`). Round 3's switch to `Mapping[str, object]` fixed the factory root (`1/30`) but exploded to **28 `BusHAL ↔ FaultSim` mismatches** + **1 `AppCore ↔ Rules` mismatch**.
- **Arm C External-HIL Natural Control (`5/30 → 29/30 → 30/30`):** `icd_types.py` froze every internal boundary cleanly (`0` `mypy` errors on `r=0`), yet omitted the external test-harness class `PhysicsFaultSimulator` — immediately producing `24/25` of all `r=0` failures right at that sole un-contracted boundary.
- **Prefix-Cache Economics (Arm A vs. Arm C):** A continuous single-window session keeps `87.7%` of input tokens warm in Copy-on-Write prefix cache (`252,565` uncached+out), making monoliths cheapest when a codebase fits inside one window. Once context capacity, parallel wave execution, or cheaper leaf models dominate, the **Hybrid Shared-Memory OS-Tree (`Arm C`)** dominates.

---

## Quick Start

### 1. Open the Interactive 3D Observatory
- **Direct in Browser (GitHub Pages):** **[https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)**
- **Local Live Python Subprocess Mode:**
```powershell
# Windows (PowerShell 5.1+)
.\start_dashboard.ps1
# Opens http://127.0.0.1:8765
```
```bash
# Linux / macOS / WSL
chmod +x start_dashboard.sh
./start_dashboard.sh
```

### 2. One-Click Full Verification (Traces + SHA-256 + 30 Tests + `mypy` + 4 Plots)
```powershell
# Windows (PowerShell 5.1+)
powershell -NoProfile -ExecutionPolicy Bypass -File .\reproduce_benchmark.ps1
```
```bash
# Linux / macOS / WSL
chmod +x reproduce_benchmark.sh
./reproduce_benchmark.sh
```

### 3. Benchmark External Models (Claude, GPT, Llama, Gemini)
1. Pass only [`specs/problem_statement.md`](specs/problem_statement.md) to your candidate architecture (keep `specs/cross_layer_invariants.md` and `evaluation/golden_tests/` sealed until Phase 4).
2. Log every agent call as JSONL conforming to [`telemetry/schema_trace_event.json`](telemetry/schema_trace_event.json) and validate with:
   ```bash
   python telemetry/trace_logger.py validate-all --traces-dir path/to/your_traces
   ```
3. Score `first_pass` and repair snapshots via [`evaluation/run_judge.py`](evaluation/run_judge.py):
   ```bash
   python evaluation/run_judge.py --target-dir path/to/run --tests-dir evaluation/golden_tests
   ```

---

## Repository Structure

```text
multi-agent-tree-isolation-benchmark/
├── .github/workflows/
│   ├── ci.yml                       # Ubuntu 24.04 CI (traces, SHA-256, pytest, mypy, HIL smoke, links)
│   └── pages.yml                    # Builds CI Python bundle & deploys 3D Observatory to GitHub Pages
├── .gitattributes                   # Cross-platform line-ending normalization (LF/CRLF)
├── README.md                        # English overview, results, gallery, quickstart & honest scope
├── README_DE.md                     # German summary & methodological notes
├── CITATION.cff                     # Machine-readable citation metadata
├── LICENSE                          # MIT (code) & CC-BY-4.0 (datasets/figures/report)
├── pyproject.toml                   # Python 3.12+ dependencies & mypy --strict config
├── reproduce_benchmark.{ps1,sh}     # One-click full benchmark verification
├── start_dashboard.{ps1,sh}         # Launcher for Zero-CDN 3D HIL & Telemetry Observatory
├── specs/
│   ├── problem_statement.md         # Identical task prompt given to all 3 arms
│   └── cross_layer_invariants.md    # Pre-registered 5 Cross-Layer Traps (CL-INV-01..05)
├── prompts/                         # All 7 role & system prompts (Neon & Hydrogen)
├── telemetry/
│   ├── trace_logger.py              # Transcript extractor, SHA-256 & JSONL validator
│   └── schema_trace_event.json      # JSON Schema (Draft 2020-12) for external LLMs
├── evaluation/
│   ├── golden_tests/                # 30 deterministic pytest tests (conftest + 6 modules)
│   ├── run_judge.py                 # Pre-registered single-target Judge runner
│   └── evaluate_all_arms.py         # Full evaluator -> summary_metrics.csv & details JSON
├── runs/
│   ├── arch_A_flat/                 # Generated SEHG-Core + first_pass snapshot
│   ├── arch_B_strict_tree/          # Generated SEHG-Core + IPC tickets + r0..r3 snapshots
│   └── arch_C_hybrid_shm/           # Generated SEHG-Core + frozen icd_types.py + r0..r2 snapshots
├── data/
│   ├── preregistration_manifest.json # SHA-256 digests sealed prior to Arm A launch
│   ├── raw_traces/                  # 74 schema-validated JSONL events (A=2, B=46, C=26)
│   ├── summary_metrics.csv          # Aggregated comparison table
│   └── evaluation_details.json      # Per-depth, per-round & per-trap breakdown
├── analysis/
│   ├── generate_plots.py            # Reproducible 300-DPI Matplotlib generator
│   ├── figures/                     # fig1..fig4 (.png & .svg)
│   └── PAPER_REPORT.md              # Full academic benchmark report
├── docs/assets/                     # Verified 1440×920 screenshots of the Live 3D Observatory
├── tools/
│   ├── build_pages_site.py          # Static GitHub Pages bundle generator (real Python CI captures)
│   └── check_links.py               # Relative Markdown link integrity checker
└── ui/                              # Zero-CDN HTTP server, isolated worker, JS twin & Canvas 3D engine
```

---

## Honest Scope, Threats to Validity & Epistemic Constraints

1. **Sample Size (`N = 1` Full Trajectory per Arm):** Each architecture arm was executed once end-to-end against `30` deterministic tests, `5` multi-test invariants, and `74` logged trace events. This demonstrates a strong mechanistic contrast, **not** a multi-seed (`N = 30`) stochastic variance estimate across random seeds or prompt phrasings.
2. **Dual Token Accounting & Prefix-Cache Economics:** Because Arms B and C shared one `d=0` conductor session (`326k–496k` peak context), tables explicitly separate **Isolated Subagent Totals (`d=1..3`)** from **Full-Tree Totals (`d=0..3`)**. On *uncached + output* billing-proxy tokens, single-window CoW prefix caching (`87.7%` hit rate) makes monolithic **Arm A** `4.32×` lower (`252,565` vs. `1,091,864`) when the project fits inside one context window.
3. **Arm C First-Pass (`r=0`) External-HIL Omission:** `icd_types.py` omitted the external `PhysicsFaultSimulator` test-harness `Protocol`, depressing Arm C's `r=0` score to `5/30` (`24/25` failures at that single boundary) before converging to `30/30` at `r=2`. No retroactive prompt edits or re-runs were performed to inflate `r=0`.
4. **Deterministic Software HIL Plant:** `SEHG-Core`'s `PhysicsFaultSimulator` models Modbus-RTU, CAN-BMS, brownout, contact bounce, and contactor welding deterministically in Python 3.12+ stdlib software — it is **not** physical power-electronics hardware.
5. **Timestamp Granularity & Tokenizer Proxy:** Zero-tool single-second leaf replies log `wall_clock_ms = 0.0` (making Arm B's CPU time a conservative lower bound). API input/cached/output token counts come directly from runtime transcripts, while IPC and ICD payload sizes are measured via `tiktoken` (`o200k_base`).

---

## License & Citation

- **Code:** MIT License · **Datasets, Raw Traces, Figures & Report:** CC-BY-4.0 (see [`LICENSE`](LICENSE)).
- Machine-readable citation metadata: [`CITATION.cff`](CITATION.cff)

```bibtex
@misc{lahouague2026_sehg_tree_isolation,
  author       = {Lahouague, Nizar},
  title        = {Hierarchical Context Isolation \& OS-Thread-Scheduling in Multi-Agent Software Engineering: An Empirical Open-Science Benchmark on SEHG-Core},
  year         = {2026},
  version      = {1.0.0},
  url          = {https://github.com/nlahoua/multi-agent-tree-isolation-benchmark},
  license      = {MIT AND CC-BY-4.0},
  keywords     = {multi-agent systems, context isolation, hierarchical orchestration, operating systems scheduling, shared memory, software engineering benchmark, token scaling, interface contract}
}
```
