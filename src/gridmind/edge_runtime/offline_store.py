"""Part C Stage 1 - SQLite WAL persistence and offline store-and-forward queue.

:class:`OfflineEdgeStore` persists telemetry snapshots, fused decisions, alerts,
a durable FIFO outbox and connectivity transitions in a single SQLite database
using the stdlib :mod:`sqlite3` driver.  File-backed databases run in WAL mode
with ``synchronous=NORMAL`` so local writes survive a process crash and can be
replayed after a disconnected edge reconnects.

:class:`OfflineResilienceManager` wraps the store and a pluggable
:class:`CloudSyncSink` with an explicit ``ONLINE`` / ``OFFLINE`` / ``SYNCING``
state machine:

* offline steps persist telemetry, decisions and alerts locally as
  ``LOCAL_QUEUED`` and enqueue a ``PENDING`` FIFO outbox row;
* reconnect drains pending rows in strict ``seq_id`` order, marking each row
  ``SYNCED`` and preserving any local ``ACKNOWLEDGED`` / ``RESOLVED`` operator
  status;
* a mid-drain transport failure stops the drain, records the failed attempt and
  falls back to ``OFFLINE`` without dropping or re-sending already-synced rows;
* retry exhaustion moves a poison row to ``DEAD_LETTER``.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field

from gridmind.edge_runtime.decision_engine import (
    DecisionEngineConfig,
    FusedDecisionSnapshot,
    OfflineSyncConfig,
)
from gridmind.schemas import (
    CrossModuleDirective,
    EcrioAlertEnvelope,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    GridMindModel,
    MicrogridAdvisory,
    MicrogridAdvisorySyncStatus,
    NtlInspectionCase,
    NtlInspectionStatus,
    NtlRootCauseClass,
    SeverityLevel,
    SyncStatus,
    TelemetryFrame,
    UtcDatetime,
    is_terminal_ntl_status,
    utc_now,
)

OutboxState = Literal["PENDING", "SYNCED", "DEAD_LETTER"]


class ConnectivityMode(StrEnum):
    """Explicit cloud-connectivity state of the edge node."""

    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    SYNCING = "SYNCING"


class CloudSyncSink(Protocol):
    """Upstream cloud/Ecrio delivery sink for queued alert envelopes."""

    def push_alert(self, envelope: EcrioAlertEnvelope, idempotency_key: str) -> bool:
        """Deliver one alert envelope; return True on acceptance or fail."""
        ...


@dataclass
class SimulatedCloudSink:
    """Deterministic test/demo sink with injectable transport failures.

    ``fail_after_n_deliveries`` injects one transient mid-drain drop once that
    many alerts have been accepted, so retry recovery can be exercised.
    """

    is_reachable: bool = True
    fail_after_n_deliveries: int | None = None
    delivered_envelopes: list[EcrioAlertEnvelope] = field(default_factory=list)
    received_idempotency_keys: list[str] = field(default_factory=list)
    duplicate_delivery_count: int = 0
    delivered_microgrid_advisories: list[MicrogridAdvisory] = field(default_factory=list)
    received_microgrid_idempotency_keys: list[str] = field(default_factory=list)
    microgrid_duplicate_delivery_count: int = 0
    _failure_injected: bool = False

    def push_alert(self, envelope: EcrioAlertEnvelope, idempotency_key: str) -> bool:
        if not self.is_reachable:
            raise ConnectionError("simulated cloud sink is unreachable")
        if (
            self.fail_after_n_deliveries is not None
            and not self._failure_injected
            and len(self.delivered_envelopes) >= self.fail_after_n_deliveries
        ):
            self._failure_injected = True
            raise ConnectionError("simulated mid-drain cloud transport failure")
        if idempotency_key in self.received_idempotency_keys:
            self.duplicate_delivery_count += 1
            return True
        self.received_idempotency_keys.append(idempotency_key)
        self.delivered_envelopes.append(envelope)
        return True

    def push_microgrid_advisory(
        self, advisory: MicrogridAdvisory, idempotency_key: str
    ) -> bool:
        """Deliver one microgrid advisory idempotently (no duplicate delivery)."""
        if not self.is_reachable:
            raise ConnectionError("simulated cloud sink is unreachable")
        if idempotency_key in self.received_microgrid_idempotency_keys:
            self.microgrid_duplicate_delivery_count += 1
            return True
        self.received_microgrid_idempotency_keys.append(idempotency_key)
        self.delivered_microgrid_advisories.append(advisory)
        return True


class SyncDrainReport(GridMindModel):
    """Outcome of one outbox drain attempt."""

    attempted: int = Field(ge=0)
    synced: int = Field(ge=0)
    failed: int = Field(ge=0)
    dead_lettered: int = Field(ge=0)
    remaining_pending: int = Field(ge=0)
    final_mode: ConnectivityMode
    microgrid_advisories_attempted: int = Field(default=0, ge=0)
    microgrid_advisories_synced: int = Field(default=0, ge=0)
    microgrid_advisories_pending: int = Field(default=0, ge=0)
    microgrid_advisories_duplicates: int = Field(default=0, ge=0)


class OutboxRecord(GridMindModel):
    """One durable FIFO outbox row."""

    seq_id: int = Field(ge=1)
    idempotency_key: str
    alert_id: str
    payload_json: str
    state: OutboxState
    attempt_count: int = Field(ge=0)
    last_error: str | None = None
    enqueued_at_utc: UtcDatetime
    synced_at_utc: UtcDatetime | None = None

    def envelope(self) -> EcrioAlertEnvelope:
        """Parse the queued alert envelope payload."""
        return EcrioAlertEnvelope.model_validate_json(self.payload_json)


class ConnectivityAuditEntry(GridMindModel):
    """One connectivity state-transition audit row."""

    id: int = Field(ge=1)
    timestamp_utc: UtcDatetime
    previous_mode: ConnectivityMode
    new_mode: ConnectivityMode
    pending_queue_depth: int = Field(ge=0)
    reason: str


class EdgeStoreStats(GridMindModel):
    """Aggregate row counts and SQLite journal mode of an edge store."""

    telemetry_rows: int = Field(ge=0)
    decision_rows: int = Field(ge=0)
    total_alerts: int = Field(ge=0)
    pending_outbox: int = Field(ge=0)
    synced_outbox: int = Field(ge=0)
    dead_letter_outbox: int = Field(ge=0)
    journal_mode: str
    microgrid_advisories_pending: int = Field(default=0, ge=0)
    microgrid_advisories_synced: int = Field(default=0, ge=0)
    ntl_inspection_cases: int = Field(default=0, ge=0)
    cross_module_directives: int = Field(default=0, ge=0)

    @property
    def telemetry_snapshots(self) -> int:
        return self.telemetry_rows

    @property
    def fused_decisions(self) -> int:
        return self.decision_rows

    @property
    def alerts(self) -> int:
        return self.total_alerts

    @property
    def outbox_pending(self) -> int:
        return self.pending_outbox


class StepPersistenceResult(GridMindModel):
    """Local persistence outcome of one fused edge step."""

    telemetry_saved: bool
    decision_saved: bool
    alerts_persisted: int = Field(ge=0)
    alerts_duplicate: int = Field(ge=0)
    pending_outbox: int = Field(ge=0)
    alert_ids: tuple[str, ...] = ()

    @property
    def alerts_saved(self) -> int:
        return self.alerts_persisted

    @property
    def queued_alerts(self) -> int:
        return self.alerts_persisted


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _sync_status(value: str) -> SyncStatus:
    try:
        return SyncStatus(value)
    except ValueError as exc:
        raise ValueError(f"unknown alert sync_status in database: {value}") from exc


def _outbox_state(value: str) -> OutboxState:
    if value == "PENDING":
        return "PENDING"
    if value == "SYNCED":
        return "SYNCED"
    if value == "DEAD_LETTER":
        return "DEAD_LETTER"
    raise ValueError(f"unknown outbox state in database: {value}")


def _append_note(existing: str, entry: str) -> str:
    if not existing:
        return entry
    return f"{existing}\n{entry}"


class OfflineEdgeStore:
    """Durable SQLite WAL store for telemetry, decisions, alerts and outbox."""

    def __init__(self, db_path: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        if busy_timeout_ms < 0:
            raise ValueError(f"busy_timeout_ms must be non-negative: {busy_timeout_ms}")
        raw_path = str(db_path)
        self._db_path = raw_path
        self._closed = False
        if raw_path == ":memory:":
            connection_path = raw_path
        else:
            path = Path(raw_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            connection_path = str(path)
        self._conn = sqlite3.connect(
            connection_path,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._configure_pragmas(busy_timeout_ms)
        self._create_schema()

    def _configure_pragmas(self, busy_timeout_ms: int) -> None:
        self._conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        self._conn.execute("PRAGMA foreign_keys=ON")
        if self._db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        else:
            self._conn.execute("PRAGMA synchronous=NORMAL")

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS telemetry_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feeder_id TEXT NOT NULL,
                sim_step INTEGER NOT NULL,
                timestamp_utc TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                UNIQUE(feeder_id, sim_step, timestamp_utc)
            );

            CREATE TABLE IF NOT EXISTS fused_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feeder_id TEXT NOT NULL,
                sim_step INTEGER NOT NULL,
                timestamp_utc TEXT NOT NULL,
                composite_risk_score REAL NOT NULL,
                highest_severity TEXT NOT NULL,
                dominant_module TEXT,
                safety_checks_passed INTEGER NOT NULL,
                ems_dispatch_permitted INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                UNIQUE(feeder_id, sim_step, timestamp_utc)
            );

            CREATE TABLE IF NOT EXISTS alerts (
                alert_id TEXT PRIMARY KEY,
                feeder_id TEXT NOT NULL,
                sim_step INTEGER NOT NULL,
                timestamp_utc TEXT NOT NULL,
                source_module TEXT NOT NULL,
                severity TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                sync_status TEXT NOT NULL,
                operator_notes TEXT NOT NULL DEFAULT '',
                acknowledged_by TEXT,
                acknowledged_at_utc TEXT,
                resolved_at_utc TEXT,
                payload_json TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_alerts_sync_status ON alerts(sync_status);
            CREATE INDEX IF NOT EXISTS idx_alerts_feeder_step ON alerts(feeder_id, sim_step);
            CREATE INDEX IF NOT EXISTS idx_alerts_severity ON alerts(severity);

            CREATE TABLE IF NOT EXISTS outbox_queue (
                seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                idempotency_key TEXT NOT NULL UNIQUE,
                alert_id TEXT NOT NULL REFERENCES alerts(alert_id) ON DELETE CASCADE,
                payload_json TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('PENDING', 'SYNCED', 'DEAD_LETTER')),
                attempt_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                enqueued_at_utc TEXT NOT NULL,
                synced_at_utc TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_outbox_state_seq ON outbox_queue(state, seq_id);

            CREATE TABLE IF NOT EXISTS connectivity_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                previous_mode TEXT NOT NULL,
                new_mode TEXT NOT NULL,
                pending_queue_depth INTEGER NOT NULL,
                reason TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS escalations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                escalation_id TEXT NOT NULL UNIQUE,
                alert_id TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_escalations_alert_id ON escalations(alert_id);

            CREATE TABLE IF NOT EXISTS flisr_incidents (
                incident_id TEXT PRIMARY KEY,
                feeder_id TEXT NOT NULL,
                detected_step INTEGER NOT NULL,
                timestamp_utc TEXT NOT NULL,
                status TEXT NOT NULL,
                operator_id TEXT,
                operator_notes TEXT NOT NULL DEFAULT '',
                switching_authorized INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_flisr_incidents_status
                ON flisr_incidents(status);
            CREATE INDEX IF NOT EXISTS idx_flisr_incidents_feeder_step
                ON flisr_incidents(feeder_id, detected_step);

            CREATE TABLE IF NOT EXISTS microgrid_advisories (
                advisory_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                feeder_id TEXT NOT NULL,
                sim_step INTEGER NOT NULL,
                timestamp_utc TEXT NOT NULL,
                interface_tag TEXT NOT NULL,
                condition TEXT NOT NULL,
                message TEXT NOT NULL,
                recommendation TEXT NOT NULL,
                sync_status TEXT NOT NULL CHECK(sync_status IN ('PENDING', 'SYNCED')),
                synced_at_utc TEXT,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_microgrid_advisories_status
                ON microgrid_advisories(sync_status, sim_step);

            CREATE TABLE IF NOT EXISTS ntl_inspection_cases (
                case_id TEXT PRIMARY KEY,
                feeder_id TEXT NOT NULL,
                meter_id TEXT NOT NULL,
                bus_id TEXT NOT NULL DEFAULT '',
                dt_zone_id TEXT NOT NULL DEFAULT '',
                root_cause_class TEXT NOT NULL,
                status TEXT NOT NULL,
                recommended_team TEXT NOT NULL,
                priority_score REAL NOT NULL,
                auto_disconnect INTEGER NOT NULL DEFAULT 0
                    CHECK(auto_disconnect = 0),
                dispatcher_id TEXT,
                crew_id TEXT,
                dispatched_at_utc TEXT,
                inspector_id TEXT,
                outcome TEXT,
                closed_at_utc TEXT,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ntl_cases_status
                ON ntl_inspection_cases(status);
            CREATE INDEX IF NOT EXISTS idx_ntl_cases_root_cause
                ON ntl_inspection_cases(root_cause_class);
            CREATE INDEX IF NOT EXISTS idx_ntl_cases_priority
                ON ntl_inspection_cases(priority_score DESC);

            CREATE TABLE IF NOT EXISTS cross_module_directives (
                directive_id TEXT PRIMARY KEY,
                feeder_id TEXT NOT NULL,
                sim_step INTEGER NOT NULL,
                loop_code TEXT NOT NULL,
                source_module TEXT NOT NULL,
                target_module TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cross_module_directives_loop
                ON cross_module_directives(loop_code);
            CREATE INDEX IF NOT EXISTS idx_cross_module_directives_step
                ON cross_module_directives(feeder_id, sim_step);
            """
        )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    # --------------------------------- lifecycle ---------------------------- #
    def __enter__(self) -> "OfflineEdgeStore":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._conn.close()
            self._closed = True

    @property
    def db_path(self) -> str:
        return self._db_path

    # ------------------------------ telemetry ------------------------------- #
    def save_telemetry(self, frame: TelemetryFrame) -> bool:
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO telemetry_snapshots
                (feeder_id, sim_step, timestamp_utc, payload_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                frame.feeder_id,
                frame.sim_step,
                frame.timestamp_utc.isoformat(),
                frame.model_dump_json(),
                utc_now().isoformat(),
            ),
        )
        return bool(cursor.rowcount == 1)

    def save_decision(self, snapshot: FusedDecisionSnapshot) -> bool:
        dominant = (
            snapshot.dominant_module.value if snapshot.dominant_module is not None else None
        )
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO fused_decisions
                (feeder_id, sim_step, timestamp_utc, composite_risk_score,
                 highest_severity, dominant_module, safety_checks_passed,
                 ems_dispatch_permitted, payload_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot.feeder_id,
                snapshot.sim_step,
                snapshot.timestamp_utc.isoformat(),
                snapshot.composite_risk_score,
                snapshot.highest_severity.value,
                dominant,
                int(snapshot.safety_checks_passed),
                int(snapshot.ems_dispatch_permitted),
                snapshot.model_dump_json(),
                utc_now().isoformat(),
            ),
        )
        return bool(cursor.rowcount == 1)

    # --------------------------------- alerts ------------------------------- #
    def persist_and_enqueue_alert(
        self, envelope: EcrioAlertEnvelope, feeder_id: str, sim_step: int
    ) -> bool:
        self._require_open()
        now_iso = utc_now().isoformat()
        payload_json = envelope.model_dump_json()
        with self._transaction() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO alerts
                    (alert_id, feeder_id, sim_step, timestamp_utc, source_module,
                     severity, asset_id, sync_status, operator_notes, acknowledged_by,
                     acknowledged_at_utc, resolved_at_utc, payload_json, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    envelope.alert_id,
                    feeder_id,
                    sim_step,
                    envelope.timestamp_utc.isoformat(),
                    envelope.source_module.value,
                    envelope.severity.value,
                    envelope.asset_id,
                    envelope.sync_status.value,
                    envelope.operator_notes or "",
                    None,
                    (
                        envelope.acknowledged_at_utc.isoformat()
                        if envelope.acknowledged_at_utc is not None
                        else None
                    ),
                    (
                        envelope.resolved_at_utc.isoformat()
                        if envelope.resolved_at_utc is not None
                        else None
                    ),
                    payload_json,
                    now_iso,
                ),
            )
            if cursor.rowcount == 0:
                return False
            conn.execute(
                """
                INSERT INTO outbox_queue
                    (idempotency_key, alert_id, payload_json, state, attempt_count,
                     last_error, enqueued_at_utc, synced_at_utc)
                VALUES (?, ?, ?, 'PENDING', 0, NULL, ?, NULL)
                """,
                (
                    f"alert:{envelope.alert_id}",
                    envelope.alert_id,
                    payload_json,
                    now_iso,
                ),
            )
            return True

    def _row_to_outbox(self, row: sqlite3.Row) -> OutboxRecord:
        synced_raw = row["synced_at_utc"]
        last_error_raw = row["last_error"]
        return OutboxRecord(
            seq_id=int(row["seq_id"]),
            idempotency_key=str(row["idempotency_key"]),
            alert_id=str(row["alert_id"]),
            payload_json=str(row["payload_json"]),
            state=_outbox_state(str(row["state"])),
            attempt_count=int(row["attempt_count"]),
            last_error=str(last_error_raw) if last_error_raw is not None else None,
            enqueued_at_utc=_parse_utc(str(row["enqueued_at_utc"])),
            synced_at_utc=(
                _parse_utc(str(synced_raw)) if synced_raw is not None else None
            ),
        )

    def fetch_pending_outbox(self, limit: int = 50) -> list[OutboxRecord]:
        self._require_open()
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """
            SELECT seq_id, idempotency_key, alert_id, payload_json, state,
                   attempt_count, last_error, enqueued_at_utc, synced_at_utc
            FROM outbox_queue
            WHERE state = 'PENDING'
            ORDER BY seq_id ASC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [self._row_to_outbox(row) for row in rows]

    def pending_outbox_count(self) -> int:
        self._require_open()
        row = self._conn.execute(
            "SELECT COUNT(*) FROM outbox_queue WHERE state = 'PENDING'"
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def mark_outbox_synced(
        self, seq_id: int, alert_id: str, synced_at_utc: datetime
    ) -> None:
        self._require_open()
        synced_iso = synced_at_utc.isoformat()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT sync_status, payload_json FROM alerts WHERE alert_id = ?",
                (alert_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"alert '{alert_id}' does not exist")
            current = _sync_status(str(row["sync_status"]))
            envelope = EcrioAlertEnvelope.model_validate_json(str(row["payload_json"]))
            new_status: SyncStatus
            if current in (SyncStatus.ACKNOWLEDGED, SyncStatus.RESOLVED):
                new_status = current
            else:
                new_status = SyncStatus.SYNCED
            updated = envelope.model_copy(update={"sync_status": new_status})
            conn.execute(
                "UPDATE outbox_queue SET state = 'SYNCED', synced_at_utc = ? WHERE seq_id = ?",
                (synced_iso, seq_id),
            )
            conn.execute(
                """
                UPDATE alerts
                SET sync_status = ?, payload_json = ?, updated_at_utc = ?
                WHERE alert_id = ?
                """,
                (
                    new_status.value,
                    updated.model_dump_json(),
                    utc_now().isoformat(),
                    alert_id,
                ),
            )

    def record_outbox_failure(
        self, seq_id: int, error_message: str, max_retry_attempts: int
    ) -> str:
        self._require_open()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT attempt_count FROM outbox_queue WHERE seq_id = ?",
                (seq_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"outbox row {seq_id} does not exist")
            attempts = int(row[0]) + 1
            new_state: OutboxState = (
                "DEAD_LETTER" if attempts >= max_retry_attempts else "PENDING"
            )
            conn.execute(
                """
                UPDATE outbox_queue
                SET attempt_count = ?, last_error = ?, state = ?
                WHERE seq_id = ?
                """,
                (attempts, error_message, new_state, seq_id),
            )
            return new_state

    def _row_to_alert(self, row: sqlite3.Row) -> EcrioAlertEnvelope:
        return EcrioAlertEnvelope.model_validate_json(str(row["payload_json"]))

    def acknowledge_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        self._require_open()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json, operator_notes FROM alerts WHERE alert_id = ?",
                (alert_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"alert '{alert_id}' does not exist")
            envelope = EcrioAlertEnvelope.model_validate_json(str(row["payload_json"]))
            now = utc_now()
            entry = f"ACK by {operator_id}" + (f": {notes}" if notes else "")
            combined = _append_note(str(row["operator_notes"] or ""), entry)
            updated = envelope.model_copy(
                update={
                    "sync_status": SyncStatus.ACKNOWLEDGED,
                    "acknowledged_at_utc": now,
                    "operator_notes": combined,
                }
            )
            conn.execute(
                """
                UPDATE alerts
                SET sync_status = ?, operator_notes = ?, acknowledged_by = ?,
                    acknowledged_at_utc = ?, payload_json = ?, updated_at_utc = ?
                WHERE alert_id = ?
                """,
                (
                    SyncStatus.ACKNOWLEDGED.value,
                    combined,
                    operator_id,
                    now.isoformat(),
                    updated.model_dump_json(),
                    now.isoformat(),
                    alert_id,
                ),
            )
            return updated

    def resolve_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        self._require_open()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json, operator_notes FROM alerts WHERE alert_id = ?",
                (alert_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"alert '{alert_id}' does not exist")
            envelope = EcrioAlertEnvelope.model_validate_json(str(row["payload_json"]))
            now = utc_now()
            entry = f"RESOLVED by {operator_id}" + (f": {notes}" if notes else "")
            combined = _append_note(str(row["operator_notes"] or ""), entry)
            updated = envelope.model_copy(
                update={
                    "sync_status": SyncStatus.RESOLVED,
                    "resolved_at_utc": now,
                    "operator_notes": combined,
                }
            )
            conn.execute(
                """
                UPDATE alerts
                SET sync_status = ?, operator_notes = ?, resolved_at_utc = ?,
                    payload_json = ?, updated_at_utc = ?
                WHERE alert_id = ?
                """,
                (
                    SyncStatus.RESOLVED.value,
                    combined,
                    now.isoformat(),
                    updated.model_dump_json(),
                    now.isoformat(),
                    alert_id,
                ),
            )
            return updated

    def get_alert(self, alert_id: str) -> EcrioAlertEnvelope | None:
        self._require_open()
        row = self._conn.execute(
            "SELECT payload_json FROM alerts WHERE alert_id = ?", (alert_id,)
        ).fetchone()
        return self._row_to_alert(row) if row is not None else None

    def list_alerts(
        self,
        feeder_id: str | None = None,
        sync_status: SyncStatus | None = None,
        severity: SeverityLevel | None = None,
        limit: int = 100,
    ) -> list[EcrioAlertEnvelope]:
        self._require_open()
        if limit <= 0:
            return []
        clauses: list[str] = []
        params: list[object] = []
        if feeder_id is not None:
            clauses.append("feeder_id = ?")
            params.append(feeder_id)
        if sync_status is not None:
            clauses.append("sync_status = ?")
            params.append(sync_status.value)
        if severity is not None:
            clauses.append("severity = ?")
            params.append(severity.value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self._conn.execute(
            f"SELECT payload_json FROM alerts{where} ORDER BY rowid ASC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_alert(row) for row in rows]

    # -------------------------------- stats --------------------------------- #
    def get_store_stats(self) -> EdgeStoreStats:
        self._require_open()

        def scalar(sql: str) -> int:
            row = self._conn.execute(sql).fetchone()
            return int(row[0]) if row is not None else 0

        journal_row = self._conn.execute("PRAGMA journal_mode").fetchone()
        journal_mode = str(journal_row[0]).lower() if journal_row is not None else "unknown"
        return EdgeStoreStats(
            telemetry_rows=scalar("SELECT COUNT(*) FROM telemetry_snapshots"),
            decision_rows=scalar("SELECT COUNT(*) FROM fused_decisions"),
            total_alerts=scalar("SELECT COUNT(*) FROM alerts"),
            pending_outbox=scalar(
                "SELECT COUNT(*) FROM outbox_queue WHERE state = 'PENDING'"
            ),
            synced_outbox=scalar("SELECT COUNT(*) FROM outbox_queue WHERE state = 'SYNCED'"),
            dead_letter_outbox=scalar(
                "SELECT COUNT(*) FROM outbox_queue WHERE state = 'DEAD_LETTER'"
            ),
            journal_mode=journal_mode,
            microgrid_advisories_pending=scalar(
                "SELECT COUNT(*) FROM microgrid_advisories WHERE sync_status = 'PENDING'"
            ),
            microgrid_advisories_synced=scalar(
                "SELECT COUNT(*) FROM microgrid_advisories WHERE sync_status = 'SYNCED'"
            ),
            ntl_inspection_cases=scalar(
                "SELECT COUNT(*) FROM ntl_inspection_cases"
            ),
            cross_module_directives=scalar(
                "SELECT COUNT(*) FROM cross_module_directives"
            ),
        )

    # ----------------------- cross-module directives ------------------------ #
    def save_cross_module_directive(self, directive: CrossModuleDirective) -> bool:
        """Persist one cross-module directive idempotently (UUIDv5 key)."""
        self._require_open()
        with self._transaction() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO cross_module_directives (
                    directive_id, feeder_id, sim_step, loop_code,
                    source_module, target_module, payload_json, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    directive.directive_id,
                    directive.feeder_id,
                    int(directive.step),
                    str(directive.loop_code),
                    str(directive.source_module),
                    str(directive.target_module),
                    directive.model_dump_json(),
                    utc_now().isoformat(),
                ),
            )
            return cursor.rowcount > 0

    def list_cross_module_directives(
        self,
        *,
        loop_code: str | None = None,
        source_module: str | None = None,
        limit: int = 10_000,
    ) -> list[CrossModuleDirective]:
        """Return persisted directives ordered by step, then insertion order."""
        self._require_open()
        clauses: list[str] = []
        params: list[object] = []
        if loop_code is not None:
            clauses.append("loop_code = ?")
            params.append(loop_code)
        if source_module is not None:
            clauses.append("source_module = ?")
            params.append(source_module)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self._conn.execute(
            f"SELECT payload_json FROM cross_module_directives{where} "
            "ORDER BY sim_step ASC, rowid ASC LIMIT ?",
            params,
        ).fetchall()
        return [
            CrossModuleDirective.model_validate_json(str(row["payload_json"]))
            for row in rows
        ]

    # -------------------------- FLISR incident lifecycle -------------------- #
    @staticmethod
    def _row_to_flisr_incident(row: sqlite3.Row) -> FlisrIncidentRecord:
        return FlisrIncidentRecord.model_validate_json(str(row["payload_json"]))

    def save_flisr_incident(self, record: FlisrIncidentRecord) -> bool:
        """Persist one FLISR incident idempotently (first detection wins)."""
        self._require_open()
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO flisr_incidents
                (incident_id, feeder_id, detected_step, timestamp_utc, status,
                 operator_id, operator_notes, switching_authorized, payload_json,
                 updated_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.incident_id,
                record.feeder_id,
                record.detected_step,
                record.timestamp_utc.isoformat(),
                record.status.value,
                record.operator_id,
                record.operator_notes,
                int(record.switching_authorized),
                record.model_dump_json(),
                utc_now().isoformat(),
            ),
        )
        return bool(cursor.rowcount == 1)

    def list_flisr_incidents(
        self,
        status: FlisrIncidentStatus | None = None,
        limit: int = 100,
    ) -> list[FlisrIncidentRecord]:
        """Return persisted FLISR incidents ordered by first detection step."""
        self._require_open()
        if limit <= 0:
            return []
        if status is None:
            rows = self._conn.execute(
                """
                SELECT payload_json FROM flisr_incidents
                ORDER BY detected_step ASC, rowid ASC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT payload_json FROM flisr_incidents
                WHERE status = ?
                ORDER BY detected_step ASC, rowid ASC
                LIMIT ?
                """,
                (status.value, int(limit)),
            ).fetchall()
        return [self._row_to_flisr_incident(row) for row in rows]

    def get_flisr_incident(self, incident_id: str) -> FlisrIncidentRecord | None:
        """Return one persisted FLISR incident by identifier, if present."""
        self._require_open()
        row = self._conn.execute(
            "SELECT payload_json FROM flisr_incidents WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()
        return self._row_to_flisr_incident(row) if row is not None else None

    def _update_flisr_incident(
        self,
        conn: sqlite3.Connection,
        record: FlisrIncidentRecord,
    ) -> None:
        conn.execute(
            """
            UPDATE flisr_incidents
            SET status = ?, operator_id = ?, operator_notes = ?,
                switching_authorized = ?, payload_json = ?, updated_at_utc = ?
            WHERE incident_id = ?
            """,
            (
                record.status.value,
                record.operator_id,
                record.operator_notes,
                int(record.switching_authorized),
                record.model_dump_json(),
                utc_now().isoformat(),
                record.incident_id,
            ),
        )

    def approve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        """Explicitly approve simulated switching after physics safety checks."""
        self._require_open()
        if not operator_id.strip():
            raise ValueError("operator_id must be non-empty")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM flisr_incidents WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"FLISR incident '{incident_id}' does not exist")
            record = self._row_to_flisr_incident(row)
            if record.status is not FlisrIncidentStatus.AWAITING_APPROVAL:
                raise ValueError(
                    f"FLISR incident '{incident_id}' is {record.status.value} "
                    "and cannot be approved"
                )
            safety = record.plan.protection_safety
            if not (
                record.plan.radiality_verified
                and record.plan.powerflow_verified
                and safety is not None
                and safety.all_checks_passed
            ):
                raise ValueError(
                    "FLISR incident cannot be approved: protection/physics "
                    "verification checks did not pass"
                )
            now = utc_now()
            entry = f"APPROVED by {operator_id}" + (f": {notes}" if notes else "")
            updated = record.model_copy(
                update={
                    "status": FlisrIncidentStatus.APPROVED_SWITCHING_SIMULATED,
                    "operator_id": operator_id,
                    "operator_notes": _append_note(record.operator_notes, entry),
                    "approved_at_utc": now,
                    "switching_authorized": True,
                }
            )
            self._update_flisr_incident(conn, updated)
            return updated

    def reject_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        """Explicitly reject the switching plan into REJECTED_MANUAL_HOLD."""
        self._require_open()
        if not operator_id.strip():
            raise ValueError("operator_id must be non-empty")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM flisr_incidents WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"FLISR incident '{incident_id}' does not exist")
            record = self._row_to_flisr_incident(row)
            if record.status is not FlisrIncidentStatus.AWAITING_APPROVAL:
                raise ValueError(
                    f"FLISR incident '{incident_id}' is {record.status.value} "
                    "and cannot be rejected"
                )
            entry = f"MANUAL_HOLD by {operator_id}" + (
                f": {notes}" if notes else ""
            )
            updated = record.model_copy(
                update={
                    "status": FlisrIncidentStatus.REJECTED_MANUAL_HOLD,
                    "operator_id": operator_id,
                    "operator_notes": _append_note(record.operator_notes, entry),
                    "switching_authorized": False,
                }
            )
            self._update_flisr_incident(conn, updated)
            return updated

    def resolve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        """Close an approved/manual-hold FLISR incident with field notes."""
        self._require_open()
        if not operator_id.strip():
            raise ValueError("operator_id must be non-empty")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM flisr_incidents WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"FLISR incident '{incident_id}' does not exist")
            record = self._row_to_flisr_incident(row)
            if record.status not in (
                FlisrIncidentStatus.APPROVED_SWITCHING_SIMULATED,
                FlisrIncidentStatus.REJECTED_MANUAL_HOLD,
            ):
                raise ValueError(
                    f"FLISR incident '{incident_id}' is {record.status.value} "
                    "and cannot be resolved"
                )
            now = utc_now()
            entry = f"RESOLVED by {operator_id}" + (f": {notes}" if notes else "")
            updated = record.model_copy(
                update={
                    "status": FlisrIncidentStatus.RESOLVED,
                    "operator_id": operator_id,
                    "operator_notes": _append_note(record.operator_notes, entry),
                    "resolved_at_utc": now,
                }
            )
            self._update_flisr_incident(conn, updated)
            return updated

    # ------------------- NTL field-inspection case lifecycle ---------------- #
    @staticmethod
    def _row_to_ntl_case(row: sqlite3.Row) -> NtlInspectionCase:
        return NtlInspectionCase.model_validate_json(str(row["payload_json"]))

    def save_ntl_inspection_case(self, record: NtlInspectionCase) -> bool:
        """Persist one NTL case idempotently, updating metrics on repeat.

        Returns True when a new case row is inserted and False when an
        existing row (keyed by deterministic ``case_id``) has its metrics
        refreshed without touching its lifecycle status or audit fields.
        """
        self._require_open()
        if record.auto_disconnect is not False:
            raise ValueError("NTL inspection case must keep auto_disconnect=False")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM ntl_inspection_cases WHERE case_id = ?",
                (record.case_id,),
            ).fetchone()
            now = utc_now()
            if row is None:
                payload = record.model_copy(
                    update={
                        "created_at_utc": record.created_at_utc,
                        "updated_at_utc": now,
                        "auto_disconnect": False,
                    }
                )
                conn.execute(
                    """
                    INSERT INTO ntl_inspection_cases
                        (case_id, feeder_id, meter_id, bus_id, dt_zone_id,
                         root_cause_class, status, recommended_team, priority_score,
                         auto_disconnect, dispatcher_id, crew_id, dispatched_at_utc,
                         inspector_id, outcome, closed_at_utc, payload_json,
                         created_at_utc, updated_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.case_id,
                        payload.feeder_id,
                        payload.meter_id,
                        payload.bus_id,
                        payload.dt_zone_id,
                        payload.root_cause_class.value,
                        payload.status.value,
                        payload.recommended_team.value,
                        payload.priority_score,
                        payload.dispatcher_id,
                        payload.crew_id,
                        (
                            payload.dispatched_at_utc.isoformat()
                            if payload.dispatched_at_utc is not None
                            else None
                        ),
                        payload.inspector_id,
                        payload.outcome.value if payload.outcome is not None else None,
                        (
                            payload.closed_at_utc.isoformat()
                            if payload.closed_at_utc is not None
                            else None
                        ),
                        payload.model_dump_json(),
                        payload.created_at_utc.isoformat(),
                        payload.updated_at_utc.isoformat(),
                    ),
                )
                return True
            existing = self._row_to_ntl_case(row)
            merged = existing.model_copy(
                update={
                    "bus_id": record.bus_id,
                    "dt_zone_id": record.dt_zone_id,
                    "priority_score": record.priority_score,
                    "class_probabilities": dict(record.class_probabilities),
                    "attributed_kwh": record.attributed_kwh,
                    "estimated_revenue_at_risk_usd": record.estimated_revenue_at_risk_usd,
                    "recommended_team": record.recommended_team,
                    "recommended_action": record.recommended_action,
                    "evidence": dict(record.evidence),
                    "auto_disconnect": False,
                    "updated_at_utc": now,
                }
            )
            conn.execute(
                """
                UPDATE ntl_inspection_cases
                SET bus_id = ?, dt_zone_id = ?, recommended_team = ?,
                    priority_score = ?, payload_json = ?, updated_at_utc = ?
                WHERE case_id = ?
                """,
                (
                    merged.bus_id,
                    merged.dt_zone_id,
                    merged.recommended_team.value,
                    merged.priority_score,
                    merged.model_dump_json(),
                    now.isoformat(),
                    merged.case_id,
                ),
            )
            return False

    def get_ntl_inspection_case(self, case_id: str) -> NtlInspectionCase | None:
        self._require_open()
        row = self._conn.execute(
            "SELECT payload_json FROM ntl_inspection_cases WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        return self._row_to_ntl_case(row) if row is not None else None

    def list_ntl_inspection_cases(
        self,
        *,
        root_cause: NtlRootCauseClass | str | None = None,
        status: NtlInspectionStatus | str | None = None,
        limit: int = 100,
    ) -> list[NtlInspectionCase]:
        """Return durable NTL inspection cases priority-sorted descending."""
        self._require_open()
        if limit <= 0:
            return []
        clauses: list[str] = []
        params: list[object] = []
        root_value = (
            root_cause.value
            if isinstance(root_cause, NtlRootCauseClass)
            else (str(root_cause) if root_cause is not None else "")
        )
        if root_value and root_value != "ALL":
            clauses.append("root_cause_class = ?")
            params.append(root_value)
        status_value = (
            status.value
            if isinstance(status, NtlInspectionStatus)
            else (str(status) if status is not None else "")
        )
        if status_value and status_value != "ALL":
            if status_value == "CLOSED":
                clauses.append(
                    "status IN ('CONFIRMED_THEFT', 'CONFIRMED_METER_FAULT', "
                    "'CONFIRMED_BILLING_ERROR', 'CLEARED_NO_ISSUE')"
                )
            else:
                clauses.append("status = ?")
                params.append(status_value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self._conn.execute(
            f"""
            SELECT payload_json FROM ntl_inspection_cases{where}
            ORDER BY priority_score DESC, meter_id ASC, rowid ASC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [self._row_to_ntl_case(row) for row in rows]

    def dispatch_ntl_inspection_case(
        self,
        case_id: str,
        dispatcher_id: str,
        crew_id: str,
        notes: str = "",
    ) -> NtlInspectionCase:
        """Transition OPEN_FOR_INVESTIGATION -> DISPATCHED_TO_FIELD."""
        self._require_open()
        if not dispatcher_id.strip():
            raise ValueError("dispatcher_id must be non-empty")
        if not crew_id.strip():
            raise ValueError("crew_id must be non-empty")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM ntl_inspection_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"NTL inspection case '{case_id}' does not exist")
            record = self._row_to_ntl_case(row)
            if record.status is not NtlInspectionStatus.OPEN_FOR_INVESTIGATION:
                raise ValueError(
                    f"NTL inspection case '{case_id}' is {record.status.value} "
                    "and cannot be dispatched"
                )
            now = utc_now()
            entry = f"DISPATCHED by {dispatcher_id} to crew {crew_id}"
            if notes:
                entry += f": {notes}"
            updated = record.model_copy(
                update={
                    "status": NtlInspectionStatus.DISPATCHED_TO_FIELD,
                    "dispatcher_id": dispatcher_id,
                    "crew_id": crew_id,
                    "dispatched_at_utc": now,
                    "updated_at_utc": now,
                    "notes": _append_note(record.notes, entry),
                    "auto_disconnect": False,
                }
            )
            conn.execute(
                """
                UPDATE ntl_inspection_cases
                SET status = ?, dispatcher_id = ?, crew_id = ?,
                    dispatched_at_utc = ?, payload_json = ?, updated_at_utc = ?
                WHERE case_id = ?
                """,
                (
                    updated.status.value,
                    dispatcher_id,
                    crew_id,
                    now.isoformat(),
                    updated.model_dump_json(),
                    now.isoformat(),
                    case_id,
                ),
            )
            return updated

    def close_ntl_inspection_case(
        self,
        case_id: str,
        inspector_id: str,
        outcome: NtlInspectionStatus | str,
        notes: str = "",
    ) -> NtlInspectionCase:
        """Close an open/dispatched case into one of four terminal outcomes."""
        self._require_open()
        if not inspector_id.strip():
            raise ValueError("inspector_id must be non-empty")
        outcome_status = (
            outcome
            if isinstance(outcome, NtlInspectionStatus)
            else NtlInspectionStatus(str(outcome))
        )
        if not is_terminal_ntl_status(outcome_status):
            raise ValueError(
                f"NTL inspection outcome must be a terminal closure state: {outcome}"
            )
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM ntl_inspection_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"NTL inspection case '{case_id}' does not exist")
            record = self._row_to_ntl_case(row)
            if is_terminal_ntl_status(record.status):
                raise ValueError(
                    f"NTL inspection case '{case_id}' is already "
                    f"{record.status.value} and cannot be closed"
                )
            if record.status not in (
                NtlInspectionStatus.OPEN_FOR_INVESTIGATION,
                NtlInspectionStatus.DISPATCHED_TO_FIELD,
            ):
                raise ValueError(
                    f"NTL inspection case '{case_id}' is {record.status.value} "
                    "and cannot be closed"
                )
            now = utc_now()
            entry = f"CLOSED by {inspector_id} -> {outcome_status.value}"
            if notes:
                entry += f": {notes}"
            updated = record.model_copy(
                update={
                    "status": outcome_status,
                    "outcome": outcome_status,
                    "inspector_id": inspector_id,
                    "closed_at_utc": now,
                    "updated_at_utc": now,
                    "notes": _append_note(record.notes, entry),
                    "auto_disconnect": False,
                }
            )
            conn.execute(
                """
                UPDATE ntl_inspection_cases
                SET status = ?, inspector_id = ?, outcome = ?,
                    closed_at_utc = ?, payload_json = ?, updated_at_utc = ?
                WHERE case_id = ?
                """,
                (
                    updated.status.value,
                    inspector_id,
                    outcome_status.value,
                    now.isoformat(),
                    updated.model_dump_json(),
                    now.isoformat(),
                    case_id,
                ),
            )
            return updated

    # ---------------------- microgrid advisory outbox ---------------------- #
    @staticmethod
    def _row_to_microgrid_advisory(row: sqlite3.Row) -> MicrogridAdvisory:
        return MicrogridAdvisory.model_validate_json(str(row["payload_json"]))

    def save_microgrid_advisory(self, record: MicrogridAdvisory) -> bool:
        """Persist one microgrid advisory idempotently (duplicate keys ignored)."""
        self._require_open()
        payload_json = record.model_dump_json()
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO microgrid_advisories
                (advisory_id, idempotency_key, feeder_id, sim_step, timestamp_utc,
                 interface_tag, condition, message, recommendation, sync_status,
                 synced_at_utc, payload_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.advisory_id,
                record.idempotency_key,
                record.feeder_id,
                record.sim_step,
                record.timestamp_utc.isoformat(),
                record.interface_tag,
                record.condition,
                record.message,
                record.recommendation,
                record.sync_status.value,
                (
                    record.synced_at_utc.isoformat()
                    if record.synced_at_utc is not None
                    else None
                ),
                payload_json,
                utc_now().isoformat(),
            ),
        )
        return bool(cursor.rowcount == 1)

    def list_microgrid_advisories(
        self,
        sync_status: MicrogridAdvisorySyncStatus | None = None,
        limit: int = 100,
    ) -> list[MicrogridAdvisory]:
        self._require_open()
        if limit <= 0:
            return []
        if sync_status is None:
            rows = self._conn.execute(
                "SELECT payload_json FROM microgrid_advisories ORDER BY rowid ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT payload_json FROM microgrid_advisories
                WHERE sync_status = ?
                ORDER BY rowid ASC LIMIT ?
                """,
                (sync_status.value, int(limit)),
            ).fetchall()
        return [self._row_to_microgrid_advisory(row) for row in rows]

    def fetch_pending_microgrid_advisories(self, limit: int = 50) -> list[MicrogridAdvisory]:
        return self.list_microgrid_advisories(
            MicrogridAdvisorySyncStatus.PENDING, limit=limit
        )

    def pending_microgrid_advisory_count(self) -> int:
        self._require_open()
        row = self._conn.execute(
            "SELECT COUNT(*) FROM microgrid_advisories WHERE sync_status = 'PENDING'"
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def mark_microgrid_advisory_synced(
        self, advisory_id: str, synced_at_utc: datetime
    ) -> bool:
        """Mark one pending microgrid advisory SYNCED; False if already synced."""
        self._require_open()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM microgrid_advisories WHERE advisory_id = ?",
                (advisory_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"microgrid advisory '{advisory_id}' does not exist")
            record = self._row_to_microgrid_advisory(row)
            if record.sync_status is MicrogridAdvisorySyncStatus.SYNCED:
                return False
            updated = record.model_copy(
                update={
                    "sync_status": MicrogridAdvisorySyncStatus.SYNCED,
                    "synced_at_utc": synced_at_utc,
                }
            )
            conn.execute(
                """
                UPDATE microgrid_advisories
                SET sync_status = 'SYNCED', synced_at_utc = ?, payload_json = ?
                WHERE advisory_id = ?
                """,
                (
                    synced_at_utc.isoformat(),
                    updated.model_dump_json(),
                    advisory_id,
                ),
            )
            return True

    # --------------------------- connectivity audit ------------------------- #
    def log_connectivity_transition(
        self,
        previous_mode: ConnectivityMode,
        new_mode: ConnectivityMode,
        reason: str,
    ) -> None:
        self._require_open()
        with self._transaction() as conn:
            depth_row = conn.execute(
                "SELECT COUNT(*) FROM outbox_queue WHERE state = 'PENDING'"
            ).fetchone()
            depth = int(depth_row[0]) if depth_row is not None else 0
            conn.execute(
                """
                INSERT INTO connectivity_audit
                    (timestamp_utc, previous_mode, new_mode, pending_queue_depth, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    utc_now().isoformat(),
                    previous_mode.value,
                    new_mode.value,
                    depth,
                    reason,
                ),
            )

    def list_connectivity_audit(self) -> list[ConnectivityAuditEntry]:
        self._require_open()
        rows = self._conn.execute(
            """
            SELECT id, timestamp_utc, previous_mode, new_mode, pending_queue_depth, reason
            FROM connectivity_audit
            ORDER BY id ASC
            """
        ).fetchall()
        return [
            ConnectivityAuditEntry(
                id=int(row["id"]),
                timestamp_utc=_parse_utc(str(row["timestamp_utc"])),
                previous_mode=ConnectivityMode(str(row["previous_mode"])),
                new_mode=ConnectivityMode(str(row["new_mode"])),
                pending_queue_depth=int(row["pending_queue_depth"]),
                reason=str(row["reason"]),
            )
            for row in rows
        ]

    # ----------------------- MCPTT escalation transcripts ------------------- #
    def save_escalation(
        self,
        escalation_id: str,
        alert_id: str,
        timestamp_utc: datetime,
        payload_json: str,
    ) -> bool:
        """Persist one MCPTT escalation transcript idempotently."""
        self._require_open()
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO escalations
                (escalation_id, alert_id, timestamp_utc, payload_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                escalation_id,
                alert_id,
                timestamp_utc.isoformat(),
                payload_json,
                utc_now().isoformat(),
            ),
        )
        return bool(cursor.rowcount == 1)

    def list_escalation_payloads(
        self, alert_id: str | None = None, limit: int = 100
    ) -> list[str]:
        """Return persisted escalation transcript JSON payloads in FIFO order."""
        self._require_open()
        if limit <= 0:
            return []
        if alert_id is None:
            rows = self._conn.execute(
                "SELECT payload_json FROM escalations ORDER BY rowid ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT payload_json FROM escalations
                WHERE alert_id = ?
                ORDER BY rowid ASC
                LIMIT ?
                """,
                (alert_id, int(limit)),
            ).fetchall()
        return [str(row["payload_json"]) for row in rows]

    def escalation_count(self) -> int:
        self._require_open()
        row = self._conn.execute("SELECT COUNT(*) FROM escalations").fetchone()
        return int(row[0]) if row is not None else 0

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("OfflineEdgeStore is closed")


class OfflineResilienceManager:
    """Connectivity state machine + store-and-forward outbox drainer."""

    def __init__(
        self,
        store: OfflineEdgeStore,
        cloud_sink: CloudSyncSink,
        config: OfflineSyncConfig | DecisionEngineConfig | None = None,
        *,
        max_retry_attempts: int | None = None,
        default_batch_size: int | None = None,
        initial_mode: ConnectivityMode = ConnectivityMode.ONLINE,
    ) -> None:
        if isinstance(config, DecisionEngineConfig):
            sync_config = config.offline_sync
        elif isinstance(config, OfflineSyncConfig):
            sync_config = config
        else:
            sync_config = OfflineSyncConfig()
        retries = (
            max_retry_attempts
            if max_retry_attempts is not None
            else sync_config.max_retry_attempts
        )
        batch = (
            default_batch_size
            if default_batch_size is not None
            else sync_config.default_batch_size
        )
        if retries < 1:
            raise ValueError(f"max_retry_attempts must be >= 1: {retries}")
        if batch < 1:
            raise ValueError(f"default_batch_size must be >= 1: {batch}")
        self._store = store
        self._cloud_sink = cloud_sink
        self._max_retry_attempts = retries
        self._default_batch_size = batch
        self._mode = initial_mode

    @property
    def store(self) -> OfflineEdgeStore:
        return self._store

    @property
    def cloud_sink(self) -> CloudSyncSink:
        return self._cloud_sink

    @property
    def mode(self) -> ConnectivityMode:
        return self._mode

    @property
    def connectivity_mode(self) -> ConnectivityMode:
        return self._mode

    @property
    def max_retry_attempts(self) -> int:
        return self._max_retry_attempts

    @property
    def default_batch_size(self) -> int:
        return self._default_batch_size

    def _transition(self, new_mode: ConnectivityMode, reason: str) -> None:
        previous = self._mode
        if previous is new_mode:
            return
        self._mode = new_mode
        self._store.log_connectivity_transition(previous, new_mode, reason)

    def set_offline(self, reason: str = "cloud_link_lost") -> None:
        """Transition to OFFLINE and log the connectivity audit entry."""
        self._transition(ConnectivityMode.OFFLINE, reason)

    def queue_microgrid_advisory(self, record: MicrogridAdvisory) -> bool:
        """Persist one microgrid advisory into the SQLite WAL outbox."""
        return self._store.save_microgrid_advisory(record)

    def acknowledge_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        return self._store.acknowledge_alert(alert_id, operator_id, notes)

    def resolve_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        return self._store.resolve_alert(alert_id, operator_id, notes)

    def ingest_step(
        self, frame: TelemetryFrame, decision: FusedDecisionSnapshot
    ) -> StepPersistenceResult:
        telemetry_saved = self._store.save_telemetry(frame)
        decision_saved = self._store.save_decision(decision)
        persisted = 0
        duplicates = 0
        alert_ids: list[str] = []
        for alert in decision.alerts:
            queued = (
                alert
                if alert.sync_status is SyncStatus.LOCAL_QUEUED
                else alert.model_copy(update={"sync_status": SyncStatus.LOCAL_QUEUED})
            )
            alert_ids.append(queued.alert_id)
            if self._store.persist_and_enqueue_alert(
                queued, decision.feeder_id, decision.sim_step
            ):
                persisted += 1
            else:
                duplicates += 1
        if self._mode is ConnectivityMode.ONLINE:
            self._drain_pending()
        return StepPersistenceResult(
            telemetry_saved=telemetry_saved,
            decision_saved=decision_saved,
            alerts_persisted=persisted,
            alerts_duplicate=duplicates,
            pending_outbox=self._store.pending_outbox_count(),
            alert_ids=tuple(alert_ids),
        )

    def _drain_pending(self) -> SyncDrainReport:
        attempted = 0
        synced = 0
        failed = 0
        dead_lettered = 0
        failure: str | None = None
        while True:
            batch = self._store.fetch_pending_outbox(limit=self._default_batch_size)
            if not batch:
                break
            for record in batch:
                attempted += 1
                envelope = record.envelope()
                try:
                    accepted = bool(
                        self._cloud_sink.push_alert(envelope, record.idempotency_key)
                    )
                    if not accepted:
                        raise RuntimeError("cloud sink rejected alert delivery")
                except Exception as exc:  # transport sinks may raise library errors
                    failure = f"{type(exc).__name__}: {exc}"
                    new_state = self._store.record_outbox_failure(
                        record.seq_id, failure, self._max_retry_attempts
                    )
                    failed += 1
                    if new_state == "DEAD_LETTER":
                        dead_lettered += 1
                    break
                self._store.mark_outbox_synced(record.seq_id, record.alert_id, utc_now())
                synced += 1
            if failure is not None:
                break
        # Drain buffered microgrid advisories through the same idempotent outbox.
        mg_attempted = 0
        mg_synced = 0
        mg_duplicates = 0
        if failure is None and self._mode is not ConnectivityMode.OFFLINE:
            while True:
                pending_advisories = self._store.fetch_pending_microgrid_advisories(
                    limit=self._default_batch_size
                )
                if not pending_advisories:
                    break
                for advisory in pending_advisories:
                    mg_attempted += 1
                    try:
                        pusher = getattr(
                            self._cloud_sink, "push_microgrid_advisory", None
                        )
                        if callable(pusher):
                            accepted = bool(pusher(advisory, advisory.idempotency_key))
                            if not accepted:
                                raise RuntimeError(
                                    "cloud sink rejected microgrid advisory delivery"
                                )
                        if self._store.mark_microgrid_advisory_synced(
                            advisory.advisory_id, utc_now()
                        ):
                            mg_synced += 1
                        else:
                            mg_duplicates += 1
                    except Exception as exc:
                        failure = f"{type(exc).__name__}: {exc}"
                        break
                if failure is not None:
                    break
            mg_duplicates += int(
                getattr(self._cloud_sink, "microgrid_duplicate_delivery_count", 0)
            )
        remaining = self._store.pending_outbox_count()
        mg_remaining = self._store.pending_microgrid_advisory_count()
        if failure is not None:
            self._transition(ConnectivityMode.OFFLINE, f"sync_failed: {failure}")
        elif remaining == 0 and mg_remaining == 0 and self._mode is ConnectivityMode.SYNCING:
            self._transition(ConnectivityMode.ONLINE, "outbox_drained")
        return SyncDrainReport(
            attempted=attempted,
            synced=synced,
            failed=failed,
            dead_lettered=dead_lettered,
            remaining_pending=remaining,
            final_mode=self._mode,
            microgrid_advisories_attempted=mg_attempted,
            microgrid_advisories_synced=mg_synced,
            microgrid_advisories_pending=mg_remaining,
            microgrid_advisories_duplicates=mg_duplicates,
        )

    def sync_pending(self) -> SyncDrainReport:
        """Idempotently drain pending outbox rows while online/syncing."""
        if self._mode is ConnectivityMode.OFFLINE:
            return SyncDrainReport(
                attempted=0,
                synced=0,
                failed=0,
                dead_lettered=0,
                remaining_pending=self._store.pending_outbox_count(),
                final_mode=ConnectivityMode.OFFLINE,
                microgrid_advisories_pending=self._store.pending_microgrid_advisory_count(),
            )
        return self._drain_pending()

    def reconnect_and_sync(
        self, reason: str = "cloud_link_restored"
    ) -> SyncDrainReport:
        """Transition OFFLINE -> SYNCING, drain FIFO outbox, then ONLINE."""
        if self._mode is not ConnectivityMode.SYNCING:
            self._transition(ConnectivityMode.SYNCING, reason)
        return self._drain_pending()
