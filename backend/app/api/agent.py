"""HTTP API of the interactive Migration Co-Pilot (see app/services/agent_copilot.py)."""
from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api import connectors
from app.api.routes import _admin_actor, _resolve_project_access, auth
from app.core.database import get_db
from app.models.entities import AgentSession, MigrationProject, User
from app.services import agent_copilot
from app.services.source_connector import universal_connector_id

router = APIRouter(prefix="/api", tags=["Migration Co-Pilot"])
BUNDLE_NAME = "migration-agent-bundle.zip"


class StartIn(BaseModel):
    project_id: str | None = None
    fresh: bool = False
    client_hosted: bool = True


class RespondIn(BaseModel):
    """Exactly one of: an answer to a card, a chat message, or stop."""
    card_id: str | None = None
    answer: dict | None = Field(default=None, repr=False)  # may hold form credentials; keep them out of logs
    message: str | None = None
    stop: bool = False


class BacktrackIn(BaseModel):
    stage: str


def _project_role(db: Session, project_id: str, user: dict, request: Request) -> str | None:
    project = db.get(MigrationProject, project_id)
    account = db.scalar(select(User).where(User.username == user.get("sub")))
    return _resolve_project_access(db, project, account, user, request) if project else None


def _own_session(db: Session, session_id: str, user: dict, request: Request, *, change: bool) -> AgentSession:
    """``auth`` checks project access only when the URL holds a project id, so these routes check it themselves."""
    row = db.get(AgentSession, session_id)
    if row is None or row.owner != str(user.get("sub")) or (row.workspace_id or None) != (user.get("_effective_wid") or None):
        raise HTTPException(404, "Agent session not found")
    if row.project_id:
        role = _project_role(db, row.project_id, user, request)
        if not role:
            raise HTTPException(404, "Agent session not found")
        if change and role == "VIEWER":
            raise HTTPException(403, "Project viewer role cannot modify this project")
    if change:
        _admin_actor(user)  # same rule as Databricks setup and deployment
    return row


def _run(background: BackgroundTasks, job) -> None:
    if job:
        background.add_task(job[0], *job[1])


def _guarded(call):
    try:
        return call()
    except agent_copilot.AgentConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/agent/sessions/start")
def agent_start(data: StartIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db), user=Depends(auth)):
    """Open the user's unfinished conversation, or start a new one."""
    _admin_actor(user)
    if data.project_id:
        role = _project_role(db, data.project_id, user, request)
        if not role:
            raise HTTPException(404, "Project not found")
        if role == "VIEWER":
            raise HTTPException(403, "Project viewer role cannot modify this project")
    session_id, job = _guarded(lambda: agent_copilot.start_session(
        db, user, project_id=data.project_id, fresh=data.fresh, client_hosted=data.client_hosted))
    row = _own_session(db, session_id, user, request, change=False)
    _run(background, job)
    return agent_copilot.view(row.id)


@router.get("/agent/sessions/{session_id}")
def agent_get(session_id: str, request: Request, background: BackgroundTasks, since: int | None = None,
              db: Session = Depends(get_db), user=Depends(auth)):
    """Conversation, stage, live status and open card. ``since`` returns a short reply when nothing changed."""
    row = _own_session(db, session_id, user, request, change=False)
    if str(user.get("role", "")).upper() == "ADMIN" and (not row.project_id or _project_role(db, row.project_id, user, request) != "VIEWER"):
        _run(background, agent_copilot.tick(session_id, user))
    view = agent_copilot.view(session_id)
    if since is not None and since == view["version"]:
        return {k: view[k] for k in ("session_id", "version", "status", "status_label", "thinking", "local_agent")} | {"unchanged": True}
    return view


@router.post("/agent/sessions/{session_id}/respond")
def agent_respond(session_id: str, data: RespondIn, request: Request, background: BackgroundTasks,
                  db: Session = Depends(get_db), user=Depends(auth)):
    _own_session(db, session_id, user, request, change=True)
    if sum([data.card_id is not None, data.message is not None, data.stop]) != 1:
        raise HTTPException(400, "Send a card answer, a message or stop")
    if data.stop:
        _guarded(lambda: agent_copilot.stop(session_id))
    elif data.message is not None:
        _run(background, _guarded(lambda: agent_copilot.send_message(db, session_id, user, data.message)))
    else:
        _run(background, _guarded(lambda: agent_copilot.answer_card(db, session_id, user, data.card_id, data.answer or {})))
    return agent_copilot.view(session_id)


