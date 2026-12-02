"""Nachrichtenbus zwischen Master und Knoten.

- RedisBroker:  für den echten Betrieb (Redis/Valkey auf dem Master).
- MemoryBroker: alles im selben Prozess, zum Testen ohne Redis.

Beide sprechen Muster wie "reply.*" (Glob-Schreibweise, wie Redis PSUBSCRIBE).
"""

from __future__ import annotations

import fnmatch
import logging
import threading
from typing import Any, Callable

from virtualcompany.common.intranet import require_intranet
from virtualcompany.common.messages import decode, encode

log = logging.getLogger(__name__)

Handler = Callable[[str, dict[str, Any]], None]


class Broker:
    def publish(self, channel: str, message: dict[str, Any]) -> None:
        raise NotImplementedError

    def subscribe(self, pattern: str, handler: Handler) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


def _safe_call(handler: Handler, channel: str, message: dict[str, Any]) -> None:
    try:
        handler(channel, message)
    except Exception:
        log.exception("Fehler im Handler für Kanal %s", channel)


class MemoryBroker(Broker):
    """Stellt Nachrichten sofort und im selben Thread zu."""

    def __init__(self) -> None:
        self._subs: list[tuple[str, Handler]] = []
        self._lock = threading.Lock()

    def publish(self, channel: str, message: dict[str, Any]) -> None:
        raw = encode(message)  # wie beim echten Versand serialisieren
        with self._lock:
            subs = list(self._subs)
        for pattern, handler in subs:
            if fnmatch.fnmatchcase(channel, pattern):
                _safe_call(handler, channel, decode(raw))

    def subscribe(self, pattern: str, handler: Handler) -> None:
        with self._lock:
            self._subs.append((pattern, handler))


class RedisBroker(Broker):
    def __init__(self, url: str):
        import redis  # erst hier, damit Tests ohne Redis-Paket laufen

        require_intranet(url, "Redis-Adresse")

        self._redis = redis.Redis.from_url(url, decode_responses=True, health_check_interval=30)
        self._redis.ping()
        self._pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
        self._thread = None
        self._lock = threading.Lock()

    def publish(self, channel: str, message: dict[str, Any]) -> None:
        self._redis.publish(channel, encode(message))

    def subscribe(self, pattern: str, handler: Handler) -> None:
        def _callback(item: dict[str, Any]) -> None:
            try:
                msg = decode(item["data"])
            except ValueError as e:
                log.warning("Kaputte Nachricht auf %s verworfen: %s", item.get("channel"), e)
                return
            _safe_call(handler, item["channel"], msg)

        with self._lock:
            self._pubsub.psubscribe(**{pattern: _callback})
            if self._thread is None:
                self._thread = self._pubsub.run_in_thread(
                    sleep_time=0.01, daemon=True,
                    exception_handler=lambda e, ps, t: log.exception("Redis-Fehler: %s", e))

    def close(self) -> None:
        if self._thread is not None:
            self._thread.stop()
        self._pubsub.close()
        self._redis.close()


def make_broker(kind: str, url: str = "") -> Broker:
    if kind == "memory":
        return MemoryBroker()
    if kind == "redis":
        return RedisBroker(url)
    raise ValueError(f"unbekannter Broker-Typ: {kind} (erlaubt: redis, memory)")
