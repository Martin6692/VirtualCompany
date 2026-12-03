"""Vorabprüfungen (scripts/preflight.py, scripts/client_preflight.py) mit Fake-Umgebung: kein Redis, kein Netz."""

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import bench as bench_cli  # noqa: E402
from scripts import client_preflight as cp  # noqa: E402
from scripts import preflight as pf  # noqa: E402


def levels(results):
    return {r.name: r.level for r in results}


class FakeMaster(pf.Env):
    def __init__(self, **kw):
        self.kw = dict(py=(3, 12, 3), modules=True, redis=(True, "PONG"), ram=16.0, free=100.0, dev_main=1,
                       dev_backup=2, writable=(True, ""), binaries={"redis-server"}, http=(True, "HTTP 200"))
        self.kw.update(kw)
        self.files: dict[str, bytes] = {}

    def python_version(self): return self.kw["py"]
    def has_module(self, name): return self.kw["modules"]
    def which(self, cmd): return "/usr/bin/" + cmd if cmd in self.kw["binaries"] else None
    def redis_ping(self, url): return self.kw["redis"]
    def ram_free_gb(self): return self.kw["ram"]
    def disk_free_gb(self, path): return self.kw["free"]
    def device_of(self, path): return self.kw["dev_backup"] if "backup" in path else self.kw["dev_main"]
    def writable(self, path): return self.kw["writable"]
    def http_ok(self, url, timeout=4.0): return self.kw["http"]
    def file_info(self, path): return (path in self.files, len(self.files.get(path, b"")))
    def read_text(self, path): return self.files[path].decode()
    def sha256(self, path): return hashlib.sha256(self.files[path]).hexdigest()


@pytest.fixture
def cfg_path(tmp_path):
    p = tmp_path / "welt.toml"
    src = (ROOT / "config" / "welt.toml").read_text()
    p.write_text(src.replace('path = "data/runtime/welt.sqlite"', f'path = "{tmp_path}/welt.sqlite"')
                 .replace('path = "data/backup"', f'path = "{tmp_path}/backup"')
                 .replace('dir = "models"', f'dir = "{tmp_path}/models"'))
    return str(p)


def test_master_all_good(cfg_path, monkeypatch):
    monkeypatch.delenv("VC_REDIS_URL", raising=False)
    res = pf.run_checks(FakeMaster(), cfg_path)
    assert not [r for r in res if r.level == pf.FAIL], pf.render(res)
    assert "BEREIT" in pf.render(res)


def test_master_python_too_old(cfg_path):
    res = levels(pf.run_checks(FakeMaster(py=(3, 10, 12)), cfg_path))
    assert res["Python"] == pf.FAIL


def test_master_redis_down_and_wrong_password(cfg_path, monkeypatch):
    monkeypatch.delenv("VC_REDIS_URL", raising=False)
    res = pf.run_checks(FakeMaster(redis=(False, "ConnectionError: Connection refused")), cfg_path)
    r = next(x for x in res if x.name == "Redis-Verbindung")
    assert r.level == pf.FAIL and "systemctl status" in r.detail
    res = pf.run_checks(FakeMaster(redis=(False, "AuthenticationError: invalid password")), cfg_path)
    assert "Passwort" in next(x for x in res if x.name == "Redis-Verbindung").detail


def test_redis_password_masked(cfg_path):
    res = pf.run_checks(FakeMaster(redis=(False, "x")), cfg_path, redis_override="redis://:geheim@127.0.0.1:6379/0")
    assert all("geheim" not in r.detail for r in res)


def test_intranet_guard_rejects_internet_redis(cfg_path):
    res = pf.run_checks(FakeMaster(), cfg_path, redis_override="redis://:pw@redis.example.com:6379/0")
    r = next(x for x in res if x.name == "Intranet-Wächter")
    assert r.level == pf.FAIL and "pw" not in r.detail


def test_intranet_guard_rejects_internet_ollama(cfg_path):
    res = pf.run_checks(FakeMaster(), cfg_path, ollama_url="http://api.example.com:11434", check_ollama_too=True)
    assert levels(res)["Intranet-Wächter"] == pf.FAIL and levels(res)["Ollama"] == pf.FAIL


