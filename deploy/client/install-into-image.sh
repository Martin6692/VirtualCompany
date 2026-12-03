#!/usr/bin/env bash
# Bringt die Client-Software in das LTSP-Client-System (chroot) und baut danach das Abbild neu.
# Läuft auf dem Master, NACH deploy/ltsp/build-client-image.sh und NACH deploy/master/install.sh.
#
#   sudo bash deploy/client/install-into-image.sh [--ollama-tarball /pfad/ollama-linux-amd64.tar.zst|.tgz]
#                                                 [--master-ip 192.168.67.1] [--no-image]
#
# Was hineinkommt (alles unter /srv/ltsp/vc-client):
#   /opt/virtualcompany                          Programmcode + eigene Python-Umgebung (offline aus wheelhouse/)
#   /etc/virtualcompany/client.env               Redis-Adresse und -Passwort des Masters (nur root lesbar)
#   /etc/systemd/system/virtualcompany-client.service   startet beim Booten, läuft als root (Herunterfahren!)
#   optional Ollama (Programm aus dem Tarball, den du vorher auf einem Rechner mit Internet geholt hast)
#
# Kein Internet nötig, wenn wheelhouse/ vorhanden ist (deploy/offline/make-wheelhouse.sh) und python3/python3-venv
# schon im Client-System stehen. Sonst braucht der apt-Aufruf einmalig die Paketquelle (Spiegel), wie beim Bauen
# des Client-Systems.
#
# Mehrfach ausführbar. Das Passwort steht danach im Abbild: das Abbild nur im Client-Netz ausliefern.
set -euo pipefail

NAME="${NAME:-vc-client}"
ROOT="/srv/ltsp/$NAME"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MASTER_ENV=/etc/virtualcompany/env
MASTER_IP="192.168.67.1"
OLLAMA_TGZ=""
BUILD_IMAGE=1
DATA_DIR=/var/lib/virtualcompany-client

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ollama-tarball) OLLAMA_TGZ="${2:?Pfad fehlt}"; shift 2 ;;
        --master-ip) MASTER_IP="${2:?Adresse fehlt}"; shift 2 ;;
        --no-image) BUILD_IMAGE=0; shift ;;
        -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
        *) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    esac
done

if [[ $EUID -ne 0 ]]; then
    echo "Bitte mit sudo ausführen" >&2
    exit 1
fi
[[ -x "$ROOT/bin/bash" ]] || { echo "FEHLER: $ROOT fehlt. Erst deploy/ltsp/build-client-image.sh ausführen." >&2; exit 1; }
[[ -f "$MASTER_ENV" ]] || { echo "FEHLER: $MASTER_ENV fehlt. Erst deploy/master/install.sh ausführen." >&2; exit 1; }
[[ -d "$REPO_DIR/wheelhouse" ]] || { echo "FEHLER: $REPO_DIR/wheelhouse fehlt (make-wheelhouse.sh, siehe docs/16-installation.md)." >&2; exit 1; }
[[ -z "$OLLAMA_TGZ" || -f "$OLLAMA_TGZ" ]] || { echo "FEHLER: $OLLAMA_TGZ nicht gefunden" >&2; exit 1; }

PASS="$(grep '^VC_REDIS_PASSWORD=' "$MASTER_ENV" | cut -d= -f2)"
[[ -n "$PASS" ]] || { echo "FEHLER: kein VC_REDIS_PASSWORD in $MASTER_ENV" >&2; exit 1; }

cleanup() {
    rm -rf "$ROOT/tmp/wheelhouse" || true
    for d in dev/pts dev proc sys; do
        mountpoint -q "$ROOT/$d" && umount "$ROOT/$d" || true
    done
}
trap cleanup EXIT
for d in proc sys dev dev/pts; do
    mountpoint -q "$ROOT/$d" || mount --bind "/$d" "$ROOT/$d"
done
in_chroot() { chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 "$@"; }

echo "==> Python im Client-System"
if ! in_chroot python3 -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    rm -f "$ROOT/etc/resolv.conf"; cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    in_chroot apt-get update -q
    in_chroot apt-get install -y -q --no-install-recommends python3 python3-venv
    rm -f "$ROOT/etc/resolv.conf"; ln -sf ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"
fi
in_chroot python3 -c 'import sys; assert sys.version_info >= (3, 11), sys.version' \
    || { echo "FEHLER: Python im Client-System ist älter als 3.11" >&2; exit 1; }

echo "==> Programmcode nach $ROOT/opt/virtualcompany"
install -d -m 755 "$ROOT/opt/virtualcompany" "$ROOT/etc/virtualcompany"
rsync -a --delete \
    --exclude .git --exclude .venv --exclude data/ --exclude models/ --exclude wheelhouse/ --exclude tests/ \
    --exclude '__pycache__' --exclude '.pytest_cache' --exclude '.claude' --exclude docs/screenshots \
    "$REPO_DIR/" "$ROOT/opt/virtualcompany/"

