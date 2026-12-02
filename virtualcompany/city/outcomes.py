"""Entscheidungen der Bürger ausführen (Ergebnisse des Bürger-Geists, ``CityMind.take_outcomes()``).

Der Bürger-Geist (city/mind.py) entscheidet, die Stadt-Knoten setzen um:

| Entscheidung      | Wirkung                                                                           |
|-------------------|-----------------------------------------------------------------------------------|
| job_change        | Kündigung beim Master (``quit``); die Bewerbung geht bevorzugt an die empfohlene  |
|                   | Firma (Feld ``prefer`` in der Bewerbermeldung, der Master berücksichtigt es)      |
| move              | ganzer Haushalt zieht in eine andere Stadt (``move`` über den Master)             |
| loan              | Kreditantrag an die Zentralbank (``apply_credit``)                                |
| child             | Kind im Haushalt (life.py), sonst Absage                                          |
| found_firm        | Firmengründung in einem freien Platz (``found_firm``), sonst Vermerk              |

Alles ist best effort: Fehlschläge werden als Erinnerung des Bürgers festgehalten, nie als Ausnahme.
"""

from __future__ import annotations

import logging
import random
from typing import Any

from virtualcompany.common import messages as m

log = logging.getLogger(__name__)

PREFER_TICKS = 72            # so lange gilt die empfohlene Firma bei der Bewerbung
LOAN_WAGE_DAYS_TICKS = 80    # Kredit: so viele Referenzlöhne (Cent) wie Wunschbetrag


def recommend_firm(node: Any, st: Any, cid: int) -> str | None:
    """Empfohlene Firma für einen Jobwechsel: beste Mischung aus Lohn und eigener Meinung, nicht der
    bisherige Arbeitgeber. None, wenn der Stadt-Knoten keine Firmen kennt (offene Bewerbung)."""
    e = st.engine
    c = e.by_id(cid)
    mind = e.minds.minds.get(cid)
    ref = max(1, e.config.reference_wage)
    best: tuple[float, str] | None = None
    for fid, f in sorted(st.firm_ctx.items()):
        if c is not None and fid == c.employer:
            continue
        score = float(f.get("wage", 0)) / ref + (mind.opinions.get(f"firma:{fid}", 0.0) if mind else 0.0)
        if best is None or score > best[0]:
            best = (score, fid)
    return best[1] if best else None


def apply_outcomes(node: Any, st: Any) -> int:
    """Alle abgeholten Entscheidungen einer Stadt umsetzen. Gibt die Zahl der ausgeführten Handlungen zurück."""
    e = st.engine
    done = 0
    for o in e.minds.take_outcomes():
        try:
            if o.kind == "job_change" and o.choice == "kuendigen":
                done += _job_change(node, st, o)
            elif o.kind == "move" and o.choice == "umziehen":
                done += _move(node, st, o)
            elif o.kind == "loan" and o.choice == "kredit":
                done += _loan(node, st, o)
            elif o.kind == "child" and o.choice == "kind":
                done += _child(node, st, o)
            elif o.kind == "found_firm" and o.choice == "gruenden":
                done += _found(node, st, o)
        except Exception:                      # eine misslungene Entscheidung darf die Stadt nicht anhalten
            log.exception("Entscheidung %s von Bürger %s in %s nicht ausgeführt", o.kind, o.citizen, st.city.id)
    return done


def _note(st: Any, cid: int, text: str, importance: float = 0.4) -> None:
    e = st.engine
    mind = e.minds.get(cid)
    if mind is not None:
        mind.remember(e.minds.now, "entscheidung", text, importance, -0.2)


def _job_change(node: Any, st: Any, o: Any) -> int:
    e = st.engine
    c = e.by_id(o.citizen)
    if c is None:
        return 0
    fid = recommend_firm(node, st, c.id)
    if fid:
        st.prefer[c.id] = (fid, node.tick + PREFER_TICKS)
    was = bool(c.employed)
    c.employed, c.employer, c.wage = False, "", 0
    if was and st.labor_active:
        node.send(m.T_QUIT, {"city": st.city.id, "ids": [c.id]})
    return 1


def _move(node: Any, st: Any, o: Any) -> int:
    e = st.engine
    life = e.life
    p = life.persons.get(o.citizen)
    dests = [c for c in e.config.cities if c.id != st.city.id]
    if not life.enabled or p is None or not dests:
        _note(st, o.citizen, "Ich wollte wegziehen, aber es ging nicht")
        return 0
    dest = random.Random(f"umzug:{st.city.id}:{o.citizen}:{o.t}").choice(dests)
    leavers: list[int] = []
    household = p.household
    members = list(life.households[household].members)
    payload = life.emigrate(household, dest.id, leavers)
    for cid in members:                        # ihre Köpfe ziehen mit (in der Zielstadt entstehen neue)
        e.minds.minds.pop(cid, None)
        st.prefer.pop(cid, None)
    e.minds.pending = [r for r in e.minds.pending if r.citizen not in members]
    if leavers and st.labor_active:
        node.send(m.T_QUIT, {"city": st.city.id, "ids": leavers})
    from virtualcompany.city.life import _move_result
    node.send(m.T_MOVE, payload, on_result=_move_result(node, st, payload))
    return 1


def _loan(node: Any, st: Any, o: Any) -> int:
    e = st.engine
    amount = int(e.config.reference_wage * LOAN_WAGE_DAYS_TICKS)
    node.request_credit(st.city.id, o.citizen, amount, 14, "Entscheidung des Bürgers")
    return 1


def _child(node: Any, st: Any, o: Any) -> int:
    kid = st.engine.life.request_child(o.citizen)
    if kid is None:
        _note(st, o.citizen, "Wir wünschten uns ein Kind, aber es hat nicht geklappt", 0.5)
        return 0
    node.log(f"{st.city.name}: {st.engine.by_id(kid).name} wurde geboren (Wunschkind)")
    return 1


def _found(node: Any, st: Any, o: Any) -> int:
    c = st.engine.by_id(o.citizen)
    if c is None:
        return 0
    if not node.found_firm_for(st, c):
        _note(st, o.citizen, "Ich wollte eine Firma gründen, aber es ging nicht (kein freier Platz oder zu wenig Geld)")
        return 0
    return 1
