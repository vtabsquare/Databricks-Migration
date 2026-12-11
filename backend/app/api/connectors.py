import json
import secrets
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select, update, delete
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.api.routes import auth
from app.models.entities import MigrationSource, MigrationProject
from app.models.connector import SourceConnector, ConnectorTask
from app.services.source_connector import (
    digest, connector_info, universal_connector_id, universal_agent_info, is_universal, UNIVERSAL_PREFIX,
)
from app.services.source_adapters import decrypt_password, encrypt_password, normalize_engine, source_options
from app.services import source_preflight as preflight_svc

router = APIRouter(prefix="/api")


def admin(user=Depends(auth)):
    if str(user.get("role", "")).upper() not in {"ADMIN", "LEAD", "ENGINEER"}:
        raise HTTPException(403, "Administrator permission required")
    return user


def source(db, project_id, source_id):
    row = db.get(MigrationSource, source_id)
    if not row or row.project_id != project_id:
        raise HTTPException(404, "Source not found in project")
    return row


@router.get("/projects/{project_id}/sources/{source_id}/connector")
def status(project_id: str, source_id: str, db: Session = Depends(get_db), current_user=Depends(auth)):
    from app.services.demo_mock import is_demo_user, get_demo_connector_info
    if is_demo_user(current_user.get("sub")):
        return get_demo_connector_info(source_id)
    source(db, project_id, source_id)
    return connector_info(source_id)


@router.post("/projects/{project_id}/sources/{source_id}/connector")
def register(project_id: str, source_id: str, db: Session = Depends(get_db), _=Depends(admin)):
    src = source(db, project_id, source_id)

    token = secrets.token_urlsafe(48)
    row = db.get(SourceConnector, source_id)
    if not row:
        row = SourceConnector(source_id=source_id, project_id=project_id)
        db.add(row)
    row.token_hash = digest(token)
    row.enabled = "ENABLED"
    row.last_seen = None
    row.instance_id = None
    db.execute(update(ConnectorTask).where(ConnectorTask.source_id == source_id).values(status="CANCELLED", result=None))
    db.commit()
    return {"source_id": source_id, "token": token}


@router.get("/projects/{project_id}/sources/{source_id}/connector/config")
def get_config(
    project_id: str,
    source_id: str,
    token: str = "",
    driver: str = "ODBC Driver 17 for SQL Server",
    trust_cert: bool = True,
    request: Request = None,
    db: Session = Depends(get_db),
    _=Depends(auth)
):
    src = source(db, project_id, source_id)
    try:
        options = json.loads(src.options_json) if getattr(src, "options_json", None) else {}
    except Exception:
        options = {}
    db_name = (options.get("service_name") or options.get("sid")) if src.engine == "ORACLE" else src.database_name
    db_name = db_name or src.database_name
    app_url = ""
    if request:
        app_url = str(request.base_url).rstrip("/")
        if app_url.endswith("/api"):
            app_url = app_url[:-4]

    user_val = src.username or ""
    password_val = ""
    if src.credential_ciphertext:
        try:
            password_val = decrypt_password(src.credential_ciphertext) or ""
        except RuntimeError:
            password_val = ""

    content = (
        f"# Databricks Migration AI Studio - Agent Configuration\n"
        f"# Generated for Source: {src.profile_name} ({src.id})\n"
        f"CONNECTOR_URL={app_url}\n"
        f"CONNECTOR_SOURCE={src.id}\n"
        f"CONNECTOR_ENGINE={src.engine}\n"
        f"CONNECTOR_SERVER={src.server_name}\n"
        f"CONNECTOR_PORT={src.port or ''}\n"
        f"CONNECTOR_SCHEMA={src.schema_name or ''}\n"
        f"CONNECTOR_DATABASE={db_name}\n"
        f"CONNECTOR_TOKEN={token}\n"
        f"CONNECTOR_DRIVER={driver}\n"
        f"CONNECTOR_TRUST_CERT={'true' if trust_cert else 'false'}\n"
        f"# Pre-populated Source Authentication Credentials\n"
        f"CONNECTOR_USERNAME={user_val}\n"
        f"CONNECTOR_PASSWORD={password_val}\n"
    )
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        content=content,
        media_type="text/plain",
        headers={"Content-Disposition": 'attachment; filename="agent.env"'}
    )


