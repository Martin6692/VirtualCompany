"""Ende-zu-Ende: echter Master, 7 Clients als getrennte Prozesse, echtes redis-server (langsam, nur mit RUN_SLOW=1).

    RUN_SLOW=1 PYTHONPATH=. python -m pytest -q tests/test_e2e_cluster.py -s

Dasselbe als Skript mit frei wählbarer Dauer (z. B. 10 Echtminuten): scripts/e2e_cluster.py
"""

import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(shutil.which("redis-server") is None, reason="redis-server nicht installiert")]


def _load_script():
    spec = importlib.util.spec_from_file_location("e2e_cluster", ROOT / "scripts" / "e2e_cluster.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cluster_end_to_end(tmp_path):
    e2e = _load_script()
    ok, cluster = e2e.run_e2e(minutes=2.5, tps=5.0, workdir=str(tmp_path / "e2e"), keep=True,
                              checkpoint_minutes=0.75, event_minutes=2.0, log=print)
    failed = [(n, d) for n, passed, d in cluster.results if not passed]
    assert not failed, failed
    assert len(cluster.results) >= 30
