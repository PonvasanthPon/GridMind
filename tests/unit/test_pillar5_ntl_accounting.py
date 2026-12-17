"""Pillar 5 unit tests: DT energy accounting, AT&C decomposition, 4-way attribution,
8th ONNX plugin contract and SQLite inspection-case lifecycle.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError
from sklearn.metrics import f1_score, recall_score
from sklearn.model_selection import train_test_split

from gridmind.edge_runtime import (
    OfflineEdgeStore,
    OnnxPluginHost,
    load_ecrio_adapter_config,
)
from gridmind.modules.energy_loss import (
    EnergyLossConfig,
    NtlCoordinator,
    build_inspection_case,
    build_zone_assignment,
    deterministic_ntl_case_id,
    extract_root_cause_features,
    generate_root_cause_dataset,
    load_energy_loss_config,
    recompute_accounting_kpis,
    train_and_export_ntl_root_cause_classifier,
)
from gridmind.modules.energy_loss.root_cause_classifier import (
    PLUGIN_ID,
)
from gridmind.schemas import (
    NTL_ROOT_CAUSE_CLASSES,
    NTL_ROOT_CAUSE_FEATURE_NAMES,
    DtZoneEnergyBalance,
    EnergyAccountingResponse,
    EnergyAccountingWaterfall,
    LossClassification,
    NtlAuditEvent,
    NtlCaseListResponse,
    NtlInspectionCase,
    NtlInspectionStatus,
    NtlInvestigationCandidate,
    NtlRecommendedTeam,
    NtlRootCauseClass,
    SmartMeterReading,
    SuspiciousAccountRecord,
    TelemetryFrame,
)
from gridmind.simulation import OpenDSSEngine

ROOT = Path(__file__).resolve().parents[2]
LOSS_CONFIG_PATH = ROOT / "configs" / "energy_loss.yaml"
PLUGIN_MANIFEST = ROOT / "data" / "models" / f"{PLUGIN_ID}.manifest.json"
PLUGIN_ONNX = ROOT / "data" / "models" / f"{PLUGIN_ID}.onnx"
START = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def config() -> EnergyLossConfig:
    return load_energy_loss_config(LOSS_CONFIG_PATH)


def _synthetic_frames(
    *,
    steps: int = 96,
    seed: int = 17,
    base_kw: dict[str, float] | None = None,
    bypass: dict[str, float] | None = None,
    drift: dict[str, float] | None = None,
    billed_gap: dict[str, float] | None = None,
    flat: dict[str, float] | None = None,
) -> tuple[list[TelemetryFrame], dict[str, float]]:
    """Build deterministic meter/feeder telemetry with selectable anomalies."""
    default_base = {
        "healthy1": 100.0,
        "healthy2": 100.0,
        "healthy3": 100.0,
        "healthy4": 100.0,
        "healthy5": 100.0,
        "theft": 100.0,
        "drift": 100.0,
        "billing": 100.0,
    }
    base = dict(base_kw or default_base)
    bypass = bypass or {}
    drift = drift or {}
    billed_gap = billed_gap or {}
    flat = flat or {}
    rng = np.random.Generator(np.random.PCG64(seed))
    steps_index = np.arange(steps)
    hours = (steps_index % 96) * 0.25
    shape = 0.9 + 0.15 * np.sin(2.0 * np.pi * (hours - 8.0) / 24.0)
    true_kw: dict[str, np.ndarray] = {}
    true_energy: dict[str, np.ndarray] = {}
    for meter_id, kw in base.items():
        # Impose a fixed positive daily profile shape with low meter noise.
        load_kw = kw * shape
        true_kw[meter_id] = load_kw
        true_energy[meter_id] = load_kw * 0.25 * (
            1.0 + rng.normal(0.0, 0.003, steps)
        )
    meter_energy: dict[str, np.ndarray] = {}
    for meter_id, values in true_energy.items():
        series = values.copy()
        if meter_id in bypass:
            series = series * (1.0 - bypass[meter_id])
        if meter_id in drift:
            series = series * (1.0 - drift[meter_id])
        if meter_id in flat:
            frozen = float(values.mean()) * flat[meter_id]
            series = np.full(steps, frozen)
        meter_energy[meter_id] = np.maximum(series, 0.0)

    total_true_kw = sum(true_kw.values())
    technical_loss_kw = 10.0
    frames: list[TelemetryFrame] = []
    for step in range(steps):
        meters: dict[str, SmartMeterReading] = {}
        for meter_id in sorted(base):
            energy = float(meter_energy[meter_id][step])
            billed_value: float | None = None
            if meter_id in billed_gap:
                billed_value = energy * (1.0 - billed_gap[meter_id])
            meters[meter_id] = SmartMeterReading(
                meter_id=meter_id,
                bus_id=f"bus-{meter_id}",
                interval_kwh=energy,
                billed_interval_kwh=billed_value,
            )
        frames.append(
            TelemetryFrame(
                frame_id=f"synthetic-step-{step:05d}",
                timestamp_utc=START + timedelta(minutes=15 * step),
                sim_step=step,
                dt_seconds=900.0,
                feeder_id="synthetic123",
                substation_p_kw=float(total_true_kw[step]) + technical_loss_kw,
                substation_q_kvar=0.0,
                technical_losses_kw=technical_loss_kw,
                bus_measurements={},
                branch_currents_a={},
                transformers={},
                smart_meters=meters,
                pv_outputs_kw={},
                bess_soc_pct={},
                bess_power_kw={},
                switch_states={},
                ambient_temp_c=25.0,
                sensor_observability_pct=100.0,
            )
        )
    return frames, base


def _candidate(
    meter_id: str = "meter-1",
    root_cause: NtlRootCauseClass = NtlRootCauseClass.SUSPECTED_NTL_THEFT,
) -> NtlInvestigationCandidate:
    team = {
        NtlRootCauseClass.METER_DRIFT: NtlRecommendedTeam.METERING_LAB,
        NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY: (
            NtlRecommendedTeam.BILLING_AUDIT
        ),
        NtlRootCauseClass.SUSPECTED_NTL_THEFT: NtlRecommendedTeam.REVENUE_PROTECTION,
        NtlRootCauseClass.NORMAL: NtlRecommendedTeam.NO_ACTION,
    }[root_cause]
    return NtlInvestigationCandidate(
        meter_id=meter_id,
        bus_id=f"bus-{meter_id}",
        dt_zone_id=f"lateral-{meter_id}",
        root_cause_class=root_cause,
        recommended_team=team,
        recommended_action="field audit only",
        priority_score=75.0,
        class_probabilities={
            class_name: (1.0 if class_name == root_cause.value else 0.0)
            for class_name in NTL_ROOT_CAUSE_CLASSES
        },
        attributed_kwh=120.0,
        estimated_revenue_at_risk_usd=16.8,
        evidence={name: 0.0 for name in NTL_ROOT_CAUSE_FEATURE_NAMES},
    )


# --------------------------------------------------------------------------- #
# 1. Accounting decomposition math and DT-zone reconciliation
# --------------------------------------------------------------------------- #
def test_four_way_attribution_and_waterfall_atc_vs_ntl_identities(
    config: EnergyLossConfig,
) -> None:
    frames, base_kw = _synthetic_frames(
        bypass={"theft": 0.35},
        drift={"drift": 0.02},
        billed_gap={"billing": 0.45},
    )
    coordinator = NtlCoordinator(
        config,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
    )
    event = coordinator.audit(frames)
    assert event.auto_disconnect is False
    waterfall = event.accounting
    assert waterfall is not None
    by_meter = {item.meter_id: item for item in event.investigation_candidates}
    assert by_meter["theft"].root_cause_class is NtlRootCauseClass.SUSPECTED_NTL_THEFT
    assert by_meter["theft"].recommended_team is NtlRecommendedTeam.REVENUE_PROTECTION
    assert by_meter["drift"].root_cause_class is NtlRootCauseClass.METER_DRIFT
    assert by_meter["drift"].recommended_team is NtlRecommendedTeam.METERING_LAB
    assert (
        by_meter["billing"].root_cause_class
        is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
    )
    assert by_meter["billing"].recommended_team is NtlRecommendedTeam.BILLING_AUDIT
    for meter_id in ("healthy1", "healthy2", "healthy3", "healthy4", "healthy5"):
        assert meter_id not in by_meter

    # Exact algebraic decomposition identities.
    assert waterfall.energy_metered_kwh == pytest.approx(
        sum(
            reading.interval_kwh
            for frame in frames
            for reading in frame.smart_meters.values()
        ),
        rel=1e-9,
    )
    assert waterfall.residual_unaccounted_kwh == pytest.approx(
        max(
            0.0,
            waterfall.energy_supplied_kwh
            - waterfall.energy_metered_kwh
            - waterfall.technical_loss_kwh,
        ),
        rel=1e-9,
    )
    assert waterfall.energy_supplied_kwh == pytest.approx(
        waterfall.energy_metered_kwh
        + waterfall.technical_loss_kwh
        + waterfall.residual_unaccounted_kwh,
        rel=1e-9,
    )
    assert waterfall.energy_billed_kwh == pytest.approx(
        waterfall.energy_metered_kwh - waterfall.commercial_billing_gap_kwh,
        rel=1e-9,
    )
    assert waterfall.commercial_billing_gap_kwh > 0.0
    assert waterfall.attributed_suspected_ntl_kwh > 0.0
    assert waterfall.attributed_meter_drift_kwh > 0.0
    assert waterfall.billing_efficiency_pct == pytest.approx(
        100.0 * waterfall.energy_billed_kwh / waterfall.energy_supplied_kwh,
        rel=1e-9,
    )
    assert waterfall.td_loss_pct == pytest.approx(
        100.0 * (1.0 - waterfall.energy_metered_kwh / waterfall.energy_supplied_kwh),
        rel=1e-9,
    )
    assert waterfall.atc_loss_pct == pytest.approx(
        100.0
        * (
            1.0
            - (waterfall.billing_efficiency_pct / 100.0)
            * (waterfall.collection_efficiency_pct / 100.0)
        ),
        rel=1e-9,
    )
    assert waterfall.atc_loss_pct > waterfall.suspected_ntl_pct
    assert waterfall.estimated_revenue_at_risk_usd == pytest.approx(
        waterfall.attributed_suspected_ntl_kwh * 0.14,
        rel=1e-9,
    )

    # DT/lateral zone reconciliation and localization.
    zones = event.dt_zones
    assert len(zones) >= 3
    assert sum(zone.energy_supplied_kwh for zone in zones) == pytest.approx(
        waterfall.energy_supplied_kwh, rel=1e-6
    )
    assert sum(zone.energy_metered_kwh for zone in zones) == pytest.approx(
        waterfall.energy_metered_kwh, rel=1e-6
    )
    assert sum(zone.technical_loss_kwh for zone in zones) == pytest.approx(
        waterfall.technical_loss_kwh, rel=1e-6
    )
    assert sum(zone.residual_unaccounted_kwh for zone in zones) == pytest.approx(
        waterfall.residual_unaccounted_kwh, rel=1e-6
    )
    top_zone = sorted(
        zones, key=lambda zone: zone.residual_unaccounted_kwh, reverse=True
    )[0]
    assert "theft" in top_zone.meter_ids
    assert top_zone.attributed_suspected_ntl_kwh > 0.0
    assert top_zone.energy_billed_kwh >= 0.0
    assert all(zone.auto_disconnect is False for zone in zones)

    # Priority ranking is deterministic, descending and bounded.
    scores = [item.priority_score for item in event.investigation_candidates]
    assert scores == sorted(scores, reverse=True)
    assert all(0.0 <= score <= 100.0 for score in scores)
    assert event.investigation_candidates[0].meter_id == "theft"
    assert all(
        item.auto_disconnect is False for item in event.investigation_candidates
    )


def test_collection_efficiency_override_recomputes_atc_and_revenue(
    config: EnergyLossConfig,
) -> None:
    frames, base_kw = _synthetic_frames(bypass={"theft": 0.35})
    coordinator = NtlCoordinator(
        config,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
    )
    event = coordinator.audit(frames)
    waterfall = event.accounting
    assert waterfall is not None
    updated = recompute_accounting_kpis(
        waterfall,
        collection_efficiency_pct=100.0,
        tariff_usd_per_kwh=0.25,
    )
    assert updated.collection_efficiency_pct == pytest.approx(100.0)
    assert updated.atc_loss_pct == pytest.approx(
        100.0 - updated.billing_efficiency_pct, rel=1e-9
    )
    assert updated.atc_loss_pct < waterfall.atc_loss_pct
    assert updated.estimated_revenue_at_risk_usd == pytest.approx(
        updated.attributed_suspected_ntl_kwh * 0.25, rel=1e-9
    )


def test_dt_zone_accounting_uses_real_ieee123_topology_graph() -> None:
    engine = OpenDSSEngine.from_yaml(ROOT / "configs" / "feeder_ieee123.yaml")
    engine.load()
    loads = engine.get_load_kw_by_name()
    meter_buses = {name: bus for name, (bus, _kw) in loads.items()}
    assignment = build_zone_assignment(
        engine.get_topology_edges(), engine.source_bus, meter_buses
    )
    assert len(set(assignment.zone_of_meter.values())) > 10
    assert assignment.zone_of_meter["s47"] != assignment.zone_of_meter["s48"]
    assert assignment.zone_of_meter["s49b"] == assignment.zone_of_meter["s50c"]
    assert assignment.zone_of_meter["s49b"] == "lateral-49"
    assert assignment.zone_of_meter["s47"] == "lateral-47"
    for zone_id in set(assignment.zone_of_meter.values()):
        assert assignment.upstream_transformer_by_zone.get(zone_id)
        assert assignment.buses_by_zone.get(zone_id)


# --------------------------------------------------------------------------- #
# 2. 4-way separation, stale-read commercial class, clean control
# --------------------------------------------------------------------------- #
def test_commercial_stale_flat_read_separates_from_theft(
    config: EnergyLossConfig,
) -> None:
    frames, base_kw = _synthetic_frames(flat={"billing": 0.70})
    coordinator = NtlCoordinator(
        config,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
    )
    event = coordinator.audit(frames)
    by_meter = {item.meter_id: item for item in event.investigation_candidates}
    assert "billing" in by_meter
    candidate = by_meter["billing"]
    assert (
        candidate.root_cause_class
        is NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY
    )
    assert candidate.recommended_team is NtlRecommendedTeam.BILLING_AUDIT
    assert "theft" not in by_meter
    assert event.accounting is not None
    assert event.accounting.commercial_billing_gap_kwh > 0.0
    assert event.accounting.attributed_suspected_ntl_kwh == pytest.approx(0.0)


def test_clean_nominal_control_has_zero_false_positive_cases(
    config: EnergyLossConfig,
) -> None:
    frames, base_kw = _synthetic_frames()
    coordinator = NtlCoordinator(
        config,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
    )
    event = coordinator.audit(frames)
    assert event.suspicious_accounts == []
    assert event.investigation_candidates == []
    assert event.dt_zones  # zones still reconcile for the feeder
    assert event.accounting is not None
    assert event.accounting.attributed_suspected_ntl_kwh == pytest.approx(0.0)
    assert event.accounting.attributed_meter_drift_kwh == pytest.approx(0.0)
    assert event.accounting.commercial_billing_gap_kwh == pytest.approx(0.0)
    assert event.auto_disconnect is False


def test_root_cause_feature_contract_and_billed_gap_ratio(
    config: EnergyLossConfig,
) -> None:
    frames, base_kw = _synthetic_frames(
        bypass={"theft": 0.35}, billed_gap={"billing": 0.45}
    )
    feature_set = extract_root_cause_features(
        frames, config, account_base_kw=base_kw
    )
    assert feature_set.features.shape == (len(feature_set.meter_ids), 12)
    assert feature_set.features.dtype == np.float32
    assert bool(np.all(np.isfinite(feature_set.features)))
    row_of = {meter_id: row for row, meter_id in enumerate(feature_set.meter_ids)}
    theft_row = feature_set.features[row_of["theft"]]
    billing_row = feature_set.features[row_of["billing"]]
    healthy_row = feature_set.features[row_of["healthy1"]]
    assert float(theft_row[0]) == pytest.approx(0.65, abs=0.03)
    assert float(healthy_row[0]) == pytest.approx(1.0, abs=0.03)
    assert float(billing_row[7]) == pytest.approx(0.45, abs=0.02)
    assert float(theft_row[7]) == pytest.approx(0.0, abs=1e-6)


# --------------------------------------------------------------------------- #
# 3. Hard audit-only safety contract
# --------------------------------------------------------------------------- #
def test_auto_disconnect_is_rejected_across_all_new_contracts() -> None:
    with pytest.raises(ValidationError):
        EnergyAccountingWaterfall.model_validate({"auto_disconnect": True})
    with pytest.raises(ValidationError):
        DtZoneEnergyBalance.model_validate(
            {"zone_id": "lateral-1", "auto_disconnect": True}
        )
    candidate_payload = _candidate().model_dump()
    candidate_payload["auto_disconnect"] = True
    with pytest.raises(ValidationError):
        NtlInvestigationCandidate.model_validate(candidate_payload)
    case_payload = build_inspection_case(_candidate(), feeder_id="ieee123").model_dump()
    case_payload["auto_disconnect"] = True
    with pytest.raises(ValidationError):
        NtlInspectionCase.model_validate(case_payload)
    with pytest.raises(ValidationError):
        EnergyAccountingResponse.model_validate({"auto_disconnect": True})
    with pytest.raises(ValidationError):
        NtlCaseListResponse.model_validate({"auto_disconnect": True})
    with pytest.raises(ValidationError):
        SuspiciousAccountRecord.model_validate(
            {
                "meter_id": "m1",
                "bus_id": "bus",
                "anomaly_score": 0.8,
                "classification": LossClassification.SUSPECTED_NTL.value,
                "estimated_missing_kwh": 10.0,
                "recommended_audit_action": "audit",
                "auto_disconnect": True,
            }
        )


# --------------------------------------------------------------------------- #
# 4. 8th ONNX plugin contract, quality, parity and latency gates
# --------------------------------------------------------------------------- #
def test_eighth_onnx_plugin_contract_checksum_and_quality() -> None:
    adapter_config = load_ecrio_adapter_config(
        ROOT / "configs" / "ecrio_adapter.yaml"
    )
    assert len(adapter_config.default_plugins) == 8
    assert PLUGIN_ID in {item.name for item in adapter_config.default_plugins}
    assert PLUGIN_MANIFEST.is_file() and PLUGIN_ONNX.is_file()
    payload: dict[str, Any] = json.loads(
        PLUGIN_MANIFEST.read_text(encoding="utf-8")
    )
    assert payload["plugin_id"] == PLUGIN_ID
    assert payload["module_owner"] == "energy_loss"
    assert payload["inputs"][0]["shape"] == [None, 12]
    assert payload["inputs"][0]["feature_names"] == list(NTL_ROOT_CAUSE_FEATURE_NAMES)
    probability_spec = next(
        item for item in payload["outputs"] if item["shape"] == [None, 4]
    )
    assert probability_spec["dtype"] == "float32"
    label_spec = next(
        item for item in payload["outputs"] if item["shape"] == [None]
    )
    assert label_spec["dtype"] == "int64"
    metadata = payload["metadata"]
    assert metadata["holdout_macro_f1"] >= 0.96
    assert metadata["holdout_min_class_recall"] >= 0.94
    assert metadata["max_onnx_parity_abs_diff"] < 1e-4
    assert metadata["measured_p50_latency_ms"] < 1.0
    assert metadata["measured_p95_latency_ms"] < 2.0
    assert metadata["total_samples"] >= 2400
    assert metadata["samples_per_class"] == 600
    digest = hashlib.sha256(PLUGIN_ONNX.read_bytes()).hexdigest()
    assert payload["sha256"] == digest

    host = OnnxPluginHost(require_checksum=True)
    loaded = host.load_plugin(PLUGIN_MANIFEST)
    assert loaded.plugin_id == PLUGIN_ID
    features = np.zeros((5, 12), dtype=np.float32)
    output = host.infer(PLUGIN_ID, {"features": features})
    probabilities = np.asarray(output.outputs["probabilities"])
    assert probabilities.shape == (5, 4)
    assert probabilities.dtype == np.float32
    assert np.allclose(probabilities.sum(axis=1), 1.0, atol=1e-4)
    assert "label" in output.outputs


def test_eighth_onnx_plugin_heldout_quality_recomputed_from_artifact(
    config: EnergyLossConfig,
) -> None:
    dataset = generate_root_cause_dataset(
        config,
        seed=20260401,
        samples_per_class=600,
        use_real_calibration=True,
        project_root=ROOT,
    )
    assert dataset.features.shape == (2412, 12)
    _, x_test, _, y_test = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=config.root_cause_classifier.test_fraction,
        random_state=20260401,
        stratify=dataset.labels,
    )
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(PLUGIN_MANIFEST)
    result = host.infer(PLUGIN_ID, {"features": x_test})
    probabilities = np.asarray(result.outputs["probabilities"], dtype=np.float64)
    predicted = np.argmax(probabilities, axis=1)
    macro_f1 = float(f1_score(y_test, predicted, average="macro"))
    per_class_recall = recall_score(
        y_test, predicted, average=None, labels=[0, 1, 2, 3]
    )
    assert macro_f1 >= 0.96
    assert float(np.min(per_class_recall)) >= 0.94


def test_eighth_onnx_plugin_retrain_reproduces_parity_and_latency(
    tmp_path: Path, config: EnergyLossConfig
) -> None:
    metrics = train_and_export_ntl_root_cause_classifier(
        tmp_path,
        config=config,
        seed=20260401,
        samples_per_class=120,
        use_real_calibration=False,
    )
    assert metrics.manifest_path == tmp_path / f"{PLUGIN_ID}.manifest.json"
    assert metrics.macro_f1 >= 0.96
    assert metrics.min_class_recall >= 0.94
    assert metrics.onnx_parity_max_abs_diff < 1e-4
    assert metrics.p50_latency_ms < 1.0
    assert metrics.p95_latency_ms < 2.0
    assert metrics.total_samples == 480


# --------------------------------------------------------------------------- #
# 5. SQLite inspection case lifecycle, idempotency and persistence
# --------------------------------------------------------------------------- #
def test_sqlite_case_lifecycle_idempotency_and_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "ntl_cases.sqlite"
    candidate = _candidate()
    case = build_inspection_case(candidate, feeder_id="ieee123", created_at_utc=START)
    assert case.case_id == deterministic_ntl_case_id(
        "ieee123", "meter-1", NtlRootCauseClass.SUSPECTED_NTL_THEFT
    )
    assert case.case_id == build_inspection_case(
        candidate, feeder_id="ieee123", created_at_utc=START
    ).case_id
    assert case.auto_disconnect is False

    store = OfflineEdgeStore(db_path)
    try:
        assert store.save_ntl_inspection_case(case) is True
        assert store.save_ntl_inspection_case(case) is False
        fetched = store.get_ntl_inspection_case(case.case_id)
        assert fetched is not None
        assert fetched.status is NtlInspectionStatus.OPEN_FOR_INVESTIGATION
        assert fetched.auto_disconnect is False
        assert len(store.list_ntl_inspection_cases()) == 1

        metrics_update = case.model_copy(update={"priority_score": 88.0})
        assert store.save_ntl_inspection_case(metrics_update) is False
        updated = store.get_ntl_inspection_case(case.case_id)
        assert updated is not None
        assert updated.priority_score == pytest.approx(88.0)
        assert updated.status is NtlInspectionStatus.OPEN_FOR_INVESTIGATION

        dispatched = store.dispatch_ntl_inspection_case(
            case.case_id, "dispatcher-1", "crew-7", "inspect meter seals"
        )
        assert dispatched.status is NtlInspectionStatus.DISPATCHED_TO_FIELD
        assert dispatched.dispatcher_id == "dispatcher-1"
        assert dispatched.crew_id == "crew-7"
        assert dispatched.dispatched_at_utc is not None
        assert dispatched.auto_disconnect is False
        assert "dispatcher-1" in dispatched.notes
        with pytest.raises(ValueError, match="cannot be dispatched"):
            store.dispatch_ntl_inspection_case(
                case.case_id, "dispatcher-2", "crew-8"
            )

        # Repeated pipeline persistence updates metrics but preserves dispatched state.
        store.save_ntl_inspection_case(case.model_copy(update={"priority_score": 91.0}))
        still_dispatched = store.get_ntl_inspection_case(case.case_id)
        assert still_dispatched is not None
        assert still_dispatched.status is NtlInspectionStatus.DISPATCHED_TO_FIELD
        assert still_dispatched.priority_score == pytest.approx(91.0)

        with pytest.raises(ValueError):
            store.close_ntl_inspection_case(
                case.case_id, "inspector-1", NtlInspectionStatus.OPEN_FOR_INVESTIGATION
            )
        closed = store.close_ntl_inspection_case(
            case.case_id, "inspector-1", "CONFIRMED_THEFT", "verified bypass"
        )
        assert closed.status is NtlInspectionStatus.CONFIRMED_THEFT
        assert closed.outcome is NtlInspectionStatus.CONFIRMED_THEFT
        assert closed.closed_at_utc is not None
        assert closed.auto_disconnect is False
        with pytest.raises(ValueError, match="cannot be closed"):
            store.close_ntl_inspection_case(
                case.case_id, "inspector-2", "CLEARED_NO_ISSUE"
            )
        with pytest.raises(ValueError, match="cannot be dispatched"):
            store.dispatch_ntl_inspection_case(case.case_id, "d", "c")
        with pytest.raises(KeyError):
            store.dispatch_ntl_inspection_case("missing-case", "d", "c")
        with pytest.raises(KeyError):
            store.close_ntl_inspection_case(
                "missing-case", "inspector", "CONFIRMED_THEFT"
            )
        assert store.get_ntl_inspection_case("missing-case") is None
    finally:
        store.close()

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_ntl_inspection_case(case.case_id)
        assert persisted is not None
        assert persisted.status is NtlInspectionStatus.CONFIRMED_THEFT
        assert persisted.outcome is NtlInspectionStatus.CONFIRMED_THEFT
        assert persisted.inspector_id == "inspector-1"
        assert "verified bypass" in persisted.notes
        assert persisted.auto_disconnect is False
        # Open -> direct closure outcomes for the remaining terminal states.
        outcomes = (
            ("meter-2", NtlRootCauseClass.METER_DRIFT, "CONFIRMED_METER_FAULT"),
            (
                "meter-3",
                NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY,
                "CONFIRMED_BILLING_ERROR",
            ),
            ("meter-4", NtlRootCauseClass.SUSPECTED_NTL_THEFT, "CLEARED_NO_ISSUE"),
        )
        for meter_id, root_cause, outcome in outcomes:
            extra_case = build_inspection_case(
                _candidate(meter_id=meter_id, root_cause=root_cause),
                feeder_id="ieee123",
                created_at_utc=START,
            )
            assert reopened.save_ntl_inspection_case(extra_case) is True
            closed_extra = reopened.close_ntl_inspection_case(
                extra_case.case_id, "inspector-x", outcome, "field verified"
            )
            assert closed_extra.status.value == outcome
            assert closed_extra.auto_disconnect is False
        all_cases = reopened.list_ntl_inspection_cases()
        assert len(all_cases) == 4
        assert len(
            reopened.list_ntl_inspection_cases(status="CLOSED")
        ) == 4
    finally:
        reopened.close()

    raw = sqlite3.connect(db_path)
    try:
        rows = raw.execute(
            "SELECT auto_disconnect FROM ntl_inspection_cases"
        ).fetchall()
        assert rows and all(int(row[0]) == 0 for row in rows)
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "UPDATE ntl_inspection_cases SET auto_disconnect = 1"
            )
    finally:
        raw.close()


def test_ntl_audit_event_new_fields_default_for_backward_compatibility() -> None:
    payload = {
        "window_start_utc": START,
        "window_end_utc": START + timedelta(hours=24),
        "feeder_id": "ieee123",
        "energy_supplied_kwh": 1000.0,
        "energy_metered_kwh": 950.0,
        "technical_loss_kwh": 20.0,
        "unexplained_residual_kwh": 30.0,
        "unexplained_loss_pct": 3.0,
        "suspicious_accounts": [],
    }
    event = NtlAuditEvent.model_validate(payload)
    assert event.accounting is None
    assert event.dt_zones == []
    assert event.investigation_candidates == []
    assert event.auto_disconnect is False
    assert (
        NtlAuditEvent.model_validate_json(event.model_dump_json()) == event
    )
    with pytest.raises(ValidationError):
        NtlAuditEvent.model_validate({**payload, "auto_disconnect": True})
