#!/bin/sh
# X-Sitzung des Client-Bildschirms: Vollbild-Browser mit der Firma/Stadt dieses Rechners.
# Läuft als root unter xinit; der Browser selbst läuft als Benutzer "anzeige".
. /etc/virtualcompany/client.env
ID="$(cd /opt/virtualcompany && .venv/bin/python -c 'from virtualcompany.common.identity import machine_id; print(machine_id())')"
URL="$VC_MASTER_URL/anzeige/$ID"
xset s off -dpms s noblank
xhost +SI:localuser:anzeige >/dev/null
matchbox-window-manager -use_titlebar no &
install -d -o anzeige -m 700 /tmp/anzeige
# Erst starten, wenn der Master antwortet, sonst bliebe eine Fehlerseite stehen.
until curl -sf -o /dev/null --max-time 3 "$URL"; do sleep 3; done
# Ohne Grafikbeschleunigung (VM, alte Karten) bleibt WebKit sonst schwarz.
exec runuser -u anzeige -- env WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1 LIBGL_ALWAYS_SOFTWARE=1 HOME=/tmp/anzeige DISPLAY="$DISPLAY" surf -F "$URL"
