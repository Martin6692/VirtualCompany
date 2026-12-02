"""Lokales Sprachmodell über Ollama – nur im Intranet.

Ollama läuft auf einem Rechner im eigenen Netz (normalerweise auf jedem Client
selbst oder auf dem Master). Es gibt keinerlei Internetzugriff: Die Adresse wird
vom Intranet-Wächter geprüft, die Modelle liegen vorab lokal.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from virtualcompany.common.intranet import require_intranet

DEFAULT_URL = "http://127.0.0.1:11434"


class LLMError(Exception):
    """Das Sprachmodell ist nicht erreichbar oder antwortet nicht brauchbar."""


class OllamaClient:
    def __init__(self, model: str, url: str = DEFAULT_URL, timeout: float = 120.0, temperature: float = 0.4):
        self.model = model
        self.url = require_intranet(url.rstrip("/"), "Ollama-Adresse")
        self.timeout = timeout
        self.temperature = temperature

    def chat(self, messages: list[dict[str, str]], json_mode: bool = True) -> str:
        payload = {"model": self.model, "messages": messages, "stream": False,
                   "options": {"temperature": self.temperature}}
        if json_mode:
            payload["format"] = "json"
        body = json.dumps(payload).encode()
        req = urllib.request.Request(f"{self.url}/api/chat", data=body,
                                     headers={"Content-Type": "application/json"})
        # Keine Proxys: das Intranet wird direkt angesprochen
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read())
            return str(payload["message"]["content"])
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError(f"Ollama nicht erreichbar: {e}") from e
        except (KeyError, ValueError) as e:
            raise LLMError(f"unerwartete Antwort von Ollama: {e}") from e
