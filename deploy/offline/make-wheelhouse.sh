#!/usr/bin/env bash
# Lädt alle Python-Pakete der Master-Software in einen Ordner "wheelhouse".
# Einmal an einem Rechner MIT Internet ausführen (z. B. am Windows-PC mit WSL oder auf einem
# Ubuntu-Laptop), den Ordner dann per USB-Stick in das Projekt auf dem Master kopieren.
# deploy/master/install.sh erkennt den Ordner und installiert ohne Internet.
#
#   bash deploy/offline/make-wheelhouse.sh
#
# Wichtig: Der Rechner sollte dieselbe Python-Version wie der Master haben (Ubuntu 26.04: Python 3.13/3.14).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
rm -rf wheelhouse
python3 -m pip download -r requirements.txt -d wheelhouse
echo "Fertig: $(ls wheelhouse | wc -l) Pakete in ./wheelhouse"
