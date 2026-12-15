"""Unit tests for Module 1 - Transformer Intelligence (Part B, Stage 2, Phase 1)."""

import itertools
from pathlib import Path

import numpy as np
import pytest

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.transformer_intel import (
    FEATURE_NAMES,
    RiskThresholds,
    TransformerIntelConfig,
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
    train_and_export_transformer_risk,
)
from gridmind.schemas import (
    RiskLevel,
    TelemetryFrame,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation import load_c5791_config
from gridmind.simulation.scenario_runner import ScenarioRunner

ROOT = Path(__file__).resolve().parents[2]
INTEL_CONFIG = ROOT / "configs" / "transformer_intel.yaml"
THERMAL_CONFIG = ROOT / "configs" / "transformer_c5791.yaml"
SCENARIO_A = ROOT / "configs" / "scenarios" / "scenario_a_overload.yaml"
COMMITTED_ONNX = ROOT / "data" / "models" / "transformer_risk.onnx"
COMMITTED_MANIFEST = ROOT / "data" / "models" / "transformer_risk.manifest.json"


def _build_monitor(project_root: Path = ROOT) -> TransformerIntelligenceMonitor:
    config = load_transformer_intel_config(INTEL_CONFIG)
    thermal = load_c5791_config(THERMAL_CONFIG)
    host = OnnxPluginHost(require_checksum=True)
    return TransformerIntelligenceMonitor(host, thermal, config, project_root=project_root)


def _scenario_a_events(
    monitor: TransformerIntelligenceMonitor,
) -> list[dict[str, TransformerRiskEvent]]:
    runner = ScenarioRunner.from_yaml(SCENARIO_A, project_root=ROOT)
    result = runner.run()
    return [{event.asset_id: event for event in monitor.evaluate(frame)} for frame in result.frames]


def _reading(
    *,
    load_factor_k: float,
    ambient_c: float,
    hot_spot_c: float,
    rated_kva: float = 5000.0,
    unbalance_pct: float = 5.0,
) -> TransformerSensorReading:
    return TransformerSensorReading(
        asset_id="sub",
        load_kva=load_factor_k * rated_kva,
        rated_kva=rated_kva,
        load_factor_k=load_factor_k,
        phase_currents_a=[100.0, 100.0, 100.0],
        phase_unbalance_pct=unbalance_pct,
        ambient_temp_c=ambient_c,
        top_oil_temp_c=hot_spot_c - 25.0,
        hot_spot_temp_c=hot_spot_c,
        aging_factor_faa=1.0,
    )


# --------------------------------------------------------------------------- #
# Training and ONNX artefact gates
# --------------------------------------------------------------------------- #
def test_training_and_export_gate(tmp_path: Path) -> None:
    metrics = train_and_export_transformer_risk(tmp_path, seed=42, samples_per_class=300)

    assert metrics.precision >= 0.85
    assert metrics.recall >= 0.85
    assert metrics.f1 >= 0.90
    assert metrics.roc_auc >= 0.90
    assert metrics.n_train + metrics.n_test == 600
    assert metrics.manifest_path == tmp_path / "transformer_risk.manifest.json"

    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(metrics.manifest_path)
    assert manifest.plugin_id == "transformer_risk"
    assert manifest.inputs[0].feature_names == list(FEATURE_NAMES)
    assert manifest.sha256 is not None

    result = host.infer(
        "transformer_risk", {"features": np.zeros((1, len(FEATURE_NAMES)), np.float32)}
    )
    probabilities = result.outputs["probabilities"]
    assert probabilities.shape == (1, 2)
    assert 0.0 <= float(probabilities[0, 1]) <= 1.0


def test_committed_artifacts_load_and_infer_fast() -> None:
    assert COMMITTED_ONNX.is_file()
    assert COMMITTED_MANIFEST.is_file()
    assert COMMITTED_ONNX.stat().st_size < 500 * 1024

    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(COMMITTED_MANIFEST)
    assert manifest.plugin_id == "transformer_risk"
    assert manifest.module_owner.value == "transformer_intel"
    assert manifest.inputs[0].shape == [None, len(FEATURE_NAMES)]
    assert manifest.inputs[0].feature_names == list(FEATURE_NAMES)

    features = np.zeros((16, len(FEATURE_NAMES)), np.float32)
    result = host.infer("transformer_risk", {"features": features})
    assert result.latency_ms < 5.0
    assert result.outputs["probabilities"].shape == (16, 2)


# --------------------------------------------------------------------------- #
# Scenario A - early warning, headroom and risk progression
# --------------------------------------------------------------------------- #
def test_scenario_a_early_warning_precedes_120c() -> None:
    monitor = _build_monitor()
    events = _scenario_a_events(monitor)
    sub_events = [step["sub"] for step in events]

    assert len(sub_events) == 96
    first_warning = next(
        index
        for index, event in enumerate(sub_events)
        if event.risk_level in (RiskLevel.ELEVATED, RiskLevel.HIGH, RiskLevel.CRITICAL)
    )
    first_breach = next(
        index for index, event in enumerate(sub_events) if event.hot_spot_c >= 120.0
    )

    assert first_warning < first_breach
    lead_steps = first_breach - first_warning
    lead_minutes = lead_steps * 15
    assert lead_steps >= 1
    assert lead_minutes >= 15
    assert sub_events[first_warning].hot_spot_c < 120.0
    assert max(event.hot_spot_c for event in sub_events) > 140.0


def test_scenario_a_headroom_hits_zero_in_severe_overload() -> None:
    monitor = _build_monitor()
    events = _scenario_a_events(monitor)
    sub_events = [step["sub"] for step in events]

    assert sub_events[0].recommended_headroom_kva > 0.0
    assert any(event.recommended_headroom_kva == 0.0 for event in sub_events)
    # Severe overload: flat zero headroom while the hot spot is far above 130 C
    severe = [event for event in sub_events if event.hot_spot_c >= 140.0]
    assert severe
    assert all(event.recommended_headroom_kva == 0.0 for event in severe)
    assert all(event.recommended_headroom_kva >= 0.0 for event in sub_events)


def test_scenario_a_normal_low_load_frames_are_normal() -> None:
    monitor = _build_monitor()
    events = _scenario_a_events(monitor)

    for step in range(0, 40, 8):
        sub = events[step]["sub"]
        assert sub.risk_level is RiskLevel.NORMAL
        assert sub.recommended_headroom_kva > 0.0

    # Every transformer on the feeder is normal in the first frame
    assert all(event.risk_level is RiskLevel.NORMAL for event in events[0].values())


def test_scenario_a_events_json_round_trip() -> None:
    monitor = _build_monitor()
    events = _scenario_a_events(monitor)

    for step_events in events:
        for event in step_events.values():
            restored = TransformerRiskEvent.model_validate_json(event.model_dump_json())
            assert restored == event
            assert 0.0 <= event.anomaly_score <= 1.0
            assert event.inference_latency_ms >= 0.0


def test_headroom_decreases_monotonically_with_thermal_stress() -> None:
    monitor = _build_monitor()
    curves = [
        # (load factor, ambient C, cooling residual C) - progressively harsher
        (0.55, 24.0, 0.0),
        (0.70, 26.0, 0.0),
        (0.85, 29.0, 0.0),
        (0.95, 32.0, 0.0),
        (1.00, 34.0, 4.0),
        (1.05, 36.0, 8.0),
        (1.10, 38.0, 12.0),
        (1.20, 38.0, 15.0),
        (1.40, 38.0, 18.0),
    ]
    headrooms = [
        monitor.recommended_headroom_kva(
            _reading(
                load_factor_k=load,
                ambient_c=ambient,
                hot_spot_c=ambient + 45.0 + residual,
            ),
            residual,
        )
        for load, ambient, residual in curves
    ]
    assert all(later <= earlier for earlier, later in itertools.pairwise(headrooms))
    assert headrooms[0] > 0.0
    assert headrooms[-1] == 0.0


def test_safe_load_factor_is_physically_bounded() -> None:
    monitor = _build_monitor()
    k_safe = monitor.safe_load_factor(ambient_c=30.0, thermal_residual_c=0.0)
    assert 0.0 < k_safe <= 1.25
    derated = monitor.safe_load_factor(ambient_c=30.0, thermal_residual_c=15.0)
    assert derated < k_safe
    # At K_safe the steady-state hot spot equals the 110 C target
    hotspot = monitor._hotspot_at_load(30.0, k_safe)
    assert hotspot == pytest.approx(110.0, abs=0.05)


# --------------------------------------------------------------------------- #
# Configuration and edge cases
# --------------------------------------------------------------------------- #
def test_config_defaults_match_yaml() -> None:
    config = load_transformer_intel_config(INTEL_CONFIG)
    assert config.plugin_id == "transformer_risk"
    assert config.training_seed == 42
    assert config.target_hotspot_c == 110.0
    assert config.model_manifest_path == "data/models/transformer_risk.manifest.json"
    assert config.feature_schema == list(FEATURE_NAMES)
    thresholds = config.risk_thresholds
    assert thresholds.critical_hotspot_c == 130.0
    assert thresholds.high_hotspot_c == 115.0
    assert thresholds.elevated_hotspot_c == 105.0
    assert config.headroom.bisection_iterations == 20


def test_config_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="feature_schema"):
        TransformerIntelConfig(feature_schema=list(reversed(FEATURE_NAMES)))
    with pytest.raises(ValueError, match="k_safe_max"):
        TransformerIntelConfig(headroom={"k_safe_max": 0.0, "k_safe_min": 0.0})
    with pytest.raises(ValueError):
        RiskThresholds(elevated_score=1.5)


def test_monitor_rejects_manifest_with_wrong_plugin_id(tmp_path: Path) -> None:
    metrics = train_and_export_transformer_risk(tmp_path, seed=42, samples_per_class=40)
    config = load_transformer_intel_config(INTEL_CONFIG).model_copy(
        update={"model_manifest_path": str(metrics.manifest_path), "plugin_id": "other_plugin"}
    )
    monitor_host = OnnxPluginHost(require_checksum=True)
    with pytest.raises(ValueError, match="plugin_id"):
        TransformerIntelligenceMonitor(monitor_host, None, config, project_root=ROOT)


def test_evaluate_mapping_matches_evaluate() -> None:
    monitor = _build_monitor()
    runner = ScenarioRunner.from_yaml(SCENARIO_A, project_root=ROOT)
    frame: TelemetryFrame = runner.run().frames[0]
    mapping = monitor.evaluate_mapping(frame)
    assert set(mapping) == set(frame.transformers)
    assert all(isinstance(event, TransformerRiskEvent) for event in mapping.values())
