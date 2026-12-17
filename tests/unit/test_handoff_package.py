"""Part D Stage 2 - verification suite for the exported handoff package."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
EXPORT_SCRIPT = ROOT / "scripts" / "export_handoff_assets.py"
HANDOFF_DIR = ROOT / "docs" / "handoff"
MODELS_DIR = ROOT / "data" / "models"

EXPECTED_HANDOFF_JSON = (
    "openapi.json",
    "openapi_ecrio_compatible.json",
    "model_registry.json",
    "schemas/telemetry_frame.schema.json",
    "schemas/state_estimate_result.schema.json",
    "schemas/transformer_risk_event.schema.json",
    "schemas/flisr_plan_event.schema.json",
    "schemas/dispatch_plan_event.schema.json",
    "schemas/ntl_audit_event.schema.json",
    "schemas/ecrio_alert_envelope.schema.json",
    "schemas/cross_module_directive.schema.json",
    "schemas/unified_platform_health_snapshot.schema.json",
    "schemas/unified_decision_log_response.schema.json",
    "schemas/digital_twin_topology_snapshot.schema.json",
    "schemas/interactive_simulation_state_response.schema.json",
    "schemas/scenario_injection_response.schema.json",
)

EXPECTED_OPENAPI_PATHS = {
    "/health",
    "/api/v1/plugins",
    "/api/v1/plugins/{plugin_name}",
    "/api/v1/infer/{plugin_name}",
    "/api/v1/alerts",
    "/api/v1/alerts/{alert_id}",
    "/api/v1/alerts/{alert_id}/mobile-card",
    "/api/v1/alerts/{alert_id}/glass-overlay",
    "/api/v1/alerts/{alert_id}/acknowledge",
    "/api/v1/alerts/{alert_id}/resolve",
    "/api/v1/connectivity",
    "/api/v1/connectivity/sync",
    "/api/v1/escalations",
    "/api/v1/scenarios/run",
    "/api/v1/scenarios/latest-trace",
    "/api/v1/transformers/fleet",
    "/api/v1/flisr/incidents",
    "/api/v1/flisr/incidents/{incident_id}",
    "/api/v1/flisr/incidents/{incident_id}/approve",
    "/api/v1/flisr/incidents/{incident_id}/reject",
    "/api/v1/flisr/incidents/{incident_id}/resolve",
    "/api/v1/microgrid/status",
    "/api/v1/microgrid/schedule",
    "/api/v1/microgrid/mode",
    "/api/v1/grid/state",
    "/api/v1/grid/observability",
    "/api/v1/grid/topology/audit",
    "/api/v1/ntl/accounting",
    "/api/v1/ntl/cases",
    "/api/v1/ntl/cases/{case_id}/dispatch",
    "/api/v1/ntl/cases/{case_id}/close",
    "/api/v1/unified/overview",
    "/api/v1/unified/decisions",
    "/api/v1/twin/topology",
    "/api/v1/simulation/state",
    "/api/v1/simulation/control",
    "/api/v1/simulation/inject",
    "/api/v1/reports/export/{scope}/{fmt}",
}

EXPECTED_SCHEMA_FILES = (
    "telemetry_frame.schema.json",
    "state_estimate_result.schema.json",
    "transformer_risk_event.schema.json",
    "flisr_plan_event.schema.json",
    "dispatch_plan_event.schema.json",
    "ntl_audit_event.schema.json",
    "ecrio_alert_envelope.schema.json",
    "cross_module_directive.schema.json",
    "unified_platform_health_snapshot.schema.json",
    "unified_decision_log_response.schema.json",
    "digital_twin_topology_snapshot.schema.json",
    "interactive_simulation_state_response.schema.json",
    "scenario_injection_response.schema.json",
)

EXPECTED_PLUGINS = {
    "transformer_risk",
    "transformer_fault_mode",
    "fault_classifier",
    "microgrid_renewable_forecast",
    "grid_anomaly_detector",
    "pv_load_forecast",
    "ntl_ranker",
    "ntl_root_cause_classifier",
}
PLACEHOLDER_MARKERS = ("[TBD]", "[Insert ", "TODO:", "[XX]")


def _read_json(path: Path) -> dict[str, Any]:
    payload: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_export_script_produces_all_nine_artifacts(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(EXPORT_SCRIPT),
            "--output-dir",
            str(tmp_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Exported handoff assets" in result.stdout

    generated_files = sorted(
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*.json")
    )
    assert generated_files == sorted(EXPECTED_HANDOFF_JSON)
    assert not list(tmp_path.rglob("*.sqlite*"))

    for relative in EXPECTED_HANDOFF_JSON:
        generated = tmp_path / relative
        committed = HANDOFF_DIR / relative
        assert generated.is_file()
        assert committed.is_file()
        assert generated.read_bytes() == committed.read_bytes(), (
            f"committed handoff artefact is stale: {relative}"
        )


def test_committed_openapi_bundle_has_38_paths_and_honest_attribution() -> None:
    spec = _read_json(HANDOFF_DIR / "openapi_ecrio_compatible.json")
    assert str(spec["openapi"]).startswith("3.1")
    paths = spec["paths"]
    assert isinstance(paths, dict)
    assert len(paths) == 38
    assert set(paths) == EXPECTED_OPENAPI_PATHS
    operation_count = sum(len(methods) for methods in paths.values())
    assert operation_count == 39
    alias_spec = _read_json(HANDOFF_DIR / "openapi.json")
    assert alias_spec == spec

    info = spec["info"]
    assert isinstance(info, dict)
    description = str(info["description"])
    lowered = description.lower()
    assert "generic" in lowered
    assert "proprietary_sdk_used is false" in lowered
    assert "no proprietary ecrio sdk binaries" in lowered
    assert "iota-e" in lowered and "iota-dm" in lowered and "iota-dg" in lowered
    assert "mcptt" in lowered
    assert "sqlite wal" in lowered


def test_committed_json_schemas_parse_and_lock_safety_invariants() -> None:
    schemas_dir = HANDOFF_DIR / "schemas"
    present = {path.name for path in schemas_dir.glob("*.schema.json")}
    assert present == set(EXPECTED_SCHEMA_FILES)

    parsed: dict[str, dict[str, Any]] = {}
    for filename in EXPECTED_SCHEMA_FILES:
        schema = _read_json(schemas_dir / filename)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        properties = schema["properties"]
        assert isinstance(properties, dict) and properties
        parsed[filename] = schema

    flisr_props = parsed["flisr_plan_event.schema.json"]["properties"]
    operator_lock = flisr_props["requires_operator_approval"]
    assert operator_lock["const"] is True
    assert operator_lock["default"] is True

    ntl_props = parsed["ntl_audit_event.schema.json"]["properties"]
    disconnect_lock = ntl_props["auto_disconnect"]
    assert disconnect_lock["const"] is False
    assert disconnect_lock["default"] is False


def test_model_registry_matches_live_onnx_checksums() -> None:
    registry = _read_json(HANDOFF_DIR / "model_registry.json")
    assert registry["proprietary_sdk_used"] is False
    assert registry["execution_provider"] == "CPUExecutionProvider"
    models = registry["models"]
    assert isinstance(models, list) and len(models) == 8
    assert {entry["name"] for entry in models} == EXPECTED_PLUGINS

    for entry in models:
        plugin_id = entry["plugin_id"]
        assert plugin_id == entry["name"]
        assert entry["checksum_verified"] is True
        model_path = ROOT / entry["model_path"]
        manifest_path = ROOT / entry["manifest_path"]
        assert model_path.parent == MODELS_DIR
        assert manifest_path.parent == MODELS_DIR
        assert model_path.is_file() and manifest_path.is_file()
        assert model_path.stat().st_size == entry["size_bytes"]
        actual_sha256 = _sha256_file(model_path)
        assert actual_sha256 == entry["sha256"]
        assert len(actual_sha256) == 64

        manifest = _read_json(manifest_path)
        assert manifest["plugin_id"] == plugin_id
        assert manifest["sha256"] == actual_sha256
        assert entry["inputs"] == manifest["inputs"]
        assert entry["outputs"] == manifest["outputs"]
        assert entry["inputs"] and entry["outputs"]
        assert isinstance(entry["measured_p50_ms"], (int, float))
        assert entry["measured_p50_ms"] >= 0.0
        assert "measured_p95_ms" in entry
        if plugin_id == "ntl_ranker":
            assert entry["measured_p95_ms"] is None
        else:
            assert isinstance(entry["measured_p95_ms"], (int, float))
            assert entry["measured_p95_ms"] >= entry["measured_p50_ms"]


def test_handoff_docs_are_complete_and_placeholder_free() -> None:
    readme_path = ROOT / "README.md"
    runbook_path = HANDOFF_DIR / "DEMO_RUNBOOK_ECRIO.md"
    assert readme_path.is_file() and runbook_path.is_file()
    readme = readme_path.read_text(encoding="utf-8")
    runbook = runbook_path.read_text(encoding="utf-8")
    assert len(readme.encode("utf-8")) > 8000
    assert len(runbook.encode("utf-8")) > 8000

    for marker in PLACEHOLDER_MARKERS:
        assert marker not in readme
        assert marker not in runbook

    assert "proprietary_sdk_used" in readme
    assert "Honest Engineering Boundaries" in readme
    assert "100% software-only" in readme
    assert "requires_operator_approval" in readme
    assert "auto_disconnect" in readme
    assert "docs/handoff/DEMO_RUNBOOK_ECRIO.md" in readme
    assert "docs/handoff/openapi_ecrio_compatible.json" in readme
    assert "docs/handoff/model_registry.json" in readme
    assert "scripts/run_local_stack.py" in readme
    assert "docker compose up --build" in readme

    assert "proprietary_sdk_used" in runbook
    assert "no proprietary Ecrio SDK binaries" in runbook
    assert "http://127.0.0.1:8000/docs" in runbook
    assert "http://127.0.0.1:8501" in runbook
    assert "scripts/run_local_stack.py" in runbook
    assert "Scenario A" in runbook and "Scenario B" in runbook
    assert "Scenario C" in runbook
    assert "requires_operator_approval" in runbook
    assert "auto_disconnect" in runbook
    assert "multi-year RUL" in runbook
