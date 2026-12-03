#!/usr/bin/env bash
# Installiert bzw. aktualisiert die Master-Software auf Ubuntu 26.04 (oder 24.04).
#
#   sudo bash deploy/master/install.sh
#
# Mehrfach ausführbar: bei erneutem Aufruf wird nur der Code aktualisiert.
# Konfiguration, Datenbank und Redis-Passwort bleiben erhalten.
#
# Ergebnis:
#   /opt/virtualcompany              Programmcode + Python-Umgebung (.venv)
#   /etc/virtualcompany/welt.toml    Weltkonfiguration (beim ersten Mal aus config/ kopiert)
#   /etc/virtualcompany/env          Redis-Zugang (nur root und Dienst lesbar)
#   /var/lib/virtualcompany          Datenbank (welt.sqlite), saves/ (Savegames), models/ (KI-Modelle),
#                                    backup/ (tägliche Sicherung; besser auf ein zweites Laufwerk/USB zeigen lassen:
#                                    VC_BACKUP_PATH in /etc/virtualcompany/env, z. B. /mnt/backup)
#   Dienst: virtualcompany-master    Dashboard auf Port 8080
set -euo pipefail

APP_DIR=/opt/virtualcompany
ETC_DIR=/etc/virtualcompany
DATA_DIR=/var/lib/virtualcompany
SERVICE_USER=virtualcompany
SERVICE=virtualcompany-master
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if [[ $EUID -ne 0 ]]; then
    echo "Bitte mit sudo ausführen: sudo $0" >&2
    exit 1
fi

# In einer chroot-Umgebung (Einrichtung von außen, z. B. aus einer Live-Sitzung)
# läuft kein systemd: Dienste nur aktivieren, nicht starten.
IN_CHROOT=0
if systemd-detect-virt --chroot >/dev/null 2>&1; then
    IN_CHROOT=1
    echo "==> chroot erkannt: Dienste werden nur aktiviert, nicht gestartet"
fi

restart_service() {
    if [[ $IN_CHROOT -eq 0 ]]; then
        systemctl restart "$1"
    fi
}

echo "==> Pakete installieren"
apt-get update -q
# Redis heißt je nach Ubuntu-Version redis-server oder ist durch Valkey ersetzt
if apt-cache show redis-server >/dev/null 2>&1; then
    KV_PKG=redis-server; KV_CONF=/etc/redis/redis.conf; KV_SVC=redis-server
else
    KV_PKG=valkey-server; KV_CONF=/etc/valkey/valkey.conf; KV_SVC=valkey-server
fi
apt-get install -y -q python3 python3-venv rsync "$KV_PKG"

# Die Software braucht Python >= 3.11 (tomllib). Ubuntu 22.04 hat nur 3.10: dort Ubuntu 24.04 oder neuer nehmen.
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "FEHLER: $(python3 --version) ist zu alt, nötig ist Python >= 3.11 (Ubuntu 24.04 oder neuer)" >&2
    exit 1
fi

echo "==> Benutzer und Ordner"
id -u "$SERVICE_USER" >/dev/null 2>&1 || \
    useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
install -d -o root -g root -m 755 "$APP_DIR" "$ETC_DIR"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 750 "$DATA_DIR" "$DATA_DIR/models" "$DATA_DIR/backup"

echo "==> Programmcode nach $APP_DIR"
rsync -a --delete \
    --exclude .git --exclude .venv --exclude data/ --exclude '__pycache__' --exclude '.pytest_cache' \
    "$REPO_DIR/" "$APP_DIR/"

echo "==> Python-Umgebung"
[[ -x "$APP_DIR/.venv/bin/python" ]] || python3 -m venv "$APP_DIR/.venv"
if [[ -d "$REPO_DIR/wheelhouse" ]]; then
    echo "    Offline-Paketlager gefunden (wheelhouse): kein Internet nötig"
    WH_PY="$(cat "$REPO_DIR/wheelhouse/PYTHON_VERSION" 2>/dev/null || true)"
    MY_PY="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if [[ -n "$WH_PY" && "$WH_PY" != "$MY_PY" ]]; then
        echo "FEHLER: wheelhouse wurde mit Python $WH_PY gebaut, dieser Rechner hat $MY_PY." >&2
        echo "        make-wheelhouse.sh mit derselben Python-Version neu ausführen (siehe docs/16-installation.md)." >&2
        exit 1
    fi
    "$APP_DIR/.venv/bin/pip" install -q --no-index --find-links "$REPO_DIR/wheelhouse" -r "$APP_DIR/requirements.txt"
else
    "$APP_DIR/.venv/bin/pip" install -q --upgrade pip
    "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
fi

echo "==> Konfiguration"
if [[ ! -f "$ETC_DIR/welt.toml" ]]; then
    cp "$REPO_DIR/config/welt.toml" "$ETC_DIR/welt.toml"
    echo "    $ETC_DIR/welt.toml angelegt"
else
    echo "    $ETC_DIR/welt.toml existiert, bleibt unverändert"
fi

echo "==> Leitstelle beim Anmelden öffnen (nur mit Desktop)"
if command -v firefox >/dev/null 2>&1; then
    install -m 755 "$REPO_DIR/deploy/master/leitstelle-oeffnen.sh" /usr/local/bin/vc-leitstelle-oeffnen
    install -D -m 644 "$REPO_DIR/deploy/master/virtualcompany-leitstelle.desktop" /etc/xdg/autostart/virtualcompany-leitstelle.desktop