def test_not_writable_ram_and_disk(cfg_path):
    res = levels(pf.run_checks(FakeMaster(writable=(False, "Permission denied"), ram=1.0, free=0.5), cfg_path))
    assert res["Schreibrecht Backup"] == pf.FAIL and res["Schreibrecht Modelle"] == pf.FAIL
    assert res["Arbeitsspeicher"] == pf.FAIL and res["Plattenplatz"] == pf.FAIL


def test_backup_same_drive_warns(cfg_path):
    res = levels(pf.run_checks(FakeMaster(dev_backup=1), cfg_path))
    assert res["Backup auf zweitem Laufwerk"] == pf.WARN


def test_ollama_optional_is_only_warning(cfg_path):
    res = levels(pf.run_checks(FakeMaster(http=(False, "refused")), cfg_path, check_ollama_too=True))
    assert res["Ollama"] == pf.WARN


def test_model_file_missing_and_hash(cfg_path, tmp_path):
    text = Path(cfg_path).read_text().replace('# file = "qwen2.5-3b-q4.gguf"', 'file = "m.gguf"') \
        .replace('# name = "qwen2.5:3b"', 'name = "qwen2.5:3b"')
    Path(cfg_path).write_text(text)
    env = FakeMaster()
    assert levels(pf.run_checks(env, cfg_path))["Modelldatei"] == pf.FAIL
    path = f"{tmp_path}/models/m.gguf"
    env.files[path] = b"gguf-daten"
    res = levels(pf.run_checks(env, cfg_path))
    assert res["Modelldatei"] == pf.OK and res["Modell-Prüfsumme"] == pf.WARN      # keine .sha256
    env.files[path + ".sha256"] = (hashlib.sha256(b"gguf-daten").hexdigest() + "  m.gguf\n").encode()
    assert levels(pf.run_checks(env, cfg_path))["Modell-Prüfsumme"] == pf.OK
    env.files[path + ".sha256"] = (("0" * 64) + "  m.gguf\n").encode()
    assert levels(pf.run_checks(env, cfg_path))["Modell-Prüfsumme"] == pf.FAIL


def test_bad_config(tmp_path):
    bad = tmp_path / "kaputt.toml"
    bad.write_text("[world\n")
    assert levels(pf.run_checks(FakeMaster(), str(bad)))["Konfiguration"] == pf.FAIL


def test_main_exit_codes(cfg_path, capsys):
    assert pf.main(["--config", cfg_path, "--redis", "redis://127.0.0.1:6379/0"], env=FakeMaster()) == 0
    assert pf.main(["--config", cfg_path, "--json"], env=FakeMaster(py=(3, 9, 0))) == 1
    assert '"level": "fehler"' in capsys.readouterr().out


def test_real_env_writable_and_disk(tmp_path):
    env = pf.Env()
    ok, msg = env.writable(str(tmp_path / "neu" / "unter"))
    assert ok and "angelegt" in msg
    assert not (tmp_path / "neu").exists()                 # nichts Bleibendes angelegt
    assert env.disk_free_gb(str(tmp_path)) > 0
    f = tmp_path / "datei"
    f.write_text("x")
    assert env.writable(str(f))[0] is False


# --- Client ---------------------------------------------------------------------------------------------------

DATA = b"modell" * 100
SUM = hashlib.sha256(DATA).hexdigest()
CATALOG = [{"file": "m.gguf", "size": len(DATA), "sha256": SUM, "url": "/models/m.gguf", "name": "m"}]


class FakeClient(cp.Env):
    def __init__(self, **kw):
        self.kw = dict(mac="a4:bb:6d:11:22:33", tcp=(True, ""), redis=(True, "PONG"), catalog=CATALOG, root=True,
                       free=50.0, ram=14.0, binaries={"systemctl", "ollama"}, http=(True, "HTTP 200"))
        self.kw.update(kw)
        self.files = {}

    def mac(self): return self.kw["mac"]
    def is_root(self): return self.kw["root"]
    def tcp_ok(self, host, port, timeout=3.0): return self.kw["tcp"]
    def redis_ping(self, url): return self.kw["redis"]
    def http_json(self, url, timeout=5.0):
        return (self.kw["catalog"], "") if self.kw["catalog"] is not None else (None, "Connection refused")
    def http_ok(self, url, timeout=4.0): return self.kw["http"]
    def which(self, cmd): return "/bin/" + cmd if cmd in self.kw["binaries"] else None
    def disk_free_gb(self, path): return self.kw["free"]
    def ram_free_gb(self): return self.kw["ram"]
    def writable(self, path): return True, ""
    def file_info(self, path): return (path in self.files, len(self.files.get(path, b"")))
    def sha256(self, path): return hashlib.sha256(self.files[path]).hexdigest()


