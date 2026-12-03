from virtualcompany.master.ledger import SYSTEM_BANK


def test_system_history_summiert_auf_null(ledger):
    d = ledger.system_history()
    assert d["ticks"] and d["series"]["Firmen"][-1] == 20_000
    assert sum(s[-1] for s in d["series"].values()) == 0
    assert d["flows"][0]["src"] == "Zentralbank" and SYSTEM_BANK