@router.get("/connector/download")
def download_agent(package_type: str = "exe"):
    """Download the standalone migration agent executable."""
    from fastapi.responses import FileResponse, StreamingResponse
    from pathlib import Path
    import io
    import zipfile

    current_dir = Path(__file__).resolve().parent  # app/api
    app_dir = current_dir.parent  # app
    repo_root = app_dir.parent.parent if len(app_dir.parents) >= 2 else app_dir.parent

    candidate_exe_paths = [
        app_dir / "bin" / "migration-agent.exe",
        Path.cwd() / "backend" / "app" / "bin" / "migration-agent.exe",
        Path.cwd() / "app" / "bin" / "migration-agent.exe",
        Path("/app/app/bin/migration-agent.exe"),
        Path("/app/scripts/bin/migration-agent.exe"),
        repo_root / "scripts" / "bin" / "migration-agent.exe",
        repo_root / "dist" / "migration-agent.exe",
        Path.cwd() / "scripts" / "bin" / "migration-agent.exe",
        Path.cwd() / "dist" / "migration-agent.exe",
    ]
    exe_path = None
    for p in candidate_exe_paths:
        try:
            if p.is_file() and p.stat().st_size > 0:
                exe_path = p
                break
        except Exception:
            continue

    if package_type == "exe" and exe_path:
        return FileResponse(
            str(exe_path),
            media_type="application/vnd.microsoft.portable-executable",
            filename="migration-agent.exe",
            headers={"Content-Disposition": 'attachment; filename="migration-agent.exe"'}
        )

    # Fallback to universal zip bundle if exe not present
    scripts_dir = repo_root / "scripts" if (repo_root / "scripts").is_dir() else Path("/app/scripts")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        connector_py = scripts_dir / "local_connector.py"
        if connector_py.is_file():
            z.write(connector_py, "local_connector.py")
        run_bat = scripts_dir / "run_agent.bat"
        if run_bat.is_file():
            z.write(run_bat, "run_agent.bat")
        env_example = scripts_dir / "agent.env.example"
        if env_example.is_file():
            z.write(env_example, "agent.env.example")
            z.write(env_example, "agent.env")
        reqs = scripts_dir / "connector-requirements.txt"
        if reqs.is_file():
            z.write(reqs, "requirements.txt")
        readme = (
            "======================================================================\n"
            "   Databricks Migration AI Studio - Standalone Local Agent\n"
            "======================================================================\n\n"
            "Quick Start (Windows):\n"
            "----------------------\n"
            "1. Run 'migration-agent.exe' (or 'run_agent.bat') and enter parameters.\n"
            "2. The agent connects outward over HTTPS to Migration AI Studio.\n"
        )
        z.writestr("README.txt", readme)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="migration-agent-bundle.zip"'}
    )


@router.delete("/projects/{project_id}/sources/{source_id}/connector")
def revoke(project_id: str, source_id: str, db: Session = Depends(get_db), _=Depends(admin)):
    source(db, project_id, source_id)
    row = db.get(SourceConnector, source_id)
    if not row:
        raise HTTPException(404, "Connector not registered")
    row.enabled = "REVOKED"
    row.last_seen = None
    db.execute(update(ConnectorTask).where(ConnectorTask.source_id == source_id).values(status="CANCELLED", result=None))
    db.commit()
    return {"status": "REVOKED"}


def agent(authorization: str = Header(default=""), db: Session = Depends(get_db)):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Connector authentication required")
    row = db.scalar(select(SourceConnector).where(SourceConnector.token_hash == digest(authorization[7:]),
                                                  SourceConnector.enabled == "ENABLED"))
    if not row:
        raise HTTPException(401, "Connector token invalid or revoked")
    return row


def claim_instance(db, connector, instance):
    if not instance or len(instance) > 64:
        raise HTTPException(400, "Connector instance ID required")
    now = datetime.utcnow()
    # A compare-and-set prevents two agents from sharing cursor tasks.
    changed = db.execute(update(SourceConnector).where(
        SourceConnector.source_id == connector.source_id,
        SourceConnector.enabled == "ENABLED",
        SourceConnector.token_hash == connector.token_hash,
        (SourceConnector.instance_id == None) | (SourceConnector.instance_id == instance) |
        (SourceConnector.last_seen == None) | (SourceConnector.last_seen < now - timedelta(seconds=15)),
    ).values(instance_id=instance, last_seen=now))
    if not changed.rowcount:
        raise HTTPException(409, "Another connector instance is online for this source")


