from __future__ import annotations

import os
from pathlib import Path

import pytest

from virtualcompany.common.config import load_config
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.ledger import SYSTEM_BANK, Ledger

ROOT = Path(__file__).resolve().parents[1]


def pytest_collection_modifyitems(config, items):
    """Tests mit Marker 'slow' laufen nur mit RUN_SLOW=1 (z. B. der Cluster-Lauf mit echten Prozessen)."""
    if os.environ.get("RUN_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="langsam: nur mit RUN_SLOW=1")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def config():
    return load_config(ROOT / "config" / "welt.toml")


@pytest.fixture
def ledger():
    led = Ledger(":memory:")
    led.ensure_account(SYSTEM_BANK, "Zentralbank", "system", allow_negative=True)
    for acc in ("a", "b"):
        led.ensure_account(acc, acc.upper(), "firm")
        led.transfer(SYSTEM_BANK, acc, 10_000)
    yield led
    led.close()


@pytest.fixture
def broker():
    return MemoryBroker()


@pytest.fixture
def world(config, broker, tmp_path):
    w = build_world(config, db_path=str(tmp_path / "welt.sqlite"), broker=broker)
    yield w
    w.ledger.close()
