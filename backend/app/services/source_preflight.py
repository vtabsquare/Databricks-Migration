"""Prerequisites & Readiness Agent: orchestration around adapter preflight checks.

* Builds transient / DRAFT source records from the Add-Source form (nothing secret is echoed back).
* Detects local configuration files (gcloud ADC, ~/.aws, tnsnames.ora, .pgpass, my.cnf ...) and returns
  only non-secret fields so the UI can ask the user to Allow / Deny auto-fill.
* Sanitizes every result so passwords, tokens and private keys never reach the browser.
"""
from __future__ import annotations

import configparser
import ipaddress
import json
import os
import re
import socket
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.models.entities import MigrationSource
from app.services.source_adapters import (
    DEFAULT_PORTS,
    PREFLIGHT_CHECK_ORDER,
    PREFLIGHT_PHASES,
    PREFLIGHT_TITLES,
    adapter_for_source,
    decrypt_password,
    encrypt_password,
    normalize_engine,
)

LOCAL_ENGINES = {"SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE"}
DRAFT_STATUS = "DRAFT"
ACTIVE_STATUS = "ACTIVE"
DRAFT_TTL = timedelta(hours=24)
AGENT_PREFLIGHT_TIMEOUT_SECONDS = 30
AGENT_TIMEOUT_HINT = "Local Connector Agent did not respond. Ensure migration-agent is running and click Re-Check."
UNIVERSAL_PREFIX = "project:"

_SECRET_KEYS = re.compile(r"^(password|passwd|pwd|secret|client_secret|token|access_token|refresh_token|id_token|private_key|private_key_id|credentials?|credential_upload|api_key|secret_access_key|aws_secret_access_key)$", re.I)
_OPTION_FIELDS = ("ssl_mode", "charset", "service_name", "sid", "driver", "warehouse", "role", "account",
                  "location", "endpoints", "data_path", "api_key_header", "local_profile_allowed")


# ---------------------------------------------------------------------------
# Draft / transient sources
# ---------------------------------------------------------------------------
def options_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    options = {key: cfg.get(key) for key in _OPTION_FIELDS}
    options["auth_mode"] = cfg.get("connection_mode") or cfg.get("auth_mode")
    return {k: v for k, v in options.items() if v not in (None, "")}


def _clean_server(engine: str, server: str) -> str:
    server = (server or "").strip()
    return server.replace("/", "\\") if engine == "SQLSERVER" else server


def transient_source(project_id: str, cfg: dict[str, Any], base: MigrationSource | None = None) -> MigrationSource:
    """Build an unsaved MigrationSource from form values; blank password keeps the stored credential."""
    engine = normalize_engine(cfg.get("engine") or (base.engine if base else None))
    password = str(cfg.get("password") or "")
    ciphertext = encrypt_password(password) if password.strip() else (base.credential_ciphertext if base else None)
    try:
        port = int(cfg.get("port")) if cfg.get("port") not in (None, "") else None
    except (TypeError, ValueError):
        port = None
    schema = (str(cfg.get("schema_name") or "").strip() or ("PUBLIC" if engine == "SNOWFLAKE" else None))
    return MigrationSource(
        id=(base.id if base else "PREFLIGHT"), project_id=project_id,
        profile_name=str(cfg.get("profile_name") or (base.profile_name if base else "Preflight")).strip() or "Preflight",
        server_name=_clean_server(engine, str(cfg.get("server_name") or "")),
        database_name=str(cfg.get("database_name") or "").strip(),
        engine=engine, port=port or DEFAULT_PORTS[engine], schema_name=schema,
        username=(str(cfg.get("username") or "").strip() or None),
        credential_ciphertext=ciphertext,
        options_json=json.dumps(options_from_config(cfg), sort_keys=True),
    )


