#!/usr/bin/env bash
# Lädt alle Python-Pakete der Master-Software in einen Ordner "wheelhouse".
# Einmal an einem Rechner MIT Internet ausführen (z. B. am Windows-PC mit WSL oder auf einem
# Ubuntu-Laptop), den Ordner dann per USB-Stick in das Projekt auf dem Master kopieren.
# deploy/master/install.sh erkennt den Ordner und installiert ohne Internet.
#
#   bash deploy/offline/make-wheelhouse.sh
#   PYTHON=python3.12 bash deploy/offline/make-wheelhouse.sh      # bestimmte Python-Version
#
# Wichtig: Der Rechner braucht dieselbe Python-Version (Minor, z. B. 3.12) und Plattform (Linux x86_64) wie der
# Master und der Client. install.sh vergleicht die Version aus wheelhouse/PYTHON_VERSION und bricht bei Abweichung ab.
# Ubuntu 24.04: Python 3.12, Ubuntu 26.04: Python 3.13/3.14. Python >= 3.11 ist Pflicht.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

PYTHON="${PYTHON:-python3}"
if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "FEHLER: $("$PYTHON" --version 2>&1) ist zu alt, nötig ist Python >= 3.11" >&2
    exit 1
fi
if [[ "$(uname -s)" != "Linux" ]]; then
    echo "WARNUNG: Dies ist kein Linux-Rechner. Die Pakete passen nur zum Master, wenn dort dasselbe Python und" >&2
    echo "         dieselbe Plattform läuft. Besser unter Linux (oder WSL mit Ubuntu) ausführen." >&2
fi

rm -rf wheelhouse
# Nur fertige Pakete (wheels): auf dem Master gibt es keinen Compiler und kein Internet.
"$PYTHON" -m pip download --only-binary=:all: -r requirements.txt -d wheelhouse
# Zur Sicherheit pip selbst mitnehmen (für venvs ohne ensurepip-Wheel)
"$PYTHON" -m pip download --only-binary=:all: pip setuptools wheel -d wheelhouse >/dev/null 2>&1 || true

"$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])' > wheelhouse/PYTHON_VERSION
# Prüfsummen, damit man nach dem USB-Transport auf dem Master kontrollieren kann: (cd wheelhouse && sha256sum -c SHA256SUMS)
(cd wheelhouse && sha256sum -- *.whl > SHA256SUMS)

# Gegenprobe: lässt sich alles ohne Internet in eine leere Umgebung installieren?
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
"$PYTHON" -m venv "$TMP/venv"
"$TMP/venv/bin/pip" install -q --no-index --find-links wheelhouse -r requirements.txt
"$TMP/venv/bin/python" -c 'import flask, waitress, redis; print("Gegenprobe ok")'

echo "Fertig: $(find wheelhouse -name '*.whl' | wc -l) Pakete in ./wheelhouse (Python $(cat wheelhouse/PYTHON_VERSION))"
