"""SEHG-Core package root and system composition factory."""

from __future__ import annotations

from sehg_core.application.core import SEHGGateway
from sehg_core.application.rules import LoadManagementRules
from sehg_core.controller.router import ControllerRouter
from sehg_core.controller.watchdog import WindowedWatchdog
from sehg_core.driver.bus_hal import SimulatedBusHAL
from sehg_core.driver.fault_sim import PhysicsFaultSimulator


def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
    bus_hal = SimulatedBusHAL(seed=seed)
    fault_sim = PhysicsFaultSimulator(bus_hal=bus_hal)
    router = ControllerRouter(bus_hal=bus_hal)
    watchdog = WindowedWatchdog()
    rules = LoadManagementRules()
    gateway = SEHGGateway(router=router, watchdog=watchdog, rules=rules)
    return (gateway, fault_sim)


__all__ = ["PhysicsFaultSimulator", "SEHGGateway", "create_sehg_system"]
