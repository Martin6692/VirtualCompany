"""Nachrichtenformat zwischen Master und Knoten (Firmen, Stadt-PC).

Jede Nachricht ist ein JSON-Objekt:

    {
      "id":       "a1b2...",          eindeutige Nachrichten-ID
      "type":     "order",            Nachrichtentyp (siehe unten)
      "sender":   "client-1",         Knoten, der sendet ("master" für den Master)
      "tick":     42,                 Welt-Tick zum Sendezeitpunkt (falls bekannt)
      "ts":       "2026-12-01T...",   echte Uhrzeit (UTC)
      "reply_to": "c3d4..." | null,   ID der Anfrage, auf die geantwortet wird
      "data":     { ... }             Inhalt
    }

Kanäle siehe docs/02-master-software.md.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

# --- Kanäle -------------------------------------------------------------------
CH_TICK = "world.tick"        # Master -> alle: neuer Tick, Preise, Ereignisse
CH_EVENT = "world.event"      # Master -> alle: Ereignis gestartet/beendet
CH_TRADES = "world.trades"    # Master -> alle: Abschlüsse des letzten Ticks
CH_INBOX = "master.inbox"     # Knoten -> Master: alle Anfragen


def ch_reply(node: str) -> str:
    """Master -> ein Knoten: Antworten, Kontostände, Ausführungen."""
    return f"reply.{node}"


def ch_control(node: str) -> str:
    """Master -> ein Knoten: Steuerbefehle (pause, resume, reset)."""
    return f"control.{node}"


# --- Nachrichtentypen Knoten -> Master ------------------------------------------
T_HELLO = "hello"          # {role, agents}
T_STATUS = "status"        # {tasks, agents, ...} frei, wird in der Ansicht gezeigt
T_LOG = "log"              # {text, level, agent}
T_CONSOLE = "console"      # {call, who, state, prompt?, text, seconds}: Live-Mitschrift eines Modellaufrufs
T_ORDER = "order"          # {account, good, side: buy|sell, qty, limit, ttl}
T_CANCEL = "cancel"        # {account, order_id}
T_PRODUCE = "produce"      # {account, recipe, runs}
T_CONSUME = "consume"      # {account, good, qty, memo}
T_TRANSFER = "transfer"    # {from, to, amount, memo}
T_IDEA = "idea"            # {account, kind, title, ...}
T_JOBS = "jobs"            # {account, slots, wage}: Firma schreibt Stellen aus (Lohn je Beschäftigtem und Tick)
T_APPLY = "apply"          # {city, people: [{id, min_wage, skill}]}: arbeitslose Bürger bewerben sich
T_QUIT = "quit"            # {city, ids}: Bürger kündigen
T_ANSWER = "answer"        # {ask_id, agent, text, activity}: Antwort einer Person auf eine Frage
T_GOSSIP = "gossip"        # {from_city, items: [{rumor, from_name}], to_city?}: Gerüchte in andere Städte (Master leitet weiter)
T_APPLY_CREDIT = "apply_credit"  # {kind: firma|stadt|buerger, account|city+cid, amount, term_days, purpose, wealth}
T_SAVINGS = "savings"      # {account, action: deposit|withdraw, amount}: Sparkonto der Zentralbank
T_ASSIGN = "assign"        # {machine, mac, hostname, hardware, beat, node}: Rechner meldet sich / Lebenszeichen
T_STATE = "state"          # Knoten -> Master: {checkpoint, tick, state}: Stand zum Stichtag
T_WIPED = "wiped"          # Rechner -> Master: {machine, ok, errors}: alles gelöscht, fährt jetzt herunter
T_MOVE = "move"            # {from_city, to_city, amount, household, persons}: ein Haushalt zieht in eine andere Stadt
T_WEALTH = "wealth"        # {city, parent_balance, rows}: Haushalts- und Personenkonten (Sicht der Zentralbank)
T_PATENT = "patent"        # {account, action: file|offer|license|status, product, fee}: Patentregister
T_FOUND_FIRM = "found_firm"  # {city, citizen, name, product, savings, loan}: Bürger gründet in einem freien Platz

# --- Nachrichtentypen Master -> Knoten ------------------------------------------
T_TICK = "tick"
T_RESULT = "result"        # Antwort auf eine Anfrage
T_ACCOUNTS = "accounts"    # Kontostände/Lager der eigenen Konten, nach jedem Tick
T_FILL = "fill"            # eine eigene Order wurde (teilweise) ausgeführt
T_ORDER_CLOSED = "order_closed"  # Order abgelaufen oder verworfen
T_CONTROL = "control"
T_EVENT = "event"
T_TRADES = "trades"
T_PAYROLL = "payroll"      # Master -> Stadt: {city, paid: {id: Netto}, employed: {id: Firma}}
T_ASK = "ask"              # Master -> Knoten: {ask_id, agent, question} Frage an eine Person
T_CREDIT_RESULT = "credit_result"  # Master -> Knoten: {event: installment|reminder|insolvency|paid_off|savings_interest, ...}
T_ASSIGNMENT = "assignment"  # Master -> Rechner: Rolle (node, role), Weltkonfiguration, Stand, Modell
T_CHECKPOINT = "checkpoint"  # Master -> Knoten: {checkpoint, tick, final}: "Stichtag bei Tick N", Stand schicken
T_RESTORE = "restore"      # Master -> Knoten: {tick, state}: diesen Stand laden (Savegame geladen, Master-Neustart)
T_WIPE = "wipe"            # Master -> Rechner: {reason, shutdown}: alle lokalen Daten löschen und herunterfahren
T_MIGRANT = "migrant"      # Master -> Stadt: {city, from_city, amount, household, persons}: Zuzug (Bürger-Übergabe)
T_CATALOG = "catalog"      # Master -> Knoten: {goods: [...], recipes: [...]} neu in den Katalog/die Welt aufgenommen
T_VACANCY = "vacancy"      # Master -> Stadt: {slots: [{firm, node, since}], min_capital}: freie Firmenplätze
T_FOUNDED = "founded"      # Master -> Firmen-Knoten: {firm, name, founder, recipes, capital}: neue Firma im Platz
T_INSOLVENT = "insolvent"  # Master -> Firmen-Knoten: {firm, reason}: Insolvenzverfahren eröffnet, Platz frei


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_message(type_: str, sender: str, data: dict[str, Any] | None = None,
                 tick: int | None = None, reply_to: str | None = None) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "type": type_,
        "sender": sender,
        "tick": tick,
        "ts": now_iso(),
        "reply_to": reply_to,
        "data": data or {},
    }


def encode(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def decode(raw: str | bytes) -> dict[str, Any]:
    """JSON lesen und Grundform prüfen. Wirft ValueError bei kaputten Nachrichten."""
    try:
        msg = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"kein gültiges JSON: {e}") from e
    if not isinstance(msg, dict):
        raise ValueError("Nachricht ist kein JSON-Objekt")
    if not isinstance(msg.get("type"), str) or not isinstance(msg.get("sender"), str):
        raise ValueError("Nachricht ohne 'type' oder 'sender'")
    if not isinstance(msg.get("data", {}), dict):
        raise ValueError("'data' muss ein Objekt sein")
    msg.setdefault("data", {})
    return msg
