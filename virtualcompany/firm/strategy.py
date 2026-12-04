"""Strategie des Chefs: Ideen, Ziele, Preisgefühl.

Zwei Gehirne mit derselben Schnittstelle:

- RuleStrategist: regelbasiert, immer verfügbar, deterministisch.
- OllamaStrategist: fragt ein lokales Sprachmodell (Ollama im Intranet) nach Ideen und
  Preisstrategie. Fällt das Modell aus oder antwortet Unsinn, gilt die Regel-Antwort.

Auch Vorschläge des Modells werden vom Chef auf Machbarkeit und Kosten geprüft,
bevor sie an den Master gehen. Der Master prüft ein zweites Mal.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from virtualcompany.common.console import llm_label
from virtualcompany.common.config import Config
from virtualcompany.firm.llm import LLMError, OllamaClient
from virtualcompany.firm.planner import Planner

log = logging.getLogger(__name__)

MAX_IDEAS = 3
IDEA_BUDGET_SHARE = 0.4      # eine Idee darf höchstens so viel vom Kontostand kosten
BIAS_RANGE = (0.8, 1.25)
INVEST_PAYBACK_DAYS = 100    # Erweiterung lohnt, wenn sie sich in so vielen Tagen aus dem Mehrertrag bezahlt macht
INVEST_DEBT_SHARE = 1.5      # Schulden einschließlich der neuen Investition höchstens so viel mal Kontostand
INVEST_MIN_UTILIZATION = 0.75
INVEST_CASH_SHARE = 0.05         # Investitionen bis zu diesem Anteil des Kontostands zahlt der Chef bar, größere auf Kredit
INVEST_THIN_STOCK_TICKS = 12     # weniger Lager als so viele Ticks Absatz gilt als Nachfragedruck
INVEST_STAFFED_SHARE = 0.85      # so viel der ausgeschriebenen Stellen muss besetzt sein, bevor die Anlage wächst


@dataclass
class FirmContext:
    """Was der Chef über seine Firma und die Welt weiß."""
    tick: int
    firm_id: str
    firm_name: str
    balance: int
    holdings: dict[str, int]
    capacity: int
    utilization: float                 # 0..1, Mittel der letzten Ticks
    allowed: list[str]
    prices: dict[str, int]
    market: dict[str, dict[str, Any]]
    sales_rate: dict[str, float]       # verkaufte Einheiten pro Tick
    sell_through: dict[str, float]     # 0..1, Anteil des Angebots, der verkauft wurde
    profit_day: int                    # Gewinn/Verlust der letzten 24 Ticks (Cent)
    wage: int
    goals: list[str] = field(default_factory=list)
    lessons: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    applicants: int = 0                # arbeitslose Bewerber im Arbeitsmarkt (Personal für eine Erweiterung)
    employees: int = 0
    slots: int = 0
    debt: int = 0                      # offene Kredite der Firma (Cent)


@dataclass
class Review:
    ideas: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""
    goals: list[str] = field(default_factory=list)
    price_bias: dict[str, float] = field(default_factory=dict)
    source: str = "regeln"


class RuleStrategist:
    name = "regeln"

    def __init__(self, config: Config):
        self.config = config
        self.planner = Planner(config)

    # --- Einschätzung ----------------------------------------------------------
    def vet(self, idea: dict[str, Any], ctx: FirmContext) -> str | None:
        """None = in Ordnung, sonst Begründung der Ablehnung."""
        kind = idea.get("kind")
        if kind == "new_product":
            r = self.config.recipes.get(str(idea.get("recipe")))
            if r is None:
                return "Rezept unbekannt"
            if r.id in ctx.allowed:
                return "Rezept schon vorhanden"
            if r.unlock_cost > ctx.balance * IDEA_BUDGET_SHARE:
                return "zu teuer für den Kontostand"
            return None
        if kind == "investment":
            labor = int(idea.get("labor", 0))
            cost = labor * self.config.investment_cost_per_labor
            if not 1 <= labor <= 20:
                return "ungültige Arbeitsmenge"
            if idea.get("credit"):          # mit Kredit bezahlt: Verschuldung begrenzen, Rendite muss stimmen
                if ctx.debt + cost > ctx.balance * INVEST_DEBT_SHARE:
                    return "zu viele Schulden für den Kontostand"
                if self.payback_days(ctx) > INVEST_PAYBACK_DAYS:
                    return "Rendite zu schwach für einen Kredit"
                return None
            if cost > ctx.balance * IDEA_BUDGET_SHARE:
                return "zu teuer für den Kontostand"
            return None
        if kind in ("marketing", "strategy", "note"):
            return None
        return "unbekannte Art"

    def _opportunity(self, rid: str, ctx: FirmContext) -> float:
        """Geschätzter Gewinn pro Arbeitseinheit eines Rezepts, mit Bonus bei unbefriedigter Nachfrage."""
        r = self.config.recipes[rid]
        revenue = ctx.prices.get(r.product, self.config.goods[r.product].base_price) * r.output
        cost = self.planner.run_cost(r, ctx.prices, ctx.wage)
        per_labor = (revenue - cost) / max(1, r.labor)
        info = ctx.market.get(r.product, {})
        if info.get("best_bid") and not info.get("best_ask"):
            per_labor *= 1.5     # jemand will kaufen, niemand verkauft
        return per_labor

    def payback_days(self, ctx: FirmContext, labor: int = 1) -> float:
        """Tage, bis sich eine Erweiterung um `labor` Arbeitseinheiten aus dem Mehrertrag bezahlt macht
        (Wertschöpfung je Arbeitseinheit minus Lohn). Ohne Mehrertrag: unendlich."""
        margin = self.planner.value_added_per_labor(ctx.allowed, ctx.prices) - ctx.wage
        if margin <= 0:
            return float("inf")
        return self.config.investment_cost_per_labor / (margin * 24)

    def _facility_is_binding(self, ctx: FirmContext) -> bool:
        """Mehr Anlagen helfen nur, wenn die Firma schon die ganze Anlage besetzt hat (Stellen = Kapazität und
        fast alle besetzt). Fehlt es an Personal, bringt zusätzliche Kapazität nichts."""
        wpl = max(1, self.config.workers_per_labor)
        if ctx.slots <= 0:
            return True                      # Firma ohne Arbeitsmarkt (Demo): keine Belegschaftsgrenze
        return ctx.slots >= ctx.capacity * wpl and ctx.employees >= INVEST_STAFFED_SHARE * ctx.slots

    def review(self, ctx: FirmContext) -> Review:
        ideas: list[dict[str, Any]] = []
        bias: dict[str, float] = {}

        # Preisgefühl: überall ausverkauft -> etwas teurer, Ladenhüter -> etwas billiger
        for g, st in ctx.sell_through.items():
            if st >= 0.95:
                bias[g] = 1.05
            elif st <= 0.3:
                bias[g] = 0.93

        # Neues Produkt: bestes noch nicht freigeschaltetes Rezept mit positivem Ergebnis
        current = [self._opportunity(rid, ctx) for rid in ctx.allowed if rid in self.config.recipes]
        best_now = max(current, default=0.0)
        candidates = []
        for rid, r in self.config.recipes.items():
            if rid in ctx.allowed or r.unlock_cost <= 0:
                continue
            opp = self._opportunity(rid, ctx)
            if opp > 0 and opp >= 0.6 * best_now:
                candidates.append((opp, rid))
        for _opp, rid in sorted(candidates, reverse=True)[:1]:
            r = self.config.recipes[rid]
            ideas.append({"kind": "new_product", "recipe": rid,
                          "title": f"Neues Produkt: {r.name}",
                          "reason": f"geschätzter Gewinn {_opp:.0f} Cent je Arbeitseinheit"})

        # Ausbau: Kapazität ausgelastet, Ware verkauft sich, Personal ist da, die Rendite stimmt. Reicht das Geld
        # nicht, finanziert der Chef über einen Kredit (credit=True), wenn die Erweiterung sich schnell bezahlt.
        sold_out = [g for g, s in ctx.sell_through.items() if s >= 0.9]
        # Nachfragedruck: das Lager ist leer gekauft (weniger als ein halber Tag Absatz) oder es ist ausverkauft
        thin = [g for g, rate in ctx.sales_rate.items()
                if rate > 0 and ctx.holdings.get(g, 0) < rate * INVEST_THIN_STOCK_TICKS]
        wpl = max(1, self.config.workers_per_labor)
        if (ctx.utilization >= INVEST_MIN_UTILIZATION and (sold_out or thin)
                and ctx.profit_day >= 0 and self._facility_is_binding(ctx)
                and ctx.applicants >= wpl and self.payback_days(ctx) <= INVEST_PAYBACK_DAYS):
            labor = max(1, min(2, ctx.applicants // (2 * wpl)))
            total = self.config.investment_cost_per_labor * labor
            if total <= ctx.balance * INVEST_CASH_SHARE:
                ideas.append({"kind": "investment", "labor": labor, "title": f"Kapazität erweitern (+{labor} Arbeit)",
                              "reason": "ausgelastet, Nachfrage da, Bewerber warten (aus der Kasse)"})
            elif ctx.debt + total <= ctx.balance * INVEST_DEBT_SHARE:
                ideas.append({"kind": "investment", "labor": labor, "credit": True,
                              "title": f"Kapazität erweitern (+{labor} Arbeit, auf Kredit)",
                              "reason": f"Kasse bleibt flüssig, Amortisation in {self.payback_days(ctx):.0f} Tagen"})
            elif total <= ctx.balance * IDEA_BUDGET_SHARE:
                ideas.append({"kind": "investment", "labor": labor, "title": f"Kapazität erweitern (+{labor} Arbeit)",
                              "reason": "ausgelastet, Nachfrage da (Kredit nicht möglich)"})

        # Ein Rezept, das mehr Arbeit pro Durchlauf braucht als die Firma pro Tick hat, läuft nie
        for rid in ctx.allowed:
            r = self.config.recipes.get(rid)
            if r and r.labor > ctx.capacity:
                ideas.insert(0, {"kind": "investment", "labor": r.labor - ctx.capacity,
                                 "title": f"Kapazität für '{r.name}' ausbauen",
                                 "reason": "ein Durchlauf passt nicht in einen Tick"})
                break

        ideas = [i for i in ideas if self.vet(i, ctx) is None][:MAX_IDEAS]

        goals = ["Gewinn pro Tag steigern"]
        if ctx.profit_day < 0:
            goals = ["Verluste stoppen", "Kosten senken"]
        elif sold_out or thin:
            goals = ["Nachfrage bedienen", "Kapazität prüfen"]
        note = (f"Tag {ctx.tick // 24 + 1}: Gewinn {ctx.profit_day / 100:+.2f} €, "
                f"Auslastung {ctx.utilization:.0%}, Kontostand {ctx.balance / 100:.2f} €")
        return Review(ideas, note, goals, bias, self.name)


# --- Sprachmodell ----------------------------------------------------------------

SYSTEM_PROMPT = (
    "Du bist der Chef einer kleinen Firma in einer simulierten Wirtschaft. Du willst Geld verdienen "
    "und die Firma langfristig stärken. Antworte ausschließlich mit einem JSON-Objekt auf Deutsch. "
    "Du darfst nur Dinge vorschlagen, die im Katalog der Welt stehen."
)

SCHEMA_HINT = {
    "note": "ein Satz: deine Einschätzung der Lage",
    "goals": ["bis zu 3 kurze Ziele"],
    "price_bias": {"<gut-id>": "Faktor 0.8 bis 1.25 auf deinen Verkaufspreis"},
    "ideas": [
        {"kind": "new_product", "recipe": "<rezept-id>", "title": "kurzer Titel"},
        {"kind": "investment", "labor": 2, "title": "kurzer Titel"},
        {"kind": "marketing|strategy|note", "title": "kurzer Titel"},
    ],
}


class OllamaStrategist:
    name = "ollama"

    def __init__(self, config: Config, client: OllamaClient | None = None,
                 chat: Callable[[list[dict[str, str]]], str] | None = None, fallback: RuleStrategist | None = None):
        self.config = config
        self.fallback = fallback or RuleStrategist(config)
        self._chat = chat or (client.chat if client else None)
        if self._chat is None:
            raise ValueError("OllamaStrategist braucht einen Client oder eine chat-Funktion")

    def _prompt(self, ctx: FirmContext, base: Review) -> str:
        recipes = {rid: {"name": r.name, "produkt": r.product, "menge": r.output, "arbeit": r.labor,
                         "zutaten": r.inputs, "freischalten_kostet": r.unlock_cost, "frei": rid in ctx.allowed}
                   for rid, r in self.config.recipes.items()}
        info = {
            "firma": ctx.firm_name, "tick": ctx.tick, "kontostand_cent": ctx.balance, "lager": ctx.holdings,
            "arbeit_pro_tick": ctx.capacity, "auslastung": round(ctx.utilization, 2),
            "gewinn_letzte_24_ticks_cent": ctx.profit_day, "preise_cent": ctx.prices,
            "verkauf_pro_tick": {g: round(v, 2) for g, v in ctx.sales_rate.items()},
            "verkaufsquote": {g: round(v, 2) for g, v in ctx.sell_through.items()},
            "ereignisse": ctx.events, "meine_ziele": ctx.goals, "frueher_gelernt": ctx.lessons,
            "rezepte": recipes, "investition_kostet_je_arbeit_cent": self.config.investment_cost_per_labor,
            "vorschlag_der_buchhaltung": {"note": base.note, "ideen": base.ideas},
        }
        return ("Lage deiner Firma:\n" + json.dumps(info, ensure_ascii=False) +
                "\n\nAntwortformat (JSON):\n" + json.dumps(SCHEMA_HINT, ensure_ascii=False))

    def review(self, ctx: FirmContext) -> Review:
        base = self.fallback.review(ctx)
        try:
            with llm_label("chef · Geschäftsplanung"):
                raw = self._chat([{"role": "system", "content": SYSTEM_PROMPT},
                                  {"role": "user", "content": self._prompt(ctx, base)}])
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("Antwort ist kein JSON-Objekt")
                return self._merge(ctx, base, data)
        except (LLMError, ValueError, TypeError, KeyError) as e:
            log.warning("Sprachmodell unbrauchbar (%s) – Regeln übernehmen", e)
            base.note += f" (Modell nicht verfügbar: {str(e)[:80]})"
            return base

    def _merge(self, ctx: FirmContext, base: Review, data: dict[str, Any]) -> Review:
        known_goods = set(self.config.goods)
        bias = dict(base.price_bias)
        for g, f in (data.get("price_bias") or {}).items():
            try:
                if g in known_goods:
                    bias[g] = max(BIAS_RANGE[0], min(BIAS_RANGE[1], float(f)))
            except (TypeError, ValueError):
                continue
        ideas = list(base.ideas)
        seen = {(i.get("kind"), i.get("recipe")) for i in ideas}
        for raw in (data.get("ideas") or [])[:8]:
            if len(ideas) > MAX_IDEAS:
                break
            if not isinstance(raw, dict):
                continue
            idea = {"kind": str(raw.get("kind", "")), "title": str(raw.get("title", "")).strip()[:120]}
            if idea["kind"] == "new_product":
                idea["recipe"] = str(raw.get("recipe", ""))
            elif idea["kind"] == "investment":
                try:
                    idea["labor"] = int(raw.get("labor", 1))
                except (TypeError, ValueError):
                    continue
            if not idea["title"] or (idea["kind"], idea.get("recipe")) in seen:
                continue
            problem = self.fallback.vet(idea, ctx)
            if problem:
                log.info("Idee des Modells verworfen (%s): %s", problem, idea)
                continue
            idea["reason"] = "Vorschlag des Sprachmodells"
            ideas.append(idea)
            seen.add((idea["kind"], idea.get("recipe")))
        goals = [str(g) for g in (data.get("goals") or [])][:3] or base.goals
        note = str(data.get("note") or base.note)[:300]
        return Review(ideas[:MAX_IDEAS + 1], note, goals, bias, self.name)
