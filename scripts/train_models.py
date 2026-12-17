#!/usr/bin/env python3
"""Train and export GRIDMIND Module 3 forecast ONNX plugins.

Usage:
    .venv/bin/python scripts/train_models.py --plugin microgrid_renewable_forecast

The microgrid plugin is the 6th edge ONNX plugin (solar + wind + load horizon).
The legacy ``pv_load_forecast`` plugin can also be reproduced on demand; its
committed artefact remains untouched unless explicitly requested.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from gridmind.modules.energy_loss.config import load_energy_loss_config
from gridmind.modules.energy_loss.root_cause_classifier import (
    train_and_export_ntl_root_cause_classifier,
)
from gridmind.modules.renewable_ems.forecaster import (
    train_and_export_forecaster,
)
from gridmind.modules.renewable_ems.microgrid_forecaster import (
    MICROGRID_FORECAST_PLUGIN_ID,
    train_and_export_microgrid_forecaster,
)
from gridmind.modules.state_estimation import (
    train_and_export_grid_anomaly_detector,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plugin",
        choices=[
            MICROGRID_FORECAST_PLUGIN_ID,
            "grid_anomaly_detector",
            "ntl_root_cause_classifier",
            "pv_load_forecast",
            "all",
        ],
        default=MICROGRID_FORECAST_PLUGIN_ID,
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "models",
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--days", type=int, default=None)
    args = parser.parse_args(argv)

    if args.plugin in (MICROGRID_FORECAST_PLUGIN_ID, "all"):
        microgrid_metrics = train_and_export_microgrid_forecaster(
            args.output_dir,
            seed=args.seed if args.seed is not None else 20260401,
            days=args.days if args.days is not None else 60,
        )
        print(
            f"{MICROGRID_FORECAST_PLUGIN_ID}: manifest={microgrid_metrics.manifest_path} "
            f"pv_r2={microgrid_metrics.pv_r2:.4f} "
            f"wind_r2={microgrid_metrics.wind_r2:.4f} "
            f"load_r2={microgrid_metrics.load_r2:.4f} "
            f"parity={microgrid_metrics.onnx_max_abs_diff:.2e} "
            f"p50={microgrid_metrics.p50_latency_ms:.4f}ms "
            f"p95={microgrid_metrics.p95_latency_ms:.4f}ms"
        )
    if args.plugin in ("grid_anomaly_detector", "all"):
        anomaly_metrics = train_and_export_grid_anomaly_detector(
            args.output_dir,
            seed=args.seed if args.seed is not None else 20260401,
            samples_per_class=600,
        )
        print(
            f"grid_anomaly_detector: manifest={anomaly_metrics.manifest_path} "
            f"macro_f1={anomaly_metrics.macro_f1:.4f} "
            f"min_recall={anomaly_metrics.min_class_recall:.4f} "
            f"parity={anomaly_metrics.onnx_parity_max_abs_diff:.2e} "
            f"p50={anomaly_metrics.p50_latency_ms:.4f}ms "
            f"p95={anomaly_metrics.p95_latency_ms:.4f}ms"
        )
    if args.plugin in ("ntl_root_cause_classifier", "all"):
        loss_config = load_energy_loss_config(PROJECT_ROOT / "configs" / "energy_loss.yaml")
        root_cause_metrics = train_and_export_ntl_root_cause_classifier(
            args.output_dir,
            config=loss_config,
            seed=args.seed if args.seed is not None else 20260401,
            samples_per_class=600,
            project_root=PROJECT_ROOT,
        )
        print(
            f"ntl_root_cause_classifier: manifest={root_cause_metrics.manifest_path} "
            f"macro_f1={root_cause_metrics.macro_f1:.4f} "
            f"min_recall={root_cause_metrics.min_class_recall:.4f} "
            f"parity={root_cause_metrics.onnx_parity_max_abs_diff:.2e} "
            f"p50={root_cause_metrics.p50_latency_ms:.4f}ms "
            f"p95={root_cause_metrics.p95_latency_ms:.4f}ms"
        )
    if args.plugin in ("pv_load_forecast", "all"):
        legacy_metrics = train_and_export_forecaster(
            args.output_dir,
            seed=args.seed if args.seed is not None else 20260301,
            days=args.days if args.days is not None else 90,
        )
        print(
            f"pv_load_forecast: manifest={legacy_metrics.manifest_path} "
            f"parity={legacy_metrics.onnx_max_abs_diff:.2e}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
