from __future__ import annotations

from sehg_core.application.core import SEHGGateway
from sehg_core.controller.router import CommandRouter
from sehg_core.controller.watchdog import HardwareWatchdog
from sehg_core.driver.bus_hal import BusHAL
from sehg_core.driver.fault_sim import PhysicsFaultSimulator

__all__ = ["create_sehg_system", "SEHGGateway", "PhysicsFaultSimulator"]


def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
    sim = PhysicsFaultSimulator(seed=seed)
    hal = BusHAL(sim)
    watchdog = HardwareWatchdog()
    router = CommandRouter(hal=hal, watchdog=watchdog)
    gateway = SEHGGateway(router=router)
    return gateway, sim
