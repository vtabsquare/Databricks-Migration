"""Database adapters that normalize source engines at the extraction boundary."""
from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
import base64
import hashlib
import json
from typing import Any, Iterable

from app.core.config import get_settings
from app.models.entities import MigrationColumn, MigrationObject, MigrationSource


SUPPORTED_ENGINES = ("SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "SNOWFLAKE", "BIGQUERY", "HIVE", "REST_API", "AWS_S3")
DEFAULT_PORTS = {"SQLSERVER": 1433, "POSTGRESQL": 5432, "MYSQL": 3306, "ORACLE": 1521, "SNOWFLAKE": 443, "BIGQUERY": 443, "HIVE": 10000, "REST_API": 443, "AWS_S3": 443}
DEFAULT_SCHEMAS = {"POSTGRESQL": "public", "SNOWFLAKE": "PUBLIC"}

# ---------------------------------------------------------------------------
# Prerequisites & Readiness Agent (preflight) vocabulary
# ---------------------------------------------------------------------------
PREFLIGHT_CHECK_ORDER = ("network", "data", "permissions", "sample")
PREFLIGHT_TITLES = {
    "network": "Apps & Network Reachability",
    "data": "Data & Objects Present",
    "permissions": "Auth & Read Permissions",
    "sample": "Dry-Run Sample Read",
}
PREFLIGHT_PHASES = {"network": "A", "data": "B", "permissions": "B", "sample": "B"}
PREFLIGHT_TARGET_CAP = 25

PREFLIGHT_NETWORK_HINTS = {
    "SQLSERVER": "Start the SQL Server service and enable TCP/IP on port {port} (SQL Server Configuration Manager). On the hosted app, run the Local Connector Agent on the database machine.",
    "POSTGRESQL": "Start PostgreSQL and make sure it listens on port {port} (listen_addresses / pg_hba.conf). On the hosted app, run the Local Connector Agent.",
    "MYSQL": "Start MySQL and make sure it listens on port {port} (bind-address). On the hosted app, run the Local Connector Agent.",
    "ORACLE": "Start the Oracle listener (lsnrctl start) and confirm port {port} is reachable. On the hosted app, run the Local Connector Agent.",
    "HIVE": "Start HiveServer2 (e.g. `docker start hive4`) and confirm Thrift port {port} is published. On the hosted app, run the Local Connector Agent.",
    "SNOWFLAKE": "Check the account host (<org>-<account>.snowflakecomputing.com) and allow outbound HTTPS on port 443.",
    "BIGQUERY": "Allow outbound HTTPS to bigquery.googleapis.com:443 from the backend.",
    "REST_API": "Check the Base URL and Port (use 443 for https://). Local mock APIs used from the hosted app must be exposed via ngrok / Cloudflare Tunnel.",
    "AWS_S3": "Check the AWS region (e.g. us-east-1) or the full https:// S3 endpoint URL and allow outbound HTTPS on port 443.",
}
PREFLIGHT_PERMISSION_HINTS = {
    "SQLSERVER": "Grant the login db_datareader and VIEW DEFINITION on the target database (or use Windows Auth with the Local Connector Agent).",
    "POSTGRESQL": "Grant CONNECT on the database, USAGE on the schema and SELECT on its tables to this role.",
    "MYSQL": "Grant SELECT and SHOW VIEW on the target database to this user.",
    "ORACLE": "Grant CREATE SESSION and SELECT on the target schema tables (and ALL_TAB_COLUMNS) to this user.",
    "HIVE": "Match the HiveServer2 auth mode (leave the password blank for NONE / NOSASL; default user: hive).",
    "SNOWFLAKE": "Use a role with USAGE on the warehouse/database/schema and SELECT on its tables.",
    "BIGQUERY": "Assign BigQuery Data Viewer (roles/bigquery.dataViewer) + BigQuery Job User (roles/bigquery.jobUser), then upload the Service Account .json or ADC file.",
    "REST_API": "Match the API's auth: None (Public), Bearer Token, API Key header, or Basic Auth.",
    "AWS_S3": "Use IAM keys with AmazonS3ReadOnlyAccess, or a full https://s3.<region>.amazonaws.com endpoint with blank keys for public buckets.",
}
PREFLIGHT_DATA_HINTS = {
    "SQLSERVER": "Select a database that contains tables/views (pick one from the detected list).",
    "POSTGRESQL": "Check the Database Name and Target Schema (default: public) and make sure it contains tables.",
    "MYSQL": "Select a database that contains tables (pick one from the detected list).",
    "ORACLE": "Check the Service Name and Schema / Owner and make sure the schema owns tables.",
    "HIVE": "Create/load tables in the Hive database (Parquet, ORC or delimited Text/CSV).",
    "SNOWFLAKE": "Check Database and Schema (e.g. PUBLIC) and make sure they contain tables.",
    "BIGQUERY": "Check the GCP Project ID, Dataset ID and Processing Location, and load at least one table.",
    "REST_API": "Check the comma-separated endpoint names and set JSON Data Path if records are nested.",
    "AWS_S3": "Check the bucket name / prefix and upload .csv, .json, .jsonl/.ndjson or .parquet files.",
}
PREFLIGHT_TARGET_FIELD = {"ORACLE": "schema_name", "BIGQUERY": "schema_name", "REST_API": "endpoints"}


def normalize_engine(value: str | None) -> str:
    aliases = {
        "POSTGRES": "POSTGRESQL",
        "MARIADB": "MYSQL",
        "MSSQL": "SQLSERVER",
        "SF": "SNOWFLAKE",
        "SNOWFLAKE_CLOUD": "SNOWFLAKE",
        "BQ": "BIGQUERY",
        "GCP_BIGQUERY": "BIGQUERY",
        "GOOGLE_BIGQUERY": "BIGQUERY",
        "APACHE_HIVE": "HIVE",
        "HIVESERVER2": "HIVE",
        "REST": "REST_API",
        "API": "REST_API",
        "HTTP_API": "REST_API",
        "S3": "AWS_S3",
        "AMAZON_S3": "AWS_S3",
        "AWS": "AWS_S3",
    }
    engine = aliases.get(str(value or "SQLSERVER").strip().upper(), str(value or "SQLSERVER").strip().upper())
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported source engine: {value}")
    return engine


def encrypt_password(password: str | None) -> str | None:
    if not password:
        return None
    try:
        from cryptography.fernet import Fernet
    except Exception as exc:
        raise RuntimeError("cryptography is required to store source credentials") from exc
    secret = get_settings().jwt_secret.encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key).encrypt(password.encode("utf-8")).decode("ascii")


def decrypt_password(value: str | None) -> str | None:
    if not value:
        return None
    from cryptography.fernet import Fernet, InvalidToken
    secret = get_settings().jwt_secret.encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    try:
        return Fernet(key).decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError("Stored source credential cannot be decrypted with the current JWT secret") from exc


def source_options(source: MigrationSource) -> dict[str, Any]:
    try:
        return json.loads(source.options_json or "{}")
    except Exception:
        return {}


@dataclass(frozen=True)
class WatermarkCandidate:
    name: str
    data_type: str
    nullable: bool


