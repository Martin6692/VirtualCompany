"""Identität eines Rechners: die MAC-Adresse seiner Netzwerkkarte.

/etc/machine-id taugt nicht, weil diskless Clients dasselbe Abbild booten und damit dieselbe Kennung haben.
Die MAC-Adresse ist je Rechner verschieden und bleibt gleich. Die Kennung im Netz lautet "pc-<mac ohne
Doppelpunkte>", z. B. "pc-a1b2c3d4e5f6".
"""

from __future__ import annotations

import hashlib
import logging
import os
import platform
import re
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

NET_ROOT = "/sys/class/net"
# Schnittstellen, die keine echte Netzwerkkarte sind (Container, VPN, Brücken ...)
VIRTUAL_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "wg", "vnet", "bond", "dummy",
                    "sit", "ip6tnl", "vmnet", "vboxnet", "zt")
_MAC_RE = re.compile(r"^[0-9a-f]{12}$")


def normalize_mac(value: str) -> str:
    """'AA:BB:CC:DD:EE:FF' / 'aa-bb-...' / 'aabbccddeeff' -> 'aa:bb:cc:dd:ee:ff'. Leer, wenn es keine MAC ist."""
    raw = re.sub(r"[^0-9a-fA-F]", "", str(value or "")).lower()
    if not _MAC_RE.match(raw):
        return ""
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def mac_from_machine_id(machine: str) -> str:
    return normalize_mac(machine[3:]) if machine.startswith("pc-") else ""


def mac_address(net_root: str | os.PathLike = NET_ROOT) -> str:
    """MAC-Adresse der Netzwerkkarte dieses Rechners ('aa:bb:cc:dd:ee:ff').

    Bevorzugt echte Karten (mit /device) vor virtuellen, aktive vor inaktiven, sonst die erste nach Namen."""
    root = Path(net_root)
    candidates: list[tuple[int, int, str, str]] = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for name in names:
        if name.startswith(VIRTUAL_PREFIXES):
            continue
        base = root / name
        try:
            mac = normalize_mac((base / "address").read_text().strip())
        except OSError:
            continue
        if not mac or mac == "00:00:00:00:00:00":
            continue
        try:
            up = (base / "operstate").read_text().strip() == "up"
        except OSError:
            up = False
        candidates.append((0 if (base / "device").exists() else 1, 0 if up else 1, name, mac))
    if candidates:
        return sorted(candidates)[0][3]
    node = uuid.getnode()
    if not (node >> 40) & 1:                      # Bit gesetzt = von Python erfunden, nicht die echte MAC
        return normalize_mac(f"{node:012x}")
    raw = ""
    try:
        raw = Path("/etc/machine-id").read_text().strip()
    except OSError:
        pass
    pseudo = hashlib.sha1((raw or platform.node()).encode()).hexdigest()[:10]
    log.warning("Keine Netzwerkkarte gefunden – Ersatzkennung aus Rechnernamen")
    return normalize_mac("02" + pseudo)           # 02 = lokal verwaltete Adresse


def machine_id(mac: str | None = None) -> str:
    """Kennung im Netz: 'pc-<mac ohne Doppelpunkte>'."""
    return "pc-" + normalize_mac(mac if mac is not None else mac_address()).replace(":", "")
