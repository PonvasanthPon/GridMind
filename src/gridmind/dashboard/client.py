"""Typed dual-mode dashboard client (HTTP gateway or embedded adapter).

The dashboard layer uses this client exclusively for every number it renders.
No OpenDSS imports are allowed here: HTTP mode talks to the FastAPI Edge AI
Gateway (and accepts a FastAPI ``TestClient`` as an ``httpx.Client`` transport
for zero-socket integration tests), while embedded mode calls the in-process
:class:`~gridmind.edge_runtime.ecrio_adapter.EcrioAdapterService` directly.
"""

from __future__ import annotations

from typing import Any, Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from gridmind.edge_runtime.ecrio_adapter import (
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
    PluginRegistryEntry,
    ScenarioExecutionSummary,
    ScenarioRunRequest,
    ScenarioTracePayload,
    TopologyAuditRequest,
    TopologyAuditResponse,
)
from gridmind.edge_runtime.offline_store import ConnectivityMode, SyncDrainReport
from gridmind.schemas import (
    DigitalTwinTopologySnapshot,
    EcrioAlertEnvelope,
    EnergyAccountingResponse,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    InjectionType,
    InteractiveSimulationStateResponse,
    NtlCaseListResponse,
    ReportFormat,
    ReportScope,
    ScenarioInjectionRequest,
    ScenarioInjectionResponse,
    SeverityLevel,
    SimulationControlAction,
    SimulationControlRequest,
    SyncStatus,
    TransformerFleetSummary,
    UnifiedDecisionLogResponse,
    UnifiedPlatformHealthSnapshot,
)

ModelT = TypeVar("ModelT", bound=BaseModel)


class DashboardClientError(RuntimeError):
    """Typed error raised for gateway transport or validation failures."""