class BaseDatabaseAdapter(ABC):
    engine: str

    def __init__(self, source: MigrationSource):
        self.source = source
        self.options = source_options(source)

    @abstractmethod
    def test_connection(self) -> dict[str, Any]: ...

    @abstractmethod
    def discover_catalog(self) -> dict[str, Any]: ...

    @abstractmethod
    def open_table_cursor(self, table: MigrationObject, columns: list[MigrationColumn], *, batch_size: int, offset: int = 0, max_rows: int | None = None): ...

    @abstractmethod
    def open_delta_cursor(self, table: MigrationObject, columns: list[MigrationColumn], watermark_col: str, watermark_val: Any, *, batch_size: int, max_rows: int | None = None): ...

    def extract_table_batch(self, table_name: str, schema: str, batch_size: int, offset: int = 0) -> Iterable[list[tuple]]:
        table = MigrationObject(schema_name=schema, object_name=table_name)
        with self.open_table_cursor(table, [], batch_size=batch_size, offset=offset) as cursor:
            while batch := cursor.fetchmany(batch_size):
                yield [tuple(row) for row in batch]

    def extract_delta_batch(self, table_name: str, schema: str, watermark_col: str, watermark_val: Any, batch_size: int) -> Iterable[list[tuple]]:
        table = MigrationObject(schema_name=schema, object_name=table_name)
        with self.open_delta_cursor(table, [], watermark_col, watermark_val, batch_size=batch_size) as cursor:
            while batch := cursor.fetchmany(batch_size):
                yield [tuple(row) for row in batch]

    def get_watermark_candidates(self, table_name: str, schema: str) -> list[WatermarkCandidate]:
        snapshot = self.discover_catalog()
        for item in snapshot.get("objects", []):
            if item.get("type") == "TABLE" and item.get("name") == table_name and item.get("schema") == schema:
                return [WatermarkCandidate(c["name"], c["type"], bool(c.get("nullable", True))) for c in item.get("columns", [])]
        return []

    def count_rows(self, table: MigrationObject) -> int:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM {self.qualified(table.schema_name, table.object_name)}")
            return int(cursor.fetchone()[0])

    @abstractmethod
    def qualified(self, schema: str, name: str) -> str: ...

    @abstractmethod
    def quote_identifier(self, value: str) -> str: ...

    # ------------------------------------------------------------------
    # Prerequisites & Readiness Agent (automated preflight checks)
    # ------------------------------------------------------------------
    def _clone(self, **overrides) -> "BaseDatabaseAdapter":
        """Transient copy of this adapter pointed at another database/dataset (never persisted)."""
        fields = {name: getattr(self.source, name, None) for name in (
            "id", "project_id", "profile_name", "server_name", "database_name", "engine",
            "port", "schema_name", "username", "credential_ciphertext", "options_json")}
        fields.update(overrides)
        return type(self)(MigrationSource(**fields))

    def preflight_endpoint(self) -> tuple[str, int] | None:
        """Host/port probed by the network check; None means 'probe by connecting'."""
        host = str(self.source.server_name or "").strip()
        if not host:
            return None
        if "\\" in host:  # SQL Server named instance -> dynamic port, probe by connecting
            return None
        if host.count(":") == 1 and not host.startswith("["):
            host, _, maybe_port = host.partition(":")
            if maybe_port.isdigit():
                return host, int(maybe_port)
        return host, int(self.source.port or DEFAULT_PORTS.get(self.engine, 443))

    def preflight_passwordless(self) -> bool:
        """True when a connection attempt is worthwhile without asking for a password first."""
        return bool(self.source.credential_ciphertext)

    def _preflight_objects(self) -> list[tuple[str, str]]:
        """(schema, name) pairs of migratable objects; tables first."""
        snapshot = self.discover_catalog()
        items = sorted(snapshot.get("objects", []), key=lambda o: 0 if o.get("type") == "TABLE" else 1)
        return [(str(o.get("schema") or ""), str(o.get("name"))) for o in items if o.get("type") in {"TABLE", "VIEW"}]

    def _preflight_target_label(self) -> str:
        return {"BIGQUERY": "dataset", "AWS_S3": "bucket", "ORACLE": "schema", "REST_API": "endpoint"}.get(self.engine, "database")

    def _preflight_scope_label(self) -> str:
        if self.engine == "BIGQUERY":
            return f"dataset {self.source.schema_name or '?'}"
        if self.engine in {"POSTGRESQL", "SNOWFLAKE", "ORACLE"}:
            return f"{self.source.database_name or '?'}.{self.source.schema_name or ('public' if self.engine == 'POSTGRESQL' else 'PUBLIC')}"
        if self.engine == "AWS_S3":
            return f"s3://{self.source.database_name or '?'}/{self.source.schema_name or ''}"
        return f"{self._preflight_target_label()} {self.source.database_name or '?'}"

    def _preflight_targets(self) -> list[dict[str, Any]]:
        """Databases / datasets / buckets the credentials can see (zero-typing target discovery)."""
        return []

    def _preflight_extra_detected(self, phase: str) -> dict[str, Any]:
        """Engine-specific 1-click chips beyond ``available_targets`` (schemas, warehouses, prefixes...)."""
        return {}

    def _safe_extra_detected(self, phase: str) -> dict[str, Any]:
        try:
            return self._preflight_extra_detected(phase) or {}
        except Exception as exc:  # discovery chips are best effort and never fail a check
            return {"extra_discovery_error": str(exc)[:300]}

    def _preflight_fix_hint(self, check_id: str, error: Exception | str) -> str:
        text = str(error).lower()
        port = self.source.port or DEFAULT_PORTS.get(self.engine, "")
        network_hint = PREFLIGHT_NETWORK_HINTS.get(self.engine, "Check host and port.").format(port=port)
        if isinstance(error, ValueError) and ("required" in text or "enter " in text or "specify" in text):
            return f"{str(error)[:200]} — fill it in (or pick a detected {self._preflight_target_label()}) and click Re-Check."
        if any(k in text for k in ("no module named", "modulenotfounderror", "im002", "data source name not found", "driver")):
            return f"A client driver is missing on the machine running the check: {str(error)[:160]}. Install it (see backend/requirements.txt) and click Re-Check."
        if any(k in text for k in ("timed out", "timeout", "connection refused", "could not connect", "unreachable",
                                   "name or service not known", "getaddrinfo", "nodename nor servname", "08001",
                                   "hyt00", "no route", "actively refused", "network-related", "tns:no listener",
                                   "ora-12541", "could not resolve", "connecterror", "errno 111", "errno 10061")):
            return network_hint
        if any(k in text for k in ("password authentication failed", "login failed", "access denied for user",
                                   "ora-01017", "invalid username", "incorrect username or password", "authentication failed",
                                   "401", "unauthorized", "invalidaccesskeyid", "signaturedoesnotmatch", "nocredentials",
                                   "unable to locate credentials", "defaultcredentialserror",
                                   "could not automatically determine credentials", "invalid_grant", "invalid credentials")):
            if self.engine == "BIGQUERY":
                return "Credentials were rejected or not found. Upload a Service Account .json key / application_default_credentials.json, or run `gcloud auth application-default login` on the machine running the backend, then click Re-Check."
            if self.engine == "AWS_S3":
                return "AWS credentials were rejected or missing. Enter an Access Key ID + Secret with AmazonS3ReadOnlyAccess, or use a full https://s3.<region>.amazonaws.com endpoint for public buckets."
            return "The credentials were rejected. Re-enter the username and password, then click Re-Check."
        if any(k in text for k in ("does not exist", "unknown database", "not found", "nosuchbucket", "cannot open database",
                                   "ora-12514", "ora-12505", "invalid object name", "404")):
            return f"The {self._preflight_target_label()} was not found. Pick one of the detected {self._preflight_target_label()}s or correct the name, then click Re-Check."
        if any(k in text for k in ("permission", "403", "forbidden", "accessdenied", "not authorized", "insufficient privileges",
                                   "ora-01031", "ora-00942", "access denied")):
            return PREFLIGHT_PERMISSION_HINTS.get(self.engine, "Grant read permissions and click Re-Check.")
        if check_id == "network":
            return network_hint
        if check_id == "data":
            return PREFLIGHT_DATA_HINTS.get(self.engine, "Make sure the target contains at least one table.")
        return PREFLIGHT_PERMISSION_HINTS.get(self.engine, "Check credentials and read permissions, then click Re-Check.")

    @staticmethod
    def _preflight_item(check_id: str, status: str, detail: str, fix_hint: str | None = None) -> dict[str, Any]:
        return {"id": check_id, "phase": PREFLIGHT_PHASES[check_id], "title": PREFLIGHT_TITLES[check_id],
                "status": status, "detail": detail[:500], "fix_hint": fix_hint}

    def _preflight_network(self) -> dict[str, Any]:
        import socket

        endpoint = self.preflight_endpoint()
        if endpoint is None:
            if not str(self.source.server_name or "").strip():
                return self._preflight_item("network", "FAIL", "Host / endpoint is empty.",
                                            "Enter the server host (or endpoint URL) and click Re-Check.")
            try:
                self.test_connection()
                return self._preflight_item("network", "PASS", f"Connected to {self.source.server_name}")
            except Exception as exc:
                return self._preflight_item("network", "FAIL", f"Could not connect to {self.source.server_name}: {exc}",
                                            self._preflight_fix_hint("network", exc))
        host, port = endpoint
        try:
            with socket.create_connection((host, port), timeout=4):
                pass
            return self._preflight_item("network", "PASS", f"Connected to {host}:{port}")
        except Exception as exc:
            return self._preflight_item("network", "FAIL", f"{host}:{port} is not reachable ({exc})",
                                        PREFLIGHT_NETWORK_HINTS.get(self.engine, "Check host and port.").format(port=port))

    def _preflight_permissions(self) -> dict[str, Any]:
        try:
            info = self.test_connection() or {}
            who = info.get("user") or self.source.username or "current identity"
            extra = info.get("product_version") or ""
            return self._preflight_item("permissions", "PASS", f"Authenticated as {who}" + (f" · {extra}"[:120] if extra else ""))
        except Exception as exc:
            return self._preflight_item("permissions", "FAIL", f"Authentication / read access failed: {exc}",
                                        self._preflight_fix_hint("permissions", exc))

    def _preflight_data_and_sample(self, want_data: bool, want_sample: bool) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        scope = self._preflight_scope_label()
        try:
            objects = self._preflight_objects()
            issues = list(getattr(self, "_preflight_data_issues", []) or [])
        except Exception as exc:
            if want_data:
                results.append(self._preflight_item("data", "FAIL", f"Could not list objects in {scope}: {exc}",
                                                    self._preflight_fix_hint("data", exc)))
            if want_sample:
                results.append(self._preflight_item("sample", "PENDING", "Waiting for Data & Objects check to pass."))
            return results
        if want_data:
            if not objects:
                results.append(self._preflight_item("data", "FAIL", f"No tables, files or records found in {scope}.",
                                                    PREFLIGHT_DATA_HINTS.get(self.engine)))
            elif issues:
                results.append(self._preflight_item("data", "FAIL",
                                                    f"Found {len(objects)} object(s) in {scope}, but: " + "; ".join(issues)[:300],
                                                    PREFLIGHT_DATA_HINTS.get(self.engine)))
            else:
                noun = {"REST_API": "endpoint", "AWS_S3": "file-backed table"}.get(self.engine, "table")
                results.append(self._preflight_item("data", "PASS", f"Found {len(objects)} {noun}(s) in {scope}"))
        if want_sample:
            if not objects:
                results.append(self._preflight_item("sample", "PENDING", "Waiting for Data & Objects check to pass."))
            else:
                results.append(self._preflight_sample(objects))
        return results

    def _preflight_sample(self, objects: list[tuple[str, str]]) -> dict[str, Any]:
        empty: list[str] = []
        last_error: Exception | None = None
        for schema, name in objects[:3]:
            label = f"{schema}.{name}" if schema else name
            try:
                table = MigrationObject(schema_name=schema, object_name=name)
                with self.open_table_cursor(table, [], batch_size=5, max_rows=5) as cursor:
                    rows = cursor.fetchmany(5)
                    columns = [str(d[0]) for d in (getattr(cursor, "description", None) or [])]
            except Exception as exc:
                last_error = exc
                continue
            if not rows:
                empty.append(label)
                continue
            bad_columns: list[str] = []
            for row in rows:
                for idx, value in enumerate(tuple(row)):
                    try:
                        json.dumps(value, default=str)
                        if isinstance(value, str) and "\x00" in value:
                            raise ValueError("NUL byte")
                    except Exception:
                        col = columns[idx] if idx < len(columns) else f"column {idx + 1}"
                        if col not in bad_columns:
                            bad_columns.append(col)
            if bad_columns:
                return self._preflight_item("sample", "FAIL",
                                            f"Sampled {len(rows)} row(s) from {label}, but values in {', '.join(bad_columns[:5])} cannot be serialized.",
                                            "Cast or clean those columns (dates / binary / NUL characters) at the source, then click Re-Check.")
            return self._preflight_item("sample", "PASS", f"Sampled {len(rows)} row(s) from {label} cleanly")
        if last_error is not None and not empty:
            return self._preflight_item("sample", "FAIL", f"Dry-run read failed: {last_error}",
                                        self._preflight_fix_hint("sample", last_error))
        return self._preflight_item("sample", "FAIL", f"Sampled tables are empty: {', '.join(empty[:3])}.",
                                    "Load data into the source tables (or pick another database/dataset), then click Re-Check.")

    def _preflight_discover_targets(self) -> tuple[list[dict[str, Any]], str | None]:
        try:
            targets = self._preflight_targets()[:PREFLIGHT_TARGET_CAP * 4]
            field = PREFLIGHT_TARGET_FIELD.get(self.engine, "database_name")
            return [{"field": field, **t} for t in targets], None
        except Exception as exc:
            return [], str(exc)

    def run_preflight_checks(self, phase: str = "full", check_ids: list[str] | None = None) -> dict[str, Any]:
        """Automated readiness checks. phase='env' (A: reachability + passwordless discovery) or 'full' (A+B)."""
        from concurrent.futures import ThreadPoolExecutor

        phase = "env" if str(phase).lower() in {"env", "a"} else "full"
        # Network always runs: it is cheap and gates every other check (selective Re-Check keeps it).
        wanted = [c for c in PREFLIGHT_CHECK_ORDER if not check_ids or c in check_ids or c == "network"]
        results: dict[str, dict[str, Any]] = {}
        detected: dict[str, Any] = {}

        network = self._preflight_network()
        results["network"] = network
        network_ok = network["status"] == "PASS"

        if phase == "env":
            if network_ok and self.preflight_passwordless():
                targets, err = self._preflight_discover_targets()
                if targets:
                    detected["available_targets"] = targets
                    detected["target_count"] = len(targets)
                    results["permissions"] = self._preflight_item(
                        "permissions", "PASS", f"Passwordless connection succeeded; found {len(targets)} {self._preflight_target_label()}(s)")
                elif err:
                    detected["discovery_error"] = err[:300]
                detected.update(self._safe_extra_detected(phase))
            for cid in ("data", "permissions", "sample"):
                results.setdefault(cid, self._preflight_item(cid, "PENDING", "Runs after you enter target details and click Run Agent Check."))
        elif not network_ok:
            for cid in ("data", "permissions", "sample"):
                if cid in wanted:
                    results[cid] = self._preflight_item(cid, "PENDING", "Waiting for Apps & Network Reachability to pass.")
        else:
            want_data, want_sample = "data" in wanted, "sample" in wanted
            with ThreadPoolExecutor(max_workers=3) as pool:
                perm_future = pool.submit(self._preflight_permissions) if "permissions" in wanted else None
                data_future = pool.submit(self._preflight_data_and_sample, want_data, want_sample) if (want_data or want_sample) else None
                target_future = pool.submit(self._preflight_discover_targets)
                if perm_future:
                    results["permissions"] = perm_future.result()
                if data_future:
                    for item in data_future.result():
                        results[item["id"]] = item
                targets, err = target_future.result()
            if targets:
                detected["available_targets"] = targets
                detected["target_count"] = len(targets)
            elif err:
                detected["discovery_error"] = err[:300]
            detected.update(self._safe_extra_detected(phase))

        checks = [results[c] for c in PREFLIGHT_CHECK_ORDER if c in results and (c in wanted or phase == "env")]
        statuses = {c["status"] for c in checks}
        overall = "FAIL" if "FAIL" in statuses else ("PASS" if statuses == {"PASS"} and phase == "full" else "PARTIAL")
        return {"engine": self.engine, "phase": phase, "overall_status": overall, "detected_defaults": detected, "checks": checks}


