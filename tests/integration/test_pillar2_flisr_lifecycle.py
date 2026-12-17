"""Pillar 2 integration verification - FLISR incident lifecycle REST/API,
dual-mode DashboardClient parity, headless AppTest and zero-false-positive gates.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    EcrioAdapterService,
    OfflineEdgeStore,
    ScenarioRunRequest,
    create_app,
)
from gridmind.schemas import FlisrIncidentStatus

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"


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


def test_scenario_b_incident_lifecycle_via_rest_and_sqlite_reopen(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pillar2_incidents.sqlite"
    app = create_app(db_path=db_path)
    with TestClient(app) as client:
        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_b"})
        assert run.status_code == 200
        assert run.json()["steps_executed"] == 24
        assert run.json()["alerts_generated"] == 8

        incidents_response = client.get("/api/v1/flisr/incidents")
        assert incidents_response.status_code == 200
        incidents = incidents_response.json()
        assert len(incidents) == 2
        assert [item["detected_step"] for item in incidents] == [8, 16]
        for item in incidents:
            assert item["status"] == "AWAITING_APPROVAL"
            assert item["switching_authorized"] is False
            assert item["plan"]["requires_operator_approval"] is True
            assert item["plan"]["candidate_fault_locations"]
            assert item["plan"]["customer_impact"] is not None
            assert item["plan"]["candidate_plans_evaluated"]
            assert item["plan"]["protection_safety"]["all_checks_passed"] is True

        zone02 = next(
            item for item in incidents if item["plan"]["suspected_section"] == "zone-02"
        )
        zone04 = next(
            item for item in incidents if item["plan"]["suspected_section"] == "zone-04"
        )
        assert zone02["plan"]["restored_kw"] == pytest.approx(1425.0)
        assert zone04["plan"]["restored_kw"] == pytest.approx(320.0)
        assert zone02["plan"]["candidate_fault_locations"][0]["line_name"] == "Line.l58"
        evals_zone02 = {
            item["tie_switch_name"]: item
            for item in zone02["plan"]["candidate_plans_evaluated"]
        }
        assert evals_zone02["Line.gridmind_tie_135_160"]["selected"] is True
        rejected = evals_zone02["Line.gridmind_tie_97_151"]
        assert rejected["selected"] is False
        assert rejected["radiality_passed"] is True
        assert rejected["powerflow_passed"] is False
        assert rejected["min_voltage_pu"] < 0.90
        assert "OpenDSS voltage violation" in rejected["rejection_reason"]

        # The fused FLISR alert carries top-segment, customer and protection evidence.
        alerts = client.get("/api/v1/alerts", params={"limit": 500}).json()
        flisr_alert = next(
            alert
            for alert in alerts
            if alert["source_module"] == "fault_flisr"
            and "zone-02" in alert["summary"]
        )
        metrics = flisr_alert["mobile_card"]["key_metrics"]
        assert metrics["probable_fault_segment"] == "Line.l58"
        assert metrics["restored_customers"] == "142"
        assert metrics["protection_checks_passed"] == "4/4"
        assert "Patrol top probable segment" in " ".join(
            flisr_alert["mobile_card"]["inspection_checklist"]
        )
        assert any(
            "Protection pre-check 4/4 PASSED" in step["short_instruction"]
            for step in flisr_alert["glass_steps"]["steps"]
        )

        detail = client.get(f"/api/v1/flisr/incidents/{zone02['incident_id']}")
        assert detail.status_code == 200
        assert detail.json()["incident_id"] == zone02["incident_id"]
        missing = client.get("/api/v1/flisr/incidents/not-a-real-incident")
        assert missing.status_code == 404
        missing_approve = client.post(
            "/api/v1/flisr/incidents/not-a-real-incident/approve",
            json={"operator_id": "op-1", "notes": "missing"},
        )
        assert missing_approve.status_code == 404

        approved = client.post(
            f"/api/v1/flisr/incidents/{zone02['incident_id']}/approve",
            json={"operator_id": "op-rajesh", "notes": "switching simulation approved"},
        )
        assert approved.status_code == 200
        approved_body = approved.json()
        assert approved_body["status"] == "APPROVED_SWITCHING_SIMULATED"
        assert approved_body["switching_authorized"] is True
        assert approved_body["operator_id"] == "op-rajesh"
        assert approved_body["approved_at_utc"] is not None
        assert "switching simulation approved" in approved_body["operator_notes"]
        double_approve = client.post(
            f"/api/v1/flisr/incidents/{zone02['incident_id']}/approve",
            json={"operator_id": "op-rajesh", "notes": "duplicate"},
        )
        assert double_approve.status_code == 400
        assert "cannot be approved" in double_approve.json()["detail"]

        approve_transcripts = client.get(
            "/api/v1/escalations", params={"alert_id": zone02["incident_id"]}
        ).json()
        assert len(approve_transcripts) == 1
        approve_transcript = approve_transcripts[0]
        assert approve_transcript["sender_role"] == "CONTROL_ROOM"
        assert approve_transcript["recipient_roles"] == ["FIELD_CREW"]
        assert approve_transcript["channel_type"] == "MCPTT_PTT"
        assert approve_transcript["requires_operator_approval"] is True
        assert approve_transcript["auto_disconnect"] is False
        assert "APPROVED simulated FLISR switching" in approve_transcript["message_text"]

        rejected_response = client.post(
            f"/api/v1/flisr/incidents/{zone04['incident_id']}/reject",
            json={"operator_id": "op-supervisor", "notes": "manual hold for patrol"},
        )
        assert rejected_response.status_code == 200
        rejected_body = rejected_response.json()
        assert rejected_body["status"] == "REJECTED_MANUAL_HOLD"
        assert rejected_body["switching_authorized"] is False
        reject_transcript = client.get(
            "/api/v1/escalations", params={"alert_id": zone04["incident_id"]}
        ).json()[0]
        assert reject_transcript["sender_role"] == "CONTROL_ROOM"
        assert reject_transcript["recipient_roles"] == ["FIELD_CREW"]
        assert reject_transcript["requires_operator_approval"] is True
        assert "REJECTED_MANUAL_HOLD" in reject_transcript["message_text"]
        double_reject = client.post(
            f"/api/v1/flisr/incidents/{zone04['incident_id']}/reject",
            json={"operator_id": "op-supervisor", "notes": "duplicate"},
        )
        assert double_reject.status_code == 400

        unresolved_reject = client.post(
            f"/api/v1/flisr/incidents/{zone04['incident_id']}/resolve",
            json={"operator_id": "crew-7", "notes": "manual restoration complete"},
        )
        assert unresolved_reject.status_code == 200
        assert unresolved_reject.json()["status"] == "RESOLVED"

        resolved = client.post(
            f"/api/v1/flisr/incidents/{zone02['incident_id']}/resolve",
            json={"operator_id": "crew-12", "notes": "field restoration complete"},
        )
        assert resolved.status_code == 200
        resolved_body = resolved.json()
        assert resolved_body["status"] == "RESOLVED"
        assert resolved_body["resolved_at_utc"] is not None
        assert "field restoration complete" in resolved_body["operator_notes"]
        resolve_transcript = next(
            item
            for item in client.get(
                "/api/v1/escalations", params={"alert_id": zone02["incident_id"]}
            ).json()
            if item["sender_role"] == "FIELD_CREW"
        )
        assert resolve_transcript["recipient_roles"] == ["CONTROL_ROOM"]
        assert resolve_transcript["requires_operator_approval"] is False
        assert "field restoration complete" in resolve_transcript["message_text"]

        opened = client.post(
            "/api/v1/flisr/incidents/not-a-real-incident/resolve",
            json={"operator_id": "crew-1", "notes": "n/a"},
        )
        assert opened.status_code == 404

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_flisr_incident(zone02["incident_id"])
        assert persisted is not None
        assert persisted.status is FlisrIncidentStatus.RESOLVED
        assert persisted.switching_authorized is True
        assert persisted.approved_at_utc is not None
        assert persisted.resolved_at_utc is not None
        assert "APPROVED by op-rajesh" in persisted.operator_notes
        assert "RESOLVED by crew-12" in persisted.operator_notes
        assert len(reopened.list_flisr_incidents()) == 2
        resolved_only = reopened.list_flisr_incidents(
            status=FlisrIncidentStatus.RESOLVED
        )
        assert {item.incident_id for item in resolved_only} == {
            zone02["incident_id"],
            zone04["incident_id"],
        }
    finally:
        reopened.close()


def test_dashboard_client_dual_mode_incident_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "http_pillar2.sqlite")
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "embedded_pillar2.sqlite")
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http("http://testserver", client=test_client)
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            http_client.run_scenario("scenario_b")
            embedded_client.run_scenario("scenario_b")
            http_incidents = http_client.list_flisr_incidents()
            embedded_incidents = embedded_client.list_flisr_incidents()
            assert len(http_incidents) == len(embedded_incidents) == 2
            for http_inc, embedded_inc in zip(
                http_incidents, embedded_incidents, strict=True
            ):
                assert http_inc.incident_id == embedded_inc.incident_id
                assert http_inc.detected_step == embedded_inc.detected_step
                assert http_inc.status is embedded_inc.status
                assert http_inc.switching_authorized is embedded_inc.switching_authorized
                assert http_inc.plan.fault_type is embedded_inc.plan.fault_type
                assert http_inc.plan.suspected_section == embedded_inc.plan.suspected_section
                assert http_inc.plan.restored_kw == pytest.approx(
                    embedded_inc.plan.restored_kw
                )
                assert [
                    loc.line_name for loc in http_inc.plan.candidate_fault_locations
                ] == [loc.line_name for loc in embedded_inc.plan.candidate_fault_locations]
                assert http_inc.plan.protection_safety == embedded_inc.plan.protection_safety

            http_zone02 = next(
                item
                for item in http_incidents
                if item.plan.suspected_section == "zone-02"
            )
            http_zone04 = next(
                item
                for item in http_incidents
                if item.plan.suspected_section == "zone-04"
            )
            embedded_zone02 = next(
                item
                for item in embedded_incidents
                if item.plan.suspected_section == "zone-02"
            )
            embedded_zone04 = next(
                item
                for item in embedded_incidents
                if item.plan.suspected_section == "zone-04"
            )
            http_approved = http_client.approve_flisr_incident(
                http_zone02.incident_id, "op-http", "approved over HTTP"
            )
            embedded_approved = embedded_client.approve_flisr_incident(
                embedded_zone02.incident_id, "op-embed", "approved embedded"
            )
            assert (
                http_approved.status
                is embedded_approved.status
                is FlisrIncidentStatus.APPROVED_SWITCHING_SIMULATED
            )
            assert http_approved.switching_authorized is True
            assert embedded_approved.switching_authorized is True
            assert "approved over HTTP" in http_approved.operator_notes
            assert "approved embedded" in embedded_approved.operator_notes

            http_rejected = http_client.reject_flisr_incident(
                http_zone04.incident_id, "op-http", "manual hold HTTP"
            )
            embedded_rejected = embedded_client.reject_flisr_incident(
                embedded_zone04.incident_id, "op-embed", "manual hold embedded"
            )
            assert (
                http_rejected.status
                is embedded_rejected.status
                is FlisrIncidentStatus.REJECTED_MANUAL_HOLD
            )
            assert http_rejected.switching_authorized is False
            assert embedded_rejected.switching_authorized is False

            http_resolved = http_client.resolve_flisr_incident(
                http_zone02.incident_id, "crew-http", "restored HTTP"
            )
            embedded_resolved = embedded_client.resolve_flisr_incident(
                embedded_zone02.incident_id, "crew-embed", "restored embedded"
            )
            assert (
                http_resolved.status
                is embedded_resolved.status
                is FlisrIncidentStatus.RESOLVED
            )
            assert http_resolved.resolved_at_utc is not None
            assert embedded_resolved.resolved_at_utc is not None
            assert "restored HTTP" in http_resolved.operator_notes
            assert "restored embedded" in embedded_resolved.operator_notes
            assert {
                inc.incident_id
                for inc in http_client.list_flisr_incidents(
                    status=FlisrIncidentStatus.RESOLVED
                )
            } == {
                inc.incident_id
                for inc in embedded_client.list_flisr_incidents(
                    status=FlisrIncidentStatus.RESOLVED
                )
            }
            for client, incident_id in (
                (http_client, http_zone02.incident_id),
                (embedded_client, embedded_zone02.incident_id),
            ):
                transcripts = client.list_escalations(alert_id=incident_id, limit=50)
                roles = {(item.sender_role, item.recipient_roles) for item in transcripts}
                assert ("CONTROL_ROOM", ("FIELD_CREW",)) in roles
                assert ("FIELD_CREW", ("CONTROL_ROOM",)) in roles
                assert all(item.auto_disconnect is False for item in transcripts)
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()


def test_streamlit_m2_tab_renders_and_approves_incident(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "pillar2_dashboard.sqlite"))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app_test.run(timeout=60)
    assert not app_test.exception
    app_test.selectbox(key="scenario_select").select("scenario_b").run(timeout=60)
    assert not app_test.exception
    app_test.button(key="run_scenario").click().run(timeout=120)
    assert not app_test.exception
    app_test.slider(key="sim_step").set_value(8).run(timeout=60)
    assert not app_test.exception
    text = _all_ui_text(app_test)
    for expected in (
        "Probable Faulted Line Segments (Top 3)",
        "Customer & Critical-Load Impact",
        "Candidate Tie-Switch Comparison Table",
        "Protection-System Safety Pre-Check",
        "FLISR Incident Approval Panel",
        "Protection safety pre-check 4/4 PASSED",
        "OPERATOR APPROVAL REQUIRED",
        "AWAITING_APPROVAL",
    ):
        assert expected in text
    assert len(app_test.selectbox(key="flisr_incident_select").options) == 2
    table_text = "\n".join(
        str(frame.value.to_dict(orient="records"))
        if hasattr(frame.value, "to_dict")
        else str(frame.value)
        for frame in app_test.dataframe
    )
    assert "Line.l58" in table_text
    assert "Line.gridmind_tie_135_160" in table_text
    assert "Line.gridmind_tie_97_151" in table_text
    assert "OpenDSS voltage violation" in table_text
    assert "OpenDSS PF Passed" in table_text

    app_test.text_input(key="flisr_operator_id").set_value("op-dashboard")
    app_test.text_input(key="flisr_operator_notes").set_value("approved in M2 tab")
    app_test.button(key="flisr_approve_button").click().run(timeout=120)
    assert not app_test.exception
    approved_text = _all_ui_text(app_test)
    assert "APPROVED_SWITCHING_SIMULATED" in approved_text
    assert "switching_authorized=True" in approved_text


def test_zero_false_positives_guardrail_scenarios_a_b_healthy_and_c(
    tmp_path: Path,
) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "pillar2_zero_fp.sqlite")
    try:
        for scenario_id in ("scenario_a", "scenario_c"):
            summary = adapter.run_scenario(ScenarioRunRequest(scenario_id=scenario_id))
            trace = adapter.get_latest_trace()
            assert summary.steps_executed == 96
            assert trace is not None
            assert len(trace.steps) == 96
            assert all(not step.flisr_fault_detected for step in trace.steps)
            assert adapter.list_flisr_incidents() == []

        summary_b = adapter.run_scenario(ScenarioRunRequest(scenario_id="scenario_b"))
        trace_b = adapter.get_latest_trace()
        assert summary_b.steps_executed == 24
        assert trace_b is not None
        fault_steps = [
            step.sim_step for step in trace_b.steps if step.flisr_fault_detected
        ]
        healthy_steps = [
            step.sim_step for step in trace_b.steps if not step.flisr_fault_detected
        ]
        assert fault_steps == [8, 9, 10, 11, 16, 17, 18, 19]
        assert healthy_steps == [0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15, 20, 21, 22, 23]
        incidents = adapter.list_flisr_incidents()
        assert len(incidents) == 2
        assert {item.plan.suspected_section for item in incidents} == {
            "zone-02",
            "zone-04",
        }
        # Fault classifier confidence is logged on every step in the pipeline.
        assert all(step.flisr_onnx_confidence is not None for step in trace_b.steps)
        assert all(
            step.flisr_top_fault_segment is not None
            for step in trace_b.steps
            if step.flisr_fault_detected
        )
    finally:
        adapter.close()
