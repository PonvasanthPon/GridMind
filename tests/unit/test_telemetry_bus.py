"""Unit tests for the telemetry transport, publisher and subscriber (Phase 2B)."""

import socket
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gridmind.schemas import (
    BusVoltageMeasurement,
    SensorQualityFlag,
    SmartMeterReading,
    TelemetryFrame,
    TransformerSensorReading,
)
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    MosquittoTransport,
    TelemetryPublisher,
    TelemetrySubscriber,
    topic_matches,
)

ROOT = Path(__file__).resolve().parents[2]
TIMESTAMP = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _make_frame(step: int = 0, feeder_id: str = "ieee13") -> TelemetryFrame:
    return TelemetryFrame(
        frame_id=f"{feeder_id}-step-{step:05d}",
        timestamp_utc=TIMESTAMP,
        sim_step=step,
        dt_seconds=900.0,
        feeder_id=feeder_id,
        substation_p_kw=2925.26,
        substation_q_kvar=1410.0,
        technical_losses_kw=75.4,
        bus_measurements={
            "sourcebus": BusVoltageMeasurement(
                bus_id="sourcebus", phase_voltages_pu={1: 1.0, 2: 1.0, 3: 1.0}
            ),
            "671": BusVoltageMeasurement(
                bus_id="671",
                phase_voltages_pu={},
                observed=False,
                quality=SensorQualityFlag.MISSING,
            ),
        },
        branch_currents_a={"650632": [120.0, 118.0, 119.0]},
        transformers={
            "sub": TransformerSensorReading(
                asset_id="sub",
                load_kva=3200.0,
                rated_kva=5000.0,
                load_factor_k=0.64,
                phase_currents_a=[15.0, 16.0, 18.0],
                phase_unbalance_pct=9.5,
                ambient_temp_c=30.0,
                top_oil_temp_c=72.0,
                hot_spot_temp_c=92.0,
                aging_factor_faa=0.14,
            )
        },
        smart_meters={
            "671": SmartMeterReading(
                meter_id="671", bus_id="671", interval_kwh=201.8, true_interval_kwh=288.75
            )
        },
        pv_outputs_kw={"gridmind_pv_671": 0.0},
        bess_soc_pct={"gridmind_bess_671": 50.0},
        bess_power_kw={"gridmind_bess_671": 0.0},
        switch_states={"Line.671692": True},
        ambient_temp_c=30.0,
        sensor_observability_pct=50.0,
        metadata={"scenario": "unit"},
    )


def _broker_reachable(host: str = "127.0.0.1", port: int = 1883) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# MQTT wildcard matching
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("topic_filter", "topic", "expected"),
    [
        ("gridmind/frames/ieee13", "gridmind/frames/ieee13", True),
        ("gridmind/frames/ieee13", "gridmind/frames/ieee123", False),
        ("gridmind/frames/+", "gridmind/frames/ieee13", True),
        ("gridmind/frames/+", "gridmind/frames/ieee13/extra", False),
        ("gridmind/frames/+", "gridmind/frames", False),
        ("gridmind/#", "gridmind/frames/ieee13", True),
        ("gridmind/#", "gridmind", True),
        ("gridmind/#", "other/frames/ieee13", False),
        ("#", "gridmind/telemetry/ieee13/transformer/sub", True),
        ("gridmind/+/ieee13", "gridmind/frames/ieee13", True),
        ("gridmind/+/ieee13", "gridmind/telemetry/ieee13", True),
        ("gridmind/+/ieee14", "gridmind/frames/ieee13", False),
        ("+/+/+", "gridmind/frames/ieee13", True),
        ("+/+", "gridmind/frames/ieee13", False),
    ],
)
def test_topic_matching(topic_filter: str, topic: str, expected: bool) -> None:
    assert topic_matches(topic_filter, topic) is expected


# --------------------------------------------------------------------------- #
# In-memory broker
# --------------------------------------------------------------------------- #
def test_broker_requires_connection() -> None:
    broker = InMemoryTelemetryBroker()
    assert broker.health_check() is False
    with pytest.raises(RuntimeError, match="not connected"):
        broker.publish("gridmind/frames/ieee13", b"{}")
    with pytest.raises(RuntimeError, match="not connected"):
        broker.subscribe("gridmind/frames/+", lambda topic, payload: None)