@router.post("/agent/sessions/{session_id}/backtrack")
def agent_backtrack(session_id: str, data: BacktrackIn, request: Request, background: BackgroundTasks,
                    db: Session = Depends(get_db), user=Depends(auth)):
    _own_session(db, session_id, user, request, change=True)
    _run(background, _guarded(lambda: agent_copilot.backtrack(session_id, user, data.stage)))
    return agent_copilot.view(session_id)


@router.get("/projects/{project_id}/agent/latest")
def agent_latest(project_id: str, db: Session = Depends(get_db), user=Depends(auth)):
    session_id = agent_copilot.latest_session(db, user, project_id)
    return {"session": agent_copilot.view(session_id) if session_id else None}


# ------------------------------------------------------------------------------------------------
# Single-ZIP local agent
# ------------------------------------------------------------------------------------------------
LAUNCHER = "\r\n".join([
    "@echo off",
    "setlocal",
    "title Migration AI Studio - Local Agent",
    "cd /d \"%~dp0\"",
    "rem agent.env next to this file is the only configuration: ignore values left over from an older agent.",
    "for /f \"tokens=1 delims==\" %%V in ('set CONNECTOR_ 2^>nul') do set \"%%V=\"",
    "if not exist \"migration-agent.exe\" (",
    "  echo migration-agent.exe is missing. Extract the whole ZIP first, then open this file again.",
    "  pause",
    "  exit /b 1",
    ")",
    "echo Starting the Migration Agent. Keep this window open during the migration.",
    "\"migration-agent.exe\"",
    "echo.",
    "echo The Migration Agent has stopped.",
    "pause",
    "",
])


def _agent_exe() -> Path | None:
    app_dir = Path(__file__).resolve().parents[1]
    for path in (app_dir / "bin" / "migration-agent.exe", Path("/app/app/bin/migration-agent.exe"),
                 app_dir.parents[1] / "dist" / "migration-agent.exe"):
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def _studio_url(request: Request) -> str:
    """Address the agent calls. It refuses plain HTTP except on this computer, so a proxied host is always https."""
    url = urlsplit(str(request.base_url))
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    local = (url.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}
    scheme = forwarded if forwarded in {"http", "https"} and local else url.scheme if local else "https"
    return f"{scheme}://{url.netloc}"


@router.get("/projects/{project_id}/agent/download-bundle")
def agent_download_bundle(project_id: str, request: Request, db: Session = Depends(get_db), user=Depends(auth)):
    """One ZIP with the agent, its pairing file and a launcher.

    This pairs a new agent token (the previous one stops working), so although it is a GET it needs write access.
    """
    if user.get("project_role") == "VIEWER":
        raise HTTPException(403, "Project viewer role cannot pair a migration agent")
    connectors.admin(user)
    exe = _agent_exe()
    if exe is None:
        raise HTTPException(503, "migration-agent.exe is missing on the server (backend/app/bin). Ask your administrator to add it.")
    token = connectors.universal_register(project_id, db, user)["token"]
    config = ("# Migration AI Studio - local agent. Keep this file private: it is the key to this project's agent.\r\n"
              f"CONNECTOR_URL={_studio_url(request)}\r\n"
              f"CONNECTOR_SOURCE={universal_connector_id(project_id)}\r\n"
              "CONNECTOR_MODE=UNIVERSAL\r\n"
              f"CONNECTOR_TOKEN={token}\r\n")
    handle, path = tempfile.mkstemp(suffix=".zip")
    try:
        # Stored, not compressed: the executable doesn't shrink and this keeps the download immediate.
        with os.fdopen(handle, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_STORED) as bundle:
            bundle.write(exe, "migration-agent.exe")
            bundle.writestr("agent.env", config)
            bundle.writestr("Start_Migration_Agent.bat", LAUNCHER)
    except Exception:
        Path(path).unlink(missing_ok=True)
        raise
    return FileResponse(path, media_type="application/zip", filename=BUNDLE_NAME, headers={"Cache-Control": "no-store"},
                        background=BackgroundTask(lambda: Path(path).unlink(missing_ok=True)))
