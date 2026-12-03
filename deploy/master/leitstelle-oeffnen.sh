#!/bin/sh
# Öffnet nach der Anmeldung am Master die Leitstelle im Browser, sobald der Dienst antwortet.
# Desktop des Masters dunkel
gsettings set org.gnome.desktop.interface color-scheme prefer-dark 2>/dev/null || true
gsettings set org.gnome.desktop.interface gtk-theme Yaru-dark 2>/dev/null || true
until curl -sf -o /dev/null --max-time 3 http://localhost:8080/; do sleep 2; done
exec firefox --new-window http://localhost:8080/