def upsert_draft(db, project_id: str, cfg: dict[str, Any], draft: MigrationSource | None,
                 base: MigrationSource | None = None) -> MigrationSource:
    """Create or refresh the DRAFT record the Universal Agent uses to run checks for an unsaved source."""
    from app.services.engine import uid

    values = transient_source(project_id, cfg, draft or base)
    options = json.loads(values.options_json or "{}")
    options["__draft_created"] = datetime.utcnow().isoformat()
    if base is not None:
        options["__draft_of"] = base.id
    if draft is None:
        draft = MigrationSource(id=uid("SRC"), project_id=project_id, status=DRAFT_STATUS)
        db.add(draft)
    for field in ("profile_name", "server_name", "database_name", "engine", "port", "schema_name", "username", "credential_ciphertext"):
        setattr(draft, field, getattr(values, field))
    draft.options_json = json.dumps(options, sort_keys=True)
    draft.status = DRAFT_STATUS
    db.commit()
    return draft


def cleanup_stale_drafts(db, project_id: str) -> int:
    from sqlalchemy import select

    removed = 0
    now = datetime.utcnow()
    for row in db.scalars(select(MigrationSource).where(MigrationSource.project_id == project_id,
                                                        MigrationSource.status == DRAFT_STATUS)).all():
        try:
            created = datetime.fromisoformat(json.loads(row.options_json or "{}").get("__draft_created", ""))
        except Exception:
            created = now - DRAFT_TTL - timedelta(seconds=1)
        if now - created > DRAFT_TTL:
            delete_draft(db, row, commit=False)
            removed += 1
    if removed:
        db.commit()
    return removed


def delete_draft(db, row: MigrationSource, commit: bool = True) -> None:
    from sqlalchemy import delete as sa_delete
    from app.models.connector import ConnectorTask

    db.execute(sa_delete(ConnectorTask).where(ConnectorTask.source_id == row.id))
    db.delete(row)
    if commit:
        db.commit()


def strip_draft_options(options_json: str | None) -> str:
    try:
        options = json.loads(options_json or "{}")
    except Exception:
        options = {}
    return json.dumps({k: v for k, v in options.items() if not str(k).startswith("__draft")}, sort_keys=True)


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------
def is_private_host(host: str | None) -> bool:
    """True for localhost / loopback / RFC1918 / link-local hosts and bare machine names (unreachable from the cloud)."""
    raw = str(host or "").strip().lower()
    if not raw:
        return True
    raw = re.sub(r"^[a-z]+://", "", raw).split("/")[0]
    raw = raw.split("\\")[0]
    if raw.count(":") == 1:
        raw = raw.split(":")[0]
    if raw in {"localhost", ".", "(local)", "host.docker.internal"} or raw.endswith((".local", ".lan", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(raw.strip("[]"))
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return "." not in raw  # bare NetBIOS / machine name such as PC\SQLEXPRESS


def needs_local_agent(engine: str, server: str | None, client_hosted: bool) -> bool:
    return engine in LOCAL_ENGINES and client_hosted and is_private_host(server)


# ---------------------------------------------------------------------------
# Secret sanitization
# ---------------------------------------------------------------------------
def sanitize(value: Any, secrets: list[str] | None = None) -> Any:
    """Drop secret-looking keys and redact known secret values anywhere in the payload."""
    known = [s for s in (secrets or []) if s and len(s) >= 4]

    def scrub_text(text: str) -> str:
        for secret in known:
            text = text.replace(secret, "********")
        text = re.sub(r"(?i)(pwd|password)=([^;\s]+)", r"\1=********", text)
        text = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", "[redacted private key]", text, flags=re.S)
        text = re.sub(r"\bya29\.[A-Za-z0-9_\-\.]+", "ya29.********", text)
        return text

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items() if not _SECRET_KEYS.search(str(k))}
        if isinstance(node, list):
            return [walk(v) for v in node]
        if isinstance(node, str):
            return scrub_text(node)
        return node

    return walk(value)


def source_secrets(source: MigrationSource | None) -> list[str]:
    if source is None or not source.credential_ciphertext:
        return []
    try:
        secret = decrypt_password(source.credential_ciphertext) or ""
    except Exception:
        return []
    found = [secret]
    if secret.strip().startswith("{"):
        try:
            info = json.loads(secret)
            found += [str(v) for k, v in info.items() if _SECRET_KEYS.search(str(k)) and v]
        except Exception:
            pass
    return found


# ---------------------------------------------------------------------------
# Result shapes
# ---------------------------------------------------------------------------
def check_item(check_id: str, status: str, detail: str, fix_hint: str | None = None) -> dict[str, Any]:
    return {"id": check_id, "phase": PREFLIGHT_PHASES[check_id], "title": PREFLIGHT_TITLES[check_id],
            "status": status, "detail": detail, "fix_hint": fix_hint}


def blocked_result(engine: str, phase: str, network_detail: str, fix_hint: str, **extra) -> dict[str, Any]:
    checks = [check_item("network", "FAIL", network_detail, fix_hint)]
    checks += [check_item(c, "PENDING", "Waiting for Apps & Network Reachability to pass.") for c in PREFLIGHT_CHECK_ORDER if c != "network"]
    return {"engine": engine, "phase": phase, "overall_status": "FAIL", "detected_defaults": {}, "checks": checks, **extra}


def demo_result(engine: str, phase: str, cfg: dict[str, Any]) -> dict[str, Any]:
    target = cfg.get("database_name") or {"BIGQUERY": "Students_DD", "AWS_S3": "migration-demo-bucket", "HIVE": "retail_hive"}.get(engine, "LogisticsMiniDemo")
    checks = [check_item("network", "PASS", f"Demo: connected to {cfg.get('server_name') or 'demo-host'}:{cfg.get('port') or DEFAULT_PORTS.get(engine, 443)}")]
    if phase == "env":
        checks += [check_item(c, "PENDING", "Runs after you enter target details and click Run Agent Check.") for c in ("data", "permissions", "sample")]
    else:
        checks += [check_item("data", "PASS", f"Demo: found 8 tables in {target}"),
                   check_item("permissions", "PASS", "Demo: read permissions verified"),
                   check_item("sample", "PASS", "Demo: sampled 5 rows from the first table cleanly")]
    field = {"ORACLE": "schema_name", "BIGQUERY": "schema_name", "REST_API": "endpoints"}.get(engine, "database_name")
    return {"engine": engine, "phase": phase, "overall_status": "PASS" if phase == "full" else "PARTIAL", "mock": True,
            "detected_defaults": {"target_count": 2, "available_targets": [
                {"name": "LogisticsMiniDemo", "table_count": 8, "field": field},
                {"name": "retail_hive", "table_count": 7, "field": field}]},
            "checks": checks}


# ---------------------------------------------------------------------------
# Local configuration discovery (consent-first: only non-secret fields are returned)
# ---------------------------------------------------------------------------
def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def gcloud_adc_path() -> Path | None:
    candidates = []
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        candidates.append(Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]))
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "gcloud" / "application_default_credentials.json")
    candidates.append(_home() / ".config" / "gcloud" / "application_default_credentials.json")
    return next((p for p in candidates if p.is_file()), None)