fi

echo "==> Redis/Valkey absichern ($KV_SVC)"
if [[ ! -f "$ETC_DIR/env" ]]; then
    PASS="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
    umask 077
    {
        echo "VC_REDIS_URL=redis://:${PASS}@127.0.0.1:6379/0"
        echo "VC_REDIS_PASSWORD=${PASS}"
    } > "$ETC_DIR/env"
    umask 022
    chown root:"$SERVICE_USER" "$ETC_DIR/env"
    chmod 640 "$ETC_DIR/env"
fi
# Orte für KI-Modelle und tägliche Sicherung (nur anlegen, wenn noch nicht eingestellt)
grep -q '^VC_MODELS_DIR=' "$ETC_DIR/env" || echo "VC_MODELS_DIR=$DATA_DIR/models" >> "$ETC_DIR/env"
grep -q '^VC_BACKUP_PATH=' "$ETC_DIR/env" || echo "VC_BACKUP_PATH=$DATA_DIR/backup" >> "$ETC_DIR/env"
PASS="$(grep '^VC_REDIS_PASSWORD=' "$ETC_DIR/env" | cut -d= -f2)"
# Eigener Block am Ende der Konfiguration, wird bei jedem Lauf erneuert.
# bind: auch aus dem Netz erreichbar (Clients), aber nur mit Passwort.
sed -i '/^# BEGIN virtualcompany/,/^# END virtualcompany/d' "$KV_CONF"
cat >> "$KV_CONF" <<EOF
# BEGIN virtualcompany (verwaltet von deploy/master/install.sh)
bind 0.0.0.0
protected-mode yes
requirepass ${PASS}
# END virtualcompany
EOF
systemctl enable "$KV_SVC" >/dev/null
restart_service "$KV_SVC"

echo "==> Dienst $SERVICE"
sed "s/@KV_SVC@/${KV_SVC}/" "$REPO_DIR/deploy/master/virtualcompany-master.service" \
    > /etc/systemd/system/$SERVICE.service
[[ $IN_CHROOT -eq 1 ]] || systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null
restart_service "$SERVICE"

# Firewall nur fürs LAN (optional): VC_LAN_CIDRS="192.168.67.0/24,192.168.1.0/24" sudo -E bash deploy/master/install.sh
# Erlaubt SSH (22), Leitstelle (8080) und Redis (6379) nur aus diesen Netzen; alles andere eingehend wird verworfen.
# Das Netz, aus dem du gerade per SSH arbeitest, MUSS in der Liste stehen, sonst sperrst du dich aus.
if [[ -n "${VC_LAN_CIDRS:-}" && $IN_CHROOT -eq 0 ]]; then
    echo "==> Firewall (ufw): nur $VC_LAN_CIDRS"
    apt-get install -y -q ufw
    ufw --force reset >/dev/null
    ufw default deny incoming >/dev/null
    ufw default allow outgoing >/dev/null
    IFS=',' read -ra LANS <<< "$VC_LAN_CIDRS"
    for net in "${LANS[@]}"; do
        net="${net// /}"
        for port in 22 8080 6379 2049 111 20048; do
            ufw allow from "$net" to any port "$port" proto tcp >/dev/null
        done
        ufw allow from "$net" to any port 111 proto udp >/dev/null
        ufw allow from "$net" to any port 2049 proto udp >/dev/null
        ufw allow from "$net" to any port 20048 proto udp >/dev/null
    done
    # PXE-Boot der Clients (LTSP): DHCP-Anfragen kommen von 0.0.0.0, deshalb nicht an eine Quelladresse gebunden.
    # dnsmasq lauscht nur auf der Client-Netzwerkkarte, das Heimnetz bekommt davon nichts mit.
    ufw allow 67/udp >/dev/null
    ufw allow 69/udp >/dev/null
    ufw --force enable >/dev/null
    # NFS: mountd bekommt sonst einen zufälligen Port, den die Firewall sperrt (Clients booten dann nicht).
    mkdir -p /etc/nfs.conf.d
    printf '[mountd]\nport=20048\n' > /etc/nfs.conf.d/50-virtualcompany.conf
    if systemctl cat nfs-server >/dev/null 2>&1; then systemctl restart nfs-mountd nfs-server; fi
    ufw status | sed 's/^/    /'
else
    echo "==> Firewall nicht verändert (zum Einrichten: VC_LAN_CIDRS=\"192.168.67.0/24\" setzen, siehe docs/16-installation.md)"
fi

if [[ $IN_CHROOT -eq 1 ]]; then
    echo
    echo "Fertig (chroot). Die Dienste starten beim nächsten Hochfahren automatisch."
    exit 0
fi

sleep 2
if systemctl is-active --quiet "$SERVICE"; then
    IP="$(hostname -I | awk '{print $1}')"
    echo
    echo "Fertig. Dashboard: http://${IP:-localhost}:8080/"
    echo "Log ansehen:      journalctl -u $SERVICE -f"
    echo
    echo "==> Vorabprüfung (scripts/preflight.py)"
    set -a; . "$ETC_DIR/env"; set +a
    "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/preflight.py" --config "$ETC_DIR/welt.toml" || \
        echo "Hinweis: Die Vorabprüfung meldet Fehler (siehe oben); Warnungen zum Modell sind vor dem Kopieren der Modelldatei normal." >&2
else
    echo "Dienst läuft nicht. Fehler ansehen mit: journalctl -u $SERVICE -n 50" >&2
    exit 1
fi
