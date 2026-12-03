"""KI-Modelle: der Master hält alle, ein Client holt sich seins beim Beitritt (nur Intranet).

Master:  `ModelCatalog` listet den Ordner `models/` (Dateiname, Größe, SHA-256) und der Webserver gibt die
         Dateien unter /models/<datei> heraus (mit Teil-Downloads, damit Abbrüche nichts kaputt machen).
Client:  `fetch_model` lädt die Datei in sein Arbeitsverzeichnis, prüft die Prüfsumme und meldet sie bei Ollama
         an (`import_model`). Beim Beenden wird alles gelöscht (siehe client.py).

Die Prüfsumme kann in einer Datei `<modell>.sha256` neben dem Modell stehen (Format wie `sha256sum`), sonst
rechnet der Master sie einmal aus und merkt sie sich.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable

from virtualcompany.common.intranet import require_intranet

log = logging.getLogger(__name__)
CHUNK = 1024 * 1024
HIDDEN_SUFFIXES = (".sha256", ".part", ".tmp")


class ModelError(Exception):
    """Modell nicht gefunden, Download oder Prüfsumme fehlgeschlagen."""


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


class ModelCatalog:
    def __init__(self, directory: str | os.PathLike, default_file: str = "", default_name: str = ""):
        self.dir = Path(directory)
        self.default_file = default_file
        self.default_name = default_name
        self._sums: dict[tuple[str, int, int], str] = {}
        self._lock = threading.Lock()

    def _sum(self, path: Path) -> str:
        st = path.stat()
        side = path.with_name(path.name + ".sha256")
        if side.exists():
            try:
                word = side.read_text().split()[0].lower()
                if len(word) == 64:
                    return word
            except (OSError, IndexError):
                pass
        key = (path.name, st.st_size, int(st.st_mtime))
        with self._lock:
            if key not in self._sums:
                self._sums[key] = sha256_file(path)
            return self._sums[key]

    def entries(self) -> list[dict[str, Any]]:
        if not self.dir.is_dir():
            return []
        out = []
        for p in sorted(self.dir.iterdir()):
            if not p.is_file() or p.name.startswith(".") or p.name.endswith(HIDDEN_SUFFIXES):
                continue
            out.append({"file": p.name, "size": p.stat().st_size, "sha256": self._sum(p),
                        "url": f"/models/{p.name}",
                        "name": self.default_name if p.name == self.default_file and self.default_name
                        else p.stem})
        return out

    def get(self, file: str) -> dict[str, Any] | None:
        return next((e for e in self.entries() if e["file"] == file), None)

    def default(self) -> dict[str, Any] | None:
        """Das Modell, das Clients beim Beitritt holen (None, wenn keins eingestellt oder vorhanden ist)."""
        return self.get(self.default_file) if self.default_file else None


def fetch_model(base_url: str, entry: dict[str, Any], dest_dir: str | os.PathLike, timeout: float = 60.0,
                progress: Callable[[int, int], None] | None = None) -> Path:
    """Modell vom Master holen. Gibt den Pfad der geprüften Datei zurück. Nur Intranet-Adressen."""
    base = require_intranet(base_url.rstrip("/"), "Master-Adresse für Modelle")
    name = os.path.basename(str(entry["file"]))
    if not name or name != entry["file"]:
        raise ModelError(f"ungültiger Modellname: {entry['file']!r}")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / name
    want = str(entry.get("sha256", "")).lower()
    if target.exists() and want and sha256_file(target) == want:
        return target                                   # schon da und unverändert
    part = dest_dir / f"{name}.part"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # keine Proxys im Intranet
    h = hashlib.sha256()
    total = int(entry.get("size", 0))
    done = 0
    try:
        with opener.open(urllib.request.Request(f"{base}{entry.get('url') or '/models/' + name}"),
                         timeout=timeout) as resp, open(part, "wb") as out:
            for chunk in iter(lambda: resp.read(CHUNK), b""):
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if total and done != total:
            raise ModelError(f"Modell {name}: {done} von {total} Bytes erhalten")
        if want and h.hexdigest() != want:
            raise ModelError(f"Modell {name}: Prüfsumme stimmt nicht")
        os.replace(part, target)
    except (OSError, ValueError) as e:
        raise ModelError(f"Modell {name} konnte nicht geholt werden: {e}") from e
    finally:
        part.unlink(missing_ok=True)
    return target


def link_blob(path: Path, models_dir: str) -> None:
    """Die Modelldatei als Hardlink in Ollamas Speicher legen: `ollama create` kopiert sie dann nicht.

    Ohne das liegt das Modell doppelt im RAM-Overlay der Clients. Geht der Link nicht (anderes Laufwerk),
    kopiert Ollama wie bisher selbst."""
    blobs = Path(models_dir) / "blobs"
    try:
        blobs.mkdir(parents=True, exist_ok=True)
        target = blobs / f"sha256-{sha256_file(path)}"
        if not target.exists():
            os.link(path, target)
    except OSError as e:
        logging.getLogger(__name__).warning("Modell nicht verlinkt, Ollama kopiert es: %s", e)


def import_model(path: str | os.PathLike, name: str, command: str = "",
                 runner: Callable[..., Any] | None = None) -> bool:
    """Eine geholte Modelldatei bei Ollama anmelden (`ollama create <name> -f Modelfile`).

    Gibt True zurück, wenn angemeldet wurde. Ohne Ollama oder bei anderen Dateien als .gguf tut sie nichts
    (False). `command` kann den Aufruf ersetzen; {name} und {modelfile} werden eingesetzt."""
    path = Path(path)
    run = runner or subprocess.run
    if not command and (path.suffix.lower() != ".gguf" or (runner is None and not shutil.which("ollama"))):
        return False
    modelfile = path.with_name(path.name + ".Modelfile")
    modelfile.write_text(f"FROM {path.resolve()}\n", encoding="utf-8")
    if not command and os.environ.get("OLLAMA_MODELS"):
        link_blob(path, os.environ["OLLAMA_MODELS"])
    template = command or "ollama create {name} -f {modelfile}"
    import shlex
    argv = [part.format(name=name, modelfile=str(modelfile), path=str(path)) for part in shlex.split(template)]
    result = run(argv, capture_output=True, text=True, timeout=1800)
    if getattr(result, "returncode", 0) != 0:
        raise ModelError(f"Modell {name} konnte nicht angemeldet werden: {getattr(result, 'stderr', '')[-300:]}")
    return True
