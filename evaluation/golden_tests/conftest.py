"""Shared fixtures and HIL helpers for the pre-registered SEHG-Core Golden Master suite."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any

import pytest


def _load_target_package() -> Any:
    target_dir = os.environ.get("SEHG_TARGET_DIR", "")
    if not target_dir:
        raise RuntimeError(
            "SEHG_TARGET_DIR environment variable must point to a run/snapshot directory containing sehg_core/"
        )
    resolved = str(Path(target_dir).resolve())
    if resolved not in sys.path:
        sys.path.insert(0, resolved)
    elif sys.path[0] != resolved:
        sys.path.remove(resolved)
        sys.path.insert(0, resolved)

    # Drop any cached sehg_core / shared_contracts modules so switching targets is airtight
    for mod_name in list(sys.modules.keys()):
        if mod_name == "sehg_core" or mod_name.startswith("sehg_core.") or mod_name == "shared_contracts" or mod_name.startswith("shared_contracts."):
            del sys.modules[mod_name]

    return importlib.import_module("sehg_core")


@pytest.fixture()
def sehg_env() -> tuple[Any, Any]:
    pkg = _load_target_package()
    gw, sim = pkg.create_sehg_system(seed=42)
    return gw, sim


def run_steps(
    gw: Any,
    start_ms: int,
    duration_ms: int,
    *,
    dt_ms: int = 35,
    send_heartbeat: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Advance gateway with deterministic heartbeat ticks inside [20, 50] ms."""
    assert 20 <= dt_ms <= 50, "Helper dt_ms must be inside valid watchdog window [20, 50]"
    t = start_ms
    status = gw.step(t, send_heartbeat=send_heartbeat)
    end_t = start_ms + duration_ms
    while t < end_t:
        nxt = min(t + dt_ms, end_t)
        if nxt - t < 20:
            nxt = t + 20
        t = nxt
        status = gw.step(t, send_heartbeat=send_heartbeat)
    return t, status


def advance_exact(
    gw: Any,
    current_ms: int,
    target_ms: int,
    *,
    dt_ms: int = 40,
    send_heartbeat: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Advance from already-initialized current_ms to >= target_ms in valid watchdog ticks."""
    t = current_ms
    status = gw.get_status()
    while t < target_ms:
        remaining = target_ms - t
        if remaining <= 50 and remaining >= 20:
            t = target_ms
        elif remaining < 20:
            t = t + 20
        else:
            t = t + dt_ms
        status = gw.step(t, send_heartbeat=send_heartbeat)
    return t, status