def test_broker_routes_with_wildcards() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()

    single_level: list[str] = []
    multi_level: list[str] = []
    exact: list[str] = []
    broker.subscribe("gridmind/frames/+", lambda topic, payload: single_level.append(topic))
    broker.subscribe("gridmind/#", lambda topic, payload: multi_level.append(topic))
    broker.subscribe("gridmind/frames/ieee13", lambda topic, payload: exact.append(topic))

    broker.publish("gridmind/frames/ieee13", b"a")
    broker.publish("gridmind/frames/ieee123", b"b")
    broker.publish("gridmind/telemetry/ieee13/transformer/sub", b"c")
    broker.publish("other/frames/ieee13", b"d")

    assert single_level == ["gridmind/frames/ieee13", "gridmind/frames/ieee123"]
    assert multi_level == [
        "gridmind/frames/ieee13",
        "gridmind/frames/ieee123",
        "gridmind/telemetry/ieee13/transformer/sub",
    ]
    assert exact == ["gridmind/frames/ieee13"]
    assert broker.published_count == 4
    assert broker.delivered_count == 2 + 3 + 1
    assert len(broker.history) == 4
    assert broker.history[0] == ("gridmind/frames/ieee13", b"a")


def test_broker_history_is_bounded() -> None:
    broker = InMemoryTelemetryBroker(history_limit=2)
    broker.connect()
    for index in range(5):
        broker.publish(f"gridmind/frames/{index}", b"x")
    assert len(broker.history) == 2
    assert broker.published_count == 5


def test_broker_disconnect_clears_subscriptions() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    broker.subscribe("gridmind/#", lambda topic, payload: None)
    assert broker.subscription_filters == ("gridmind/#",)

    broker.disconnect()
    assert broker.subscription_filters == ()
    assert broker.health_check() is False


# --------------------------------------------------------------------------- #
# Publisher / subscriber round-trip
# --------------------------------------------------------------------------- #
def test_publisher_subscriber_round_trip_has_zero_dropped_frames() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id="ieee13")

    received: list[TelemetryFrame] = []
    subscriber.subscribe(received.append)

    frames = [_make_frame(step) for step in range(5)]
    for frame in frames:
        publisher.publish_frame(frame)

    assert len(received) == 5
    assert received == frames
    assert subscriber.received_count == 5
    assert subscriber.dead_letter_count == 0
    assert publisher.frames_published == 5
    assert publisher.bytes_published > 0
    # 5 frames + 5 transformer payloads, only the frame topic is subscribed
    assert broker.published_count == 10
    assert broker.delivered_count == 5


def test_publisher_emits_frame_and_transformer_topics() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    topics = publisher.publish_frame(_make_frame(3))

    assert topics == [
        "gridmind/frames/ieee13",
        "gridmind/telemetry/ieee13/transformer/sub",
    ]


def test_subscriber_wildcard_receives_every_feeder() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    assert subscriber.topic_filter == "gridmind/frames/+"

    received: list[TelemetryFrame] = []
    subscriber.subscribe(received.append)

    publisher.publish_frame(_make_frame(0, "ieee13"))
    publisher.publish_frame(_make_frame(0, "ieee123"))
    assert [frame.feeder_id for frame in received] == ["ieee13", "ieee123"]


def test_malformed_payloads_go_to_dead_letters() -> None:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id="ieee13")
    received: list[TelemetryFrame] = []
    subscriber.subscribe(received.append)

    broker.publish("gridmind/frames/ieee13", b"{not json")
    broker.publish("gridmind/frames/ieee13", b'{"unexpected": 1}')
    broker.publish("gridmind/frames/ieee13", _make_frame(1).model_dump_json())

    assert subscriber.dead_letter_count == 2
    assert subscriber.received_count == 1
    assert len(received) == 1


# --------------------------------------------------------------------------- #
# Mosquitto transport
# --------------------------------------------------------------------------- #
def test_mosquitto_transport_uses_callback_api_version_2() -> None:
    from paho.mqtt.client import CallbackAPIVersion

    transport = MosquittoTransport(host="127.0.0.1", port=1883, client_id="gridmind-test")
    assert transport.callback_api_version is CallbackAPIVersion.VERSION2
    assert transport.host == "127.0.0.1"
    assert transport.port == 1883


def test_mosquitto_health_check_and_connect_without_broker() -> None:
    if _broker_reachable():
        pytest.skip("a broker is listening on 127.0.0.1:1883")

    transport = MosquittoTransport(host="127.0.0.1", port=1883, connect_timeout_s=1.0)
    assert transport.health_check() is False
    with pytest.raises(OSError):
        transport.connect()


@pytest.mark.skipif(
    not _broker_reachable(), reason="no MQTT broker listening on 127.0.0.1:1883"
)
def test_live_mosquitto_publish_round_trip() -> None:
    transport = MosquittoTransport(host="127.0.0.1", port=1883, client_id="gridmind-live-test")
    transport.connect()
    try:
        received: list[TelemetryFrame] = []
        subscriber = TelemetrySubscriber(transport, topic_prefix="gridmind", feeder_id="ieee13")
        subscriber.subscribe(received.append)

        publisher = TelemetryPublisher(transport, topic_prefix="gridmind")
        publisher.publish_frame(_make_frame(0))

        deadline = time.monotonic() + 5.0
        while not received and time.monotonic() < deadline:
            time.sleep(0.05)

        assert len(received) == 1
        assert received[0] == _make_frame(0)
    finally:
        transport.disconnect()
