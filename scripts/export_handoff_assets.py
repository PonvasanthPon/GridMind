#!/usr/bin/env python3
"""Export GRIDMIND's reusable Ecrio-review handoff contract bundle.

Usage:
    .venv/bin/python scripts/export_handoff_assets.py --output-dir docs/handoff

Generates directly from live Python code and committed model artefacts:

* ``openapi_ecrio_compatible.json`` and ``openapi.json`` - FastAPI OpenAPI 3.1
  specification (38 paths / 39 operations);
* ``schemas/*.schema.json`` - JSON Schema (Draft 2020-12 via Pydantic v2) for
  all seven canonical cross-module contracts, the three Unified Pillar
  cross-module fusion contracts and the three Interactive Product contracts;
* ``model_registry.json`` - live SHA-256 verified inventory of the eight
  committed ONNX plugins with manifest tensor specs and measured benchmark
  latencies.

Every generated JSON file is deterministic (sorted keys, two-space indent,
trailing newline).  Temporary SQLite state uses ``tempfile.TemporaryDirectory``
so exporting never leaves database files inside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from gridmind.benchmarks.baseline_controller import BenchmarkSuiteReport
from gridmind.edge_runtime.api import create_app
from gridmind.edge_runtime.ecrio_adapter import load_ecrio_adapter_config
from gridmind.edge_runtime.onnx_plugin_host import ModelManifest
from gridmind.schemas import (
    CrossModuleDirective,
    DigitalTwinTopologySnapshot,
    DispatchPlanEvent,
    EcrioAlertEnvelope,
    FlisrPlanEvent,
    GridMindModel,
    InteractiveSimulationStateResponse,
    NtlAuditEvent,
    ScenarioInjectionResponse,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    UnifiedDecisionLogResponse,
    UnifiedPlatformHealthSnapshot,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADAPTER_CONFIG_PATH = PROJECT_ROOT / "configs" / "ecrio_adapter.yaml"
BENCHMARK_REPORT_PATH = PROJECT_ROOT / "reports" / "benchmark_results.json"

CANONICAL_SCHEMAS: tuple[tuple[str, type[GridMindModel]], ...] = (
    ("telemetry_frame.schema.json", TelemetryFrame),
    ("state_estimate_result.schema.json", StateEstimateResult),
    ("transformer_risk_event.schema.json", TransformerRiskEvent),
    ("flisr_plan_event.schema.json", FlisrPlanEvent),
    ("dispatch_plan_event.schema.json", DispatchPlanEvent),
    ("ntl_audit_event.schema.json", NtlAuditEvent),
    ("ecrio_alert_envelope.schema.json", EcrioAlertEnvelope),
    ("cross_module_directive.schema.json", CrossModuleDirective),
    ("unified_platform_health_snapshot.schema.json", UnifiedPlatformHealthSnapshot),
    ("unified_decision_log_response.schema.json", UnifiedDecisionLogResponse),
    ("digital_twin_topology_snapshot.schema.json", DigitalTwinTopologySnapshot),
    ("interactive_simulation_state_response.schema.json", InteractiveSimulationStateResponse),
    ("scenario_injection_response.schema.json", ScenarioInjectionResponse),
)

EXPECTED_OPENAPI_PATH_COUNT = 38


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    path.write_text(serialized, encoding="utf-8")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_openapi_document() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="gridmind_openapi_") as temp_dir:
        app = create_app(db_path=Path(temp_dir) / "openapi_export.sqlite")
        spec: dict[str, Any] = app.openapi()
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("OpenAPI specification is missing a paths mapping")
    if len(paths) != EXPECTED_OPENAPI_PATH_COUNT:
        raise ValueError(
            f"expected {EXPECTED_OPENAPI_PATH_COUNT} OpenAPI paths, found {len(paths)}"
        )
    info = spec.get("info")
    if not isinstance(info, dict):
        raise ValueError("OpenAPI specification is missing info metadata")
    description = info.get("description")
    if not isinstance(description, str):
        raise ValueError("OpenAPI specification is missing info.description")
    lowered = description.lower()
    if "proprietary_sdk_used is false" not in lowered:
        raise ValueError("OpenAPI description must state proprietary_sdk_used is False")
    if "generic" not in lowered or "no proprietary ecrio sdk binaries" not in lowered:
        raise ValueError("OpenAPI description must contain honest Ecrio emulation attribution")
    return spec


def _build_model_registry() -> dict[str, Any]:
    adapter_config = load_ecrio_adapter_config(ADAPTER_CONFIG_PATH)
    report = BenchmarkSuiteReport.model_validate_json(
        BENCHMARK_REPORT_PATH.read_text(encoding="utf-8")
    )
    latency_by_plugin: dict[str, tuple[float, float | None]] = {
        "transformer_risk": (
            report.scenario_a.onnx_p50_latency_ms,
            report.scenario_a.onnx_p95_latency_ms,
        ),
        "transformer_fault_mode": (
            report.scenario_a.fault_mode_onnx_p50_ms,
            report.scenario_a.fault_mode_onnx_p95_ms,
        ),
        "pv_load_forecast": (
            report.scenario_c.forecaster_p50_ms,
            report.scenario_c.forecaster_p95_ms,
        ),
        "fault_classifier": (
            report.scenario_b.fault_classifier_p50_ms,
            report.scenario_b.fault_classifier_p95_ms,
        ),
        "microgrid_renewable_forecast": (
            report.scenario_c.microgrid_forecaster_p50_ms,
            report.scenario_c.microgrid_forecaster_p95_ms,
        ),
        "ntl_ranker": (report.scenario_c.ntl_onnx_p50_ms, None),
        "ntl_root_cause_classifier": (
            report.scenario_c.root_cause_classifier_p50_ms,
            report.scenario_c.root_cause_classifier_p95_ms,
        ),
        "grid_anomaly_detector": (
            report.offline_resilience.grid_anomaly_detector_p50_ms,
            report.offline_resilience.grid_anomaly_detector_p95_ms,
        ),
    }
    models: list[dict[str, Any]] = []
    for plugin_spec in adapter_config.default_plugins:
        manifest_path = PROJECT_ROOT / plugin_spec.manifest_path
        model_path = PROJECT_ROOT / plugin_spec.model_path
        if not manifest_path.is_file():
            raise FileNotFoundError(f"plugin manifest not found: {manifest_path}")
        if not model_path.is_file():
            raise FileNotFoundError(f"ONNX model not found: {model_path}")
        manifest = ModelManifest.model_validate_json(
            manifest_path.read_text(encoding="utf-8")
        )
        if manifest.plugin_id != plugin_spec.name:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match "
                f"configured plugin '{plugin_spec.name}'"
            )
        if manifest.model_filename != model_path.name:
            raise ValueError(
                f"manifest model_filename '{manifest.model_filename}' does not match "
                f"configured model '{model_path.name}'"
            )
        if manifest.sha256 is None:
            raise ValueError(
                f"manifest for plugin '{manifest.plugin_id}' is missing its sha256"
            )
        actual_sha256 = _sha256_file(model_path)
        if actual_sha256 != manifest.sha256:
            raise ValueError(
                f"SHA-256 mismatch for {plugin_spec.model_path}: manifest declares "
                f"{manifest.sha256}, file digest is {actual_sha256}"
            )
        measured_p50_ms, measured_p95_ms = latency_by_plugin.get(
            plugin_spec.name, (None, None)
        )
        if measured_p50_ms is None:
            raise ValueError(
                f"no measured p50 latency available for plugin '{plugin_spec.name}'"
            )
        models.append(
            {
                "name": plugin_spec.name,
                "plugin_id": manifest.plugin_id,
                "version": manifest.version,
                "module_owner": manifest.module_owner.value,
                "description": manifest.description,
                "model_path": plugin_spec.model_path,
                "manifest_path": plugin_spec.manifest_path,
                "size_bytes": model_path.stat().st_size,
                "sha256": actual_sha256,
                "checksum_verified": True,
                "inputs": [
                    tensor.model_dump(mode="json") for tensor in manifest.inputs
                ],
                "outputs": [
                    tensor.model_dump(mode="json") for tensor in manifest.outputs
                ],
                "measured_p50_ms": measured_p50_ms,
                "measured_p95_ms": measured_p95_ms,
            }
        )
    if len(models) != 8:
        raise ValueError(f"expected 8 configured ONNX plugins, found {len(models)}")
    return {
        "proprietary_sdk_used": False,
        "execution_provider": "CPUExecutionProvider",
        "models": models,
    }


def export_handoff_assets(output_dir: Path) -> None:
    """Write the complete handoff JSON contract bundle under ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    openapi_spec = _build_openapi_document()
    _write_json(output_dir / "openapi_ecrio_compatible.json", openapi_spec)
    _write_json(output_dir / "openapi.json", openapi_spec)

    schemas_dir = output_dir / "schemas"
    schemas_dir.mkdir(parents=True, exist_ok=True)
    for filename, schema_model in CANONICAL_SCHEMAS:
        _write_json(schemas_dir / filename, schema_model.model_json_schema())

    model_registry = _build_model_registry()
    _write_json(output_dir / "model_registry.json", model_registry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("docs/handoff"),
        help="directory receiving the exported handoff contract bundle",
    )
    args = parser.parse_args(argv)
    output_dir = args.output_dir
    export_handoff_assets(output_dir)
    print(
        "Exported handoff assets: "
        f"{output_dir / 'openapi_ecrio_compatible.json'}, "
        f"{output_dir / 'openapi.json'}, "
        f"{len(CANONICAL_SCHEMAS)} JSON Schemas, "
        f"{output_dir / 'model_registry.json'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
