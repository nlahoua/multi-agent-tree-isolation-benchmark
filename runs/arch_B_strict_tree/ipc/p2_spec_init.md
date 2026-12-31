# SEHG-Core Package Wiring Specification (`sehg_core/__init__.py`)

**Scope:** `sehg_core/__init__.py`
**Runtime & Typing:** Python 3.12+, stdlib only, `mypy --strict` zero errors.

## 1. Exports
- `__all__ = ["create_sehg_system", "SEHGGateway", "PhysicsFaultSimulator"]`

## 2. Imports
- `from sehg_core.application.core import SEHGGateway`
- `from sehg_core.controller.router import CommandRouter`
- `from sehg_core.controller.watchdog import HardwareWatchdog`
- `from sehg_core.driver.bus_hal import BusHAL`
- `from sehg_core.driver.fault_sim import PhysicsFaultSimulator`

## 3. Factory Function
```python
def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
```
Wiring order:
1. `sim = PhysicsFaultSimulator(seed=seed)`
2. `hal = BusHAL(sim)`
3. `watchdog = HardwareWatchdog()`
4. `router = CommandRouter(hal=hal, watchdog=watchdog)`
5. `gateway = SEHGGateway(router=router)`
6. `return gateway, sim`