@router.get("/connector/info")
def connector_info_endpoint(db: Session = Depends(get_db), connector=Depends(agent)):
    if is_universal(connector.source_id):
        project = db.get(MigrationProject, connector.project_id)
        return {"mode": "UNIVERSAL", "source_id": connector.source_id, "project_id": connector.project_id,
                "project_name": project.name if project else connector.project_id}
    src = db.get(MigrationSource, connector.source_id)
    if not src:
        raise HTTPException(404, "Source not found")
    try:
        options = json.loads(src.options_json) if getattr(src, "options_json", None) else {}
    except Exception:
        options = {}
    db_name = (options.get("service_name") or options.get("sid")) if src.engine == "ORACLE" else src.database_name
    db_name = db_name or src.database_name
    return {
        "source_id": src.id,
        "profile_name": src.profile_name,
        "engine": src.engine,
        "server_name": src.server_name,
        "port": src.port,
        "database_name": db_name,
        "schema_name": src.schema_name or "",
    }


@router.post("/connector/heartbeat")
def heartbeat(x_connector_instance: str = Header(default=""), db: Session = Depends(get_db), connector=Depends(agent)):
    claim_instance(db, connector, x_connector_instance)
    db.commit()
    return {"online": True}


def _task_scope(connector):
    """Per-source agents see their source's tasks; the Universal Agent sees every source of its project."""
    if is_universal(connector.source_id):
        project_sources = select(MigrationSource.id).where(MigrationSource.project_id == connector.project_id)
        return ConnectorTask.source_id.in_(project_sources)
    return ConnectorTask.source_id == connector.source_id


def _connection_block(src: MigrationSource) -> dict:
    """Connection details for the Universal Agent (sent only to the authenticated agent, never to browsers)."""
    options = {k: v for k, v in source_options(src).items() if not str(k).startswith("__draft")}
    password = ""
    if src.credential_ciphertext:
        try:
            password = decrypt_password(src.credential_ciphertext) or ""
        except RuntimeError:
            password = ""
    return {"engine": src.engine, "server": src.server_name, "port": src.port, "database": src.database_name,
            "schema": src.schema_name, "username": src.username or "", "password": password, "options": options}


@router.post("/connector/poll")
def poll(x_connector_instance: str = Header(default=""), db: Session = Depends(get_db), connector=Depends(agent)):
    now = datetime.utcnow()
    claim_instance(db, connector, x_connector_instance)
    scope = _task_scope(connector)
    db.execute(delete(ConnectorTask).where(scope, ConnectorTask.expires_at < now).execution_options(synchronize_session=False))
    task = db.scalar(select(ConnectorTask).where(scope,
                                                ConnectorTask.status == "QUEUED",
                                                ConnectorTask.expires_at > now).order_by(ConnectorTask.expires_at))
    result = None
    if task:
        lease = secrets.token_hex(24)
        changed = db.execute(update(ConnectorTask).where(ConnectorTask.id == task.id,
                              ConnectorTask.status == "QUEUED").values(status="RUNNING", lease=lease))
        if changed.rowcount:
            src = db.get(MigrationSource, task.source_id)
            try:
                options = json.loads(src.options_json) if getattr(src, "options_json", None) else {}
            except Exception:
                options = {}
            db_name = (options.get("service_name") or options.get("sid")) if src.engine == "ORACLE" else src.database_name
            db_name = db_name or src.database_name
            result = {"id": task.id, "lease": lease, "operation": task.operation,
                      "payload": json.loads(task.payload), "source_id": src.id,
                      "server": src.server_name, "database": db_name,
                      "engine": src.engine, "port": src.port, "schema": src.schema_name}
            if is_universal(connector.source_id):
                result["connection"] = _connection_block(src)
    db.commit()
    return {"task": result}


class ResultIn(BaseModel):
    lease: str
    ok: bool
    result: dict


