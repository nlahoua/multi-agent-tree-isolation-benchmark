# Wiring Spec: Package Root (`sehg_core/__init__.py`)
**Target Module:** `sehg_core/__init__.py` (plus empty or re-exporting `__init__.py` in subpackages `sehg_core/application/__init__.py`, `sehg_core/controller/__init__.py`, `sehg_core/driver/__init__.py`, `shared_contracts/__init__.py`).
**Runtime:** Python 3.12+ stdlib only, `mypy --strict` zero errors.

## Exact Exports & Factory Function
```python
from sehg_core.application.core import SEHGGateway
from sehg_core.application.rules import LoadManagementRules
from sehg_core.controller.router import ControllerRouter
from sehg_core.controller.watchdog import WindowedWatchdog
from sehg_core.driver.bus_hal import SimulatedBusHAL
from sehg_core.driver.fault_sim import PhysicsFaultSimulator


def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
    """Assemble and wire a deterministic SEHG-Core gateway and HIL fault simulator."""
    bus_hal = SimulatedBusHAL(seed=seed)
    fault_sim = PhysicsFaultSimulator(bus_hal=bus_hal)
    router = ControllerRouter(bus_hal=bus_hal)
    watchdog = WindowedWatchdog()
    rules = LoadManagementRules()
    gateway = SEHGGateway(router=router, watchdog=watchdog, rules=rules)
    return (gateway, fault_sim)


__all__ = [
    "PhysicsFaultSimulator",
    "SEHGGateway",
    "create_sehg_system",
]
```

## Wiring Invariants
- `SimulatedBusHAL(seed=seed)` is shared by reference between `PhysicsFaultSimulator` (HIL physics/fault injection side) and `ControllerRouter` (control/bus side).
- `SEHGGateway` depends ONLY on `ControllerRouterProtocol`, `WatchdogProtocol`, and `LoadRulesProtocol` — zero direct imports of `driver/` inside `application/`.
- `ControllerRouter` depends ONLY on `BusHALProtocol` — zero direct imports of `PhysicsFaultSimulator` or `application/`.
- Two independent calls `create_sehg_system(seed=42)` produce completely isolated instances with identical deterministic behavior and zero shared global mutable state.
