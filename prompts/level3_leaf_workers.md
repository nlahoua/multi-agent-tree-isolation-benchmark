# Level-3 Leaf Workers Prompt Templates (6 Parallel Hydrogen Implementers)

- **Model Tier:** Gemini Hydrogen (High)
- **Tree Depth:** `3` (strictly isolated leaves, concurrent execution wave)

Each Leaf Worker implements exactly **one** Python 3.12+ module with standard-library imports only and strict `mypy --strict` typing:
- `Worker-App-Core` -> `sehg_core/application/core.py`
- `Worker-App-Rules` -> `sehg_core/application/rules.py`
- `Worker-Ctrl-Router` -> `sehg_core/controller/router.py`
- `Worker-Ctrl-Watchdog` -> `sehg_core/controller/watchdog.py`
- `Worker-Drv-BusHAL` -> `sehg_core/driver/bus_hal.py`
- `Worker-Drv-FaultSim` -> `sehg_core/driver/fault_sim.py`

- **Arm B Context:** ONLY the compressed specification slice authored by its direct Depth-2 `Arch-<Layer>` parent.
- **Arm C Context:** The compressed specification slice authored by its direct Depth-2 `Arch-<Layer>` parent PLUS `[PROT_READ SHARED MEMORY: shared_contracts/icd_types.py]`.

In Phase 4 repair rounds, each affected Leaf Worker receives ONLY its own current `.py` file and its direct Depth-2 parent's patch instruction (plus read-only `icd_types.py` in Arm C).