@router.post("/connector/tasks/{task_id}/result")
async def complete(task_id: str, request: Request, x_connector_instance: str = Header(default=""), db: Session = Depends(get_db), connector=Depends(agent)):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 4 * 1024 * 1024:
            raise HTTPException(413, "Connector response exceeds 4 MiB; reduce source row size")
    raw_payload = bytes(body)
    if raw_payload.startswith(b"\x1f\x8b") or request.headers.get("content-encoding") == "gzip":
        import zlib
        try:
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw_payload = decoder.decompress(raw_payload, 4 * 1024 * 1024 + 1)
            if len(raw_payload) > 4 * 1024 * 1024 or decoder.unconsumed_tail:
                raise HTTPException(413, "Expanded connector response exceeds 4 MiB")
            if not decoder.eof or decoder.unused_data:
                raise ValueError("Invalid or concatenated gzip stream")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, f"Failed to decompress gzip connector payload: {exc}")
    try:
        data = ResultIn.model_validate_json(raw_payload)
    except ValueError:
        raise HTTPException(422, "Invalid connector result")
    task = db.get(ConnectorTask, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    if is_universal(connector.source_id):
        task_src = db.get(MigrationSource, task.source_id)
        if not task_src or task_src.project_id != connector.project_id:
            raise HTTPException(404, "Task not found")
    elif task.source_id != connector.source_id:
        raise HTTPException(404, "Task not found")
    if task.status != "RUNNING" or task.expires_at <= datetime.utcnow() or task.lease != data.lease:
        raise HTTPException(409, "Task expired or already completed")
    if x_connector_instance and connector.instance_id != x_connector_instance:
        connector.instance_id = x_connector_instance
    if task.operation == "preflight" and data.ok:
        # Never persist secrets in ConnectorTask.result: an imported local credential (user clicked Allow)
        # is encrypted straight into the DRAFT source, and the remaining payload is sanitized.
        result_payload = dict(data.result or {})
        credential = result_payload.pop("credential_upload", None)
        draft = db.get(MigrationSource, task.source_id)
        secrets_list = preflight_svc.source_secrets(draft)
        if credential and draft is not None and draft.status == preflight_svc.DRAFT_STATUS:
            try:
                wanted = json.loads(task.payload or "{}").get("import_credential")
            except Exception:
                wanted = False
            if wanted:
                draft.credential_ciphertext = encrypt_password(str(credential))
                result_payload.setdefault("detected_defaults", {})["credential_imported"] = True
            secrets_list.append(str(credential))
        data.result = preflight_svc.sanitize(result_payload, secrets_list)
    changed = db.execute(update(ConnectorTask).where(ConnectorTask.id == task_id,
        ConnectorTask.status == "RUNNING", ConnectorTask.lease == data.lease,
        ConnectorTask.expires_at > datetime.utcnow()).values(
        status="COMPLETED" if data.ok else "FAILED",
        result=json.dumps(data.result if data.ok else {"error": str(data.result.get("error", "Connector operation failed"))[:2000]})))
    if not changed.rowcount:
        raise HTTPException(409, "Task expired or already completed")
    connector.last_seen = datetime.utcnow()
    db.commit()
    return {"accepted": True}


# ===========================================================================
# Universal Local Connector Agent (paired once per project, serves every source)
# ===========================================================================
def _project(db, project_id):
    if not db.get(MigrationProject, project_id):
        raise HTTPException(404, "Project not found")


@router.get("/projects/{project_id}/agent")
def universal_status(project_id: str, db: Session = Depends(get_db), current_user=Depends(auth)):
    from app.services.demo_mock import is_demo_user
    _project(db, project_id)
    if is_demo_user(current_user.get("sub")):
        return {"paired": True, "status": "ONLINE", "last_seen": datetime.utcnow().isoformat(), "mock": True}
    return universal_agent_info(project_id, db)


@router.post("/projects/{project_id}/agent")
def universal_register(project_id: str, db: Session = Depends(get_db), _=Depends(admin)):
    _project(db, project_id)
    token = secrets.token_urlsafe(48)
    connector_id = universal_connector_id(project_id)
    row = db.get(SourceConnector, connector_id)
    if not row:
        row = SourceConnector(source_id=connector_id, project_id=project_id)
        db.add(row)
    row.token_hash = digest(token)
    row.enabled = "ENABLED"
    row.last_seen = None
    row.instance_id = None
    db.commit()
    return {"connector_id": connector_id, "token": token}


@router.get("/projects/{project_id}/agent/config")
def universal_config(project_id: str, token: str = "", request: Request = None, db: Session = Depends(get_db), _=Depends(auth)):
    _project(db, project_id)
    app_url = str(request.base_url).rstrip("/") if request else ""
    if app_url.endswith("/api"):
        app_url = app_url[:-4]
    content = (
        "# Databricks Migration AI Studio - Universal Local Connector Agent\n"
        "# One agent per project: serves preflight checks, discovery and extraction for every local source.\n"
        "# No database credentials are stored here; they are sent per task over the authenticated channel.\n"
        f"CONNECTOR_URL={app_url}\n"
        f"CONNECTOR_SOURCE={universal_connector_id(project_id)}\n"
        "CONNECTOR_MODE=UNIVERSAL\n"
        f"CONNECTOR_TOKEN={token}\n"
    )
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(content=content, media_type="text/plain",
                             headers={"Content-Disposition": 'attachment; filename="agent.env"'})


@router.delete("/projects/{project_id}/agent")
def universal_revoke(project_id: str, db: Session = Depends(get_db), _=Depends(admin)):
    row = db.get(SourceConnector, universal_connector_id(project_id))
    if not row:
        raise HTTPException(404, "Universal agent not paired")
    row.enabled = "REVOKED"
    row.last_seen = None
    db.commit()
    return {"status": "REVOKED"}


# ===========================================================================
# Prerequisites & Readiness Agent (automated preflight)
# ===========================================================================
class PreflightIn(BaseModel):
    phase: str = "full"                    # "env" (Phase A) | "full" (Phase A + B)
    check_ids: list[str] | None = None     # selective Re-Check
    source_id: str | None = None           # saved source being edited
    draft_source_id: str | None = None     # DRAFT reused across checks
    draft_config: dict = {}
    client_hosted: bool = False            # browser is not on localhost -> backend cannot see the user's machine
    use_local_config: bool = False         # user clicked "Allow" on the local-config consent card
    route: str | None = None               # force "agent" | "direct"


def _draft_for(db, project_id, draft_id):
    if not draft_id:
        return None
    row = db.get(MigrationSource, draft_id)
    if row and row.project_id == project_id and row.status == preflight_svc.DRAFT_STATUS:
        return row
    return None


@router.post("/projects/{project_id}/sources/preflight")
def source_preflight(project_id: str, data: PreflightIn, db: Session = Depends(get_db), current_user=Depends(auth)):
    from app.services.demo_mock import is_demo_user

    _project(db, project_id)
    cfg = dict(data.draft_config or {})
    try:
        engine = normalize_engine(cfg.get("engine"))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    cfg["engine"] = engine
    phase = "env" if str(data.phase).lower() in {"env", "a"} else "full"
    base = source(db, project_id, data.source_id) if data.source_id else None
    draft = _draft_for(db, project_id, data.draft_source_id)
    preflight_svc.cleanup_stale_drafts(db, project_id)
    agent_state = universal_agent_info(project_id, db)

    if is_demo_user(current_user.get("sub")):
        return {"mode": "DIRECT", **preflight_svc.demo_result(engine, phase, cfg), "agent": agent_state}

    has_secret = bool(str(cfg.get("password") or "").strip()) or bool((draft or base) and (draft or base).credential_ciphertext)
    agent_online = agent_state["status"] == "ONLINE"
    route_agent = data.route == "agent" or (
        data.route != "direct" and preflight_svc.needs_local_agent(engine, cfg.get("server_name"), data.client_hosted))
    # Hosted BigQuery without a key: let the user's Universal Agent detect / import gcloud ADC (consent-first).
    adc_via_agent = (engine == "BIGQUERY" and data.client_hosted and agent_online and not has_secret
                     and (phase == "env" or data.use_local_config) and data.route != "direct")
    route_agent = route_agent or adc_via_agent

    if route_agent:
        if not agent_online:
            hint = ("Local Connector Agent is not running. Pair the Universal Agent below (one-time), start migration-agent "
                    "on the machine that can reach the database, then click Re-Check.")
            return {"mode": "AGENT_REQUIRED", "agent": agent_state,
                    **preflight_svc.blocked_result(engine, phase, f"{cfg.get('server_name') or 'This host'} is only reachable from your network.", hint)}
        draft = preflight_svc.upsert_draft(db, project_id, cfg, draft, base)
        task_id = secrets.token_hex(16)
        payload = {"phase": phase, "check_ids": data.check_ids, "use_local_config": data.use_local_config,
                   "import_credential": bool(adc_via_agent and data.use_local_config)}
        db.add(ConnectorTask(id=task_id, source_id=draft.id, operation="preflight", payload=json.dumps(payload),
                             status="QUEUED",
                             expires_at=datetime.utcnow() + timedelta(seconds=preflight_svc.AGENT_PREFLIGHT_TIMEOUT_SECONDS)))
        db.commit()
        return {"mode": "AGENT_DISPATCHED", "source_id": draft.id, "draft_source_id": draft.id, "task_id": task_id,
                "timeout_seconds": preflight_svc.AGENT_PREFLIGHT_TIMEOUT_SECONDS, "agent": agent_state}

    # Direct: cloud sources, or a backend running on the user's own machine.
    local_config = None
    if not data.client_hosted:
        local_config = preflight_svc.detect_local_config(engine)
        if data.use_local_config and local_config:
            cfg = preflight_svc.apply_local_config(engine, cfg, local_config)
            if engine == "AWS_S3" and local_config.get("credential_available"):
                # Explicit "Allow": boto3 may use the local ~/.aws profile for bucket discovery.
                cfg = {**cfg, "local_profile_allowed": True}
    src = preflight_svc.transient_source(project_id, cfg, draft or base)
    result = preflight_svc.run_direct(src, phase, data.check_ids)
    if data.use_local_config and local_config:
        result.setdefault("detected_defaults", {})["auto_filled"] = local_config.get("fields", {})
    return {"mode": "DIRECT", **result, "local_config": local_config, "agent": agent_state,
            "draft_source_id": draft.id if draft else None}


@router.get("/projects/{project_id}/sources/{source_id}/preflight/{task_id}")
def source_preflight_status(project_id: str, source_id: str, task_id: str, db: Session = Depends(get_db), _=Depends(auth)):
    src = source(db, project_id, source_id)
    task = db.get(ConnectorTask, task_id)
    agent_state = universal_agent_info(project_id, db)
    if task is None or task.source_id != source_id:
        return {"status": "FAILED", "mode": "AGENT_TIMEOUT", "source_id": source_id, "agent": agent_state,
                **preflight_svc.blocked_result(src.engine, "full", "The agent check is no longer available.", preflight_svc.AGENT_TIMEOUT_HINT)}
    try:
        phase = json.loads(task.payload or "{}").get("phase", "full")
    except Exception:
        phase = "full"
    if task.status == "COMPLETED":
        try:
            result = json.loads(task.result or "{}")
        except Exception:
            result = {}
        db.delete(task)
        db.commit()
        result = preflight_svc.sanitize(result, preflight_svc.source_secrets(src))
        return {"status": "COMPLETED", "mode": "AGENT", "source_id": source_id, "draft_source_id": source_id,
                "agent": agent_state, **result}
    if task.status in {"FAILED", "CANCELLED"}:
        try:
            error = json.loads(task.result or "{}").get("error") or "Agent check failed"
        except Exception:
            error = "Agent check failed"
        db.delete(task)
        db.commit()
        return {"status": "FAILED", "mode": "AGENT", "source_id": source_id, "agent": agent_state,
                **preflight_svc.sanitize(preflight_svc.blocked_result(src.engine, phase, f"Agent check failed: {error}",
                                                                      "Fix the reported problem on the agent machine and click Re-Check."),
                                         preflight_svc.source_secrets(src))}
    if task.expires_at <= datetime.utcnow():
        db.delete(task)
        db.commit()
        return {"status": "FAILED", "mode": "AGENT_TIMEOUT", "source_id": source_id, "agent": agent_state,
                **preflight_svc.blocked_result(src.engine, phase, "No response from the Local Connector Agent within 30s.",
                                               preflight_svc.AGENT_TIMEOUT_HINT)}
    return {"status": task.status, "mode": "AGENT_DISPATCHED", "source_id": source_id, "agent": agent_state}


@router.delete("/projects/{project_id}/sources/drafts/{draft_id}")
def source_draft_delete(project_id: str, draft_id: str, db: Session = Depends(get_db), _=Depends(auth)):
    draft = _draft_for(db, project_id, draft_id)
    if draft is None:
        return {"deleted": False}
    preflight_svc.delete_draft(db, draft)
    return {"deleted": True}
