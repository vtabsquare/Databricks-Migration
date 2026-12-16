"""Interactive AI Migration Agent (Co-Pilot): one persisted conversation that drives Stages 1 -> 9.

How it works
* A session is one ``agent_session`` row. Its JSON state holds the chat, the open card, the running job and
  non-secret choices. Every write is a compare-and-set, because request threads and workers both write it.
* Work runs as *steps* (``step_*``) in a background worker. A step either returns the next step or ends by
  asking something with ``Agent.ask``. Each state write checks the job id, so a replaced worker exits quietly.
* Stages 4-9 are the existing engines in ``autopilot.py``; this module adds the conversation around them.

Secrets: form values are handed to the worker in memory, encrypted into the source / Databricks row first, and are
never put in the session state, the chat or an LLM prompt.
Limits: there is no code path here that approves PROD, promotes an environment or drops anything.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.entities import AgentSession, MigrationObject, MigrationProject, MigrationRun, MigrationSchedule, MigrationSource
from app.services import agent_advisor, agent_brain, autopilot, deployment, environment_provisioning as env, source_preflight
from app.services.agent_brain import redact
from app.services.engine import uid
from app.services.source_adapters import DEFAULT_PORTS, normalize_engine
from app.services.source_connector import universal_agent_info

log = logging.getLogger(__name__)

WAITING_USER_INPUT = "WAITING_USER_INPUT"
WAITING_LOCAL_AGENT = "WAITING_LOCAL_AGENT"
RUNNING_STAGE = "RUNNING_STAGE"
DIAGNOSING_ERROR = "DIAGNOSING_ERROR"
COMPLETED = "COMPLETED"
FAILED = "FAILED"

STAGES = ("Projects", "Environment Setup", "Sources", "Discovery", "Inventory", "Layer Classification",
          "Migration Workflow", "Deployments", "Lifecycle")
MAX_MESSAGES = 250
MAX_TEXT = 2000
HEARTBEAT_SECONDS = 10.0
STALE_AFTER = timedelta(seconds=60)
POLL_SECONDS = 0.7
_sleep: Callable[[float], None] = time.sleep

Step = tuple[str, dict[str, Any]]


class AgentConflict(Exception):
    """The answer no longer fits the conversation (card already answered, a job is running ...)."""


class _Superseded(Exception):
    """This worker's job was stopped or replaced."""


class _Redirect(Exception):
    """A change the user confirmed while a job was running takes over now."""

    def __init__(self, step: Step):
        self.step = step
        super().__init__(step[0])


# ------------------------------------------------------------------------------------------------
# State
# ------------------------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    from app.services.engine import uid
    return uid(prefix)


def _load(row: AgentSession) -> dict[str, Any]:
    return json.loads(row.state_json or "{}")


def read(session_id: str) -> tuple[AgentSession, dict[str, Any]]:
    with SessionLocal() as db:
        row = db.get(AgentSession, session_id)
        if row is None:
            raise LookupError("Agent session not found")
        db.expunge(row)
        return row, _load(row)


def mutate(session_id: str, change: Callable[[dict[str, Any]], Any], *, job_id: str | None = None) -> tuple[dict[str, Any], Any]:
    """Apply ``change(state)`` atomically. ``change`` may run again after a conflict, so it must only edit state."""
    for attempt in range(60):
        try:
            with SessionLocal() as db:
                row = db.get(AgentSession, session_id)
                if row is None:
                    raise _Superseded() if job_id else LookupError("Agent session not found")
                state = _load(row)
                if job_id and (state.get("job") or {}).get("id") != job_id:
                    raise _Superseded()
                result = change(state)
                state["messages"] = state["messages"][-MAX_MESSAGES:]
                now = datetime.utcnow()
                values: dict[str, Any] = {
                    "state_json": json.dumps(state, default=str), "version": row.version + 1, "updated_at": now,
                    "status": state["status"], "project_id": state.get("project_id")}
                if state.get("job"):
                    values["heartbeat_at"] = now
                done = db.execute(update(AgentSession).where(
                    AgentSession.id == session_id, AgentSession.version == row.version,
                ).values(**values).execution_options(synchronize_session=False))
                if done.rowcount:
                    db.commit()
                    return state, result
                db.rollback()
        except OperationalError:  # SQLite writer lock
            pass
        time.sleep(min(0.01 * (attempt + 1), 0.15))
    raise RuntimeError("The agent session is busy; try again in a moment")


def _message(state: dict[str, Any], role: str, text: str, **extra: Any) -> dict[str, Any]:
    message = {"id": _id("MSG"), "role": role, "text": text, "at": _now(), **{k: v for k, v in extra.items() if v}}
    state["messages"].append(message)
    return message


def _card(state: dict[str, Any], card_id: str | None) -> dict[str, Any] | None:
    if not card_id:
        return None
    return next((m["card"] for m in reversed(state["messages"]) if (m.get("card") or {}).get("id") == card_id), None)


def _close_card(state: dict[str, Any], outcome: str = "closed") -> None:
    card = _card(state, state.get("active_card"))
    if card and not card.get("answered"):
        card["answered"] = outcome
    state["active_card"] = None


def _status_for(card_type: str) -> str:
    return {"bundle_download": WAITING_LOCAL_AGENT, "error_advisor": DIAGNOSING_ERROR, "summary": COMPLETED}.get(
        card_type, WAITING_USER_INPUT)


def _post_card(state: dict[str, Any], text: str, card: dict[str, Any], thought: dict[str, Any] | None = None) -> None:
    _close_card(state)
    card = {"id": _id("CRD"), **card}
    _message(state, "agent", text, card=card, thought=thought)
    state["active_card"] = card["id"]


def _go(state: dict[str, Any], stage: int, page: str | None = None) -> None:
    page = page or STAGES[stage - 1]
    state["stage"] = stage
    if state.get("page") != page:
        state["page"] = page
        state["page_seq"] = int(state.get("page_seq") or 0) + 1
        state["pages"] = [*(state.get("pages") or []), {"seq": state["page_seq"], "page": page, "stage": stage}][-12:]


def _begin_job(state: dict[str, Any], step: Step) -> str:
    """Reserve the single worker slot. Arguments stay with the caller: they may contain credentials."""
    name = step[0]
    state["job"] = {"id": _id("JOB"), "name": name, "label": STEP_LABELS.get(name, "Working"), "started_at": _now()}
    state["status"] = RUNNING_STAGE
    state["stop_requested"] = False
    return state["job"]["id"]


# ------------------------------------------------------------------------------------------------
# Cards
# ------------------------------------------------------------------------------------------------

def _option(option_id: str, label: str, hint: str = "", *aliases: str, **extra: Any) -> dict[str, Any]:
    return {"id": option_id, "label": label, **({"hint": hint} if hint else {}), **({"aliases": list(aliases)} if aliases else {}), **extra}


def _choice(handler: str, options: list[dict[str, Any]], **payload: Any) -> dict[str, Any]:
    return {"type": "choice", "handler": handler, "payload": {"options": options, **payload}}


def _form(handler: str, fields: list[dict[str, Any]], submit: str = "Save & Verify", **payload: Any) -> dict[str, Any]:
    return {"type": "form", "handler": handler, "payload": {"fields": fields, "submit": submit, **payload}}


def _field(name: str, label: str, kind: str = "text", **extra: Any) -> dict[str, Any]:
    return {"name": name, "label": label, "type": kind, **extra}


ENGINES: dict[str, dict[str, Any]] = {
    "SQLSERVER": {"label": "SQL Server", "group": "Local / private", "aliases": ["sqlserver", "mssql", "ms sql"]},
    "POSTGRESQL": {"label": "PostgreSQL", "group": "Local / private", "aliases": ["postgres", "postgresql"]},
    "MYSQL": {"label": "MySQL", "group": "Local / private", "aliases": ["mysql", "mariadb"]},
    "ORACLE": {"label": "Oracle", "group": "Local / private", "aliases": ["oracle"]},
    "HIVE": {"label": "Apache Hive", "group": "Local / private", "aliases": ["hive"]},
    "SNOWFLAKE": {"label": "Snowflake", "group": "Cloud", "aliases": ["snowflake"]},
    "BIGQUERY": {"label": "GCP BigQuery", "group": "Cloud", "aliases": ["bigquery", "big query"]},
    "AWS_S3": {"label": "Amazon S3", "group": "Cloud", "aliases": ["s3", "aws"]},
    "REST_API": {"label": "REST API", "group": "Cloud", "aliases": ["rest", "api"]},
}
LOCAL_ENGINES = source_preflight.LOCAL_ENGINES
TARGET_FIELD = {"ORACLE": "schema_name", "BIGQUERY": "schema_name", "REST_API": "endpoints"}
TARGET_NOUN = {"ORACLE": "schema", "BIGQUERY": "dataset", "AWS_S3": "bucket", "REST_API": "endpoint"}


def _source_fields(engine: str) -> list[dict[str, Any]]:
    host = [_field("server_name", "Server", required=True, default="localhost", placeholder="localhost or db.example.com"),
            _field("port", "Port", "number", required=True, default=DEFAULT_PORTS[engine])]
    login = [_field("username", "Username", required=True), _field("password", "Password", "password", required=True)]
    return {
        "SQLSERVER": [*host,
                      _field("auth_mode", "Sign in with", "select", default="WINDOWS", options=[
                          {"value": "WINDOWS", "label": "Windows account"}, {"value": "SQL", "label": "SQL Server login"}]),
                      _field("username", "Username", required=True, show_if={"auth_mode": ["SQL"]}),
                      _field("password", "Password", "password", required=True, show_if={"auth_mode": ["SQL"]})],
        "POSTGRESQL": [*host, *login, _field("schema_name", "Schema", default="public", required=True)],
        "MYSQL": [*host, *login],
        "ORACLE": [*host, _field("service_name", "Service name", required=True, placeholder="FREEPDB1"), *login,
                   _field("auth_mode", "Connect as", "select", default="NORMAL", options=[
                       {"value": "NORMAL", "label": "Normal"}, {"value": "SYSDBA", "label": "SYSDBA"}])],
        "HIVE": [*host,
                 _field("auth_mode", "Authentication", "select", default="NONE", options=[
                     {"value": v, "label": v} for v in ("NONE", "NOSASL", "LDAP", "CUSTOM")]),
                 _field("username", "Username", default="hive"),
                 _field("password", "Password", "password", required=True, show_if={"auth_mode": ["LDAP", "CUSTOM"]})],
        "SNOWFLAKE": [_field("server_name", "Account", required=True, placeholder="myorg-myaccount.snowflakecomputing.com"), *login,
                      _field("warehouse", "Warehouse", placeholder="Optional, I can list them"),
                      _field("role", "Role", placeholder="Optional")],
        "BIGQUERY": [_field("password", "Service account or ADC key (.json)", "file", required=True, accept=".json,application/json"),
                     _field("database_name", "GCP project ID", placeholder="Read from the key when left empty"),
                     _field("location", "Location", placeholder="Optional, for example US")],
        "AWS_S3": [_field("server_name", "Region or S3 endpoint URL", required=True, default="us-east-1"),
                   _field("username", "Access key ID", placeholder="Leave empty for a public bucket"),
                   _field("password", "Secret access key", "password"),
                   _field("database_name", "Bucket", placeholder="Optional, I can list them"),
                   _field("schema_name", "Folder", placeholder="Optional")],
        "REST_API": [_field("server_name", "Base URL", required=True, placeholder="https://api.example.com/v1"),
                     _field("auth_mode", "Authentication", "select", default="NONE", options=[
                         {"value": "NONE", "label": "None"}, {"value": "BEARER", "label": "Bearer token"},
                         {"value": "API_KEY", "label": "API key"}, {"value": "BASIC", "label": "Username and password"}]),
                     _field("username", "Username", required=True, show_if={"auth_mode": ["BASIC"]}),
                     _field("api_key_header", "API key header", default="X-API-Key", show_if={"auth_mode": ["API_KEY"]}),
                     _field("password", "Token, key or password", "password", required=True,
                            show_if={"auth_mode": ["BEARER", "API_KEY", "BASIC"]}),
                     _field("endpoints", "Endpoints", placeholder="customers, orders (optional, I can look for them)"),
                     _field("data_path", "JSON path to the records", placeholder="Optional, for example data.items")],
    }[engine]


def _environment_fields() -> list[dict[str, Any]]:
    return [
        _field("workspace_host", "Workspace host", required=True, placeholder="dbc-xxxx.cloud.databricks.com"),
        _field("http_path", "SQL warehouse HTTP path", required=True, placeholder="/sql/1.0/warehouses/xxxxxxxx"),
        _field("token", "Personal access token", "password", required=True),
        _field("catalog_prefix", "Catalog prefix", required=True, default="migration",
               help="The DEV catalog is named <prefix>_dev. If that name is taken I add a number."),
    ]


