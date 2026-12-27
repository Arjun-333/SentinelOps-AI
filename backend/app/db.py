import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from app.config import Config

_db_lock = threading.RLock()
_current_db_path: Optional[Path] = None


def set_db_path(path: Path | str) -> None:
    """Override the SQLite database path (useful for tests)."""
    global _current_db_path
    _current_db_path = Path(path)


def get_db_path() -> Path:
    return _current_db_path or Config.DB_PATH


@contextmanager
def connect() -> Generator[sqlite3.Connection, None, None]:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _db_lock:
        conn = sqlite3.connect(str(db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


_connect = connect


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db(seed_runbooks_path: Optional[Path] = None) -> None:
    """Create all tables and seed default runbooks if the runbooks table is empty."""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runbooks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runbook_embeddings (
                runbook_id TEXT NOT NULL,
                model TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                vector_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (runbook_id, model),
                FOREIGN KEY (runbook_id) REFERENCES runbooks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS custom_incidents (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                severity TEXT NOT NULL,
                service TEXT NOT NULL,
                description TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS postmortems (
                id TEXT PRIMARY KEY,
                incident_id TEXT NOT NULL,
                incident_name TEXT NOT NULL,
                service TEXT NOT NULL,
                severity TEXT NOT NULL,
                mode TEXT NOT NULL,
                model TEXT,
                confidence REAL NOT NULL DEFAULT 0.0,
                detection_json TEXT,
                rca_json TEXT,
                retrieved_docs_json TEXT,
                remediation TEXT,
                postmortem_markdown TEXT NOT NULL,
                conversations_json TEXT,
                ssh_commands_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS incident_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                incident_id TEXT,
                service TEXT,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                service TEXT NOT NULL,
                severity TEXT NOT NULL,
                status TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                alert_count INTEGER NOT NULL DEFAULT 1,
                labels_json TEXT NOT NULL DEFAULT '{}',
                annotations_json TEXT NOT NULL DEFAULT '{}',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                logs_json TEXT NOT NULL DEFAULT '[]',
                thread_id TEXT,
                detection_json TEXT,
                rca_json TEXT,
                retrieved_docs_json TEXT,
                proposed_action_json TEXT,
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                node_telemetry_json TEXT NOT NULL DEFAULT '[]',
                execution_json TEXT,
                verification_json TEXT,
                conversations_json TEXT NOT NULL DEFAULT '[]',
                remediation TEXT,
                resolution_note TEXT,
                postmortem_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_incidents_fingerprint_status
                ON incidents(fingerprint, status);
            CREATE INDEX IF NOT EXISTS idx_incidents_status_created
                ON incidents(status, created_at DESC);

            CREATE TABLE IF NOT EXISTS incident_approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                operator TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                dry_run INTEGER NOT NULL DEFAULT 0,
                action_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (incident_id) REFERENCES incidents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id TEXT,
                thread_id TEXT,
                node_name TEXT NOT NULL,
                mode TEXT NOT NULL,
                model TEXT,
                latency_ms REAL NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                est_cost_usd REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'ok',
                error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS lg_checkpoints (
                thread_id TEXT NOT NULL,
                checkpoint_ns TEXT NOT NULL DEFAULT '',
                checkpoint_id TEXT NOT NULL,
                parent_checkpoint_id TEXT,
                checkpoint_type TEXT NOT NULL,
                checkpoint_blob BLOB NOT NULL,
                metadata_type TEXT NOT NULL,
                metadata_blob BLOB NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
            );

            CREATE TABLE IF NOT EXISTS lg_writes (
                thread_id TEXT NOT NULL,
                checkpoint_ns TEXT NOT NULL DEFAULT '',
                checkpoint_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                idx INTEGER NOT NULL,
                channel TEXT NOT NULL,
                value_type TEXT NOT NULL,
                value_blob BLOB NOT NULL,
                task_path TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
            );
            """
        )

        # Seed any missing built-in runbooks (idempotent via INSERT OR IGNORE)
        source = seed_runbooks_path or Config.RUNBOOKS_PATH
        if source.exists():
            with open(source, "r", encoding="utf-8") as f:
                seed_docs = json.load(f)
            now = _utc_now()
            conn.executemany(
                """
                INSERT OR IGNORE INTO runbooks (id, title, category, tags_json, content, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        doc["id"],
                        doc["title"],
                        doc.get("category", "Runbook"),
                        json.dumps(doc.get("tags", [])),
                        doc["content"],
                        now,
                    )
                    for doc in seed_docs
                ],
            )


# ---------------------------------------------------------------------------
# Runbooks & Cached Embeddings CRUD
# ---------------------------------------------------------------------------
def list_runbooks() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, title, category, tags_json, content, updated_at FROM runbooks ORDER BY updated_at DESC, id ASC"
        ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "tags": json.loads(row["tags_json"]),
            "content": row["content"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]


def upsert_runbook(
    runbook_id: str,
    title: str,
    category: str,
    tags: List[str],
    content: str,
) -> List[Dict[str, Any]]:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO runbooks (id, title, category, tags_json, content, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                category = excluded.category,
                tags_json = excluded.tags_json,
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (runbook_id, title, category, json.dumps(tags), content, _utc_now()),
        )
    return list_runbooks()


def delete_runbook(runbook_id: str) -> Optional[List[Dict[str, Any]]]:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM runbooks WHERE id = ?", (runbook_id,))
        if cursor.rowcount == 0:
            return None
    return list_runbooks()


def compute_content_hash(title: str, tags: List[str], content: str) -> str:
    payload = f"{title}\n{' '.join(sorted(tags))}\n{content}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def get_cached_embeddings(model: str) -> Dict[str, Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT runbook_id, content_hash, vector_json FROM runbook_embeddings WHERE model = ?",
            (model,),
        ).fetchall()
    return {
        row["runbook_id"]: {
            "content_hash": row["content_hash"],
            "vector": json.loads(row["vector_json"]),
        }
        for row in rows
    }


def upsert_embedding(runbook_id: str, model: str, content_hash: str, vector: List[float]) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO runbook_embeddings (runbook_id, model, content_hash, vector_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(runbook_id, model) DO UPDATE SET
                content_hash = excluded.content_hash,
                vector_json = excluded.vector_json,
                updated_at = excluded.updated_at
            """,
            (runbook_id, model, content_hash, json.dumps(vector), _utc_now()),
        )


# ---------------------------------------------------------------------------
# Custom Incidents CRUD (Simulator templates)
# ---------------------------------------------------------------------------
def list_custom_incidents() -> Dict[str, Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, payload_json FROM custom_incidents ORDER BY created_at DESC"
        ).fetchall()
    return {row["id"]: json.loads(row["payload_json"]) for row in rows}


def upsert_custom_incident(incident: Dict[str, Any]) -> Dict[str, Any]:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO custom_incidents (id, name, severity, service, description, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                severity = excluded.severity,
                service = excluded.service,
                description = excluded.description,
                payload_json = excluded.payload_json,
                created_at = excluded.created_at
            """,
            (
                incident["id"],
                incident["name"],
                incident["severity"],
                incident["service"],
                incident.get("description", ""),
                json.dumps(incident),
                _utc_now(),
            ),
        )
    return incident


def delete_custom_incident(incident_id: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM custom_incidents WHERE id = ?", (incident_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Multi-Incident Queue (Fingerprint Deduplication + Durable Lifecycle)
# ---------------------------------------------------------------------------
TERMINAL_STATUSES = ("resolved", "rejected")


def make_fingerprint(service: str, title: str, labels: Optional[Dict[str, Any]] = None) -> str:
    alertname = (labels or {}).get("alertname") or title
    raw = f"{service.strip().lower()}|{str(alertname).strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _row_to_incident(row: sqlite3.Row, include_details: bool = True) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": row["id"],
        "fingerprint": row["fingerprint"],
        "source": row["source"],
        "title": row["title"],
        "service": row["service"],
        "severity": row["severity"],
        "status": row["status"],
        "description": row["description"],
        "alert_count": row["alert_count"],
        "thread_id": row["thread_id"],
        "postmortem_id": row["postmortem_id"],
        "resolution_note": row["resolution_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }
    if include_details:
        data.update(
            {
                "labels": json.loads(row["labels_json"] or "{}"),
                "annotations": json.loads(row["annotations_json"] or "{}"),
                "metrics": json.loads(row["metrics_json"] or "{}"),
                "logs": json.loads(row["logs_json"] or "[]"),
                "detection_report": json.loads(row["detection_json"]) if row["detection_json"] else None,
                "rca_report": json.loads(row["rca_json"]) if row["rca_json"] else None,
                "retrieved_docs": json.loads(row["retrieved_docs_json"]) if row["retrieved_docs_json"] else [],
                "proposed_action": json.loads(row["proposed_action_json"]) if row["proposed_action_json"] else None,
                "tool_calls": json.loads(row["tool_calls_json"] or "[]"),
                "node_telemetry": json.loads(row["node_telemetry_json"] or "[]"),
                "execution": json.loads(row["execution_json"]) if row["execution_json"] else None,
                "verification": json.loads(row["verification_json"]) if row["verification_json"] else None,
                "conversations": json.loads(row["conversations_json"] or "[]"),
                "remediation": row["remediation"] or "",
            }
        )
    return data


def ingest_incident(
    *,
    source: str,
    title: str,
    service: str,
    severity: str,
    description: str = "",
    fingerprint: Optional[str] = None,
    labels: Optional[Dict[str, Any]] = None,
    annotations: Optional[Dict[str, Any]] = None,
    metrics: Optional[Dict[str, Any]] = None,
    logs: Optional[List[Dict[str, Any]]] = None,
) -> tuple[Dict[str, Any], bool]:
    """Create a new incident or deduplicate onto an existing non-terminal incident.

    Returns (incident_dict, created_bool).
    """
    fp = fingerprint or make_fingerprint(service, title, labels)
    now = _utc_now()
    with _connect() as conn:
        existing = conn.execute(
            """
            SELECT * FROM incidents
            WHERE fingerprint = ? AND status NOT IN ('resolved', 'rejected')
            ORDER BY created_at DESC LIMIT 1
            """,
            (fp,),
        ).fetchone()

        if existing:
            conn.execute(
                """
                UPDATE incidents
                SET alert_count = alert_count + 1,
                    severity = ?,
                    description = COALESCE(NULLIF(?, ''), description),
                    updated_at = ?
                WHERE id = ?
                """,
                (severity.upper(), description, now, existing["id"]),
            )
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (existing["id"],)).fetchone()
            return _row_to_incident(row, include_details=True), False

        inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
        thread_id = f"thr-{inc_id.lower()}"
        conn.execute(
            """
            INSERT INTO incidents (
                id, fingerprint, source, title, service, severity, status,
                description, alert_count, labels_json, annotations_json,
                metrics_json, logs_json, thread_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inc_id,
                fp,
                source,
                title,
                service,
                severity.upper(),
                description,
                json.dumps(labels or {}),
                json.dumps(annotations or {}),
                json.dumps(metrics or {}),
                json.dumps(logs or []),
                thread_id,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (inc_id,)).fetchone()
        return _row_to_incident(row, include_details=True), True


def update_incident(incident_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    json_map = {
        "labels": "labels_json",
        "annotations": "annotations_json",
        "metrics": "metrics_json",
        "logs": "logs_json",
        "detection_report": "detection_json",
        "rca_report": "rca_json",
        "retrieved_docs": "retrieved_docs_json",
        "proposed_action": "proposed_action_json",
        "tool_calls": "tool_calls_json",
        "node_telemetry": "node_telemetry_json",
        "execution": "execution_json",
        "verification": "verification_json",
        "conversations": "conversations_json",
    }
    direct_cols = {"status", "severity", "service", "title", "description", "remediation", "resolution_note", "postmortem_id", "resolved_at", "thread_id"}

    assignments: List[str] = ["updated_at = ?"]
    params: List[Any] = [_utc_now()]

    for key, val in fields.items():
        if key in json_map:
            assignments.append(f"{json_map[key]} = ?")
            params.append(json.dumps(val))
        elif key in direct_cols:
            assignments.append(f"{key} = ?")
            params.append(val)

    params.append(incident_id)
    with _connect() as conn:
        cursor = conn.execute(
            f"UPDATE incidents SET {', '.join(assignments)} WHERE id = ?",
            params,
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return _row_to_incident(row, include_details=True)


def list_incidents(status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    with _connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM incidents WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM incidents ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_row_to_incident(row, include_details=False) for row in rows]


def get_incident(incident_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if not row:
            return None
        inc = _row_to_incident(row, include_details=True)
        approvals = conn.execute(
            """
            SELECT id, incident_id, decision, operator, comment, dry_run, action_json, created_at
            FROM incident_approvals WHERE incident_id = ? ORDER BY id DESC
            """,
            (incident_id,),
        ).fetchall()
        inc["approvals"] = [
            {
                "id": a["id"],
                "decision": a["decision"],
                "operator": a["operator"],
                "comment": a["comment"],
                "dry_run": bool(a["dry_run"]),
                "action": json.loads(a["action_json"]) if a["action_json"] else None,
                "created_at": a["created_at"],
            }
            for a in approvals
        ]
        return inc


def record_approval(
    *,
    incident_id: str,
    decision: str,
    operator: str,
    comment: str = "",
    dry_run: bool = False,
    action: Optional[Dict[str, Any]] = None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO incident_approvals (incident_id, decision, operator, comment, dry_run, action_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident_id,
                decision,
                operator,
                comment,
                1 if dry_run else 0,
                json.dumps(action) if action is not None else None,
                _utc_now(),
            ),
        )


def resolve_by_fingerprint(fingerprint: str, note: str = "Resolved by Alertmanager") -> Optional[Dict[str, Any]]:
    now = _utc_now()
    with _connect() as conn:
        existing = conn.execute(
            """
            SELECT id FROM incidents
            WHERE fingerprint = ? AND status NOT IN ('resolved', 'rejected')
            ORDER BY created_at DESC LIMIT 1
            """,
            (fingerprint,),
        ).fetchone()
        if not existing:
            return None
        conn.execute(
            "UPDATE incidents SET status = 'resolved', resolution_note = ?, resolved_at = ?, updated_at = ? WHERE id = ?",
            (note, now, now, existing["id"]),
        )
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (existing["id"],)).fetchone()
        return _row_to_incident(row, include_details=True)


# ---------------------------------------------------------------------------
# Per-Node Real Agent Telemetry
# ---------------------------------------------------------------------------
def record_agent_run(
    *,
    node_name: str,
    mode: str,
    latency_ms: float,
    model: Optional[str] = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    est_cost_usd: float = 0.0,
    status: str = "ok",
    error: Optional[str] = None,
    incident_id: Optional[str] = None,
    thread_id: Optional[str] = None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO agent_runs (
                incident_id, thread_id, node_name, mode, model, latency_ms,
                input_tokens, output_tokens, est_cost_usd, status, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident_id,
                thread_id,
                node_name,
                mode,
                model,
                float(latency_ms),
                int(input_tokens),
                int(output_tokens),
                float(est_cost_usd),
                status,
                error,
                _utc_now(),
            ),
        )


def get_agent_run_metrics() -> Dict[str, Any]:
    with _connect() as conn:
        summary = conn.execute(
            """
            SELECT
                COUNT(*) AS total_node_runs,
                COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                COALESCE(SUM(output_tokens), 0) AS total_output_tokens,
                COALESCE(SUM(est_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                SUM(CASE WHEN mode = 'llm' THEN 1 ELSE 0 END) AS llm_runs,
                SUM(CASE WHEN mode = 'fallback' THEN 1 ELSE 0 END) AS fallback_runs,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_runs
            FROM agent_runs
            """
        ).fetchone()

        by_node = conn.execute(
            """
            SELECT
                node_name,
                COUNT(*) AS runs,
                ROUND(AVG(latency_ms), 2) AS avg_latency_ms,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                ROUND(SUM(est_cost_usd), 6) AS total_cost_usd
            FROM agent_runs
            GROUP BY node_name
            ORDER BY node_name
            """
        ).fetchall()

        by_model = conn.execute(
            """
            SELECT
                COALESCE(model, 'fallback') AS model,
                COUNT(*) AS runs,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                ROUND(SUM(est_cost_usd), 6) AS total_cost_usd
            FROM agent_runs
            GROUP BY COALESCE(model, 'fallback')
            """
        ).fetchall()

    return {
        "total_node_runs": int(summary["total_node_runs"] or 0),
        "llm_runs": int(summary["llm_runs"] or 0),
        "fallback_runs": int(summary["fallback_runs"] or 0),
        "error_runs": int(summary["error_runs"] or 0),
        "total_input_tokens": int(summary["total_input_tokens"] or 0),
        "total_output_tokens": int(summary["total_output_tokens"] or 0),
        "total_cost_usd": round(float(summary["total_cost_usd"] or 0.0), 6),
        "avg_latency_ms": round(float(summary["avg_latency_ms"] or 0.0), 2),
        "by_node": [dict(r) for r in by_node],
        "by_model": [dict(r) for r in by_model],
    }


# ---------------------------------------------------------------------------
# Postmortems History CRUD
# ---------------------------------------------------------------------------
def save_postmortem(record: Dict[str, Any]) -> str:
    pm_id = record.get("id") or f"PM-{uuid.uuid4().hex[:8].upper()}"
    created_at = record.get("created_at") or _utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO postmortems (
                id, incident_id, incident_name, service, severity, mode, model,
                confidence, detection_json, rca_json, retrieved_docs_json,
                remediation, postmortem_markdown, conversations_json,
                ssh_commands_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pm_id,
                record["incident_id"],
                record["incident_name"],
                record["service"],
                record["severity"],
                record.get("mode", "fallback"),
                record.get("model"),
                float(record.get("confidence", 0.0)),
                json.dumps(record.get("detection_report")),
                json.dumps(record.get("rca_report")),
                json.dumps(record.get("retrieved_docs") or []),
                record.get("remediation", ""),
                record.get("postmortem_markdown", ""),
                json.dumps(record.get("conversations") or []),
                json.dumps(record.get("ssh_commands") or []),
                created_at,
            ),
        )
    return pm_id


def _row_to_postmortem(row: sqlite3.Row, include_body: bool = True) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": row["id"],
        "incident_id": row["incident_id"],
        "incident_name": row["incident_name"],
        "service": row["service"],
        "severity": row["severity"],
        "mode": row["mode"],
        "model": row["model"],
        "confidence": row["confidence"],
        "created_at": row["created_at"],
    }
    if include_body:
        data.update(
            {
                "detection_report": json.loads(row["detection_json"]) if row["detection_json"] else None,
                "rca_report": json.loads(row["rca_json"]) if row["rca_json"] else None,
                "retrieved_docs": json.loads(row["retrieved_docs_json"]) if row["retrieved_docs_json"] else [],
                "remediation": row["remediation"] or "",
                "postmortem_markdown": row["postmortem_markdown"],
                "conversations": json.loads(row["conversations_json"]) if row["conversations_json"] else [],
                "ssh_commands": json.loads(row["ssh_commands_json"]) if row["ssh_commands_json"] else [],
            }
        )
    return data


def list_postmortems(limit: int = 50) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM postmortems ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_postmortem(row, include_body=False) for row in rows]


def get_postmortem(postmortem_id: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM postmortems WHERE id = ?", (postmortem_id,)).fetchone()
    return _row_to_postmortem(row, include_body=True) if row else None


def delete_postmortem(postmortem_id: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM postmortems WHERE id = ?", (postmortem_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Incident Events Timeline
# ---------------------------------------------------------------------------
def record_event(
    event_type: str,
    message: str,
    incident_id: Optional[str] = None,
    service: Optional[str] = None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO incident_events (event_type, incident_id, service, message, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_type, incident_id, service, message, _utc_now()),
        )


def list_events(limit: int = 100) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, event_type, incident_id, service, message, created_at FROM incident_events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