class DashboardClient:
    """Uniform typed API over HTTP and embedded Ecrio adapter transports."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        http: httpx.Client | None = None,
        owns_http: bool = False,
        adapter: EcrioAdapterService | None = None,
    ) -> None:
        self._base_url = (base_url or "").rstrip("/")
        self._http = http
        self._owns_http = owns_http
        self._adapter = adapter
        self._closed = False

    @classmethod
    def from_http(cls, base_url: str, *, client: httpx.Client | None = None) -> DashboardClient:
        """Create an HTTP client against the FastAPI gateway or a TestClient."""
        if client is not None:
            return cls(base_url=base_url, http=client, owns_http=False)
        http_client = httpx.Client(base_url=base_url.rstrip("/"), timeout=30.0)
        return cls(base_url=base_url, http=http_client, owns_http=True)

    @classmethod
    def from_adapter(cls, adapter: EcrioAdapterService) -> DashboardClient:
        """Create an embedded in-process client over an adapter service."""
        return cls(adapter=adapter)

    @property
    def transport_mode(self) -> str:
        return "embedded" if self._adapter is not None else "http"

    # ----------------------------- transport -------------------------------- #
    def _http_url(self, path: str) -> str:
        if self._http is None:
            raise DashboardClientError("HTTP transport is not configured")
        base = str(self._http.base_url).rstrip("/")
        if base and "://" in base:
            return path
        if self._base_url:
            return f"{self._base_url}{path}"
        return path

    def _http_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, object] | None = None,
    ) -> httpx.Response:
        if self._closed:
            raise DashboardClientError("DashboardClient is closed")
        if self._http is None:
            raise DashboardClientError("HTTP transport is not configured")
        try:
            return self._http.request(
                method,
                self._http_url(path),
                params=params,
                json=json_body,
            )
        except httpx.HTTPError as exc:
            raise DashboardClientError(f"gateway request failed: {exc}") from exc

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        try:
            payload: Any = response.json()
        except ValueError:
            return response.text or f"HTTP {response.status_code}"
        if isinstance(payload, dict):
            detail = payload.get("detail")
            if detail is not None:
                return str(detail)
        return response.text or f"HTTP {response.status_code}"

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code >= 400:
            raise DashboardClientError(
                f"HTTP {response.status_code}: {self._error_detail(response)}"
            )

    def _request_model(
        self,
        method: str,
        path: str,
        model_type: type[ModelT],
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, object] | None = None,
    ) -> ModelT:
        response = self._http_request(
            method, path, params=params, json_body=json_body
        )
        self._raise_for_status(response)
        try:
            payload: Any = response.json()
            return model_type.model_validate(payload)
        except (ValueError, ValidationError) as exc:
            raise DashboardClientError(
                f"invalid {model_type.__name__} payload from gateway: {exc}"
            ) from exc

    def _request_list(
        self,
        path: str,
        model_type: type[ModelT],
        *,
        params: dict[str, str] | None = None,
    ) -> list[ModelT]:
        response = self._http_request("GET", path, params=params)
        self._raise_for_status(response)
        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise DashboardClientError(f"invalid JSON list from gateway: {exc}") from exc
        if not isinstance(payload, list):
            raise DashboardClientError("gateway returned a non-list payload")
        try:
            return [model_type.model_validate(item) for item in payload]
        except ValidationError as exc:
            raise DashboardClientError(
                f"invalid {model_type.__name__} list payload from gateway: {exc}"
            ) from exc

    # ---------------------------- gateway API ------------------------------- #
    def get_heartbeat(self) -> EdgeGatewayHeartbeat:
        if self._adapter is not None:
            return self._adapter.heartbeat()
        return self._request_model("GET", "/health", EdgeGatewayHeartbeat)

    def list_plugins(self) -> list[PluginRegistryEntry]:
        if self._adapter is not None:
            return self._adapter.list_plugins()
        return self._request_list("/api/v1/plugins", PluginRegistryEntry)

    def list_alerts(
        self,
        *,
        feeder_id: str | None = None,
        sync_status: SyncStatus | None = None,
        severity: SeverityLevel | None = None,
        limit: int = 100,
    ) -> list[EcrioAlertEnvelope]:
        if self._adapter is not None:
            return self._adapter.list_alerts(
                feeder_id=feeder_id,
                sync_status=sync_status,
                severity=severity,
                limit=limit,
            )
        params: dict[str, str] = {"limit": str(limit)}
        if feeder_id is not None:
            params["feeder_id"] = feeder_id
        if sync_status is not None:
            params["sync_status"] = sync_status.value
        if severity is not None:
            params["severity"] = severity.value
        return self._request_list("/api/v1/alerts", EcrioAlertEnvelope, params=params)

    def get_mobile_card(self, alert_id: str) -> EcrioMobilePayload:
        if self._adapter is not None:
            return self._adapter.mobile_payload(alert_id)
        return self._request_model(
            "GET", f"/api/v1/alerts/{alert_id}/mobile-card", EcrioMobilePayload
        )

    def get_glass_overlay(self, alert_id: str) -> EcrioGlassPayload:
        if self._adapter is not None:
            return self._adapter.glass_payload(alert_id)
        return self._request_model(
            "GET", f"/api/v1/alerts/{alert_id}/glass-overlay", EcrioGlassPayload
        )

    def acknowledge_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        if self._adapter is not None:
            return self._adapter.acknowledge_alert(alert_id, operator_id, notes)
        return self._request_model(
            "POST",
            f"/api/v1/alerts/{alert_id}/acknowledge",
            EcrioAlertEnvelope,
            json_body={"operator_id": operator_id, "notes": notes},
        )

    def resolve_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        if self._adapter is not None:
            return self._adapter.resolve_alert(alert_id, operator_id, notes)
        return self._request_model(
            "POST",
            f"/api/v1/alerts/{alert_id}/resolve",
            EcrioAlertEnvelope,
            json_body={"operator_id": operator_id, "notes": notes},
        )

    def get_connectivity(self) -> ConnectivityStatusResponse:
        if self._adapter is not None:
            return self._adapter.get_connectivity_status()
        return self._request_model(
            "GET", "/api/v1/connectivity", ConnectivityStatusResponse
        )

    def set_connectivity(
        self, mode: ConnectivityMode, reason: str = "operator_request"
    ) -> ConnectivityStatusResponse:
        if self._adapter is not None:
            return self._adapter.set_connectivity(mode, reason)
        return self._request_model(
            "POST",
            "/api/v1/connectivity",
            ConnectivityStatusResponse,
            json_body={"mode": mode.value, "reason": reason},
        )

    def sync_outbox(self) -> SyncDrainReport:
        if self._adapter is not None:
            return self._adapter.sync_pending()
        return self._request_model(
            "POST", "/api/v1/connectivity/sync", SyncDrainReport
        )

    def list_escalations(
        self, *, alert_id: str | None = None, limit: int = 100
    ) -> list[McpttEscalationTranscript]:
        if self._adapter is not None:
            return self._adapter.list_escalations(alert_id=alert_id, limit=limit)
        params: dict[str, str] = {"limit": str(limit)}
        if alert_id is not None:
            params["alert_id"] = alert_id
        return self._request_list(
            "/api/v1/escalations", McpttEscalationTranscript, params=params
        )

    def run_scenario(
        self,
        scenario_id: str,
        *,
        disconnect_step: int | None = None,
        reconnect_step: int | None = None,
        run_ntl_audit_at_end: bool = True,
    ) -> ScenarioExecutionSummary:
        if self._adapter is not None:
            request = ScenarioRunRequest.model_validate(
                {
                    "scenario_id": scenario_id,
                    "disconnect_step": disconnect_step,
                    "reconnect_step": reconnect_step,
                    "run_ntl_audit_at_end": run_ntl_audit_at_end,
                }
            )
            return self._adapter.run_scenario(request)
        return self._request_model(
            "POST",
            "/api/v1/scenarios/run",
            ScenarioExecutionSummary,
            json_body={
                "scenario_id": scenario_id,
                "disconnect_step": disconnect_step,
                "reconnect_step": reconnect_step,
                "run_ntl_audit_at_end": run_ntl_audit_at_end,
            },
        )

    def get_latest_trace(self) -> ScenarioTracePayload | None:
        if self._adapter is not None:
            return self._adapter.get_latest_trace()
        response = self._http_request("GET", "/api/v1/scenarios/latest-trace")
        if response.status_code == 404:
            return None
        self._raise_for_status(response)
        try:
            payload: Any = response.json()
            return ScenarioTracePayload.model_validate(payload)
        except (ValueError, ValidationError) as exc:
            raise DashboardClientError(
                f"invalid ScenarioTracePayload from gateway: {exc}"
            ) from exc

    # --------------------- interactive product API ------------------------- #
    def get_digital_twin_topology(self) -> DigitalTwinTopologySnapshot:
        if self._adapter is not None:
            return self._adapter.get_digital_twin_topology()
        return self._request_model(
            "GET", "/api/v1/twin/topology", DigitalTwinTopologySnapshot
        )

    def get_twin_topology(self) -> DigitalTwinTopologySnapshot:
        return self.get_digital_twin_topology()

    def get_simulation_state(self) -> InteractiveSimulationStateResponse:
        if self._adapter is not None:
            return self._adapter.get_interactive_simulation_state()
        return self._request_model(
            "GET",
            "/api/v1/simulation/state",
            InteractiveSimulationStateResponse,
        )

    def control_simulation(
        self,
        action: SimulationControlAction,
        *,
        steps: int = 1,
        speed_multiplier: float | None = None,
        feeder_id: str | None = None,
        scenario_id: str | None = None,
    ) -> InteractiveSimulationStateResponse:
        if self._adapter is not None:
            request = SimulationControlRequest.model_validate(
                {
                    "action": action,
                    "steps": steps,
                    "speed_multiplier": speed_multiplier,
                    "feeder_id": feeder_id,
                    "scenario_id": scenario_id,
                }
            )
            return self._adapter.control_interactive_simulation(request)
        body: dict[str, object] = {"action": action, "steps": steps}
        if speed_multiplier is not None:
            body["speed_multiplier"] = speed_multiplier
        if feeder_id is not None:
            body["feeder_id"] = feeder_id
        if scenario_id is not None:
            body["scenario_id"] = scenario_id
        return self._request_model(
            "POST",
            "/api/v1/simulation/control",
            InteractiveSimulationStateResponse,
            json_body=body,
        )

    def inject_scenario_disturbance(
        self,
        injection_type: InjectionType | None = None,
        *,
        request: ScenarioInjectionRequest | None = None,
        target_asset: str | None = None,
        severity: float = 1.0,
        notes: str = "",
        fault_type: Literal["SLG", "LL", "THREE_PHASE"] = "SLG",
        renewable_mode: Literal["CLOUD_DROP", "SURGE"] = "CLOUD_DROP",
    ) -> ScenarioInjectionResponse:
        if request is None:
            if injection_type is None:
                raise DashboardClientError(
                    "inject_scenario_disturbance requires injection_type or request"
                )
            validation_payload: dict[str, object] = {
                "injection_type": injection_type,
                "target_asset": target_asset,
                "severity": severity,
                "notes": notes,
                "fault_type": fault_type,
                "renewable_mode": renewable_mode,
            }
            try:
                validated = ScenarioInjectionRequest.model_validate(
                    validation_payload
                )
            except ValidationError as exc:
                raise DashboardClientError(
                    f"invalid scenario injection request: {exc}"
                ) from exc
        else:
            validated = request
        if self._adapter is not None:
            return self._adapter.inject_scenario_disturbance(validated)
        body = validated.model_dump(mode="json")
        return self._request_model(
            "POST",
            "/api/v1/simulation/inject",
            ScenarioInjectionResponse,
            json_body=body,
        )

    def export_report(self, scope: ReportScope, fmt: ReportFormat) -> bytes:
        if self._adapter is not None:
            result = self._adapter.export_report(scope, fmt)
            return result.content
        response = self._http_request(
            "GET", f"/api/v1/reports/export/{scope}/{fmt}"
        )
        self._raise_for_status(response)
        return response.content

    def download_report(self, scope: ReportScope, fmt: ReportFormat) -> bytes:
        return self.export_report(scope, fmt)

    # ------------------------ unified platform API -------------------------- #
    def get_unified_overview(self) -> UnifiedPlatformHealthSnapshot:
        if self._adapter is not None:
            return self._adapter.get_unified_overview()
        return self._request_model(
            "GET", "/api/v1/unified/overview", UnifiedPlatformHealthSnapshot
        )

    def get_unified_decisions(
        self,
        *,
        loop_code: str | None = None,
        source_module: str = "ALL",
        limit: int = 50,
    ) -> UnifiedDecisionLogResponse:
        if self._adapter is not None:
            return self._adapter.get_unified_decisions(
                loop_code=loop_code,
                source_module=source_module,
                limit=limit,
            )
        params: dict[str, str] = {
            "source_module": source_module,
            "limit": str(limit),
        }
        if loop_code is not None:
            params["loop_code"] = loop_code
        return self._request_model(
            "GET",
            "/api/v1/unified/decisions",
            UnifiedDecisionLogResponse,
            params=params,
        )

    def get_transformer_fleet(self) -> TransformerFleetSummary | None:
        if self._adapter is not None:
            return self._adapter.get_transformer_fleet()
        response = self._http_request("GET", "/api/v1/transformers/fleet")
        if response.status_code == 404:
            return None
        self._raise_for_status(response)
        try:
            payload: Any = response.json()
            return TransformerFleetSummary.model_validate(payload)
        except (ValueError, ValidationError) as exc:
            raise DashboardClientError(
                f"invalid TransformerFleetSummary from gateway: {exc}"
            ) from exc

    # ----------------------- FLISR incident lifecycle ----------------------- #
    def list_flisr_incidents(
        self,
        *,
        status: FlisrIncidentStatus | None = None,
        limit: int = 100,
    ) -> list[FlisrIncidentRecord]:
        if self._adapter is not None:
            return self._adapter.list_flisr_incidents(status=status, limit=limit)
        params: dict[str, str] = {"limit": str(limit)}
        if status is not None:
            params["status"] = status.value
        return self._request_list(
            "/api/v1/flisr/incidents", FlisrIncidentRecord, params=params
        )

    def approve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        if self._adapter is not None:
            return self._adapter.approve_flisr_incident(
                incident_id, operator_id, notes
            )
        return self._request_model(
            "POST",
            f"/api/v1/flisr/incidents/{incident_id}/approve",
            FlisrIncidentRecord,
            json_body={"operator_id": operator_id, "notes": notes},
        )

    def reject_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        if self._adapter is not None:
            return self._adapter.reject_flisr_incident(
                incident_id, operator_id, notes
            )
        return self._request_model(
            "POST",
            f"/api/v1/flisr/incidents/{incident_id}/reject",
            FlisrIncidentRecord,
            json_body={"operator_id": operator_id, "notes": notes},
        )

    def resolve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        if self._adapter is not None:
            return self._adapter.resolve_flisr_incident(
                incident_id, operator_id, notes
            )
        return self._request_model(
            "POST",
            f"/api/v1/flisr/incidents/{incident_id}/resolve",
            FlisrIncidentRecord,
            json_body={"operator_id": operator_id, "notes": notes},
        )

    # --------------------------- microgrid EMS ----------------------------- #
    def get_microgrid_status(self) -> MicrogridStatusResponse:
        if self._adapter is not None:
            return self._adapter.get_microgrid_status()
        return self._request_model(
            "GET", "/api/v1/microgrid/status", MicrogridStatusResponse
        )

    def get_microgrid_schedule(self) -> MicrogridScheduleResponse:
        if self._adapter is not None:
            return self._adapter.get_microgrid_schedule()
        return self._request_model(
            "GET", "/api/v1/microgrid/schedule", MicrogridScheduleResponse
        )

    def set_microgrid_mode(
        self,
        *,
        cloud_connected: bool,
        operator_id: str,
        reason: str = "",
        offline_soc_reserve_pct: float | None = None,
        tariff_override_mode: str | None = None,
        wind_enabled: bool | None = None,
    ) -> MicrogridStatusResponse:
        if self._adapter is not None:
            request = MicrogridModeRequest.model_validate(
                {
                    "cloud_connected": cloud_connected,
                    "operator_id": operator_id,
                    "reason": reason,
                    "offline_soc_reserve_pct": offline_soc_reserve_pct,
                    "tariff_override_mode": tariff_override_mode,
                    "wind_enabled": wind_enabled,
                }
            )
            return self._adapter.set_microgrid_mode(request)
        body: dict[str, object] = {
            "cloud_connected": cloud_connected,
            "operator_id": operator_id,
            "reason": reason,
        }
        if offline_soc_reserve_pct is not None:
            body["offline_soc_reserve_pct"] = offline_soc_reserve_pct
        if tariff_override_mode is not None:
            body["tariff_override_mode"] = tariff_override_mode
        if wind_enabled is not None:
            body["wind_enabled"] = wind_enabled
        return self._request_model(
            "POST",
            "/api/v1/microgrid/mode",
            MicrogridStatusResponse,
            json_body=body,
        )

    # ------------------------ grid monitoring (M4) -------------------------- #
    def get_grid_state(self) -> GridStateMonitoringResponse:
        if self._adapter is not None:
            return self._adapter.get_grid_state()
        return self._request_model(
            "GET", "/api/v1/grid/state", GridStateMonitoringResponse
        )

    def get_grid_observability(
        self,
        *,
        only_violations: bool = False,
        tier: str = "ALL",
    ) -> GridObservabilityResponse:
        if self._adapter is not None:
            validated_tier: Any = tier
            return self._adapter.get_grid_observability(
                only_violations=only_violations, tier=validated_tier
            )
        params: dict[str, str] = {
            "only_violations": "true" if only_violations else "false",
            "tier": tier,
        }
        return self._request_model(
            "GET",
            "/api/v1/grid/observability",
            GridObservabilityResponse,
            params=params,
        )

    def run_topology_audit(
        self,
        *,
        mode: str = "LIVE_CHECK",
        target_bus: str | None = None,
        bias_pu: float = 0.10,
        target_switch: str | None = None,
    ) -> TopologyAuditResponse:
        if self._adapter is not None:
            request = TopologyAuditRequest.model_validate(
                {
                    "mode": mode,
                    "target_bus": target_bus,
                    "bias_pu": bias_pu,
                    "target_switch": target_switch,
                }
            )
            return self._adapter.run_topology_audit(request)
        body: dict[str, object] = {"mode": mode, "bias_pu": bias_pu}
        if target_bus is not None:
            body["target_bus"] = target_bus
        if target_switch is not None:
            body["target_switch"] = target_switch
        return self._request_model(
            "POST",
            "/api/v1/grid/topology/audit",
            TopologyAuditResponse,
            json_body=body,
        )

    # ---------------- energy accounting & NTL cases (M5) ------------------- #
    def get_ntl_accounting(
        self,
        *,
        collection_efficiency_pct: float = 96.5,
        tariff_usd_per_kwh: float = 0.14,
    ) -> EnergyAccountingResponse:
        if self._adapter is not None:
            return self._adapter.get_ntl_accounting(
                collection_efficiency_pct=collection_efficiency_pct,
                tariff_usd_per_kwh=tariff_usd_per_kwh,
            )
        return self._request_model(
            "GET",
            "/api/v1/ntl/accounting",
            EnergyAccountingResponse,
            params={
                "collection_efficiency_pct": str(collection_efficiency_pct),
                "tariff_usd_per_kwh": str(tariff_usd_per_kwh),
            },
        )

    def list_ntl_cases(
        self,
        *,
        root_cause: str = "ALL",
        status: str = "ALL",
        limit: int = 100,
    ) -> NtlCaseListResponse:
        if self._adapter is not None:
            return self._adapter.list_ntl_cases(
                root_cause=root_cause, status=status, limit=limit
            )
        return self._request_model(
            "GET",
            "/api/v1/ntl/cases",
            NtlCaseListResponse,
            params={
                "root_cause": root_cause,
                "status": status,
                "limit": str(limit),
            },
        )

    def dispatch_ntl_case(
        self,
        case_id: str,
        dispatcher_id: str,
        crew_id: str,
        notes: str = "",
    ) -> NtlCaseActionResponse:
        if self._adapter is not None:
            return self._adapter.dispatch_ntl_case(
                case_id, dispatcher_id, crew_id, notes
            )
        return self._request_model(
            "POST",
            f"/api/v1/ntl/cases/{case_id}/dispatch",
            NtlCaseActionResponse,
            json_body={
                "dispatcher_id": dispatcher_id,
                "crew_id": crew_id,
                "notes": notes,
            },
        )

    def close_ntl_case(
        self,
        case_id: str,
        inspector_id: str,
        outcome: str,
        notes: str = "",
    ) -> NtlCaseActionResponse:
        if self._adapter is not None:
            return self._adapter.close_ntl_case(
                case_id, inspector_id, outcome, notes
            )
        return self._request_model(
            "POST",
            f"/api/v1/ntl/cases/{case_id}/close",
            NtlCaseActionResponse,
            json_body={
                "inspector_id": inspector_id,
                "outcome": outcome,
                "notes": notes,
            },
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_http and self._http is not None:
            self._http.close()

    def __enter__(self) -> DashboardClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.close()
