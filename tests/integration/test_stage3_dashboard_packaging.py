"""Part C Stage 3 integration tests: trace endpoint, AppTest UI, packaging."""

import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from gridmind.edge_runtime import create_app

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"
COMPOSE_PATH = ROOT / "docker-compose.yml"
DOCKERFILE_PATH = ROOT / "Dockerfile"
MOSQUITTO_PATH = ROOT / "configs" / "mosquitto" / "mosquitto.conf"
LAUNCHER_PATH = ROOT / "scripts" / "run_local_stack.py"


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


def test_latest_trace_endpoint_404_then_200(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "trace_endpoint.sqlite")
    with TestClient(app) as client:
        before = client.get("/api/v1/scenarios/latest-trace")
        assert before.status_code == 404
        assert before.json()["detail"] == "No scenario trace available yet."

        run = client.post(
            "/api/v1/scenarios/run", json={"scenario_id": "scenario_b"}
        )
        assert run.status_code == 200
        after = client.get("/api/v1/scenarios/latest-trace")
        assert after.status_code == 200
        trace = after.json()
        assert trace["scenario_id"] == "scenario_b"
        assert trace["feeder_id"] == "ieee123"
        assert len(trace["steps"]) == 24
        assert trace["topology_edges"]
        assert trace["last_dispatch_plan"] is not None
        assert trace["ntl_audit"] is not None
        step = trace["steps"][8]
        assert step["sim_step"] == 8
        assert step["flisr_fault_detected"] is True
        assert step["flisr_fault_type"] == "SLG"
        assert step["flisr_suspected_section"] == "zone-02"
        assert step["flisr_switching_steps"]
        assert step["bus_voltages_pu"]
        assert trace["summary"]["steps_executed"] == 24


def test_streamlit_operations_console_headless_apptest(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "apptest_dashboard.sqlite"))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app_test.run(timeout=60)
    assert not app_test.exception
    initial_text = _all_ui_text(app_test)
    assert "GENERIC_OPEN_API_EMULATION" in initial_text
    assert "proprietary_sdk_used: False" in initial_text
    assert "SQLite Journal" in initial_text and "WAL" in initial_text
    assert "OPERATOR APPROVAL REQUIRED" in initial_text
    assert "AUTO-DISCONNECT DISABLED" in initial_text
    assert "No scenario trace loaded yet." in initial_text

    app_test.selectbox(key="scenario_select").select("scenario_b").run(timeout=60)
    assert not app_test.exception
    app_test.button(key="run_scenario").click().run(timeout=120)
    assert not app_test.exception
    loaded_text = _all_ui_text(app_test)
    assert "Scenario scenario_b completed" in loaded_text
    assert "24 steps, 8 alerts" in loaded_text
    assert len(app_test.slider) == 1
    assert app_test.slider[0].key == "sim_step"
    charts = app_test.get("plotly_chart")
    assert len(charts) >= 5
    assert len(app_test.dataframe) >= 3

    app_test.button(key="go_offline").click().run(timeout=60)
    assert not app_test.exception
    offline_text = _all_ui_text(app_test)
    assert "`OFFLINE`" in offline_text
    assert "`ONLINE`" not in offline_text

    app_test.button(key="sync_pending").click().run(timeout=60)
    assert not app_test.exception

    app_test.button(key="reconnect_drain").click().run(timeout=60)
    assert not app_test.exception
    online_text = _all_ui_text(app_test)
    assert "`ONLINE`" in online_text
    assert "GENERIC_OPEN_API_EMULATION" in online_text
    assert "proprietary_sdk_used: False" in online_text


def test_docker_compose_dockerfile_mosquitto_and_launcher_validation() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]
    assert set(services) == {"mosquitto", "edge-api", "dashboard"}

    mosquitto = services["mosquitto"]
    assert mosquitto["image"] == "eclipse-mosquitto:2.0"
    assert "1883:1883" in mosquitto["ports"]
    assert "healthcheck" in mosquitto
    assert any(
        "mosquitto.conf" in str(volume) for volume in mosquitto["volumes"]
    )

    edge_api = services["edge-api"]
    assert "8000:8000" in edge_api["ports"]
    edge_command = " ".join(edge_api["command"])
    assert "uvicorn" in edge_command
    assert "gridmind.edge_runtime.api:create_app" in edge_command
    assert "--factory" in edge_command
    assert edge_api["environment"]["GRIDMIND_DB_PATH"] == (
        "/app/data/runtime/gridmind_edge.sqlite"
    )
    assert edge_api["environment"]["GRIDMIND_MQTT_HOST"] == "mosquitto"
    assert "healthcheck" in edge_api
    assert "mosquitto" in edge_api["depends_on"]
    assert any(
        "gridmind_runtime_data" in str(volume) for volume in edge_api["volumes"]
    )

    dashboard = services["dashboard"]
    assert "8501:8501" in dashboard["ports"]
    dashboard_command = " ".join(dashboard["command"])
    assert "streamlit" in dashboard_command
    assert "src/gridmind/dashboard/app.py" in dashboard_command
    assert dashboard["environment"]["GRIDMIND_API_URL"] == "http://edge-api:8000"
    assert dashboard["depends_on"]["edge-api"]["condition"] == "service_healthy"
    assert "gridmind-net" in compose["networks"]

    dockerfile = DOCKERFILE_PATH.read_text(encoding="utf-8")
    lowered = dockerfile.lower()
    assert "from python:3.12-slim" in lowered
    assert "user gridmind" in lowered
    assert "expose 8000 8501" in lowered
    assert "healthcheck" in lowered
    assert "http://127.0.0.1:8000/health" in dockerfile
    assert "useradd" in lowered and "10001" in lowered

    mosquitto_conf = MOSQUITTO_PATH.read_text(encoding="utf-8")
    assert "listener 1883" in mosquitto_conf
    assert "allow_anonymous true" in mosquitto_conf
    assert "persistence true" in mosquitto_conf
    assert "persistence_location /mosquitto/data/" in mosquitto_conf

    launcher_source = LAUNCHER_PATH.read_text(encoding="utf-8")
    assert "sys.executable" in launcher_source
    assert "--dry-run" in launcher_source

    result = subprocess.run(
        [sys.executable, str(LAUNCHER_PATH), "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0
    output = result.stdout
    assert "uvicorn" in output
    assert "gridmind.edge_runtime.api:create_app" in output
    assert "--factory" in output
    assert "streamlit" in output
    assert "src/gridmind/dashboard/app.py" in output
    assert "8000" in output and "8501" in output
    assert "http://127.0.0.1:8000/docs" in output
    assert "http://127.0.0.1:8501" in output
    assert result.stderr == ""
