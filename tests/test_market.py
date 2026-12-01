import pytest

from virtualcompany.common.config import Good
from virtualcompany.master.market import BUY, SELL, Market, OrderRejected

GOODS = {"brot": Good("brot", "Brot", "Stück", 250, "hunger")}


@pytest.fixture
def market(ledger):
    ledger.produce("a", {}, {"brot": 50})
    return Market(ledger, GOODS)


def test_crossing_orders_trade_at_midpoint(market, ledger):
    market.submit("a", "brot", SELL, 10, 200, tick=0)
    market.submit("b", "brot", BUY, 10, 300, tick=0)
    res = market.clear(1)
    assert len(res.trades) == 1
    t = res.trades[0]
    assert (t.buyer, t.seller, t.qty, t.price) == ("b", "a", 10, 250)
    assert ledger.quantity("b", "brot") == 10
    assert ledger.balance("b") == 10_000 - 2_500
    assert market.prices()["brot"] == 250
    assert market.open_orders() == []
    assert ledger.check_invariants() == []


def test_no_trade_when_bid_below_ask(market):
    market.submit("a", "brot", SELL, 10, 300, tick=0)
    market.submit("b", "brot", BUY, 10, 200, tick=0)
    res = market.clear(1)
    assert res.trades == []
    assert len(res.expired) == 2  # ttl=1: nach einer Abrechnung abgelaufen


def test_partial_fill_and_price_priority(market, ledger):
    market.submit("a", "brot", SELL, 30, 200, tick=0, ttl=5)
    market.submit("b", "brot", BUY, 10, 260, tick=0)
    res = market.clear(1)
    assert sum(t.qty for t in res.trades) == 10
    rest = market.open_orders("a")
    assert len(rest) == 1 and rest[0].remaining == 20


def test_sell_without_goods_is_rejected(market):
    with pytest.raises(OrderRejected):
        market.submit("b", "brot", SELL, 1, 100, tick=0)


def test_reservations_prevent_double_selling(market):
    market.submit("a", "brot", SELL, 40, 200, tick=0)
    with pytest.raises(OrderRejected):
        market.submit("a", "brot", SELL, 20, 200, tick=0)


def test_buy_over_budget_is_rejected(market):
    with pytest.raises(OrderRejected):
        market.submit("b", "brot", BUY, 100, 101, tick=0)  # 10.100 > 10.000


def test_self_trade_is_dropped(market):
    market.submit("a", "brot", SELL, 5, 200, tick=0)
    market.submit("a", "brot", BUY, 5, 300, tick=0)
    res = market.clear(1)
    assert res.trades == []
    assert [r for _, r in res.dropped] == ["self_trade"]


@pytest.mark.parametrize("kwargs", [
    {"good": "gold"}, {"side": "tauschen"}, {"qty": 0}, {"limit": -1}, {"ttl": 0},
])
def test_invalid_orders(market, kwargs):
    args = {"account": "b", "good": "brot", "side": BUY, "qty": 1, "limit": 100, "tick": 0, **kwargs}
    with pytest.raises(OrderRejected):
        market.submit(**args)
