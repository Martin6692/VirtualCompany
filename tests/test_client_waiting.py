"""Ein wartender Client darf auf eine Absage nicht sofort erneut fragen (Dauerschleife)."""
from virtualcompany.client import Client


def test_no_immediate_retry_after_refusal():
    c = Client.__new__(Client)
    import threading
    c._lock, c._wake = threading.RLock(), threading.Event()
    c.node, c.node_id, c._wipe_cmd = None, None, None
    asked = []
    c.ask_master = lambda beat=False: asked.append(beat)
    c.assignment = {"ok": False, "error": "wartet"}
    c.step()
    assert asked == []
    c.step()
    assert asked == [False]
