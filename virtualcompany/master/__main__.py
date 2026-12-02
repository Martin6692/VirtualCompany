"""Startet den Master.

    python -m virtualcompany.master --config config/welt.toml

Zum Testen ohne Redis, mit Demo-Firma und Demo-Stadt:

    python -m virtualcompany.master --broker memory --demo --autostart --host 127.0.0.1

Mit der echten Engine (Chef-Agenten, Mitarbeiter, Bürger mit Bedürfnissen):

    python -m virtualcompany.master --broker memory --engine --autostart --host 127.0.0.1 \
        --config config/welt-voll.toml
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from virtualcompany.common.config import ConfigError, load_config
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import make_broker


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.master",
                                 description="VirtualCompany Master: Welt, Markt, Ledger, Dashboard")
    ap.add_argument("--config", default="config/welt.toml", help="Pfad zur Weltkonfiguration")
    ap.add_argument("--db", help="Pfad zur SQLite-Datei (überschreibt die Konfiguration)")
    ap.add_argument("--broker", choices=["redis", "memory"], help="Nachrichtenbus (überschreibt die Konfiguration)")
    ap.add_argument("--host", help="Adresse des Web-Servers")
    ap.add_argument("--port", type=int, help="Port des Web-Servers")
    ap.add_argument("--demo", action="store_true", help="Demo-Firma und Demo-Stadt im Master mitlaufen lassen")
    ap.add_argument("--engine", action="store_true",
                    help="echte Firmen- und Stadt-Knoten (Chef-Agenten, Bürger) im Master mitlaufen lassen")
    ap.add_argument("--model", help="Ollama-Modell für die Chefs im --engine-Betrieb (sonst nur Regeln)")
    ap.add_argument("--autostart", action="store_true",
                    help="Lobby überspringen und die Welt sofort starten (für Tests und --engine; "
                         "im Betrieb startet die Leitstelle die Simulation mit \"Start\")")
    ap.add_argument("--debug", action="store_true", help="ausführliches Log")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"Fehler in der Konfiguration: {e}", file=sys.stderr)
        return 2

    broker = make_broker(args.broker or config.broker_type, config.broker_url)
    world = build_world(config, db_path=args.db, broker=broker)

    if args.demo:
        from virtualcompany.demo import attach_demo_nodes
        attach_demo_nodes(broker, config)
        world.logs.add("master", "Demo-Knoten aktiv (regelbasierte Platzhalter)")

    if args.engine:
        from virtualcompany.engine import attach_engine_nodes
        factory = None
        llm = None
        if args.model:
            from virtualcompany.firm.llm import OllamaClient as _Client
            llm = _Client(args.model)
        if args.model:
            from virtualcompany.firm.llm import OllamaClient
            from virtualcompany.firm.strategy import OllamaStrategist, RuleStrategist

            def factory(cfg, _firm):
                return OllamaStrategist(cfg, client=OllamaClient(args.model), fallback=RuleStrategist(cfg))
        attach_engine_nodes(broker, config, strategist_factory=factory, llm=llm,
                            memory_dir=str(Path(config.db_path).parent / "gedaechtnis"))
        world.logs.add("master", "Engine-Knoten aktiv (Chef-Agenten und Bürger im Master-Prozess)")

    world.start_loop()
    if args.autostart:
        world.start()
    else:
        world.logs.add("master", "Lobby: Die Uhr steht. Clients melden sich und warten auf die Freigabe; "
                                 "\"Start\" in der Leitstelle startet die Simulation", tick=world.tick)

    app = create_app(world)
    host = args.host or config.web_host
    port = args.port or config.web_port
    logging.getLogger(__name__).info("Dashboard: http://%s:%s/", host, port)
    try:
        try:
            from waitress import serve
        except ImportError:
            app.run(host=host, port=port, threaded=True)
        else:
            serve(app, host=host, port=port, threads=16, ident="VirtualCompany")
    finally:
        if world.phase in ("running", "paused"):
            try:      # Beim Beenden des Masters noch einen Stichtag sichern, damit nichts verloren geht
                world.checkpoint("auto", "Beim Beenden des Masters", timeout=10)
            except Exception as e:
                logging.getLogger(__name__).warning("Letzter Stichtag nicht gesichert: %s", e)
        world.stop_loop()
        broker.close()
        world.ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
