"""Bounded, persisted request/reply queue for outbound local connectors."""
import hashlib
import json
import secrets
import time
from threading import BoundedSemaphore
from datetime import datetime, timedelta
from decimal import Decimal
from app.core.database import SessionLocal
from app.models.connector import SourceConnector, ConnectorTask

OPERATIONS = {"test", "discover", "count", "open", "fetch", "close", "stage_and_upload", "preflight"}
TASK_TIMEOUT = 120
DIRECT_STAGE_TIMEOUT = 900
ONLINE_WINDOW = timedelta(seconds=45)
UNIVERSAL_PREFIX = "project:"
LOCAL_AGENT_ENGINES = {"SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE"}
_waiting = BoundedSemaphore(8)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def universal_connector_id(project_id: str) -> str:
    """One Universal Local Connector Agent is paired per project (no per-source .env downloads)."""
    return f"{UNIVERSAL_PREFIX}{project_id}"


def is_universal(connector_source_id: str | None) -> bool:
    return str(connector_source_id or "").startswith(UNIVERSAL_PREFIX)


def universal_agent_info(project_id: str, db=None) -> dict:
    def _read(session):
        row = session.get(SourceConnector, universal_connector_id(project_id))
        if row is None:
            return {"paired": False, "status": "UNPAIRED", "last_seen": None}
        if row.enabled != "ENABLED":
            return {"paired": False, "status": "REVOKED", "last_seen": None}
        online = bool(row.last_seen and datetime.utcnow() - row.last_seen < ONLINE_WINDOW)
        return {"paired": True, "status": "ONLINE" if online else "OFFLINE",
                "last_seen": row.last_seen.isoformat() if row.last_seen else None}
    if db is not None:
        return _read(db)
    with SessionLocal() as session:
        return _read(session)


def connector_info(source_id):
    from app.models.entities import MigrationSource

    with SessionLocal() as db:
        row = db.get(SourceConnector, source_id)
        if row is None or row.enabled != "ENABLED":
            # Fall back to the project's Universal Agent when it is online (local/on-prem engines only),
            # so DISCOVER / EXTRACT run through the same agent without a per-source registration.
            src = db.get(MigrationSource, source_id)
            if src is not None and str(src.engine or "SQLSERVER").upper() in LOCAL_AGENT_ENGINES:
                universal = universal_agent_info(src.project_id, db)
                if universal["status"] == "ONLINE":
                    return {"mode": "CONNECTOR", "status": "ONLINE", "universal": True, "last_seen": universal["last_seen"]}
            return {"mode": "DIRECT", "status": "REVOKED" if row and row.enabled == "REVOKED" else "DIRECT"}
        online = row.last_seen and datetime.utcnow() - row.last_seen < ONLINE_WINDOW
        return {"mode": "CONNECTOR", "status": "ONLINE" if online else "OFFLINE", "last_seen": row.last_seen}


def request(source_id, operation, payload=None):
    # Leave API worker capacity available for agent polls and result delivery.
    if not _waiting.acquire(blocking=False):
        raise RuntimeError("CONNECTOR_BUSY: Too many source operations are active. Retry when an operation finishes.")
    try:
        return _request(source_id, operation, payload)
    finally:
        _waiting.release()


def _request(source_id, operation, payload=None):
    if operation not in OPERATIONS:
        raise ValueError("Unsupported connector operation")
    if connector_info(source_id)["status"] != "ONLINE":
        raise RuntimeError("CONNECTOR_OFFLINE: Start the registered local connector, then test the source again.")
    task_id = secrets.token_hex(16)
    effective_timeout = DIRECT_STAGE_TIMEOUT if operation == "stage_and_upload" else TASK_TIMEOUT
    with SessionLocal() as db:
        db.add(ConnectorTask(id=task_id, source_id=source_id, operation=operation,
                            payload=json.dumps(payload or {}), status="QUEUED",
                            expires_at=datetime.utcnow() + timedelta(seconds=effective_timeout)))
        db.commit()
    deadline = time.monotonic() + effective_timeout
    poll_interval = 2.0 if operation == "stage_and_upload" else 0.5
    try:
        while time.monotonic() < deadline:
            try:
                with SessionLocal() as db:
                    task = db.get(ConnectorTask, task_id)
                    if task is None:
                        pass
                    elif task.status == "CANCELLED":
                        raise RuntimeError("CONNECTOR_CANCELLED: The connector was revoked or the task expired.")
                    elif task.status == "FAILED":
                        raise RuntimeError(json.loads(task.result)["error"])
                    elif task.status == "COMPLETED":
                        return json.loads(task.result)
            except RuntimeError:
                raise
            except Exception:
                pass
            time.sleep(poll_interval)
        raise RuntimeError("CONNECTOR_TIMEOUT: No result received. Check the local connector and retry the operation.")
    finally:
        # Source rows are transient transport data, not permanent application logs.
        try:
            with SessionLocal() as db:
                task = db.get(ConnectorTask, task_id)
                if task:
                    db.delete(task)
                    db.commit()
        except Exception:
            pass


def decode_value(value):
    if not isinstance(value, dict):
        return value
    kind, raw = value.get("kind"), value.get("value")
    if kind == "decimal":
        return Decimal(raw)
    if kind == "bytes":
        return bytes.fromhex(raw)
    if kind == "datetime":
        return datetime.fromisoformat(raw)
    if kind == "date":
        from datetime import date
        return date.fromisoformat(raw)
    if kind == "time":
        from datetime import time as time_type
        return time_type.fromisoformat(raw)
    raise ValueError("Unsupported connector value type")


class TableStream:
    """Maintain one local SQL cursor; fetches never repeat OFFSET queries."""
    def __init__(self, source_id, obj, columns, max_rows=None, watermark_col=None, watermark_val=None):
        self.source_id = source_id
        self.payload = {
            "schema": obj.schema_name,
            "table": obj.object_name,
            "columns": [c.column_name for c in columns],
            "max_rows": max_rows,
            "watermark_column": watermark_col,
            "watermark_value": str(watermark_val) if watermark_val is not None else None,
        }
        self.stream_id = None

    def __enter__(self):
        self.stream_id = request(self.source_id, "open", self.payload)["stream_id"]
        return self

    def fetchmany(self, size):
        result = request(self.source_id, "fetch", {"stream_id": self.stream_id,
                                                 "size": min(max(int(size), 1), 20000)})
        return [tuple(decode_value(v) for v in row) for row in result["rows"]]

    def __exit__(self, *args):
        try:
            request(self.source_id, "close", {"stream_id": self.stream_id})
        except RuntimeError:
            pass  # Agent also closes abandoned cursors after its idle deadline.
