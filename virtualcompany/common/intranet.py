"""Intranet-Wächter: Die Welt läuft nur im eigenen Netz, nie über das Internet.

Alle Verbindungen (Redis, lokales KI-Modell) müssen auf Rechner im privaten Netz
zeigen: Loopback, private Adressbereiche (RFC 1918, ULA), Link-Local oder
Rechnernamen ohne Punkt bzw. mit Endung .local/.lan/.intranet/.home.arpa.
Alles andere wird mit einer klaren Meldung abgelehnt.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

INTRANET_SUFFIXES = (".local", ".lan", ".intranet", ".home.arpa", ".internal")


class NotIntranetError(ValueError):
    """Das Ziel liegt außerhalb des Intranets."""


def is_intranet_host(host: str) -> bool:
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(INTRANET_SUFFIXES)
    return ip.is_private or ip.is_loopback or ip.is_link_local


def require_intranet(url: str, what: str = "Verbindung") -> str:
    """Gibt die URL zurück, wenn sie ins Intranet zeigt, sonst Fehler."""
    host = urlparse(url if "://" in url else f"//{url}").hostname or ""
    if not is_intranet_host(host):
        raise NotIntranetError(
            f"{what} '{url}' zeigt auf '{host}' – das liegt nicht im Intranet. "
            "Erlaubt sind nur Rechner im eigenen Netz (z. B. 10.x.x.x, 192.168.x.x, localhost, master).")
    return url
