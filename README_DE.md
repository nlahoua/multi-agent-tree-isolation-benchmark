<div align="center">

# SEHG-Core — Hierarchische Kontext-Isolation & OS-Thread-Scheduling im Multi-Agenten-Software-Engineering

**Vorregistrierter Open-Science-Benchmark zum empirischen Vergleich von monolithischer Ausführung (`d=0`, 1 Agent), strikt isolierten 3-stufigen Divide-and-Conquer-Agentenbäumen (`d=3`, 14 Agenten) und einem hybriden OS-Baum mit schreibgeschütztem `PROT_READ`-Shared-Memory-ICD (`d=3`, 14 Agenten + eingefrorene `icd_types.py`) anhand eines deterministischen 3-Schichten-Smart-Energy-Gateways (`SEHG-Core`).**

[![CI](https://img.shields.io/github/actions/workflow/status/nlahoua/multi-agent-tree-isolation-benchmark/ci.yml?branch=main&style=flat-square&label=CI)](.github/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B%20Stdlib%20Target-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Typing: mypy --strict](https://img.shields.io/badge/Typing-mypy%20--strict-10B981?style=flat-square)](evaluation/run_judge.py)
[![Golden Tests](https://img.shields.io/badge/Golden%20Suite-30%20vorregistrierte%20Tests-009E73?style=flat-square)](evaluation/golden_tests/)
[![SHA-256 Sealed](https://img.shields.io/badge/SHA--256-9%2F9%20Sealed%20%C2%B7%204%2F4%20ICD-F59E0B?style=flat-square)](data/preregistration_manifest.json)
[![Raw Traces](https://img.shields.io/badge/Traces-74%20Validierte%20JSONL-A78BFA?style=flat-square)](data/raw_traces/)
[![Live 3D UI](https://img.shields.io/badge/Live%203D%20UI-GitHub%20Pages%20Observatory-0EA5E9?style=flat-square&logo=github)](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)
[![License](https://img.shields.io/badge/License-MIT%20%7C%20CC--BY--4.0-64748B?style=flat-square)](LICENSE)

**[Live-3D-Observatorium (GitHub Pages)](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)** · *English Repository Page: [README.md](README.md) · Vollständiger wissenschaftlicher Bericht: [analysis/PAPER_REPORT.md](analysis/PAPER_REPORT.md) · Metriken-CSV: [data/summary_metrics.csv](data/summary_metrics.csv)*

</div>

> **Grundprinzip — *Fehlerbilder offenlegen statt kaschieren.***  
> Jeder reale Fehlschlag, jede un-vertragsgesicherte Grenze und jeder Kosten-Trade-off ist unverändert mit Raw-Trace-Beleg dokumentiert: **Arm B** brach unter strikter Zweigisolation ein und geriet in nicht-monotones Vertrags-Thrashing (**`39 → 1 → 20 → 29` `mypy --strict`-Fehler**, Endstand **`1/30`**); **Arm C** eliminierte 100 % aller statischen Typfehler bereits im First-Pass (`0` vs. `39`), während die einzige externe HIL-Auslassung (`PhysicsFaultSimulator` außerhalb von `icd_types.py`) als natürliche interne Kontrollbedingung wirkte (**`24/25` `r=0`-Fehler** → **`30/30` in `r=2`** bei **`1.356.201` isolierten Tokens**, **`−34,2 %`** gegenüber Arm A); und bei den *ungecachten* Input- plus Output-Tokens blieb der Monolith (**Arm A: `252.565`**) dank `87,7 %` Prefix-Cache-Trefferquote am günstigsten.

---

## Live-3D-Observatorium (Zero-CDN Web-Workbench)

- **Online-Demo (GitHub Pages, ohne Installation):** **[https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)** — zeigt alle vier interaktiven 3D-Visualisierungen, alle **74 JSONL-Traces**, **9/9 + 4/4 SHA-256-Audits**, echte CI-Python-3.12-Ausgaben für alle **11 `pytest`/`mypy`-Ziele**, Arm Bs reale `TypeError`-Fraktur und die `CL-INV-01..05`-Beweise; interaktive Regler und Fehlerinjektion laufen dabei über einen deterministischen clientseitigen JS-Twin.
- **Lokaler Live-Subprozess-Modus (`http://127.0.0.1:8765`):** `.\start_dashboard.ps1` / `./start_dashboard.sh` führt den **unveränderten generierten Quellcode** live in isolierten Python-3.12-OS-Subprozessen ([`ui/arm_worker.py`](ui/arm_worker.py)) aus.

Das lokale Web-Observatorium ([`ui/live_dashboard.py`](ui/live_dashboard.py), [`ui/arm_worker.py`](ui/arm_worker.py), [`ui/static/viz3d.js`](ui/static/viz3d.js)):

| Tab 1 · 3D-Architekturstapel & `CL-INV-01` (Arm C) | Tab 1 · Live-Fraktur-Demo an Boundary B (Arm B) |
| :---: | :---: |
| ![Tab 1 3D Architecture Stack Arm C](docs/assets/ui_tab1_3d_architecture_arm_c.png) | ![Tab 1 Arm B Fracture Demo](docs/assets/ui_tab1_arm_b_fracture.png) |
| **Tab 2 · Live Golden-Master Runner (30 Tests + `mypy`)** | **Tab 3 · 3D-Agentenbaum, `PROT_READ` SHM & 3D-Pareto** |
| ![Tab 2 Live Golden-Master Verification](docs/assets/ui_tab2_golden_judge.png) | ![Tab 3 3D Agent Tree and Pareto Space](docs/assets/ui_tab3_3d_tree_pareto.png) |

---

## Kernergebnisse im Überblick (`data/summary_metrics.csv`)

Alle Kennzahlen stammen aus **74 schema-validierten JSONL-Hardware-Traces** (`data/raw_traces/*.jsonl`) und wurden deterministisch gegen **30 vorregistrierte Golden-Tests + `mypy --strict`** geprüft (Pre-Registration SHA-256 **9/9** verifiziert, Arm-C-ICD **4/4** byte-identisch):

| Metrik | Arm A (`A_flat`, `d=0`, `1` Agent) | Arm B (`B_strict_tree`, `d=3`, `14` Agenten) | Arm C (`C_hybrid_shm`, `d=3`, `14` Agenten) |
| :--- | ---: | ---: | ---: |
| **First-Pass Golden-Tests (`r=0`)** | **30/30 (100,00 %)** | 0/30 (0,00 %) | 5/30 (16,67 %)\* |
| **First-Pass `mypy --strict` (`r=0`)** | **0** | 39 | **0** |
| **Reparaturrunden (Limit = 3)** | **0** | 3 *(Abbruch)* | 2 *(konvergiert)* |
| **Endstand Tests / Fallen gelöst** | **30/30 (100,00 %) · 5/5** | **1/30 (3,33 %) · 0/5** | **30/30 (100,00 %) · 5/5** |
| **Endstand `mypy --strict` / Interface-Brüche** | **0 / 0** | 29 / 29 | **0 / 0** |
| **Leaf `r=0` Peak-Kontext (vs. Monolith)** | 130.489 (`1,00×`) | 21.387 (`6,10×`) | **15.965 (`8,17×`)** |
| **Isolierte Gesamt-Tokens (`d=1..3` vs. A)** | 2.060.397 | 2.694.111 | **1.356.201** *(−34,2 % vs. A)* |
| **Isoliert Uncached + Output (Kosten-Proxy)** | **252.565** *(87,7 % gecacht)* | 2.465.507 *(8,5 % gecacht)* | 1.091.864 *(19,5 % gecacht)* |
| **Gesamtbaum inkl. gemeinsamem `d=0`-Leiter** | 2.060.397 | 8.563.616 | 5.820.870 |
| **IPC-Payload-Tokens (`o200k_base`)** | 4.893 | 141.136 | 64.768 |
| **Eingefrorene Shared-Memory-ICD** | 0 | 0 | **4.775** *(SHA-256 unverändert)* |
| **Reparatur-Hops (`d>0`, `r>0`)** | **0** | 29 | 10 |
| **Offene Annahmen (`[ASSUMPTION]`)** | **11** | 220 | 78 |
| **Subagent Critical Path (Speedup)** | **642,0 s** (`1,00×`) | 2.515,0 s (`1,59×`) | 1.224,0 s (`1,34×`) |

*\*24 von 25 First-Pass-Fehlschlägen in Arm C betrafen ausschließlich die einzige externe HIL-Test-Schnittstelle (`PhysicsFaultSimulator`), die nicht in `icd_types.py` eingefroren war — eine natürliche interne Kontrollbedingung.*

---

## Einordnung der drei Forschungshypothesen

- **H1 (Token-Skalierung & Scope-Reduktion) — Bestätigt:** Die 3-Ebenen-Hierarchie reduziert die lokale Kontextfenstergröße pro `Hydrogen`-Leaf-Worker im First-Pass (`r=0`) um **6,10× (Arm B: 21.387)** bzw. **8,17× (Arm C: 15.965)** gegenüber dem Monolithen (**Arm A: 130.489**). Gleichzeitig entsteht messbarer Scheduling-Overhead durch System-Prompts (TCB-Steuer) und IPC-Nachrichten (`141.136` Tokens in Arm B vs. `64.768` in Arm C).
- **H2 (Context Isolation Deficit) — Bestätigt:** Strikt isolierte Zweige ohne gemeinsamen Schnittstellenvertrag führten in **Arm B** zum Totalausfall im ersten Wurf (**0/30 Tests, 39 `mypy --strict`-Fehler, 30 Interface-Brüche**) und zu **nicht-monotonem Vertrags-Thrashing (`39 → 1 → 20 → 29`)** über `r=0..3` mit **220 Annahmen** und **29 Reparatur-Hops**.
- **H3 (Hybrid Shared-Memory Mitigation) — Bestätigt:** Das Einfrieren einer 608-zeiligen, schreibgeschützten `shared_contracts/icd_types.py` (`4.775` Tokens) in **Arm C** eliminierte **100 % aller statischen Typfehler im First-Pass (`0` vs. `39`)**, halbierte die Annahmen (`78` vs. `220`), konvergierte monoton über 2 Reparaturrunden auf **30/30 (100,0 %, 5/5 Fallen, 0 `mypy`-Fehler)** und erreichte den **niedrigsten isolierten Gesamttokenverbrauch (`1.356.201`, −34,2 % unter Arm A)**.

---

## Die 5 vorregistrierten Cross-Layer-Fallen (`CL-INV-01`–`CL-INV-05`)

1. **`CL-INV-01` (Einheiten & Validierung):** `W`/`A`-Floats in der App vs. ganzzahlige `mW`/`mA`-Register im Driver-HAL; Controller ist einzige Konvertierungs- und Validierungsgrenze (Ablehnung von `NaN`/`inf`/`bool`/negativen Lasten).
2. **`CL-INV-02` (Fenster-Watchdog `[20, 50]` ms):** `19 ms` zu früh oder `51 ms` zu spät verriegeln `SAFE_STATE`; Recovery nur mit `SEHG-HW-RESET-ACK`, `≥ 18,0 V` Steuerspannung und ohne Bus-Backpressure.
3. **`CL-INV-03` (Asymmetrische Relais-Polarität):** `WALLBOX` & `HEAT_PUMP` = NO (Fail-Open); `EMERGENCY_BACKUP` = NC (Fail-Closed bei Spannungsausfall/`< 18,0 V` Brownout), begrenzt durch `15,0 %` BMS-UVLO.
4. **`CL-INV-04` (CRC-Backpressure & Rollback):** `1–2` CRC-Fehler werden toleriert; `≥ 3` aktivieren Backpressure + `5000 ms` Cooldown (Aufwärtsrampen blockiert, Abwärts-Lastabwurf `≤ 11000 W` erlaubt); `LATENCY_SPIKE > 100 ms` erzwingt atomaren Rollback.
5. **`CL-INV-05` (Atomare 1P/3P-Phasenumschaltung):** Erfordert `0,0 W`, offenes Relais, `≥ 3000 ms` Stromlos-Totzeit und `0 ms` Kontaktprellen — andernfalls permanentes `contactor_welded = True`.

---

## Schnellstart (Observatorium & Ein-Klick-Verifikation)

- **Direkt im Browser (GitHub Pages):** **[https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/](https://nlahoua.github.io/multi-agent-tree-isolation-benchmark/)**

```powershell
# Windows (PowerShell 5.1+): Live-3D-Observatorium lokal starten (http://127.0.0.1:8765)
.\start_dashboard.ps1

# Ein-Klick-Verifikation (74 Traces, 9/9 SHA-256, 30 Golden-Tests + mypy --strict, 4 Plots)
powershell -NoProfile -ExecutionPolicy Bypass -File .\reproduce_benchmark.ps1
```

```bash
# Linux / macOS / WSL
chmod +x start_dashboard.sh reproduce_benchmark.sh
./start_dashboard.sh
./reproduce_benchmark.sh
```

---

## Methodische Einordnung & Grenzen der Aussagekraft (Honest Scope)

1. **Stichprobengröße (`N = 1` vollständiger Durchlauf je Arm):** Jeder Arm wurde einmal Ende-zu-Ende gegen `30` deterministische Tests, `5` Invarianten und `74` Trace-Ereignisse gefahren. Das liefert einen klaren mechanistischen Befund, aber **keine** mehrfache Seed-Varianzschätzung (`N = 30`).
2. **Duale Token-Buchhaltung & Prefix-Cache-Ökonomie:** Da Arm B und Arm C über eine gemeinsame `d=0`-Orchestrierungskonversation gesteuert wurden (`326k–496k` Peak), werden **isolierte Subagenten-Summen (`d=1..3`)** und **Gesamtbaum-Summen (`d=0..3`)** konsequent getrennt ausgewiesen. Auf Basis *ungecachter* Input- plus Output-Tokens ist der Monolith (**Arm A: `252.565`**) dank `87,7 %` Prefix-Cache-Hit-Rate um Faktor `4,32×` günstiger als Arm C (`1.091.864`), solange das Projekt in ein einzelnes Kontextfenster passt.
3. **Arm-C-First-Pass (`r=0`):** `icd_types.py` ließ die externe Test-Harness-Klasse `PhysicsFaultSimulator` aus (`24/25` `r=0`-Fehler an genau dieser einen Grenze); die `r=0`-Zahl (`5/30`) wird unverändert dokumentiert.
4. **Deterministischer Software-HIL-Simulator:** `PhysicsFaultSimulator` simuliert Modbus-RTU, CAN-BMS, Brownout, Kontaktprellen und Schützverschweißen deterministisch in reinem Python 3.12+ — es handelt sich **nicht** um physische Leistungselektronik-Hardware.
5. **Zeitstempel-Auflösung & Tokenizer:** Einsekündige Zero-Tool-Leaf-Antworten protokollieren `wall_clock_ms = 0,0` (konservative Untergrenze für Arm B). API-Tokenzahlen stammen direkt aus den Laufzeit-Transkripten; IPC-/ICD-Größen wurden per `tiktoken` (`o200k_base`) bestimmt.

---

## Lizenz & Zitierhinweis

- **Code:** MIT License · **Datensätze, Raw-Traces, Abbildungen & Bericht:** CC-BY-4.0 (siehe [`LICENSE`](LICENSE)).
- Zitiermetadaten: [`CITATION.cff`](CITATION.cff) (BibTeX-Block in [`README.md`](README.md)).
