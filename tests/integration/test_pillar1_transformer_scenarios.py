"""Pillar 1 integration verification - Scenario A regression, cooling-fan failure,
phase-unbalance stress, stuck-sensor injection and fleet API/dashboard parity.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import opendssdirect as dss
import pytest
from fastapi.testclient import TestClient

from gridmind.dashboard.charts import build_transformer_thermal_figure
from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    DecisionFusionEngine,
    EcrioAdapterService,
    EdgeStepOutput,
    GridMindEdgePipeline,
    OnnxPluginHost,
    create_app,
)
from gridmind.modules.transformer_intel import (
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.schemas import (
    EcrioAlertEnvelope,
    RiskLevel,
    TelemetryFrame,
    TransformerFaultMode,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation import (
    OpenDSSEngine,
    TransformerThermalBank,
    load_c5791_config,
)
from gridmind.simulation.scenario_runner import (
    AmbientProfileConfig,
    CoolingEventConfig,
    LoadProfileConfig,
    ScenarioRunner,
    load_scenario_config,
)
from gridmind.simulation.virtual_sensors import (
    VirtualSensorEmulator,
    load_sensor_config,
)
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_A = ROOT / "configs" / "scenarios" / "scenario_a_overload.yaml"
THERMAL_CONFIG = ROOT / "configs" / "transformer_c5791.yaml"
INTEL_CONFIG = ROOT / "configs" / "transformer_intel.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
SENSOR_CONFIG = ROOT / "configs" / "sensors.yaml"


def _build_monitor() -> tuple[OnnxPluginHost, TransformerIntelligenceMonitor]:
    host = OnnxPluginHost(require_checksum=True)
    monitor = TransformerIntelligenceMonitor(
        host,
        load_c5791_config(THERMAL_CONFIG),
        load_transformer_intel_config(INTEL_CONFIG),
        project_root=ROOT,
    )
    return host, monitor


def _run_pipeline_scenario_a(tmp_path: Path) -> list[EdgeStepOutput]:
    scenario = load_scenario_config(SCENARIO_A)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id="ieee13")
    runner = ScenarioRunner(scenario, project_root=ROOT, publisher=publisher)
    pipeline = GridMindEdgePipeline.from_scenario_runner(
        runner, tmp_path / "pillar1_scenario_a.sqlite", project_root=ROOT
    )
    outputs: list[EdgeStepOutput] = []
    try:

        def on_frame(frame: TelemetryFrame) -> None:
            outputs.append(pipeline.process_frame(frame))

        subscriber.subscribe(on_frame)
        runner.run()
    finally:
        pipeline.close()
    return outputs


def _first_sub_alert(
    frame: TelemetryFrame, event: TransformerRiskEvent
) -> EcrioAlertEnvelope:
    snapshot = DecisionFusionEngine().evaluate(frame, transformer_risks=[event])
    assert len(snapshot.alerts) == 1
    return snapshot.alerts[0]


# --------------------------------------------------------------------------- #
# Test 1 - Scenario A regression & upgrade check
# --------------------------------------------------------------------------- #
def test_scenario_a_regression_aging_countdown_and_m1_m3_coupling(
    tmp_path: Path,
) -> None:
    outputs = _run_pipeline_scenario_a(tmp_path)
    assert len(outputs) == 96
    assert len(outputs) == 96
    sub_events: list[TransformerRiskEvent] = []
    for output in outputs:
        sub_event = next(
            event for event in output.transformer_risks if event.asset_id == "sub"
        )
        sub_events.append(sub_event)

    first_warning = next(
        index
        for index, event in enumerate(sub_events)
        if event.risk_level is not RiskLevel.NORMAL
    )
    first_breach = next(
        index for index, event in enumerate(sub_events) if event.hot_spot_c >= 120.0
    )
    lead_steps = first_breach - first_warning
    assert lead_steps * 15 >= 60
    assert sub_events[first_warning].fault_mode in (
        TransformerFaultMode.COOLING_DEGRADATION,
        TransformerFaultMode.OVERLOAD_RAMP,
    )
    assert sub_events[first_warning].fault_mode is (
        TransformerFaultMode.COOLING_DEGRADATION
    )
    assert all(event.cumulative_lol_pct > 0.0 for event in sub_events)
    assert sub_events[-1].cumulative_lol_pct > 0.1
    countdown = sub_events[first_warning].estimated_minutes_to_120c
    assert countdown is not None
    assert 0.0 < countdown < 120.0
    assert sub_events[first_warning].predicted_hotspot_60m_c is not None
    assert sub_events[first_warning].predicted_hotspot_120m_c is not None
    zero_headroom = [
        output
        for output in outputs
        if any(
            event.asset_id == "sub" and event.recommended_headroom_kva == 0.0
            for event in output.transformer_risks
        )
    ]
    assert zero_headroom
    assert any(
        any(float(value) > 0.0 for value in schedule)
        for output in outputs
        for schedule in output.dispatch_plan.flexible_load_shed_kw.values()
    )


# --------------------------------------------------------------------------- #
# Test 2 - Pure cooling-fan failure at moderate load (K ~ 0.85, eta = 0.55)
# --------------------------------------------------------------------------- #
def test_pure_cooling_fan_failure_at_moderate_load_emits_cooling_workflow() -> None:
    base = load_scenario_config(SCENARIO_A)
    scenario = base.model_copy(
        update={
            "num_steps": 4,
            "load_profile": LoadProfileConfig(
                base_multiplier=1.07,
                diurnal_amplitude=0.0,
                diurnal_peak_step=0,
            ),
            "ambient_profile": AmbientProfileConfig(
                min_c=18.0, max_c=18.0, peak_step=0
            ),
            "cooling_events": [
                CoolingEventConfig(
                    step=0,
                    transformer_id="sub",
                    cooling_efficiency_factor=0.55,
                )
            ],
            "fault_events": [],
            "sensor_overrides": {},
        }
    )
    runner = ScenarioRunner(scenario, project_root=ROOT)
    _host, monitor = _build_monitor()
    matched: tuple[TelemetryFrame, TransformerRiskEvent] | None = None
    for frame in runner.run().frames:
        events = {event.asset_id: event for event in monitor.evaluate(frame)}
        event = events["sub"]
        reading = frame.transformers["sub"]
        assert 0.82 <= reading.load_factor_k <= 0.89
        if matched is None and event.fault_mode is TransformerFaultMode.COOLING_DEGRADATION:
            assert event.hot_spot_c < 120.0
            matched = (frame, event)
    assert matched is not None
    frame, event = matched
    assert event.risk_level is not RiskLevel.NORMAL
    alert = _first_sub_alert(frame, event)
    checklist = " ".join(alert.mobile_card.inspection_checklist)
    glass = " ".join(step.short_instruction for step in alert.glass_steps.steps)
    for token in ("ONAF", "radiator", "IR thermography", "C57.91", "residual = +"):
        assert token in checklist
    assert len(alert.glass_steps.steps) == 4
    assert "sub" in glass and "cooling" in glass.lower()
    assert all(
        len(step.short_instruction) <= 80
        for step in alert.glass_steps.steps
    )


# --------------------------------------------------------------------------- #
# Test 3 - Phase-unbalance stress injection (OpenDSS 3-phase terminal currents)
# --------------------------------------------------------------------------- #
def test_phase_unbalance_stress_injection_emits_clamp_meter_workflow() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    for index in range(1, dss.Loads.Count() + 1):
        dss.Loads.Idx(index)
        dss.Loads.kW(0.0)
        dss.Loads.kvar(0.0)
    for index in range(1, dss.Capacitors.Count() + 1):
        dss.Capacitors.Idx(index)
        dss.CktElement.Enabled(False)
    dss.Text.Command(
        "New Load.pillar1_phase_stress Bus1=60.1 Phases=1 kV=4.16 "
        "kW=3000 kvar=750 Model=1"
    )
    snapshot = engine.solve()
    metrics = snapshot.transformer_metrics["reg1a"]
    assert metrics.phase_unbalance_pct > 25.0
    assert metrics.neg_seq_ratio > 0.42
    thermal_config = load_c5791_config(THERMAL_CONFIG)
    thermal_states = TransformerThermalBank.from_snapshot(
        snapshot, thermal_config, ambient_c=25.0
    ).step_from_snapshot(snapshot, 25.0, 900.0)
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSOR_CONFIG), substation_bus=engine.source_bus
    )
    frame = emulator.emulate(
        snapshot=snapshot,
        thermal_states=thermal_states,
        timestamp_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        dt_seconds=900.0,
        ambient_temp_c=25.0,
        bess_soc_pct={},
        bess_power_kw={},
        pv_outputs_kw={},
        meter_loads_kw=engine.get_load_kw_by_name(),
    )
    reading = frame.transformers["reg1a"]
    assert isinstance(reading, TransformerSensorReading)
    assert reading.phase_unbalance_pct == pytest.approx(metrics.phase_unbalance_pct)
    assert reading.neg_seq_ratio == pytest.approx(metrics.neg_seq_ratio)

    _host, monitor = _build_monitor()
    event = monitor.evaluate_mapping(frame)["reg1a"]
    assert event.fault_mode is TransformerFaultMode.PHASE_UNBALANCE_STRESS
    assert event.risk_level is RiskLevel.ELEVATED
    assert event.hot_spot_c < 120.0
    alert = _first_sub_alert(frame, event)
    checklist = " ".join(alert.mobile_card.inspection_checklist)
    glass_steps = list(alert.glass_steps.steps)
    glass = " ".join(step.short_instruction for step in glass_steps)
    assert "clamp meter" in checklist
    assert "A/B/C" in checklist and "neutral" in checklist
    assert "open-phase fuses" in checklist and "bushing" in checklist
    assert len(glass_steps) == 4
    assert "reg1a" in glass and "phase terminals" in glass and "neutral" in glass.lower()
    assert alert.severity.value == "WARNING"


# --------------------------------------------------------------------------- #
# Test 4 - Stuck temperature sensor injection
# --------------------------------------------------------------------------- #
def test_stuck_sensor_injection_diagnoses_and_preserves_headroom() -> None:
    frames = ScenarioRunner(load_scenario_config(SCENARIO_A), project_root=ROOT).run().frames
    _host, monitor = _build_monitor()
    frozen = frames[0].transformers["sub"]
    matched: tuple[TelemetryFrame, TransformerRiskEvent] | None = None
    for frame in frames[:49]:
        stuck_reading = frame.transformers["sub"].model_copy(
            update={
                "top_oil_temp_c": frozen.top_oil_temp_c,
                "hot_spot_temp_c": frozen.hot_spot_temp_c,
                "aging_factor_faa": frozen.aging_factor_faa,
            }
        )
        replaced = dict(frame.transformers)
        replaced["sub"] = stuck_reading
        injected = frame.model_copy(update={"transformers": replaced})
        event = monitor.evaluate_mapping(injected)["sub"]
        if event.fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
            matched = (injected, event)
            break
    assert matched is not None
    frame, event = matched
    assert event.risk_level is RiskLevel.ELEVATED
    assert event.recommended_headroom_kva > 0.0
    assert "RTD" in event.inspection_action or "PT100" in event.inspection_action
    alert = _first_sub_alert(frame, event)
    assert alert.severity.value == "WARNING"
    checklist = " ".join(alert.mobile_card.inspection_checklist)
    glass_steps = list(alert.glass_steps.steps)
    glass = " ".join(step.short_instruction for step in glass_steps)
    assert "DO NOT shed load" in checklist
    assert "RTD/PT100" in checklist and "gateway ADC" in checklist
    assert "handheld IR thermometer" in checklist
    assert len(glass_steps) == 3
    assert "sub" in glass and "RTD/PT100" in glass and "ADC" in glass
    assert all(len(step.short_instruction) <= 80 for step in glass_steps)


# --------------------------------------------------------------------------- #
# Test 5 - Fleet API endpoint & dashboard client parity
# --------------------------------------------------------------------------- #
def test_fleet_endpoint_and_dashboard_clients_return_ranked_fleet(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "http_gateway_fleet.sqlite")
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "embedded_fleet.sqlite")
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http("http://testserver", client=test_client)
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            before = test_client.get("/api/v1/transformers/fleet")
            assert before.status_code == 404
            assert before.json()["detail"] == "No transformer fleet data available yet."
            assert http_client.get_transformer_fleet() is None
            assert embedded_client.get_transformer_fleet() is None

            http_summary = http_client.run_scenario("scenario_a")
            embedded_summary = embedded_client.run_scenario("scenario_a")
            assert http_summary.steps_executed == embedded_summary.steps_executed == 96

            http_fleet = http_client.get_transformer_fleet()
            embedded_fleet = embedded_client.get_transformer_fleet()
            assert http_fleet is not None and embedded_fleet is not None
            assert http_fleet.feeder_id == embedded_fleet.feeder_id == "ieee13"
            assert http_fleet.total_assets == embedded_fleet.total_assets == 5
            assert http_fleet.fleet_min_health_index == pytest.approx(
                embedded_fleet.fleet_min_health_index
            )
            assert http_fleet.fleet_mean_health_index == pytest.approx(
                embedded_fleet.fleet_mean_health_index
            )
            assert (
                http_fleet.assets_at_risk_count
                == embedded_fleet.assets_at_risk_count
            )
            assert len(http_fleet.assets) == 5
            assert {asset.asset_id for asset in http_fleet.assets} >= {
                "sub",
                "reg1",
                "reg2",
                "reg3",
                "xfm1",
            }
            assert [asset.asset_id for asset in http_fleet.assets] == [
                asset.asset_id for asset in embedded_fleet.assets
            ]
            for http_asset, embedded_asset in zip(
                http_fleet.assets, embedded_fleet.assets, strict=True
            ):
                assert http_asset.health_index == pytest.approx(
                    embedded_asset.health_index
                )
                assert http_asset.fault_mode is embedded_asset.fault_mode
                assert http_asset.risk_level is embedded_asset.risk_level
                assert http_asset.recommended_headroom_kva == pytest.approx(
                    embedded_asset.recommended_headroom_kva
                )
                assert http_asset.cumulative_lol_pct == pytest.approx(
                    embedded_asset.cumulative_lol_pct
                )
                assert http_asset.phase_unbalance_pct == pytest.approx(
                    embedded_asset.phase_unbalance_pct
                )
                assert http_asset.predicted_hotspot_120m_c == pytest.approx(
                    embedded_asset.predicted_hotspot_120m_c
                )
            indices = [asset.health_index for asset in http_fleet.assets]
            assert indices == sorted(indices)
            assert http_fleet.fleet_min_health_index == pytest.approx(min(indices))
            assert http_fleet.fleet_mean_health_index == pytest.approx(
                sum(indices) / len(indices)
            )
            assert http_fleet.assets_at_risk_count == sum(
                1 for value in indices if value < 85.0
            )
            assert http_fleet.assets[0].asset_id == "sub"
            assert http_fleet.assets[0].fault_mode in (
                TransformerFaultMode.COOLING_DEGRADATION,
                TransformerFaultMode.OVERLOAD_RAMP,
            )

            direct = test_client.get("/api/v1/transformers/fleet")
            assert direct.status_code == 200
            assert direct.json()["feeder_id"] == "ieee13"
            assert direct.json()["total_assets"] == 5

            trace = http_client.get_latest_trace()
            assert trace is not None
            step52 = trace.steps[52]
            assert step52.transformer_fault_mode in (
                "COOLING_DEGRADATION",
                "OVERLOAD_RAMP",
            )
            assert step52.transformer_health_index < 100.0
            assert step52.transformer_lol_pct > 0.0
            assert step52.transformer_unbalance_pct >= 0.0
            assert step52.transformer_minutes_to_120c is not None
            assert step52.transformer_predicted_60m_c is not None
            assert step52.transformer_predicted_120m_c is not None
            figure = build_transformer_thermal_figure(trace.steps, 52)
            forecast_trace = next(
                item
                for item in figure.data
                if item.name == "2h Projected Hot-Spot Forecast"
            )
            assert list(forecast_trace.x) == [52, 56, 60]
            assert float(forecast_trace.y[1]) == pytest.approx(
                step52.transformer_predicted_60m_c
            )
            assert float(forecast_trace.y[2]) == pytest.approx(
                step52.transformer_predicted_120m_c
            )
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()
