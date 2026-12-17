"""GRIDMIND Part D Stage 1 - Baseline vs. GRIDMIND reproducible benchmarking."""

from gridmind.benchmarks.baseline_controller import (
    BaselineBessConfig,
    BenchmarkConfig,
    BenchmarkSuiteReport,
    ConventionalBaselineController,
    ModuleComparisonRow,
    OfflineResilienceBenchmarkResult,
    ScenarioABenchmarkConfig,
    ScenarioAThermalBenchmarkResult,
    ScenarioBBenchmarkConfig,
    ScenarioBFlisrBenchmarkResult,
    ScenarioCBenchmarkConfig,
    ScenarioCEmsNtlBenchmarkResult,
    StateEstimationBenchmarkConfig,
    StateEstimationBenchmarkResult,
    UnifiedPlatformBenchmarkResult,
    load_benchmark_config,
)

__all__ = [
    "BaselineBessConfig",
    "BenchmarkConfig",
    "BenchmarkSuiteReport",
    "ConventionalBaselineController",
    "ModuleComparisonRow",
    "OfflineResilienceBenchmarkResult",
    "ScenarioABenchmarkConfig",
    "ScenarioAThermalBenchmarkResult",
    "ScenarioBBenchmarkConfig",
    "ScenarioBFlisrBenchmarkResult",
    "ScenarioCBenchmarkConfig",
    "ScenarioCEmsNtlBenchmarkResult",
    "StateEstimationBenchmarkConfig",
    "StateEstimationBenchmarkResult",
    "UnifiedPlatformBenchmarkResult",
    "load_benchmark_config",
]

from gridmind.benchmarks.evaluate import run_benchmark_suite

__all__ = [name for name in __all__ if name != "run_benchmark_suite"] + [
    "run_benchmark_suite"
]