REDIS = "redis://:pw@192.168.67.1:6379/0"


def test_client_all_good():
    res = cp.run_checks(FakeClient(), REDIS, data_dir="/var/lib/vcc")
    assert not [r for r in res if r.level == pf.FAIL], pf.render(res)
    assert "a4:bb:6d:11:22:33" in next(r for r in res if r.name == "MAC-Adresse").detail


def test_client_no_mac():
    assert levels(cp.run_checks(FakeClient(mac=""), REDIS, data_dir="/x"))["MAC-Adresse"] == pf.FAIL


def test_client_fallback_mac_warns():
    assert levels(cp.run_checks(FakeClient(mac="02:11:22:33:44:55"), REDIS, data_dir="/x"))["MAC-Adresse"] == pf.WARN


def test_client_master_unreachable():
    res = levels(cp.run_checks(FakeClient(tcp=(False, "timed out"), catalog=None), REDIS, data_dir="/x"))
    assert res["Master erreichbar (Redis)"] == pf.FAIL and res["Master erreichbar (Web)"] == pf.FAIL


def test_client_redis_wrong_password():
    res = cp.run_checks(FakeClient(redis=(False, "AuthenticationError")), REDIS, data_dir="/x")
    r = next(x for x in res if x.name == "Master erreichbar (Redis)")
    assert r.level == pf.FAIL and "Passwort" in r.detail


def test_client_internet_address_refused():
    res = cp.run_checks(FakeClient(), "redis://:pw@cloud.example.com:6379/0", data_dir="/x")
    assert levels(res)["Intranet-Wächter"] == pf.FAIL
    assert not any(r.name.startswith("Master erreichbar (") for r in res)


def test_client_space_and_model_hash():
    env = FakeClient(free=1.0)
    assert levels(cp.run_checks(env, REDIS, data_dir="/d"))["Platz im Arbeitsordner"] == pf.FAIL
    env = FakeClient()
    env.files["/d/models/m.gguf"] = DATA
    assert levels(cp.run_checks(env, REDIS, data_dir="/d"))["Modell-Prüfsumme"] == pf.OK
    env.files["/d/models/m.gguf"] = b"x" * len(DATA)
    assert levels(cp.run_checks(env, REDIS, data_dir="/d"))["Modell-Prüfsumme"] == pf.FAIL
    env.files["/d/models/m.gguf"] = b"abgebrochen"
    assert levels(cp.run_checks(env, REDIS, data_dir="/d"))["Modell lokal"] == pf.FAIL


def test_client_shutdown_needs_root_and_ollama_optional():
    res = levels(cp.run_checks(FakeClient(root=False, binaries={"systemctl"}), REDIS, data_dir="/d"))
    assert res["Shutdown-Befehl"] == pf.WARN and res["Ollama-Programm"] == pf.WARN
    res = levels(cp.run_checks(FakeClient(binaries=set()), REDIS, data_dir="/d"))
    assert res["Shutdown-Befehl"] == pf.FAIL


def test_client_main_exit(capsys):
    assert cp.main(["--redis", REDIS, "--data-dir", "/d"], env=FakeClient()) == 0
    assert cp.main(["--redis", REDIS, "--data-dir", "/d"], env=FakeClient(mac="")) == 1


# --- Messung ---------------------------------------------------------------------------------------------------

def test_bench_cli_fake(capsys):
    assert bench_cli.main(["--fake", "--json"]) == 0
    out = capsys.readouterr().out
    assert '"source": "fake"' in out and "max_citizens" in out


def test_bench_plan_uses_thinkbudget():
    p = bench_cli.plan({"tokens_per_s": 6.0, "ram_free_gb": 12.0}, 1.0, 3.0)
    assert p["decisions_per_world_hour"] == 2
    assert p["max_citizens"] == 100        # 2 Entscheidungen / 0,02 je Bürger
