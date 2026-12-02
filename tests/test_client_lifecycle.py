"""Client: MAC-Identität, Modell vom Master holen, restloses Löschen, Herunterfahren; Ledger-Sicherung."""

import hashlib
import os
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from virtualcompany.client import Client, safe_remove
from virtualcompany.common import messages as m
from virtualcompany.common.identity import mac_address, machine_id, normalize_mac
from virtualcompany.common.intranet import NotIntranetError
from virtualcompany.common.modelstore import ModelCatalog, ModelError, fetch_model, import_model
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.ledger import Ledger


# --- Identität -------------------------------------------------------------------
def make_nic(root: Path, name: str, mac: str, physical=True, up=True):
    d = root / name
    d.mkdir(parents=True)
    (d / "address").write_text(mac + "\n")
    (d / "operstate").write_text("up\n" if up else "down\n")
    if physical:
        (d / "device").mkdir()


def test_mac_address_prefers_the_real_up_network_card(tmp_path):
    make_nic(tmp_path, "lo", "00:00:00:00:00:00", physical=False)
    make_nic(tmp_path, "docker0", "02:42:aa:bb:cc:dd", physical=False)
    make_nic(tmp_path, "veth1", "aa:aa:aa:aa:aa:aa", physical=False)
    make_nic(tmp_path, "enp0s3", "08:00:27:11:22:33", physical=True, up=False)
    make_nic(tmp_path, "enp0s8", "08:00:27:44:55:66", physical=True, up=True)
    assert mac_address(tmp_path) == "08:00:27:44:55:66"
    assert machine_id(mac_address(tmp_path)) == "pc-080027445566"


