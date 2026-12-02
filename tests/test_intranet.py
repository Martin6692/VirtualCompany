"""Die Welt darf nie ins Internet greifen: Wächter, Standardadressen und keine externen Links in der Oberfläche."""

import re
from pathlib import Path

import pytest

from virtualcompany.common.intranet import NotIntranetError, is_intranet_host, require_intranet
from virtualcompany.firm.llm import OllamaClient
from virtualcompany.master.broker import make_broker

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "10.0.0.5", "192.168.1.20", "172.16.3.4",
                                  "169.254.1.1", "master", "client-1", "master.lan", "ki.intranet",
                                  "pc.local", "::1", "fd00::1"])
def test_intranet_hosts_allowed(host):
    assert is_intranet_host(host)


@pytest.mark.parametrize("host", ["example.com", "api.openai.com", "8.8.8.8", "1.1.1.1", "ubuntu.com", ""])
def test_public_hosts_refused(host):
    assert not is_intranet_host(host)


def test_require_intranet_with_url_and_port():
    assert require_intranet("redis://:pw@10.0.0.1:6379/0") == "redis://:pw@10.0.0.1:6379/0"
    with pytest.raises(NotIntranetError):
        require_intranet("https://api.example.com/v1")


def test_ollama_client_refuses_internet():
    OllamaClient("modell", "http://127.0.0.1:11434")
    OllamaClient("modell", "http://master:11434")
    with pytest.raises(NotIntranetError):
        OllamaClient("modell", "https://api.example.com")


def test_redis_broker_refuses_internet_before_connecting():
    with pytest.raises(NotIntranetError):
        make_broker("redis", "redis://redis.example.com:6379/0")


def test_web_interface_has_no_external_resources():
    """Kein CDN, keine Web-Schriften, keine externen Skripte: die Leitstelle läuft ohne Internet."""
    pattern = re.compile(r"""(src|href)\s*=\s*["']\s*(https?:)?//""", re.I)
    css_url = re.compile(r"""url\(\s*["']?\s*(https?:)?//""", re.I)
    imports = re.compile(r"""@import\s+(url\()?["']?\s*(https?:)?//""", re.I)
    bad = []
    for path in (ROOT / "virtualcompany" / "master").rglob("*"):
        if path.suffix in (".html", ".css", ".js"):
            text = path.read_text(encoding="utf-8")
            for rx in (pattern, css_url, imports):
                if rx.search(text):
                    bad.append(str(path.relative_to(ROOT)))
    assert not bad, f"externe Ressourcen in: {bad}"
