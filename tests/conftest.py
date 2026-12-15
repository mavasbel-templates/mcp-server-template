"""Shared pytest setup.

TEST_TIER=unit|component|live|e2e limits collection to one tier.

Every pytest process gets its own temporary root: mutmut runs many pytest sessions in
parallel, and pytest's shared numbered `pytest-of-<user>` directories and their clean-up
would race between them.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

TIERS = ("unit", "component", "live", "e2e")
_OWNED: list[str] = []


def pytest_configure(config: pytest.Config) -> None:
    if config.option.basetemp is None:
        config.option.basetemp = tempfile.mkdtemp(prefix="pytest-run-")
        _OWNED.append(config.option.basetemp)


def pytest_unconfigure(config: pytest.Config) -> None:
    for path in _OWNED:
        shutil.rmtree(path, ignore_errors=True)


def pytest_ignore_collect(collection_path: Path) -> bool | None:
    tier = os.environ.get("TEST_TIER")
    if tier and collection_path.parent == Path(__file__).parent and collection_path.name in TIERS:
        return collection_path.name != tier
    return None