def test_two_diskless_clients_with_same_machine_id_differ_by_mac(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    make_nic(a, "eth0", "52:54:00:00:00:01")
    make_nic(b, "eth0", "52:54:00:00:00:02")
    assert machine_id(mac_address(a)) != machine_id(mac_address(b))


def test_mac_normalisation():
    assert normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aabbccddeeff") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("kaputt") == "" and normalize_mac("") == ""
    assert len(mac_address("/gibt/es/nicht")) == 17         # Ersatzkennung, aber immer eine MAC


# --- Löschen ---------------------------------------------------------------------
def test_safe_remove_refuses_dangerous_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert safe_remove("/") and safe_remove("/tmp") and safe_remove(os.path.expanduser("~"))
    assert safe_remove(str(tmp_path))                       # das Arbeitsverzeichnis selbst
    assert safe_remove(str(tmp_path.parent))                # und seine Eltern
    assert tmp_path.exists()


def test_safe_remove_deletes_trees_files_links_and_only_children(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tree = tmp_path / "x" / "tief" / "tiefer"
    tree.mkdir(parents=True)
    (tree / "a.bin").write_text("1")
    (tmp_path / "x" / "link").symlink_to(tree / "a.bin")
    assert safe_remove(tmp_path / "x") == [] and not (tmp_path / "x").exists()
    keep = tmp_path / "cache"
    (keep / "sub").mkdir(parents=True)
    (keep / "f.txt").write_text("1")
    assert safe_remove(f"{keep}/*") == [] and keep.exists() and list(keep.iterdir()) == []
    assert safe_remove(tmp_path / "gibt-es-nicht") == []


def test_wipe_removes_every_local_trace_and_shuts_down(world, broker, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "arbeit"
    other = tmp_path / "ollama-modelle"
    for d in (data / "models", data / "cache", other / "blobs"):
        d.mkdir(parents=True)
        (d / "datei").write_text("x" * 100)
    (data / "client.log").write_text("log")
    calls = []
    c = Client(broker, "pc-wipe", hardware={}, data_dir=data, wipe_paths=[str(other)],
               shutdown_fn=lambda: calls.append("poweroff"))
    c.connect(); c.ask_master(); world.approve("pc-wipe"); c._apply(c.assignment)
    assert c.node is not None
    acks = []
    broker.subscribe(m.CH_INBOX, lambda ch, msg: acks.append(msg) if msg["type"] == m.T_WIPED else None)
    world.registry.set_wipe_pending("pc-wipe", True)
    broker.publish(m.ch_reply("pc-wipe"), world._wipe_message())
    c.step()
    assert not data.exists() and not other.exists()         # Gedächtnis, Modell, Zwischenspeicher, Logs: weg
    assert calls == ["poweroff"] and c.wiped and c.node is None
    assert acks and acks[0]["data"]["ok"] is True
    assert world.registry.get("pc-wipe")["wipe_pending"] is False


def test_wipe_reports_errors_but_still_shuts_down(broker, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = []
    c = Client(broker, "pc-x", hardware={}, data_dir=tmp_path / "d", wipe_paths=["/etc"],
               shutdown_fn=lambda: calls.append(1))
    acks = []
    broker.subscribe(m.CH_INBOX, lambda ch, msg: acks.append(msg["data"]) if msg["type"] == m.T_WIPED else None)
    c.wipe_and_shutdown({"shutdown": True})
    assert calls == [1] and acks[0]["ok"] is False and "/etc" in acks[0]["errors"][0]
    assert Path("/etc").exists()


def test_default_shutdown_command_is_configurable(monkeypatch, broker, tmp_path):
    import virtualcompany.client as client_mod
    seen = []
    monkeypatch.setattr(client_mod.subprocess, "run", lambda argv, **kw: seen.append(argv))
    Client(broker, "pc-s", hardware={}, data_dir=tmp_path / "d", shutdown_cmd="shutdown -h now").shutdown_fn()
    Client(broker, "pc-t", hardware={}, data_dir=tmp_path / "d").shutdown_fn()
    assert seen == [["shutdown", "-h", "now"], ["systemctl", "poweroff"]]


# --- Modelle ---------------------------------------------------------------------
@pytest.fixture
def model_world(config, broker, tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "klein.gguf").write_bytes(os.urandom(3000) * 50)
    (models / "anderes.bin").write_bytes(b"zweites modell")
    (models / "anderes.bin.sha256").write_text(hashlib.sha256(b"zweites modell").hexdigest() + "  anderes.bin\n")
    (models / ".versteckt").write_text("x")
    cfg = replace(config, models_dir=str(models), model_file="klein.gguf", model_name="klein:3b")
    w = build_world(cfg, db_path=str(tmp_path / "m.sqlite"), broker=broker)
    yield w, models
    w.ledger.close()


def test_catalog_lists_models_with_checksums(model_world):
    world, models = model_world
    entries = {e["file"]: e for e in world.models.entries()}
    assert set(entries) == {"klein.gguf", "anderes.bin"}            # keine Prüfsummen-/versteckten Dateien
    assert entries["klein.gguf"]["sha256"] == hashlib.sha256((models / "klein.gguf").read_bytes()).hexdigest()
    assert entries["anderes.bin"]["sha256"] == hashlib.sha256(b"zweites modell").hexdigest()
    assert world.models.default()["name"] == "klein:3b"


def test_models_http_api_serves_files_and_nothing_else(model_world):
    world, models = model_world
    client = create_app(world).test_client()
    assert {e["file"] for e in client.get("/api/models").get_json()} == {"klein.gguf", "anderes.bin"}
    r = client.get("/models/klein.gguf")
    assert r.status_code == 200 and r.data == (models / "klein.gguf").read_bytes()
    assert client.get("/models/klein.gguf", headers={"Range": "bytes=0-9"}).status_code == 206
    assert client.get("/models/.versteckt").status_code == 404
    assert client.get("/models/..%2Fm.sqlite").status_code == 404
    assert client.get("/models/nix.gguf").status_code == 404


def serve(world):
    server = make_server("127.0.0.1", 0, create_app(world), threaded=True)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_client_fetches_model_over_http_and_verifies_checksum(model_world, tmp_path):
    world, models = model_world
    server, base = serve(world)
    try:
        entry = world.models.default()
        path = fetch_model(base, entry, tmp_path / "client" / "models")
        assert path.read_bytes() == (models / "klein.gguf").read_bytes()
        assert not list(path.parent.glob("*.part"))
        first = path.stat().st_mtime_ns
        assert fetch_model(base, entry, tmp_path / "client" / "models").stat().st_mtime_ns == first   # schon da
        with pytest.raises(ModelError, match="Prüfsumme"):
            fetch_model(base, {**entry, "sha256": "0" * 64}, tmp_path / "client2")
        assert not list((tmp_path / "client2").glob("*"))                      # nichts Halbes bleibt liegen
        with pytest.raises(ModelError):
            fetch_model(base, {**entry, "file": "nix.gguf", "url": "/models/nix.gguf"}, tmp_path / "c3")
    finally:
        server.shutdown()


def test_model_download_refuses_the_internet(tmp_path):
    with pytest.raises(NotIntranetError):
        fetch_model("http://models.example.com", {"file": "a.gguf", "sha256": "", "size": 0}, tmp_path)


def test_import_model_calls_ollama_with_a_modelfile(tmp_path):
    f = tmp_path / "m.gguf"
    f.write_text("x")
    calls = []

    class R:
        returncode = 0
    assert import_model(f, "klein:3b", runner=lambda argv, **kw: calls.append(argv) or R()) is True
    assert calls[0][:3] == ["ollama", "create", "klein:3b"]
    assert (tmp_path / "m.gguf.Modelfile").read_text().startswith("FROM ")
    assert import_model(tmp_path / "x.bin", "n", runner=lambda *a, **k: R()) is False       # nur .gguf
    with pytest.raises(ModelError):
        class Bad:
            returncode, stderr = 1, "kaputt"
        import_model(f, "n", runner=lambda *a, **k: Bad())


def test_joining_client_gets_the_model_from_the_master_and_wipe_removes_it(model_world, broker, tmp_path):
    world, models = model_world
    server, base = serve(world)
    imported = []
    shutdowns = []
    data = tmp_path / "client-data"
    c = Client(broker, "pc-m", hardware={}, data_dir=data, master_url=base,
               importer=lambda path, name, cmd: imported.append((Path(path).name, name)) or True,
               shutdown_fn=lambda: shutdowns.append(1))
    try:
        c.connect(); c.ask_master()
        assert c.assignment["model"] is None                       # ohne Freigabe kein Modell
        world.approve("pc-m")
        assert c.assignment["model"]["file"] == "klein.gguf"
        c._apply(c.assignment)
        assert (data / "models" / "klein.gguf").exists() and imported == [("klein.gguf", "klein:3b")]
        assert c.model == "klein:3b"
        c.wipe_and_shutdown({"shutdown": True})
        assert not data.exists() and shutdowns == [1]
    finally:
        server.shutdown()


def test_model_failure_does_not_stop_the_role(model_world, broker, tmp_path):
    world, _ = model_world
    c = Client(broker, "pc-n", hardware={}, data_dir=tmp_path / "d", master_url="http://127.0.0.1:9")
    c.connect(); c.ask_master(); world.approve("pc-n")
    c._apply(c.assignment)
    assert c.node is not None and c.model is None                   # läuft mit Regeln weiter
    assert any("Modell" in e["text"] for e in world.logs.since(0, limit=500) if e["level"] == "warning")


# --- Ledger: Sicherung und Zurückspielen --------------------------------------------
def test_ledger_snapshot_and_restore_keep_machines(tmp_path):
    led = Ledger(tmp_path / "a.sqlite")
    led.ensure_account("a", "A", "firm")
    led.ensure_account("b", "B", "firm")
    led.ensure_account("system:zentralbank", "Z", "system", allow_negative=True)
    led.transfer("system:zentralbank", "a", 500)
    led.set_meta("tick", "5")
    size = led.snapshot_to(tmp_path / "snap.vcsave")
    assert size > 0
    led.transfer("a", "b", 200)
    led.set_meta("tick", "9")
    led.execute("INSERT INTO machines(id, status) VALUES('pc-neu', 'waiting')")
    led.restore_from(tmp_path / "snap.vcsave")
    assert led.balance("a") == 500 and led.balance("b") == 0 and led.get_meta("tick") == "5"
    assert led.check_invariants() == []
    assert [r["id"] for r in led.query("SELECT id FROM machines")] == ["pc-neu"]      # Rechnerliste bleibt
    led.transfer("a", "b", 1)                                       # danach weiter benutzbar
    led.close()
    again = Ledger(tmp_path / "a.sqlite")                           # und dauerhaft gespeichert
    assert again.balance("b") == 1 and again.get_meta("tick") == "5"
    again.close()


# --- Konfiguration und Deploy-Dateien ------------------------------------------------
def test_config_reads_lifecycle_sections(config):
    assert config.checkpoint_minutes == 10 and config.keep_auto_saves == 6
    assert config.backup_path == "data/backup" and config.backup_keep_days == 14
    assert config.models_dir == "models"


def test_config_overrides():
    from virtualcompany.common.config import load_config_text
    text = Path(__file__).resolve().parents[1].joinpath("config", "welt.toml").read_text(encoding="utf-8")
    text = text.replace("checkpoint_minutes = 10", "checkpoint_minutes = 0.5").replace(
        'path = "data/backup"', 'path = "/mnt/backup"').replace("keep_days = 14", "keep_days = 3")
    c = load_config_text(text)
    assert c.checkpoint_minutes == 0.5 and c.backup_path == "/mnt/backup" and c.backup_keep_days == 3


def test_client_service_may_shut_the_machine_down():
    root = Path(__file__).resolve().parents[1] / "deploy" / "client"
    unit = (root / "virtualcompany-client.service").read_text(encoding="utf-8")
    assert "User=root" in unit and "virtualcompany.client" in unit
    env = (root / "client.env.example").read_text(encoding="utf-8")
    assert "VC_DATA_DIR" in env and "VC_SHUTDOWN_CMD" in env and "VC_WIPE_PATHS" in env
