"""Lokales Sprachmodell über Ollama – nur im Intranet.

Ollama läuft auf einem Rechner im eigenen Netz (normalerweise auf jedem Client
selbst oder auf dem Master). Es gibt keinerlei Internetzugriff: Die Adresse wird
vom Intranet-Wächter geprüft, die Modelle liegen vorab lokal.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

from virtualcompany.common.console import current_label
from virtualcompany.common.intranet import require_intranet

DEFAULT_URL = "http://127.0.0.1:11434"
STREAM_EVERY = 0.5          # Sekunden zwischen zwei Zwischenständen an den Beobachter
CONSOLE_LIMIT = 6000        # Zeichen je Anfrage bzw. Antwort in der Anzeige


class LLMError(Exception):
    """Das Sprachmodell ist nicht erreichbar oder antwortet nicht brauchbar."""


class OllamaClient:
    def __init__(self, model: str, url: str = DEFAULT_URL, timeout: float = 120.0, temperature: float = 0.4):
        self.model = model
        self.url = require_intranet(url.rstrip("/"), "Ollama-Adresse")
        self.timeout = timeout
        self.temperature = temperature
        # Beobachter (KI-Konsole): bekommt Anfrage, wachsende Antwort und Ende jedes Aufrufs
        self.observer: Callable[[dict[str, Any]], None] | None = None

    def chat(self, messages: list[dict[str, str]], json_mode: bool = True) -> str:
        observer = self.observer
        payload = {"model": self.model, "messages": messages, "stream": observer is not None,
                   "options": {"temperature": self.temperature}}
        if json_mode:
            payload["format"] = "json"
        body = json.dumps(payload).encode()
        req = urllib.request.Request(f"{self.url}/api/chat", data=body,
                                     headers={"Content-Type": "application/json"})
        # Keine Proxys: das Intranet wird direkt angesprochen
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        call, started = uuid.uuid4().hex[:12], time.monotonic()
        parts: list[str] = []

        def show(state: str, **extra: Any) -> None:
            if observer is None:
                return
            try:
                observer({"call": call, "who": who, "state": state, "text": "".join(parts)[-CONSOLE_LIMIT:],
                          "seconds": round(time.monotonic() - started, 1), **extra})
            except Exception:                       # die Anzeige darf das Denken nie stören
                logging.getLogger(__name__).debug("KI-Konsole nicht erreichbar", exc_info=True)

        who = current_label()
        show("running", prompt="\n".join(f"[{m.get('role')}] {m.get('content')}" for m in messages)[:CONSOLE_LIMIT])
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                if observer is None:
                    return str(json.loads(resp.read())["message"]["content"])
                last = 0.0
                for line in resp:
                    if not line.strip():
                        continue
                    piece = json.loads(line)
                    if "error" in piece:
                        raise ValueError(piece["error"])
                    parts.append(str(piece.get("message", {}).get("content", "")))
                    if piece.get("done"):
                        show("done")
                        return "".join(parts)
                    if time.monotonic() - last >= STREAM_EVERY:
                        last = time.monotonic()
                        show("running")
                raise ValueError("Antwort bricht ab")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            show("error", error=str(e))
            raise LLMError(f"Ollama nicht erreichbar: {e}") from e
        except (KeyError, ValueError) as e:
            show("error", error=str(e))
            raise LLMError(f"unerwartete Antwort von Ollama: {e}") from e
