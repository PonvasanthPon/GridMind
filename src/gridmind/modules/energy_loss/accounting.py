"""Module 5 Pillar 5 - hierarchical DT/feeder energy accounting.

Separates technical losses, commercial / billing gaps, meter calibration drift
and suspected non-technical loss (theft), and builds RDSS / DISCOM KPIs
(``billing_efficiency_pct``, ``collection_efficiency_pct``, ``td_loss_pct``,
``atc_loss_pct``, ``suspected_ntl_pct``, revenue-at-risk) plus per-lateral /
distribution-transformer zone balances from the live feeder topology graph.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from gridmind.edge_runtime.decision_engine import GRIDMIND_NAMESPACE_UUID
from gridmind.modules.energy_loss.energy_balance import EnergyBalanceSummary
from gridmind.schemas import (
    DtZoneEnergyBalance,
    EnergyAccountingWaterfall,
    NtlInspectionCase,
    NtlInspectionStatus,
    NtlInvestigationCandidate,
    NtlRootCauseClass,
)
from gridmind.simulation.opendss_engine import TopologyEdge

_EPS = 1e-6


@dataclass(frozen=True)
class ZoneAssignment:
    """Deterministic mapping from feeder buses/meters to DT/lateral zones."""

    zone_of_bus: Mapping[str, str]
    upstream_transformer_by_zone: Mapping[str, str]
    buses_by_zone: Mapping[str, tuple[str, ...]]
    zone_of_meter: Mapping[str, str]


@dataclass(frozen=True)
class AccountAccountingResolution:
    """Per-account attribution outcome needed for accounting roll-ups."""

    meter_id: str
    root_cause_class: NtlRootCauseClass
    attributed_kwh: float
    commercial_gap_kwh: float = 0.0
    bad_data_guard_applied: bool = False


@dataclass(frozen=True)
class DerAccountingRollup:
    """M3 DER net-flow rollup merged into the feeder RDSS waterfall."""

    pv_generation_kwh: float = 0.0
    wind_generation_kwh: float = 0.0
    bess_charge_kwh: float = 0.0
    bess_discharge_kwh: float = 0.0
    bess_net_discharge_kwh: float = 0.0
    flexible_load_shifted_kwh: float = 0.0
    der_export_kwh: float = 0.0
    sync_applied: bool = False


def _fallback_zone_for_bus(bus_id: str) -> str:
    cleaned = bus_id.strip().lower() or "unknown"
    return f"lateral-{cleaned}"


def build_zone_assignment(
    topology_edges: Sequence[TopologyEdge] | None,
    source_bus: str | None,
    meter_buses: Mapping[str, str],
) -> ZoneAssignment:
    """Group buses/loads into upstream-transformer / lateral zones.

    The feeder graph keeps only closed edges.  Starting from the source bus,
    single-child chains inherit the current zone; every child of a branching
    node starts a new lateral zone named after that child bus.  This cleanly
    localizes load pockets (e.g. IEEE 123 buses 47/48/49) while remaining
    deterministic and independent of OpenDSS runtime ordering.
    """
    zone_of_bus: dict[str, str] = {}
    upstream_by_zone: dict[str, str] = {}
    buses_by_zone: dict[str, list[str]] = defaultdict(list)
    upstream_by_bus: dict[str, str] = {}

    if topology_edges:
        adjacency: dict[str, list[str]] = defaultdict(list)
        edge_type: dict[frozenset[str], str] = {}
        edge_name: dict[frozenset[str], str] = {}
        for edge in topology_edges:
            if not edge.is_closed:
                continue
            bus1 = edge.bus1.strip().lower()
            bus2 = edge.bus2.strip().lower()
            if not bus1 or not bus2 or bus1 == bus2:
                continue
            adjacency[bus1].append(bus2)
            adjacency[bus2].append(bus1)
            edge_type[frozenset((bus1, bus2))] = edge.element_type
            edge_name[frozenset((bus1, bus2))] = edge.element_name.split(".")[-1]
        for node in adjacency:
            adjacency[node] = sorted(set(adjacency[node]))

        if adjacency:
            root = (
                source_bus.strip().lower()
                if source_bus and source_bus.strip().lower() in adjacency
                else None
            )
            if root is None:
                # largest connected component, then lexicographically smallest node
                seen: set[str] = set()
                best_component: list[str] = []
                for node in sorted(adjacency):
                    if node in seen:
                        continue
                    stack = [node]
                    component: list[str] = []
                    while stack:
                        current = stack.pop()
                        if current in seen:
                            continue
                        seen.add(current)
                        component.append(current)
                        stack.extend(adjacency[current])
                    if len(component) > len(best_component):
                        best_component = component
                root = sorted(best_component)[0]

            parent: dict[str, str | None] = {root: None}
            order: list[str] = [root]
            queue: list[str] = [root]
            while queue:
                node = queue.pop(0)
                for neighbor in adjacency[node]:
                    if neighbor in parent:
                        continue
                    parent[neighbor] = node
                    order.append(neighbor)
                    queue.append(neighbor)
            children: dict[str, list[str]] = defaultdict(list)
            for node in order:
                par = parent[node]
                if par is not None:
                    children[par].append(node)
            for node in children:
                children[node] = sorted(children[node])

            root_zone = f"lateral-{root}"
            upstream_by_bus[root] = "SUBSTATION"
            zone_of_bus[root] = root_zone
            upstream_by_zone.setdefault(root_zone, "SUBSTATION")
            buses_by_zone[root_zone].append(root)

            def _assign(node: str, zone: str, upstream: str) -> None:
                zone_of_bus[node] = zone
                upstream_by_bus[node] = upstream
                upstream_by_zone.setdefault(zone, upstream)
                buses_by_zone[zone].append(node)
                kids = children.get(node, [])
                for child in kids:
                    edge_key = frozenset((node, child))
                    is_transformer = edge_type.get(edge_key) == "transformer"
                    child_upstream = (
                        edge_name.get(edge_key, "DT") if is_transformer else upstream
                    )
                    child_zone = (
                        f"lateral-{child}" if len(kids) >= 2 else zone
                    )
                    if is_transformer and len(kids) < 2:
                        child_zone = f"dt-{edge_name.get(edge_key, child)}"
                    _assign(child, child_zone, child_upstream)

            root_kids = children.get(root, [])
            for child in root_kids:
                edge_key = frozenset((root, child))
                is_transformer = edge_type.get(edge_key) == "transformer"
                child_upstream = (
                    edge_name.get(edge_key, "DT") if is_transformer else "SUBSTATION"
                )
                child_zone = (
                    f"lateral-{child}" if len(root_kids) >= 2 else root_zone
                )
                if is_transformer and len(root_kids) < 2:
                    child_zone = f"dt-{edge_name.get(edge_key, child)}"
                _assign(child, child_zone, child_upstream)

    zone_of_meter: dict[str, str] = {}
    for meter_id, raw_bus in sorted(meter_buses.items()):
        bus = raw_bus.strip().lower()
        zone = zone_of_bus.get(bus)
        if zone is None:
            zone = _fallback_zone_for_bus(bus)
            zone_of_bus[bus] = zone
            upstream_by_zone.setdefault(zone, "SUBSTATION")
            buses_by_zone[zone].append(bus)
            upstream_by_bus.setdefault(bus, "SUBSTATION")
        zone_of_meter[meter_id] = zone
    return ZoneAssignment(
        zone_of_bus=dict(zone_of_bus),
        upstream_transformer_by_zone=dict(upstream_by_zone),
        buses_by_zone={key: tuple(sorted(set(value))) for key, value in buses_by_zone.items()},
        zone_of_meter=zone_of_meter,
    )


def recompute_accounting_kpis(
    waterfall: EnergyAccountingWaterfall,
    *,
    collection_efficiency_pct: float | None = None,
    tariff_usd_per_kwh: float | None = None,
) -> EnergyAccountingWaterfall:
    """Recompute collection-efficiency-dependent KPIs without changing energy."""
    supplied = max(0.0, float(waterfall.energy_supplied_kwh))
    metered = max(0.0, float(waterfall.energy_metered_kwh))
    billed = max(0.0, float(waterfall.energy_billed_kwh))
    collection = (
        float(collection_efficiency_pct)
        if collection_efficiency_pct is not None
        else float(waterfall.collection_efficiency_pct)
    )
    tariff = (
        float(tariff_usd_per_kwh)
        if tariff_usd_per_kwh is not None
        else float(waterfall.tariff_usd_per_kwh)
    )
    if supplied > _EPS:
        billing_eff = 100.0 * billed / max(supplied, _EPS)
        td_loss_pct = max(0.0, min(100.0, 100.0 * (1.0 - metered / supplied)))
        atc_loss_pct = max(
            0.0, min(100.0, 100.0 * (1.0 - (billing_eff / 100.0) * (collection / 100.0)))
        )
        suspected_ntl_pct = max(
            0.0,
            min(
                100.0,
                100.0
                * float(waterfall.attributed_suspected_ntl_kwh)
                / supplied,
            ),
        )
    else:
        billing_eff = 0.0
        td_loss_pct = 0.0
        atc_loss_pct = 0.0
        suspected_ntl_pct = 0.0
    revenue = max(0.0, float(waterfall.attributed_suspected_ntl_kwh) * tariff)
    return waterfall.model_copy(
        update={
            "billing_efficiency_pct": float(billing_eff),
            "collection_efficiency_pct": float(collection),
            "td_loss_pct": float(td_loss_pct),
            "atc_loss_pct": float(atc_loss_pct),
            "suspected_ntl_pct": float(suspected_ntl_pct),
            "estimated_revenue_at_risk_usd": float(revenue),
            "tariff_usd_per_kwh": float(tariff),
        }
    )


def reprice_dt_zones(
    zones: Sequence[DtZoneEnergyBalance],
    tariff_usd_per_kwh: float,
    collection_efficiency_pct: float | None = None,
) -> tuple[DtZoneEnergyBalance, ...]:
    """Recompute DT-zone revenue-at-risk / AT&C KPIs at requested tariff."""
    updated: list[DtZoneEnergyBalance] = []
    for zone in zones:
        collection = (
            float(collection_efficiency_pct)
            if collection_efficiency_pct is not None
            else float(zone.collection_efficiency_pct)
        )
        if zone.energy_supplied_kwh > _EPS:
            billing_eff = 100.0 * zone.energy_billed_kwh / zone.energy_supplied_kwh
            atc = max(
                0.0,
                min(
                    100.0,
                    100.0
                    * (
                        1.0
                        - (billing_eff / 100.0)
                        * (collection / 100.0)
                    ),
                ),
            )
        else:
            billing_eff = 0.0
            atc = 0.0
        updated.append(
            zone.model_copy(
                update={
                    "estimated_revenue_at_risk_usd": float(
                        max(
                            0.0,
                            zone.attributed_suspected_ntl_kwh
                            * tariff_usd_per_kwh,
                        )
                    ),
                    "tariff_usd_per_kwh": float(tariff_usd_per_kwh),
                    "collection_efficiency_pct": float(collection),
                    "billing_efficiency_pct": float(billing_eff),
                    "atc_loss_pct": float(atc),
                }
            )
        )
    return tuple(updated)


def build_energy_accounting(
    *,
    feeder_id: str,
    balance: EnergyBalanceSummary,
    zone_assignment: ZoneAssignment,
    measured_kwh: Mapping[str, float],
    expected_kwh: Mapping[str, float],
    meter_buses: Mapping[str, str],
    resolutions: Sequence[AccountAccountingResolution],
    collection_efficiency_pct: float,
    tariff_usd_per_kwh: float,
    der: DerAccountingRollup | None = None,
) -> tuple[EnergyAccountingWaterfall, tuple[DtZoneEnergyBalance, ...]]:
    """Build the feeder waterfall and reconciled DT/lateral-zone balances."""
    water = max(_EPS, float(balance.energy_supplied_kwh))
    total_expected = max(_EPS, float(sum(expected_kwh.values())))

    resolution_by_meter = {item.meter_id: item for item in resolutions}
    commercial_gap_total = 0.0
    attributed_drift_total = 0.0
    attributed_ntl_total = 0.0
    for meter_id, measured in measured_kwh.items():
        resolution = resolution_by_meter.get(meter_id)
        if resolution is None:
            continue
        if resolution.root_cause_class is NtlRootCauseClass.METER_DRIFT:
            attributed_drift_total += max(0.0, resolution.attributed_kwh)
        elif (
            resolution.root_cause_class
            is NtlRootCauseClass.SUSPECTED_NTL_THEFT
        ):
            attributed_ntl_total += max(0.0, resolution.attributed_kwh)
        commercial_gap_total += max(
            0.0, min(max(0.0, measured), resolution.commercial_gap_kwh)
        )
    metered_total = max(0.0, float(balance.energy_metered_kwh))
    commercial_gap_total = min(commercial_gap_total, metered_total)
    billed_total = max(0.0, metered_total - commercial_gap_total)
    residual_total = max(0.0, float(balance.unexplained_residual_kwh))
    technical_total = max(0.0, float(balance.technical_loss_kwh))
    der_rollup = der if der is not None else DerAccountingRollup()

    waterfall = EnergyAccountingWaterfall(
        feeder_id=feeder_id,
        window_start_utc=balance.window_start,
        window_end_utc=balance.window_end,
        energy_supplied_kwh=max(0.0, float(balance.energy_supplied_kwh)),
        technical_loss_kwh=technical_total,
        technical_loss_pct=max(
            0.0, min(100.0, 100.0 * technical_total / water)
        ),
        energy_metered_kwh=metered_total,
        energy_billed_kwh=billed_total,
        residual_unaccounted_kwh=residual_total,
        commercial_billing_gap_kwh=commercial_gap_total,
        attributed_meter_drift_kwh=attributed_drift_total,
        attributed_suspected_ntl_kwh=attributed_ntl_total,
        billing_efficiency_pct=0.0,
        collection_efficiency_pct=collection_efficiency_pct,
        td_loss_pct=0.0,
        atc_loss_pct=0.0,
        suspected_ntl_pct=0.0,
        estimated_revenue_at_risk_usd=0.0,
        tariff_usd_per_kwh=tariff_usd_per_kwh,
        der_pv_generation_kwh=max(0.0, float(der_rollup.pv_generation_kwh)),
        der_wind_generation_kwh=max(0.0, float(der_rollup.wind_generation_kwh)),
        bess_charge_kwh=max(0.0, float(der_rollup.bess_charge_kwh)),
        bess_discharge_kwh=max(0.0, float(der_rollup.bess_discharge_kwh)),
        bess_net_discharge_kwh=float(der_rollup.bess_net_discharge_kwh),
        flexible_load_shifted_kwh=max(0.0, float(der_rollup.flexible_load_shifted_kwh)),
        der_export_kwh=max(0.0, float(der_rollup.der_export_kwh)),
        der_accounting_sync_applied=bool(der_rollup.sync_applied),
    )
    waterfall = recompute_accounting_kpis(
        waterfall,
        collection_efficiency_pct=collection_efficiency_pct,
        tariff_usd_per_kwh=tariff_usd_per_kwh,
    )

    # ------------------------- DT / lateral zones -------------------------- #
    all_zones: set[str] = set(zone_assignment.zone_of_meter.values())
    zone_meters: dict[str, list[str]] = defaultdict(list)
    for meter_id, zone in zone_assignment.zone_of_meter.items():
        zone_meters[zone].append(meter_id)

    zone_expected: dict[str, float] = defaultdict(float)
    zone_metered: dict[str, float] = defaultdict(float)
    zone_evidence: dict[str, float] = defaultdict(float)
    zone_gap: dict[str, float] = defaultdict(float)
    zone_drift: dict[str, float] = defaultdict(float)
    zone_ntl: dict[str, float] = defaultdict(float)
    for meter_id, measured in measured_kwh.items():
        zone = zone_assignment.zone_of_meter.get(
            meter_id,
            _fallback_zone_for_bus(meter_buses.get(meter_id, "")),
        )
        all_zones.add(zone)
        zone_metered[zone] += max(0.0, float(measured))
        zone_expected[zone] += max(0.0, float(expected_kwh.get(meter_id, 0.0)))
        resolution = resolution_by_meter.get(meter_id)
        if resolution is not None:
            zone_evidence[zone] += max(0.0, resolution.attributed_kwh)
            clamped_gap = max(
                0.0, min(max(0.0, float(measured)), resolution.commercial_gap_kwh)
            )
            zone_gap[zone] += clamped_gap
            if resolution.root_cause_class is NtlRootCauseClass.METER_DRIFT:
                zone_drift[zone] += max(0.0, resolution.attributed_kwh)
            elif (
                resolution.root_cause_class
                is NtlRootCauseClass.SUSPECTED_NTL_THEFT
            ):
                zone_ntl[zone] += max(0.0, resolution.attributed_kwh)
    total_evidence = sum(zone_evidence.values())
    for zone in all_zones:
        if zone not in zone_expected:
            zone_expected[zone] = 0.0

    zones: list[DtZoneEnergyBalance] = []
    for zone in sorted(all_zones):
        expected_zone = max(0.0, zone_expected.get(zone, 0.0))
        supplied_share = (
            expected_zone / total_expected
            if total_expected > _EPS
            else (zone_metered.get(zone, 0.0) / max(metered_total, _EPS))
        )
        tech_zone = technical_total * supplied_share
        if total_evidence > _EPS:
            residual_zone = residual_total * zone_evidence.get(zone, 0.0) / total_evidence
        else:
            residual_zone = residual_total * supplied_share
        metered_zone = max(0.0, zone_metered.get(zone, 0.0))
        gap_zone = min(metered_zone, max(0.0, zone_gap.get(zone, 0.0)))
        billed_zone = max(0.0, metered_zone - gap_zone)
        supplied_zone = metered_zone + tech_zone + residual_zone
        ntl_zone = max(0.0, zone_ntl.get(zone, 0.0))
        zone_water = max(supplied_zone, _EPS)
        zone_billing_eff = max(
            0.0, min(100.0, 100.0 * billed_zone / zone_water)
        )
        zone_tech_pct = max(0.0, min(100.0, 100.0 * tech_zone / zone_water))
        zone_td_pct = max(
            0.0, min(100.0, 100.0 * (1.0 - metered_zone / zone_water))
        )
        zone_atc = max(
            0.0,
            min(
                100.0,
                100.0
                * (
                    1.0
                    - (zone_billing_eff / 100.0)
                    * (collection_efficiency_pct / 100.0)
                ),
            ),
        )
        zones.append(
            DtZoneEnergyBalance(
                zone_id=zone,
                upstream_transformer_id=zone_assignment.upstream_transformer_by_zone.get(
                    zone, "SUBSTATION"
                ),
                bus_ids=zone_assignment.buses_by_zone.get(zone, ()),
                meter_ids=tuple(sorted(zone_meters.get(zone, []))),
                meter_count=len(zone_meters.get(zone, [])),
                energy_supplied_kwh=float(supplied_zone),
                technical_loss_kwh=float(tech_zone),
                technical_loss_pct=float(zone_tech_pct),
                energy_metered_kwh=float(metered_zone),
                energy_billed_kwh=float(billed_zone),
                residual_unaccounted_kwh=float(residual_zone),
                commercial_billing_gap_kwh=float(gap_zone),
                attributed_meter_drift_kwh=float(zone_drift.get(zone, 0.0)),
                attributed_suspected_ntl_kwh=float(ntl_zone),
                billing_efficiency_pct=float(zone_billing_eff),
                collection_efficiency_pct=float(collection_efficiency_pct),
                td_loss_pct=float(zone_td_pct),
                atc_loss_pct=float(zone_atc),
                suspected_ntl_pct=float(
                    max(0.0, min(100.0, 100.0 * ntl_zone / zone_water))
                ),
                estimated_revenue_at_risk_usd=float(ntl_zone * tariff_usd_per_kwh),
                tariff_usd_per_kwh=float(tariff_usd_per_kwh),
            )
        )
    return waterfall, tuple(zones)


def deterministic_ntl_case_id(
    feeder_id: str, meter_id: str, root_cause_class: NtlRootCauseClass | str
) -> str:
    """Deterministic UUIDv5 id keyed on (feeder, meter, root cause)."""
    class_value = (
        root_cause_class.value
        if isinstance(root_cause_class, NtlRootCauseClass)
        else str(root_cause_class)
    )
    key = f"ntl_inspection_case|{feeder_id}|{meter_id}|{class_value}"
    return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))


def build_inspection_case(
    candidate: NtlInvestigationCandidate,
    *,
    feeder_id: str,
    created_at_utc: datetime | None = None,
) -> NtlInspectionCase:
    """Convert one prioritized candidate into a durable inspection case."""
    from gridmind.schemas import utc_now

    now = created_at_utc if created_at_utc is not None else utc_now()
    case_id = deterministic_ntl_case_id(
        feeder_id, candidate.meter_id, candidate.root_cause_class
    )
    return NtlInspectionCase(
        case_id=case_id,
        feeder_id=feeder_id,
        meter_id=candidate.meter_id,
        bus_id=candidate.bus_id,
        dt_zone_id=candidate.dt_zone_id,
        root_cause_class=candidate.root_cause_class,
        priority_score=candidate.priority_score,
        class_probabilities=dict(candidate.class_probabilities),
        attributed_kwh=candidate.attributed_kwh,
        estimated_revenue_at_risk_usd=candidate.estimated_revenue_at_risk_usd,
        recommended_team=candidate.recommended_team,
        recommended_action=candidate.recommended_action,
        status=NtlInspectionStatus.OPEN_FOR_INVESTIGATION,
        plugin_id=candidate.plugin_id,
        auto_disconnect=False,
        created_at_utc=now,
        updated_at_utc=now,
        evidence=dict(candidate.evidence),
    )
