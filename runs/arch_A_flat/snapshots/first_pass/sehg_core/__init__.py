"""SEHG-Core: Smart-Energy & Home-Automation Gateway package."""

from __future__ import annotations

from sehg_core.application.core import SEHGGateway
from sehg_core.application.rules import LoadManagementEngine
from sehg_core.controller.router import CommandRouter
from sehg_core.controller.watchdog import HardwareWatchdog
from sehg_core.driver.bus_hal import BusHAL
from sehg_core.driver.fault_sim import PhysicsFaultSimulator


def create_sehg_system(seed: int = 42) -> tuple[SEHGGateway, PhysicsFaultSimulator]:
    """Create a deterministically wired SEHGGateway and PhysicsFaultSimulator pair."""
    simulator = PhysicsFaultSimulator(seed=seed)
    bus_hal = BusHAL(simulator=simulator)
    router = CommandRouter(bus_hal=bus_hal)
    watchdog = HardwareWatchdog()
    rules = LoadManagementEngine()
    gateway = SEHGGateway(router=router, watchdog=watchdog, rules=rules)
    return gateway, simulator


__all__ = [
    "PhysicsFaultSimulator",
    "SEHGGateway",
    "create_sehg_system",
]
