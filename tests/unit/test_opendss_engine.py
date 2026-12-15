"""Unit tests for the authoritative OpenDSS engine (Part A, Stage 2, Phase 1).

Every test drives the official, unmodified EPRI IEEE 13-Node and IEEE 123-Node
feeders.  OpenDSS is a process-global singleton, so each fixture loads its own
engine and no test keeps two circuits alive at once.
"""

import math
import os
import statistics
import time
from collections.abc import Iterator
from pathlib import Path

import opendssdirect as dss
import pytest

from gridmind.simulation import (
    OpenDSSConvergenceError,
    OpenDSSEngine,
    PowerFlowSnapshot,
    load_feeder_config,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ROOT / "configs"
IEEE13_CONFIG = CONFIGS / "feeder_ieee13.yaml"
IEEE123_CONFIG = CONFIGS / "feeder_ieee123.yaml"
IEEE13_MASTER = ROOT / "data" / "feeders" / "ieee13" / "IEEE13Nodeckt.dss"


@pytest.fixture
def ieee13_engine() -> Iterator[OpenDSSEngine]:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    yield engine


@pytest.fixture
def ieee123_engine() -> Iterator[OpenDSSEngine]:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    yield engine


def _solve_official_master(master: Path) -> tuple[float, dict[str, dict[int, float]]]:
    """Compile the untouched master file and return (substation kW, bus pu voltages)."""
    original = Path.cwd()
    try:
        dss.Text.Command("Clear")
        dss.Text.Command(f'Compile "{master.as_posix()}"')
        dss.Solution.Solve()
        assert dss.Solution.Converged()
        total_power = dss.Circuit.TotalPower()
        magnitudes = dss.Circuit.AllBusMagPu()
        node_names = dss.Circuit.AllNodeNames()
    finally:
        os.chdir(original)

    voltages: dict[str, dict[int, float]] = {}
    for index, node_name in enumerate(node_names):
        bus, _, phase = node_name.rpartition(".")
        voltages.setdefault(bus, {})[int(phase)] = float(magnitudes[index])
    return -float(total_power[0]), voltages


def _max_voltage_delta(left: PowerFlowSnapshot, right: PowerFlowSnapshot) -> float:
    return max(
        abs(left.bus_voltages_pu[bus][phase] - right.bus_voltages_pu[bus][phase])
        for bus in left.bus_voltages_pu
        for phase in left.bus_voltages_pu[bus]
    )


# --------------------------------------------------------------------------- #
# Loading, augmentation and convergence
# --------------------------------------------------------------------------- #
def test_ieee13_loads_augments_and_converges(ieee13_engine: OpenDSSEngine) -> None:
    snapshot = ieee13_engine.solve()

    assert snapshot.converged is True
    assert snapshot.feeder_id == "ieee13"
    assert len(snapshot.bus_voltages_pu) == 16
    assert len(snapshot.branch_currents_a) == 12
    assert set(snapshot.switch_states) == {"Line.671692"}
    assert snapshot.switch_states["Line.671692"] is True
    assert snapshot.substation_p_kw > 0.0
    assert snapshot.substation_q_kvar > 0.0
    assert snapshot.total_losses_kw > 0.0
    assert snapshot.active_fault is None
    assert set(snapshot.transformer_metrics) == {"sub", "reg1", "reg2", "reg3", "xfm1"}


def test_ieee123_loads_augments_and_converges(ieee123_engine: OpenDSSEngine) -> None:
    snapshot = ieee123_engine.solve()

    assert snapshot.converged is True
    assert snapshot.feeder_id == "ieee123"
    assert len(snapshot.bus_voltages_pu) == 132
    assert len(snapshot.branch_currents_a) == 126
    assert len(snapshot.switch_states) == 8
    assert snapshot.substation_p_kw > 0.0
    assert len(snapshot.transformer_metrics) == 8


def test_augmented_base_case_matches_official_feeder() -> None:
    """Zero-output DER augmentation must leave the official reference case intact."""
    official_kw, official_voltages = _solve_official_master(IEEE13_MASTER)

    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    snapshot = engine.solve()

    assert snapshot.substation_p_kw == pytest.approx(official_kw, abs=0.5)
    assert set(snapshot.bus_voltages_pu) == set(official_voltages)
    for bus, phases in official_voltages.items():
        for phase, magnitude in phases.items():
            assert snapshot.bus_voltages_pu[bus][phase] == pytest.approx(magnitude, abs=1e-4)


def test_working_directory_is_preserved() -> None:
    before = Path.cwd()
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    assert Path.cwd() == before
    engine.solve()
    assert Path.cwd() == before


def test_operations_require_load() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    with pytest.raises(RuntimeError, match="load"):
        engine.solve()


def test_median_solve_latency_ieee123(ieee123_engine: OpenDSSEngine) -> None:
    samples: list[float] = []
    for step in range(20):
        ieee123_engine.set_load_multiplier(1.0 + 0.02 * (step % 5))
        started = time.perf_counter()
        ieee123_engine.solve()
        samples.append((time.perf_counter() - started) * 1000.0)

    assert len(samples) == 20
    assert statistics.median(samples) < 50.0


def test_snapshot_is_json_round_trippable(ieee13_engine: OpenDSSEngine) -> None:
    snapshot = ieee13_engine.solve()
    payload = snapshot.model_dump_json()
    restored = PowerFlowSnapshot.model_validate_json(payload)

    assert restored.feeder_id == snapshot.feeder_id
    assert restored.substation_p_kw == snapshot.substation_p_kw
    assert restored.bus_voltages_pu == snapshot.bus_voltages_pu
    assert restored.transformer_metrics.keys() == snapshot.transformer_metrics.keys()


def test_transformer_metrics_are_physically_consistent(ieee13_engine: OpenDSSEngine) -> None:
    metrics = ieee13_engine.solve().transformer_metrics["sub"]

    assert metrics.rated_kva == 5000.0
    assert metrics.kva_total > 0.0
    assert metrics.load_factor_k == pytest.approx(metrics.kva_total / metrics.rated_kva)
    assert len(metrics.phase_currents_a) == 3
    assert 0.0 <= metrics.phase_unbalance_pct < 100.0


# --------------------------------------------------------------------------- #
# In-memory controls
# --------------------------------------------------------------------------- #
def test_set_load_multiplier_is_idempotent() -> None:
    once_engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    once_engine.load()
    once_engine.set_load_multiplier(1.2)
    once = once_engine.solve().substation_p_kw

    twice_engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    twice_engine.load()
    twice_engine.set_load_multiplier(1.2)
    twice_engine.set_load_multiplier(1.2)
    twice = twice_engine.solve().substation_p_kw

    assert twice == pytest.approx(once, abs=1e-9)

    base_engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    base_engine.load()
    base = base_engine.solve().substation_p_kw
    assert once > base


def test_set_load_multiplier_targets_named_loads(ieee13_engine: OpenDSSEngine) -> None:
    base = ieee13_engine.solve().substation_p_kw
    ieee13_engine.set_load_multiplier(2.0, ["671"])
    targeted = ieee13_engine.solve().substation_p_kw
    assert targeted > base

    ieee13_engine.reset()
    assert ieee13_engine.solve().substation_p_kw == pytest.approx(base, abs=0.5)


def test_pv_output_shifts_substation_in_the_expected_direction(
    ieee13_engine: OpenDSSEngine,
) -> None:
    base = ieee13_engine.solve().substation_p_kw

    ieee13_engine.set_pv_output("gridmind_pv_671", 200.0)
    with_pv = ieee13_engine.solve().substation_p_kw

    assert with_pv < base
    # 200 kW injected plus the associated loss reduction, but never more than the
    # injected power plus a physically plausible loss change.
    assert 150.0 < base - with_pv < 260.0


def test_bess_charge_and_discharge_shift_substation_in_opposite_directions(
    ieee13_engine: OpenDSSEngine,
) -> None:
    base = ieee13_engine.solve().substation_p_kw

    ieee13_engine.set_bess_power("gridmind_bess_671", 150.0)
    discharging = ieee13_engine.solve().substation_p_kw
    assert discharging < base

    ieee13_engine.set_bess_power("gridmind_bess_671", -150.0)
    charging = ieee13_engine.solve().substation_p_kw
    assert charging > base

    assert 100.0 < base - discharging < 220.0
    assert 100.0 < charging - base < 220.0


def test_switch_toggle_de_energises_downstream_and_reset_restores(
    ieee13_engine: OpenDSSEngine,
) -> None:
    base = ieee13_engine.solve()
    assert base.switch_states["Line.671692"] is True

    ieee13_engine.set_switch_state("Line.671692", closed=False)
    opened = ieee13_engine.solve()

    assert opened.switch_states["Line.671692"] is False
    assert max(opened.bus_voltages_pu["692"].values()) < 0.05
    assert max(opened.bus_voltages_pu["675"].values()) < 0.05
    assert max(base.bus_voltages_pu["692"].values()) > 0.90

    ieee13_engine.reset()
    restored = ieee13_engine.solve()

    assert restored.switch_states["Line.671692"] is True
    assert _max_voltage_delta(base, restored) < 1e-5


def test_sectionalizing_switch_toggle_on_ieee123(ieee123_engine: OpenDSSEngine) -> None:
    base = ieee123_engine.solve()

    ieee123_engine.set_switch_state("Sw5", closed=False)
    opened = ieee123_engine.solve()

    assert opened.switch_states["Line.Sw5"] is False
    assert max(opened.bus_voltages_pu["197"].values()) < 0.05
    assert max(base.bus_voltages_pu["197"].values()) > 0.90


# --------------------------------------------------------------------------- #
# Faults
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fault_type", ["SLG", "LL", "3PH"])
def test_fault_produces_sag_and_current_spike_and_clears_exactly(
    ieee13_engine: OpenDSSEngine, fault_type: str
) -> None:
    base = ieee13_engine.solve()

    ieee13_engine.inject_fault("671", fault_type, r_ohm=0.01)
    faulted = ieee13_engine.solve()

    assert faulted.converged is True
    assert faulted.active_fault is not None
    assert faulted.active_fault["fault_type"] == fault_type
    assert faulted.active_fault["bus"] == "671"

    fault_currents = faulted.active_fault["fault_current_a"]
    assert max(fault_currents) > 1000.0

    for phase in faulted.active_fault["phases"]:
        assert faulted.bus_voltages_pu["671"][phase] < 0.70

    ieee13_engine.clear_fault()
    restored = ieee13_engine.solve()

    assert restored.active_fault is None
    assert _max_voltage_delta(base, restored) < 1e-5


def test_fault_phases_are_configurable(ieee13_engine: OpenDSSEngine) -> None:
    ieee13_engine.inject_fault("671", "SLG", phases=[3], r_ohm=0.05)
    faulted = ieee13_engine.solve()

    assert faulted.active_fault is not None
    assert faulted.active_fault["phases"] == [3]
    assert faulted.bus_voltages_pu["671"][3] < 0.70
    assert faulted.bus_voltages_pu["671"][1] > 0.70


# --------------------------------------------------------------------------- #
# Topology export
# --------------------------------------------------------------------------- #
def test_topology_edges_contain_every_configured_switch(ieee123_engine: OpenDSSEngine) -> None:
    edges = ieee123_engine.get_topology_edges()
    assert edges

    names = {edge.element_name for edge in edges}
    for switch in ieee123_engine.config.switches:
        assert switch.name in names

    switch_edges = [edge for edge in edges if edge.is_switch]
    assert len(switch_edges) == 8
    assert {edge.element_name for edge in switch_edges if edge.normally_open} == {
        "Line.Sw7",
        "Line.Sw8",
    }
    assert all(edge.norm_amps > 0.0 for edge in edges)
    assert {edge.element_type for edge in edges} == {"line", "transformer"}


def test_topology_edges_reflect_switch_state(ieee13_engine: OpenDSSEngine) -> None:
    ieee13_engine.set_switch_state("Line.671692", closed=False)
    edge = next(
        edge
        for edge in ieee13_engine.get_topology_edges()
        if edge.element_name == "Line.671692"
    )
    assert edge.is_switch is True
    assert edge.is_closed is False


# --------------------------------------------------------------------------- #
# Failure modes
# --------------------------------------------------------------------------- #
def test_non_converged_solve_raises(
    ieee13_engine: OpenDSSEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(type(dss.Solution), "Converged", lambda self: False)

    with pytest.raises(OpenDSSConvergenceError) as excinfo:
        ieee13_engine.solve()

    assert excinfo.value.feeder_id == "ieee13"
    assert excinfo.value.step_index == 0
    assert "iterations" in excinfo.value.context
    assert excinfo.value.context["master_dss_path"].endswith("IEEE13Nodeckt.dss")


def test_control_inputs_are_validated(ieee13_engine: OpenDSSEngine) -> None:
    with pytest.raises(ValueError, match="multiplier"):
        ieee13_engine.set_load_multiplier(-1.0)
    with pytest.raises(ValueError, match="multiplier"):
        ieee13_engine.set_load_multiplier(math.nan)
    with pytest.raises(KeyError, match="unknown load"):
        ieee13_engine.set_load_multiplier(1.0, ["does_not_exist"])

    with pytest.raises(KeyError, match="unknown PV"):
        ieee13_engine.set_pv_output("missing_pv", 10.0)
    with pytest.raises(ValueError, match="non-negative"):
        ieee13_engine.set_pv_output("gridmind_pv_671", -1.0)
    with pytest.raises(ValueError, match="nameplate"):
        ieee13_engine.set_pv_output("gridmind_pv_671", 10_000.0)
    with pytest.raises(ValueError, match="power factor"):
        ieee13_engine.set_pv_output("gridmind_pv_671", 10.0, pf=1.5)

    with pytest.raises(KeyError, match="unknown BESS"):
        ieee13_engine.set_bess_power("missing_bess", 10.0)
    with pytest.raises(ValueError, match="inverter rating"):
        ieee13_engine.set_bess_power("gridmind_bess_671", 10_000.0)

    with pytest.raises(KeyError, match="not a configured switch"):
        ieee13_engine.set_switch_state("Line.Sw1", closed=False)

    with pytest.raises(ValueError, match="does not exist"):
        ieee13_engine.inject_fault("no_such_bus", "SLG")
    with pytest.raises(ValueError, match="require"):
        ieee13_engine.inject_fault("671", "SLG", phases=[1, 2])
    with pytest.raises(ValueError, match="resistance"):
        ieee13_engine.inject_fault("671", "SLG", r_ohm=0.0)


def test_feeder_config_rejects_unknown_keys(tmp_path: Path) -> None:
    config_file = tmp_path / "bad.yaml"
    config_file.write_text(
        "feeder_id: bad\nmaster_dss_path: data/feeders/ieee13/IEEE13Nodeckt.dss\n"
        "unexpected_key: 1\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_feeder_config(config_file)


def test_engine_rejects_unknown_switch_in_configuration(tmp_path: Path) -> None:
    config_file = tmp_path / "bad_switch.yaml"
    config_file.write_text(
        "feeder_id: bad\n"
        "master_dss_path: data/feeders/ieee13/IEEE13Nodeckt.dss\n"
        "switches:\n"
        "  - name: Line.Sw99\n"
        "    bus1: '671'\n"
        "    bus2: '692'\n"
        "    phases: [1, 2, 3]\n",
        encoding="utf-8",
    )
    engine = OpenDSSEngine.from_yaml(config_file, project_root=ROOT)
    with pytest.raises(ValueError, match="does not exist"):
        engine.load()
