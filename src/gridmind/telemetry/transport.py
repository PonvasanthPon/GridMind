"""Transport abstractions for the GRIDMIND telemetry bus.

Two interchangeable transports implement :class:`TelemetryTransport`:

* :class:`InMemoryTelemetryBroker` - a thread-safe, dependency-free in-process
  broker with full MQTT wildcard routing, used by CI and Docker-free runs;
* :class:`~gridmind.telemetry.mqtt_publisher.MosquittoTransport` - a real
  Eclipse Mosquitto client built on ``paho-mqtt`` 2.x.

Both route topics identically, so publisher/subscriber code is transport-agnostic.
"""

import threading
from collections import deque
from collections.abc import Callable
from typing import Protocol

MessageHandler = Callable[[str, bytes], None]


def topic_matches(topic_filter: str, topic: str) -> bool:
    """Return ``True`` when an MQTT topic filter matches a concrete topic.

    Supports the single-level ``+`` wildcard and the multi-level ``#`` wildcard,
    including the MQTT rule that a trailing ``#`` also matches the parent level
    (``sport/#`` matches ``sport`` as well as ``sport/tennis``).
    """
    filter_levels = topic_filter.split("/")
    topic_levels = topic.split("/")
    for index, level in enumerate(filter_levels):
        if level == "#":
            return True
        if index >= len(topic_levels):
            return False
        if level != "+" and level != topic_levels[index]:
            return False
    return len(filter_levels) == len(topic_levels)


class TelemetryTransport(Protocol):
    """Minimal publish/subscribe surface shared by every GRIDMIND transport."""

    def connect(self) -> None: ...

    def disconnect(self) -> None: ...

    def publish(self, topic: str, payload: bytes | str, qos: int = 1) -> None: ...

    def subscribe(self, topic_filter: str, handler: MessageHandler) -> None: ...

    def health_check(self) -> bool: ...


class InMemoryTelemetryBroker:
    """Thread-safe in-process broker implementing MQTT wildcard topic routing.

    Handlers are invoked synchronously while the re-entrant lock is held, which
    keeps delivery deterministic and still allows a handler to publish back into
    the broker from the same thread.
    """

    def __init__(self, *, history_limit: int = 1000) -> None:
        if history_limit <= 0:
            raise ValueError("history_limit must be positive")
        self._lock = threading.RLock()
        self._handlers: dict[str, list[MessageHandler]] = {}
        self._history: deque[tuple[str, bytes]] = deque(maxlen=history_limit)
        self._published_count = 0
        self._delivered_count = 0
        self._connected = False

    # ------------------------------ observability -------------------------- #
    @property
    def published_count(self) -> int:
        with self._lock:
            return self._published_count

    @property
    def delivered_count(self) -> int:
        with self._lock:
            return self._delivered_count

    @property
    def history(self) -> list[tuple[str, bytes]]:
        with self._lock:
            return list(self._history)

    @property
    def subscription_filters(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._handlers)

    # -------------------------------- lifecycle ---------------------------- #
    def connect(self) -> None:
        with self._lock:
            self._connected = True

    def disconnect(self) -> None:
        """Mark the broker disconnected and drop all subscriptions."""
        with self._lock:
            self._connected = False
            self._handlers.clear()

    def health_check(self) -> bool:
        with self._lock:
            return self._connected

    # ------------------------------- messaging ----------------------------- #
    def publish(self, topic: str, payload: bytes | str, qos: int = 1) -> None:
        del qos  # retained for transport parity; the in-memory broker is lossless
        with self._lock:
            if not self._connected:
                raise RuntimeError("InMemoryTelemetryBroker is not connected")
            data = payload.encode("utf-8") if isinstance(payload, str) else payload
            self._published_count += 1
            self._history.append((topic, data))
            for topic_filter, handlers in self._handlers.items():
                if not topic_matches(topic_filter, topic):
                    continue
                for handler in handlers:
                    handler(topic, data)
                    self._delivered_count += 1

    def subscribe(self, topic_filter: str, handler: MessageHandler) -> None:
        with self._lock:
            if not self._connected:
                raise RuntimeError("InMemoryTelemetryBroker is not connected")
            self._handlers.setdefault(topic_filter, []).append(handler)