def _parse_tnsnames(text: str) -> dict[str, Any] | None:
    match = re.search(r"^\s*([A-Za-z0-9_.\-]+)\s*=\s*\(", text, re.M)
    if not match:
        return None
    block = text[match.start():]
    host = re.search(r"HOST\s*=\s*([^\s)]+)", block, re.I)
    port = re.search(r"PORT\s*=\s*(\d+)", block, re.I)
    service = re.search(r"SERVICE_NAME\s*=\s*([^\s)]+)", block, re.I)
    sid = re.search(r"\bSID\s*=\s*([^\s)]+)", block, re.I)
    fields: dict[str, Any] = {}
    if host:
        fields["server_name"] = host.group(1)
    if port:
        fields["port"] = int(port.group(1))
    if service:
        fields["service_name"] = service.group(1)
        fields["oracle_connection_type"] = "SERVICE"
    elif sid:
        fields["sid"] = sid.group(1)
        fields["oracle_connection_type"] = "SID"
    return fields or None


def detect_local_config(engine: str) -> dict[str, Any] | None:
    """Look for local config/credential files for the engine and return only non-secret auto-fill fields."""
    engine = normalize_engine(engine)
    home = _home()
    try:
        if engine == "BIGQUERY":
            path = gcloud_adc_path()
            if not path:
                return None
            info = json.loads(path.read_text(encoding="utf-8"))
            fields = {}
            project = info.get("quota_project_id") or info.get("project_id")
            if project:
                fields["database_name"] = project
            if info.get("client_email"):
                fields["username"] = info["client_email"]
            kind = "Service Account key" if info.get("type") == "service_account" else "gcloud ADC"
            return {"engine": engine, "source_file": path.name, "kind": kind, "fields": fields,
                    "credential_available": True,
                    "message": f"Local configuration detected for BigQuery ({path.name}). Allow Migration AI Studio to use it and auto-fill the GCP Project ID?"}
        if engine == "AWS_S3":
            cred, conf = home / ".aws" / "credentials", home / ".aws" / "config"
            if not cred.is_file() and not conf.is_file():
                return None
            fields: dict[str, Any] = {}
            if conf.is_file():
                parser = configparser.ConfigParser()
                parser.read(conf)
                section = "default" if parser.has_section("default") else (parser.sections()[0] if parser.sections() else None)
                if section and parser.get(section, "region", fallback=None):
                    fields["server_name"] = parser.get(section, "region")
            return {"engine": engine, "source_file": "~/.aws/credentials" if cred.is_file() else "~/.aws/config",
                    "kind": "AWS CLI profile", "fields": fields, "credential_available": cred.is_file(),
                    "message": "Local AWS CLI profile detected (~/.aws). Allow Migration AI Studio to use it (keys stay on this machine) and auto-fill the region?"}
        if engine == "ORACLE":
            dirs = [os.environ.get("TNS_ADMIN")]
            if os.environ.get("ORACLE_HOME"):
                dirs.append(str(Path(os.environ["ORACLE_HOME"]) / "network" / "admin"))
            for d in filter(None, dirs):
                tns = Path(d) / "tnsnames.ora"
                if tns.is_file():
                    fields = _parse_tnsnames(tns.read_text(encoding="utf-8", errors="ignore"))
                    if fields:
                        wallet = (Path(d) / "cwallet.sso").is_file()
                        return {"engine": engine, "source_file": "tnsnames.ora", "kind": "Oracle Net config", "fields": fields,
                                "credential_available": wallet,
                                "message": "Local configuration detected for Oracle (tnsnames.ora). Allow Migration AI Studio to auto-fill Host, Port and Service Name?"}
            sqldev = Path(os.environ.get("APPDATA", str(home))) / "SQL Developer"
            for xml in sorted(sqldev.glob("**/connections.json"))[:1] + sorted(sqldev.glob("**/connections.xml"))[:1]:
                text = xml.read_text(encoding="utf-8", errors="ignore")
                fields = {}
                for key, field in (("hostname", "server_name"), ("port", "port"), ("serviceName", "service_name"), ("user", "username"), ("sid", "sid")):
                    m = re.search(rf'"?{key}"?\s*[:=>]\s*"?(?:<StringRefAddr[^>]*>\s*<Contents>)?([^"<,\s]+)', text)
                    if m:
                        fields[field] = int(m.group(1)) if field == "port" and m.group(1).isdigit() else m.group(1)
                if fields:
                    return {"engine": engine, "source_file": xml.name, "kind": "SQL Developer connection", "fields": fields,
                            "credential_available": False,
                            "message": "Local configuration detected for Oracle (SQL Developer). Allow Migration AI Studio to auto-fill Host, Port, Service Name and Username?"}
            return None
        if engine == "POSTGRESQL":
            pgpass = Path(os.environ.get("PGPASSFILE") or ((Path(os.environ.get("APPDATA", "")) / "postgresql" / "pgpass.conf") if os.name == "nt" else home / ".pgpass"))
            if pgpass.is_file():
                for line in pgpass.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip() or line.startswith("#"):
                        continue
                    parts = line.split(":")
                    if len(parts) >= 5:
                        fields = {"server_name": parts[0] if parts[0] != "*" else "localhost"}
                        if parts[1].isdigit():
                            fields["port"] = int(parts[1])
                        if parts[2] not in ("*", ""):
                            fields["database_name"] = parts[2]
                        if parts[3] not in ("*", ""):
                            fields["username"] = parts[3]
                        return {"engine": engine, "source_file": pgpass.name, "kind": "PostgreSQL password file", "fields": fields,
                                "credential_available": True,
                                "message": f"Local configuration detected for PostgreSQL ({pgpass.name}). Allow Migration AI Studio to auto-fill Host, Port, Database and Username?"}
            if _port_open("127.0.0.1", 5432):
                return {"engine": engine, "source_file": "localhost:5432", "kind": "Running local instance",
                        "fields": {"server_name": "localhost", "port": 5432}, "credential_available": False,
                        "message": "A PostgreSQL server is listening on localhost:5432. Allow Migration AI Studio to auto-fill Host and Port?"}
            return None
        if engine == "MYSQL":
            for cnf in (home / ".my.cnf", Path("C:/ProgramData/MySQL/MySQL Server 8.0/my.ini"), Path("/etc/mysql/my.cnf")):
                if cnf.is_file():
                    parser = configparser.ConfigParser(allow_no_value=True, strict=False)
                    try:
                        parser.read(cnf)
                    except Exception:
                        continue
                    section = next((s for s in ("client", "mysql", "mysqld") if parser.has_section(s)), None)
                    if not section:
                        continue
                    fields = {}
                    if parser.get(section, "host", fallback=None):
                        fields["server_name"] = parser.get(section, "host")
                    if (parser.get(section, "port", fallback="") or "").isdigit():
                        fields["port"] = int(parser.get(section, "port"))
                    if parser.get(section, "user", fallback=None):
                        fields["username"] = parser.get(section, "user")
                    if fields:
                        return {"engine": engine, "source_file": cnf.name, "kind": "MySQL option file", "fields": fields,
                                "credential_available": False,
                                "message": f"Local configuration detected for MySQL ({cnf.name}). Allow Migration AI Studio to auto-fill Host, Port and User?"}
            if _port_open("127.0.0.1", 3306):
                return {"engine": engine, "source_file": "localhost:3306", "kind": "Running local instance",
                        "fields": {"server_name": "localhost", "port": 3306}, "credential_available": False,
                        "message": "A MySQL server is listening on localhost:3306. Allow Migration AI Studio to auto-fill Host and Port?"}
            return None
        if engine in {"SQLSERVER", "HIVE"}:
            port = 1433 if engine == "SQLSERVER" else 10000
            if _port_open("127.0.0.1", port):
                fields: dict[str, Any] = {"server_name": "localhost", "port": port}
                if engine == "SQLSERVER":
                    fields["auth_mode"] = "WINDOWS"
                else:
                    fields.update({"username": "hive", "auth_mode": "NONE"})
                label = "SQL Server (Windows Auth)" if engine == "SQLSERVER" else "HiveServer2 (Docker)"
                return {"engine": engine, "source_file": f"localhost:{port}", "kind": "Running local instance", "fields": fields,
                        "credential_available": True,
                        "message": f"{label} is listening on localhost:{port}. Allow Migration AI Studio to auto-fill the connection and discover databases?"}
            return None
    except Exception:
        return None
    return None


