"""Part C Stage 2 - FastAPI Edge AI Gateway for the Ecrio-compatible adapter.

Exposes the generic Ecrio-compatible adapter (``iota-e`` ONNX plugins,
``iota-dm`` mobile cards, ``iota-dg`` glass overlays, MCPTT/IMS/RCS escalation
transcripts and SQLite WAL offline sync) over a versioned REST API with
OpenAPI 3.1 documentation at ``/docs`` and ``/openapi.json``.

HONESTY ATTRIBUTION: this gateway is a generic open-API compatibility adapter
modeled on Ecrio's publicly documented interfaces; ``proprietary_sdk_used`` is
strictly ``False`` and no proprietary Ecrio SDK binaries are executed.

Importing this module has ZERO filesystem side effects; use :func:`create_app`
(or :func:`get_app`) so SQLite databases are only created inside the app
lifespan / first request.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from gridmind.edge_runtime.ecrio_adapter import (
    AdapterStateError,
    AdapterValidationError,
    ConnectivityStatusResponse,
    EcrioAdapterService,
    EcrioGlassPayload,
    EcrioMobilePayload,
    EdgeGatewayHeartbeat,
    GridObservabilityResponse,
    GridStateMonitoringResponse,
    McpttEscalationTranscript,
    MicrogridModeRequest,
    MicrogridScheduleResponse,
    MicrogridStatusResponse,
    NtlCaseActionResponse,
    PluginInferenceRequest,
    PluginInferenceResponse,
    PluginRegistryEntry,
    ScenarioExecutionSummary,
    ScenarioRunRequest,
    ScenarioTracePayload,
    TopologyAuditRequest,
    TopologyAuditResponse,
)
from gridmind.edge_runtime.offline_store import ConnectivityMode, SyncDrainReport
from gridmind.edge_runtime.onnx_plugin_host import (
    PluginLoadError,
    PluginNotFoundError,
    PluginSchemaError,
)
from gridmind.schemas import (
    DigitalTwinTopologySnapshot,
    EcrioAlertEnvelope,
    EnergyAccountingResponse,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    GridMindModel,
    InteractiveSimulationStateResponse,
    NtlCaseCloseRequest,
    NtlCaseDispatchRequest,
    NtlCaseListResponse,
    ReportFormat,
    ReportScope,
    ScenarioInjectionRequest,
    ScenarioInjectionResponse,
    SeverityLevel,
    SimulationControlRequest,
    SyncStatus,
    TransformerFleetSummary,
    UnifiedDecisionLogResponse,
    UnifiedPlatformHealthSnapshot,
)

_TITLE = "GRIDMIND Edge AI Gateway (Ecrio iota-e Compatible API)"
_VERSION = "0.1.0"
_DESCRIPTION = (
    "GRIDMIND Edge AI Gateway - a generic, open-API compatibility adapter modeled on "
    "Ecrio's publicly documented iota-e (ONNX edge model plug-ins), iota-dm (mobile AI "
    "cards), iota-dg (smart-glasses HUD overlays) and 3GPP MCPTT / IMS / RCS escalation "
    "integration patterns. proprietary_sdk_used is False: no proprietary Ecrio SDK "
    "binaries or closed-source libraries are executed. The gateway unifies all five "
    "coupled distribution-grid modules: Module 1 transformer intelligence, Module 2 "
    "fault detection / FLISR, Module 3 renewable EMS forecasting and MILP optimization, "
    "Module 4 three-phase WLS state estimation, and Module 5 energy accounting / "
    "NTL detection with hierarchical DT-zone accounting, AT&C and theft "
    "separation, and audit-only field inspection cases. The Unified Platform "
    "Intelligence layer fuses all five modules through closed-loop cross-module "
    "directives with a composite platform health score and auditable decision "
    "traces. ONNX Runtime plug-ins "
    "are loaded through the SHA-256 verified "
    "OnnxPluginHost lifecycle with latency telemetry, while alerts and fused decisions "
    "are durably persisted through a SQLite WAL store-and-forward offline resilience "
    "outbox with human-in-the-loop safety guardrails."
)


class AlertActionRequest(GridMindModel):
    """Operator acknowledgment / resolution request body."""

    operator_id: str = Field(min_length=1)
    notes: str = ""


class ConnectivityToggleRequest(GridMindModel):
    """Manual gateway connectivity mode request body."""

    mode: ConnectivityMode
    reason: str = "operator_request"


class ErrorDetailResponse(GridMindModel):
    """Uniform JSON error payload."""

    detail: str


class _AdapterHolder:
    def __init__(self, adapter: EcrioAdapterService | None, *, owns: bool) -> None:
        self.adapter = adapter
        self.owns = owns


def create_app(
    adapter: EcrioAdapterService | None = None,
    *,
    db_path: Path | str | None = None,
    owns_adapter: bool = False,
) -> FastAPI:
    """Create the FastAPI Edge AI Gateway application.

    ``adapter`` may be injected by tests; caller-owned adapters are not closed
    on shutdown unless ``owns_adapter=True``.  When omitted, a fresh
    :class:`EcrioAdapterService` is created inside the lifespan (or lazily on
    the first request) using ``db_path``.
    """
    holder = _AdapterHolder(adapter, owns=(adapter is None or owns_adapter))

    def ensure_adapter() -> EcrioAdapterService:
        if holder.adapter is None:
            holder.adapter = EcrioAdapterService.from_config(db_path=db_path)
            holder.owns = True
        return holder.adapter

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        ensure_adapter()
        try:
            yield
        finally:
            if holder.owns and holder.adapter is not None:
                holder.adapter.close()
                holder.adapter = None

    app = FastAPI(
        title=_TITLE,
        version=_VERSION,
        description=_DESCRIPTION,
        lifespan=lifespan,
        openapi_tags=[
            {
                "name": "Health & Management",
                "description": "Gateway heartbeat and runtime health.",
            },
            {
                "name": "ONNX Plugins (iota-e)",
                "description": "Verified ONNX registry and live inference.",
            },
            {
                "name": "Alerts & Field Workflows",
                "description": "Ecrio alert cards, glass overlays and operator actions.",
            },
            {
                "name": "Connectivity & Offline Sync",
                "description": "Online/offline controls and FIFO outbox drain.",
            },
            {
                "name": "MCPTT Escalations",
                "description": "MCPTT / IMS / RCS escalation transcripts.",
            },
            {
                "name": "Fault & FLISR (Module 2)",
                "description": (
                    "Operator-approval FLISR incident lifecycle and simulated "
                    "switching authorization."
                ),
            },
            {
                "name": "Microgrid EMS (Module 3)",
                "description": (
                    "Renewable microgrid status, 16-step ONNX/MILP dispatch schedule "
                    "and local edge autonomy mode control."
                ),
            },
            {
                "name": "Grid Monitoring & State Estimation (Module 4)",
                "description": (
                    "Three-phase WLS state monitoring, observability/uncertainty map "
                    "and read-only topology consistency / bad-data audit."
                ),
            },
            {
                "name": "Energy Accounting & NTL (Module 5)",
                "description": (
                    "Hierarchical feeder/DT energy accounting, AT&C vs. suspected "
                    "NTL decomposition, four-way root-cause attribution and "
                    "audit-only field-inspection case dispatch/closure."
                ),
            },
            {
                "name": "Unified Platform Intelligence",
                "description": (
                    "Composite five-module platform health score, cross-module "
                    "feedback loop status and auditable decision-trace log."
                ),
            },
            {
                "name": "Interactive Product & Reporting",
                "description": (
                    "Visual digital twin topology, interactive playback controls, "
                    "eight bounded scenario disturbance injectors, and downloadable "
                    "CSV/JSON/PDF/PNG engineering reports."
                ),
            },
            {
                "name": "Scenario Replay",
                "description": "Live 5-module scenario replay through the edge pipeline.",
            },
        ],
    )

    @app.exception_handler(PluginNotFoundError)
    async def _plugin_not_found(_request: Request, exc: PluginNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(PluginSchemaError)
    async def _plugin_schema(_request: Request, exc: PluginSchemaError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(PluginLoadError)
    async def _plugin_load(_request: Request, exc: PluginLoadError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(KeyError)
    async def _key_not_found(_request: Request, exc: KeyError) -> JSONResponse:
        detail = str(exc.args[0]) if exc.args else str(exc)
        return JSONResponse(status_code=404, content={"detail": detail})

    @app.exception_handler(AdapterStateError)
    async def _state_error(_request: Request, exc: AdapterStateError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(AdapterValidationError)
    async def _validation_error(
        _request: Request, exc: AdapterValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(RequestValidationError)
    async def _request_validation(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/health", response_model=EdgeGatewayHeartbeat, tags=["Health & Management"])
    def health() -> EdgeGatewayHeartbeat:
        return ensure_adapter().heartbeat()

    @app.get(
        "/api/v1/plugins",
        response_model=list[PluginRegistryEntry],
        tags=["ONNX Plugins (iota-e)"],
    )
    def list_plugins() -> list[PluginRegistryEntry]:
        return ensure_adapter().list_plugins()

    @app.get(
        "/api/v1/plugins/{plugin_name}",
        response_model=PluginRegistryEntry,
        tags=["ONNX Plugins (iota-e)"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_plugin(plugin_name: str) -> PluginRegistryEntry:
        return ensure_adapter().get_plugin(plugin_name)

    @app.post(
        "/api/v1/infer/{plugin_name}",
        response_model=PluginInferenceResponse,
        tags=["ONNX Plugins (iota-e)"],
        responses={404: {"model": ErrorDetailResponse}, 422: {"model": ErrorDetailResponse}},
    )
    def infer(plugin_name: str, request: PluginInferenceRequest) -> PluginInferenceResponse:
        return ensure_adapter().run_plugin_inference(plugin_name, request.inputs)

    @app.get(
        "/api/v1/alerts",
        response_model=list[EcrioAlertEnvelope],
        tags=["Alerts & Field Workflows"],
    )
    def list_alerts(
        feeder_id: str | None = None,
        sync_status: SyncStatus | None = None,
        severity: SeverityLevel | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[EcrioAlertEnvelope]:
        return ensure_adapter().list_alerts(
            feeder_id=feeder_id,
            sync_status=sync_status,
            severity=severity,
            limit=limit,
        )

    @app.get(
        "/api/v1/alerts/{alert_id}",
        response_model=EcrioAlertEnvelope,
        tags=["Alerts & Field Workflows"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_alert(alert_id: str) -> EcrioAlertEnvelope:
        alert = ensure_adapter().get_alert(alert_id)
        if alert is None:
            raise KeyError(f"alert '{alert_id}' not found")
        return alert

    @app.get(
        "/api/v1/alerts/{alert_id}/mobile-card",
        response_model=EcrioMobilePayload,
        tags=["Alerts & Field Workflows"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_mobile_card(alert_id: str) -> EcrioMobilePayload:
        return ensure_adapter().mobile_payload(alert_id)

    @app.get(
        "/api/v1/alerts/{alert_id}/glass-overlay",
        response_model=EcrioGlassPayload,
        tags=["Alerts & Field Workflows"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_glass_overlay(alert_id: str) -> EcrioGlassPayload:
        return ensure_adapter().glass_payload(alert_id)

    @app.post(
        "/api/v1/alerts/{alert_id}/acknowledge",
        response_model=EcrioAlertEnvelope,
        tags=["Alerts & Field Workflows"],
        responses={400: {"model": ErrorDetailResponse}, 404: {"model": ErrorDetailResponse}},
    )
    def acknowledge_alert(
        alert_id: str, request: AlertActionRequest
    ) -> EcrioAlertEnvelope:
        return ensure_adapter().acknowledge_alert(
            alert_id, request.operator_id, request.notes
        )

    @app.post(
        "/api/v1/alerts/{alert_id}/resolve",
        response_model=EcrioAlertEnvelope,
        tags=["Alerts & Field Workflows"],
        responses={400: {"model": ErrorDetailResponse}, 404: {"model": ErrorDetailResponse}},
    )
    def resolve_alert(alert_id: str, request: AlertActionRequest) -> EcrioAlertEnvelope:
        return ensure_adapter().resolve_alert(
            alert_id, request.operator_id, request.notes
        )

    @app.get(
        "/api/v1/transformers/fleet",
        response_model=TransformerFleetSummary,
        tags=["Alerts & Field Workflows"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_transformer_fleet() -> TransformerFleetSummary:
        fleet = ensure_adapter().get_transformer_fleet()
        if fleet is None:
            raise HTTPException(
                status_code=404, detail="No transformer fleet data available yet."
            )
        return fleet

    @app.get(
        "/api/v1/flisr/incidents",
        response_model=list[FlisrIncidentRecord],
        tags=["Fault & FLISR (Module 2)"],
    )
    def list_flisr_incidents(
        status: FlisrIncidentStatus | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[FlisrIncidentRecord]:
        return ensure_adapter().list_flisr_incidents(status=status, limit=limit)

    @app.get(
        "/api/v1/flisr/incidents/{incident_id}",
        response_model=FlisrIncidentRecord,
        tags=["Fault & FLISR (Module 2)"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_flisr_incident(incident_id: str) -> FlisrIncidentRecord:
        incident = ensure_adapter().get_flisr_incident(incident_id)
        if incident is None:
            raise KeyError(f"FLISR incident '{incident_id}' not found")
        return incident

    @app.post(
        "/api/v1/flisr/incidents/{incident_id}/approve",
        response_model=FlisrIncidentRecord,
        tags=["Fault & FLISR (Module 2)"],
        responses={
            400: {"model": ErrorDetailResponse},
            404: {"model": ErrorDetailResponse},
        },
    )
    def approve_flisr_incident(
        incident_id: str, request: AlertActionRequest
    ) -> FlisrIncidentRecord:
        return ensure_adapter().approve_flisr_incident(
            incident_id, request.operator_id, request.notes
        )

    @app.post(
        "/api/v1/flisr/incidents/{incident_id}/reject",
        response_model=FlisrIncidentRecord,
        tags=["Fault & FLISR (Module 2)"],
        responses={
            400: {"model": ErrorDetailResponse},
            404: {"model": ErrorDetailResponse},
        },
    )
    def reject_flisr_incident(
        incident_id: str, request: AlertActionRequest
    ) -> FlisrIncidentRecord:
        return ensure_adapter().reject_flisr_incident(
            incident_id, request.operator_id, request.notes
        )

    @app.post(
        "/api/v1/flisr/incidents/{incident_id}/resolve",
        response_model=FlisrIncidentRecord,
        tags=["Fault & FLISR (Module 2)"],
        responses={
            400: {"model": ErrorDetailResponse},
            404: {"model": ErrorDetailResponse},
        },
    )
    def resolve_flisr_incident(
        incident_id: str, request: AlertActionRequest
    ) -> FlisrIncidentRecord:
        return ensure_adapter().resolve_flisr_incident(
            incident_id, request.operator_id, request.notes
        )

    @app.get(
        "/api/v1/connectivity",
        response_model=ConnectivityStatusResponse,
        tags=["Connectivity & Offline Sync"],
    )
    def get_connectivity() -> ConnectivityStatusResponse:
        return ensure_adapter().get_connectivity_status()

    @app.post(
        "/api/v1/connectivity",
        response_model=ConnectivityStatusResponse,
        tags=["Connectivity & Offline Sync"],
        responses={400: {"model": ErrorDetailResponse}},
    )
    def set_connectivity(
        request: ConnectivityToggleRequest,
    ) -> ConnectivityStatusResponse:
        return ensure_adapter().set_connectivity(request.mode, request.reason)

    @app.post(
        "/api/v1/connectivity/sync",
        response_model=SyncDrainReport,
        tags=["Connectivity & Offline Sync"],
    )
    def sync_pending() -> SyncDrainReport:
        return ensure_adapter().sync_pending()

    @app.get(
        "/api/v1/escalations",
        response_model=list[McpttEscalationTranscript],
        tags=["MCPTT Escalations"],
    )
    def list_escalations(
        alert_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[McpttEscalationTranscript]:
        return ensure_adapter().list_escalations(alert_id=alert_id, limit=limit)

    @app.get(
        "/api/v1/microgrid/status",
        response_model=MicrogridStatusResponse,
        tags=["Microgrid EMS (Module 3)"],
    )
    def get_microgrid_status() -> MicrogridStatusResponse:
        return ensure_adapter().get_microgrid_status()

    @app.get(
        "/api/v1/microgrid/schedule",
        response_model=MicrogridScheduleResponse,
        tags=["Microgrid EMS (Module 3)"],
    )
    def get_microgrid_schedule() -> MicrogridScheduleResponse:
        return ensure_adapter().get_microgrid_schedule()

    @app.post(
        "/api/v1/microgrid/mode",
        response_model=MicrogridStatusResponse,
        tags=["Microgrid EMS (Module 3)"],
        responses={400: {"model": ErrorDetailResponse}, 422: {"model": ErrorDetailResponse}},
    )
    def set_microgrid_mode(request: MicrogridModeRequest) -> MicrogridStatusResponse:
        return ensure_adapter().set_microgrid_mode(request)

    @app.get(
        "/api/v1/grid/state",
        response_model=GridStateMonitoringResponse,
        tags=["Grid Monitoring & State Estimation (Module 4)"],
    )
    def get_grid_state() -> GridStateMonitoringResponse:
        return ensure_adapter().get_grid_state()

    @app.get(
        "/api/v1/grid/observability",
        response_model=GridObservabilityResponse,
        tags=["Grid Monitoring & State Estimation (Module 4)"],
    )
    def get_grid_observability(
        only_violations: bool = False,
        tier: Literal["ALL", "DIRECT_SENSOR", "PSEUDO_ESTIMATED"] = "ALL",
    ) -> GridObservabilityResponse:
        return ensure_adapter().get_grid_observability(
            only_violations=only_violations, tier=tier
        )

    @app.post(
        "/api/v1/grid/topology/audit",
        response_model=TopologyAuditResponse,
        tags=["Grid Monitoring & State Estimation (Module 4)"],
        responses={400: {"model": ErrorDetailResponse}, 422: {"model": ErrorDetailResponse}},
    )
    def audit_grid_topology(request: TopologyAuditRequest) -> TopologyAuditResponse:
        return ensure_adapter().run_topology_audit(request)

    @app.get(
        "/api/v1/ntl/accounting",
        response_model=EnergyAccountingResponse,
        tags=["Energy Accounting & NTL (Module 5)"],
        responses={400: {"model": ErrorDetailResponse}, 422: {"model": ErrorDetailResponse}},
    )
    def get_ntl_accounting(
        collection_efficiency_pct: float = Query(default=96.5, gt=0.0, le=100.0),
        tariff_usd_per_kwh: float = Query(default=0.14, gt=0.0, le=5.0),
    ) -> EnergyAccountingResponse:
        return ensure_adapter().get_ntl_accounting(
            collection_efficiency_pct=collection_efficiency_pct,
            tariff_usd_per_kwh=tariff_usd_per_kwh,
        )

    @app.get(
        "/api/v1/ntl/cases",
        response_model=NtlCaseListResponse,
        tags=["Energy Accounting & NTL (Module 5)"],
    )
    def list_ntl_cases(
        root_cause: Literal[
            "ALL",
            "SUSPECTED_NTL_THEFT",
            "METER_DRIFT",
            "COMMERCIAL_BILLING_DISCREPANCY",
        ] = "ALL",
        status: Literal[
            "ALL", "OPEN_FOR_INVESTIGATION", "DISPATCHED_TO_FIELD", "CLOSED"
        ] = "ALL",
        limit: int = Query(default=100, ge=1, le=500),
    ) -> NtlCaseListResponse:
        return ensure_adapter().list_ntl_cases(
            root_cause=root_cause, status=status, limit=limit
        )

    @app.post(
        "/api/v1/ntl/cases/{case_id}/dispatch",
        response_model=NtlCaseActionResponse,
        tags=["Energy Accounting & NTL (Module 5)"],
        responses={400: {"model": ErrorDetailResponse}, 404: {"model": ErrorDetailResponse}},
    )
    def dispatch_ntl_case(
        case_id: str, request: NtlCaseDispatchRequest
    ) -> NtlCaseActionResponse:
        return ensure_adapter().dispatch_ntl_case(
            case_id, request.dispatcher_id, request.crew_id, request.notes
        )

    @app.post(
        "/api/v1/ntl/cases/{case_id}/close",
        response_model=NtlCaseActionResponse,
        tags=["Energy Accounting & NTL (Module 5)"],
        responses={
            400: {"model": ErrorDetailResponse},
            404: {"model": ErrorDetailResponse},
            422: {"model": ErrorDetailResponse},
        },
    )
    def close_ntl_case(
        case_id: str, request: NtlCaseCloseRequest
    ) -> NtlCaseActionResponse:
        return ensure_adapter().close_ntl_case(
            case_id, request.inspector_id, request.outcome, request.notes
        )

    @app.get(
        "/api/v1/unified/overview",
        response_model=UnifiedPlatformHealthSnapshot,
        tags=["Unified Platform Intelligence"],
    )
    def get_unified_overview() -> UnifiedPlatformHealthSnapshot:
        return ensure_adapter().get_unified_overview()

    @app.get(
        "/api/v1/unified/decisions",
        response_model=UnifiedDecisionLogResponse,
        tags=["Unified Platform Intelligence"],
        responses={422: {"model": ErrorDetailResponse}},
    )
    def get_unified_decisions(
        loop_code: str | None = None,
        source_module: Literal["ALL", "M1", "M2", "M3", "M4", "M5"] = "ALL",
        limit: int = Query(default=50, ge=1, le=200),
    ) -> UnifiedDecisionLogResponse:
        return ensure_adapter().get_unified_decisions(
            loop_code=loop_code,
            source_module=source_module,
            limit=limit,
        )

    @app.get(
        "/api/v1/twin/topology",
        response_model=DigitalTwinTopologySnapshot,
        tags=["Interactive Product & Reporting"],
    )
    def get_twin_topology() -> DigitalTwinTopologySnapshot:
        return ensure_adapter().get_digital_twin_topology()

    @app.get(
        "/api/v1/simulation/state",
        response_model=InteractiveSimulationStateResponse,
        tags=["Interactive Product & Reporting"],
    )
    def get_simulation_state() -> InteractiveSimulationStateResponse:
        return ensure_adapter().get_interactive_simulation_state()

    @app.post(
        "/api/v1/simulation/control",
        response_model=InteractiveSimulationStateResponse,
        tags=["Interactive Product & Reporting"],
        responses={
            400: {"model": ErrorDetailResponse},
            422: {"model": ErrorDetailResponse},
        },
    )
    def control_simulation(
        request: SimulationControlRequest,
    ) -> InteractiveSimulationStateResponse:
        return ensure_adapter().control_interactive_simulation(request)

    @app.post(
        "/api/v1/simulation/inject",
        response_model=ScenarioInjectionResponse,
        tags=["Interactive Product & Reporting"],
        responses={
            400: {"model": ErrorDetailResponse},
            422: {"model": ErrorDetailResponse},
        },
    )
    def inject_simulation(
        request: ScenarioInjectionRequest,
    ) -> ScenarioInjectionResponse:
        return ensure_adapter().inject_scenario_disturbance(request)

    @app.get(
        "/api/v1/reports/export/{scope}/{fmt}",
        tags=["Interactive Product & Reporting"],
        responses={422: {"model": ErrorDetailResponse}},
    )
    def export_report(scope: ReportScope, fmt: ReportFormat) -> Response:
        result = ensure_adapter().export_report(scope, fmt)
        return Response(
            content=result.content,
            media_type=result.media_type,
            headers={"Content-Disposition": result.content_disposition},
        )

    @app.post(
        "/api/v1/scenarios/run",
        response_model=ScenarioExecutionSummary,
        tags=["Scenario Replay"],
        responses={400: {"model": ErrorDetailResponse}},
    )
    def run_scenario(request: ScenarioRunRequest) -> ScenarioExecutionSummary:
        return ensure_adapter().run_scenario(request)

    @app.get(
        "/api/v1/scenarios/latest-trace",
        response_model=ScenarioTracePayload,
        tags=["Scenario Replay"],
        responses={404: {"model": ErrorDetailResponse}},
    )
    def get_latest_trace() -> ScenarioTracePayload:
        trace = ensure_adapter().get_latest_trace()
        if trace is None:
            raise HTTPException(
                status_code=404, detail="No scenario trace available yet."
            )
        return trace

    return app


def get_app() -> FastAPI:
    """Zero-argument app factory for ``uvicorn --factory`` deployments."""
    return create_app()