echo "==> Python-Umgebung (offline aus wheelhouse)"
rm -rf "$ROOT/opt/virtualcompany/.venv"
in_chroot python3 -m venv /opt/virtualcompany/.venv
rm -rf "$ROOT/tmp/wheelhouse"
cp -r "$REPO_DIR/wheelhouse" "$ROOT/tmp/wheelhouse"
in_chroot /opt/virtualcompany/.venv/bin/pip install -q --no-index --find-links /tmp/wheelhouse \
    -r /opt/virtualcompany/requirements.txt
in_chroot env PYTHONPATH=/opt/virtualcompany /opt/virtualcompany/.venv/bin/python -c 'import redis, virtualcompany.client'

echo "==> client.env (Master $MASTER_IP)"
umask 077
sed -e "s|^VC_REDIS_URL=.*|VC_REDIS_URL=redis://:${PASS}@${MASTER_IP}:6379/0|" \
    -e "s|^#VC_MASTER_URL=.*|VC_MASTER_URL=http://${MASTER_IP}:8080|" \
    "$REPO_DIR/deploy/client/client.env.example" > "$ROOT/etc/virtualcompany/client.env"
umask 022
chmod 600 "$ROOT/etc/virtualcompany/client.env"
install -d -m 700 "$ROOT$DATA_DIR"

echo "==> Dienst virtualcompany-client"
install -m 644 "$REPO_DIR/deploy/client/virtualcompany-client.service" "$ROOT/etc/systemd/system/virtualcompany-client.service"
# Der Client muss Ollamas Speicher kennen, um die Modelldatei dort zu verlinken statt kopieren zu lassen.
install -d -m 755 "$ROOT/etc/systemd/system/virtualcompany-client.service.d"
printf '[Service]\nEnvironment=OLLAMA_MODELS=%s/ollama\n' "$DATA_DIR" > "$ROOT/etc/systemd/system/virtualcompany-client.service.d/ollama.conf"
in_chroot systemctl enable virtualcompany-client >/dev/null

if [[ -n "$OLLAMA_TGZ" ]]; then
    echo "==> Ollama aus $OLLAMA_TGZ"
    case "$OLLAMA_TGZ" in
        *.zst) command -v zstd >/dev/null || apt-get install -y -q zstd; tar -C "$ROOT/usr" --zstd -xf "$OLLAMA_TGZ" ;;
        *) tar -C "$ROOT/usr" -xzf "$OLLAMA_TGZ" ;;
    esac
    [[ -x "$ROOT/usr/bin/ollama" ]] || { echo "FEHLER: Tarball enthält kein bin/ollama" >&2; exit 1; }
    # Modelle im Arbeitsordner des Clients: dann löscht der Client sie beim Beenden mit.
    cat > "$ROOT/etc/systemd/system/ollama.service" <<EOF
[Unit]
Description=Ollama (lokales Sprachmodell, nur dieser Rechner)
After=network.target

[Service]
User=root
Environment=HOME=/root
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_MODELS=$DATA_DIR/ollama
ExecStartPre=/usr/bin/install -d -m 700 $DATA_DIR/ollama
ExecStart=/usr/bin/ollama serve
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
    in_chroot systemctl enable ollama >/dev/null
else
    echo "==> Kein Ollama-Tarball angegeben: Clients laufen nur mit Regeln, bis Ollama im Abbild ist."
fi

echo "==> Anzeige (Vollbild-Browser auf dem Client-Bildschirm)"
ANZEIGE_PKGS=(xserver-xorg-core xserver-xorg-input-libinput xinit x11-xserver-utils matchbox-window-manager surf fonts-dejavu-core curl libgl1-mesa-dri)
if ! in_chroot dpkg -s "${ANZEIGE_PKGS[@]}" >/dev/null 2>&1; then
    rm -f "$ROOT/etc/resolv.conf"; cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"; chmod +x "$ROOT/usr/sbin/policy-rc.d"
    in_chroot apt-get update -q
    in_chroot apt-get install -y -q --no-install-recommends "${ANZEIGE_PKGS[@]}"
    in_chroot apt-get clean
    rm -f "$ROOT/usr/sbin/policy-rc.d" "$ROOT/etc/resolv.conf"; ln -sf ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"
fi
in_chroot id anzeige >/dev/null 2>&1 || in_chroot useradd --system --no-create-home --home-dir /tmp/anzeige --shell /usr/sbin/nologin anzeige
install -m 755 "$REPO_DIR/deploy/client/anzeige-session.sh" "$ROOT/usr/local/bin/vc-anzeige-session"
install -m 644 "$REPO_DIR/deploy/client/virtualcompany-anzeige.service" "$ROOT/etc/systemd/system/virtualcompany-anzeige.service"
in_chroot systemctl enable virtualcompany-anzeige >/dev/null

cleanup
trap - EXIT

if [[ $BUILD_IMAGE -eq 1 ]]; then
    echo "==> LTSP-Abbild neu bauen"
    ltsp image "$NAME"
    ltsp initrd
    echo
    echo "Fertig. Clients per PXE neu booten (laufende Clients laden das neue Abbild erst beim nächsten Start)."
else
    echo "Fertig (ohne Abbild). Danach: sudo ltsp image $NAME && sudo ltsp initrd"
fi
