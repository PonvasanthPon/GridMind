"""Telemetry subscription with strict, typed frame deserialization."""

from collections.abc import Callable

from pydantic import ValidationError

from gridmind.schemas import TelemetryFrame
from gridmind.telemetry.transport import TelemetryTransport

FrameCallback = Callable[[TelemetryFrame], None]


class TelemetrySubscriber:
    """Deliver validated :class:`TelemetryFrame` objects to typed callbacks.

    Malformed payloads never crash the loop: they are counted in
    ``dead_letter_count`` and discarded.  Exceptions raised by a *callback* are
    intentionally propagated so that consumer bugs stay visible.
    """

    def __init__(
        self,
        transport: TelemetryTransport,
        *,
        topic_prefix: str = "gridmind",
        feeder_id: str | None = None,
    ) -> None:
        self._transport = transport
        self._prefix = topic_prefix.strip("/")
        self._feeder_id = feeder_id
        self._callbacks: list[FrameCallback] = []
        self._received_count = 0
        self._dead_letter_count = 0
        self._subscribed = False

    @property
    def transport(self) -> TelemetryTransport:
        return self._transport

    @property
    def topic_filter(self) -> str:
        """``{prefix}/frames/{feeder_id}`` or ``{prefix}/frames/+`` for all feeders."""
        if self._feeder_id is None:
            return f"{self._prefix}/frames/+"
        return f"{self._prefix}/frames/{self._feeder_id}"

    @property
    def received_count(self) -> int:
        return self._received_count

    @property
    def dead_letter_count(self) -> int:
        return self._dead_letter_count

    def subscribe(self, callback: FrameCallback) -> None:
        """Register a callback; the transport subscription is created once."""
        self._callbacks.append(callback)
        if not self._subscribed:
            self._transport.subscribe(self.topic_filter, self._on_message)
            self._subscribed = True

    def _on_message(self, topic: str, payload: bytes) -> None:
        del topic
        try:
            frame = TelemetryFrame.model_validate_json(payload)
        except ValidationError:
            self._dead_letter_count += 1
            return
        self._received_count += 1
        for callback in self._callbacks:
            callback(frame)