class DBAPIAdapter(BaseDatabaseAdapter):
    placeholder = "%s"
    limit_style = "LIMIT"

    @abstractmethod
    def connect(self): ...

    @contextmanager
    def _cursor(self):
        connection = self.connect()
        try:
            cursor = connection.cursor()
            try:
                yield cursor
            finally:
                cursor.close()
        finally:
            connection.close()

    def _projection(self, columns: list[MigrationColumn]) -> str:
        return ",".join(self.quote_identifier(c.column_name) for c in columns) if columns else "*"

    def _limited_sql(self, projection: str, table: MigrationObject, max_rows: int | None, offset: int = 0) -> str:
        sql = f"SELECT {projection} FROM {self.qualified(table.schema_name, table.object_name)}"
        if max_rows:
            sql += f" LIMIT {int(max_rows)}"
        if offset:
            sql += f" OFFSET {int(offset)}"
        return sql

    def _append_delta_limit(self, sql: str, max_rows: int | None) -> str:
        return sql + (f" LIMIT {int(max_rows)}" if max_rows else "")

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        with self._cursor() as cursor:
            cursor.execute(self._limited_sql(self._projection(columns), table, max_rows, offset))
            yield cursor

    @contextmanager
    def open_delta_cursor(self, table, columns, watermark_col, watermark_val, *, batch_size, max_rows=None):
        projection = self._projection(columns)
        wm = self.quote_identifier(watermark_col)
        sql = f"SELECT {projection} FROM {self.qualified(table.schema_name, table.object_name)}"
        params: list[Any] = []
        if watermark_val is not None and str(watermark_val).strip():
            sql += f" WHERE {wm} > {self.placeholder}"
            params.append(watermark_val)
        sql += f" ORDER BY {wm} ASC"
        sql = self._append_delta_limit(sql, max_rows)
        cursor_context = self._cursor()
        with cursor_context as cursor:
            cursor.execute(sql, params)
            yield cursor

    def _rows(self, cursor) -> list[dict[str, Any]]:
        names = [str(item[0]).lower() for item in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


class SQLServerAdapter(BaseDatabaseAdapter):
    engine = "SQLSERVER"

    def connection_string(self) -> str:
        cfg = get_settings()
        options = self.options
        driver = str(options.get("driver") or cfg.sqlserver_driver).replace("{", "").replace("}", "")
        username = self.source.username or cfg.sqlserver_username
        password = decrypt_password(self.source.credential_ciphertext) or cfg.sqlserver_password or ""
        port = f",{self.source.port}" if self.source.port and "\\" not in self.source.server_name else ""
        base = f"DRIVER={{{driver}}};SERVER={self.source.server_name}{port};DATABASE={self.source.database_name};"
        if username:
            return base + f"UID={username};PWD={password};TrustServerCertificate=yes;"
        return base + "Trusted_Connection=yes;TrustServerCertificate=yes;"

    def test_connection(self):
        from app.services.discovery import test_sqlserver_connection
        return {**test_sqlserver_connection(self.connection_string()), "engine": self.engine}

    def discover_catalog(self):
        from app.services.discovery import discover_sqlserver
        return {**discover_sqlserver(self.connection_string()), "engine": self.engine}

    def quote_identifier(self, value):
        return "[" + str(value).replace("]", "]]" ) + "]"

    def qualified(self, schema, name):
        return f"{self.quote_identifier(schema)}.{self.quote_identifier(name)}"

    def preflight_passwordless(self):
        # Windows Trusted auth needs no password at all.
        return not self.source.username or bool(self.source.credential_ciphertext)

    def _preflight_network(self) -> dict[str, Any]:
        import socket

        endpoint = self.preflight_endpoint()
        if endpoint is None:
            return super()._preflight_network()
        host, port = endpoint
        try:
            with socket.create_connection((host, port), timeout=4):
                pass
            return self._preflight_item("network", "PASS", f"Connected to {host}:{port}")
        except Exception as exc:
            if host.lower() in {"localhost", "127.0.0.1", "."}:
                from app.services.discovery import test_sqlserver_connection
                orig = self.source.server_name
                for inst in ("localhost\\SQLEXPRESS", "localhost\\SQLEXPRESS01", "(localdb)\\MSSQLLocalDB"):
                    try:
                        self.source.server_name = inst
                        test_sqlserver_connection(self.connection_string())
                        return self._preflight_item("network", "PASS", f"Connected to {inst} (auto-detected instance)")
                    except Exception:
                        continue
                self.source.server_name = orig
            return self._preflight_item("network", "FAIL", f"{host}:{port} is not reachable ({exc})",
                                        PREFLIGHT_NETWORK_HINTS.get(self.engine, "Check host and port.").format(port=port))

    def _preflight_objects(self):
        with self._cursor() as cursor:
            cursor.execute("SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                           "ORDER BY CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 0 ELSE 1 END, TABLE_SCHEMA, TABLE_NAME")
            return [(str(r[0]), str(r[1])) for r in cursor.fetchall()]

    def _preflight_targets(self):
        master = self._clone(database_name="master")
        targets: list[dict[str, Any]] = []
        with master._cursor() as cursor:
            cursor.execute("SELECT name FROM sys.databases WHERE database_id > 4 AND state_desc = 'ONLINE' ORDER BY name")
            names = [str(r[0]) for r in cursor.fetchall()]
            for idx, name in enumerate(names):
                count = None
                if idx < PREFLIGHT_TARGET_CAP:
                    try:
                        cursor.execute(f"SELECT COUNT(*) FROM {self.quote_identifier(name)}.INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE = 'BASE TABLE'")
                        count = int(cursor.fetchone()[0])
                    except Exception:
                        count = None
                targets.append({"name": name, "table_count": count})
        return targets

    @contextmanager
    def _cursor(self):
        import pyodbc
        with pyodbc.connect(self.connection_string(), timeout=45) as connection:
            cursor = connection.cursor()
            try:
                yield cursor
            finally:
                cursor.close()

    def _projection(self, columns):
        if not columns:
            return "*"
        from app.services.type_compatibility import source_select_expression
        return ",".join(source_select_expression(column) for column in columns)

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        top = f"TOP ({int(max_rows)}) " if max_rows else ""
        sql = f"SELECT {top}{self._projection(columns)} FROM {self.qualified(table.schema_name, table.object_name)}"
        if offset:
            sql += f" ORDER BY (SELECT NULL) OFFSET {int(offset)} ROWS"
        with self._cursor() as cursor:
            cursor.execute(sql)
            yield cursor

    @contextmanager
    def open_delta_cursor(self, table, columns, watermark_col, watermark_val, *, batch_size, max_rows=None):
        top = f"TOP ({int(max_rows or batch_size)}) "
        wm = self.quote_identifier(watermark_col)
        sql = f"SELECT {top}{self._projection(columns)} FROM {self.qualified(table.schema_name, table.object_name)}"
        params = []
        if watermark_val is not None and str(watermark_val).strip():
            sql += f" WHERE {wm} > ?"
            params.append(watermark_val)
        sql += f" ORDER BY {wm} ASC"
        with self._cursor() as cursor:
            cursor.execute(sql, params) if params else cursor.execute(sql)
            yield cursor


class PostgreSQLAdapter(DBAPIAdapter):
    engine = "POSTGRESQL"

    def connect(self):
        import psycopg2
        cfg = get_settings()
        return psycopg2.connect(host=self.source.server_name, port=self.source.port or 5432,
                                dbname=self.source.database_name, user=self.source.username or cfg.postgres_username,
                                password=decrypt_password(self.source.credential_ciphertext) or cfg.postgres_password,
                                sslmode=self.options.get("ssl_mode") or cfg.postgres_ssl_mode,
                                connect_timeout=10)

    def quote_identifier(self, value): return '"' + str(value).replace('"', '""') + '"'
    def qualified(self, schema, name): return f"{self.quote_identifier(schema)}.{self.quote_identifier(name)}"

    def test_connection(self):
        with self._cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, version()")
            database, user, version = cursor.fetchone()
        return {"ok": True, "engine": self.engine, "database": database, "user": user, "product_version": version}

    def preflight_passwordless(self):
        import os
        from pathlib import Path

        pgpass = os.environ.get("PGPASSFILE") or (Path(os.environ.get("APPDATA", "")) / "postgresql" / "pgpass.conf"
                                                  if os.name == "nt" else Path.home() / ".pgpass")
        return bool(self.source.credential_ciphertext) or Path(pgpass).is_file()

    def _preflight_objects(self):
        schema = self.source.schema_name or "public"
        with self._cursor() as cursor:
            cursor.execute("""SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema=%s
                ORDER BY CASE table_type WHEN 'BASE TABLE' THEN 0 ELSE 1 END, table_name""", (schema,))
            return [(str(r[0]), str(r[1])) for r in cursor.fetchall()]

    def _preflight_targets(self):
        root = self._clone(database_name=self.source.database_name or "postgres")
        with root._cursor() as cursor:
            cursor.execute("SELECT datname FROM pg_database WHERE datistemplate = false AND datallowconn ORDER BY datname")
            names = [str(r[0]) for r in cursor.fetchall()]
        targets: list[dict[str, Any]] = []
        for idx, name in enumerate(names):
            count = None
            if idx < PREFLIGHT_TARGET_CAP:
                try:
                    with self._clone(database_name=name)._cursor() as cursor:
                        cursor.execute("""SELECT COUNT(*) FROM information_schema.tables WHERE table_type='BASE TABLE'
                            AND table_schema NOT IN ('pg_catalog','information_schema')""")
                        count = int(cursor.fetchone()[0])
                except Exception:
                    count = None
            targets.append({"name": name, "table_count": count})
        return targets

    def discover_catalog(self):
        schema = self.source.schema_name or "public"
        with self._cursor() as cursor:
            cursor.execute("""SELECT table_schema AS schema_name, table_name AS object_name,
                CASE table_type WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
                FROM information_schema.tables WHERE table_schema=%s ORDER BY table_name""", (schema,))
            objects = self._rows(cursor)
            cursor.execute("""SELECT table_schema AS schema_name, table_name AS object_name, column_name,
                ordinal_position AS ordinal, data_type, character_maximum_length AS max_length,
                numeric_precision AS "precision", numeric_scale AS "scale", is_nullable, column_default
                FROM information_schema.columns WHERE table_schema=%s ORDER BY table_name, ordinal_position""", (schema,))
            columns = self._rows(cursor)
            cursor.execute("""SELECT tc.table_schema AS schema_name, tc.table_name AS object_name, tc.constraint_name AS constraint_name,
                tc.constraint_type AS constraint_type, kcu.column_name AS column_name, kcu.ordinal_position AS ordinal
                FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu
                ON tc.constraint_name=kcu.constraint_name AND tc.table_schema=kcu.table_schema
                WHERE tc.table_schema=%s AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE')""", (schema,))
            constraints = self._rows(cursor)
        return _canonical_snapshot(self.source.database_name, objects, columns, constraints, self.engine)


class MySQLAdapter(DBAPIAdapter):
    engine = "MYSQL"

    def connect(self):
        import pymysql
        cfg = get_settings()
        return pymysql.connect(host=self.source.server_name, port=self.source.port or 3306,
                               database=self.source.database_name, user=self.source.username or cfg.mysql_username,
                               password=decrypt_password(self.source.credential_ciphertext) or cfg.mysql_password,
                               charset=self.options.get("charset") or cfg.mysql_charset,
                               cursorclass=pymysql.cursors.SSCursor,
                               connect_timeout=10)

    def quote_identifier(self, value): return "`" + str(value).replace("`", "``") + "`"
    def qualified(self, schema, name): return f"{self.quote_identifier(schema or self.source.database_name)}.{self.quote_identifier(name)}"

    def test_connection(self):
        with self._cursor() as cursor:
            cursor.execute("SELECT DATABASE(), CURRENT_USER(), VERSION()")
            database, user, version = cursor.fetchone()
        return {"ok": True, "engine": self.engine, "database": database, "user": user, "product_version": version}

    def _preflight_objects(self):
        with self._cursor() as cursor:
            cursor.execute("""SELECT TABLE_SCHEMA, TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s
                ORDER BY CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 0 ELSE 1 END, TABLE_NAME""", (self.source.database_name,))
            return [(str(r[0]), str(r[1])) for r in cursor.fetchall()]

    def _preflight_targets(self):
        with self._clone(database_name="")._cursor() as cursor:
            cursor.execute("""SELECT s.SCHEMA_NAME, COUNT(t.TABLE_NAME) FROM information_schema.SCHEMATA s
                LEFT JOIN information_schema.TABLES t ON t.TABLE_SCHEMA = s.SCHEMA_NAME
                WHERE s.SCHEMA_NAME NOT IN ('information_schema','mysql','performance_schema','sys')
                GROUP BY s.SCHEMA_NAME ORDER BY s.SCHEMA_NAME""")
            return [{"name": str(r[0]), "table_count": int(r[1])} for r in cursor.fetchall()]

    def discover_catalog(self):
        database = self.source.database_name
        with self._cursor() as cursor:
            cursor.execute("""SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name,
                CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
                FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME""", (database,))
            objects = self._rows(cursor)
            cursor.execute("""SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name, COLUMN_NAME AS column_name,
                ORDINAL_POSITION AS `ordinal`, DATA_TYPE AS data_type, CHARACTER_MAXIMUM_LENGTH AS max_length,
                NUMERIC_PRECISION AS `precision`, NUMERIC_SCALE AS `scale`, IS_NULLABLE AS is_nullable, COLUMN_DEFAULT AS column_default,
                COLUMN_KEY AS column_key, EXTRA AS extra FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s
                ORDER BY TABLE_NAME, ORDINAL_POSITION""", (database,))
            columns = self._rows(cursor)
            cursor.execute("""SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name, CONSTRAINT_NAME AS constraint_name,
                'PRIMARY KEY' AS constraint_type, COLUMN_NAME AS column_name, ORDINAL_POSITION AS `ordinal`
                FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND CONSTRAINT_NAME='PRIMARY'""", (database,))
            constraints = self._rows(cursor)
        return _canonical_snapshot(database, objects, columns, constraints, self.engine)


class OracleAdapter(DBAPIAdapter):
    engine = "ORACLE"
    placeholder = ":1"

    def connect(self):
        import oracledb
        cfg = get_settings()
        sid = self.options.get("sid")
        service = self.options.get("service_name") or cfg.oracle_service_name or self.source.database_name
        dsn = oracledb.makedsn(self.source.server_name, self.source.port or 1521,
                               sid=sid) if sid else oracledb.makedsn(
                                   self.source.server_name, self.source.port or 1521, service_name=service)
        mode = oracledb.AUTH_MODE_SYSDBA if str(self.options.get("auth_mode", "NORMAL")).upper() == "SYSDBA" else None
        kwargs = {"user": self.source.username or cfg.oracle_username or self.source.schema_name,
                  "password": decrypt_password(self.source.credential_ciphertext) or cfg.oracle_password,
                  "dsn": dsn}
        if mode is not None:
            kwargs["mode"] = mode
        return oracledb.connect(**kwargs)

    def quote_identifier(self, value): return '"' + str(value).replace('"', '""') + '"'
    def qualified(self, schema, name): return f"{self.quote_identifier(schema)}.{self.quote_identifier(name)}"

    def _limited_sql(self, projection, table, max_rows, offset=0):
        sql = f"SELECT {projection} FROM {self.qualified(table.schema_name, table.object_name)}"
        if offset:
            sql += f" OFFSET {int(offset)} ROWS"
        if max_rows:
            sql += f" FETCH FIRST {int(max_rows)} ROWS ONLY"
        return sql

    def _append_delta_limit(self, sql, max_rows):
        return sql + (f" FETCH FIRST {int(max_rows)} ROWS ONLY" if max_rows else "")

    def test_connection(self):
        with self._cursor() as cursor:
            cursor.execute("SELECT SYS_CONTEXT('USERENV','DB_NAME'), USER FROM dual")
            database, user = cursor.fetchone()
        return {"ok": True, "engine": self.engine, "database": database, "user": user, "product_version": "Oracle"}

    def _preflight_objects(self):
        schema = (self.source.schema_name or self.source.username or "").upper()
        with self._cursor() as cursor:
            cursor.execute("""SELECT OWNER, TABLE_NAME FROM ALL_TABLES WHERE OWNER=:schema
                UNION ALL SELECT OWNER, VIEW_NAME FROM ALL_VIEWS WHERE OWNER=:schema""", {"schema": schema})
            return [(str(r[0]), str(r[1])) for r in cursor.fetchall()]

    def _preflight_targets(self):
        with self._cursor() as cursor:
            try:
                cursor.execute("""SELECT t.OWNER, COUNT(*) FROM ALL_TABLES t JOIN ALL_USERS u ON u.USERNAME = t.OWNER
                    WHERE u.ORACLE_MAINTAINED = 'N' GROUP BY t.OWNER ORDER BY t.OWNER""")
            except Exception:
                cursor.execute("""SELECT OWNER, COUNT(*) FROM ALL_TABLES WHERE OWNER NOT IN
                    ('SYS','SYSTEM','OUTLN','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','WMSYS','APPQOSSYS','GSMADMIN_INTERNAL','LBACSYS','OJVMSYS','DVSYS','AUDSYS')
                    GROUP BY OWNER ORDER BY OWNER""")
            return [{"name": str(r[0]), "table_count": int(r[1])} for r in cursor.fetchall()]

    def discover_catalog(self):
        schema = (self.source.schema_name or self.source.username or "").upper()
        with self._cursor() as cursor:
            cursor.execute("""SELECT OWNER schema_name, TABLE_NAME object_name, 'TABLE' object_type
                FROM ALL_TABLES WHERE OWNER=:schema UNION ALL SELECT OWNER, VIEW_NAME, 'VIEW'
                FROM ALL_VIEWS WHERE OWNER=:schema ORDER BY 2""", {"schema": schema})
            objects = self._rows(cursor)
            cursor.execute("""SELECT OWNER AS schema_name, TABLE_NAME AS object_name, COLUMN_NAME AS column_name,
                COLUMN_ID AS ordinal, DATA_TYPE AS data_type, DATA_LENGTH AS max_length, DATA_PRECISION AS "precision",
                DATA_SCALE AS "scale", NULLABLE AS is_nullable, DATA_DEFAULT AS column_default
                FROM ALL_TAB_COLUMNS WHERE OWNER=:schema ORDER BY TABLE_NAME, COLUMN_ID""", {"schema": schema})
            columns = self._rows(cursor)
            cursor.execute("""SELECT c.OWNER schema_name, c.TABLE_NAME object_name, c.CONSTRAINT_NAME constraint_name,
                CASE c.CONSTRAINT_TYPE WHEN 'P' THEN 'PRIMARY KEY' ELSE 'UNIQUE' END constraint_type,
                cc.COLUMN_NAME column_name, cc.POSITION ordinal FROM ALL_CONSTRAINTS c
                JOIN ALL_CONS_COLUMNS cc ON c.OWNER=cc.OWNER AND c.CONSTRAINT_NAME=cc.CONSTRAINT_NAME
                WHERE c.OWNER=:schema AND c.CONSTRAINT_TYPE IN ('P','U')""", {"schema": schema})
            constraints = self._rows(cursor)
        return _canonical_snapshot(self.source.database_name, objects, columns, constraints, self.engine)


class SnowflakeAdapter(DBAPIAdapter):
    engine = "SNOWFLAKE"

    def _account_identifier(self) -> str:
        raw = str(self.options.get("account") or self.source.server_name or "").strip()
        for suffix in (".snowflakecomputing.com",):
            if raw.lower().endswith(suffix):
                raw = raw[: -len(suffix)]
        return raw

    def connect(self):
        import snowflake.connector
        cfg = get_settings()
        kwargs: dict[str, Any] = {
            "account": self._account_identifier(),
            "user": self.source.username or cfg.snowflake_username,
            "password": decrypt_password(self.source.credential_ciphertext) or cfg.snowflake_password,
            "database": self.source.database_name,
            "schema": (self.source.schema_name or cfg.snowflake_schema or "PUBLIC").upper(),
        }
        warehouse = self.options.get("warehouse") or cfg.snowflake_warehouse
        role = self.options.get("role") or cfg.snowflake_role
        if warehouse:
            kwargs["warehouse"] = warehouse
        if role:
            kwargs["role"] = role
        return snowflake.connector.connect(**kwargs)

    def quote_identifier(self, value):
        return '"' + str(value).replace('"', '""') + '"'

    def qualified(self, schema, name):
        return f"{self.quote_identifier(schema)}.{self.quote_identifier(name)}"

    def test_connection(self):
        with self._cursor() as cursor:
            cursor.execute("SELECT CURRENT_DATABASE(), CURRENT_USER(), CURRENT_VERSION(), CURRENT_WAREHOUSE(), CURRENT_ROLE()")
            row = cursor.fetchone()
            database, user, version = row[0], row[1], row[2]
            warehouse = row[3] if len(row) > 3 else None
            role = row[4] if len(row) > 4 else None
        return {
            "ok": True,
            "engine": self.engine,
            "database": database,
            "user": user,
            "warehouse": warehouse,
            "role": role,
            "product_version": f"Snowflake {version}",
        }

    def preflight_endpoint(self):
        account = self._account_identifier()
        return (f"{account}.snowflakecomputing.com" if account else "app.snowflake.com", 443)

    def _preflight_objects(self):
        schema = (self.source.schema_name or "PUBLIC").upper()
        with self._cursor() as cursor:
            cursor.execute("""SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = %s AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
                ORDER BY CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 0 ELSE 1 END, TABLE_NAME""", (schema,))
            return [(str(r[0]), str(r[1])) for r in cursor.fetchall()]

    def _preflight_targets(self):
        with self._cursor() as cursor:
            cursor.execute("SHOW DATABASES")
            rows = self._rows(cursor)
        return [{"name": str(r.get("name")), "table_count": None} for r in rows if r.get("name")]

    def _preflight_extra_detected(self, phase):
        """1-click chips for schemas (SHOW SCHEMAS) and warehouses (SHOW WAREHOUSES)."""
        extra: dict[str, Any] = {}
        with self._cursor() as cursor:
            database = str(self.source.database_name or "").strip()
            try:
                if database:
                    cursor.execute(f"SHOW SCHEMAS IN DATABASE {self.quote_identifier(database)}")
                else:
                    cursor.execute("SHOW SCHEMAS")
                schemas = [str(r.get("name")) for r in self._rows(cursor) if r.get("name")]
                extra["available_schemas"] = [
                    {"name": name, "field": "schema_name", "table_count": None}
                    for name in schemas if name.upper() != "INFORMATION_SCHEMA"
                ][:PREFLIGHT_TARGET_CAP * 4]
            except Exception as exc:
                extra["schema_discovery_error"] = str(exc)[:200]
            try:
                cursor.execute("SHOW WAREHOUSES")
                extra["available_warehouses"] = [
                    {"name": str(r.get("name")), "field": "warehouse", "state": r.get("state"), "size": r.get("size")}
                    for r in self._rows(cursor) if r.get("name")
                ][:PREFLIGHT_TARGET_CAP * 4]
            except Exception as exc:
                extra["warehouse_discovery_error"] = str(exc)[:200]
        return extra

    def discover_catalog(self):
        schema = (self.source.schema_name or "PUBLIC").upper()
        with self._cursor() as cursor:
            cursor.execute(
                """SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name,
                    CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_SCHEMA = %s AND TABLE_TYPE IN ('BASE TABLE', 'VIEW')
                    ORDER BY TABLE_NAME""",
                (schema,),
            )
            objects = self._rows(cursor)
            cursor.execute(
                """SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name, COLUMN_NAME AS column_name,
                    ORDINAL_POSITION AS ordinal, DATA_TYPE AS data_type,
                    CHARACTER_MAXIMUM_LENGTH AS max_length, NUMERIC_PRECISION AS "precision",
                    NUMERIC_SCALE AS "scale", IS_NULLABLE AS is_nullable, COLUMN_DEFAULT AS column_default,
                    IS_IDENTITY AS is_identity
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = %s
                    ORDER BY TABLE_NAME, ORDINAL_POSITION""",
                (schema,),
            )
            columns = self._rows(cursor)
            constraints: list[dict[str, Any]] = []
            try:
                cursor.execute(f"SHOW PRIMARY KEYS IN SCHEMA {self.quote_identifier(schema)}")
                pk_rows = self._rows(cursor)
                for r in pk_rows:
                    constraints.append({
                        "schema_name": r.get("schema_name") or schema,
                        "object_name": r.get("table_name"),
                        "constraint_name": r.get("constraint_name") or f"PK_{r.get('table_name')}",
                        "constraint_type": "PRIMARY KEY",
                        "column_name": r.get("column_name"),
                        "ordinal": r.get("key_sequence") or 1,
                    })
            except Exception:
                constraints = []
        return _canonical_snapshot(self.source.database_name, objects, columns, constraints, self.engine)


class _BigQueryCursor:
    """Lightweight DBAPI-like cursor wrapper over a BigQuery RowIterator."""

    def __init__(self, row_iter):
        self._iter = iter(row_iter)
        schema = getattr(row_iter, "schema", None) or []
        self.description = [(field.name,) for field in schema]

    def fetchmany(self, size: int = 1000) -> list[tuple]:
        batch: list[tuple] = []
        for _ in range(size):
            try:
                row = next(self._iter)
                batch.append(tuple(row.values()))
            except StopIteration:
                break
        return batch

    def fetchall(self) -> list[tuple]:
        return [tuple(row.values()) for row in self._iter]

    def fetchone(self) -> tuple | None:
        try:
            row = next(self._iter)
            return tuple(row.values())
        except StopIteration:
            return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class BigQueryAdapter(BaseDatabaseAdapter):
    engine = "BIGQUERY"

    def _project_id(self) -> str:
        cfg = get_settings()
        return (self.source.database_name or cfg.bigquery_project_id or "").strip()

    def _dataset_id(self) -> str:
        cfg = get_settings()
        return (self.source.schema_name or cfg.bigquery_dataset or "").strip()

    def _location(self) -> str | None:
        cfg = get_settings()
        loc = str(self.options.get("location") or cfg.bigquery_location or "").strip()
        return loc or None

    def _client(self):
        import google.auth
        from google.cloud import bigquery
        from google.oauth2 import credentials as oauth_credentials

        cfg = get_settings()
        project_id = self._project_id()
        raw_secret = (decrypt_password(self.source.credential_ciphertext) or cfg.bigquery_credentials_json or "").strip()
        location = self._location()
        if raw_secret:
            if raw_secret.startswith("{"):
                try:
                    info = json.loads(raw_secret)
                except json.JSONDecodeError as exc:
                    raise ValueError("BigQuery credentials must be a valid Service Account / ADC JSON or OAuth Access Token") from exc
                load_kwargs: dict[str, Any] = {}
                if str(info.get("type") or "").lower() != "authorized_user":
                    load_kwargs["scopes"] = ["https://www.googleapis.com/auth/bigquery"]
                creds, loaded_project = google.auth.load_credentials_from_dict(info, **load_kwargs)
                return bigquery.Client(
                    project=project_id or info.get("project_id") or info.get("quota_project_id") or loaded_project,
                    credentials=creds,
                    location=location,
                )
            # Support short-lived OAuth Access Token (e.g. `gcloud auth print-access-token`)
            creds = oauth_credentials.Credentials(token=raw_secret)
            return bigquery.Client(project=project_id or None, credentials=creds, location=location)
        # Keyless fallback: Application Default Credentials (ADC) or attached GCP Service Account
        return bigquery.Client(project=project_id or None, location=location)

    def quote_identifier(self, value):
        return "`" + str(value).replace("`", "") + "`"

    def qualified(self, schema, name):
        project_id = self._project_id()
        dataset_id = schema or self._dataset_id()
        return f"{self.quote_identifier(project_id)}.{self.quote_identifier(dataset_id)}.{self.quote_identifier(name)}"

    def test_connection(self):
        project_id = self._project_id()
        dataset_id = self._dataset_id()
        if not project_id:
            raise ValueError("GCP Project ID is required for BigQuery")
        if not dataset_id:
            raise ValueError("BigQuery Dataset ID is required")
        client = self._client()
        dataset = client.get_dataset(f"{project_id}.{dataset_id}")
        list(client.query("SELECT 1 AS ok").result())
        return {
            "ok": True,
            "engine": self.engine,
            "database": project_id,
            "dataset": dataset_id,
            "location": getattr(dataset, "location", None) or self._location(),
            "user": self.source.username or "service-account",
            "product_version": "Google BigQuery",
        }

    def preflight_endpoint(self):
        return ("bigquery.googleapis.com", 443)

    def preflight_passwordless(self):
        # An uploaded key, a configured server key, or Application Default Credentials may all work without a password.
        return True

    def _preflight_objects(self):
        project_id, dataset_id = self._project_id(), self._dataset_id()
        if not project_id or not dataset_id:
            raise ValueError("Enter the GCP Project ID and BigQuery Dataset ID (or pick a detected dataset)")
        client = self._client()
        tables = list(client.list_tables(f"{project_id}.{dataset_id}", max_results=1000))
        tables.sort(key=lambda t: 0 if str(getattr(t, "table_type", "TABLE")).upper() == "TABLE" else 1)
        return [(dataset_id, str(t.table_id)) for t in tables]

    def _preflight_targets(self):
        client = self._client()
        project_id = self._project_id() or getattr(client, "project", None)
        if not project_id:
            raise ValueError("GCP Project ID is required to list datasets")
        targets: list[dict[str, Any]] = []
        for idx, ds in enumerate(client.list_datasets(project_id)):
            count = None
            if idx < PREFLIGHT_TARGET_CAP:
                try:
                    count = len(list(client.list_tables(f"{project_id}.{ds.dataset_id}", max_results=1000)))
                except Exception:
                    count = None
            targets.append({"name": str(ds.dataset_id), "table_count": count, "project_id": project_id})
        return targets

    def count_rows(self, table: MigrationObject) -> int:
        client = self._client()
        sql = f"SELECT COUNT(*) AS cnt FROM {self.qualified(table.schema_name, table.object_name)}"
        rows = list(client.query(sql).result())
        return int(rows[0][0]) if rows else 0

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        client = self._client()
        projection = ",".join(self.quote_identifier(c.column_name) for c in columns) if columns else "*"
        sql = f"SELECT {projection} FROM {self.qualified(table.schema_name, table.object_name)}"
        if max_rows:
            sql += f" LIMIT {int(max_rows)}"
        if offset:
            sql += f" OFFSET {int(offset)}"
        yield _BigQueryCursor(client.query(sql).result(page_size=batch_size))

    @contextmanager
    def open_delta_cursor(self, table, columns, watermark_col, watermark_val, *, batch_size, max_rows=None):
        from google.cloud import bigquery

        client = self._client()
        projection = ",".join(self.quote_identifier(c.column_name) for c in columns) if columns else "*"
        wm = self.quote_identifier(watermark_col)
        sql = f"SELECT {projection} FROM {self.qualified(table.schema_name, table.object_name)}"
        job_config = None
        if watermark_val is not None and str(watermark_val).strip():
            sql += f" WHERE CAST({wm} AS STRING) > @watermark_val"
            job_config = bigquery.QueryJobConfig(
                query_parameters=[bigquery.ScalarQueryParameter("watermark_val", "STRING", str(watermark_val))]
            )
        sql += f" ORDER BY {wm} ASC"
        if max_rows:
            sql += f" LIMIT {int(max_rows)}"
        yield _BigQueryCursor(client.query(sql, job_config=job_config).result(page_size=batch_size))

    def discover_catalog(self):
        project_id = self._project_id()
        dataset_id = self._dataset_id()
        client = self._client()
        info_prefix = f"{self.quote_identifier(project_id)}.{self.quote_identifier(dataset_id)}.INFORMATION_SCHEMA"

        tables_sql = f"""
            SELECT table_schema AS schema_name, table_name AS object_name,
                   CASE table_type WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
            FROM {info_prefix}.TABLES
            WHERE table_type IN ('BASE TABLE', 'VIEW', 'MATERIALIZED VIEW')
            ORDER BY table_name
        """
        objects = [
            {"schema_name": r["schema_name"], "object_name": r["object_name"], "object_type": r["object_type"]}
            for r in client.query(tables_sql).result()
        ]

        cols_sql = f"""
            SELECT table_schema AS schema_name, table_name AS object_name, column_name,
                   ordinal_position AS ordinal, data_type, is_nullable, column_default
            FROM {info_prefix}.COLUMNS
            ORDER BY table_name, ordinal_position
        """
        columns = [
            {
                "schema_name": r["schema_name"],
                "object_name": r["object_name"],
                "column_name": r["column_name"],
                "ordinal": r["ordinal"],
                "data_type": r["data_type"],
                "max_length": None,
                "precision": None,
                "scale": None,
                "is_nullable": r["is_nullable"],
                "column_default": r["column_default"],
                "is_identity": "NO",
            }
            for r in client.query(cols_sql).result()
        ]

        constraints: list[dict[str, Any]] = []
        try:
            pk_sql = f"""
                SELECT k.table_schema AS schema_name, k.table_name AS object_name,
                       k.constraint_name, k.column_name, k.ordinal_position AS ordinal
                FROM {info_prefix}.KEY_COLUMN_USAGE AS k
                JOIN {info_prefix}.TABLE_CONSTRAINTS AS tc
                  ON k.constraint_name = tc.constraint_name
                 AND k.table_schema = tc.table_schema
                 AND k.table_name = tc.table_name
                WHERE tc.constraint_type = 'PRIMARY KEY'
                ORDER BY k.table_name, k.ordinal_position
            """
            for r in client.query(pk_sql).result():
                constraints.append({
                    "schema_name": r["schema_name"],
                    "object_name": r["object_name"],
                    "constraint_name": r["constraint_name"],
                    "constraint_type": "PRIMARY KEY",
                    "column_name": r["column_name"],
                    "ordinal": r["ordinal"] or 1,
                })
        except Exception:
            constraints = []

        return _canonical_snapshot(project_id, objects, columns, constraints, self.engine)


class HiveAdapter(DBAPIAdapter):
    engine = "HIVE"

    def connect(self):
        from pyhive import hive

        cfg = get_settings()
        host = (self.source.server_name or cfg.hive_host or "localhost").strip()
        port = int(self.source.port or cfg.hive_port or 10000)
        database = (self.source.database_name or "default").strip()
        username = (self.source.username or cfg.hive_username or "hive").strip()
        password = decrypt_password(self.source.credential_ciphertext) or cfg.hive_password or None
        auth = str(self.options.get("auth_mode") or cfg.hive_auth or ("CUSTOM" if password else "NONE")).strip().upper()
        kwargs: dict[str, Any] = {
            "host": host,
            "port": port,
            "database": database,
            "username": username,
            "auth": auth,
        }
        if password and auth in {"CUSTOM", "LDAP"}:
            kwargs["password"] = password
        return hive.connect(**kwargs)

    def quote_identifier(self, value):
        return "`" + str(value).replace("`", "") + "`"

    def qualified(self, schema, name):
        db_name = schema or self.source.database_name or "default"
        return f"{self.quote_identifier(db_name)}.{self.quote_identifier(name)}"

    def test_connection(self):
        with self._cursor() as cursor:
            try:
                cursor.execute("SELECT current_database(), version()")
                row = cursor.fetchone()
                database = row[0] if row else (self.source.database_name or "default")
                version = row[1] if row and len(row) > 1 else "4.0"
            except Exception:
                cursor.execute("SELECT 1")
                cursor.fetchone()
                database = self.source.database_name or "default"
                version = "HiveServer2"
        return {
            "ok": True,
            "engine": self.engine,
            "database": database,
            "user": self.source.username or "hive",
            "product_version": f"Apache Hive {version}",
        }

    def preflight_passwordless(self):
        auth = str(self.options.get("auth_mode") or "NONE").strip().upper()
        return auth in {"NONE", "NOSASL"} or bool(self.source.credential_ciphertext)

    def _preflight_objects(self):
        db_name = (self.source.database_name or "default").strip()
        with self._cursor() as cursor:
            cursor.execute(f"SHOW TABLES IN {self.quote_identifier(db_name)}")
            return [(db_name, str(r[0]).strip()) for r in cursor.fetchall() if r and r[0]]

    def _preflight_targets(self):
        targets: list[dict[str, Any]] = []
        with self._clone(database_name="default")._cursor() as cursor:
            cursor.execute("SHOW DATABASES")
            names = [str(r[0]).strip() for r in cursor.fetchall() if r and r[0]]
            for idx, name in enumerate(names):
                count = None
                if idx < PREFLIGHT_TARGET_CAP:
                    try:
                        cursor.execute(f"SHOW TABLES IN {self.quote_identifier(name)}")
                        count = len(cursor.fetchall())
                    except Exception:
                        count = None
                targets.append({"name": name, "table_count": count})
        return targets

    def discover_catalog(self):
        import re as _re

        db_name = (self.source.database_name or "default").strip()
        objects: list[dict[str, Any]] = []
        columns: list[dict[str, Any]] = []
        with self._cursor() as cursor:
            views: set[str] = set()
            try:
                cursor.execute(f"SHOW VIEWS IN {self.quote_identifier(db_name)}")
                views = {str(r[0]).strip().lower() for r in cursor.fetchall() if r and r[0]}
            except Exception:
                views = set()

            cursor.execute(f"SHOW TABLES IN {self.quote_identifier(db_name)}")
            table_names = [str(r[0]).strip() for r in cursor.fetchall() if r and r[0]]

            for tbl in table_names:
                obj_type = "VIEW" if tbl.lower() in views else "TABLE"
                objects.append({
                    "schema_name": db_name,
                    "object_name": tbl,
                    "object_type": obj_type,
                })
                cursor.execute(f"DESCRIBE {self.qualified(db_name, tbl)}")
                ordinal = 0
                for row in cursor.fetchall():
                    col_name = str(row[0] or "").strip() if len(row) > 0 else ""
                    raw_type = str(row[1] or "").strip() if len(row) > 1 else ""
                    if not col_name or col_name.startswith("#"):
                        if col_name.startswith("# Partition"):
                            break
                        continue
                    ordinal += 1
                    precision = None
                    scale = None
                    m_dec = _re.match(r"^(?:decimal|numeric)\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)$", raw_type.lower())
                    if m_dec:
                        precision = int(m_dec.group(1))
                        scale = int(m_dec.group(2))
                    columns.append({
                        "schema_name": db_name,
                        "object_name": tbl,
                        "column_name": col_name,
                        "ordinal": ordinal,
                        "data_type": raw_type,
                        "max_length": None,
                        "precision": precision,
                        "scale": scale,
                        "is_nullable": "YES",
                        "column_default": None,
                        "is_identity": "NO",
                    })
        return _canonical_snapshot(db_name, objects, columns, [], self.engine)


class _RestApiCursor:
    """Lightweight DBAPI-like cursor wrapper over fetched REST API JSON records."""

    def __init__(self, rows: list[tuple], col_names: list[str]):
        self._rows = rows
        self._idx = 0
        self.description = [(name,) for name in col_names]

    def fetchmany(self, size: int = 1000) -> list[tuple]:
        batch = self._rows[self._idx : self._idx + size]
        self._idx += len(batch)
        return batch

    def fetchall(self) -> list[tuple]:
        rest = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rest

    def fetchone(self) -> tuple | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class RestApiAdapter(BaseDatabaseAdapter):
    engine = "REST_API"

    def _base_url(self) -> str:
        raw = str(self.source.server_name or "").strip().rstrip("/")
        if not raw:
            raise ValueError("Base URL is required for REST API source")
        if not raw.startswith(("http://", "https://")):
            scheme = "http://" if raw.startswith(("localhost", "127.0.0.1")) else "https://"
            raw = f"{scheme}{raw}"
        from urllib.parse import urlparse

        parsed = urlparse(raw)
        if parsed.port is None and self.source.port and int(self.source.port) not in {80, 443}:
            netloc = f"{parsed.hostname}:{int(self.source.port)}"
            raw = f"{parsed.scheme}://{netloc}{parsed.path}"
        return raw.rstrip("/")

    def _endpoints(self) -> list[str]:
        raw = str(self.options.get("endpoints") or self.source.schema_name or "").strip()
        items = [ep.strip().strip("/") for ep in raw.replace("\n", ",").split(",") if ep.strip()]
        return items

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        auth_mode = str(self.options.get("auth_mode") or "NONE").strip().upper()
        secret = (decrypt_password(self.source.credential_ciphertext) or "").strip()
        username = (self.source.username or "").strip()
        if auth_mode == "BEARER" and secret:
            headers["Authorization"] = secret if secret.lower().startswith("bearer ") else f"Bearer {secret}"
        elif auth_mode == "API_KEY" and secret:
            hdr_name = str(self.options.get("api_key_header") or "X-API-Key").strip() or "X-API-Key"
            headers[hdr_name] = secret
        elif auth_mode == "BASIC" and (username or secret):
            token = base64.b64encode(f"{username}:{secret}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _extract_records(self, payload: Any) -> tuple[list[dict[str, Any]], int | None, bool]:
        data_path = str(self.options.get("data_path") or "").strip()
        total_hint: int | None = None
        has_more = False
        target = payload
        if isinstance(payload, dict):
            if isinstance(payload.get("total"), int):
                total_hint = payload["total"]
            if isinstance(payload.get("has_more"), bool):
                has_more = payload["has_more"]
            elif payload.get("next"):
                has_more = True
        if data_path and isinstance(payload, dict):
            for part in data_path.split("."):
                if isinstance(target, dict) and part in target:
                    target = target[part]
                else:
                    target = []
                    break
        elif isinstance(payload, dict):
            for key in ("data", "results", "items", "records", "value"):
                if isinstance(payload.get(key), list):
                    target = payload[key]
                    break
            else:
                list_vals = [v for v in payload.values() if isinstance(v, list)]
                target = list_vals[0] if list_vals else [payload]
        if not isinstance(target, list):
            target = [target] if isinstance(target, dict) else []
        rows = [r for r in target if isinstance(r, dict)]
        return rows, total_hint, has_more

    @staticmethod
    def _http_client(timeout: float = 20.0):
        import httpx

        # Force IPv4 (`0.0.0.0`) to prevent `[Errno 101] Network is unreachable` on IPv6-disabled cloud containers (e.g. Render)
        transport = httpx.HTTPTransport(local_address="0.0.0.0", retries=2)
        return httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def _fetch_endpoint_rows(self, endpoint: str, *, max_rows: int | None = None) -> tuple[list[dict[str, Any]], int | None]:
        base = self._base_url()
        ep = endpoint.strip().lstrip("/")
        url = f"{base}/{ep}" if ep else base
        headers = self._headers()
        all_rows: list[dict[str, Any]] = []
        total_hint: int | None = None
        page = 1
        page_size = min(200, max_rows) if max_rows else 200
        seen_first_page: str | None = None
        pagination_style: str | None = None  # "page" | "skip" | "offset"
        next_url: str | None = None

        with self._http_client(timeout=20.0) as client:
            while True:
                if next_url:
                    resp = client.get(next_url, headers=headers)
                elif pagination_style == "skip":
                    resp = client.get(url, headers=headers, params={"skip": len(all_rows), "limit": page_size})
                elif pagination_style == "offset":
                    resp = client.get(url, headers=headers, params={"offset": len(all_rows), "limit": page_size})
                else:
                    resp = client.get(url, headers=headers, params={"page": page, "limit": page_size})

                if resp.status_code >= 400:
                    raise RuntimeError(f"REST API {url} returned HTTP {resp.status_code}: {resp.text[:200]}")
                payload = resp.json()
                rows, t_hint, has_more = self._extract_records(payload)
                if t_hint is not None and total_hint is None:
                    total_hint = t_hint
                if not rows:
                    break

                if page == 1 and isinstance(payload, dict):
                    if "skip" in payload:
                        pagination_style = "skip"
                    elif "offset" in payload:
                        pagination_style = "offset"

                sig = json.dumps(rows[0], sort_keys=True, default=str)
                if page > 1 and sig == seen_first_page:
                    # API ignored `page=2`; try `skip` then `offset` before giving up
                    if pagination_style is None:
                        pagination_style = "skip"
                        resp2 = client.get(url, headers=headers, params={"skip": len(all_rows), "limit": page_size})
                        if resp2.status_code < 400:
                            rows2, _, has_more = self._extract_records(resp2.json())
                            if rows2 and json.dumps(rows2[0], sort_keys=True, default=str) != seen_first_page:
                                rows = rows2
                                sig = json.dumps(rows[0], sort_keys=True, default=str)
                            else:
                                pagination_style = "offset"
                                resp3 = client.get(url, headers=headers, params={"offset": len(all_rows), "limit": page_size})
                                if resp3.status_code < 400:
                                    rows3, _, has_more = self._extract_records(resp3.json())
                                    if rows3 and json.dumps(rows3[0], sort_keys=True, default=str) != seen_first_page:
                                        rows = rows3
                                        sig = json.dumps(rows[0], sort_keys=True, default=str)
                                    else:
                                        break
                                else:
                                    break
                        else:
                            break
                    else:
                        break

                if page == 1:
                    seen_first_page = sig
                all_rows.extend(rows)

                next_raw = payload.get("next") if isinstance(payload, dict) else None
                next_url = str(next_raw) if isinstance(next_raw, str) and next_raw.startswith(("http://", "https://")) else None

                if max_rows and len(all_rows) >= max_rows:
                    all_rows = all_rows[:max_rows]
                    break
                if total_hint is not None and len(all_rows) < total_hint:
                    page += 1
                    continue
                if not has_more and (len(rows) < page_size or (total_hint is not None and len(all_rows) >= total_hint)):
                    break
                page += 1
        return all_rows, total_hint

    @staticmethod
    def _infer_type(val: Any) -> str:
        import re as _re

        if isinstance(val, bool):
            return "boolean"
        if isinstance(val, int):
            return "bigint"
        if isinstance(val, float):
            return "double"
        if isinstance(val, str):
            s = val.strip()
            if _re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?", s):
                return "datetime"
            if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
                return "date"
        return "string"

    @staticmethod
    def _serialize_val(val: Any) -> Any:
        if isinstance(val, (dict, list)):
            return json.dumps(val, default=str)
        return val

    def quote_identifier(self, value):
        return "`" + str(value).replace("`", "") + "`"

    def qualified(self, schema, name):
        ns = schema or self.source.database_name or "api"
        return f"{self.quote_identifier(ns)}.{self.quote_identifier(name)}"

    def test_connection(self):
        base = self._base_url()
        endpoints = self._endpoints()
        headers = self._headers()
        probe_url = f"{base}/{endpoints[0]}" if endpoints else base
        with self._http_client(timeout=15.0) as client:
            resp = client.get(probe_url, headers=headers, params={"page": 1, "limit": 1} if endpoints else None)
            if resp.status_code >= 400:
                raise RuntimeError(f"REST API returned HTTP {resp.status_code} at {probe_url}")
            resp.json()
        return {
            "ok": True,
            "engine": self.engine,
            "database": self.source.database_name or base,
            "endpoints": endpoints,
            "user": self.source.username or str(self.options.get("auth_mode") or "NONE"),
            "product_version": f"REST API ({len(endpoints) or 1} endpoint(s))",
        }

    def preflight_endpoint(self):
        from urllib.parse import urlparse

        try:
            parsed = urlparse(self._base_url())
        except ValueError:
            return None
        if not parsed.hostname:
            return None
        return parsed.hostname, int(parsed.port or (443 if parsed.scheme == "https" else 80))

    def preflight_passwordless(self):
        return str(self.options.get("auth_mode") or "NONE").strip().upper() == "NONE" or bool(self.source.credential_ciphertext)

    def _preflight_objects(self):
        from concurrent.futures import ThreadPoolExecutor

        endpoints = self._endpoints()
        if not endpoints:
            raise ValueError("Enter at least one comma-separated endpoint (e.g. customers, orders)")
        issues: list[str] = []
        found: list[tuple[str, str]] = []

        def probe(ep: str):
            try:
                rows, _ = self._fetch_endpoint_rows(ep, max_rows=1)
                return ep, rows, None
            except Exception as exc:
                return ep, [], exc

        with ThreadPoolExecutor(max_workers=min(8, len(endpoints))) as pool:
            for ep, rows, exc in pool.map(probe, endpoints[:20]):
                if exc is not None:
                    issues.append(f"{ep}: {str(exc)[:120]}")
                elif not rows:
                    issues.append(f"{ep}: returned no JSON records (set JSON Data Path if nested)")
                else:
                    found.append((self.source.database_name or "api", ep))
        self._preflight_data_issues = issues
        return found

    def _preflight_targets(self):
        """Suggest endpoints from /openapi.json (or the API root) when the API describes itself."""
        base = self._base_url()
        suggestions: list[str] = []
        with self._http_client(timeout=6.0) as client:
            for path in ("openapi.json", "swagger.json", "v3/api-docs", "swagger/v1/swagger.json", ""):
                try:
                    resp = client.get(f"{base}/{path}" if path else base, headers=self._headers())
                    if resp.status_code >= 400:
                        continue
                    payload = resp.json()
                except Exception:
                    continue
                if isinstance(payload, dict) and isinstance(payload.get("paths"), dict):
                    for p, ops in payload["paths"].items():
                        if "{" in p or not isinstance(ops, dict) or "get" not in ops:
                            continue
                        seg = p.strip("/").split("/")[0]
                        if seg and seg not in suggestions:
                            suggestions.append(seg)
                    break
                if path == "" and isinstance(payload, dict):
                    for key, val in payload.items():
                        if isinstance(val, str) and val.startswith(("http://", "https://", "/")):
                            seg = val.rstrip("/").split("/")[-1]
                            if seg and seg not in suggestions:
                                suggestions.append(seg)
                        elif isinstance(val, list) and val and isinstance(val[0], dict) and key not in suggestions:
                            suggestions.append(key)
        return [{"name": s, "table_count": None} for s in suggestions[:50]]

    def _preflight_extra_detected(self, phase):
        """https:// Base URL -> port 443 (no manual typing)."""
        raw = str(self.source.server_name or "").strip().lower()
        if raw.startswith("https://") and "://" in raw:
            from urllib.parse import urlparse

            explicit = urlparse(raw).port
            if not explicit and int(self.source.port or 0) != 443:
                return {"auto_filled": {"port": 443}}
        return {}

    def count_rows(self, table: MigrationObject) -> int:
        rows, total_hint = self._fetch_endpoint_rows(table.object_name)
        return total_hint if total_hint is not None else len(rows)

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        fetch_limit = (offset + max_rows) if max_rows else None
        raw_rows, _ = self._fetch_endpoint_rows(table.object_name, max_rows=fetch_limit)
        if offset:
            raw_rows = raw_rows[offset:]
        if max_rows:
            raw_rows = raw_rows[:max_rows]
        col_names = [c.column_name for c in columns] if columns else (list(raw_rows[0].keys()) if raw_rows else [])
        tuples = [tuple(self._serialize_val(r.get(col)) for col in col_names) for r in raw_rows]
        yield _RestApiCursor(tuples, col_names)

    @contextmanager
    def open_delta_cursor(self, table, columns, watermark_col, watermark_val, *, batch_size, max_rows=None):
        raw_rows, _ = self._fetch_endpoint_rows(table.object_name)
        if watermark_val is not None and str(watermark_val).strip():
            raw_rows = [r for r in raw_rows if str(r.get(watermark_col) or "") > str(watermark_val)]
        raw_rows.sort(key=lambda r: str(r.get(watermark_col) or ""))
        if max_rows:
            raw_rows = raw_rows[:max_rows]
        col_names = [c.column_name for c in columns] if columns else (list(raw_rows[0].keys()) if raw_rows else [])
        tuples = [tuple(self._serialize_val(r.get(col)) for col in col_names) for r in raw_rows]
        yield _RestApiCursor(tuples, col_names)

    def discover_catalog(self):
        endpoints = self._endpoints()
        if not endpoints:
            raise ValueError("Please specify at least one REST API endpoint (e.g. customers, orders, products)")
        ns = (self.source.database_name or "rest_api").strip()
        objects: list[dict[str, Any]] = []
        columns: list[dict[str, Any]] = []
        constraints: list[dict[str, Any]] = []
        for ep in endpoints:
            tbl_name = ep.split("/")[-1] or ep
            sample_rows, _ = self._fetch_endpoint_rows(ep, max_rows=50)
            objects.append({"schema_name": ns, "object_name": tbl_name, "object_type": "TABLE"})
            col_order: list[str] = []
            col_types: dict[str, str] = {}
            for row in sample_rows:
                for k, v in row.items():
                    if k not in col_types:
                        col_order.append(k)
                        col_types[k] = "string"
                    if v is not None:
                        inferred = self._infer_type(v)
                        if col_types[k] == "string" and inferred != "string":
                            col_types[k] = inferred
                        elif col_types[k] == "bigint" and inferred == "double":
                            col_types[k] = "double"
            for idx, col_name in enumerate(col_order, start=1):
                columns.append({
                    "schema_name": ns,
                    "object_name": tbl_name,
                    "column_name": col_name,
                    "ordinal": idx,
                    "data_type": col_types[col_name],
                    "max_length": None,
                    "precision": None,
                    "scale": None,
                    "is_nullable": "YES",
                    "column_default": None,
                    "is_identity": "NO",
                })
            # Heuristic primary key detection for Silver/Gold MERGE & star-schema joins
            singular = tbl_name.lower().rstrip("s")
            pk_col = next(
                (c for c in col_order if c.lower() in {"id", f"{tbl_name.lower()}_id", f"{tbl_name.lower()}id", f"{singular}_id", f"{singular}id"}),
                None,
            )
            if pk_col:
                constraints.append({
                    "schema_name": ns,
                    "object_name": tbl_name,
                    "constraint_name": f"PK_{tbl_name}",
                    "constraint_type": "PRIMARY KEY",
                    "column_name": pk_col,
                    "ordinal": 1,
                })
        return _canonical_snapshot(ns, objects, columns, constraints, self.engine)


class AwsS3Adapter(BaseDatabaseAdapter):
    engine = "AWS_S3"

    def _bucket(self) -> str:
        b = (self.source.database_name or "").strip().removeprefix("s3://").split("/")[0]
        if not b:
            raise ValueError("S3 Bucket Name is required")
        return b

    def _prefix(self) -> str:
        return (self.source.schema_name or "").strip().lstrip("/")

    def _client(self):
        if getattr(self, "_cached_s3_client", None) is not None:
            return self._cached_s3_client
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config

        cfg = get_settings()
        srv = (self.source.server_name or cfg.aws_region or "us-east-1").strip()
        access_key = (self.source.username or cfg.aws_access_key_id or "").strip()
        secret_key = (decrypt_password(self.source.credential_ciphertext) or cfg.aws_secret_access_key or "").strip()

        kwargs: dict[str, Any] = {}
        if srv.startswith(("http://", "https://")):
            kwargs["endpoint_url"] = srv
            kwargs["region_name"] = str(self.options.get("location") or cfg.aws_region or "us-east-1")
        else:
            kwargs["region_name"] = srv or cfg.aws_region or "us-east-1"

        config_kwargs: dict[str, Any] = {
            "retries": {"max_attempts": 5, "mode": "standard"},
            "connect_timeout": 15,
            "read_timeout": 30,
        }
        if access_key and secret_key:
            kwargs["aws_access_key_id"] = access_key
            kwargs["aws_secret_access_key"] = secret_key
        elif not access_key and not secret_key and srv.startswith(("http://", "https://")):
            # Allow public/anonymous S3 buckets if no keys provided
            config_kwargs["signature_version"] = UNSIGNED
        kwargs["config"] = Config(**config_kwargs)
        self._cached_s3_client = boto3.client("s3", **kwargs)
        return self._cached_s3_client

    def _retry_s3(self, fn):
        import time
        from botocore.exceptions import BotoCoreError

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                return fn()
            except BotoCoreError as exc:
                last_exc = exc
                if "SSL" not in str(exc) and "EOF" not in str(exc) and "Connection" not in str(exc):
                    raise
                self._cached_s3_client = None
                time.sleep(0.5 * (attempt + 1))
        raise last_exc  # type: ignore[misc]

    def _list_data_objects(self) -> list[dict[str, str]]:
        if getattr(self, "_cached_objects", None) is not None:
            return self._cached_objects

        def _fetch() -> list[dict[str, str]]:
            client = self._client()
            bucket = self._bucket()
            prefix = self._prefix()
            paginator = client.get_paginator("list_objects_v2")
            found: list[dict[str, str]] = []
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = str(obj.get("Key") or "")
                    low = key.lower()
                    if key.endswith("/") or not low.endswith((".csv", ".json", ".jsonl", ".ndjson", ".parquet")):
                        continue
                    fname = key.rsplit("/", 1)[-1]
                    tbl_name = fname.rsplit(".", 1)[0]
                    ext = low.rsplit(".", 1)[-1]
                    found.append({"key": key, "table": tbl_name, "ext": ext})
            return found

        self._cached_objects = self._retry_s3(_fetch)
        return self._cached_objects

    def _read_object_rows(self, s3_key: str, ext: str, *, max_rows: int | None = None) -> tuple[list[dict[str, Any]], list[str]]:
        import csv
        import io

        def _get_body() -> bytes:
            client = self._client()
            bucket = self._bucket()
            return client.get_object(Bucket=bucket, Key=s3_key)["Body"].read()

        body = self._retry_s3(_get_body)

        if ext == "parquet":
            import pyarrow.parquet as pq

            table = pq.read_table(io.BytesIO(body))
            if max_rows:
                table = table.slice(0, max_rows)
            rows = table.to_pylist()
            cols = [f.name for f in table.schema]
            return rows, cols

        text = body.decode("utf-8", errors="replace")
        if ext == "csv":
            reader = csv.DictReader(io.StringIO(text))
            cols = list(reader.fieldnames or [])
            rows = []
            for row in reader:
                rows.append(dict(row))
                if max_rows and len(rows) >= max_rows:
                    break
            return rows, cols

        # json / jsonl / ndjson
        if ext in {"jsonl", "ndjson"}:
            rows = []
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    rows.append(obj)
                if max_rows and len(rows) >= max_rows:
                    break
        else:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                rows = [r for r in parsed if isinstance(r, dict)]
            elif isinstance(parsed, dict):
                list_vals = [v for v in parsed.values() if isinstance(v, list)]
                rows = [r for r in list_vals[0] if isinstance(r, dict)] if list_vals else [parsed]
            else:
                rows = []
            if max_rows:
                rows = rows[:max_rows]
        cols = list(rows[0].keys()) if rows else []
        return rows, cols

    @staticmethod
    def _infer_value_type(val: Any) -> str:
        if isinstance(val, bool):
            return "boolean"
        if isinstance(val, int):
            return "bigint"
        if isinstance(val, float):
            return "double"
        if isinstance(val, str):
            s = val.strip()
            if s.lower() in {"true", "false"}:
                return "boolean"
            try:
                int(s)
                return "bigint"
            except ValueError:
                pass
            try:
                float(s)
                return "double"
            except ValueError:
                pass
        return "string"

    def quote_identifier(self, value):
        return "`" + str(value).replace("`", "") + "`"

    def qualified(self, schema, name):
        ns = schema or self._bucket()
        return f"{self.quote_identifier(ns)}.{self.quote_identifier(name)}"

    def test_connection(self):
        client = self._client()
        bucket = self._bucket()
        prefix = self._prefix()
        resp = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=5)
        count = resp.get("KeyCount", 0)
        return {
            "ok": True,
            "engine": self.engine,
            "database": bucket,
            "prefix": prefix,
            "sample_objects": count,
            "user": self.source.username or "iam-or-public",
            "product_version": "Amazon S3 (Free Tier Compatible)",
        }

    def preflight_endpoint(self):
        from urllib.parse import urlparse

        cfg = get_settings()
        srv = (self.source.server_name or cfg.aws_region or "us-east-1").strip()
        if srv.startswith(("http://", "https://")):
            parsed = urlparse(srv)
            return (parsed.hostname, int(parsed.port or (443 if parsed.scheme == "https" else 80))) if parsed.hostname else None
        return f"s3.{srv}.amazonaws.com", 443

    def preflight_passwordless(self):
        srv = str(self.source.server_name or "").strip()
        cfg = get_settings()
        return (
            srv.startswith(("http://", "https://"))
            or bool(self.source.username and self.source.credential_ciphertext)
            or bool(cfg.aws_access_key_id and cfg.aws_secret_access_key)
            # ~/.aws profile only after the user clicked "Allow" on the consent card.
            or bool(self.options.get("local_profile_allowed"))
        )

    def _preflight_objects(self):
        bucket = self._bucket()
        seen: list[tuple[str, str]] = []
        for item in self._list_data_objects():
            key = (bucket, item["table"])
            if key not in seen:
                seen.append(key)
        return seen

    def _preflight_targets(self):
        resp = self._client().list_buckets()
        return [{"name": str(b.get("Name")), "table_count": None} for b in resp.get("Buckets", []) if b.get("Name")]

    def _preflight_extra_detected(self, phase):
        """Clickable folder prefixes inside the selected bucket (fills S3 Prefix / schema_name)."""
        bucket = (self.source.database_name or "").strip().removeprefix("s3://").split("/")[0]
        if not bucket:
            return {}
        prefix = self._prefix()
        if prefix and not prefix.endswith("/"):
            prefix = prefix.rsplit("/", 1)[0] + "/" if "/" in prefix else ""
        resp = self._retry_s3(lambda: self._client().list_objects_v2(
            Bucket=bucket, Prefix=prefix, Delimiter="/", MaxKeys=1000))
        prefixes = [str(p.get("Prefix")) for p in resp.get("CommonPrefixes", []) if p.get("Prefix")]
        return {"available_prefixes": [
            {"name": p, "field": "schema_name", "table_count": None} for p in prefixes[:PREFLIGHT_TARGET_CAP * 4]
        ]}

    def _find_table_objects(self, table_name: str) -> list[dict[str, str]]:
        matches = [o for o in self._list_data_objects() if o["table"].lower() == table_name.lower()]
        if not matches:
            raise ValueError(f"No CSV/JSON/Parquet object found in S3 bucket '{self._bucket()}' for '{table_name}'")
        return matches

    def count_rows(self, table: MigrationObject) -> int:
        total = 0
        for obj in self._find_table_objects(table.object_name):
            rows, _ = self._read_object_rows(obj["key"], obj["ext"])
            total += len(rows)
        return total

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        all_rows: list[dict[str, Any]] = []
        cols: list[str] = []
        for obj in self._find_table_objects(table.object_name):
            rows, c = self._read_object_rows(obj["key"], obj["ext"])
            if not cols:
                cols = c
            all_rows.extend(rows)
        if offset:
            all_rows = all_rows[offset:]
        if max_rows:
            all_rows = all_rows[:max_rows]
        col_names = [c.column_name for c in columns] if columns else cols
        tuples = [tuple(json.dumps(r.get(col), default=str) if isinstance(r.get(col), (dict, list)) else r.get(col) for col in col_names) for r in all_rows]
        yield _RestApiCursor(tuples, col_names)

    @contextmanager
    def open_delta_cursor(self, table, columns, watermark_col, watermark_val, *, batch_size, max_rows=None):
        all_rows: list[dict[str, Any]] = []
        cols: list[str] = []
        for obj in self._find_table_objects(table.object_name):
            rows, c = self._read_object_rows(obj["key"], obj["ext"])
            if not cols:
                cols = c
            all_rows.extend(rows)
        if watermark_val is not None and str(watermark_val).strip():
            all_rows = [r for r in all_rows if str(r.get(watermark_col) or "") > str(watermark_val)]
        all_rows.sort(key=lambda r: str(r.get(watermark_col) or ""))
        if max_rows:
            all_rows = all_rows[:max_rows]
        col_names = [c.column_name for c in columns] if columns else cols
        tuples = [tuple(json.dumps(r.get(col), default=str) if isinstance(r.get(col), (dict, list)) else r.get(col) for col in col_names) for r in all_rows]
        yield _RestApiCursor(tuples, col_names)

    def discover_catalog(self):
        bucket = self._bucket()
        items = self._list_data_objects()
        if not items:
            raise ValueError(f"No CSV, JSON, or Parquet files found in s3://{bucket}/{self._prefix()}")
        seen_tables: dict[str, dict[str, str]] = {}
        for item in items:
            seen_tables.setdefault(item["table"], item)
        objects: list[dict[str, Any]] = []
        columns: list[dict[str, Any]] = []
        constraints: list[dict[str, Any]] = []
        for tbl_name, item in seen_tables.items():
            sample_rows, col_names = self._read_object_rows(item["key"], item["ext"], max_rows=50)
            objects.append({"schema_name": bucket, "object_name": tbl_name, "object_type": "TABLE"})
            col_types: dict[str, str] = {c: "string" for c in col_names}
            for row in sample_rows:
                for c in col_names:
                    v = row.get(c)
                    if v is not None and str(v).strip() != "":
                        inferred = self._infer_value_type(v)
                        if col_types[c] == "string" and inferred != "string":
                            col_types[c] = inferred
                        elif col_types[c] == "bigint" and inferred == "double":
                            col_types[c] = "double"
            for idx, c in enumerate(col_names, start=1):
                columns.append({
                    "schema_name": bucket,
                    "object_name": tbl_name,
                    "column_name": c,
                    "ordinal": idx,
                    "data_type": col_types[c],
                    "max_length": None,
                    "precision": None,
                    "scale": None,
                    "is_nullable": "YES",
                    "column_default": None,
                    "is_identity": "NO",
                })
            singular = tbl_name.lower().rstrip("s")
            pk_col = next(
                (c for c in col_names if c.lower() in {"id", f"{tbl_name.lower()}_id", f"{tbl_name.lower()}id", f"{singular}_id", f"{singular}id"}),
                None,
            )
            if pk_col:
                constraints.append({
                    "schema_name": bucket,
                    "object_name": tbl_name,
                    "constraint_name": f"PK_{tbl_name}",
                    "constraint_type": "PRIMARY KEY",
                    "column_name": pk_col,
                    "ordinal": 1,
                })
        return _canonical_snapshot(bucket, objects, columns, constraints, self.engine)


def _canonical_snapshot(database: str, objects: list[dict], columns: list[dict], constraints: list[dict], engine: str) -> dict[str, Any]:
    by_object: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for column in columns:
        key = (str(column["schema_name"]), str(column["object_name"]))
        data_type = str(column.get("data_type") or "").lower()
        if engine in {"POSTGRESQL", "MYSQL", "ORACLE", "SNOWFLAKE", "BIGQUERY", "HIVE"} and data_type.startswith("timestamp"):
            data_type = "datetime"
        default = column.get("column_default")
        is_id = (
            str(column.get("is_identity") or "").upper() in {"YES", "Y", "TRUE", "1"}
            or "nextval" in str(default or "").lower()
            or "auto_increment" in str(column.get("extra") or "").lower()
        )
        by_object.setdefault(key, []).append({
            "name": str(column["column_name"]), "ordinal": int(column.get("ordinal") or 0),
            "type": data_type, "declared_type": data_type, "system_type": data_type,
            "max_length": column.get("max_length"), "precision": column.get("precision"),
            "scale": column.get("scale"), "nullable": str(column.get("is_nullable", "YES")).upper() in {"YES", "Y", "TRUE", "1"},
            "identity": is_id,
            "computed": False, "default": None if default is None else str(default),
        })
    grouped: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for item in constraints:
        key = (str(item["schema_name"]), str(item["object_name"]))
        name = str(item["constraint_name"])
        target = grouped.setdefault(key, {}).setdefault(name, {"name": name, "type": str(item["constraint_type"]).replace(" ", "_"), "columns": []})
        target["columns"].append(str(item["column_name"]))
    return {"database": database, "objects": [{
        "database": database, "schema": str(obj["schema_name"]), "name": str(obj["object_name"]),
        "type": str(obj["object_type"]).upper(), "definition": None,
        "columns": by_object.get((str(obj["schema_name"]), str(obj["object_name"])), []),
        "dependencies": [], "parameters": [],
        "constraints": list(grouped.get((str(obj["schema_name"]), str(obj["object_name"])), {}).values()),
        "approx_row_count": None,
    } for obj in objects]}


def adapter_for_source(source: MigrationSource) -> BaseDatabaseAdapter:
    adapter = {
        "SQLSERVER": SQLServerAdapter,
        "POSTGRESQL": PostgreSQLAdapter,
        "MYSQL": MySQLAdapter,
        "ORACLE": OracleAdapter,
        "SNOWFLAKE": SnowflakeAdapter,
        "BIGQUERY": BigQueryAdapter,
        "HIVE": HiveAdapter,
        "REST_API": RestApiAdapter,
        "AWS_S3": AwsS3Adapter,
    }[normalize_engine(source.engine)]
    return adapter(source)
