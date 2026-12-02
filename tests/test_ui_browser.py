"""Browser-Rauchtest: echter Master mit Beispielwelt, Chromium über Playwright (Node), ohne Netz.

Wird übersprungen, wenn Node, das Playwright-Paket oder ein Browser fehlen.
Geprüft werden alle Reiter der Leitstelle und beide Kiosk-Seiten bei 1280 und 390 px: keine Konsolenfehler,
keine fehlgeschlagenen oder externen Anfragen, kein horizontaler Überlauf, keine Platzhalter (NaN, "noch nicht
verfügbar"); dazu die Aktionen Freigeben, Ablehnen, Umsetzen, Start, Spielstand speichern/laden/löschen,
Warnungen, Ereignis, Leitzins und das Gespräch mit einem Bürger.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tests" / "ui_smoke.js"


def _have_playwright() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    r = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, timeout=30)
    return r.returncode == 0


@pytest.fixture
def demo_server():
    sys.path.insert(0, str(ROOT / "tests"))
    from ui_mock_server import build_demo
    from werkzeug.serving import make_server

    app, world, broker = build_demo("lobby")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    world.stop_loop()
    broker.close()
    world.ledger.close()


def test_browser_smoke(demo_server):
    if not _have_playwright():
        pytest.skip("Node oder Playwright nicht verfügbar")
    r = subprocess.run([shutil.which("node"), str(SCRIPT), demo_server, "--actions"],
                       capture_output=True, text=True, timeout=240)
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    assert lines, f"keine Ausgabe: {r.stdout}\n{r.stderr}"
    result = json.loads(lines[-1])
    if any("Executable doesn't exist" in f or "browserType.launch" in f for f in result["failures"]):
        pytest.skip("kein Browser installiert")
    assert not result["failures"], "\n".join(result["failures"])
    assert result["checks"] > 60
