"""Oberflächen: Seiten laden, Verlauf für die Diagramme, Bausteine der Leitstelle vorhanden."""

import re
import sys
from pathlib import Path

from virtualcompany.master.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_pages_load_and_reference_existing_static_files(world):
    client = create_app(world).test_client()
    firm = world.config.firms[0].id
    city = world.config.cities[0].id
    for url in ("/", f"/firma/{firm}", f"/stadt/{city}", "/firma/1", "/stadt/1"):
        r = client.get(url)
        assert r.status_code == 200, url
        html = r.get_data(as_text=True)
        assert 'lang="de"' in html
        for src in re.findall(r'(?:src|href)="(/static/[^"]+)"', html):
            assert client.get(src).status_code == 200, src
    assert client.get("/firma/999").status_code == 404


def test_dashboard_has_all_tabs(world):
    html = create_app(world).test_client().get("/").get_data(as_text=True)
    for tab in ("uebersicht", "rechner", "firmen", "markt", "arbeit", "ereignisse", "spielstaende", "warnungen", "logs"):
        assert f'id="panel-{tab}"' in html and f'data-tab="{tab}"' in html


def test_view_contains_history(world):
    client = create_app(world).test_client()
    firm = world.config.firms[0]
    for _ in range(5):
        world.step()
    v = client.get(f"/api/view/firm/{firm.id}").get_json()
    h = v["history"]
    assert h["ticks"] == [1, 2, 3, 4, 5]
    assert len(h["balance"]) == 5 and len(h["revenue"]) == 5
    assert v["products"], "Firma ohne Produkte"
    for g in v["products"]:
        assert len(h["prices"][g]) == 5 and len(h["sales"][g]) == 5
    assert v["minutes_per_tick"] == world.config.minutes_per_tick
    assert isinstance(v["market"], list)
    city = world.config.cities[0]
    c = client.get(f"/api/view/city/{city.id}").get_json()["history"]
    assert len(c["balance"]) == 5 and len(c["treasury"]) == 5


def test_history_is_bounded(world):
    world.history.length = 3
    world.history._points.clear()
    for _ in range(6):
        world.step()
    assert world.history.series(world.config.firms[0].id)["ticks"] == [4, 5, 6]


def test_mock_server_builds(world):
    """Die Attrappe für die noch fehlenden Backend-Felder liefert die vereinbarte Form."""
    sys.path.insert(0, str(ROOT / "tests"))
    from ui_mock_server import mock_extras
    client = mock_extras(world, "lobby").test_client()
    s = client.get("/api/state").get_json()
    assert s["phase"] == "lobby"
    assert {"machine", "hardware", "status", "node"} <= set(s["machines"][0])
    assert {"last_tick", "interval_minutes", "pending"} <= set(s["checkpoint"])
    assert client.post("/api/warnings/w1/dismiss").get_json()["ok"]
