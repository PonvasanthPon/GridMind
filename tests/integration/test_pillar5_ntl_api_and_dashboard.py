"""Pillar 5 integration tests: Module 5 energy-accounting REST API, inspection
case lifecycle, DashboardClient parity and headless Streamlit M5 AppTest.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    EcrioAdapterService,
    OfflineEdgeStore,
    OnnxPluginHost,
    create_app,
)
from gridmind.modules.energy_loss import (
    NtlCoordinator,
    build_inspection_case,
    load_energy_loss_config,
)
from gridmind.schemas import (
    NTL_ROOT_CAUSE_FEATURE_NAMES,
    NtlInspectionStatus,
    NtlInvestigationCandidate,
    NtlRecommendedTeam,
    NtlRootCauseClass,
)
from gridmind.simulation import OpenDSSEngine
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"
LOSS_CONFIG = load_energy_loss_config(ROOT / "configs" / "energy_loss.yaml")
START = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _all_ui_text(app: AppTest) -> str:
    parts: list[str] = []
    for attribute in (
        "title",
        "header",
        "subheader",
        "markdown",
        "caption",
        "warning",
        "error",
        "info",
        "success",
        "text",
    ):
        for element in getattr(app, attribute, []):
            value = getattr(element, "value", element)
            parts.append(str(value))
    for metric in app.metric:
        parts.append(f"{metric.label}: {metric.value}")
    return "\n".join(parts)


def _stored_candidate(
    meter_id: str,
    root_cause: NtlRootCauseClass,
    *,
    priority: float,
) -> NtlInvestigationCandidate:
    team = {
        NtlRootCauseClass.METER_DRIFT: NtlRecommendedTeam.METERING_LAB,
        NtlRootCauseClass.COMMERCIAL_BILLING_DISCREPANCY: (
            NtlRecommendedTeam.BILLING_AUDIT
        ),
        NtlRootCauseClass.SUSPECTED_NTL_THEFT: NtlRecommendedTeam.REVENUE_PROTECTION,
        NtlRootCauseClass.NORMAL: NtlRecommendedTeam.NO_ACTION,
    }[root_cause]
    probabilities = {
        class_name: (0.85 if class_name == root_cause.value else 0.05)
        for class_name in (
            "NORMAL",
            "METER_DRIFT",
            "COMMERCIAL_BILLING_DISCREPANCY",
            "SUSPECTED_NTL_THEFT",
        )
    }
    return NtlInvestigationCandidate(
        meter_id=meter_id,
        bus_id=f"bus-{meter_id}",
        dt_zone_id=f"lateral-{meter_id}",
        root_cause_class=root_cause,
        recommended_team=team,
        recommended_action=f"{team.value} field verification — audit only",
        priority_score=priority,
        class_probabilities=probabilities,
        attributed_kwh=150.0,
        estimated_revenue_at_risk_usd=(
            21.0 if root_cause is NtlRootCauseClass.SUSPECTED_NTL_THEFT else 0.0
        ),
        evidence={name: 0.1 for name in NTL_ROOT_CAUSE_FEATURE_NAMES},
    )


def test_ntl_accounting_route_atc_formula_and_query_validation(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "pillar5_accounting.sqlite")
    with TestClient(app) as client:
        initial = client.get("/api/v1/ntl/accounting")
        assert initial.status_code == 200
        initial_body = initial.json()
        assert initial_body["auto_disconnect"] is False
        assert initial_body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert initial_body["proprietary_sdk_used"] is False
        assert initial_body["dt_zones"] == []
        assert initial_body["waterfall"]["atc_loss_pct"] == 0.0

        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_c"})
        assert run.status_code == 200
        assert run.json()["steps_executed"] == 96

        response = client.get("/api/v1/ntl/accounting")
        assert response.status_code == 200
        body = response.json()
        assert body["feeder_id"] == "ieee123"
        assert body["step"] == 95
        assert body["auto_disconnect"] is False
        assert body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert body["proprietary_sdk_used"] is False
        waterfall = body["waterfall"]
        assert waterfall["auto_disconnect"] is False
        assert waterfall["energy_supplied_kwh"] > 50000.0
        assert waterfall["energy_metered_kwh"] > 49000.0
        assert waterfall["technical_loss_kwh"] > 600.0
        assert waterfall["residual_unaccounted_kwh"] > 2000.0
        assert waterfall["commercial_billing_gap_kwh"] == pytest.approx(0.0)
        assert waterfall["attributed_suspected_ntl_kwh"] > 2000.0
        assert waterfall["attributed_meter_drift_kwh"] > 0.0
        assert waterfall["collection_efficiency_pct"] == pytest.approx(96.5)
        assert waterfall["tariff_usd_per_kwh"] == pytest.approx(0.14)
        assert waterfall["billing_efficiency_pct"] == pytest.approx(
            100.0
            * waterfall["energy_billed_kwh"]
            / waterfall["energy_supplied_kwh"],
            rel=1e-6,
        )
        assert waterfall["td_loss_pct"] == pytest.approx(
            100.0
            * (
                1.0
                - waterfall["energy_metered_kwh"]
                / waterfall["energy_supplied_kwh"]
            ),
            rel=1e-6,
        )
        assert waterfall["atc_loss_pct"] == pytest.approx(
            100.0
            * (
                1.0
                - (waterfall["billing_efficiency_pct"] / 100.0)
                * (waterfall["collection_efficiency_pct"] / 100.0)
            ),
            rel=1e-6,
        )
        assert waterfall["atc_loss_pct"] > waterfall["suspected_ntl_pct"]
        assert waterfall["estimated_revenue_at_risk_usd"] == pytest.approx(
            waterfall["attributed_suspected_ntl_kwh"] * 0.14, rel=1e-6
        )

        zones = body["dt_zones"]
        assert len(zones) > 10
        assert all(zone["auto_disconnect"] is False for zone in zones)
        assert sum(
            zone["energy_supplied_kwh"] for zone in zones
        ) == pytest.approx(waterfall["energy_supplied_kwh"], rel=1e-6)
        assert sum(
            zone["energy_metered_kwh"] for zone in zones
        ) == pytest.approx(waterfall["energy_metered_kwh"], rel=1e-6)
        assert sum(
            zone["technical_loss_kwh"] for zone in zones
        ) == pytest.approx(waterfall["technical_loss_kwh"], rel=1e-6)
        assert sum(
            zone["residual_unaccounted_kwh"] for zone in zones
        ) == pytest.approx(waterfall["residual_unaccounted_kwh"], rel=1e-6)
        top_zones = sorted(
            zones, key=lambda zone: zone["residual_unaccounted_kwh"], reverse=True
        )[:3]
        localized_meters = {
            meter_id for zone in top_zones for meter_id in zone["meter_ids"]
        }
        assert {"s47", "s48", "s49b"} <= localized_meters
        assert any(zone["zone_id"] == "lateral-48" for zone in top_zones)

        custom = client.get(
            "/api/v1/ntl/accounting",
            params={
                "collection_efficiency_pct": 100.0,
                "tariff_usd_per_kwh": 0.25,
            },
        )
        assert custom.status_code == 200
        custom_body = custom.json()
        assert custom_body["collection_efficiency_pct"] == pytest.approx(100.0)
        assert custom_body["waterfall"]["collection_efficiency_pct"] == pytest.approx(
            100.0
        )
        assert custom_body["waterfall"]["atc_loss_pct"] == pytest.approx(
            100.0 - custom_body["waterfall"]["billing_efficiency_pct"],
            rel=1e-6,
        )
        assert custom_body["waterfall"]["atc_loss_pct"] < waterfall["atc_loss_pct"]
        assert custom_body["waterfall"][
            "estimated_revenue_at_risk_usd"
        ] == pytest.approx(waterfall["attributed_suspected_ntl_kwh"] * 0.25, rel=1e-6)
        assert all(
            zone["estimated_revenue_at_risk_usd"]
            == pytest.approx(zone["attributed_suspected_ntl_kwh"] * 0.25)
            for zone in custom_body["dt_zones"]
        )

        for params in (
            {"collection_efficiency_pct": 0.0},
            {"collection_efficiency_pct": 105.0},
            {"tariff_usd_per_kwh": 0.0},
            {"tariff_usd_per_kwh": 6.0},
        ):
            invalid = client.get("/api/v1/ntl/accounting", params=params)
            assert invalid.status_code == 422


def test_scenario_c_four_way_cases_filters_priorities_and_clean_control(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "pillar5_cases.sqlite")
    with TestClient(app) as client:
        initial = client.get("/api/v1/ntl/cases")
        assert initial.status_code == 200
        assert initial.json()["summary"]["total_cases"] == 0
        assert initial.json()["proprietary_sdk_used"] is False

        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_c"})
        assert run.status_code == 200

        response = client.get("/api/v1/ntl/cases")
        assert response.status_code == 200
        body = response.json()
        assert body["auto_disconnect"] is False
        assert body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert body["proprietary_sdk_used"] is False
        summary = body["summary"]
        assert summary["total_cases"] == 4
        assert summary["open_cases"] == 4
        assert summary["dispatched_cases"] == 0
        assert summary["closed_cases"] == 0
        assert summary["by_root_cause"]["SUSPECTED_NTL_THEFT"] == 3
        assert summary["by_root_cause"]["METER_DRIFT"] == 1
        assert summary["by_root_cause"]["COMMERCIAL_BILLING_DISCREPANCY"] == 0
        assert body["root_cause_counts"] == summary["by_root_cause"]

        cases = body["cases"]
        assert len(cases) == 4
        priorities = [case["priority_score"] for case in cases]
        assert priorities == sorted(priorities, reverse=True)
        by_meter = {case["meter_id"]: case for case in cases}
        assert set(by_meter) == {"s47", "s48", "s49b", "s50c"}
        for meter_id in ("s47", "s48", "s49b"):
            case = by_meter[meter_id]
            assert case["root_cause_class"] == "SUSPECTED_NTL_THEFT"
            assert case["recommended_team"] == "REVENUE_PROTECTION"
            assert case["attributed_kwh"] > 0.0
            assert case["estimated_revenue_at_risk_usd"] > 0.0
        drift_case = by_meter["s50c"]
        assert drift_case["root_cause_class"] == "METER_DRIFT"
        assert drift_case["recommended_team"] == "METERING_LAB"
        assert drift_case["estimated_revenue_at_risk_usd"] == pytest.approx(0.0)
        for case in cases:
            assert case["status"] == "OPEN_FOR_INVESTIGATION"
            assert case["plugin_id"] == "ntl_root_cause_classifier"
            assert case["auto_disconnect"] is False
            assert set(case["class_probabilities"]) == {
                "NORMAL",
                "METER_DRIFT",
                "COMMERCIAL_BILLING_DISCREPANCY",
                "SUSPECTED_NTL_THEFT",
            }
            assert sum(case["class_probabilities"].values()) == pytest.approx(1.0)

        theft_only = client.get(
            "/api/v1/ntl/cases", params={"root_cause": "SUSPECTED_NTL_THEFT"}
        )
        assert theft_only.status_code == 200
        assert {case["meter_id"] for case in theft_only.json()["cases"]} == {
            "s47",
            "s48",
            "s49b",
        }
        drift_only = client.get(
            "/api/v1/ntl/cases", params={"root_cause": "METER_DRIFT"}
        )
        assert drift_only.status_code == 200
        assert [case["meter_id"] for case in drift_only.json()["cases"]] == ["s50c"]
        commercial_only = client.get(
            "/api/v1/ntl/cases",
            params={"root_cause": "COMMERCIAL_BILLING_DISCREPANCY"},
        )
        assert commercial_only.status_code == 200
        assert commercial_only.json()["cases"] == []
        closed_only = client.get(
            "/api/v1/ntl/cases", params={"status": "CLOSED"}
        )
        assert closed_only.status_code == 200
        assert closed_only.json()["cases"] == []
        invalid_filter = client.get(
            "/api/v1/ntl/cases", params={"root_cause": "NOT_A_CLASS"}
        )
        assert invalid_filter.status_code == 422

    # Clean IEEE 123 scenario with no NTL injection yields zero flags/cases.
    scenario = load_scenario_config(
        ROOT / "configs" / "scenarios" / "scenario_c_solar_ntl.yaml"
    )
    clean_scenario = scenario.model_copy(
        update={"sensor_overrides": {"ntl_bypass_meters": {}}}
    )
    runner = ScenarioRunner(clean_scenario, project_root=ROOT)
    result = runner.run()
    engine = OpenDSSEngine.from_yaml(ROOT / "configs" / "feeder_ieee123.yaml")
    engine.load()
    base_kw = {
        name: float(kw)
        for name, (_bus, kw) in engine.get_load_kw_by_name().items()
    }
    coordinator = NtlCoordinator(
        LOSS_CONFIG,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
        topology_edges=engine.get_topology_edges(),
        source_bus=engine.source_bus,
    )
    clean_event = coordinator.audit(result.frames)
    assert clean_event.suspicious_accounts == []
    assert clean_event.investigation_candidates == []
    assert clean_event.accounting is not None
    assert clean_event.accounting.attributed_suspected_ntl_kwh == pytest.approx(0.0)
    assert clean_event.auto_disconnect is False


def test_ntl_case_dispatch_close_transcripts_errors_and_sqlite_reopen(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pillar5_lifecycle.sqlite"
    app = create_app(db_path=db_path)
    with TestClient(app) as client:
        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_c"})
        assert run.status_code == 200
        cases = client.get("/api/v1/ntl/cases").json()["cases"]
        theft_case = next(
            case for case in cases if case["meter_id"] == "s48"
        )
        drift_case = next(
            case for case in cases if case["meter_id"] == "s50c"
        )
        case_id = theft_case["case_id"]

        assert (
            client.post(
                "/api/v1/ntl/cases/not-a-real-case/dispatch",
                json={"dispatcher_id": "op-1", "crew_id": "crew-7"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/ntl/cases/not-a-real-case/close",
                json={"inspector_id": "field-1", "outcome": "CONFIRMED_THEFT"},
            ).status_code
            == 404
        )
        missing_crew = client.post(
            f"/api/v1/ntl/cases/{case_id}/dispatch",
            json={"dispatcher_id": "op-1", "crew_id": ""},
        )
        assert missing_crew.status_code == 422

        dispatched = client.post(
            f"/api/v1/ntl/cases/{case_id}/dispatch",
            json={
                "dispatcher_id": "op-dispatch",
                "crew_id": "crew-7",
                "notes": "inspect meter seals and bypass path",
            },
        )
        assert dispatched.status_code == 200
        dispatched_body = dispatched.json()
        assert dispatched_body["status"] == "DISPATCHED_TO_FIELD"
        assert dispatched_body["case"]["status"] == "DISPATCHED_TO_FIELD"
        assert dispatched_body["case"]["auto_disconnect"] is False
        assert dispatched_body["auto_disconnect"] is False
        assert dispatched_body["proprietary_sdk_used"] is False
        transcript = dispatched_body["transcript"]
        assert transcript["channel_type"] == "MCPTT_PTT"
        assert transcript["sender_role"] == "CONTROL_ROOM"
        assert transcript["recipient_roles"] == ["FIELD_CREW"]
        assert transcript["auto_disconnect"] is False
        assert transcription_contains(transcript["message_text"], "AUDIT ONLY")
        assert "NO REMOTE DISCONNECTION" in transcript["message_text"]
        for expected in ("s48", "SUSPECTED_NTL_THEFT", "REVENUE_PROTECTION"):
            assert expected in transcript["message_text"]

        double_dispatch = client.post(
            f"/api/v1/ntl/cases/{case_id}/dispatch",
            json={"dispatcher_id": "op-2", "crew_id": "crew-8"},
        )
        assert double_dispatch.status_code == 400
        assert "cannot be dispatched" in double_dispatch.json()["detail"]

        bad_outcome = client.post(
            f"/api/v1/ntl/cases/{case_id}/close",
            json={"inspector_id": "inspector-1", "outcome": "NOT_AN_OUTCOME"},
        )
        assert bad_outcome.status_code == 422

        closed = client.post(
            f"/api/v1/ntl/cases/{case_id}/close",
            json={
                "inspector_id": "inspector-1",
                "outcome": "CONFIRMED_THEFT",
                "notes": "verified bypass jumper on terminal block",
            },
        )
        assert closed.status_code == 200
        closed_body = closed.json()
        assert closed_body["status"] == "CONFIRMED_THEFT"
        assert closed_body["case"]["status"] == "CONFIRMED_THEFT"
        assert closed_body["case"]["outcome"] == "CONFIRMED_THEFT"
        assert closed_body["case"]["inspector_id"] == "inspector-1"
        assert closed_body["case"]["auto_disconnect"] is False
        close_transcript = closed_body["transcript"]
        assert close_transcript["channel_type"] == "MCPTT_PTT"
        assert close_transcript["sender_role"] == "FIELD_CREW"
        assert close_transcript["recipient_roles"] == ["CONTROL_ROOM"]
        assert close_transcript["auto_disconnect"] is False
        assert "CONFIRMED_THEFT" in close_transcript["message_text"]
        assert "verified bypass jumper" in close_transcript["message_text"]

        double_close = client.post(
            f"/api/v1/ntl/cases/{case_id}/close",
            json={"inspector_id": "inspector-2", "outcome": "CLEARED_NO_ISSUE"},
        )
        assert double_close.status_code == 400
        assert "cannot be closed" in double_close.json()["detail"]
        closed_dispatch = client.post(
            f"/api/v1/ntl/cases/{case_id}/dispatch",
            json={"dispatcher_id": "op-3", "crew_id": "crew-9"},
        )
        assert closed_dispatch.status_code == 400

        transcripts = client.get(
            "/api/v1/escalations", params={"alert_id": case_id}
        )
        assert transcripts.status_code == 200
        transcript_list = transcripts.json()
        assert len(transcript_list) == 2
        assert {item["sender_role"] for item in transcript_list} == {
            "CONTROL_ROOM",
            "FIELD_CREW",
        }
        assert all(
            item["channel_type"] == "MCPTT_PTT"
            and item["auto_disconnect"] is False
            for item in transcript_list
        )

        # Open case may close directly into another terminal outcome.
        drift_closed = client.post(
            f"/api/v1/ntl/cases/{drift_case['case_id']}/close",
            json={
                "inspector_id": "inspector-2",
                "outcome": "CONFIRMED_METER_FAULT",
                "notes": "calibration offset confirmed",
            },
        )
        assert drift_closed.status_code == 200
        assert drift_closed.json()["status"] == "CONFIRMED_METER_FAULT"

        closed_cases = client.get("/api/v1/ntl/cases", params={"status": "CLOSED"})
        assert closed_cases.status_code == 200
        closed_body_list = closed_cases.json()
        assert len(closed_body_list["cases"]) == 2
        assert closed_body_list["summary"]["closed_cases"] == 2
        assert closed_body_list["summary"]["open_cases"] == 2

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_ntl_inspection_case(case_id)
        assert persisted is not None
        assert persisted.status is NtlInspectionStatus.CONFIRMED_THEFT
        assert persisted.outcome is NtlInspectionStatus.CONFIRMED_THEFT
        assert persisted.auto_disconnect is False
        assert "verified bypass jumper" in persisted.notes
        assert len(reopened.list_escalation_payloads(alert_id=case_id)) == 2
        persisted_drift = reopened.get_ntl_inspection_case(drift_case["case_id"])
        assert persisted_drift is not None
        assert persisted_drift.status is NtlInspectionStatus.CONFIRMED_METER_FAULT
    finally:
        reopened.close()


def transcription_contains(message: str, phrase: str) -> bool:
    return phrase in message


def test_dashboard_client_http_and_embedded_ntl_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "pillar5_http.sqlite")
    adapter = EcrioAdapterService.from_config(
        db_path=tmp_path / "pillar5_embedded.sqlite"
    )
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http(
            "http://testserver", client=test_client
        )
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            http_client.run_scenario("scenario_c")
            embedded_client.run_scenario("scenario_c")

            http_accounting = http_client.get_ntl_accounting()
            embedded_accounting = embedded_client.get_ntl_accounting()
            assert http_accounting.feeder_id == embedded_accounting.feeder_id == "ieee123"
            assert http_accounting.step == embedded_accounting.step == 95
            assert http_accounting.waterfall == embedded_accounting.waterfall
            assert http_accounting.dt_zones == embedded_accounting.dt_zones
            assert http_accounting.auto_disconnect is False
            assert embedded_accounting.auto_disconnect is False

            http_custom = http_client.get_ntl_accounting(
                collection_efficiency_pct=100.0, tariff_usd_per_kwh=0.25
            )
            embedded_custom = embedded_client.get_ntl_accounting(
                collection_efficiency_pct=100.0, tariff_usd_per_kwh=0.25
            )
            assert http_custom.waterfall == embedded_custom.waterfall
            assert http_custom.dt_zones == embedded_custom.dt_zones

            http_cases = http_client.list_ntl_cases()
            embedded_cases = embedded_client.list_ntl_cases()
            assert http_cases.summary.total_cases == embedded_cases.summary.total_cases == 4
            assert http_cases.summary.by_root_cause == embedded_cases.summary.by_root_cause
            assert [
                (case.case_id, case.meter_id, case.root_cause_class.value)
                for case in http_cases.cases
            ] == [
                (case.case_id, case.meter_id, case.root_cause_class.value)
                for case in embedded_cases.cases
            ]
            http_theft = next(
                case
                for case in http_cases.cases
                if case.root_cause_class.value == "SUSPECTED_NTL_THEFT"
            )
            embedded_theft = next(
                case
                for case in embedded_cases.cases
                if case.root_cause_class.value == "SUSPECTED_NTL_THEFT"
            )
            assert http_theft.case_id == embedded_theft.case_id

            http_dispatch = http_client.dispatch_ntl_case(
                http_theft.case_id, "op-http", "crew-http", "HTTP dispatch"
            )
            embedded_dispatch = embedded_client.dispatch_ntl_case(
                embedded_theft.case_id,
                "op-embed",
                "crew-embed",
                "embedded dispatch",
            )
            assert (
                http_dispatch.status
                is embedded_dispatch.status
                is NtlInspectionStatus.DISPATCHED_TO_FIELD
            )
            assert http_dispatch.transcript.sender_role == (
                embedded_dispatch.transcript.sender_role
            ) == "CONTROL_ROOM"
            assert http_dispatch.transcript.recipient_roles == (
                embedded_dispatch.transcript.recipient_roles
            ) == ("FIELD_CREW",)
            assert http_dispatch.transcript.channel_type == (
                embedded_dispatch.transcript.channel_type
            ) == "MCPTT_PTT"
            assert "AUDIT ONLY" in http_dispatch.transcript.message_text
            assert "AUDIT ONLY" in embedded_dispatch.transcript.message_text

            http_close = http_client.close_ntl_case(
                http_theft.case_id,
                "insp-http",
                "CONFIRMED_THEFT",
                "HTTP closure",
            )
            embedded_close = embedded_client.close_ntl_case(
                embedded_theft.case_id,
                "insp-embed",
                "CONFIRMED_THEFT",
                "embedded closure",
            )
            assert (
                http_close.status
                is embedded_close.status
                is NtlInspectionStatus.CONFIRMED_THEFT
            )
            assert http_close.transcript.sender_role == (
                embedded_close.transcript.sender_role
            ) == "FIELD_CREW"
            assert http_close.transcript.channel_type == (
                embedded_close.transcript.channel_type
            ) == "MCPTT_PTT"
            assert "CONFIRMED_THEFT" in http_close.transcript.message_text
            assert "CONFIRMED_THEFT" in embedded_close.transcript.message_text
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()


def test_streamlit_m5_tab_renders_and_dispatches_case(
    tmp_path: Path, monkeypatch: Any
) -> None:
    db_path = tmp_path / "pillar5_dashboard.sqlite"
    store = OfflineEdgeStore(db_path)
    try:
        theft_case = build_inspection_case(
            _stored_candidate(
                "meter-theft", NtlRootCauseClass.SUSPECTED_NTL_THEFT, priority=88.0
            ),
            feeder_id="ieee123",
            created_at_utc=START,
        )
        drift_case = build_inspection_case(
            _stored_candidate("meter-drift", NtlRootCauseClass.METER_DRIFT, priority=55.0),
            feeder_id="ieee123",
            created_at_utc=START,
        )
        assert store.save_ntl_inspection_case(theft_case) is True
        assert store.save_ntl_inspection_case(drift_case) is True
    finally:
        store.close()

    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(db_path))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app_test.run(timeout=60)
    assert not app_test.exception

    text = _all_ui_text(app_test)
    for expected in (
        "Energy Accounting & NTL",
        "Energy Supplied vs Metered (kWh)",
        "Technical Loss (%)",
        "AT&C Loss (%) vs Suspected NTL (%)",
        "Estimated Revenue-at-Risk ($)",
        "Open Investigation Cases",
        "AUTO-DISCONNECT: DISABLED (AUDIT ONLY)",
        "Prioritized Investigation Queue & Field-Crew Dispatch Panel",
    ):
        assert expected in text
    button_labels = {str(button.label) for button in app_test.button}
    assert "Dispatch Field Crew" in button_labels
    assert "Close Inspection Case" in button_labels
    assert len(app_test.get("plotly_chart")) >= 3
    table_text = "\n".join(
        str(frame.value.to_dict(orient="records"))
        if hasattr(frame.value, "to_dict")
        else str(frame.value)
        for frame in app_test.dataframe
    )
    assert "meter-theft" in table_text
    assert "meter-drift" in table_text

    assert app_test.selectbox(key="ntl_case_select").value == theft_case.case_id
    app_test.button(key="ntl_dispatch_button").click().run(timeout=120)
    assert not app_test.exception
    dispatched_text = _all_ui_text(app_test)
    assert "DISPATCHED_TO_FIELD" in dispatched_text
    assert "MCPTT_PTT" in dispatched_text
    assert "AUDIT ONLY" in dispatched_text

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_ntl_inspection_case(theft_case.case_id)
        assert persisted is not None
        assert persisted.status is NtlInspectionStatus.DISPATCHED_TO_FIELD
        assert persisted.auto_disconnect is False
        assert len(reopened.list_escalation_payloads(alert_id=theft_case.case_id)) == 1
    finally:
        reopened.close()
