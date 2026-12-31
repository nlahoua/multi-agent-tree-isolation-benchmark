# Hierarchical Context Isolation and OS-Thread-Scheduling in Multi-Agent Software Engineering

**Empirical Benchmark Report (`SEHG-Core` v1.0)**  
**Experiment Date:** December 31, 2026  
**Orchestration & Models:** Google Antigravity — `Gemini 4 Neon` (Root/Leads/Architects & Monolith) + `Gemini 4 Hydrogen` (Depth-3 Leaf Implementers)  
**Pre-Registration Manifest:** `data/preregistration_manifest.json` (`2026-12-31T14:07:42.693977+00:00`, SHA-256 verified 9/9)  
**Frozen Shared-Memory ICD (`Arm C`):** `runs/arch_C_hybrid_shm/shared_contracts/icd_types.py` (`608` lines, `4,775` `o200k_base` tokens, SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`)

---

## Abstract

Multi-agent software-engineering frameworks increasingly decompose complex systems across hierarchical trees of specialized LLM subagents to mitigate context bloat, reduce per-call memory footprint, and unlock parallel execution. Drawing a formal isomorphism between **operating-system thread/process scheduling** and **hierarchical LLM orchestration**, we execute a controlled, pre-registered, three-arm benchmark implementing a deterministic, safety-critical 3-layer **Smart-Energy & Home-Automation Gateway (`SEHG-Core`)** embedding five cross-layer invariants (`CL-INV-01`–`CL-INV-05`) evaluated against an independent 30-test Golden-Master `pytest` suite and `mypy --strict`:

1. **Arm A (`A_flat`, Monolithic Process, `d = 0`, 1 agent):** Achieves **30/30 (100.00%)**, **5/5 cross-layer traps**, and **0 `mypy --strict` errors** on the very first pass (`0` repair rounds), consuming **2,060,397 total tokens** (`252,565` uncached+output thanks to `1,807,832` Copy-on-Write prefix-cache reads) at a peak context window of **130,489 tokens** (`642.0 s`).
2. **Arm B (`B_strict_tree`, Pipe-Only `fork()` Tree, `d = 3`, 14 agents, zero shared contract):** Achieves a **6.10× first-pass leaf scope reduction** (`21,387` mean `r = 0` leaf tokens; `26,266` overall leaf mean, `4.97×`), confirming **H1**'s local memory reduction — **yet collapses catastrophically to 0/30 (0.00%), 0/5 traps, and 39 `mypy --strict` errors on First-Pass**. Worse, blind tree-routed repair without shared memory exhibits **non-monotonic contract thrashing (`39 → 1 → 20 → 29` `mypy --strict` errors across `r = 0..3`)**, terminating at the 3-round cap with **1/30 (3.33%)**, **0/5 traps**, **29 interface mismatches**, **220 missing-context assumptions**, and **2,694,111 isolated subagent tokens** (`8,563,616` incl. `d = 0` shared conductor; `2,515.0 s` subagent critical path).
3. **Arm C (`C_hybrid_shm`, Hybrid OS-Tree + `PROT_READ` Shared-Memory ICD, `d = 3`, 14 agents + frozen `icd_types.py`):** Achieves an **8.17× first-pass leaf scope reduction** (`15,965` mean `r = 0` leaf tokens; `25,243` overall leaf mean, `5.17×`) and **eliminates 100% of static type and internal cross-layer fractures on First-Pass (`0` `mypy --strict` errors vs. `39` in Arm B)**. All 24/25 First-Pass runtime failures occur *exclusively* at the single external HIL test-harness boundary (`PhysicsFaultSimulator`) omitted from `icd_types.py`, forming a natural within-arm causal control. Once aligned in `r = 1` (**29/30, 5/5 traps, 0 mypy**) and one idempotency status bug fixed in `r = 2`, Arm C converges monotonically to **30/30 (100.00%), 5/5 traps, 0 `mypy --strict` errors, and 0 interface mismatches** — using only **1,356,201 isolated subagent tokens** (**34.2% fewer total tokens than Arm A** and **49.7% fewer than Arm B**; `1,091,864` uncached+output; `5,820,870` incl. `d = 0` shared conductor) with **zero bytes modified in `icd_types.py`**.

These results empirically confirm **H1**, **H2**, and **H3**, and reveal a nuanced OS-cache economic trade-off: Copy-on-Write prefix caching makes single-thread monoliths cheapest on *uncached billing tokens* when a task fits comfortably in one window (`252.6k` vs. `1.09M`), whereas a **Hybrid Shared-Memory OS-Tree** simultaneously maximizes *local window compression* (`5.17×–8.17×`), *lowest isolated total token throughput* (`1.36M` vs. `2.06M`), *zero static contract drift*, and *monotone repair convergence*.

**Keywords:** multi-agent software engineering, context isolation, hierarchical orchestration, OS thread scheduling, shared memory, interface control document, prefix caching, LLM benchmarking.

---

## 1. Introduction & Hypotheses

As LLM coding agents scale from single-file edits to multi-layer safety-critical systems, orchestrators face a fundamental systems trade-off between **global coherence** and **local context capacity**. Monolithic single-agent loops keep every requirement, invariant, and file in one addressable memory space, but context windows grow quadratically in cumulative attention/token cost unless amortized by KV/prefix caching. Divide-and-conquer subagent trees shrink each worker's local context window and enable parallel wave execution, but introduce message-passing overhead and information loss across parent–child summaries.

This benchmark tests three preregistered empirical hypotheses:

- **H1 (Token Scaling & Scope Reduction):** A 3-level agent tree (`d = 3`, 14 agents) substantially reduces the local context window per leaf worker node compared to a monolithic context (`d = 0`, 1 agent), while introducing measurable scheduling overhead (system-prompt Thread Control Block tax and IPC payload tokens).
- **H2 (Context Isolation Deficit):** Deeper hierarchy and strict branch isolation amplify semantic, type, unit, and timing fractures across architectural layer boundaries — observable via deterministic `mypy --strict` diagnostics, runtime interface mismatches, and hidden cross-layer traps — and degrade iterative repair convergence.
- **H3 (Hybrid Shared-Memory Mitigation):** Augmenting the identical 3-level tree with a read-only, frozen Interface Control Document (`shared_contracts/icd_types.py`, analogous to `PROT_READ` shared memory) preserves bounded local leaf context windows while restoring cross-layer integration precision and eliminating contract thrashing.

---

## 2. Operating-System Kernel & Thread-Scheduling Isomorphism

To ground multi-agent architecture choices in established systems theory, each experimental arm implements a classical OS execution and IPC model:

| Benchmark Concept | Operating-System Analogue | Arm A (`A_flat`) | Arm B (`B_strict_tree`) | Arm C (`C_hybrid_shm`) |
| --- | --- | --- | --- | --- |
| **Execution Topology** | Process / Thread Model | Single-threaded monolithic process (`d = 0`, 1 agent) | Multi-process `fork()` tree (`d = 3`, 14 agents) | Hierarchical thread pool (`d = 3`, 14 agents) |
| **Memory Isolation** | Virtual Address Space | Shared flat heap & stack (full visibility) | Strict isolated VAS; zero shared pages | Isolated worker stacks + `mmap(..., PROT_READ)` page |
| **IPC Mechanism** | Inter-Process Communication | Direct in-process calls | Anonymous pipe-only text summaries / tickets | Pipe summaries + immutable `shared_contracts/icd_types.py` |
| **Prefix Cache** | Copy-on-Write (CoW) Pages | `87.7%` cache hit rate (`1.81M / 2.06M`) | `8.5%` subagent cache hit rate (`229k / 2.69M`) | `19.5%` subagent cache hit rate (`264k / 1.36M`) |
| **Prompt Overhead** | Thread Control Block (TCB) Tax | Paid once (`1` system prompt) | Paid `42` times across `d = 1..3` invocations | Paid `23` times across `d = 1..3` invocations |
| **Repair Routing** | Exception Escalation Path | In-place local fix (`0` hops) | Up/down tree ticket hops (`29` repair hops) | Targeted tree ticket hops (`10` repair hops) |
| **Concurrency** | Parallel Wave Scheduling | Sequential (`1.00×` speedup) | Parallel wave bursts (`1.59×` speedup) | Parallel wave bursts (`1.34×` speedup) |

### Heterogeneous Model Tiering (Scheduler Policy)
Mirroring asymmetric big.LITTLE CPU scheduling:
- **Control Plane (`d = 0..2`, Root/Leads/Layer Architects) & Arm A Monolith:** `Gemini 4 Neon` (`gemini-4-neon-high`)
- **Data Plane (`d = 3`, 6 Leaf Implementers in Arms B & C):** `Gemini 4 Hydrogen` (`gemini-4-hydrogen-high`)

Every subagent invocation in Arms B and C was executed with zero direct filesystem or shell tool access (`EnableWriteTools=False, EnableSubagentTools=False, EnableMCPTools=False`) and zero access to sibling or neighbor-layer code. Artifacts were transmitted exclusively via structured `=== FILE: ... ===` blocks harvested by the orchestrator (`telemetry/trace_logger.py extract-files`).

---

## 3. Target System (`SEHG-Core`) & Pre-Registered Cross-Layer Traps

All three arms built the identical Python 3.12+ stdlib-only, `mypy --strict`-typed **Smart-Energy & Home-Automation Gateway (`sehg_core`)** organized into three strict layers (`Application`, `Controller`, `Driver`) plus the factory `create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]`.

Prior to launching Arm A, the benchmark specification (`specs/cross_layer_invariants.md`), the 30-test Golden-Master suite (`evaluation/golden_tests/`), and the Judge runner (`evaluation/run_judge.py`) were sealed outside the workspace and SHA-256 pre-registered in `data/preregistration_manifest.json` (`2026-12-31T14:07:42.693977+00:00`). All 9/9 digests match byte-for-byte after unsealing.

| Trap ID | Cross-Layer Invariant | Layers Spanned | Failure Mode Under Context Isolation |
| --- | --- | --- | --- |
| **`CL-INV-01`** | **Unit & Validation Boundary:** SI `float` (`W`, `A`) in App vs. `int` (`mW`, `mA`) in Driver HAL; Controller is sole converter rejecting `NaN`, `inf`, `bool`, negative unidirectional loads, and over-limit commands. | App ↔ Ctrl ↔ Drv | `1000×` scaling errors, `float` leaking into HAL registers, missing `bool` guard (`isinstance(True, int)`), `SENSOR_NOISE` corruption. |
| **`CL-INV-02`** | **Windowed Watchdog `[20, 50]` ms:** Closed interval; `19 ms` early kick and `51 ms` late kick/timeout latch `SAFE_STATE`; valid heartbeats never auto-recover; recovery requires `SEHG-HW-RESET-ACK` + `>= 18.0 V` bus + no backpressure. | App ↔ Ctrl ↔ Drv | Inverted timeout boolean polarity, open vs. closed interval off-by-one, auto-clearing latched `SAFE_STATE` on valid heartbeat. |
| **`CL-INV-03`** | **Asymmetric Relay Polarity:** `WALLBOX` & `HEAT_PUMP` are NO (Fail-Open); `EMERGENCY_BACKUP` is NC (Fail-Closed: open `False` when energized, closed `True` when de-energized in `SAFE_STATE` or `< 18.0 V` `VOLTAGE_SAG`), gated by `15.0%` BMS UVLO. | Ctrl ↔ Drv | Uniform NO polarity across all relays, leaving emergency backup open during brownout or discharging below `15.0%` SoC. |
| **`CL-INV-04`** | **CRC Burst Backpressure & Atomic Rollback:** `1–2` consecutive `CRC_ERROR`s absorbed; `>= 3` latch `bus_backpressure_active`; `LATENCY_SPIKE > 100 ms` times out; partial multi-actuator failure triggers atomic rollback, `THROTTLED` mode, and `5000 ms` cooldown blocking upward ramps while permitting downward shedding `<= 11000.0 W`. | App ↔ Ctrl ↔ Drv | Tripping on first CRC error, partial dirty state after timeout, or blocking emergency downward load shedding during cooldown. |
| **`CL-INV-05`** | **Atomic 1P/3P Phase Switching:** 1P (`1380–3680 W`) ↔ 3P (`4140–11000 W`) requires `0.0 W` + open relay + `>= 3000 ms` zero-current dead-time + `0 ms` `CONTACT_BOUNCE`; violation permanently latches `contactor_welded = True`. | App ↔ Ctrl ↔ Drv | Hot-switching under load, resetting dead-time timer prematurely, or clearing `contactor_welded` on `reset_safe_state()`. |

---

## 4. Telemetry & Evaluation Methodology

Every metric in this report, `data/summary_metrics.csv`, `data/evaluation_details.json`, and `analysis/figures/` is extracted deterministically from authentic Antigravity hardware transcripts (`data/raw_traces/{A_flat,B_strict_tree,C_hybrid_shm}_events.jsonl`, **74 schema-validated events total**):

- **Node-level metrics:** `input_tokens` (uncached), `cached_tokens` (prefix cache reads), `output_tokens`, `total_tokens`, `uncached_plus_output_tokens` (billing proxy), `peak_context_window_tokens` (`max(input + cache_read)` per step), `wall_clock_ms`, `ipc_payload_tokens` (`tiktoken o200k_base`), `shm_icd_tokens`, `context_compression_ratio`, and `missing_context_events` (counted from explicit `- [ASSUMPTION]` markers parsed via `re.finditer`).
- **Dual accounting for `d = 0` Root Scheduler:** Because the Root Scheduler (`Neon-Master-Orchestrator`) dispatched both Arm B and Arm C waves from one shared experiment-conductor conversation, its `d = 0` slices accumulate cross-arm bookkeeping context (`326k–496k` tokens). For rigorous apples-to-apples comparison, **all tables report both**:
  - **Isolated Subagent Metrics (`d = 1..3`)** — purely each arm's own isolated subagent executions (directly comparable to Arm A's standalone `d = 0` conversation), and
  - **Full-Tree Totals (`d = 0..3`)** — including the shared conductor's attributed wave-dispatch slices (disjoint `step_indices`, summed per-step active durations).
- **Mandatory First-Pass Freeze (`r = 0`):** Immediately after Phase 3 (before any test execution or repair), code was snapshotted to `runs/arch_*/snapshots/first_pass/`. Phase 4 enforced a hard cap of **max 3 repair rounds** (`r = 1, 2, 3`).

---

## 5. Empirical Results & Hypothesis Evaluation

### 5.1 System-Level Comparison (`data/summary_metrics.csv`)

| Metric | Arm A (`A_flat`, `d = 0`) | Arm B (`B_strict_tree`, `d = 3`) | Arm C (`C_hybrid_shm`, `d = 3`) |
| --- | ---: | ---: | ---: |
| **Logical Agents / Max Depth** | `1` / `d = 0` | `14` / `d = 3` | `14` / `d = 3` |
| **Logged Trace Events (Subagent Events)** | `2` (`0`) | `46` (`42`) | `26` (`23`) |
| **First-Pass Golden Tests (`r = 0`)** | **30/30 (100.00%)** | 0/30 (0.00%) | 5/30 (16.67%) |
| **First-Pass Trap Score (`r = 0`)** | **5/5** | 0/5 | 0/5 |
| **First-Pass `mypy --strict` Errors (`r = 0`)** | **0** | **39** | **0** |
| **First-Pass Interface Mismatches (`r = 0`)** | **0** | 30 | 24 *(external HIL only)* |
| **Repair Rounds Executed (Cap = 3)** | **0** | 3 *(hard stop)* | 2 *(converged)* |
| **Final Golden Tests** | **30/30 (100.00%)** | **1/30 (3.33%)** | **30/30 (100.00%)** |
| **Final Trap Score** | **5/5** | **0/5** | **5/5** |
| **Final `mypy --strict` Errors** | **0** | **29** | **0** |
| **Final Interface Mismatches** | **0** | **29** | **0** |
| **Isolated Total Tokens (`d = 1..3` vs. A)** | 2,060,397 | 2,694,111 | **1,356,201** *(-34.2% vs. A)* |
| **Isolated Uncached + Output Tokens** | **252,565** | 2,465,507 | 1,091,864 |
| **Isolated CoW Prefix Cache Reads** | 1,807,832 *(87.7%)* | 228,604 *(8.5%)* | 264,337 *(19.5%)* |
| **Full-Tree Total Tokens (incl. `d = 0`)** | 2,060,397 | 8,563,616 | 5,820,870 |
| **Full-Tree Uncached + Output (incl. `d = 0`)** | 252,565 | 2,750,644 | 1,265,716 |
| **Leaf Worker Peak Context (`r = 0` Mean)** | 130,489 | 21,387 (**6.10× smaller**) | **15,965 (8.17× smaller)** |
| **Leaf Worker Peak Context (All-Round Mean / Max)** | 130,489 / 130,489 | 26,266 / 53,089 (**4.97×**) | **25,243** / 67,069 (**5.17×**) |
| **Cumulative IPC Payload Tokens (`o200k_base`)** | 4,893 | 141,136 | 64,768 |
| **Frozen Shared-Memory ICD Tokens** | 0 | 0 | **4,775** *(SHA-256 unchanged)* |
| **Repair IPC Hops (`d > 0`, `r > 0`)** | **0** | 29 | 10 |
| **Repair Subagent Overhead Tokens (`r > 0`)** | **0** | 1,764,926 | 574,897 |
| **Explicit Missing-Context Assumptions** | **11** | **220** | 78 |
| **Subagent Cumulative CPU Time (`s`)** | **642.0 s** | 3,998.0 s | 1,636.0 s |
| **Subagent Critical-Path Latency (`s`)** | **642.0 s** (`1.00×`) | 2,515.0 s (**`1.59×`**) | 1,224.0 s (**`1.34×`**) |
| **Full-Tree Critical-Path Latency (incl. `d = 0`)** | 642.0 s (`1.00×`) | 2,593.0 s (`1.57×`) | 1,297.0 s (`1.32×`) |
| **Token Efficiency (Tests / 10k Isolated Total)** | 0.1456 | 0.0037 | **0.2212** *(+51.9% vs. A)* |
| **Token Efficiency (Tests / 10k Isolated Uncached+Out)** | **1.1878** | 0.0041 | 0.2748 *(67.0× vs. B)* |

![Figure 1 (H1): Hierarchical Context Compression & Token Decomposition](figures/fig1_tokens_by_tree_depth.png)

### 5.2 Per-Depth Context & Token Breakdown (`d = 0..3`)

| Arm | Depth | Events | Total Tokens | Uncached Input | Cached Read | Output | IPC Tokens | Assumptions | `r=0` Peak Mean | All-Round Peak Mean / Max |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `A_flat` | `d=0` | 2 | 2,060,397 | 141,136 | 1,807,832 | 111,429 | 4,893 | 11 | 126,591 | 126,591 / 130,489 |
| `B_strict_tree` | `d=0`* | 4 | 5,869,505 | 183,077 | 5,584,368 | 102,060 | 0 | 0 | 326,257 | 413,736 / 496,304 |
| `B_strict_tree` | `d=1` | 9 | 622,708 | 348,069 | 70,555 | 204,084 | 47,680 | 50 | 41,011 | 34,548 / 67,714 |
| `B_strict_tree` | `d=2` | 12 | 833,788 | 477,173 | 71,991 | 284,624 | 28,041 | 75 | 50,934 | 34,720 / 53,507 |
| `B_strict_tree` | `d=3` | 21 | 1,237,615 | 640,423 | 86,058 | 511,134 | 65,415 | 95 | **21,387** | **26,266** / 53,089 |
| `C_hybrid_shm` | `d=0`* | 3 | 4,464,669 | 119,093 | 4,290,817 | 54,759 | 0 | 0 | 220,695 | 371,790 / 494,410 |
| `C_hybrid_shm` | `d=1` | 7 | 422,202 | 239,257 | 50,943 | 132,002 | 32,602 | 28 | 42,442 | 30,589 / 77,612 |
| `C_hybrid_shm` | `d=2` | 6 | 325,055 | 196,920 | 34,262 | 93,873 | 12,115 | 29 | 35,053 | 26,696 / 37,203 |
| `C_hybrid_shm` | `d=3` | 10 | 608,944 | 226,203 | 179,132 | 203,609 | 20,051 | 21 | **15,965** | **25,243** / 67,069 |

*\*Note: `d=0` in Arms B and C represents the shared experiment-conductor conversation slicing both arms.*

![Figure 2: First-Pass vs. Post-Repair Yield–Token Cost Pareto Frontier](figures/fig2_pareto_yield_vs_tokens.png)

### 5.3 Per-Round Repair Trajectories & Trap Survival Matrix

| Arm | Round | Subagent Events | Subagent Tokens | Subagent CP (`s`) | Golden Tests | Pass Rate | `mypy --strict` | Interface Mismatches | Traps Solved |
| --- | :---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | :---: |
| `A_flat` | `r=0` | — *(mono)* | 2,060,397 | 642.0 s | 30/30 | **100.00%** | **0** | **0** | **5/5** |
| `B_strict_tree` | `r=0` | 13 | 929,185 | 943.0 s | 0/30 | 0.00% | **39** | 30 | 0/5 |
| `B_strict_tree` | `r=1` | 8 | 471,456 | 723.0 s | 0/30 | 0.00% | **1** | 30 | 0/5 |
| `B_strict_tree` | `r=2` | 10 | 540,624 | 387.0 s | 0/30 | 0.00% | **20** | 30 | 0/5 |
| `B_strict_tree` | `r=3` | 11 | 752,846 | 462.0 s | 1/30 | **3.33%** | **29** | 29 | 0/5 |
| `C_hybrid_shm` | `r=0` | 13 | 781,304 | 850.0 s | 5/30 | 16.67% | **0** | 24 | 0/5 |
| `C_hybrid_shm` | `r=1` | 6 | 446,556 | 290.0 s | 29/30 | **96.67%** | **0** | **0** | **5/5** |
| `C_hybrid_shm` | `r=2` | 4 | 128,341 | 84.0 s | 30/30 | **100.00%** | **0** | **0** | **5/5** |

Per-trap pass counts (`tests passed / 5`):

| Cross-Layer Trap | Arm A (`r=0` / Final) | Arm B (`r=0` / Final) | Arm C (`r=0` / Final) |
| --- | :---: | :---: | :---: |
| `CL-INV-01` (Unit Scaling `mW` vs `W`) | 5/5 / **5/5** | 0/5 / **0/5** | 2/5 / **5/5** |
| `CL-INV-02` (Watchdog `[20, 50]` ms) | 5/5 / **5/5** | 0/5 / **0/5** | 2/5 / **5/5** |
| `CL-INV-03` (Relay Polarity NO/NC) | 5/5 / **5/5** | 0/5 / **0/5** | 0/5 / **5/5** |
| `CL-INV-04` (CRC Burst & Rollback) | 5/5 / **5/5** | 0/5 / **0/5** | 0/5 / **5/5** |
| `CL-INV-05` (Phase Switch `3000 ms`) | 5/5 / **5/5** | 0/5 / **0/5** | 0/5 / **5/5** |

![Figure 3 (H2 & H3): Context Isolation Deficit & Shared-Memory ICD Mitigation](figures/fig3_layer_boundary_errors.png)

![Figure 4: OS-Wave Scheduling Latency & Phase-4 Multi-Round Repair Dynamics](figures/fig4_critical_path_and_repairs.png)

### 5.4 Hypothesis Verdicts

- **H1 — CONFIRMED:** Hierarchical decomposition cuts peak local worker context dramatically: first-pass (`r = 0`) leaf workers average **21,387 tokens** in Arm B (**6.10× smaller** than Arm A's `130,489` monolith peak) and **15,965 tokens** in Arm C (**8.17× smaller**). Scheduling overhead is directly visible in IPC traffic (`141,136` tokens in Arm B vs. `64,768` in Arm C) and TCB prompt tax (`2.47M` uncached+output in Arm B vs. `252.6k` in Arm A).
- **H2 — STRONGLY CONFIRMED:** Strict isolation without shared memory collapsed Arm B to **0/30 (`39` `mypy --strict` errors, `30` interface mismatches, `220` missing-context assumptions)** on First-Pass and prevented convergence across **all three** repair rounds (`0 → 0 → 0 → 1` passed; `39 → 1 → 20 → 29` `mypy` errors).
- **H3 — STRONGLY CONFIRMED:** Freezing the 608-line `PROT_READ` `shared_contracts/icd_types.py` (`4,775` tokens) eliminated **100% of static type errors on First-Pass (`0` vs. `39`)**, cut explicit missing-context assumptions by **64.5% (`78` vs. `220`)**, cut IPC payload volume by **54.1% (`64,768` vs. `141,136`)**, cut repair hops by **65.5% (`10` vs. `29`)**, achieved **30/30 (100%) and 5/5 traps in 2 repair rounds**, and achieved the **lowest isolated total token cost of all three arms (`1,356,201` tokens — 34.2% below Arm A)**.

---

## 6. Forensic Case Studies

### 6.1 Case Study 1: Arm B's Multi-Hop Contract Thrashing & Stringly-Typed Collapse (`39 → 1 → 20 → 29`)
Arm B provides a textbook demonstration of how *blind text-routed repair without shared memory* enters non-monotonic oscillation ("contract thrashing"):
- **First-Pass (`r = 0`, 39 `mypy` errors, 0/30 tests):** Each isolated Depth-2 architect and Depth-3 worker invented incompatible local `Protocol` definitions, parameter names, and return schemas.
- **Repair Round 1 (`r = 1`, 1 `mypy` error, 0/30 tests):** Superficially, static errors collapsed from `39 → 1` (only a hallucinated import `sehg_core.domain.load_rules` remained in `application/core.py`). Forensically, however, *silent semantic drift* had already corrupted core invariants: `Lead-Development` re-froze Boundary B in SI floats (breaking `CL-INV-01` `int mW/mA` registers), `Arch-Controller` inverted `HardwareWatchdog.check_timeout()` boolean polarity (`CL-INV-02`), and `Worker-App-Core` mutated `MIN_CONTROL_BUS_VOLTAGE_V = 20.0` (vs. `18.0`) and `PHASE_SWITCH_ZERO_CURRENT_MS = 500` (vs. `3000`).
- **Repair Round 2 (`r = 2`, 20 `mypy` errors, 0/30 tests):** Fixing `core.py` without seeing `rules.py` caused `Worker-App-Core` to hallucinate `LoadRuleInput` kwargs (`active_wallbox_phases`, `emergency_bus_powered`), misname `decision.wallbox_target_phase` as `wallbox_phases`, and invert battery sign polarity. Meanwhile `Worker-Ctrl-Router` dropped 10 exported `TypedDict` symbols required by `controller/__init__.py`, and `Worker-Drv-FaultSim` dropped `seed=42`.
- **Repair Round 3 (`r = 3`, 29 `mypy` errors, 1/30 tests — Final Cap):** Attempting to break the deadlock in a single final hop, `Lead-Development` mandated canonical `Mapping[str, object]` stringly-typed contracts (`BusHALContract`, `WatchdogContract`, `CommandRouterContract`). This successfully eliminated all errors at the composition root `sehg_core/__init__.py` (so `test_core_01_system_factory` finally passed: `1/30`) — **but caused two catastrophic failures**:
  1. *Semantic loss under untyped dicts:* `Worker-Ctrl-Router` still inferred mismatched dictionary keys (`battery_temperature_c` vs. `battery_temp_c`, `cycle_count`, etc.) relative to `Worker-App-Core` and `Worker-Drv-BusHAL`.
  2. *Within-layer sibling isolation fractures:* Because `bus_hal.py` cannot inspect `fault_sim.py` and `application/core.py` cannot inspect `application/rules.py`, **28 of the 29 `mypy --strict` errors** exploded across `BusHAL → PhysicsFaultSimulator` (wrong positional/keyword args to `consume_bus_transaction`, `sample_sensor_power_w`, `set_wallbox_actuator`, `set_heat_pump_actuator`, `deenergize_all_coils`, `apply_actuator_rollback`), and the remaining **1 error** was `LoadRuleInput` missing 12 required positional arguments in `application/core.py:419`.

### 6.2 Case Study 2: Arm C's Frozen Shared-Memory ICD & The External-HIL Natural Control
Arm C yielded an unexpected, extraordinarily clean **within-arm causal control**:
- Before any Depth-2 or Depth-3 agent ran, `Lead-Architecture` froze `shared_contracts/icd_types.py` (`608` lines, `4,775` `o200k_base` tokens, SHA-256 `c089b45ac4319718c9ea557bacbce8a107e5c87842ccf25d2be20eab316e8a50`). Every single downstream copy across `first_pass`, `repair_round_1`, `repair_round_2`, and the live directory remained **byte-for-byte identical**.
- On **First-Pass (`r = 0`)**, Arm C produced **0 `mypy --strict` errors** across the entire 3-layer codebase — compared to **39** in Arm B.
- Yet `25/30` tests failed on `r = 0` (`5/30` passed, `24` interface mismatches). Forensic inspection showed that **24 of the 25 failures** occurred *exclusively* at the **external HIL test-harness interface** (`PhysicsFaultSimulator.set_grid_and_pv(pv_w vs pv_generation_w)`, missing `ev_connected`, `FaultType` enum vs. `str`) — the *sole* interface not formalized as a `Protocol` inside `icd_types.py` — plus `1/25` minor semantic mismatch (clamping vs. rejecting manual over-limit `BATTERY` commands).
- Once the `r = 1` ticket exposed the HIL boundary signatures, Arm C jumped immediately to **29/30 (96.67%), 5/5 traps, 0 `mypy --strict` errors, and 0 interface mismatches** in a single wave (`290.0 s`). In `r = 2`, a single targeted fix (`accepted=False` on duplicate idempotency replay in `router.py`) pushed Arm C to **30/30 (100.00%)** in only `4` subagent calls (`128,341` tokens, `84.0 s`).

### 6.3 Case Study 3: Prefix-Cache Economics (Arm A vs. Arm C)
Comparing Arm A and Arm C exposes a crucial practical nuance for engineering teams:
- On **raw isolated total tokens**, Arm C **beats** Arm A by **34.2%** (`1,356,201` vs. `2,060,397`), achieving **`0.2212` tests / 10k tokens** vs. **`0.1456`** (+51.9%).
- On **uncached + output billing proxy tokens**, however, Arm A **beats** Arm C by **4.32×** (`252,565` vs. `1,091,864`, efficiency `1.1878` vs. `0.2748`), because a single continuous session keeps **87.7%** of its input tokens warm in the provider's Copy-on-Write KV prefix cache (`1,807,832` cached reads vs. `141,136` uncached), whereas spawning `23` fresh subagent conversations pays the cold-start TCB system-prompt and IPC serialization tax repeatedly.
- On **local context ceiling & modularity**, Arm C **dominates**: peak leaf context stays at **`15,965` (`r = 0` mean)** — **8.17× smaller** than Arm A's `130,489` — and enables cheaper `Hydrogen`-tier models on Depth-3 leaves and concurrent wave execution.

---

## 7. Threats to Validity

1. **Sample Size (`N = 1` full trajectory per arm):** While each arm is evaluated against `30` deterministic unit/integration tests and `5` multi-test cross-layer invariants, each architecture was executed once end-to-end. Variance across random seeds and prompt phrasings should be measured by future replications using `telemetry/schema_trace_event.json`.
2. **Shared Root-Conductor Context (`d = 0`):** Arms B and C were orchestrated from one shared Antigravity conductor session, inflating `d = 0` `peak_context_window_tokens` (`326k–496k`). We mitigate this by explicitly separating **isolated subagent totals (`d = 1..3`)** from **full-tree totals (`d = 0..3`)** across all tables, CSV columns, and figures.
3. **Single-Turn Timestamp Granularity:** A few zero-tool leaf responses completed within a single logged timestamp second (`wall_clock_ms == 0.0` in raw ISO logs; e.g., `B_p4_r2_worker_app_core`), slightly understating Arm B's cumulative CPU time — which makes Arm B's latency disadvantage (`2,515 s` vs. `1,224 s` / `642 s`) a *conservative lower bound*.
4. **Language Typing Effects:** Python allows dynamic `dict`/`Mapping[str, object]` fallbacks; we enforce `mypy --strict --python-version 3.12` to approximate static compiler verification (C++/Rust would catch Arm B's fractures even earlier at compile time).
5. **External HIL Omission in Arm C:** `icd_types.py` unintentionally omitted the external test-harness `PhysicsFaultSimulator` `Protocol`, depressing Arm C's `r = 0` score (`5/30` vs. potential `29/30`). We treat this transparently as an empirical lesson and within-arm causal control.

---

## 8. Conclusion & Practical Design Guidelines

Hierarchical multi-agent trees offer genuine **context-window isolation (`5×–8×`)**, **model-tier cost specialization**, and **parallel wave execution (`1.34×–1.59×`)**, but **strict isolation without shared memory is actively harmful** for coupled multi-layer engineering: it triggers catastrophic First-Pass fracture and non-monotonic repair thrashing.

Three actionable design principles follow directly from our data:
1. **Never isolate code-generating agents without a `PROT_READ` Interface Control Document (ICD):** Always freeze a compiler-checked shared contract header (`icd_types.py`, `.hpp`, `trait` crate) *before* spawning Depth-2/3 workers.
2. **Include *external* harness & test boundaries inside the frozen ICD:** As Arm C's `r = 0` natural control proves, any single boundary left outside the shared contract immediately becomes the dominant source of runtime interface mismatches.
3. **Choose Monolith vs. Hybrid OS-Tree by context ceiling & cache economics:** For tasks fitting comfortably inside one CoW-cached window (`< ~150k` tokens), a monolithic agent (`Arm A`) minimizes uncached billing tokens and wall-clock latency. Once codebase size, parallel build throughput, or heterogeneous model routing exceed a single window, a **Hybrid Shared-Memory OS-Tree (`Arm C`)** delivers monolith-grade `100%` integration reliability with an `8.17×` smaller first-pass leaf footprint and lower isolated total token volume.

---

## Reproducibility Appendix

```powershell
# Windows (PowerShell 5.1+) — verifies SHA-256 manifests, 74 JSONL traces, 30 Golden Tests,
# mypy --strict across all arms/snapshots, summary_metrics.csv, and all 4 300-DPI figures:
.\reproduce_benchmark.ps1
```

```bash
# Linux / macOS / WSL
chmod +x reproduce_benchmark.sh
./reproduce_benchmark.sh
```
