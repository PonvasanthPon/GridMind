"""Authoritative three-phase unbalanced OpenDSS simulation engine for GRIDMIND.

The engine compiles an **unmodified** official EPRI IEEE test feeder, augments it
in memory with YAML-declared DER/BESS elements, and exposes an ``idx``-cached
snapshot API plus in-memory fault/switching controls.

Design rules enforced here:

* OpenDSS is the sole power-flow solver; nothing in this package re-implements
  network physics.
* Every ``Compile`` runs inside :meth:`OpenDSSEngine._preserve_cwd` because
  OpenDSS rewrites the process working directory to the compiled file's folder.
* Hot loops iterate integer element indices (``dss.Lines.Idx(i)``) against caches
  built once at :meth:`OpenDSSEngine.load`, never repeated string lookups.
* Zero silent failures: a non-converged solve raises
  :class:`OpenDSSConvergenceError`; unknown buses, switches, PV and BESS names
  raise immediately.

Sign conventions
----------------
``PowerFlowSnapshot.substation_p_kw`` / ``substation_q_kvar`` are **positive when
the substation supplies the feeder**.  OpenDSS reports ``Circuit.TotalPower()``
with the opposite sign (negative = net injection into the circuit), so the
engine normalises with ``supplied = -TotalPower``.  Losses are converted from the
native W/var to kW/kvar.
"""

import math
import os
import random
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import opendssdirect as dss
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

FaultType = Literal["SLG", "LL", "3PH"]

_FAULT_ELEMENT = "Fault.gridmind_fault"
_VALID_PHASES = frozenset({1, 2, 3})
_DEFAULT_FAULT_PHASES: dict[str, list[int]] = {
    "SLG": [1],
    "LL": [1, 2],
    "3PH": [1, 2, 3],
}


