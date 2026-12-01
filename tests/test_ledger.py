import pytest

from virtualcompany.master.ledger import (SYSTEM_BANK, InsufficientFunds, InsufficientGoods, Ledger,
                                          LedgerError, UnknownAccount)


def test_transfer_moves_money_and_keeps_sum_zero(ledger):
    ledger.transfer("a", "b", 2_500, memo="Test")
    assert ledger.balance("a") == 7_500
    assert ledger.balance("b") == 12_500
    assert ledger.total_money() == 0
    assert ledger.check_invariants() == []


def test_transfer_rejects_overdraft_and_changes_nothing(ledger):
    with pytest.raises(InsufficientFunds):
        ledger.transfer("a", "b", 10_001)
    assert ledger.balance("a") == 10_000
    assert ledger.balance("b") == 10_000


@pytest.mark.parametrize("amount", [0, -5, 1.5, True, "10"])
def test_transfer_rejects_bad_amounts(ledger, amount):
    with pytest.raises(LedgerError):
        ledger.transfer("a", "b", amount)


def test_unknown_account(ledger):
    with pytest.raises(UnknownAccount):
        ledger.transfer("a", "gibt-es-nicht", 1)


def test_system_account_may_go_negative(ledger):
    assert ledger.balance(SYSTEM_BANK) == -20_000


def test_produce_and_consume(ledger):
    ledger.produce("a", {}, {"getreide": 20})
    ledger.produce("a", {"getreide": 12}, {"mehl": 10})
    assert ledger.holdings("a") == {"getreide": 8, "mehl": 10}
    with pytest.raises(InsufficientGoods):
        ledger.produce("a", {"getreide": 9}, {"mehl": 5})
    assert ledger.holdings("a") == {"getreide": 8, "mehl": 10}  # nichts verändert
    ledger.consume("a", "mehl", 4)
    assert ledger.quantity("a", "mehl") == 6
    assert ledger.check_invariants() == []


def test_trade_is_atomic(ledger):
    ledger.produce("a", {}, {"brot": 5})
    ledger.settle_trade(buyer="b", seller="a", good="brot", qty=5, price=300)
    assert ledger.quantity("b", "brot") == 5
    assert ledger.balance("a") == 11_500
    # Käufer hat zu wenig Geld: weder Ware noch Geld bewegen sich
    ledger.produce("a", {}, {"brot": 100})
    with pytest.raises(InsufficientFunds):
        ledger.settle_trade(buyer="b", seller="a", good="brot", qty=100, price=1_000)
    assert ledger.quantity("a", "brot") == 100
    assert ledger.quantity("b", "brot") == 5
    assert ledger.check_invariants() == []


def test_data_survives_reopen(tmp_path):
    path = tmp_path / "x.sqlite"
    led = Ledger(path)
    led.ensure_account(SYSTEM_BANK, "Zentralbank", "system", allow_negative=True)
    led.ensure_account("a", "A", "firm")
    led.transfer(SYSTEM_BANK, "a", 42)
    led.set_meta("tick", "7")
    led.close()
    led = Ledger(path)
    assert led.balance("a") == 42
    assert led.get_meta("tick") == "7"
    assert led.ensure_account("a", "A", "firm") is False
    led.close()