def read_form(card: dict[str, Any], answer: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate submitted values against the card's own fields. Returns (public, secret) values."""
    values = answer.get("values")
    if not isinstance(values, dict):
        raise ValueError("Fill in the form first")
    fields = card["payload"]["fields"]
    given = {f["name"]: str(values.get(f["name"]) if values.get(f["name"]) is not None else "").strip() for f in fields}
    public: dict[str, Any] = {}
    secret: dict[str, Any] = {}
    for field in fields:
        name, value = field["name"], given[field["name"]]
        if any(given.get(other) not in allowed for other, allowed in (field.get("show_if") or {}).items()):
            continue
        is_secret = field["type"] in {"password", "file"}
        if len(value) > (64_000 if field["type"] == "file" else 2_000):
            raise ValueError(f"{field['label']} is too long")
        if field.get("required") and not value and not (is_secret and field.get("stored")):
            raise ValueError(f"{field['label']} is required")
        if field["type"] == "number" and value:
            if not value.isdigit() or not 1 <= int(value) <= 65535:
                raise ValueError(f"{field['label']} must be a number from 1 to 65535")
            value = int(value)
        if field["type"] == "select" and value not in {o["value"] for o in field["options"]}:
            raise ValueError(f"Choose a value for {field['label']}")
        (secret if is_secret else public)[name] = value
    return public, secret


def _filled(fields: list[dict[str, Any]], values: dict[str, Any], *, stored_secret: bool = False) -> list[dict[str, Any]]:
    """Put known, non-secret values back into a form."""
    out = []
    for field in fields:
        field = dict(field)
        if field["type"] in {"password", "file"}:
            if stored_secret:
                field.update({"stored": True, "placeholder": "Saved. Leave empty to keep it."})
        elif values.get(field["name"]) not in (None, ""):
            field["default"] = values[field["name"]]
        out.append(field)
    return out


# ------------------------------------------------------------------------------------------------
# Worker
# ------------------------------------------------------------------------------------------------

class Agent:
    """What a step uses to talk, show tool activity and ask. One instance per worker."""

    def __init__(self, session_id: str, job_id: str, principal: dict[str, Any]):
        self.session_id, self.job_id, self.principal = session_id, job_id, principal
        self.actor = str(principal.get("sub") or "admin")
        self.db = SessionLocal()
        self.thinking_since = time.monotonic()
        self.state = self._mutate(lambda state: None)

    def _mutate(self, change: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
        self.state, _ = mutate(self.session_id, change, job_id=self.job_id)
        return self.state

    def set(self, **values: Any) -> None:
        self._mutate(lambda state: state.update(values))

    @property
    def project_id(self) -> str:
        return self.state["project_id"]

    def _thought(self, why: list[str] | None) -> dict[str, Any] | None:
        if not why:
            return None
        seconds, self.thinking_since = round(time.monotonic() - self.thinking_since, 1), time.monotonic()
        return {"seconds": seconds, "summary": redact(why[0]), "details": [redact(w) for w in why]}

    def say(self, text: str, *, why: list[str] | None = None, card: dict[str, Any] | None = None) -> None:
        """``card`` here is display only (progress); cards that need an answer go through ``ask``."""
        thought = self._thought(why)
        if card:
            card = {"id": _id("CRD"), "answered": "shown", **card}
        self._mutate(lambda state: _message(state, "agent", redact(text), thought=thought, card=card))

    def ask(self, text: str, card: dict[str, Any], *, why: list[str] | None = None, **values: Any) -> None:
        """End the job by posting a card, unless a change confirmed meanwhile must run first."""
        thought = self._thought(why)

        def change(state: dict[str, Any]) -> Step | None:
            state.update(values)
            waiting = state.pop("after_stop", None)
            if waiting:
                state["stop_requested"] = False  # the stop has happened; the change itself must not pause again
                return "change", waiting
            _post_card(state, redact(text), card, thought)
            state.update({"job": None, "status": _status_for(card["type"]), "stop_requested": False})
            return None
        self.state, redirect = mutate(self.session_id, change, job_id=self.job_id)
        if redirect:
            raise _Redirect(redirect)

    def go(self, stage: int, page: str | None = None) -> None:
        self._mutate(lambda state: _go(state, stage, page))

    # -- tool pills -------------------------------------------------------------------------------
    def tool_start(self, label: str, icon: str) -> str:
        tool_id = _id("TOL")
        tool = {"id": tool_id, "label": redact(label), "icon": icon, "status": "running", "started_at": _now()}

        def change(state: dict[str, Any]) -> None:
            last = state["messages"][-1] if state["messages"] else None
            if last and last["role"] == "agent" and not last.get("card"):
                last.setdefault("tools", []).append(tool)
            else:
                _message(state, "agent", "", tools=[tool])
        self._mutate(change)
        return tool_id

    def tool_end(self, tool_id: str, seconds: float, ok: bool = True, note: str | None = None) -> None:
        def change(state: dict[str, Any]) -> None:
            for message in reversed(state["messages"]):
                for tool in message.get("tools") or []:
                    if tool["id"] == tool_id:
                        tool.update({"status": "done" if ok else "failed", "seconds": round(seconds, 1)})
                        if note:
                            tool["note"] = redact(note)[:300]
                        return
        self._mutate(change)

    @contextmanager
    def tool(self, label: str, icon: str):
        tool_id, started = self.tool_start(label, icon), time.monotonic()
        try:
            yield
        except _Superseded:
            raise
        except Exception:
            self.tool_end(tool_id, time.monotonic() - started, ok=False)
            raise
        self.tool_end(tool_id, time.monotonic() - started)

    # -- source draft -----------------------------------------------------------------------------
    def draft_row(self) -> MigrationSource | None:
        self.db.expire_all()
        row = self.db.get(MigrationSource, (self.state.get("draft") or {}).get("id") or "")
        return row if row is not None and row.project_id == self.project_id else None

    def draft(self) -> tuple[str, dict[str, Any], bool]:
        """(engine, non-secret config rebuilt from the encrypted DRAFT row, has a stored credential)."""
        row = self.draft_row()
        engine = (self.state.get("draft") or {}).get("engine") or (row.engine if row else "SQLSERVER")
        return engine, _config(row) if row else {"engine": engine}, bool(row and row.credential_ciphertext)

    def save_draft(self, config: dict[str, Any], secret: str | None = None) -> None:
        row = source_preflight.upsert_draft(self.db, self.project_id, {**config, "password": secret or ""}, self.draft_row())
        if (self.state.get("draft") or {}).get("id") != row.id:
            row_id = row.id
            self._mutate(lambda state: state.setdefault("draft", {}).update({"id": row_id}))


def _config(row: MigrationSource) -> dict[str, Any]:
    options = json.loads(source_preflight.strip_draft_options(row.options_json))
    return {"engine": row.engine, "profile_name": row.profile_name, "server_name": row.server_name, "port": row.port,
            "database_name": row.database_name, "schema_name": row.schema_name, "username": row.username, **options}


def _heartbeat(session_id: str, done: threading.Event) -> None:
    while not done.wait(HEARTBEAT_SECONDS):
        try:
            with SessionLocal() as db:
                db.execute(update(AgentSession).where(AgentSession.id == session_id).values(heartbeat_at=datetime.utcnow()))
                db.commit()
        except Exception:  # noqa: BLE001 - the next beat tries again
            pass


def run_job(session_id: str, job_id: str, step: Step, principal: dict[str, Any]) -> None:
    """Background entry point: run steps until one of them asks something. Never raises."""
    done = threading.Event()
    threading.Thread(target=_heartbeat, args=(session_id, done), daemon=True).start()
    agent: Agent | None = None
    current: Step | None = step
    try:
        agent = Agent(session_id, job_id, principal)
        while current:
            name, args = current
            agent._mutate(lambda state: (
                state["job"].update({"name": name, "label": STEP_LABELS.get(name, "Working")}),
                # What Retry repeats after a crash. Steps that receive credentials fall back to asking again.
                state.update({"last_step": [RETRY_AS[name], {}] if name in RETRY_AS else [name, args]})))
            try:
                current = STEPS[name](agent, **args)
            except _Redirect as redirect:
                current = redirect.step
        agent._mutate(lambda state: state.update({
            "job": None,
            "status": COMPLETED if state.get("status") == COMPLETED else WAITING_USER_INPUT,
        }))
    except _Superseded:
        pass
    except Exception as exc:  # noqa: BLE001 - shown to the user with a Retry button
        log.exception("Co-Pilot step %s failed", current[0] if current else "?")
        _report_crash(session_id, job_id, agent, exc)
    finally:
        done.set()
        if agent:
            agent.db.close()


def _report_crash(session_id: str, job_id: str, agent: Agent | None, exc: Exception) -> None:
    secrets: list[str] = []
    try:
        if agent:
            agent.db.rollback()
            secrets = agent_advisor.known_secrets(agent.db, agent.state.get("project_id"))
    except Exception:  # noqa: BLE001
        pass

    def change(state: dict[str, Any]) -> None:
        for message in state["messages"]:
            for tool in message.get("tools") or []:
                if tool["status"] == "running":
                    tool["status"] = "failed"
        _post_card(state, "Something went wrong on my side, so I stopped here. Nothing was lost.", _crash_card(
            "This step stopped unexpectedly", "The step ended with an error I didn't expect.",
            ["Retry the step.", "If it happens again, send the technical details to your administrator."],
            redact(f"{type(exc).__name__}: {exc}", secrets)[:1500]))
        state.update({"job": None, "status": FAILED, "stop_requested": False, "after_stop": None})
    try:
        mutate(session_id, change, job_id=job_id)
    except Exception:  # noqa: BLE001
        log.exception("Could not record the Co-Pilot failure")


def _crash_card(title: str, what: str, steps: list[str], technical: str | None = None, label: str = "Retry") -> dict[str, Any]:
    return {"type": "error_advisor", "handler": "crash", "payload": {
        "title": title, "what_happened": what, "steps": steps, "technical": technical,
        "actions": [{"id": "retry", "label": label, "primary": True}]}}


# ------------------------------------------------------------------------------------------------
# Stage 1 · Project
# ------------------------------------------------------------------------------------------------

def _project_card(projects: list[dict[str, Any]]) -> dict[str, Any]:
    options = [_option("create", "Create new project", "Start fresh", "new", "create a new project", "new project", input={
        "name": "name", "label": "Project name", "placeholder": "For example, Retail migration"})]
    if projects:
        options.append(_option("existing", "Use existing project", f"You have {len(projects)}", "existing", "use an existing project",
                               choices=[{"id": p["id"], "label": p["name"]} for p in projects[:200]]))
    return _choice("project", options)


def _greet(state: dict[str, Any], projects: list[dict[str, Any]]) -> None:
    _post_card(state, "Hi, I'm your Migration Co-Pilot. I'll take you from choosing a project to a verified DEV migration in "
               "Databricks, and I'll only stop when I need you.\n\nDo you want to create a new migration project or continue "
               "with an existing one?", _project_card(projects))


def step_environment(agent: Agent) -> Step | None:
    """Stage 2: reuse a working Databricks configuration, otherwise ask."""
    agent.go(2)
    config = env.get_configuration(agent.db, agent.project_id)
    if config and config.status == "READY" and env._token(config):
        try:
            with agent.tool("Checking the Databricks connection", "plug"):
                env.test_connection(agent.db, agent.project_id, agent.actor)
        except RuntimeError as exc:
            return agent.ask(f"This project has a Databricks workspace, but it isn't answering: {str(exc)[:300]}\n\n"
                             "How would you like to continue?", _environment_card(),
                             why=["The saved connection test failed", "The setup must work before I read any source data"])
        agent.say(f"Databricks is already set up for this project ({config.workspace_host}) and the connection works.",
                  why=["The saved Databricks configuration passed a live test", "No need to ask for credentials again"])
        return "catalog", {}
    return agent.ask("How would you like to connect to Databricks?", _environment_card(),
                     why=["This project has no working Databricks connection yet", "I need one before I can create the DEV catalog"])


def _environment_card() -> dict[str, Any]:
    return _choice("environment", [
        _option("trial", "Start with the trial account", "One click, nothing to enter", "trial", "start with trial"),
        _option("custom", "Enter my Databricks credentials", "Host, warehouse path and token", "my own", "enter credentials", "my credentials"),
        _option("new", "Create a new Databricks account", "I'll wait while you sign up", "sign up", "new account"),
    ])


def step_trial(agent: Agent) -> Step | None:
    agent.go(2)
    try:
        with agent.tool("Connecting to the trial workspace", "plug"):
            env.apply_managed_trial(agent.db, agent.project_id, agent.actor, catalog_prefix=agent.state.get("wanted_prefix"))
            env.test_connection(agent.db, agent.project_id, agent.actor)
    except (RuntimeError, ValueError) as exc:
        return agent.ask(f"The trial workspace didn't accept the connection: {str(exc)[:300]}\n\nYou can try again or use your "
                         "own workspace.", _environment_card())
    return "catalog", {"changed": True}


def step_custom_environment(agent: Agent, public: dict[str, Any], secret: dict[str, Any]) -> Step | None:
    agent.go(2)
    token = secret.get("token") or ""
    config = env.get_configuration(agent.db, agent.project_id)
    same = False
    try:
        with agent.tool("Verifying your Databricks workspace", "plug"):
            same = bool(config and config.workspace_host == env._host(public["workspace_host"])
                        and config.http_path == public["http_path"] and config.catalog_prefix == public["catalog_prefix"].lower())
            if not same:
                if config and config.workspace_host != env._host(public["workspace_host"]) and not token:
                    raise ValueError("Enter the access token for this workspace")
                env.save_configuration(
                    agent.db, agent.project_id, workspace_host=public["workspace_host"], http_path=public["http_path"],
                    token_env_key=config.token_env_key if config else "DATABRICKS_TOKEN",
                    catalog_prefix=public["catalog_prefix"], actor=agent.actor)
            if token:
                env.register_token(agent.db, agent.project_id, token, agent.actor)
            env.test_connection(agent.db, agent.project_id, agent.actor)
    except (RuntimeError, ValueError) as exc:
        return agent.ask("That didn't work. Check the values and try again.", _form(
            "environment_form", _filled(_environment_fields(), public), error=redact(exc, [token])[:500], cancel="Other options"))
    agent.say("Your Databricks workspace is connected.", why=["The host, warehouse and token passed a live test",
                                                              "The token is stored encrypted and never appears in this chat"])
    return "catalog", {"changed": not same}


def step_ask_environment_form(agent: Agent, intro: str | None = None) -> None:
    agent.go(2)
    config = env.get_configuration(agent.db, agent.project_id)
    trial = bool(config and config.workspace_host == env.MANAGED_TRIAL_HOST)
    known = {} if not config or trial else {k: getattr(config, k) for k in ("workspace_host", "http_path", "catalog_prefix")}
    agent.ask(intro or "Enter your Databricks details. The token goes straight to encrypted storage, not into this chat.",
              _form("environment_form", _filled(_environment_fields(), known), cancel="Other options", links=[
                  {"label": "Where do I find these?", "url": "https://docs.databricks.com/aws/en/integrations/compute-details"}]))


def step_signup(agent: Agent) -> None:
    agent.go(2)
    agent.ask("Sign up in the new tab, create a SQL warehouse and a personal access token, then paste the details here. "
              "Take your time, I'll wait.", _form("environment_form", _environment_fields(), cancel="Other options", links=[
                  {"label": "Create a Databricks account", "url": "https://www.databricks.com/try-databricks"},
                  {"label": "Create an access token", "url": "https://docs.databricks.com/aws/en/dev-tools/auth/pat"}]))


def step_catalog(agent: Agent, changed: bool = False) -> Step | None:
    """Create (or reuse) the DEV catalog. DEV plan approval is automatic; no other environment is touched."""
    plan = env.get_dev_plan(agent.db, agent.project_id)
    if plan is None or plan.status != "PROVISIONED":
        if not env.feature_enabled():
            title, what, steps, _ = agent_advisor._GUIDE["PROVISIONING_DISABLED"]
            return agent.ask("Databricks is connected, but I can't create the DEV catalog yet.",
                             _crash_card(title, what, steps, label="I Fixed It — Resume"))
        try:
            with agent.tool("Finding a free DEV catalog name", "search"):
                plan = env.create_dev_plan(agent.db, agent.project_id, agent.actor)
                env.preflight_dev_plan(agent.db, agent.project_id, agent.actor)
                env.approve_dev_plan(agent.db, agent.project_id, f"copilot:{agent.actor}")
                catalog = plan.catalog_name
            with agent.tool(f"Provisioning catalog {catalog}", "zap"):
                env.provision_dev(agent.db, agent.project_id, agent.actor)
        except (RuntimeError, ValueError) as exc:
            info = deployment.classify_runtime_error(exc)
            title, what, steps, _ = agent_advisor._GUIDE.get(info["code"], (
                "I couldn't create the DEV catalog", "Databricks refused to create the catalog or its schemas.",
                ["Check that this account may create catalogs.", "Then retry."], []))
            return agent.ask("I couldn't prepare the DEV catalog.", _crash_card(title, what, steps, redact(
                exc, agent_advisor.known_secrets(agent.db, agent.project_id))[:1500]))
        changed = True
    plan = env.get_dev_plan(agent.db, agent.project_id)
    agent.set(catalog=plan.catalog_name)
    agent.say(f"Your DEV catalog is **{plan.catalog_name}**, with bronze, silver and gold schemas.",
              why=[f"Verified Databricks and catalog {plan.catalog_name}", "The catalog name is unique, so nobody else's data is touched"])
    if agent.state.get("source_id"):
        # Credentials or catalog changed in the middle of a migration: carry on from the right place.
        if changed:
            autopilot.reset_dev_design(agent.db, agent.project_id)
        return "pipeline", {"from_stage": "DISCOVER"} if changed else {}
    return "source", {}


# ------------------------------------------------------------------------------------------------
# Stage 3 · Source
# ------------------------------------------------------------------------------------------------

def _engine_card() -> dict[str, Any]:
    return _choice("engine", [_option(k, v["label"], "", *v["aliases"], group=v["group"]) for k, v in ENGINES.items()])


def step_source(agent: Agent, always_ask: bool = False) -> None:
    agent.go(3)
    sources = agent.db.scalars(select(MigrationSource).where(
        MigrationSource.project_id == agent.project_id, MigrationSource.status != source_preflight.DRAFT_STATUS)).all()
    if sources:
        options = [_option(s.id, s.profile_name, f"{ENGINES[normalize_engine(s.engine)]['label']} · {s.database_name}",
                           s.profile_name, s.database_name) for s in sources[:20]]
        agent.ask("This project already has a source. Use it, or add another one?", _choice(
            "saved_source", [*options, _option("add", "Add another source", "", "new source", "another source")]),
            why=[f"Found {len(sources)} saved source(s) in this project"])
        return
    agent.ask("Which data source would you like to migrate?", _engine_card(),
              why=["Databricks is ready", "Next I need to know where the data lives"])


def step_engines(agent: Agent) -> None:
    agent.go(3)
    agent.ask("Which data source would you like to migrate?", _engine_card())


def step_engine(agent: Agent, engine: str) -> Step | None:
    agent.go(3)
    old = agent.draft_row()
    if old is not None and old.status == source_preflight.DRAFT_STATUS:
        source_preflight.delete_draft(agent.db, old)  # never carry a credential over to another engine
    agent.set(draft={"engine": engine, "picked": []}, route=None, source_id=None)
    if engine in LOCAL_ENGINES:
        return "local_agent", {}
    if engine in {"BIGQUERY", "AWS_S3"}:
        return "cloud_consent", {}
    return "source_form", {}


def step_local_agent(agent: Agent) -> Step | None:
    """Reuse the paired agent when it is online; otherwise hand out the single ZIP and wait for its heartbeat."""
    label = ENGINES[agent.state["draft"]["engine"]]["label"]
    if universal_agent_info(agent.project_id, agent.db)["status"] == "ONLINE":
        agent.set(route="agent")
        agent.say("Your migration agent is already online, so there's nothing to download.",
                  why=["The local agent answered less than a minute ago"])
        return "probe", {}
    return agent.ask(
        "I'm downloading **migration-agent-bundle.zip**. Extract it and open **Start_Migration_Agent.bat**. I'll notice when it "
        f"comes online and look for your {label} databases.",
        {"type": "bundle_download", "handler": "bundle", "payload": {
            "url": f"/projects/{agent.project_id}/agent/download-bundle", "filename": "migration-agent-bundle.zip", "auto": True,
            "steps": ["Extract the ZIP", "Open Start_Migration_Agent.bat", "Leave the window open"],
            # When the Studio itself runs on the user's computer it can reach the database without an agent.
            "direct": not agent.state.get("client_hosted", True)}},
        why=[f"{label} usually runs inside your network, where a cloud service can't reach it",
             "The agent only makes outgoing connections, so no firewall change is needed"])


def step_cloud_consent(agent: Agent) -> Step | None:
    """Local cloud credentials (gcloud ADC, AWS profile) are used only after an explicit Allow."""
    engine = agent.state["draft"]["engine"]
    hosted = agent.state.get("client_hosted", True)
    found = None if hosted else source_preflight.detect_local_config(engine)
    if found and found.get("credential_available"):
        where = f"I found a {found['kind']} on this computer ({found['source_file']})."
    elif hosted and engine == "BIGQUERY" and universal_agent_info(agent.project_id, agent.db)["status"] == "ONLINE":
        where = "Your migration agent is online and can look for a Google Cloud sign-in on that computer."
    else:
        return "source_form", {}
    return agent.ask(f"{where} May I use it to connect to {ENGINES[engine]['label']}?", _choice("consent", [
        _option("allow", "Allow", "Used only for this source", "yes", "allow it"),
        _option("deny", "No, I'll enter a key", "", "no", "deny"),
    ]), why=["Credentials on your computer are yours, so I ask before using them"])


def step_source_form(agent: Agent, error: str | None = None, intro: str | None = None, hint: str | None = None) -> None:
    agent.go(3)
    engine, config, stored = agent.draft()
    label = ENGINES[engine]["label"]
    text = intro or (f"I need a few details to sign in to {label}. The password goes straight to encrypted storage, not into this chat."
                     if not error else "That didn't work yet. Check the details and try again.")
    if engine == "SQLSERVER" and config.get("username"):
        config["auth_mode"] = "SQL"
    agent.ask(text, _form("source_form", _filled(_source_fields(engine), config, stored_secret=stored),
                          title=label, error=error, hint=hint, cancel="Choose another source"))


def step_source_values(agent: Agent, public: dict[str, Any], secret: dict[str, Any]) -> Step | None:
    engine, config, stored = agent.draft()
    credential = secret.get("password") or None
    config = {**config, **public, "engine": engine, "profile_name": ENGINES[engine]["label"]}
    if engine == "SQLSERVER" and public.get("auth_mode") == "WINDOWS":
        config["username"] = None
    if engine == "ORACLE":
        config["database_name"] = public["service_name"]
    if engine == "REST_API":
        config["database_name"] = config.get("database_name") or re.sub(r"\W+", "_", re.sub(
            r"^https?://", "", public["server_name"]).split("/")[0].split(":")[0])
    if engine == "BIGQUERY" and credential:
        try:
            key = json.loads(credential)
            assert isinstance(key, dict) and key.get("type")
        except (ValueError, AssertionError):
            return "source_form", {"error": "That file isn't a Google Cloud key. Upload a service account key or "
                                   "application_default_credentials.json."}
        config["database_name"] = public.get("database_name") or key.get("project_id") or key.get("quota_project_id") or ""
        if not config["database_name"]:
            return "source_form", {"error": "This key doesn't name a project. Enter the GCP project ID."}
    if stored and not credential and config.get("server_name") != (agent.draft_row().server_name if agent.draft_row() else None) \
            and engine not in {"BIGQUERY"}:
        return "source_form", {"error": "The server changed, so enter the password for it again."}
    agent.save_draft(config, credential)
    picked = [f for f in ("database_name", "schema_name", "warehouse", "endpoints")
              if public.get(f) and not (f == "database_name" and engine == "BIGQUERY")]
    agent._mutate(lambda state: state["draft"].update({"picked": picked}))
    return "probe", {}


def _preflight(agent: Agent, phase: str, use_local: bool = False) -> dict[str, Any]:
    """Run the existing Prerequisites & Readiness checks, directly or through the local agent."""
    from app.api import connectors

    engine, config, _ = agent.draft()
    if not agent.draft_row():
        defaults = {f["name"]: f["default"] for f in _source_fields(engine) if f.get("default") not in (None, "")}
        agent.save_draft({**defaults, **config, "engine": engine, "profile_name": ENGINES[engine]["label"],
                          "username": defaults.get("username") if engine == "HIVE" else None})
        engine, config, _ = agent.draft()
    route = (agent.state.get("route") or "direct") if engine in LOCAL_ENGINES else (None if use_local else "direct")
    request = connectors.PreflightIn(phase=phase, draft_source_id=agent.state["draft"]["id"], draft_config=config,
                                     client_hosted=bool(agent.state.get("client_hosted", True)), use_local_config=use_local, route=route)
    result = connectors.source_preflight(agent.project_id, request, agent.db, agent.principal)
    if result.get("mode") != "AGENT_DISPATCHED":
        return result
    deadline = time.monotonic() + float(result["timeout_seconds"]) + 5
    while time.monotonic() < deadline:
        _sleep(POLL_SECONDS)
        agent._mutate(lambda state: None)  # exits here when the user pressed Stop
        agent.db.expire_all()
        status = connectors.source_preflight_status(agent.project_id, result["source_id"], result["task_id"], agent.db, agent.principal)
        if status.get("status") in {"COMPLETED", "FAILED"}:
            return status
    return {"mode": "AGENT_TIMEOUT", **source_preflight.blocked_result(
        engine, phase, "The migration agent didn't answer in time.", source_preflight.AGENT_TIMEOUT_HINT)}


def _check(result: dict[str, Any], check_id: str) -> dict[str, Any]:
    return next((c for c in result.get("checks") or [] if c["id"] == check_id), {"status": "PENDING", "detail": "", "fix_hint": None})


def _hint(check: dict[str, Any]) -> str | None:
    """The shared hints mention buttons of the classic form; this conversation has different ones."""
    hint = re.sub(r"(?i),?\s*(?:then|and)?\s*click (?:Re-Check|Run Agent Check)", "", check.get("fix_hint") or "").strip()
    return hint or None


def step_probe(agent: Agent, use_local: bool = False) -> Step | None:
    """Find databases / schemas / buckets, or work out exactly what is missing."""
    agent.go(3)
    engine, _, stored = agent.draft()
    label, info = ENGINES[engine]["label"], agent.state["draft"]
    with agent.tool(f"Probing {'local ' if engine in LOCAL_ENGINES else ''}{label}", "search"):
        result = _preflight(agent, "env", use_local)
    if result.get("mode") == "AGENT_REQUIRED":
        return "local_agent", {}

    detected = result.get("detected_defaults") or {}
    _, config, stored = agent.draft()
    learned = dict(detected.get("auto_filled") or {})
    instance = re.search(r"Connected to (\S.*?) \(auto-detected instance\)", _check(result, "network")["detail"])
    if instance:
        learned["server_name"] = instance.group(1)
    fields = {f["name"] for f in _source_fields(engine)} | {"database_name", "sid"}
    changes = {k: v for k, v in learned.items() if k in fields and v not in (None, "") and config.get(k) != v}
    if changes:
        config.update(changes)
        agent.save_draft(config)

    targets = detected.get("available_targets") or []
    if targets or (stored and config.get(_main_field(engine))):
        return "pick", {"detected": {k: detected[k] for k in ("available_targets", "available_schemas", "available_warehouses")
                                     if detected.get(k)}}
    local = result.get("local_config") or {}
    if engine in LOCAL_ENGINES and local.get("fields") and not stored and "local_ok" not in info:
        return agent.ask(f"I found {local['kind']} settings ({local['source_file']}). May I use them to fill in the connection? "
                         "Passwords are not read.", _choice("consent", [
                             _option("allow", "Allow", "", "yes", "allow it"), _option("deny", "No, I'll type it", "", "no", "deny")]))
    network = _check(result, "network")
    if network["status"] == "FAIL":
        return "source_form", {"error": network["detail"][:500], "hint": _hint(network),
                               "intro": f"I couldn't reach {label}. Check that it's running, or correct the address."}
    if detected.get("discovery_error"):
        return "source_form", {"error": detected["discovery_error"], "intro": f"{label} is running, but the sign-in didn't work."
                               if stored or engine == "SQLSERVER" else None}
    return "source_form", {"intro": f"I can reach {label}. It needs a sign-in before I can list its databases. "
                           "The password goes straight to encrypted storage, not into this chat."}


def _main_field(engine: str) -> str:
    return TARGET_FIELD.get(engine, "database_name")


def step_pick(agent: Agent, detected: dict[str, Any], error: str | None = None) -> Step | None:
    """Ask for the next missing choice (database, schema, warehouse ...), or verify when nothing is missing."""
    engine, config, _ = agent.draft()
    picked = agent.state["draft"].get("picked") or []
    plan = [(_main_field(engine), TARGET_NOUN.get(engine, "database"), "available_targets")]
    if engine == "SNOWFLAKE":
        plan += [("schema_name", "schema", "available_schemas"), ("warehouse", "warehouse", "available_warehouses")]
    for field, noun, key in plan:
        choices = detected.get(key) or []
        if field in picked or not choices:
            continue
        if field == "warehouse" and len(choices) == 1:
            config["warehouse"] = choices[0]["name"]
            agent.save_draft(config)
            continue
        return agent.ask(
            f"I found {len(choices)} {noun}{'s' if len(choices) != 1 else ''}. "
            + ("Which endpoints should I migrate? You can pick several." if engine == "REST_API" else "Which one should I migrate?"
               if field != "warehouse" else "Which one should I use for reading?"),
            {"type": "db_picker", "handler": "pick", "payload": {
                "field": field, "noun": noun, "multiple": engine == "REST_API", "error": error, "edit": True,
                "targets": [{"id": c["name"], "label": c["name"], "count": c.get("table_count"),
                             **({"project_id": c["project_id"]} if c.get("project_id") else {})} for c in choices[:200]]}},
            detected=detected, why=[f"The connection works and I can see {len(choices)} {noun}(s)"])
    if not config.get(_main_field(engine)):
        return "source_form", {"error": f"I couldn't list any {TARGET_NOUN.get(engine, 'database')}s with this sign-in.",
                               "hint": source_preflight.PREFLIGHT_TITLES.get("permissions")}
    return "verify", {}


def step_picked(agent: Agent, field: str, value: str, project_id: str | None = None) -> Step:
    engine, config, _ = agent.draft()
    config[field] = value
    if project_id and not config.get("database_name"):
        config["database_name"] = project_id
    agent.save_draft(config)
    agent._mutate(lambda state: state["draft"].update({"picked": [*(state["draft"].get("picked") or []), field]}))
    if engine == "SNOWFLAKE" and field == "database_name":
        return "probe", {}  # schemas depend on the database
    return "pick", {"detected": agent.state.get("detected") or {}}


def step_verify(agent: Agent) -> Step | None:
    """Phase A+B: all four readiness checks must pass before the source is saved."""
    agent.go(3)
    engine, config, _ = agent.draft()
    target = config.get(_main_field(engine))
    with agent.tool(f"Running 4 readiness checks on {target}", "shield"):
        result = _preflight(agent, "full")
    if result.get("mode") == "AGENT_REQUIRED":
        return "local_agent", {}
    checks = [{"title": c["title"], "status": c["status"], "detail": c["detail"]} for c in result.get("checks") or []]
    passed = sum(c["status"] == "PASS" for c in checks)
    agent.say(f"{passed}/4 checks passed for **{target}**.", card={"type": "progress", "payload": {"title": "Source readiness", "checks": checks}})
    if result.get("overall_status") == "PASS" and passed == 4:
        return "save_source", {}
    failed = next((c for c in result.get("checks") or [] if c["status"] == "FAIL"), None) or {
        "id": "network", "detail": "The checks didn't finish.", "fix_hint": None}
    options = (agent.state.get("detected") or {}).get("available_targets") or []
    if failed["id"] in {"data", "sample"} and len(options) > 1:
        field = _main_field(engine)
        agent._mutate(lambda state: state["draft"].update({"picked": [p for p in state["draft"]["picked"] if p != field]}))
        return "pick", {"detected": agent.state["detected"], "error": failed["detail"][:500]}
    return "source_form", {"error": failed["detail"][:500], "hint": _hint(failed)}


def step_save_source(agent: Agent) -> Step | None:
    from fastapi import HTTPException
    from app.api import routes

    engine, config, _ = agent.draft()
    target = config.get(_main_field(engine))
    allowed = set(routes.SourceIn.model_fields)
    values = {k: v for k, v in config.items() if k in allowed and v not in (None, "")}
    values["profile_name"] = f"{ENGINES[engine]['label']} · {target}"[:200]
    try:
        saved = routes.source_create(agent.project_id, routes.SourceIn(**values, draft_source_id=agent.state["draft"]["id"]),
                                     agent.db, agent.principal)
    except HTTPException as exc:
        return "source_form", {"error": str(exc.detail)}
    agent.set(source_id=saved["id"], draft=None, detected=None, run_id=None, discovered=[])
    agent.say(f"The source is saved. I'll migrate **{target}** from here and stop only if I need you.",
              why=["All four readiness checks passed", "Discovery, design and DEV deployment can run without more input"])
    return "begin", {}


# ------------------------------------------------------------------------------------------------
# Stages 4-9 · Pipeline
# ------------------------------------------------------------------------------------------------

def _other_objects(agent: Agent) -> list[str]:
    return list(agent.db.scalars(select(MigrationObject.id).where(
        MigrationObject.project_id == agent.project_id, MigrationObject.source_id != agent.state["source_id"])).all())


def step_begin(agent: Agent) -> Step | None:
    others = _other_objects(agent)
    if others:
        return agent.ask(
            f"This project already holds {len(others)} object(s) from another source. One DEV plan covers the whole project, so "
            "mixing them can fail. What should I do?", _choice("conflict", [
                _option("replace", "Keep only the new source", "Removes the earlier objects from the Studio's inventory. Your databases aren't touched.",
                        "keep only the new source"),
                _option("new_project", "Use a separate project", "Leaves this project as it is", "separate project"),
                _option("mix", "Keep both", "I'll plan them together", "keep both")]),
            why=["Objects from a different source are already in this project's inventory"])
    return "pipeline", {}


def step_clear_others(agent: Agent) -> Step:
    others = _other_objects(agent)
    with agent.tool(f"Removing {len(others)} earlier object(s) from the inventory", "filter"):
        autopilot.reset_dev_design(agent.db, agent.project_id)
        autopilot.remove_objects(agent.db, agent.project_id, others)
    return "pipeline", {}


# autopilot stage -> (pill label, icon, [(stage number, page) shown when it starts])
_PIPELINE = {
    "DISCOVER": ("Discovering tables, columns and keys", "search", 4),
    "PLAN_MEDALLION": ("Generating Bronze / Silver / Gold SQL", "brain", 7),
    "APPROVE_DEV": ("Validating and approving DEV artifacts", "shield", 7),
    "PROVISION_DEV": ("Checking the DEV catalog", "zap", 8),
    "DEPLOY_DEV": ("Loading Bronze and building Silver / Gold", "rocket", 8),
    "VALIDATE_PARITY": ("Comparing row counts with the source", "scale", 8),
}


def _stage_done(agent: Agent, key: str, summary: dict[str, Any]) -> None:
    """Say what a finished stage produced, using its real numbers, and move the page along."""
    if key == "DISCOVER":
        left_out = summary.get("left_out") or 0
        agent.say(f"Found **{summary.get('tables')} tables** ({summary.get('objects')} objects in total)"
                  + (f" and left out {left_out} because of your selection" if left_out else "") + ".",
                  why=[f"Every object now has a Bronze, Silver or Gold recommendation and a target in {summary.get('catalog')}"])
        agent.go(5)
        agent.go(6)
    elif key == "PLAN_MEDALLION":
        if summary.get("prompt_native"):
            agent.say(f"Parsed the Migration Studio prompt and built a {summary.get('nodes')} step plan with {summary.get('artifacts_generated')} generated SQL objects.")
        else:
            agent.say(f"The plan has {summary.get('nodes')} steps and {summary.get('artifacts_generated')} generated SQL objects.")
    elif key == "APPROVE_DEV":
        pruned = summary.get("pruned") or []
        agent.say(f"{summary.get('auto_approved') or 0} DEV objects are validated and approved."
                  + (f" I left out {len(pruned)} that can't be traced to source columns: {', '.join(pruned[:5])}"
                     f"{' and more' if len(pruned) > 5 else ''}." if pruned else ""),
                  why=["DEV objects are approved automatically once validation passes", "TEST, UAT and PROD always need a person"])
    elif key == "DEPLOY_DEV":
        agent.say(f"Loaded {summary.get('bronze_rows', 0):,} rows into {summary.get('bronze_tables')} Bronze tables and deployed "
                  f"{summary.get('deployed_artifacts')} objects.")


def step_pipeline(agent: Agent, from_stage: str | None = None, options: dict[str, Any] | None = None) -> Step | None:
    """Run or resume the DEV pipeline and narrate it."""
    pid, run_id = agent.project_id, agent.state.get("run_id")
    ask_prompt = not bool(agent.state.get("studio_prompt") or agent.state.get("studio_prompt_mode") == "default")
    wanted = {"object_filter": agent.state.get("object_filter"), "skip_targets": agent.state.get("skip_targets") or [],
              "prompt_native": True,
              "ask_studio_prompt": ask_prompt,
              **({"studio_prompt": agent.state["studio_prompt"]} if agent.state.get("studio_prompt") else {}),
              **({"use_default_studio_prompt": True} if agent.state.get("studio_prompt_mode") == "default" else {}),
              **(options or {})}
    if from_stage == "DISCOVER":
        wanted.setdefault("replace_existing_data", False)  # an earlier approval doesn't cover a new plan
    run = None
    if run_id:
        try:
            run = autopilot.get_autopilot_run(agent.db, pid, run_id)
        except LookupError:
            run = None
    try:
        if run and run["status"] != autopilot.STATUS_COMPLETED and run["source_id"] == agent.state["source_id"]:
            # This worker owns the session's only job slot, so an ACTIVE run of ours can only be an orphan.
            run = autopilot.resume_autopilot_run(agent.db, pid, run_id, agent.actor, from_stage=from_stage,
                                                 option_updates=wanted, interrupted=True)
        else:
            run = autopilot.start_autopilot_run(agent.db, pid, agent.state["source_id"], agent.actor,
                                                {"auto_approve_dev": True, "use_ai": True, **wanted})
    except RuntimeError as exc:
        return agent.ask("Another migration is already running in this project.", _crash_card(
            "The project is busy", "Only one migration can run in a project at a time.",
            ["Wait for the other run to finish.", "Then retry."], str(exc)))
    agent.set(run_id=run["run_id"])

    open_tools: dict[str, tuple[str, float]] = {}

    def observe(event: dict[str, Any], state: dict[str, Any]) -> None:
        key, kind = event.get("stage"), event["type"]
        if kind == "STAGE_STARTED":
            label, icon, stage = _PIPELINE[key]
            agent.go(stage)
            open_tools[key] = (agent.tool_start(label, icon), time.monotonic())
        elif kind == "STAGE_COMPLETED":
            if key in open_tools:
                tool_id, started = open_tools.pop(key)
                agent.tool_end(tool_id, time.monotonic() - started)
            _stage_done(agent, key, state["stages"][key].get("summary") or {})
        elif kind in {"HEALING", "SELF_HEALED", "TRANSIENT_RETRY", "HEAL_REJECTED", "HEAL_FAILED"}:
            tool_id = agent.tool_start(str(event["message"])[:200], "wrench")
            agent.tool_end(tool_id, 0, ok=kind in {"HEALING", "SELF_HEALED", "TRANSIENT_RETRY"})

    def should_stop() -> bool:
        try:
            state = read(agent.session_id)[1]
        except LookupError:
            return True
        return bool(state.get("stop_requested") or state.get("after_stop") or (state.get("job") or {}).get("id") != agent.job_id)

    view = autopilot.execute_autopilot_run(agent.db, pid, run["run_id"], observer=observe, should_stop=should_stop)
    if view.get("discovered"):
        agent.set(discovered=[{"schema": d["schema"], "name": d["name"]} for d in view["discovered"]])
    elif not agent.state.get("discovered"):
        agent.set(discovered=[{"schema": o.schema_name, "name": o.object_name} for o in agent.db.scalars(select(MigrationObject).where(
            MigrationObject.project_id == pid, MigrationObject.source_id == agent.state["source_id"])).all()][:2000])
    for tool_id, started in open_tools.values():
        agent.tool_end(tool_id, time.monotonic() - started, ok=(view.get("needs_human") or {}).get("code") == autopilot.PAUSED_CODE)
    if view["status"] == autopilot.STATUS_COMPLETED:
        return "summary", {}
    if (view.get("needs_human") or {}).get("code") == autopilot.PAUSED_CODE:
        return agent.ask("I've paused. Nothing is half done: the last step finished before I stopped.", _choice("paused", [
            _option("resume", "Resume", "Continue where I stopped", "continue", "resume"),
            _option("change_tables", "Change which tables to include", ""),
            _option("change_source", "Go back to the source", "")]))
    if (view.get("needs_human") or {}).get("code") == "STUDIO_PROMPT_REQUIRED":
        agent.go(7)
        count = len(agent.state.get("discovered") or [])
        return agent.ask(
            f"Discovery found {count} table(s). How would you like to build the Migration Studio plan?",
            _choice("studio_prompt_mode", [
                _option("use_default", "Use recommended 3-layer Medallion prompt",
                        "Builds Bronze raw tables, Silver clean views, and Gold dimensions/facts",
                        "use default", "default", "recommended"),
                _option("custom_prompt", "Enter my own custom prompt",
                        "Type or paste your client requirement prompt below",
                        "custom", "own prompt", "my own"),
            ]),
            why=["Migration Studio can run with the default 3-layer prompt or your own custom prompt"],
        )
    return "diagnose", {}


def step_diagnose(agent: Agent) -> None:
    agent.set(status=DIAGNOSING_ERROR)
    run = autopilot.get_autopilot_run(agent.db, agent.project_id, agent.state["run_id"])
    with agent.tool("Working out what went wrong", "brain"):
        diagnosis = agent_advisor.diagnose_deployment_error(agent.db, agent.project_id, run, agent.state.get("fix_attempts"))
    agent.ask("I hit a problem and stopped before it could cause another. Here's what I found.",
              {"type": "error_advisor", "handler": "error", "payload": diagnosis}, diagnosis=diagnosis,
              why=[f"{diagnosis['title']} during {diagnosis['stage'] or 'the run'}", "Finished steps are kept, so a retry starts from here"])


def step_fix(agent: Agent, action: str) -> Step | None:
    """Carry out the button the user pressed on an Error Diagnosis card."""
    diagnosis = agent.state.get("diagnosis") or {}
    run = autopilot.get_autopilot_run(agent.db, agent.project_id, agent.state["run_id"])
    key = f"{diagnosis.get('code')}:{diagnosis.get('failed_target') or run['current_stage']}"
    if action in {"ai_heal", "regenerate", "retry", "replace_data"}:
        attempts = {**(agent.state.get("fix_attempts") or {})}
        attempts[key] = int(attempts.get(key, 0)) + 1
        agent.set(fix_attempts=attempts)
    if action == "edit_databricks":
        return "ask_environment_form", {"intro": "Enter the new Databricks details. I'll test them and continue from the step that stopped."}
    if action == "edit_source":
        return "edit_source", {}
    if action == "ai_heal":
        agent.say("I'll rewrite the failing statement, check it and run it again.")
        return "pipeline", {"options": {"use_ai": True, "max_heal_attempts": 5}}
    if action == "regenerate":
        agent.say("I'll build the DEV plan again from the discovered tables.")
        autopilot.reset_dev_design(agent.db, agent.project_id)
        return "pipeline", {"from_stage": "DISCOVER"}
    if action == "replace_data":
        agent.say("You approved it, so I'll clear those DEV tables and load them again. Nothing outside DEV is touched.")
        return "pipeline", {"from_stage": "DEPLOY_DEV", "options": {"replace_existing_data": True}}
    if action == "skip_object" and diagnosis.get("failed_target"):
        agent.set(skip_targets=list(dict.fromkeys([*(agent.state.get("skip_targets") or []), diagnosis["failed_target"]])))
        agent.say(f"I'll leave out {diagnosis['failed_target']} and anything built on top of it.")
        return "pipeline", {"from_stage": "APPROVE_DEV"}
    if action == "skip_tables" and diagnosis.get("failed_tables"):
        current = agent.state.get("object_filter") or {}
        return "change", {"tool": "filter_objects", "args": {
            "include": current.get("include") or [], "exclude": [*(current.get("exclude") or []), *diagnosis["failed_tables"]]}}
    return "pipeline", {}


def step_edit_source(agent: Agent) -> Step:
    """Reopen the saved source as a draft. The stored credential stays encrypted and is kept when left blank."""
    source = agent.db.get(MigrationSource, agent.state.get("source_id") or "")
    if source is None:
        return "source", {}
    draft = source_preflight.upsert_draft(agent.db, agent.project_id, _config(source), None, source)
    agent.set(draft={"engine": normalize_engine(source.engine), "id": draft.id, "picked": []},
              route=_route_for(agent, source))
    return "source_form", {"intro": "Check the source details. I'll test them again before continuing."}


def _route_for(agent: Agent, source: MigrationSource) -> str | None:
    if normalize_engine(source.engine) not in LOCAL_ENGINES:
        return None
    online = universal_agent_info(agent.project_id, agent.db)["status"] == "ONLINE"
    return "agent" if online or agent.state.get("client_hosted", True) else "direct"


def step_summary(agent: Agent) -> None:
    run = autopilot.get_autopilot_run(agent.db, agent.project_id, agent.state["run_id"])
    stages = {s["key"]: s.get("summary") or {} for s in run["stages"]}
    parity = run.get("parity") or {}
    payload = {
        "catalog": stages["PROVISION_DEV"].get("catalog") or agent.state.get("catalog"),
        "tables": stages["DEPLOY_DEV"].get("bronze_tables"), "rows": stages["DEPLOY_DEV"].get("bronze_rows"),
        "objects": stages["DEPLOY_DEV"].get("deployed_artifacts"),
        "parity": {"passed": parity.get("passed"), "checked": parity.get("checked")},
        "left_out": (stages["APPROVE_DEV"].get("pruned") or [])[:50], "not_selected": stages["DISCOVER"].get("left_out") or 0,
        "actions": [{"id": "review_test", "label": "Review for TEST / UAT", "primary": True}, {"id": "stay", "label": "Not now"}],
    }
    agent._mutate(lambda state: _go(state, 9, "Deployments"))
    agent.ask("DEV migration is complete and verified. Would you like to review it for TEST/UAT promotion?",
              {"type": "summary", "handler": "summary", "payload": payload}, diagnosis=None, fix_attempts={},
              why=[f"{parity.get('passed')}/{parity.get('checked')} row-count checks passed",
                   "Promotion beyond DEV is a human decision, so I stop here"])


def step_schedule_refresh(agent: Agent, frequency: str = "DAILY", scheduled_time: str = "02:00") -> None:
    from app.services.scheduler_service import compute_next_run_at
    if not get_settings().incremental_sync_enabled:
        agent.go(9, "Waves")
        agent.say("Incremental sync is currently disabled in server settings. I've opened Stage 9: Lifecycle & Waves so you can review it.")
        agent.set(status=COMPLETED)
        return
    with agent.tool("Scheduling daily incremental data refresh", "zap"):
        schedule = agent.db.scalars(select(MigrationSchedule).where(MigrationSchedule.project_id == agent.project_id)).first()
        if not schedule:
            schedule = MigrationSchedule(id=uid("SCH"), project_id=agent.project_id)
            agent.db.add(schedule)
        schedule.frequency = frequency.upper()
        schedule.scheduled_time = scheduled_time
        schedule.timezone = schedule.timezone or "UTC"
        schedule.timezone_offset = schedule.timezone_offset or 0
        schedule.is_enabled = True
        schedule.next_run_at = compute_next_run_at(schedule.frequency, schedule.scheduled_time, schedule.timezone_offset or 0)
        agent.db.commit()
    agent.go(9, "Waves")
    agent.say(f"Scheduled **{frequency.lower()}** incremental data refreshes at **{scheduled_time} UTC**. You can adjust the schedule anytime in Stage 9: Lifecycle & Waves.")
    agent.set(status=COMPLETED)


# ------------------------------------------------------------------------------------------------
# Changes requested in natural language or with Backtrack
# ------------------------------------------------------------------------------------------------

def step_change(agent: Agent, tool: str, args: dict[str, Any]) -> Step | None:
    """Apply a change the user confirmed."""
    has_source = bool(agent.state.get("source_id"))
    if tool == "filter_objects":
        selection = {"include": args.get("include") or [], "exclude": args.get("exclude") or []}
        agent.set(object_filter=selection if selection["include"] or selection["exclude"] else None)
        if not has_source:
            agent.say("Noted. I'll apply that selection as soon as the tables are discovered.")
            return "ask_again", {}
        with agent.tool("Applying your table selection", "filter"):
            autopilot.reset_dev_design(agent.db, agent.project_id)
        # Read the source again: the new selection may bring back tables an earlier one left out.
        return "pipeline", {"from_stage": "DISCOVER", "options": {"rediscover": True}}
    if tool == "update_catalog_prefix":
        prefix = args["prefix"].lower().removesuffix("_dev") or args["prefix"].lower()
        config = env.get_configuration(agent.db, agent.project_id) if agent.state.get("project_id") else None
        if not config or not env._token(config):
            agent.set(wanted_prefix=prefix)
            agent.say(f"Noted. I'll use **{prefix}_dev** when we set up Databricks.")
            return "ask_again", {}
        agent.go(2)
        try:
            with agent.tool(f"Switching the catalog prefix to {prefix}", "zap"):
                env.save_configuration(agent.db, agent.project_id, workspace_host=config.workspace_host, http_path=config.http_path,
                                       token_env_key=config.token_env_key, catalog_prefix=prefix, actor=agent.actor)
                env.test_connection(agent.db, agent.project_id, agent.actor)
        except (RuntimeError, ValueError) as exc:
            return agent.ask(f"I couldn't switch the catalog: {str(exc)[:300]}", _environment_card())
        return "catalog", {"changed": True}
    if tool == "use_database":
        source = agent.db.get(MigrationSource, agent.state.get("source_id") or "")
        if source is not None:
            draft = source_preflight.upsert_draft(agent.db, agent.project_id, _config(source), None, source)
            agent.set(draft={"engine": normalize_engine(source.engine), "id": draft.id, "picked": []}, route=_route_for(agent, source))
        if not agent.draft_row():
            agent.say("Let's connect to the source first, then you can pick the database.")
            return "source", {}
        engine, config, _ = agent.draft()
        field = _main_field(engine)
        config[field] = args["name"]
        agent.save_draft(config)
        agent._mutate(lambda state: state["draft"].update({"picked": [field]}))
        return "verify", {}
    if tool == "set_studio_prompt":
        prompt_text = str(args.get("prompt") or "").strip()
        agent.set(studio_prompt=prompt_text or None)
        if not has_source:
            agent.say("Noted. I'll parse and build your Migration Studio plan from that prompt once the source is connected.")
            return "ask_again", {}
        with agent.tool("Resetting DEV plan for your Migration Studio prompt", "brain"):
            autopilot.reset_dev_design(agent.db, agent.project_id)
        return "pipeline", {"from_stage": "PLAN_MEDALLION", "options": {"studio_prompt": prompt_text}}
    return "backtrack", {"stage": args["stage"]}


def step_ask_again(agent: Agent) -> Step | None:
    """Put the question back that was open before a change or a cancelled request."""
    parked = _card(agent.state, agent.state.get("parked_card"))
    if not parked:
        if not agent.state.get("project_id"):
            return agent.ask("Which project should we use?", _project_card(list_projects(agent.db, agent.principal)))
        return ("pipeline", {}) if agent.state.get("source_id") else ("environment", {})
    card = {k: v for k, v in json.loads(json.dumps(parked)).items() if k not in {"id", "answered"}}
    if card["type"] == "bundle_download":
        card["payload"]["auto"] = False  # a second download would replace the first pairing token
    agent.ask("Back to where we were.", card, parked_card=None)
    return None


def step_backtrack(agent: Agent, stage: str) -> Step | None:
    """Return to an earlier stage. Databricks data and the source database are never changed by going back."""
    agent.set(diagnosis=None, fix_attempts={})
    if stage == "PROJECT":
        agent._mutate(lambda state: (state.update({
            "project_id": None, "source_id": None, "run_id": None, "draft": None, "catalog": None, "detected": None,
            "object_filter": None, "skip_targets": [], "discovered": [], "wanted_prefix": None}), _go(state, 1)))
        return agent.ask("Which project should we use?", _project_card(list_projects(agent.db, agent.principal)))
    if stage == "ENVIRONMENT":
        agent.go(2)
        return agent.ask("How would you like to connect to Databricks?", _environment_card())
    if stage == "SOURCE":
        agent.set(source_id=None, run_id=None, draft=None, detected=None, discovered=[], skip_targets=[], object_filter=None)
        return "source", {}
    if not agent.state.get("source_id"):
        agent.say("There's nothing to discover yet. Let's choose a source first.")
        return "source", {}
    with agent.tool("Clearing the generated DEV plan", "filter"):
        autopilot.reset_dev_design(agent.db, agent.project_id)
    agent.set(skip_targets=[])
    return "pipeline", {"from_stage": "DISCOVER", "options": {"rediscover": True}}


STEPS: dict[str, Callable[..., Step | None]] = {
    "environment": step_environment, "trial": step_trial, "custom_environment": step_custom_environment,
    "ask_environment_form": step_ask_environment_form, "signup": step_signup, "catalog": step_catalog,
    "source": step_source, "engines": step_engines, "engine": step_engine, "local_agent": step_local_agent,
    "cloud_consent": step_cloud_consent, "source_form": step_source_form, "source_values": step_source_values,
    "probe": step_probe, "pick": step_pick, "picked": step_picked, "verify": step_verify, "save_source": step_save_source,
    "begin": step_begin, "clear_others": step_clear_others, "pipeline": step_pipeline, "diagnose": step_diagnose,
    "fix": step_fix, "edit_source": step_edit_source, "summary": step_summary, "schedule_refresh": step_schedule_refresh, "change": step_change,
    "ask_again": step_ask_again, "backtrack": step_backtrack,
}
STEP_LABELS = {
    "environment": "Checking Databricks", "trial": "Setting up the trial workspace", "custom_environment": "Verifying Databricks",
    "catalog": "Preparing the DEV catalog", "source": "Looking at your sources", "local_agent": "Checking the migration agent",
    "probe": "Looking for databases", "verify": "Checking the source", "save_source": "Saving the source",
    "pipeline": "Migrating to DEV", "diagnose": "Analysing the error", "fix": "Applying the fix", "change": "Applying your change",
    "backtrack": "Going back", "clear_others": "Cleaning the inventory", "schedule_refresh": "Scheduling data refresh",
}
# Steps whose arguments may hold credentials are never stored; a retry asks for the values again.
RETRY_AS = {"custom_environment": "ask_environment_form", "source_values": "source_form"}


# ------------------------------------------------------------------------------------------------
# Answers to cards. Each returns (what the user "said", next step or None).
# ------------------------------------------------------------------------------------------------
Answered = tuple[str, Step | None]


def _chosen(card: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    option = next((o for o in card["payload"]["options"] if o["id"] == str(answer.get("option_id") or "")), None)
    if option is None:
        raise ValueError("Choose one of the options")
    return option


def _answer_environment(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    return option["label"], ({"trial": "trial", "custom": "ask_environment_form", "new": "signup"}[option["id"]], {})


def _answer_environment_form(state, card, answer, **_) -> Answered:
    if answer.get("cancel"):
        return "Show me the other options", ("backtrack", {"stage": "ENVIRONMENT"})
    public, secret = read_form(card, answer)
    return f"Use workspace {redact(public['workspace_host'])}", ("custom_environment", {"public": public, "secret": secret})


def _answer_saved_source(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    if option["id"] == "add":
        return option["label"], ("engines", {})
    state.update({"source_id": option["id"], "run_id": None, "discovered": []})
    return option["label"], ("begin", {})


def _answer_engine(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    return option["label"], ("engine", {"engine": option["id"]})


def _answer_consent(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    allowed = option["id"] == "allow"
    state["draft"]["local_ok"] = allowed
    return option["label"], ("probe", {"use_local": True}) if allowed else ("source_form", {})


def _answer_source_form(state, card, answer, **_) -> Answered:
    if answer.get("cancel"):
        return "Choose another source", ("engines", {})
    public, secret = read_form(card, answer)
    where = public.get("server_name") or public.get("database_name") or ENGINES[state["draft"]["engine"]]["label"]
    return f"Connect to {redact(where)}", ("source_values", {"public": public, "secret": secret})


def _answer_bundle(state, card, answer, **_) -> Answered:
    if answer.get("option_id") != "direct" or not card["payload"].get("direct"):
        raise ValueError("I'm waiting for the migration agent to come online")
    state["route"] = "direct"
    return "Connect from this computer, without the agent", ("probe", {})


def _answer_pick(state, card, answer, **_) -> Answered:
    if answer.get("option_id") == "edit":
        return "Edit the connection", ("source_form", {"intro": "Change what you need and I'll look again."})
    payload = card["payload"]
    wanted = answer.get("option_ids") if payload["multiple"] else [answer.get("option_id")]
    known = {t["id"]: t for t in payload["targets"]}
    names = [str(n) for n in wanted or []]
    if not names or any(n not in known for n in names):
        raise ValueError(f"Choose a {payload['noun']} from the list")
    value = ", ".join(names)
    return value, ("picked", {"field": payload["field"], "value": value, "project_id": known[names[0]].get("project_id")})


def _answer_conflict(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    step = {"replace": ("clear_others", {}), "mix": ("pipeline", {}), "new_project": ("backtrack", {"stage": "PROJECT"})}[option["id"]]
    return option["label"], step


def _answer_paused(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    if option["id"] == "change_tables":
        # Stays open: the next message carries the selection.
        raise ValueError("Type it below, for example \"only customers and orders\" or \"skip temp tables\"")
    return option["label"], ("pipeline", {}) if option["id"] == "resume" else ("backtrack", {"stage": "SOURCE"})


def _answer_studio_prompt_mode(state, card, answer, **_) -> Answered:
    custom = str(answer.get("prompt") or "").strip()
    if custom:
        state["studio_prompt"] = custom
        state["studio_prompt_mode"] = "custom"
        return "Custom prompt", ("pipeline", {"from_stage": "PLAN_MEDALLION", "options": {"studio_prompt": custom, "ask_studio_prompt": False}})
    option = _chosen(card, answer)
    if option["id"] == "use_default":
        state["studio_prompt_mode"] = "default"
        return option["label"], ("pipeline", {"from_stage": "PLAN_MEDALLION", "options": {"use_default_studio_prompt": True, "ask_studio_prompt": False}})
    raise ValueError("Type or paste your Migration Studio prompt below (for example: 'Bronze: ... Silver: ... Gold: ...').")


def _action(card: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    action = next((a for a in card["payload"]["actions"] if a["id"] == str(answer.get("option_id") or "")), None)
    if action is None:
        raise ValueError("Choose one of the actions")
    return action


def _answer_error(state, card, answer, **_) -> Answered:
    action = _action(card, answer)
    return action["label"], ("fix", {"action": action["id"]})


def _answer_crash(state, card, answer, **_) -> Answered:
    name, args = state.get("last_step") or ["ask_again", {}]
    return _action(card, answer)["label"], (name, args)


def _answer_summary(state, card, answer, **_) -> Answered:
    action = _action(card, answer)
    if action["id"] == "review_test":
        _go(state, 9, "Waves")
        reply = "I've opened the promotion page. Each step there needs a reviewer's approval, and I can't approve it for you."
    else:
        reply = "No problem. Your DEV migration stays as it is, and you can promote it later from the Waves page."
    state["reply_after_answer"] = reply
    return action["label"], None


def _answer_prod_refresh(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    if option["id"] == "schedule_daily":
        return option["label"], ("schedule_refresh", {"frequency": "DAILY", "scheduled_time": "02:00"})
    if option["id"] == "configure_schedule":
        _go(state, 9, "Waves")
        state["reply_after_answer"] = "I've opened Stage 9: Lifecycle & Waves so you can customize your incremental refresh frequency, time, and notifications."
    else:
        state["reply_after_answer"] = "No problem — your PROD tables stay as they are, and you can enable scheduled refreshes anytime in Stage 9: Lifecycle & Waves."
    state["status"] = COMPLETED
    return option["label"], None


def _answer_confirm(state, card, answer, **_) -> Answered:
    option = _chosen(card, answer)
    change = card["change"]
    if option["id"] == "yes":
        return option["label"], ("change", change)
    return option["label"], ("ask_again", {})


ANSWERS: dict[str, Callable[..., Answered]] = {
    "environment": _answer_environment, "environment_form": _answer_environment_form, "saved_source": _answer_saved_source,
    "engine": _answer_engine, "consent": _answer_consent, "source_form": _answer_source_form, "bundle": _answer_bundle,
    "pick": _answer_pick, "conflict": _answer_conflict, "paused": _answer_paused,
    "studio_prompt_mode": _answer_studio_prompt_mode, "error": _answer_error,
    "crash": _answer_crash, "summary": _answer_summary, "prod_refresh": _answer_prod_refresh, "confirm": _answer_confirm,
}


# ------------------------------------------------------------------------------------------------
# Public API used by app/api/agent.py
# ------------------------------------------------------------------------------------------------
Job = tuple[Callable[..., None], tuple[Any, ...]]


def list_projects(db, principal: dict[str, Any]) -> list[dict[str, Any]]:
    """Projects this user may change (same visibility rules as the Projects page)."""
    from app.api import routes
    return [p for p in routes.projects_list(db, principal) if p["my_role"] in {"OWNER", "EDITOR"}]


def start_session(db, principal: dict[str, Any], *, project_id: str | None = None, fresh: bool = False,
                  client_hosted: bool = True) -> tuple[str, Job | None]:
    """Resume the user's unfinished conversation, or open a new one."""
    owner, workspace = str(principal["sub"]), principal.get("_effective_wid")
    if not fresh:
        query = select(AgentSession).where(AgentSession.owner == owner, AgentSession.workspace_id == workspace,
                                           AgentSession.status != COMPLETED)
        if project_id:
            query = query.where(AgentSession.project_id == project_id)
        row = db.scalar(query.order_by(AgentSession.updated_at.desc()))
        if row:
            session_id = row.id
            mutate(session_id, lambda state: state.update({"client_hosted": client_hosted}))
            return session_id, None
    state: dict[str, Any] = {
        "status": WAITING_USER_INPUT, "stage": 1, "page": "Projects", "page_seq": 1, "pages": [{"seq": 1, "page": "Projects", "stage": 1}],
        "project_id": project_id, "source_id": None, "run_id": None, "draft": None, "catalog": None, "messages": [],
        "active_card": None, "job": None, "client_hosted": client_hosted, "object_filter": None, "skip_targets": [], "discovered": [],
    }
    job: Job | None = None
    session_id = _id("AGS")
    if project_id:
        project = db.get(MigrationProject, project_id)
        _message(state, "agent", f"Hi, I'm your Migration Co-Pilot. Let's continue with **{project.name}**. I'll only stop when I need you.")
        job_id = _begin_job(state, ("environment", {}))
        job = (run_job, (session_id, job_id, ("environment", {}), principal))
    else:
        _greet(state, list_projects(db, principal))
    db.add(AgentSession(id=session_id, project_id=project_id, owner=owner, workspace_id=workspace, status=state["status"],
                        state_json=json.dumps(state), heartbeat_at=datetime.utcnow()))
    db.commit()
    return session_id, job


def latest_session(db, principal: dict[str, Any], project_id: str) -> str | None:
    return db.scalar(select(AgentSession.id).where(
        AgentSession.project_id == project_id, AgentSession.owner == str(principal["sub"]),
        AgentSession.workspace_id == principal.get("_effective_wid"),
    ).order_by(AgentSession.updated_at.desc()))


def _start(session_id: str, principal: dict[str, Any], state: dict[str, Any], step: Step) -> Job:
    return run_job, (session_id, _begin_job(state, step), step, principal)


def answer_card(db, session_id: str, principal: dict[str, Any], card_id: str, answer: dict[str, Any]) -> Job | None:
    """Accept one answer to the open card. A second click or an old card raises ``AgentConflict``."""
    created: dict[str, Any] = {}
    opening = read(session_id)[1]
    card = _card(opening, card_id)
    if card and card.get("handler") == "project" and opening.get("active_card") == card_id and not opening.get("job"):
        created = _resolve_project(db, principal, answer)

    def change(state: dict[str, Any]) -> Job | None:
        card = _card(state, card_id)
        if not card or state.get("active_card") != card_id or card.get("answered"):
            raise AgentConflict("That question has already been answered")
        running = state.get("job")
        if running and card["handler"] != "confirm":
            raise AgentConflict("I'm still working on the last step")
        if card["handler"] == "project":
            state["project_id"] = created["id"]
            said, step = created["said"], ("environment", {})
        else:
            said, step = ANSWERS[card["handler"]](state, card, answer)
        card["answered"] = said
        state["active_card"] = None
        _message(state, "user", said)
        if running:
            # Confirmed while the pipeline works: it takes over at the next safe point.
            if step[0] == "change":
                state.update({"after_stop": step[1], "stop_requested": True, "parked_card": None})
                _message(state, "agent", "Got it. I'll apply that as soon as the current step finishes.")
            else:
                _message(state, "agent", "OK, I'll carry on as planned.")
            return None
        reply = state.pop("reply_after_answer", None)
        if step is None:
            if reply:
                _message(state, "agent", reply)
            return None
        return _start(session_id, principal, state, step)
    return mutate(session_id, change)[1]


def _resolve_project(db, principal: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    from app.api import routes
    projects = list_projects(db, principal)
    if answer.get("option_id") == "existing":
        project = next((p for p in projects if p["id"] == answer.get("choice_id")), None)
        if not project:
            raise ValueError("Choose a project from the list")
        return {"id": project["id"], "said": f"Use {project['name']}"}
    name = str(answer.get("name") or "").strip()[:200]
    if answer.get("option_id") != "create" or not name:
        raise ValueError("Enter a project name")
    if any(p["name"].strip().lower() == name.lower() for p in projects):
        raise ValueError(f"You already have a project called {name}. Choose it from the list or use another name.")
    return {"id": routes.projects_create(routes.ProjectIn(name=name), db, principal)["id"], "said": f"Create {name}"}


def stop(session_id: str) -> None:
    def change(state: dict[str, Any]) -> None:
        job = state.get("job")
        if not job:
            raise AgentConflict("Nothing is running")
        _message(state, "user", "Stop")
        if job["name"] == "pipeline":
            state["stop_requested"] = True
            _message(state, "agent", "I'll pause as soon as the current step finishes, so nothing is left half done.")
            return
        for message in state["messages"]:
            for tool in message.get("tools") or []:
                if tool["status"] == "running":
                    tool["status"] = "stopped"
        _post_card(state, "I've stopped.", _crash_card(
            "Stopped at your request", "I won't do anything else until you tell me to.",
            ["Continue when you're ready, or go back to an earlier stage."], label="Continue"))
        state.update({"job": None, "status": WAITING_USER_INPUT, "after_stop": None})
    mutate(session_id, change)


def backtrack(session_id: str, principal: dict[str, Any], stage: str) -> Job | None:
    stage = str(stage or "").strip().upper()
    if stage not in agent_brain.BACKTRACK_STAGES:
        raise ValueError(f"Stage must be one of {', '.join(agent_brain.BACKTRACK_STAGES)}")

    def change(state: dict[str, Any]) -> Job | None:
        if stage != "PROJECT" and not state.get("project_id"):
            raise ValueError("Choose a project first")
        _message(state, "user", f"Go back to {stage.title()}")
        job = state.get("job")
        if job and job["name"] == "pipeline":
            state.update({"after_stop": {"tool": "backtrack_stage", "args": {"stage": stage}}, "stop_requested": True})
            _message(state, "agent", "I'll go back as soon as the current step finishes, so nothing is left half done.")
            return None
        _close_card(state)
        state["parked_card"] = None
        return _start(session_id, principal, state, ("backtrack", {"stage": stage}))
    return mutate(session_id, change)[1]


def send_message(db, session_id: str, principal: dict[str, Any], text: str) -> Job:
    """Store a (redacted) chat message; ``run_chat`` interprets it in the background."""
    text = str(text or "").strip()
    if not text:
        raise ValueError("Type a message first")
    if len(text) > MAX_TEXT:
        raise ValueError(f"Keep messages under {MAX_TEXT} characters")
    clean = redact(text, agent_advisor.known_secrets(db, read(session_id)[1].get("project_id")))
    chat_id = _id("CHT")

    def change(state: dict[str, Any]) -> None:
        _message(state, "user", clean)
        state["thinking"] = {"id": chat_id, "at": _now()}
    mutate(session_id, change)
    return run_chat, (session_id, chat_id, clean, clean != text, principal)


# ------------------------------------------------------------------------------------------------
# Chat
# ------------------------------------------------------------------------------------------------

def _status_text(state: dict[str, Any]) -> str:
    where = f"We're at stage {state['stage']} of 9, {STAGES[state['stage'] - 1]}."
    job = state.get("job")
    if job:
        tool = next((t for m in reversed(state["messages"]) for t in m.get("tools") or [] if t["status"] == "running"), None)
        return f"{where} I'm working on: {(tool or job)['label'].lower()}."
    if state["status"] == COMPLETED:
        return "Your DEV migration is complete and verified."
    if state["status"] == WAITING_LOCAL_AGENT:
        return f"{where} I'm waiting for the migration agent to come online on your computer."
    if state["status"] == DIAGNOSING_ERROR:
        return f"{where} I stopped on a problem and need you to choose a fix in the card above."
    return f"{where} I'm waiting for your answer in the card above."


def _object_names(state: dict[str, Any], contains: str = "") -> list[str]:
    needle = contains.lower().strip("*")
    return [d["name"] for d in state.get("discovered") or [] if needle in d["name"].lower()]


def _objects_text(state: dict[str, Any], contains: str = "") -> str:
    names = _object_names(state, contains)
    if not names:
        return "I haven't discovered any tables yet." if not state.get("discovered") else f"No table matches \"{contains}\"."
    return f"I found {len(names)}: {', '.join(names[:40])}{' and more' if len(names) > 40 else ''}."


def _error_text(state: dict[str, Any]) -> str:
    diagnosis = state.get("diagnosis")
    if not diagnosis:
        return "There's no open error right now."
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(diagnosis["steps"], 1))
    return f"**{diagnosis['title']}.** {diagnosis['what_happened']}\n\n{steps}"


def _open_options(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Options of the open card that a typed answer may select."""
    card = _card(state, state.get("active_card"))
    if not card or card.get("answered"):
        return []
    payload = card["payload"]
    if card["type"] == "db_picker":
        return [{"id": t["id"], "label": t["label"], "aliases": [t["label"]]} for t in payload["targets"]]
    if card["handler"] == "project":
        return [{"id": c["id"], "label": c["label"], "aliases": [c["label"]]} for o in payload["options"] for c in o.get("choices") or []]
    if card["type"] == "choice":
        return payload["options"]
    return payload.get("actions") or []


def _resolve_filter(state: dict[str, Any], wanted: dict[str, list[str]]) -> tuple[dict[str, list[str]], list[str]]:
    """Match requested names to discovered ones; widen a word that only occurs inside names to ``*word*``."""
    known = state.get("discovered") or []
    current = state.get("object_filter") or {}
    missing: list[str] = []
    out: dict[str, list[str]] = {}
    for key in ("include", "exclude"):
        out[key] = []
        for name in wanted.get(key) or []:
            if known and not any(autopilot._name_matches(d["schema"], d["name"], name) for d in known):
                word = name.strip("*").lower()
                if len(word) >= 3 and "*" not in name and any(word in d["name"].lower() for d in known):
                    name = f"*{word}*"
                elif "*" not in name:
                    missing.append(name)
                    continue
            out[key].append(name)
    if wanted.get("exclude") and not wanted.get("include"):
        # "Skip X" adds to the current selection; "only X" replaces it.
        out["include"] = current.get("include") or []
        out["exclude"] = list(dict.fromkeys([*(current.get("exclude") or []), *out["exclude"]]))
    return out, missing


def _describe_filter(state: dict[str, Any], selection: dict[str, list[str]]) -> str:
    known = state.get("discovered") or []
    include, exclude = selection["include"], selection["exclude"]
    parts = ([f"include only {', '.join(include)}"] if include else []) + ([f"leave out {', '.join(exclude)}"] if exclude else [])
    text = " and ".join(parts) or "include every table"
    if known:
        kept = [d["name"] for d in known if autopilot.object_in_scope(d["schema"], d["name"], selection)]
        text += f". That keeps {len(kept)} of {len(known)} objects" + (f" ({', '.join(kept[:8])}{', …' if len(kept) > 8 else ''})" if kept else "")
    return text


def _propose(state: dict[str, Any], tool: str, args: dict[str, Any], thought: dict[str, Any] | None) -> None:
    """Show exactly what will change and ask before doing it."""
    rerun = " I'll build the DEV plan again after that." if state.get("run_id") else ""
    if tool == "filter_objects":
        args, missing = _resolve_filter(state, args)
        names = _object_names(state)
        if missing:
            near = [c for name in missing for c in agent_brain.closest(name, names)]
            _message(state, "agent", f"I couldn't find {', '.join(missing)} in this source."
                     + (f" Did you mean {', '.join(dict.fromkeys(near))}?" if near else " Ask me to list the tables to see what's there."))
            return
        if names and not any(autopilot.object_in_scope(d["schema"], d["name"], args) for d in state["discovered"]):
            _message(state, "agent", "That would leave no tables to migrate, so I haven't changed anything.")
            return
        text = f"I'll {_describe_filter(state, args)}.{rerun} Shall I go ahead?"
    elif tool == "update_catalog_prefix":
        prefix = args["prefix"].lower().removesuffix("_dev") or args["prefix"].lower()
        text = (f"I'll use **{prefix}_dev** as the DEV catalog, or the next free number if it's taken. The current catalog and its "
                f"data stay where they are.{rerun} Shall I go ahead?")
    elif tool == "use_database":
        text = f"I'll switch to **{args['name']}** on the same server, check it, and start again from discovery. Shall I go ahead?"
    elif tool == "set_studio_prompt":
        preview = str(args.get("prompt") or "")[:120]
        text = f"I'll parse this Migration Studio prompt, fill recommended defaults for any clarifications, and rebuild the DEV plan:\n> {preview}\n\nShall I go ahead?"
    else:
        target = {"PROJECT": "choosing a project", "ENVIRONMENT": "the Databricks setup", "SOURCE": "choosing a source",
                  "DISCOVERY": "discovery and read the source again"}[args["stage"]]
        text = f"I'll go back to {target}. Nothing in Databricks or your source is deleted. Shall I go ahead?"
    active = _card(state, state.get("active_card"))
    if active and active["handler"] != "confirm" and not active.get("answered"):
        state["parked_card"] = active["id"]
    card = {**_choice("confirm", [_option("yes", "Yes, go ahead", "", "yes", "ok", "sure"), _option("no", "Cancel", "", "no", "cancel")]),
            "change": {"tool": tool, "args": args}}
    _post_card(state, text, card, thought)
    if not state.get("job"):
        state["status"] = WAITING_USER_INPUT


def _apply_decision(session_id: str, principal: dict[str, Any], state: dict[str, Any], call: dict[str, Any],
                    thought: dict[str, Any] | None) -> tuple[str, dict[str, Any]] | None:
    """Edit state for a decision. Returns a follow-up that must run outside the state lock."""
    tool, args = call["tool"], call["args"]
    card = _card(state, state.get("active_card"))
    say = lambda text: _message(state, "agent", text, thought=thought)  # noqa: E731
    if tool in agent_brain.MUTATING_TOOLS:
        if not state.get("project_id"):
            say("Let's choose a project first, then I can do that.")
        else:
            _propose(state, tool, args, thought)
    elif tool == "answer_card":
        if card and args["option_id"] in {str(o["id"]) for o in _open_options(state)}:
            return "answer", {"card": card, "option_id": args["option_id"]}
        say("That isn't one of the current options. Pick one from the card above, or tell me more.")
    elif tool == "pause":
        if state.get("job"):
            return "stop", {}
        say("Nothing is running right now. " + _status_text(state))
    elif tool in {"resume", "auto_fix"}:
        actions = (card or {}).get("payload", {}).get("actions") or (card or {}).get("payload", {}).get("options") or []
        ids = [a["id"] for a in actions]
        # "Fix it" never selects the button that replaces data; that one needs an explicit click.
        order = ["ai_heal", "regenerate", "retry"] if tool == "auto_fix" else ["resume", "retry"]
        pick = next((i for i in order if i in ids), None)
        if card and pick and not state.get("job"):
            return "answer", {"card": card, "option_id": pick}
        say(_status_text(state) if state.get("job") or not card else "I need your choice in the card above before I can continue.")
    elif tool == "get_status":
        say(_status_text(state))
    elif tool == "list_objects":
        say(_objects_text(state, args.get("contains") or ""))
    elif tool == "explain_error":
        say(_error_text(state))
    else:
        say(redact(args["text"]))
    return None


HELP = ("I can change the tables (\"only customers and orders\", \"skip temp tables\"), the catalog (\"use catalog sales_dev\"), "
        "the database, or go back to an earlier stage. You can also ask for the status or an explanation of an error.")


def run_chat(session_id: str, chat_id: str, text: str, hid_secret: bool, principal: dict[str, Any]) -> None:
    """Interpret one message. Runs beside the main job, so the user can talk while the pipeline works."""
    started = time.monotonic()
    try:
        with SessionLocal() as db:
            _, state = read(session_id)
            secrets = agent_advisor.known_secrets(db, state.get("project_id"))
        follow_up = None
        refusal = agent_brain.guard(text)
        options = _open_options(state)
        call: dict[str, Any] | None = None
        if not refusal:
            exact = agent_brain.match_option(re.sub(r"\s+", " ", text.lower()).strip(" .!?"), options)
            project_name = re.search(r"(?i)\b(?:create|new|start)\b.*?\bproject\b\s*(?:called|named|:)?\s*[\"']?(.+?)[\"']?$", text)
            card = _card(state, state.get("active_card"))
            if card and card["handler"] == "project" and project_name and not exact:
                call = {"tool": "create_project", "args": {"name": project_name.group(1).strip()}}
            elif exact:
                call = {"tool": "answer_card", "args": {"option_id": exact}, "thought": "Your message matches an open option"}
            elif card and card["handler"] == "studio_prompt_mode" and len(text.split()) >= 3 and (
                (agent_brain.rules(text, {"options": options}) or {}).get("tool") in (None, "reply")
            ):
                call = {"tool": "custom_studio_prompt", "args": {"prompt": text}}
            else:
                call = agent_brain.llm_decide(text, _llm_context(state, options), lambda tool, args: {
                    "get_status": lambda: _status_text(state), "explain_error": lambda: _error_text(state),
                    "list_objects": lambda: _objects_text(state, args.get("contains") or "")}[tool](), secrets)
                call = call or agent_brain.rules(text, {"options": options}) or {"tool": "reply", "args": {"text": HELP}}
        thought = {"seconds": round(time.monotonic() - started, 1), "summary": call["thought"], "details": [call["thought"]]} \
            if call and call.get("thought") else None

        def change(state: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
            if (state.get("thinking") or {}).get("id") == chat_id:
                state["thinking"] = None
            if hid_secret:
                _message(state, "agent", "That looked like a password or key, so I hid it and didn't use it. Please enter "
                         "credentials only in the secure form, and replace that one if it's real.")
            if refusal:
                _message(state, "agent", refusal)
                return None
            if call["tool"] == "create_project":
                return "answer", {"card": _card(state, state.get("active_card")), "option_id": "create", "name": call["args"]["name"]}
            if call["tool"] == "custom_studio_prompt":
                return "answer", {"card": _card(state, state.get("active_card")), "option_id": "custom_prompt", "prompt": call["args"]["prompt"]}
            return _apply_decision(session_id, principal, state, call, thought)
        _, follow_up = mutate(session_id, change)
        if follow_up:
            _follow_up(session_id, principal, *follow_up)
    except Exception as exc:  # noqa: BLE001
        log.exception("Co-Pilot chat failed")
        note = str(exc) if isinstance(exc, (AgentConflict, ValueError)) else "I couldn't process that message. Please try again."

        def recover(state: dict[str, Any]) -> None:
            state["thinking"] = None
            _message(state, "agent", redact(note))
        try:
            mutate(session_id, recover)
        except Exception:  # noqa: BLE001
            log.exception("Could not record the Co-Pilot chat failure")


def _follow_up(session_id: str, principal: dict[str, Any], kind: str, args: dict[str, Any]) -> None:
    if kind == "stop":
        stop(session_id)
        return
    card, option = args["card"], args["option_id"]
    answer: dict[str, Any] = {"option_id": option}
    if card["handler"] == "project":
        answer = {"option_id": "create", "name": args["name"]} if option == "create" else {"option_id": "existing", "choice_id": option}
    elif card["handler"] == "studio_prompt_mode" and args.get("prompt"):
        answer = {"option_id": "custom_prompt", "prompt": args["prompt"]}
    elif card["type"] == "db_picker" and card["payload"]["multiple"]:
        answer = {"option_ids": [option]}
    with SessionLocal() as db:
        job = answer_card(db, session_id, principal, card["id"], answer)
    if job:
        job[0](*job[1])


def _llm_context(state: dict[str, Any], options: list[dict[str, Any]]) -> dict[str, Any]:
    """Non-secret facts only: names, stage and the labels of the open card."""
    diagnosis = state.get("diagnosis") or {}
    return {"stage": STAGES[state["stage"] - 1], "status": state["status"], "catalog": state.get("catalog"),
            "running": (state.get("job") or {}).get("label"), "open_card_options": [{"id": o["id"], "label": o["label"]} for o in options][:60],
            "tables": _object_names(state)[:300], "selection": state.get("object_filter"),
            "error": {k: diagnosis.get(k) for k in ("title", "what_happened", "failed_target")} if diagnosis else None,
            "recent": [{"role": m["role"], "text": m["text"][:300]} for m in state["messages"][-8:] if m["text"]]}


# ------------------------------------------------------------------------------------------------
# View
# ------------------------------------------------------------------------------------------------

def tick(session_id: str, principal: dict[str, Any]) -> Job | None:
    """Advance things only the clock can notice: the local agent coming online, or a worker that died."""
    row, state = read(session_id)
    if state.get("job"):
        if row.heartbeat_at and datetime.utcnow() - row.heartbeat_at <= STALE_AFTER:
            return None
        job_id = state["job"]["id"]

        def interrupted(state: dict[str, Any]) -> None:
            _post_card(state, "I was interrupted, probably because the Studio server restarted. Finished steps are kept.", _crash_card(
                "The last step was interrupted", "The server stopped while I was working.", ["Resume to continue from the same step."],
                label="Resume"))
            state.update({"job": None, "status": DIAGNOSING_ERROR, "stop_requested": False})
        try:
            mutate(session_id, interrupted, job_id=job_id)
        except _Superseded:
            pass
        return None
    if state["status"] in {COMPLETED, WAITING_USER_INPUT} and state.get("project_id") and not state.get("prod_refresh_prompted"):
        with SessionLocal() as db:
            prod_done = db.scalars(select(MigrationRun.id).where(
                MigrationRun.project_id == state["project_id"],
                MigrationRun.stage == "PROD_DEPLOYMENT",
                MigrationRun.status == "PASSED",
            )).first()
            sched = db.scalars(select(MigrationSchedule).where(
                MigrationSchedule.project_id == state["project_id"],
            )).first()
        if prod_done and not (sched and sched.is_enabled):
            def offer_prod_refresh(state: dict[str, Any]) -> None:
                if state.get("job") or state.get("prod_refresh_prompted"):
                    return None
                state["prod_refresh_prompted"] = True
                active = _card(state, state.get("active_card"))
                if active and active.get("handler") == "summary" and not active.get("answered"):
                    active["answered"] = "prod_promoted"
                _post_card(
                    state,
                    "PROD promotion is complete! Would you like to schedule recurring incremental data refreshes for this project?",
                    _choice("prod_refresh", [
                        _option("schedule_daily", "Schedule Daily Refresh (02:00 UTC)",
                                "Enable automated daily incremental syncs and watermark tracking",
                                "schedule daily", "daily", "yes", "schedule"),
                        _option("configure_schedule", "Customize Schedule in Lifecycle & Waves",
                                "Open Stage 9 to set hourly/weekly frequency, time, or notifications",
                                "customize", "configure", "waves"),
                        _option("skip_refresh", "Not now",
                                "Keep manual refreshes only",
                                "not now", "skip", "no"),
                    ]),
                )
                state["status"] = WAITING_USER_INPUT
            mutate(session_id, offer_prod_refresh)
            return None
    if state["status"] != WAITING_LOCAL_AGENT or not state.get("project_id"):
        return None
    if universal_agent_info(state["project_id"])["status"] != "ONLINE":
        return None

    def online(state: dict[str, Any]) -> Job | None:
        if state.get("job") or state["status"] != WAITING_LOCAL_AGENT:
            return None
        card = _card(state, state.get("active_card"))
        if card:
            card["answered"] = "online"
        state["active_card"] = None
        state["route"] = "agent"
        _message(state, "agent", "Your migration agent is online.")
        return _start(session_id, principal, state, ("probe", {}))
    return mutate(session_id, online)[1]


def _status_label(state: dict[str, Any]) -> str:
    if state["status"] == DIAGNOSING_ERROR:
        return "DIAGNOSING"
    if state.get("job"):
        running = any(t["status"] == "running" for m in state["messages"][-6:] for t in m.get("tools") or [])
        return "EXECUTING TOOL" if running else "THINKING"
    if _is_thinking(state):
        return "THINKING"
    return {COMPLETED: "COMPLETED", FAILED: "NEEDS ATTENTION"}.get(state["status"], "WAITING FOR YOU")


def _is_thinking(state: dict[str, Any]) -> bool:
    thinking = state.get("thinking")
    return bool(thinking) and datetime.now(timezone.utc) - datetime.fromisoformat(thinking["at"]) < timedelta(seconds=90)


def _quick_chips(state: dict[str, Any]) -> list[str]:
    card = _card(state, state.get("active_card")) or {}
    if state.get("job"):
        return ["What are you doing?", "Skip temp tables"] if state.get("source_id") else ["What are you doing?"]
    return {
        "environment": ["Start with trial", "Enter my credentials"], "pick": ["Choose another source"],
        "error": ["Explain this error", "Skip ungrounded tables", "Change source"], "paused": ["Resume", "Skip temp tables"],
        "summary": ["List the tables", "Use another catalog"], "prod_refresh": ["Schedule Daily Refresh (02:00 UTC)", "Customize Schedule in Lifecycle & Waves", "Not now"], "bundle": ["What are you waiting for?", "Change source"],
    }.get(card.get("handler"), ["Where are we?"])


def view(session_id: str) -> dict[str, Any]:
    """Everything the panel renders. Contains no credentials: none are ever stored in the state."""
    row, state = read(session_id)
    with SessionLocal() as db:
        project = db.get(MigrationProject, state["project_id"]) if state.get("project_id") else None
        agent_info = universal_agent_info(project.id, db) if project else None
    label = _status_label(state)
    hidden = {"change", "handler"}
    messages = [{**m, "card": {k: v for k, v in m["card"].items() if k not in hidden}} if m.get("card") else m for m in state["messages"]]
    for message in messages:
        if message["role"] == "agent":
            message["status_label"] = label if message is messages[-1] else "DONE"
    return {
        "session_id": row.id, "version": row.version, "status": state["status"], "status_label": label,
        "stage": state["stage"], "stages": list(STAGES), "page": state["page"], "page_seq": state["page_seq"], "pages": state["pages"],
        "project": {"id": project.id, "name": project.name} if project else None, "catalog": state.get("catalog"),
        "messages": messages, "active_card": state.get("active_card"), "thinking": _is_thinking(state),
        "job": {k: state["job"][k] for k in ("name", "label", "started_at")} if state.get("job") else None,
        "stopping": bool(state.get("job") and state.get("stop_requested")), "run_id": state.get("run_id"),
        "local_agent": agent_info, "quick_chips": _quick_chips(state), "llm": agent_brain.llm_ready(),
        "updated_at": row.updated_at.replace(tzinfo=timezone.utc).isoformat(),
    }
