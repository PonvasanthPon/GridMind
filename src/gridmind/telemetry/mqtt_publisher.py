"""Telemetry publishing: transport-agnostic publisher plus a real MQTT transport."""

import socket
import threading
import time
from typing import Any

from paho.mqtt.client import MQTT_ERR_SUCCESS, Client, ConnectFlags, MQTTMessage
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from gridmind.schemas import TelemetryFrame
from gridmind.telemetry.transport import MessageHandler, TelemetryTransport, topic_matches


class TelemetryPublisher:
    """Publish :class:`TelemetryFrame` payloads over any :class:`TelemetryTransport`."""

    def __init__(self, transport: TelemetryTransport, *, topic_prefix: str = "gridmind") -> None:
        self._transport = transport
        self._prefix = topic_prefix.strip("/")
        self._frames_published = 0
        self._bytes_published = 0

    @property
    def transport(self) -> TelemetryTransport:
        return self._transport

    @property
    def topic_prefix(self) -> str:
        return self._prefix

    @property
    def frames_published(self) -> int:
        return self._frames_published

    @property
    def bytes_published(self) -> int:
        return self._bytes_published

    def connect(self) -> None:
        self._transport.connect()

    def disconnect(self) -> None:
        self._transport.disconnect()

    def frame_topic(self, feeder_id: str) -> str:
        return f"{self._prefix}/frames/{feeder_id}"

    def transformer_topic(self, feeder_id: str, asset_id: str) -> str:
        return f"{self._prefix}/telemetry/{feeder_id}/transformer/{asset_id}"

    def publish_frame(self, frame: TelemetryFrame) -> list[str]:
        """Publish the frame envelope and one payload per transformer.

        Returns the list of topics written, in publication order.
        """
        topics: list[str] = []

        frame_topic = self.frame_topic(frame.feeder_id)
        frame_payload = frame.model_dump_json().encode("utf-8")
        self._transport.publish(frame_topic, frame_payload)
        topics.append(frame_topic)
        self._bytes_published += len(frame_payload)

        for asset_id, reading in frame.transformers.items():
            topic = self.transformer_topic(frame.feeder_id, asset_id)
            payload = reading.model_dump_json().encode("utf-8")
            self._transport.publish(topic, payload)
            topics.append(topic)
            self._bytes_published += len(payload)

        self._frames_published += 1
        return topics


class MosquittoTransport:
    """Eclipse Mosquitto transport built on ``paho-mqtt`` 2.x (VERSION2 callbacks)."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 1883,
        client_id: str = "gridmind-twin",
        keepalive: int = 60,
        connect_timeout_s: float = 5.0,
    ) -> None:
        self._host = host
        self._port = port
        self._keepalive = keepalive
        self._connect_timeout_s = connect_timeout_s
        self._lock = threading.RLock()
        self._handlers: dict[str, list[MessageHandler]] = {}
        self._connected = False
        self._client = Client(CallbackAPIVersion.VERSION2, client_id=client_id)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def callback_api_version(self) -> CallbackAPIVersion:
        """The paho callback API version this transport was built with."""
        return CallbackAPIVersion.VERSION2

    # ------------------------------- callbacks ----------------------------- #
    def _on_connect(
        self,
        client: Client,
        userdata: Any,
        flags: ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del client, userdata, flags, properties
        with self._lock:
            self._connected = not reason_code.is_failure

    def _on_disconnect(
        self,
        client: Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Properties | None,
    ) -> None:
        del client, userdata, flags, reason_code, properties
        with self._lock:
            self._connected = False

    def _on_message(self, client: Client, userdata: Any, message: MQTTMessage) -> None:
        del client, userdata
        with self._lock:
            handlers = [
                handler
                for topic_filter, registered in self._handlers.items()
                if topic_matches(topic_filter, message.topic)
                for handler in registered
            ]
        for handler in handlers:
            handler(str(message.topic), bytes(message.payload))

    # -------------------------------- lifecycle ---------------------------- #
    def connect(self) -> None:
        with self._lock:
            if self._connected:
                return
            self._client.connect(self._host, self._port, self._keepalive)
            self._client.loop_start()
            deadline = time.monotonic() + self._connect_timeout_s
            while not self._connected and time.monotonic() < deadline:
                time.sleep(0.01)
            if not self._connected:
                raise TimeoutError(
                    f"MQTT broker {self._host}:{self._port} did not accept the connection "
                    f"within {self._connect_timeout_s} s"
                )

    def disconnect(self) -> None:
        with self._lock:
            self._handlers.clear()
            self._connected = False
        self._client.loop_stop()
        self._client.disconnect()

    def health_check(self) -> bool:
        """True when connected, otherwise a non-intrusive TCP reachability probe."""
        with self._lock:
            if self._connected:
                return True
        try:
            with socket.create_connection(
                (self._host, self._port), timeout=self._connect_timeout_s
            ):
                return True
        except OSError:
            return False

    # ------------------------------- messaging ----------------------------- #
    def publish(self, topic: str, payload: bytes | str, qos: int = 1) -> None:
        info = self._client.publish(topic, payload, qos=qos)
        if info.rc != MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish to '{topic}' failed with rc={info.rc}")
        try:
            info.wait_for_publish(timeout=self._connect_timeout_s)
        except ValueError as exc:  # paho raises ValueError when the wait times out
            raise RuntimeError(f"MQTT publish to '{topic}' did not complete: {exc}") from exc

    def subscribe(self, topic_filter: str, handler: MessageHandler) -> None:
        with self._lock:
            self._handlers.setdefault(topic_filter, []).append(handler)
        result, _mid = self._client.subscribe(topic_filter, qos=1)
        if result != MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT subscribe to '{topic_filter}' failed with rc={result}")
