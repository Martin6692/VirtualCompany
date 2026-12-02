"""Startet den Stadt-Knoten (Stadt-PC).

    python -m virtualcompany.city --node stadt-pc

Der Knoten simuliert alle Städte, die in welt.toml diesem Knoten zugeordnet sind.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

from virtualcompany.city.node import CityNode
from virtualcompany.common.config import ConfigError, load_config
from virtualcompany.common.intranet import NotIntranetError
from virtualcompany.master.broker import make_broker


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.city", description="VirtualCompany Stadt-Knoten")
    ap.add_argument("--node", default=os.environ.get("VC_NODE", "stadt-pc"))
    ap.add_argument("--config", default=os.environ.get("VC_CONFIG", "config/welt.toml"))
    ap.add_argument("--seed", type=int, help="Zufallsstart (gleicher Wert = gleiche Bürger)")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
        broker = make_broker(config.broker_type, config.broker_url)
        node = CityNode(broker, args.node, config, seed=args.seed)
    except (ConfigError, NotIntranetError, ValueError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"Keine Verbindung zum Master-Bus: {e}", file=sys.stderr)
        return 3
    node.start()
    logging.getLogger(__name__).info("Stadt-Knoten '%s' läuft: %s", args.node,
                                     ", ".join(f"{s.city.name} ({s.city.citizens} Bürger)" for s in node.cities.values()))
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    broker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