# --------------------------------------------------------------------------- #
# Configuration schema (Pydantic v2)
# --------------------------------------------------------------------------- #
class VoltageLimits(BaseModel):
    """ANSI C84.1 style per-unit voltage limits for the feeder."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    normal_min: float = 0.95
    normal_max: float = 1.05
    emergency_min: float = 0.90
    emergency_max: float = 1.10

    @field_validator("normal_max")
    @classmethod
    def _check_normal_band(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("normal_max must be positive")
        return value

    def model_post_init(self, __context: Any) -> None:
        if not self.emergency_min <= self.normal_min < self.normal_max <= self.emergency_max:
            raise ValueError(
                "voltage limits must satisfy "
                "emergency_min <= normal_min < normal_max <= emergency_max"
            )


class PVUnitConfig(BaseModel):
    """A rooftop/distributed PV generator injected in memory after compile."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    bus: str
    phases: list[int]
    kv: float
    rated_kw: float
    base_kw: float = 0.0
    pf: float = 1.0
    connection: Literal["wye", "delta"] = "wye"

    @field_validator("phases")
    @classmethod
    def _check_phases(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("phases must not be empty")
        if len(set(value)) != len(value):
            raise ValueError("phases must not contain duplicates")
        invalid = [phase for phase in value if phase not in _VALID_PHASES]
        if invalid:
            raise ValueError(f"invalid phase numbers: {invalid}")
        return value

    @field_validator("rated_kw")
    @classmethod
    def _check_rated_kw(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("rated_kw must be positive")
        return value

    @field_validator("pf")
    @classmethod
    def _check_pf(cls, value: float) -> float:
        if not 0.0 < value <= 1.0:
            raise ValueError("pf must be in (0, 1]")
        return value

    def model_post_init(self, __context: Any) -> None:
        if not 0.0 <= self.base_kw <= self.rated_kw:
            raise ValueError("base_kw must lie within [0, rated_kw]")


class BESSUnitConfig(BaseModel):
    """A controllable battery unit (modelled as a signed-PQ DSS generator)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    bus: str
    phases: list[int]
    kv: float
    max_kw: float
    energy_kwh: float
    base_kw: float = 0.0
    connection: Literal["wye", "delta"] = "wye"

    @field_validator("phases")
    @classmethod
    def _check_phases(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("phases must not be empty")
        if len(set(value)) != len(value):
            raise ValueError("phases must not contain duplicates")
        invalid = [phase for phase in value if phase not in _VALID_PHASES]
        if invalid:
            raise ValueError(f"invalid phase numbers: {invalid}")
        return value

    @field_validator("max_kw", "energy_kwh")
    @classmethod
    def _check_positive(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("max_kw and energy_kwh must be positive")
        return value

    def model_post_init(self, __context: Any) -> None:
        if abs(self.base_kw) > self.max_kw:
            raise ValueError("|base_kw| must not exceed max_kw")


class SwitchConfig(BaseModel):
    """An existing switch element declared in the official master file.

    ``name`` is the full DSS element name exactly as it appears in the ``.dss``
    file (for example ``Line.Sw1``).  ``normally_open`` records upstream intent;
    the IEEE 123 file models tie switches as a short line to a dangling
    ``*_OPEN`` bus, so their DSS element state stays "closed" while the tie is
    electrically open.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    bus1: str
    bus2: str
    phases: list[int]
    normally_open: bool = False

    @field_validator("phases")
    @classmethod
    def _check_phases(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("phases must not be empty")
        invalid = [phase for phase in value if phase not in _VALID_PHASES]
        if invalid:
            raise ValueError(f"invalid phase numbers: {invalid}")
        return value


class FeederConfig(BaseModel):
    """Top-level YAML schema for a GRIDMIND feeder."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    feeder_id: str
    master_dss_path: str
    base_frequency_hz: float = 60.0
    voltage_limits_pu: VoltageLimits = Field(default_factory=VoltageLimits)
    default_seed: int = 0
    pv_units: list[PVUnitConfig] = Field(default_factory=list)
    bess_units: list[BESSUnitConfig] = Field(default_factory=list)
    switches: list[SwitchConfig] = Field(default_factory=list)

    @field_validator("base_frequency_hz")
    @classmethod
    def _check_frequency(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("base_frequency_hz must be positive")
        return value

    def model_post_init(self, __context: Any) -> None:
        names = [unit.name.lower() for unit in self.pv_units] + [
            unit.name.lower() for unit in self.bess_units
        ]
        if len(set(names)) != len(names):
            raise ValueError("DER/BESS element names must be unique")
        switch_names = [switch.name.lower() for switch in self.switches]
        if len(set(switch_names)) != len(switch_names):
            raise ValueError("switch names must be unique")


def load_feeder_config(config_path: str | Path) -> FeederConfig:
    """Load and validate a feeder YAML configuration file."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"feeder configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"feeder configuration must be a mapping: {path}")
    return FeederConfig.model_validate(raw)


# --------------------------------------------------------------------------- #
# Errors and snapshot models
# --------------------------------------------------------------------------- #
class OpenDSSConvergenceError(RuntimeError):
    """Raised when an OpenDSS power-flow solve fails to converge."""

    def __init__(
        self,
        feeder_id: str,
        step_index: int,
        message: str = "OpenDSS power flow did not converge",
        context: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{message} (feeder_id={feeder_id}, step_index={step_index})")
        self.feeder_id = feeder_id
        self.step_index = step_index
        self.context: dict[str, Any] = dict(context or {})


class TransformerElectricalState(BaseModel):
    """Electrical loading of one DSS transformer element.

    ``kva_total`` / ``kw_total`` / ``kvar_total`` describe the **most-loaded
    winding** (the winding that governs thermal loading); ``rated_kva`` is the
    winding-1 nameplate rating, so ``load_factor_k = kva_total / rated_kva``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kva_total: float
    kw_total: float
    kvar_total: float
    rated_kva: float
    load_factor_k: float
    phase_currents_a: list[float]
    phase_unbalance_pct: float
    neg_seq_ratio: float = 0.0
    neutral_current_a: float = 0.0


class PowerFlowSnapshot(BaseModel):
    """Immutable, JSON-serialisable view of one converged power-flow solution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    feeder_id: str
    step_index: int
    converged: bool
    solve_time_ms: float
    snapshot_build_ms: float
    substation_p_kw: float
    substation_q_kvar: float
    total_losses_kw: float
    total_losses_kvar: float
    bus_voltages_pu: dict[str, dict[int, float]]
    bus_voltage_angles_deg: dict[str, dict[int, float]]
    branch_currents_a: dict[str, list[float]]
    branch_powers_kw: dict[str, list[float]] = Field(default_factory=dict)
    transformer_metrics: dict[str, TransformerElectricalState]
    switch_states: dict[str, bool]
    active_fault: dict[str, Any] | None = None


class TopologyEdge(BaseModel):
    """One bus-to-bus branch edge for NetworkX graph construction (Part B)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    element_name: str
    element_type: Literal["line", "transformer"]
    bus1: str
    bus2: str
    phases: list[int]
    is_switch: bool
    is_closed: bool
    norm_amps: float
    normally_open: bool = False


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
def _strip_nodes(bus_spec: str) -> str:
    """Return the bare bus name from a DSS bus specification such as ``54.1``."""
    return bus_spec.split(".", 1)[0]


def _bus_nodes_from_spec(bus_spec: str, phase_count: int) -> list[int]:
    """Return phase nodes from a DSS bus spec such as ``151.1.2.3``.

    Used for in-memory tie lines whose ``NodeOrder`` OpenDSS only initialises
    after the next solve.
    """
    explicit = [int(part) for part in bus_spec.split(".")[1:] if part.isdigit()]
    if explicit:
        return explicit[:phase_count]
    return list(range(1, phase_count + 1))


class OpenDSSEngine:
    """Cached, three-phase unbalanced OpenDSS engine with in-memory controls."""

    def __init__(self, config: FeederConfig, *, project_root: Path | None = None) -> None:
        self._config = config
        self._project_root = (project_root or Path(__file__).resolve().parents[3]).resolve()
        self._master_path = (self._project_root / config.master_dss_path).resolve()
        if not self._master_path.is_file():
            raise FileNotFoundError(f"OpenDSS master file not found: {self._master_path}")

        self._rng = random.Random(config.default_seed)
        self._loaded = False
        self._step_index = 0

        # --- caches rebuilt by load() ---
        self._bus_names: list[str] = []
        self._bus_nodes: dict[str, set[int]] = {}
        self._source_bus: str = ""
        self._node_groups: list[tuple[str, list[tuple[int, int]]]] = []
        self._line_names: list[str] = []
        self._line_idx: dict[str, int] = {}
        self._line_phase_counts: list[int] = []
        self._transformer_names: list[str] = []
        self._transformer_idx: dict[str, int] = {}
        self._transformer_rated_kva: dict[str, float] = {}
        self._transformer_windings: list[int] = []
        self._transformer_phase_counts: list[int] = []
        self._load_names: list[str] = []
        self._load_idx: dict[str, int] = {}
        self._load_base_kw: dict[str, float] = {}
        self._load_base_kvar: dict[str, float] = {}
        self._generator_idx: dict[str, int] = {}
        self._pv_by_name: dict[str, PVUnitConfig] = {}
        self._bess_by_name: dict[str, BESSUnitConfig] = {}
        self._runtime_generators: dict[str, str] = {}
        self._switch_by_key: dict[str, SwitchConfig] = {}
        self._switch_short: dict[str, str] = {}
        self._switch_base_closed: dict[str, bool] = {}
        self._base_taps: dict[str, list[float]] = {}
        self._fault_created = False
        self._active_fault: dict[str, Any] | None = None
        self._pre_fault_taps: dict[str, list[float]] | None = None

    # ----------------------------- construction ---------------------------- #
    @classmethod
    def from_yaml(
        cls, config_path: str | Path, *, project_root: Path | None = None
    ) -> "OpenDSSEngine":
        """Build an engine from a feeder YAML file (project root inferred from it)."""
        path = Path(config_path).resolve()
        config = load_feeder_config(path)
        root = project_root if project_root is not None else path.parents[1]
        return cls(config, project_root=root)

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> FeederConfig:
        return self._config

    @property
    def feeder_id(self) -> str:
        return self._config.feeder_id

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def rng(self) -> random.Random:
        """Deterministic RNG seeded from ``FeederConfig.default_seed``."""
        return self._rng

    @property
    def bus_names(self) -> tuple[str, ...]:
        return tuple(self._bus_names)

    @property
    def line_names(self) -> tuple[str, ...]:
        return tuple(self._line_names)

    @property
    def transformer_names(self) -> tuple[str, ...]:
        return tuple(self._transformer_names)

    @property
    def transformer_rated_kva(self) -> dict[str, float]:
        return dict(self._transformer_rated_kva)

    @property
    def load_names(self) -> tuple[str, ...]:
        return tuple(self._load_names)

    @property
    def source_bus(self) -> str:
        """Bus name of the circuit Vsource (the substation / source bus)."""
        self._require_loaded()
        return self._source_bus

    @property
    def active_fault(self) -> dict[str, Any] | None:
        """Copy of the currently active in-memory fault description, if any."""
        self._require_loaded()
        return dict(self._active_fault) if self._active_fault is not None else None

    def get_switch_states(self) -> dict[str, bool]:
        """Return ``{switch_name: closed}`` for every configured switch and tie."""
        self._require_loaded()
        states: dict[str, bool] = {}
        for key, short_name in self._switch_short.items():
            dss.Lines.Name(short_name)
            states[self._switch_by_key[key].name] = not dss.CktElement.IsOpen(1, 0)
        return states

    def add_tie_switch(
        self,
        name: str,
        bus1: str,
        bus2: str,
        phases: int = 3,
        *,
        r_ohm: float = 1e-3,
        x_ohm: float = 1e-3,
        closed: bool = False,
    ) -> None:
        """Create a normally-open in-memory tie line between two buses.

        The tie is a ``Switch=y`` ``Line`` element that fills the gap left by
        the official IEEE 123 dangling-bus tie stubs (``Sw7``/``Sw8``) so that
        FLISR can genuinely back-feed a healthy zone.  No ``.dss`` file on disk
        is touched.  The tie participates in :meth:`get_topology_edges`,
        :meth:`set_switch_state`, :meth:`get_switch_states` and :meth:`reset`.
        """
        self._require_loaded()
        if phases not in _VALID_PHASES:
            raise ValueError(f"tie switch phases must be 1, 2 or 3: {phases}")
        if r_ohm < 0.0 or x_ohm < 0.0:
            raise ValueError("tie switch impedance must be non-negative")
        short_name = name.lower().split(".", 1)[1] if "." in name else name.lower()
        if short_name in self._line_idx:
            raise ValueError(f"line or switch '{name}' already exists in the circuit")

        phase_list = list(range(1, phases + 1))
        self._validate_connection(bus1, phase_list, name)
        self._validate_connection(bus2, phase_list, name)
        nodes = ".".join(str(phase) for phase in phase_list)
        dss.Text.Command(
            f"New Line.{short_name} Phases={phases} Bus1={bus1}.{nodes} Bus2={bus2}.{nodes} "
            f"Switch=y r1={r_ohm} x1={x_ohm} r0={r_ohm} x0={x_ohm} c1=0 c0=0 Length=0.001"
        )
        dss.Lines.Name(short_name)
        if closed:
            dss.CktElement.Close(1, 0)
        else:
            dss.CktElement.Open(1, 0)

        key = f"line.{short_name}"
        self._line_names.append(short_name)
        self._line_idx[short_name] = len(self._line_names)
        self._line_phase_counts.append(phases)
        self._switch_by_key[key] = SwitchConfig(
            name=f"Line.{short_name}", bus1=bus1, bus2=bus2, phases=phase_list, normally_open=True
        )
        self._switch_short[key] = short_name
        self._switch_base_closed[key] = closed

    def get_load_kw_by_name(self) -> dict[str, tuple[str, float]]:
        """Return ``{load_name: (bus_id, actual_kw)}`` for every load element.

        Reads the *current* (post-multiplier) active power, so virtual smart
        meters derive their interval energy from real OpenDSS load power.
        """
        self._require_loaded()
        loads: dict[str, tuple[str, float]] = {}
        for index, name in enumerate(self._load_names, start=1):
            dss.Loads.Idx(index)
            bus = _strip_nodes(dss.CktElement.BusNames()[0]).lower()
            loads[name] = (bus, float(dss.Loads.kW()))
        return loads

    # ------------------------------- lifecycle ----------------------------- #
    def _require_loaded(self) -> None:
        if not self._loaded:
            raise RuntimeError("OpenDSSEngine.load() must be called before this operation")

    @contextmanager
    def _preserve_cwd(self) -> Iterator[None]:
        """Restore the process working directory around OpenDSS ``Compile``."""
        original = Path.cwd()
        try:
            yield
        finally:
            os.chdir(original)

    def load(self) -> None:
        """Compile the official master, augment it, and establish the base point.

        The base solve performed here is what makes ``reset()`` exact: regulator
        taps and switch states are captured *after* the controls settle.
        """
        with self._preserve_cwd():
            dss.Text.Command("Clear")
            dss.Text.Command(f'Compile "{self._master_path.as_posix()}"')
            dss.Text.Command(f"Set DefaultBaseFrequency={self._config.base_frequency_hz}")

            self._step_index = 0
            self._bus_nodes = self._read_bus_nodes()
            self._augment_der()
            self._build_caches()
            self._validate_switches()
            self._capture_base_state()
            self._solve_or_raise()

        # Only a fully solved base case marks the engine usable, so a failed load
        # leaves every public operation raising instead of silently half-working.
        self._loaded = True

    def reset(self) -> None:
        """Restore base load, DER, switch, tap and fault state (no disk reload)."""
        self._require_loaded()

        for index, name in enumerate(self._load_names, start=1):
            dss.Loads.Idx(index)
            dss.Loads.kW(self._load_base_kw[name])
            dss.Loads.kvar(self._load_base_kvar[name])

        for pv in self._config.pv_units:
            self._apply_pv(pv.name, pv.base_kw, pv.pf)
        for bess in self._config.bess_units:
            self._apply_bess(bess.name, bess.base_kw)
        for runtime_key in self._runtime_generators:
            if runtime_key in self._generator_idx:
                dss.Generators.Idx(self._generator_idx[runtime_key])
                dss.Generators.kW(0.0)

        for key, short_name in self._switch_short.items():
            dss.Lines.Name(short_name)
            if self._switch_base_closed[key]:
                dss.CktElement.Close(1, 0)
            else:
                dss.CktElement.Open(1, 0)

        if self._fault_created:
            dss.Circuit.Disable(_FAULT_ELEMENT)
        self._active_fault = None
        self._pre_fault_taps = None
        self._write_taps(self._base_taps)

    # ------------------------------ augmentation --------------------------- #
    def _read_bus_nodes(self) -> dict[str, set[int]]:
        inventory: dict[str, set[int]] = {}
        for bus in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(bus)
            inventory[bus.lower()] = {int(node) for node in dss.Bus.Nodes()}
        return inventory

    def _validate_connection(
        self, bus: str, phases: Sequence[int], element_name: str
    ) -> None:
        key = bus.lower()
        available = self._bus_nodes.get(key)
        if available is None:
            raise ValueError(
                f"{element_name}: bus '{bus}' does not exist in {self._config.master_dss_path}"
            )
        missing = [phase for phase in phases if phase not in available]
        if missing:
            raise ValueError(
                f"{element_name}: bus '{bus}' has no node(s) for phase(s) {missing} "
                f"(available: {sorted(available)})"
            )

    def _augment_der(self) -> None:
        for pv in self._config.pv_units:
            self._validate_connection(pv.bus, pv.phases, pv.name)
            self._create_generator(pv.name, pv.bus, pv.phases, pv.kv, pv.base_kw, pv.connection)
        for bess in self._config.bess_units:
            self._validate_connection(bess.bus, bess.phases, bess.name)
            self._create_generator(
                bess.name, bess.bus, bess.phases, bess.kv, bess.base_kw, bess.connection
            )

    def _create_generator(
        self,
        name: str,
        bus: str,
        phases: Sequence[int],
        kv: float,
        kw: float,
        connection: str,
    ) -> None:
        nodes = ".".join(str(phase) for phase in phases)
        dss.Text.Command(
            f"New Generator.{name} Bus1={bus}.{nodes} Phases={len(phases)} "
            f"kV={kv} kW={kw} kvar=0 model=1 Conn={connection}"
        )

    # -------------------------------- caches ------------------------------- #
    def _build_caches(self) -> None:
        self._bus_names = [bus.lower() for bus in dss.Circuit.AllBusNames()]
        self._cache_source_bus()
        self._cache_nodes()
        self._cache_lines()
        self._cache_transformers()
        self._cache_loads()
        self._cache_generators()

    def _cache_source_bus(self) -> None:
        """Locate the bus of the circuit Vsource (the substation / source bus)."""
        if dss.Vsources.Count() == 0:
            raise ValueError("compiled circuit contains no Vsource element")
        dss.Vsources.First()
        self._source_bus = _strip_nodes(dss.CktElement.BusNames()[0]).lower()

    def _cache_nodes(self) -> None:
        groups: dict[str, list[tuple[int, int]]] = {}
        order: list[str] = []
        for index, node_name in enumerate(dss.Circuit.AllNodeNames()):
            bus, _, phase_text = node_name.rpartition(".")
            if not phase_text.isdigit():
                raise ValueError(f"unexpected DSS node name: {node_name!r}")
            if bus not in groups:
                groups[bus] = []
                order.append(bus)
            groups[bus].append((int(phase_text), index))
        self._node_groups = [(bus, groups[bus]) for bus in order]

    def _cache_lines(self) -> None:
        self._line_names = []
        self._line_idx = {}
        self._line_phase_counts = []
        for index in range(1, dss.Lines.Count() + 1):
            dss.Lines.Idx(index)
            name = dss.Lines.Name()
            self._line_names.append(name)
            self._line_idx[name] = index
            self._line_phase_counts.append(int(dss.CktElement.NumPhases()))

    def _cache_transformers(self) -> None:
        self._transformer_names = []
        self._transformer_idx = {}
        self._transformer_rated_kva = {}
        self._transformer_windings = []
        self._transformer_phase_counts = []
        for index in range(1, dss.Transformers.Count() + 1):
            dss.Transformers.Idx(index)
            name = dss.Transformers.Name()
            self._transformer_names.append(name)
            self._transformer_idx[name] = index
            self._transformer_windings.append(int(dss.Transformers.NumWindings()))
            self._transformer_phase_counts.append(int(dss.CktElement.NumPhases()))
            dss.Transformers.Wdg(1)
            self._transformer_rated_kva[name] = float(dss.Transformers.kVA())

    def _cache_loads(self) -> None:
        self._load_names = []
        self._load_idx = {}
        self._load_base_kw = {}
        self._load_base_kvar = {}
        for index in range(1, dss.Loads.Count() + 1):
            dss.Loads.Idx(index)
            name = dss.Loads.Name()
            self._load_names.append(name)
            self._load_idx[name] = index
            self._load_base_kw[name] = float(dss.Loads.kW())
            self._load_base_kvar[name] = float(dss.Loads.kvar())

    def _cache_generators(self) -> None:
        self._generator_idx = {}
        for index in range(1, dss.Generators.Count() + 1):
            dss.Generators.Idx(index)
            self._generator_idx[dss.Generators.Name()] = index

        self._pv_by_name = {}
        for pv in self._config.pv_units:
            key = pv.name.lower()
            if key not in self._generator_idx:
                raise ValueError(f"PV generator '{pv.name}' was not created in the circuit")
            self._pv_by_name[key] = pv

        self._bess_by_name = {}
        for bess in self._config.bess_units:
            key = bess.name.lower()
            if key not in self._generator_idx:
                raise ValueError(f"BESS generator '{bess.name}' was not created in the circuit")
            self._bess_by_name[key] = bess

    def _validate_switches(self) -> None:
        self._switch_by_key = {}
        self._switch_short = {}
        for switch in self._config.switches:
            key = switch.name.lower()
            short_name = key.split(".", 1)[1] if "." in key else key
            index = self._line_idx.get(short_name)
            if index is None:
                raise ValueError(
                    f"switch '{switch.name}' does not exist in {self._config.master_dss_path}"
                )
            dss.Lines.Idx(index)
            bus1 = _strip_nodes(dss.Lines.Bus1())
            bus2 = _strip_nodes(dss.Lines.Bus2())
            if bus1.lower() != switch.bus1.lower() or bus2.lower() != switch.bus2.lower():
                raise ValueError(
                    f"switch '{switch.name}' connects {bus1}->{bus2} in the .dss file, "
                    f"but the configuration declares {switch.bus1}->{switch.bus2}"
                )
            phases = [
                int(node)
                for node in dss.CktElement.NodeOrder()[: self._line_phase_counts[index - 1]]
            ]
            if sorted(phases) != sorted(switch.phases):
                raise ValueError(
                    f"switch '{switch.name}' has phases {phases} in the .dss file, "
                    f"but the configuration declares {switch.phases}"
                )
            self._switch_by_key[key] = switch
            self._switch_short[key] = short_name

    def _capture_base_state(self) -> None:
        self._base_taps = self._read_taps()
        self._switch_base_closed = {}
        for key, short_name in self._switch_short.items():
            dss.Lines.Name(short_name)
            self._switch_base_closed[key] = not dss.CktElement.IsOpen(1, 0)

    # ------------------------------- tap state ----------------------------- #
    def _read_taps(self) -> dict[str, list[float]]:
        taps: dict[str, list[float]] = {}
        for index, name in enumerate(self._transformer_names, start=1):
            dss.Transformers.Idx(index)
            values: list[float] = []
            for winding in range(1, self._transformer_windings[index - 1] + 1):
                dss.Transformers.Wdg(winding)
                values.append(float(dss.Transformers.Tap()))
            taps[name] = values
        return taps

    def _write_taps(self, taps: Mapping[str, list[float]]) -> None:
        for name, values in taps.items():
            dss.Transformers.Name(name)
            for winding, value in enumerate(values, start=1):
                dss.Transformers.Wdg(winding)
                dss.Transformers.Tap(value)

    # -------------------------------- solving ------------------------------ #
    def _solve_or_raise(self) -> float:
        started = time.perf_counter()
        try:
            dss.Solution.Solve()
        except Exception as exc:
            # OpenDSS reports control-oscillation / singular-matrix failures as
            # DSS exceptions rather than a False Converged() flag.
            raise OpenDSSConvergenceError(
                feeder_id=self._config.feeder_id,
                step_index=self._step_index,
                message=f"OpenDSS solve failed: {exc}",
                context={"master_dss_path": self._config.master_dss_path},
            ) from exc
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if not dss.Solution.Converged():
            raise OpenDSSConvergenceError(
                feeder_id=self._config.feeder_id,
                step_index=self._step_index,
                context={
                    "iterations": int(dss.Solution.Iterations()),
                    "control_iterations": int(dss.Solution.ControlIterations()),
                    "master_dss_path": self._config.master_dss_path,
                },
            )
        return elapsed_ms

    def solve(self, *, advance_step: bool = True) -> PowerFlowSnapshot:
        """Solve the circuit and return a typed, JSON-serialisable snapshot.

        ``advance_step=False`` is used by what-if evaluations (for example the
        FLISR restoration power-flow checks) that must not advance the scenario
        step counter of the engine.
        """
        self._require_loaded()
        solve_time_ms = self._solve_or_raise()
        started = time.perf_counter()
        snapshot = self._build_snapshot(solve_time_ms, started)
        if advance_step:
            self._step_index += 1
        return snapshot

    def _build_snapshot(self, solve_time_ms: float, started: float) -> PowerFlowSnapshot:
        total_power = dss.Circuit.TotalPower()
        losses = dss.Circuit.Losses()

        pu_magnitudes = dss.Circuit.AllBusMagPu()
        volts = dss.Circuit.AllBusVolts()
        if len(pu_magnitudes) != sum(len(nodes) for _, nodes in self._node_groups):
            self._cache_nodes()

        bus_voltages: dict[str, dict[int, float]] = {}
        bus_angles: dict[str, dict[int, float]] = {}
        for bus, nodes in self._node_groups:
            magnitudes: dict[int, float] = {}
            angles: dict[int, float] = {}
            for phase, index in nodes:
                magnitudes[phase] = float(pu_magnitudes[index])
                angles[phase] = math.degrees(math.atan2(volts[2 * index + 1], volts[2 * index]))
            bus_voltages[bus] = magnitudes
            bus_angles[bus] = angles

        branch_currents: dict[str, list[float]] = {}
        branch_powers_kw: dict[str, list[float]] = {}
        for index, name in enumerate(self._line_names, start=1):
            dss.Lines.Idx(index)
            currents = dss.CktElement.Currents()
            powers = dss.CktElement.Powers()
            phase_count = self._line_phase_counts[index - 1]
            branch_currents[name] = [
                math.hypot(currents[2 * k], currents[2 * k + 1]) for k in range(phase_count)
            ]
            branch_powers_kw[name] = [
                float(powers[2 * k]) for k in range(phase_count)
            ]

        transformer_metrics = {
            name: self._read_transformer(index, name)
            for index, name in enumerate(self._transformer_names, start=1)
        }

        switch_states: dict[str, bool] = {}
        for key, short_name in self._switch_short.items():
            dss.Lines.Name(short_name)
            switch_states[self._switch_by_key[key].name] = not dss.CktElement.IsOpen(1, 0)

        active_fault = self._read_active_fault()

        return PowerFlowSnapshot(
            feeder_id=self._config.feeder_id,
            step_index=self._step_index,
            converged=True,
            solve_time_ms=solve_time_ms,
            snapshot_build_ms=(time.perf_counter() - started) * 1000.0,
            substation_p_kw=-float(total_power[0]),
            substation_q_kvar=-float(total_power[1]),
            total_losses_kw=float(losses[0]) / 1000.0,
            total_losses_kvar=float(losses[1]) / 1000.0,
            bus_voltages_pu=bus_voltages,
            bus_voltage_angles_deg=bus_angles,
            branch_currents_a=branch_currents,
            branch_powers_kw=branch_powers_kw,
            transformer_metrics=transformer_metrics,
            switch_states=switch_states,
            active_fault=active_fault,
        )

    def _read_transformer(self, index: int, name: str) -> TransformerElectricalState:
        dss.Transformers.Idx(index)
        conductor_count = int(dss.CktElement.NumConductors())
        phase_count = self._transformer_phase_counts[index - 1]
        powers = dss.CktElement.Powers()
        currents = dss.CktElement.Currents()

        critical_winding = 0
        critical_kva = -1.0
        critical_kw = 0.0
        critical_kvar = 0.0
        for winding in range(self._transformer_windings[index - 1]):
            offset = winding * conductor_count * 2
            kw = sum(powers[offset + 2 * c] for c in range(conductor_count))
            kvar = sum(powers[offset + 2 * c + 1] for c in range(conductor_count))
            kva = math.hypot(kw, kvar)
            if kva > critical_kva:
                critical_winding = winding
                critical_kva = kva
                critical_kw = kw
                critical_kvar = kvar

        phase_offset = critical_winding * conductor_count * 2
        phase_complex_currents = [
            complex(
                currents[phase_offset + 2 * c],
                currents[phase_offset + 2 * c + 1],
            )
            for c in range(phase_count)
        ]
        phase_currents = [abs(value) for value in phase_complex_currents]

        rated_kva = self._transformer_rated_kva[name]
        mean_current = sum(phase_currents) / len(phase_currents) if phase_currents else 0.0
        # Below 1e-6 A the phase currents are solver noise, so no unbalance is reported.
        if phase_count >= 2 and mean_current > 1e-6:
            unbalance_pct = (
                max(abs(value - mean_current) for value in phase_currents)
                / max(mean_current, 1e-6)
                * 100.0
            )
        else:
            unbalance_pct = 0.0

        neg_seq_ratio = 0.0
        neutral_current_a = 0.0
        if phase_count == 3 and mean_current > 1e-6:
            alpha = complex(-0.5, math.sqrt(3.0) / 2.0)
            ia, ib, ic = phase_complex_currents
            i_zero = (ia + ib + ic) / 3.0
            i_pos = (ia + alpha * ib + alpha * alpha * ic) / 3.0
            i_neg = (ia + alpha * alpha * ib + alpha * ic) / 3.0
            positive_magnitude = abs(i_pos)
            if positive_magnitude > 1e-9:
                neg_seq_ratio = min(1.0, abs(i_neg) / positive_magnitude)
            neutral_current_a = abs(i_zero)

        return TransformerElectricalState(
            kva_total=critical_kva,
            kw_total=critical_kw,
            kvar_total=critical_kvar,
            rated_kva=rated_kva,
            load_factor_k=critical_kva / rated_kva if rated_kva > 0.0 else 0.0,
            phase_currents_a=phase_currents,
            phase_unbalance_pct=unbalance_pct,
            neg_seq_ratio=neg_seq_ratio,
            neutral_current_a=neutral_current_a,
        )

    def _read_active_fault(self) -> dict[str, Any] | None:
        if self._active_fault is None:
            return None
        dss.Circuit.SetActiveElement(_FAULT_ELEMENT)
        currents = dss.CktElement.Currents()
        phase_count = int(dss.CktElement.NumPhases())
        fault = dict(self._active_fault)
        fault["fault_current_a"] = [
            math.hypot(currents[2 * k], currents[2 * k + 1]) for k in range(phase_count)
        ]
        return fault

    # --------------------------- in-memory controls ------------------------ #
    def set_load_multiplier(self, multiplier: float, load_names: list[str] | None = None) -> None:
        """Scale loads against the cached base kW/kvar (idempotent, never compounding)."""
        self._require_loaded()
        if not math.isfinite(multiplier) or multiplier < 0.0:
            raise ValueError(f"load multiplier must be a finite, non-negative value: {multiplier}")

        if load_names is None:
            indices = list(range(1, len(self._load_names) + 1))
        else:
            indices = []
            for load_name in load_names:
                key = load_name.lower()
                if key not in self._load_idx:
                    raise KeyError(f"unknown load '{load_name}'")
                indices.append(self._load_idx[key])

        for index in indices:
            name = self._load_names[index - 1]
            dss.Loads.Idx(index)
            # kW must be written first: the DSS kW setter re-derives kvar from the
            # present power factor, so the explicit kvar write has to come last.
            dss.Loads.kW(self._load_base_kw[name] * multiplier)
            dss.Loads.kvar(self._load_base_kvar[name] * multiplier)

    def _apply_pv(self, name: str, kw: float, pf: float) -> None:
        key = name.lower()
        dss.Generators.Idx(self._generator_idx[key])
        dss.Generators.kW(kw)
        dss.Generators.kvar(kw * math.tan(math.acos(pf)))

    def set_pv_output(self, pv_name: str, kw: float, pf: float = 1.0) -> None:
        """Dispatch a PV unit; ``kw`` must lie within [0, nameplate]."""
        self._require_loaded()
        key = pv_name.lower()
        unit = self._pv_by_name.get(key)
        if unit is None:
            raise KeyError(f"unknown PV unit '{pv_name}'")
        if not math.isfinite(kw) or kw < 0.0:
            raise ValueError(f"PV output must be finite and non-negative: {kw}")
        if kw > unit.rated_kw:
            raise ValueError(f"PV output {kw} kW exceeds nameplate {unit.rated_kw} kW")
        if not 0.0 < pf <= 1.0:
            raise ValueError(f"power factor must be in (0, 1]: {pf}")
        self._apply_pv(key, kw, pf)

    def _apply_bess(self, name: str, kw: float) -> None:
        key = name.lower()
        dss.Generators.Idx(self._generator_idx[key])
        dss.Generators.kW(kw)
        dss.Generators.kvar(0.0)

    def set_bess_power(self, bess_name: str, kw: float) -> None:
        """Dispatch a BESS unit.

        Sign convention: ``kw > 0`` discharges into the feeder, ``kw < 0`` charges
        from the feeder.  ``|kw|`` must not exceed the inverter ``max_kw``.
        """
        self._require_loaded()
        key = bess_name.lower()
        unit = self._bess_by_name.get(key)
        if unit is None:
            raise KeyError(f"unknown BESS unit '{bess_name}'")
        if not math.isfinite(kw):
            raise ValueError(f"BESS power must be finite: {kw}")
        if abs(kw) > unit.max_kw:
            raise ValueError(f"BESS power {kw} kW exceeds inverter rating {unit.max_kw} kW")
        self._apply_bess(key, kw)

    def add_runtime_wind_generator(
        self,
        name: str,
        bus: str,
        phases: Sequence[int],
        kv: float,
        rated_kw: float,
        *,
        connection: Literal["wye", "delta"] = "wye",
    ) -> str:
        """Create a wind generator in memory via runtime OpenDSS commands only.

        No feeder ``.dss`` file is edited; the generator participates in every
        subsequent power-flow solve until :meth:`reset` (which restores zero
        output).  Calling again with the same name is idempotent.
        """
        self._require_loaded()
        if rated_kw <= 0.0:
            raise ValueError("rated_kw must be positive")
        key = name.lower()
        if key in self._generator_idx:
            self._runtime_generators[key] = name
            return name
        self._validate_connection(bus, phases, name)
        self._create_generator(name, bus, phases, kv, 0.0, connection)
        self._generator_idx[key] = dss.Generators.Count()
        self._runtime_generators[key] = name
        return name

    def set_wind_output(self, wind_name: str, kw: float, rated_kw: float = 200.0) -> None:
        """Dispatch a runtime-injected wind generator (0 <= kw <= rated_kw)."""
        self._require_loaded()
        key = wind_name.lower()
        stored_name = self._runtime_generators.get(key)
        if stored_name is None:
            raise KeyError(f"unknown runtime wind generator '{wind_name}'")
        if not math.isfinite(kw) or kw < 0.0:
            raise ValueError(f"wind output must be finite and non-negative: {kw}")
        if kw > rated_kw + 1e-9:
            raise ValueError(f"wind output {kw} kW exceeds rating {rated_kw} kW")
        dss.Generators.Idx(self._generator_idx[key])
        dss.Generators.kW(float(kw))
        dss.Generators.kvar(0.0)
        del stored_name

    def runtime_generator_names(self) -> tuple[str, ...]:
        """Return names of generator elements injected at runtime."""
        self._require_loaded()
        return tuple(self._runtime_generators[name] for name in sorted(self._runtime_generators))

    def _switch_key(self, switch_name: str) -> str:
        key = switch_name.lower()
        if key in self._switch_by_key:
            return key
        prefixed = f"line.{key}"
        if prefixed in self._switch_by_key:
            return prefixed
        raise KeyError(
            f"switch '{switch_name}' is not a configured switch "
            f"(configured: {sorted(self._switch_by_key)})"
        )

    def set_switch_state(self, switch_name: str, closed: bool) -> None:
        """Open/close terminal 1 of a configured switch element in memory."""
        self._require_loaded()
        key = self._switch_key(switch_name)
        dss.Lines.Name(self._switch_short[key])
        if closed:
            dss.CktElement.Close(1, 0)
        else:
            dss.CktElement.Open(1, 0)

    def inject_fault(
        self,
        bus: str,
        fault_type: FaultType,
        phases: list[int] | None = None,
        r_ohm: float = 0.01,
    ) -> None:
        """Create/enable ``Fault.gridmind_fault`` on ``bus``.

        The fault conductance matrix is always written explicitly so that
        switching between fault types can never leave stale state behind:
        ``SLG`` and ``3PH`` connect the faulted phases to ground, ``LL`` connects
        the two faulted phases to each other without involving ground.
        """
        self._require_loaded()
        if not math.isfinite(r_ohm) or r_ohm <= 0.0:
            raise ValueError(f"fault resistance must be finite and positive: {r_ohm}")

        bus_key = bus.lower()
        available = self._bus_nodes.get(bus_key)
        if available is None:
            raise ValueError(f"bus '{bus}' does not exist in {self._config.master_dss_path}")

        selected = list(phases) if phases is not None else list(_DEFAULT_FAULT_PHASES[fault_type])
        if len(set(selected)) != len(selected):
            raise ValueError("fault phases must not contain duplicates")
        invalid = [phase for phase in selected if phase not in _VALID_PHASES]
        if invalid:
            raise ValueError(f"invalid fault phase numbers: {invalid}")
        if len(selected) != len(_DEFAULT_FAULT_PHASES[fault_type]):
            raise ValueError(
                f"{fault_type} faults require {len(_DEFAULT_FAULT_PHASES[fault_type])} phase(s), "
                f"got {selected}"
            )
        missing = [phase for phase in selected if phase not in available]
        if missing:
            raise ValueError(f"bus '{bus}' has no node(s) for phase(s) {missing}")

        if self._active_fault is None:
            self._pre_fault_taps = self._read_taps()

        conductance = 1.0 / r_ohm
        nodes = ".".join(str(phase) for phase in selected)
        element_exists = (
            dss.Circuit.SetActiveElement(_FAULT_ELEMENT) >= 0
            and dss.CktElement.Name().strip().lower() == _FAULT_ELEMENT.lower()
        )
        verb = "Edit" if (self._fault_created or element_exists) else "New"
        dss.Text.Command(
            f"{verb} {_FAULT_ELEMENT} "
            f"Bus1={bus}.{nodes} Phases={len(selected)} R={r_ohm} "
            f"GMatrix={self._fault_gmatrix(fault_type, len(selected), conductance)}"
        )
        self._fault_created = True
        dss.Circuit.Enable(_FAULT_ELEMENT)
        self._active_fault = {
            "bus": bus,
            "fault_type": fault_type,
            "phases": selected,
            "r_ohm": r_ohm,
            "element": _FAULT_ELEMENT,
        }

    @staticmethod
    def _fault_gmatrix(fault_type: str, phase_count: int, conductance: float) -> str:
        if fault_type == "LL":
            return f"[{conductance} {-conductance} | {-conductance} {conductance}]"
        rows = []
        for row in range(phase_count):
            entries = [
                str(conductance) if column == row else "0" for column in range(phase_count)
            ]
            rows.append(" ".join(entries))
        return "[" + " | ".join(rows) + "]"

    def clear_fault(self) -> None:
        """Disable the fault element and restore the pre-fault regulator taps."""
        self._require_loaded()
        element_exists = (
            dss.Circuit.SetActiveElement(_FAULT_ELEMENT) >= 0
            and dss.CktElement.Name().strip().lower() == _FAULT_ELEMENT.lower()
        )
        if self._fault_created and element_exists:
            dss.Circuit.Disable(_FAULT_ELEMENT)
        self._active_fault = None
        if self._pre_fault_taps is not None:
            self._write_taps(self._pre_fault_taps)
            self._pre_fault_taps = None

    # -------------------------------- topology ----------------------------- #
    def get_topology_edges(self) -> list[TopologyEdge]:
        """Export bus-to-bus edges (lines, switches and transformers) for NetworkX."""
        self._require_loaded()
        edges: list[TopologyEdge] = []

        for index, name in enumerate(self._line_names, start=1):
            dss.Lines.Idx(index)
            key = f"line.{name}"
            configured = self._switch_by_key.get(key)
            phase_count = self._line_phase_counts[index - 1]
            try:
                line_phases = [
                    int(node) for node in dss.CktElement.NodeOrder()[:phase_count]
                ]
            except Exception:
                line_phases = _bus_nodes_from_spec(dss.Lines.Bus1(), phase_count)
            edges.append(
                TopologyEdge(
                    element_name=configured.name if configured is not None else f"Line.{name}",
                    element_type="line",
                    bus1=_strip_nodes(dss.Lines.Bus1()),
                    bus2=_strip_nodes(dss.Lines.Bus2()),
                    phases=line_phases,
                    is_switch=bool(dss.Lines.IsSwitch()),
                    is_closed=not dss.CktElement.IsOpen(1, 0),
                    norm_amps=float(dss.Lines.NormAmps()),
                    normally_open=configured.normally_open if configured is not None else False,
                )
            )

        for index, name in enumerate(self._transformer_names, start=1):
            dss.Transformers.Idx(index)
            bus_names = dss.CktElement.BusNames()
            phase_count = self._transformer_phase_counts[index - 1]
            edges.append(
                TopologyEdge(
                    element_name=f"Transformer.{name}",
                    element_type="transformer",
                    bus1=_strip_nodes(bus_names[0]),
                    bus2=_strip_nodes(bus_names[1]),
                    phases=[int(node) for node in dss.CktElement.NodeOrder()[:phase_count]],
                    is_switch=False,
                    is_closed=not dss.CktElement.IsOpen(1, 0),
                    norm_amps=float(dss.CktElement.NormalAmps()),
                    normally_open=False,
                )
            )

        return edges
