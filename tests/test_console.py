"""KI-Konsole: Modellaufrufe werden live mitgeschrieben und beim Master gezeigt."""

import io
import json
import urllib.request

from virtualcompany.client import Client
from virtualcompany.common.console import llm_label
from virtualcompany.firm.llm import OllamaClient
from virtualcompany.master.app import create_app


class _Opener:
    def __init__(self, lines):
        self.body = "".join(json.dumps(x) + "\n" for x in lines).encode()

    def open(self, req, timeout=None):
        return io.BytesIO(self.body)


def test_observer_sees_prompt_and_streamed_answer(monkeypatch):
    lines = [{"message": {"content": "Hal"}, "done": False}, {"message": {"content": "lo"}, "done": True}]
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _Opener(lines))
    llm, seen = OllamaClient("m"), []
    llm.observer = seen.append
    with llm_label("chef · idee"):
        assert llm.chat([{"role": "user", "content": "Was nun?"}]) == "Hallo"
    assert seen[0]["who"] == "chef · idee" and "Was nun?" in seen[0]["prompt"]
    assert seen[-1]["state"] == "done" and seen[-1]["text"] == "Hallo"


def test_master_keeps_the_console_of_a_node(world, broker):
    c = Client(broker, "pc-a", hardware={})
    c.connect(); c.ask_master(); world.approve("pc-a"); c._apply(c.assignment)
    for i in range(9):
        c.node._console({"call": f"c{i}", "who": "chef", "state": "running", "prompt": "p", "text": "", "seconds": 0})
    c.node._console({"call": "c8", "who": "chef", "state": "done", "text": "fertig", "seconds": 2})
    got = create_app(world).test_client().get(f"/api/console/{c.node_id}").get_json()["entries"]
    assert len(got) == 6 and got[-1]["text"] == "fertig" and got[-1]["prompt"] == "p"