def apply_local_config(engine: str, cfg: dict[str, Any], local: dict[str, Any] | None) -> dict[str, Any]:
    """Merge detected non-secret fields into blank form values (user-typed values win)."""
    if not local:
        return cfg
    merged = dict(cfg)
    for key, value in (local.get("fields") or {}).items():
        is_blank = merged.get(key) in (None, "", 0)
        if is_blank or (key == "auth_mode" and engine in {"SQLSERVER", "HIVE"}):
            merged[key] = value
    if engine == "ORACLE" and local.get("fields", {}).get("service_name") and not merged.get("database_name"):
        merged["database_name"] = local["fields"]["service_name"]
    return merged


def read_local_credential(engine: str) -> str | None:
    """Only used after the user clicked Allow on a machine they control (local backend / agent)."""
    if normalize_engine(engine) == "BIGQUERY":
        path = gcloud_adc_path()
        return path.read_text(encoding="utf-8") if path else None
    return None


# ---------------------------------------------------------------------------
# Direct execution (cloud sources, or local backend reaching the database itself)
# ---------------------------------------------------------------------------
def run_direct(source: MigrationSource, phase: str, check_ids: list[str] | None = None) -> dict[str, Any]:
    try:
        adapter = adapter_for_source(source)
        result = adapter.run_preflight_checks(phase=phase, check_ids=check_ids)
    except Exception as exc:  # adapter construction / unexpected failure
        result = blocked_result(source.engine, phase, f"Preflight could not start: {exc}",
                                "Check the connection fields and click Re-Check.")
    return sanitize(result, source_secrets(source))
