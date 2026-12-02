"""Startet den Firmen-Knoten auf einem Client-PC.

    python -m virtualcompany.firm --node client-1

Der Knoten liest seine Firma aus der Weltkonfiguration (welt.toml, Eintrag mit node = "client-1"),
verbindet sich über Redis mit dem Master und arbeitet, bis er beendet wird.
Ohne --model entscheidet der Chef nach festen Regeln; mit --model fragt er zusätzlich ein
lokales Sprachmodell (Ollama im Intranet) nach Ideen und Preisstrategie.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

from virtualcompany.common.config import ConfigError, load_config
from virtualcompany.common.intranet import NotIntranetError
from virtualcompany.firm.llm import DEFAULT_URL, OllamaClient
from virtualcompany.firm.memory import FirmMemory
from virtualcompany.firm.node import FirmNode
from virtualcompany.firm.strategy import OllamaStrategist, RuleStrategist
from virtualcompany.master.broker import make_broker


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.firm", description="VirtualCompany Firmen-Knoten")
    ap.add_argument("--node", default=os.environ.get("VC_NODE"), help="Name dieses Knotens (Umgebungsvariable VC_NODE)")
    ap.add_argument("--config", default=os.environ.get("VC_CONFIG", "config/welt.toml"))
    ap.add_argument("--model", default=os.environ.get("VC_MODEL"), help="Ollama-Modell für den Chef (leer = nur Regeln)")
    ap.add_argument("--ollama-url", default=os.environ.get("VC_OLLAMA_URL", DEFAULT_URL))
    ap.add_argument("--memory-dir", default=os.environ.get("VC_MEMORY_DIR", "data/runtime/gedaechtnis"))
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)
    if not args.node:
        ap.error("--node fehlt (oder Umgebungsvariable VC_NODE setzen)")

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
        firm = next((f for f in config.firms if f.node == args.node), None)
        if firm is None:
            print(f"In {args.config} gibt es keine Firma für den Knoten '{args.node}'. Vorhanden: "
                  f"{', '.join(f.node for f in config.firms) or 'keine'}", file=sys.stderr)
            return 2
        strategist = RuleStrategist(config)
        if args.model:
            strategist = OllamaStrategist(config, client=OllamaClient(args.model, args.ollama_url),
                                          fallback=strategist)
        broker = make_broker(config.broker_type, config.broker_url)
    except (ConfigError, NotIntranetError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # Redis nicht erreichbar u. Ä.
        print(f"Keine Verbindung zum Master-Bus: {e}", file=sys.stderr)
        return 3

    node = FirmNode(broker, firm, config, strategist=strategist,
                    memory=FirmMemory(os.path.join(args.memory_dir, f"{firm.id}.json")))
    node.start()
    logging.getLogger(__name__).info("Firma '%s' (%s) läuft, Gehirn: %s", firm.name, firm.id, strategist.name)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    node.stop()
    broker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
