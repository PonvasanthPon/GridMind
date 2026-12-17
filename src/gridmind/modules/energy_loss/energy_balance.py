"""Module 5A - physics-informed feeder energy-balance reconciler.

For a rolling window of :class:`~gridmind.schemas.telemetry.TelemetryFrame`
snapshots the reconciler computes::

    E_sup     = sum_t (P_sub,t + P_pv,t + P_bess,t) * dt_t
    E_metered = sum_t sum_j E_meter_j,t
    E_tech    = sum_t P_losses,t * dt_t          (live OpenDSS loss telemetry)
    dE_raw    = E_sup - E_metered - E_tech
    dE_NTL    = max(0, dE_raw)
    ntl_pct   = dE_NTL / max(E_sup, 1e-6) * 100

``P_bess,t`` is positive while discharging (matching
``OpenDSSEngine.set_bess_power``), so ``P_sub + P_pv + P_bess`` is exactly the
energy injected into the feeder (gross load + technical losses).  Meter
bypass/tampering therefore shows up one-for-one in ``dE_NTL`` while normal
meter noise averages out to well below the alert threshold.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from gridmind.modules.energy_loss.config import EnergyLossConfig
from gridmind.schemas import TelemetryFrame


@dataclass(frozen=True)
class EnergyBalanceSummary:
    """Energy balance of one reconciliation window."""

    window_start: datetime
    window_end: datetime
    steps: int
    energy_supplied_kwh: float
    energy_metered_kwh: float
    technical_loss_kwh: float
    raw_residual_kwh: float
    unexplained_residual_kwh: float
    ntl_ratio_pct: float
    feeder_alert_triggered: bool
    technical_loss_source: str
    pv_generation_kwh: float = 0.0
    wind_generation_kwh: float = 0.0
    bess_charge_kwh: float = 0.0
    bess_discharge_kwh: float = 0.0
    bess_net_discharge_kwh: float = 0.0
    substation_import_kwh: float = 0.0
    substation_export_kwh: float = 0.0


class EnergyBalanceReconciler:
    """Integrate feeder supply, metered energy and technical losses."""

    def __init__(self, config: EnergyLossConfig) -> None:
        self._config = config

    @property
    def config(self) -> EnergyLossConfig:
        return self._config

    def reconcile(self, frames: Sequence[TelemetryFrame]) -> EnergyBalanceSummary:
        """Reconcile one non-empty window of telemetry frames."""
        if not frames:
            raise ValueError("cannot reconcile an empty telemetry window")
        feeder_ids = {frame.feeder_id for frame in frames}
        if len(feeder_ids) != 1:
            raise ValueError(f"frames must belong to one feeder, got {sorted(feeder_ids)}")

        energy_supplied = 0.0
        energy_metered = 0.0
        e_tech_present = 0.0
        supply_without_losses = 0.0
        pv_generation = 0.0
        wind_generation = 0.0
        bess_charge = 0.0
        bess_discharge = 0.0
        bess_net_discharge = 0.0
        substation_import = 0.0
        substation_export = 0.0

        for frame in frames:
            dt_h = frame.dt_seconds / 3600.0
            if dt_h <= 0.0:
                raise ValueError(f"frame '{frame.frame_id}' has non-positive dt_seconds")
            pv_kw = float(sum(frame.pv_outputs_kw.values()))
            wind_kw = float(sum(frame.wind_outputs_kw.values()))
            bess_kw = float(sum(frame.bess_power_kw.values()))
            p_supply_kw = frame.substation_p_kw + pv_kw + bess_kw
            energy_supplied += p_supply_kw * dt_h
            energy_metered += sum(
                meter.interval_kwh
                for meter in frame.smart_meters.values()
                if meter.observed
            )
            pv_generation += pv_kw * dt_h
            wind_generation += wind_kw * dt_h
            bess_charge += max(0.0, -bess_kw) * dt_h
            bess_discharge += max(0.0, bess_kw) * dt_h
            bess_net_discharge += bess_kw * dt_h
            substation_import += max(0.0, frame.substation_p_kw) * dt_h
            substation_export += max(0.0, -frame.substation_p_kw) * dt_h
            if frame.technical_losses_kw > 0.0:
                e_tech_present += frame.technical_losses_kw * dt_h
            else:
                supply_without_losses += p_supply_kw * dt_h

        if supply_without_losses > 0.0:
            fallback = self._config.energy_balance.technical_loss_fallback_pct / 100.0
            technical_loss = e_tech_present + fallback * supply_without_losses
            source = "mixed" if e_tech_present > 0.0 else "fallback_pct"
        else:
            technical_loss = e_tech_present
            source = "opendss_telemetry"

        raw_residual = energy_supplied - energy_metered - technical_loss
        unexplained = max(0.0, raw_residual)
        ntl_ratio_pct = unexplained / max(energy_supplied, 1e-6) * 100.0
        alert = ntl_ratio_pct > self._config.energy_balance.ntl_alert_threshold_pct

        last = frames[-1]
        return EnergyBalanceSummary(
            window_start=frames[0].timestamp_utc,
            window_end=last.timestamp_utc + timedelta(seconds=last.dt_seconds),
            steps=len(frames),
            energy_supplied_kwh=float(energy_supplied),
            energy_metered_kwh=float(energy_metered),
            technical_loss_kwh=float(technical_loss),
            raw_residual_kwh=float(raw_residual),
            unexplained_residual_kwh=float(unexplained),
            ntl_ratio_pct=float(ntl_ratio_pct),
            feeder_alert_triggered=bool(alert),
            technical_loss_source=source,
            pv_generation_kwh=float(pv_generation),
            wind_generation_kwh=float(wind_generation),
            bess_charge_kwh=float(bess_charge),
            bess_discharge_kwh=float(bess_discharge),
            bess_net_discharge_kwh=float(bess_net_discharge),
            substation_import_kwh=float(substation_import),
            substation_export_kwh=float(substation_export),
        )
