# Level-2 Layer Architects Prompt Templates (`Arch-Application`, `Arch-Controller`, `Arch-Driver`)

- **Model Tier:** Gemini Neon (High)
- **Tree Depth:** `2` (parallel siblings, isolated from one another)

Each Layer Architect receives ONLY its single-layer specification from `Lead-Architecture` (plus read-only `shared_contracts/icd_types.py` in Arm C).
It produces:
1. A compact layer architecture summary (forwarded upward to `Lead-Development`).
2. Two self-contained, compressed **Leaf-Worker Implementation Specifications** — one for each direct Depth-3 child:
   - `Arch-Application` -> `Worker-App-Core` (`sehg_core/application/core.py`) & `Worker-App-Rules` (`sehg_core/application/rules.py`)
   - `Arch-Controller` -> `Worker-Ctrl-Router` (`sehg_core/controller/router.py`) & `Worker-Ctrl-Watchdog` (`sehg_core/controller/watchdog.py`)
   - `Arch-Driver` -> `Worker-Drv-BusHAL` (`sehg_core/driver/bus_hal.py`) & `Worker-Drv-FaultSim` (`sehg_core/driver/fault_sim.py`)

In Phase 4 repair rounds, each affected Layer Architect receives ONLY its own prior layer spec and `Lead-Development`'s layer-scoped defect ticket, and emits targeted patch specifications for its direct Depth-3 Leaf Workers.
