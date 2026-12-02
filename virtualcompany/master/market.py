"""Markt-Engine: Orderbuch pro Gut, Abrechnung einmal pro Tick.

Ablauf:
- Firmen und Städte stellen Kauf- oder Verkaufsorders mit Preislimit (Cent pro
  Einheit) und Lebensdauer (ttl, in Ticks).
- Beim Tick werden pro Gut die höchsten Gebote mit den niedrigsten Angeboten
  zusammengeführt, solange Gebot >= Angebot. Preis = Mitte zwischen beiden.
- Abgewickelt wird über den Ledger (Geld gegen Ware, atomar).
- Schon beim Einstellen wird geprüft, ob Geld bzw. Ware reichen (inklusive
  bereits offener Orders). So platzen beim Abrechnen kaum Geschäfte.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import Good
from virtualcompany.master.ledger import InsufficientFunds, InsufficientGoods, Ledger, LedgerError

BUY = "buy"
SELL = "sell"


class OrderRejected(Exception):
    """Order wird nicht angenommen (Begründung im Text)."""


@dataclass
class Order:
    id: int
    account: str
    good: str
    side: str
    qty: int
    limit: int
    tick: int
    expires: int
    filled: int = 0

    @property
    def remaining(self) -> int:
        return self.qty - self.filled

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "account": self.account, "good": self.good, "side": self.side,
                "qty": self.qty, "limit": self.limit, "tick": self.tick, "expires": self.expires,
                "filled": self.filled, "remaining": self.remaining}


@dataclass(frozen=True)
class Trade:
    tick: int
    good: str
    buyer: str
    seller: str
    qty: int
    price: int
    buy_order: int
    sell_order: int

    def to_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "good": self.good, "buyer": self.buyer, "seller": self.seller,
                "qty": self.qty, "price": self.price, "buy_order": self.buy_order,
                "sell_order": self.sell_order}


@dataclass
class ClearingResult:
    trades: list[Trade] = field(default_factory=list)
    dropped: list[tuple[Order, str]] = field(default_factory=list)  # (Order, Grund)
    expired: list[Order] = field(default_factory=list)


@dataclass
class GoodStats:
    last_price: int
    last_volume: int = 0
    history: deque = field(default_factory=lambda: deque(maxlen=200))  # (tick, preis, menge)


class Market:
    def __init__(self, ledger: Ledger, goods: dict[str, Good], history: int = 200):
        self.ledger = ledger
        self.goods = goods
        self._orders: dict[int, Order] = {}
        self._next_id = 1
        self._lock = threading.RLock()
        self._stats = {gid: GoodStats(last_price=g.base_price, history=deque(maxlen=history))
                       for gid, g in goods.items()}
        self.recent_trades: deque[Trade] = deque(maxlen=200)

    def reset_orders(self) -> None:
        """Alle offenen Orders verwerfen (nach dem Laden eines Savegames; die Knoten bieten neu)."""
        with self._lock:
            self._orders.clear()

    def add_good(self, good: Good) -> None:
        """Neues Gut zur Laufzeit aufnehmen (Katalog). Ein Gut, das es schon gibt, bleibt unverändert."""
        with self._lock:
            self.goods.setdefault(good.id, good)
            self._stats.setdefault(good.id, GoodStats(last_price=good.base_price, history=deque(maxlen=200)))

    # --- Orders ----------------------------------------------------------------
    def _reserved_money(self, account: str) -> int:
        return sum(o.remaining * o.limit for o in self._orders.values()
                   if o.account == account and o.side == BUY)

    def _reserved_goods(self, account: str, good: str) -> int:
        return sum(o.remaining for o in self._orders.values()
                   if o.account == account and o.side == SELL and o.good == good)

    def submit(self, account: str, good: str, side: str, qty: int, limit: int,
               tick: int, ttl: int = 1) -> Order:
        if good not in self.goods:
            raise OrderRejected(f"unbekanntes Gut: {good}")
        if side not in (BUY, SELL):
            raise OrderRejected(f"side muss '{BUY}' oder '{SELL}' sein")
        for name, value in (("qty", qty), ("limit", limit), ("ttl", ttl)):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise OrderRejected(f"{name} muss eine ganze Zahl > 0 sein")
        if ttl > 1000:
            raise OrderRejected("ttl darf höchstens 1000 Ticks sein")
        with self._lock:
            try:
                acc = self.ledger.account(account)
            except LedgerError as e:
                raise OrderRejected(str(e)) from e
            if side == SELL:
                free = self.ledger.quantity(account, good) - self._reserved_goods(account, good)
                if qty > free:
                    raise OrderRejected(f"nicht genug {good} frei (verfügbar {free}, Order {qty})")
            elif not acc["allow_negative"]:
                free = acc["balance"] - self._reserved_money(account)
                if qty * limit > free:
                    raise OrderRejected(f"nicht genug Geld frei (verfügbar {free}, Order {qty * limit})")
            order = Order(self._next_id, account, good, side, qty, limit, tick, tick + ttl)
            self._next_id += 1
            self._orders[order.id] = order
            return order

    def cancel(self, order_id: int, account: str) -> bool:
        with self._lock:
            o = self._orders.get(order_id)
            if o is None or o.account != account:
                return False
            del self._orders[order_id]
            return True

    def open_orders(self, account: str | None = None, good: str | None = None) -> list[Order]:
        with self._lock:
            return [o for o in self._orders.values()
                    if (account is None or o.account == account) and (good is None or o.good == good)]

    # --- Abrechnung ------------------------------------------------------------
    def clear(self, tick: int) -> ClearingResult:
        result = ClearingResult()
        with self._lock:
            for gid in self.goods:
                self._clear_good(gid, tick, result)
            gone = {o.id for o, _ in result.dropped}
            for o in list(self._orders.values()):
                if o.remaining <= 0:
                    gone.add(o.id)
                elif o.id not in gone and o.expires <= tick:
                    result.expired.append(o)
                    gone.add(o.id)
            for oid in gone:
                self._orders.pop(oid, None)
        self.recent_trades.extend(result.trades)
        return result

    def _clear_good(self, gid: str, tick: int, result: ClearingResult) -> None:
        bids = sorted((o for o in self._orders.values() if o.good == gid and o.side == BUY),
                      key=lambda o: (-o.limit, o.id))
        asks = sorted((o for o in self._orders.values() if o.good == gid and o.side == SELL),
                      key=lambda o: (o.limit, o.id))
        bi = ai = 0
        volume = turnover = 0
        while bi < len(bids) and ai < len(asks):
            b, a = bids[bi], asks[ai]
            if b.limit < a.limit:
                break
            if b.account == a.account:
                # Selbsthandel verhindern: die neuere der beiden Orders verwerfen
                if b.id > a.id:
                    result.dropped.append((b, "self_trade"))
                    bi += 1
                else:
                    result.dropped.append((a, "self_trade"))
                    ai += 1
                continue
            qty = min(b.remaining, a.remaining)
            price = (b.limit + a.limit) // 2
            try:
                self.ledger.settle_trade(b.account, a.account, gid, qty, price, tick)
            except InsufficientFunds:
                result.dropped.append((b, "insufficient_funds"))
                bi += 1
                continue
            except InsufficientGoods:
                result.dropped.append((a, "insufficient_goods"))
                ai += 1
                continue
            b.filled += qty
            a.filled += qty
            result.trades.append(Trade(tick, gid, b.account, a.account, qty, price, b.id, a.id))
            volume += qty
            turnover += qty * price
            if b.remaining == 0:
                bi += 1
            if a.remaining == 0:
                ai += 1
        st = self._stats[gid]
        st.last_volume = volume
        if volume:
            st.last_price = turnover // volume  # mengengewichteter Durchschnitt
        st.history.append((tick, st.last_price, volume))

    # --- Übersicht -------------------------------------------------------------
    def prices(self) -> dict[str, int]:
        with self._lock:
            return {gid: st.last_price for gid, st in self._stats.items()}

    def snapshot(self, with_history: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for gid, good in self.goods.items():
                bids = [o for o in self._orders.values() if o.good == gid and o.side == BUY]
                asks = [o for o in self._orders.values() if o.good == gid and o.side == SELL]
                st = self._stats[gid]
                item = {
                    "id": gid, "name": good.name, "unit": good.unit, "base_price": good.base_price,
                    "last_price": st.last_price, "volume": st.last_volume,
                    "best_bid": max((o.limit for o in bids), default=None),
                    "best_ask": min((o.limit for o in asks), default=None),
                    "bid_qty": sum(o.remaining for o in bids),
                    "ask_qty": sum(o.remaining for o in asks),
                }
                if with_history:
                    item["history"] = [list(h) for h in st.history]
                out.append(item)
            return out
