"""End-to-end Autopilot Orchestrator (Stages 3 -> 8, DEV only).

One click after a source passes the 4/4 Prerequisites & Readiness Agent checks:

    DISCOVER -> PLAN_MEDALLION -> APPROVE_DEV -> PROVISION_DEV -> DEPLOY_DEV -> VALIDATE_PARITY

The orchestrator reuses the existing Stage 3-8 engines (discovery, medallion, ai_remediation,
environment_provisioning, bronze_ingestion, deployment) and adds:

* persisted, resumable run state (``MigrationRun`` header + ``MigrationRunStep`` rows),
* a bounded runtime self-healing loop (transient backoff, validated AI SQL patches),
* clean ``NEEDS_HUMAN`` halts for human-only boundaries (secrets, consent, quota, auth, IAM,
  stopped sources) with an exact ``fix_hint``, resumable via ``resume_autopilot_run``.

Human-only boundaries are never automated: no secrets are generated, local credential files are
only used after the UI ``Allow`` consent (handled in Stage 2), and PROD is never auto-approved or
deployed by Autopilot.
"""
from __future__ import annotations

import fnmatch
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.canonical import MigrationRunStep
from app.models.entities import (
    CanonicalRecord,
    MigrationClassification,
    MigrationColumn,
    MigrationConsumer,
    MigrationDependency,
    MigrationMapping,
    MigrationMedallionEdge,
    MigrationMedallionNode,
    MigrationObject,
    MigrationProject,
    MigrationRun,
    MigrationSemanticDefinition,
    MigrationSource,
    MigrationStageArtifact,
    MigrationStageArtifactVersion,
)
from app.services import (
    ai_remediation,
    bronze_ingestion,
    deployment,
    environment_provisioning,
    medallion,
    prompt_specification,
)
from app.services.engine import classify_project, create_mappings, ingest_snapshot, uid

AUTOPILOT_RUN_STAGE = "AUTOPILOT"
AUTOPILOT_STAGES: tuple[tuple[str, str, str], ...] = (
    ("DISCOVER", "Discover", "Stage 3 · Schema discovery"),
    ("PLAN_MEDALLION", "Medallion AI", "Stage 4 · Bronze / Silver / Gold plan + SQL artifacts"),
    ("APPROVE_DEV", "Auto-Approve DEV", "Stage 5 · Validate and approve DEV artifacts"),
    ("PROVISION_DEV", "Provision", "Stage 6 · Databricks catalog + bronze/silver/gold schemas"),
    ("DEPLOY_DEV", "Deploy", "Stage 7 · Bronze ingestion + Silver/Gold transformations"),
    ("VALIDATE_PARITY", "Row-Count Validation", "Stage 8 · Source vs target row-count parity"),
)
STAGE_KEYS = tuple(key for key, _, _ in AUTOPILOT_STAGES)

STATUS_PENDING = "PENDING"
STATUS_RUNNING = "RUNNING"
STATUS_HEALING = "HEALING"
STATUS_COMPLETED = "COMPLETED"
STATUS_FAILED = "FAILED"
STATUS_NEEDS_HUMAN = "NEEDS_HUMAN"
ACTIVE_STATUSES = {STATUS_PENDING, STATUS_RUNNING, STATUS_HEALING}
RESUMABLE_STATUSES = {STATUS_FAILED, STATUS_NEEDS_HUMAN}
STALE_AFTER = timedelta(minutes=20)

MAX_STAGE_TRANSIENT_RETRIES = 3
MAX_EVENTS = 300
MAX_STAGE_LOGS = 80

DEFAULT_OPTIONS: dict[str, Any] = {
    "environment": "DEV",
    "auto_approve_dev": True,
    "use_ai": True,
    "replace_existing_data": False,
    "rediscover": False,
    "load_mode": "FULL_LOAD",
    "max_heal_attempts": deployment.DEFAULT_MAX_HEAL_ATTEMPTS,
    # Co-Pilot scope: {"include": [...], "exclude": [...]} object-name patterns, and targets the user chose to skip.
    "object_filter": None,
    "skip_targets": [],
}
PAUSED_CODE = "PAUSED_BY_USER"

# Indirections so tests (and future runtimes) can swap time/backoff behaviour.
_sleep: Callable[[float], None] = time.sleep
BACKOFF_BASE_SECONDS = 2.0


class AutopilotNeedsHuman(Exception):
    """A human-only boundary: stop, show ``fix_hint``, allow Resume."""

    def __init__(self, code: str, fix_hint: str, message: str | None = None):
        self.code = code
        self.fix_hint = fix_hint
        super().__init__(message or fix_hint)


class AutopilotStageFailure(Exception):
    """A non-transient failure that is not a human boundary (e.g. parity mismatch)."""

    def __init__(self, code: str, fix_hint: str, message: str | None = None):
        self.code = code
        self.fix_hint = fix_hint
        super().__init__(message or fix_hint)


# ------------------------------------------------------------------------------------------------
# Persistence
# ------------------------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _state_step_id(run_id: str) -> str:
    return f"{run_id}-STATE"


def _stage_step_id(run_id: str, stage: str) -> str:
    return f"{run_id}-{stage}"


def _load_state(db: Session, run_id: str) -> dict[str, Any] | None:
    row = db.get(MigrationRunStep, _state_step_id(run_id))
    if not row:
        return None
    try:
        return json.loads(row.payload_json or "{}")
    except Exception:
        return None


def _save_state(db: Session, state: dict[str, Any]) -> None:
    run_id = state["run_id"]
    project_id = state["project_id"]
    state["updated_at"] = _now()
    if len(state.get("events", [])) > MAX_EVENTS:
        state["events"] = state["events"][-MAX_EVENTS:]

    header = db.get(MigrationRun, run_id)
    if header is None:
        header = MigrationRun(id=run_id, project_id=project_id, stage=AUTOPILOT_RUN_STAGE,
                              environment=state["environment"], status=state["status"])
        db.add(header)
    header.status = state["status"]
    header.checkpoint = state.get("current_stage")
    if state["status"] in {STATUS_COMPLETED, STATUS_FAILED, STATUS_NEEDS_HUMAN}:
        header.ended_at = datetime.utcnow()
    else:
        header.ended_at = None

    state_row = db.get(MigrationRunStep, _state_step_id(run_id))
    payload = json.dumps({"step": "AUTOPILOT_STATE", **state}, default=str)
    if state_row is None:
        state_row = MigrationRunStep(id=_state_step_id(run_id), project_id=project_id,
                                     environment=state["environment"], status=state["status"],
                                     payload_json=payload)
        db.add(state_row)
    state_row.status = state["status"]
    state_row.payload_json = payload

    # Mirror per-stage status as individual MigrationRunStep rows (audit / lineage views).
    for key in STAGE_KEYS:
        stage = state["stages"][key]
        row = db.get(MigrationRunStep, _stage_step_id(run_id, key))
        stage_payload = json.dumps({
            "run_id": run_id, "step": f"AUTOPILOT_{key}", "status": stage["status"],
            "attempts": stage.get("attempts", 0), "summary": stage.get("summary"),
            "error": stage.get("error"), "fix_hint": stage.get("fix_hint"),
        }, default=str)
        if row is None:
            row = MigrationRunStep(id=_stage_step_id(run_id, key), project_id=project_id,
                                   environment=state["environment"], status=stage["status"],
                                   payload_json=stage_payload)
            db.add(row)
        row.status = stage["status"]
        row.payload_json = stage_payload
    db.commit()


def _new_state(project_id: str, source_id: str, actor: str, options: dict[str, Any]) -> dict[str, Any]:
    run_id = uid("APR")
    now = _now()
    return {
        "run_id": run_id,
        "project_id": project_id,
        "source_id": source_id,
        "environment": "DEV",
        "actor": actor,
        "options": options,
        "status": STATUS_PENDING,
        "current_stage": STAGE_KEYS[0],
        "created_at": now,
        "updated_at": now,
        "started_at": None,
        "ended_at": None,
        "resume_count": 0,
        "needs_human": None,
        "error": None,
        "parity": None,
        "events": [],
        "stages": {
            key: {
                "key": key, "label": label, "description": description, "status": STATUS_PENDING,
                "attempts": 0, "started_at": None, "ended_at": None, "summary": None, "logs": [],
                "error": None, "fix_hint": None, "heal_events": 0,
            }
            for key, label, description in AUTOPILOT_STAGES
        },
    }


def normalize_options(options: dict[str, Any] | None) -> dict[str, Any]:
    merged = {**DEFAULT_OPTIONS, **{k: v for k, v in (options or {}).items() if v is not None}}
    merged["environment"] = str(merged.get("environment") or "DEV").upper()
    merged["auto_approve_dev"] = bool(merged.get("auto_approve_dev"))
    merged["use_ai"] = bool(merged.get("use_ai"))
    merged["replace_existing_data"] = bool(merged.get("replace_existing_data"))
    merged["rediscover"] = bool(merged.get("rediscover"))
    merged["load_mode"] = str(merged.get("load_mode") or "FULL_LOAD").upper()
    merged["skip_targets"] = [str(x) for x in merged.get("skip_targets") or []]
    try:
        merged["max_heal_attempts"] = max(0, min(int(merged.get("max_heal_attempts")), 5))
    except (TypeError, ValueError):
        merged["max_heal_attempts"] = deployment.DEFAULT_MAX_HEAL_ATTEMPTS
    return merged


def _enforce_environment_policy(options: dict[str, Any]) -> None:
    environment = options["environment"]
    if environment == "PROD":
        raise PermissionError(
            "Autopilot never auto-approves or auto-deploys PROD. PROD requires explicit human sign-off "
            "through the governed promotion workflow."
        )
    if environment != "DEV":
        raise PermissionError(
            f"Autopilot runs in DEV only; {environment} promotion uses the governed promotion workflow."
        )


# ------------------------------------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------------------------------------

def _autopilot_runs(db: Session, project_id: str) -> list[MigrationRun]:
    return list(db.scalars(select(MigrationRun).where(
        MigrationRun.project_id == project_id,
        MigrationRun.stage == AUTOPILOT_RUN_STAGE,
    ).order_by(MigrationRun.started_at.desc())).all())


def _is_stale(state: dict[str, Any]) -> bool:
    try:
        updated = datetime.fromisoformat(str(state.get("updated_at")))
    except Exception:
        return True
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - updated > STALE_AFTER


def active_autopilot_run(db: Session, project_id: str) -> dict[str, Any] | None:
    for header in _autopilot_runs(db, project_id):
        if header.status in ACTIVE_STATUSES:
            state = _load_state(db, header.id)
            if state and not _is_stale(state):
                return state
    return None


def start_autopilot_run(
    db: Session, project_id: str, source_id: str, actor: str, options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and persist a new PENDING Autopilot run (execution is a separate call)."""
    opts = normalize_options(options)
    _enforce_environment_policy(opts)
    if not db.get(MigrationProject, project_id):
        raise LookupError("Project not found")
    source = db.get(MigrationSource, source_id)
    if not source or source.project_id != project_id:
        raise LookupError("Source not found in project")
    if str(source.status or "").upper() == "DRAFT":
        raise ValueError("Save the source (+ Add Source) before starting Autopilot")
    running = active_autopilot_run(db, project_id)
    if running:
        raise RuntimeError(f"Autopilot run {running['run_id']} is already {running['status']} for this project")
    state = _new_state(project_id, source_id, actor, opts)
    state["events"].append(_event("RUN_CREATED", None, "Autopilot run queued for DEV "
                                  f"(auto_approve_dev={opts['auto_approve_dev']})."))
    _save_state(db, state)
    return autopilot_view(state)


def run_autopilot_pipeline(
    db: Session, project_id: str, source_id: str, actor: str, options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create and synchronously execute an Autopilot run (Stages 3 -> 8)."""
    started = start_autopilot_run(db, project_id, source_id, actor, options)
    return execute_autopilot_run(db, project_id, started["run_id"])


def get_autopilot_run(db: Session, project_id: str, run_id: str) -> dict[str, Any]:
    state = _load_state(db, run_id)
    if not state or state.get("project_id") != project_id:
        raise LookupError(f"Autopilot run {run_id} not found")
    return autopilot_view(state)


def latest_autopilot_run(db: Session, project_id: str) -> dict[str, Any] | None:
    for header in _autopilot_runs(db, project_id):
        state = _load_state(db, header.id)
        if state:
            return autopilot_view(state)
    return None


def resume_autopilot_run(
    db: Session, project_id: str, run_id: str, actor: str, *,
    from_stage: str | None = None, option_updates: dict[str, Any] | None = None, interrupted: bool = False,
) -> dict[str, Any]:
    """Re-queue a FAILED / NEEDS_HUMAN (or stale) run from its failed step.

    ``from_stage`` also re-runs an earlier, already completed stage and everything after it. ``interrupted``
    is for a caller that has proof the worker executing the run is gone (e.g. the server restarted).
    """
    state = _load_state(db, run_id)
    if not state or state.get("project_id") != project_id:
        raise LookupError(f"Autopilot run {run_id} not found")
    stale_active = state["status"] in ACTIVE_STATUSES and (interrupted or _is_stale(state))
    if state["status"] not in RESUMABLE_STATUSES and not stale_active:
        raise ValueError(f"Autopilot run cannot be resumed in status {state['status']}")
    other = active_autopilot_run(db, project_id)
    if other and other["run_id"] != run_id:
        raise RuntimeError(f"Autopilot run {other['run_id']} is already {other['status']} for this project")
    state["options"] = normalize_options({**(state.get("options") or {}), **(option_updates or {})})
    _enforce_environment_policy(state["options"])
    rerun = set(STAGE_KEYS[STAGE_KEYS.index(from_stage):]) if from_stage else set()
    if rerun:
        state["current_stage"] = from_stage
    for key in STAGE_KEYS:
        stage = state["stages"][key]
        if stage["status"] != STATUS_COMPLETED or key in rerun:
            stage.update({"status": STATUS_PENDING, "error": None, "fix_hint": None})
    state.update({"status": STATUS_PENDING, "needs_human": None, "error": None, "ended_at": None,
                  "resume_count": int(state.get("resume_count") or 0) + 1})
    state["events"].append(_event("RESUMED", state.get("current_stage"),
                                  f"Resumed by {actor} from {state.get('current_stage')}."))
    _save_state(db, state)
    return autopilot_view(state)


def execute_autopilot_run_isolated(project_id: str, run_id: str) -> None:
    """Background entry point: own DB session, never raises."""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        execute_autopilot_run(db, project_id, run_id)
    except Exception as exc:  # noqa: BLE001 - last-resort guard for background threads
        try:
            db.rollback()
            state = _load_state(db, run_id)
            if state:
                state.update({"status": STATUS_FAILED, "error": f"{type(exc).__name__}: {exc}", "ended_at": _now()})
                state["events"].append(_event("RUN_FAILED", state.get("current_stage"), str(exc)[:500]))
                _save_state(db, state)
        except Exception:
            pass
    finally:
        db.close()


def autopilot_view(state: dict[str, Any]) -> dict[str, Any]:
    stages = [state["stages"][key] for key in STAGE_KEYS]
    completed = sum(1 for s in stages if s["status"] == STATUS_COMPLETED)
    heal_types = {"SELF_HEALED", "HEALING", "TRANSIENT_RETRY", "HEAL_REJECTED", "HEAL_FAILED"}
    return {
        "run_id": state["run_id"],
        "project_id": state["project_id"],
        "source_id": state["source_id"],
        "environment": state["environment"],
        "status": state["status"],
        "current_stage": state.get("current_stage"),
        "progress": {"completed": completed, "total": len(stages)},
        "options": state.get("options"),
        "actor": state.get("actor"),
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
        "started_at": state.get("started_at"),
        "ended_at": state.get("ended_at"),
        "resume_count": state.get("resume_count", 0),
        "resumable": state["status"] in RESUMABLE_STATUSES,
        "needs_human": state.get("needs_human"),
        "error": state.get("error"),
        "stages": stages,
        "events": state.get("events", []),
        "self_healing_events": [e for e in state.get("events", []) if e.get("type") in heal_types],
        "parity": state.get("parity"),
        "discovered": state.get("discovered") or [],
    }


# ------------------------------------------------------------------------------------------------
# Execution
# ------------------------------------------------------------------------------------------------

def _event(event_type: str, stage: str | None, message: str, **extra: Any) -> dict[str, Any]:
    return {"type": event_type, "stage": stage, "at": _now(), "message": message, **extra}


class _Context:
    def __init__(self, db: Session, state: dict[str, Any],
                 observer: Callable[[dict[str, Any], dict[str, Any]], None] | None = None):
        self.db = db
        self._observer = observer
        self.state = state
        self.project_id: str = state["project_id"]
        self.run_id: str = state["run_id"]
        self.source_id: str = state["source_id"]
        self.actor: str = state.get("actor") or "admin"
        self.options: dict[str, Any] = normalize_options(state.get("options"))
        self.stage: str | None = None
        self._catalog: str | None = None

    # -- trace ----------------------------------------------------------------------------------
    def notify(self, event: dict[str, Any]) -> None:
        """Tell the caller (the Co-Pilot) about an event. An observer can never break the migration."""
        if self._observer is None:
            return
        try:
            self._observer(event, self.state)
        except Exception:  # noqa: BLE001
            pass

    def log(self, message: str) -> None:
        stage = self.state["stages"][self.stage]
        stage["logs"].append(f"{_now()[11:19]} {message}"[:600])
        stage["logs"] = stage["logs"][-MAX_STAGE_LOGS:]
        _save_state(self.db, self.state)

    def emit(self, event: dict[str, Any]) -> None:
        """Self-healing event sink (also used by deployment.execute_with_self_healing)."""
        evt = _event(event.get("type", "INFO"), self.stage, str(event.get("message") or ""),
                     **{k: v for k, v in event.items() if k not in {"type", "message"}})
        self.state["events"].append(evt)
        stage = self.state["stages"][self.stage] if self.stage else None
        if stage is not None:
            if evt["type"] in {"HEALING", "TRANSIENT_RETRY", "SELF_HEALED"}:
                stage["heal_events"] = int(stage.get("heal_events") or 0) + 1
            if evt["type"] in {"HEALING", "TRANSIENT_RETRY"}:
                stage["status"] = STATUS_HEALING
                self.state["status"] = STATUS_HEALING
            elif evt["type"] == "SELF_HEALED":
                stage["status"] = STATUS_RUNNING
                self.state["status"] = STATUS_RUNNING
            stage["logs"].append(f"{_now()[11:19]} [{evt['type']}] {evt['message']}"[:600])
        _save_state(self.db, self.state)
        self.notify(evt)

    # -- shared lookups -------------------------------------------------------------------------
    def source(self) -> MigrationSource:
        src = self.db.get(MigrationSource, self.source_id)
        if not src or src.project_id != self.project_id:
            raise AutopilotNeedsHuman("SOURCE_MISSING", "The selected source no longer exists. Re-add it, then start Autopilot again.")
        return src

    def objects(self, object_type: str | None = None) -> list[MigrationObject]:
        query = select(MigrationObject).where(MigrationObject.project_id == self.project_id,
                                              MigrationObject.source_id == self.source_id)
        if object_type:
            query = query.where(MigrationObject.object_type == object_type)
        return list(self.db.scalars(query).all())

    def catalog(self) -> str:
        if self._catalog:
            return self._catalog
        plan = environment_provisioning.get_dev_plan(self.db, self.project_id)
        if plan and plan.catalog_name:
            self._catalog = plan.catalog_name
        else:
            cfg = environment_provisioning.get_configuration(self.db, self.project_id)
            prefix = (cfg.catalog_prefix if cfg and cfg.catalog_prefix else "migration")
            base = f"{prefix}_dev"
            if cfg:
                try:
                    self._catalog = environment_provisioning.resolve_available_dev_catalog(
                        self.db, self.project_id, cfg, base
                    )
                except Exception:
                    self._catalog = base
            else:
                self._catalog = base
        return self._catalog

    def schema_snapshot(self) -> dict[str, Any]:
        """Compact source schema handed to the AI self-healer."""
        snapshot: dict[str, Any] = {"catalog": self.catalog(), "tables": {}}
        objs = {o.id: o for o in self.objects()}
        if not objs:
            return snapshot
        rows = self.db.scalars(select(MigrationColumn).where(
            MigrationColumn.project_id == self.project_id,
            MigrationColumn.object_id.in_(list(objs)),
        )).all()
        for col in rows:
            obj = objs.get(col.object_id)
            if not obj:
                continue
            key = f"{obj.schema_name}.{obj.object_name}"
            snapshot["tables"].setdefault(key, []).append(f"{col.column_name} {col.data_type}")
            if len(snapshot["tables"]) > 200:
                break
        return snapshot

    def remediator(self):
        return _remediator(self.options)


def _remediator(options: dict[str, Any]):
    """AI SQL healer, enabled only when the governed LLM provider is configured."""
    if not options.get("use_ai") or int(options.get("max_heal_attempts") or 0) <= 0:
        return None
    if not get_settings().llm_enabled:
        return None
    return lambda sql, error, schema: ai_remediation.heal_failed_sql(sql, error, schema)


def execute_autopilot_run(
    db: Session, project_id: str, run_id: str, *,
    observer: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Execute (or continue) a run from the first stage that is not COMPLETED.

    ``should_stop`` is checked between stages, never inside one, so a pause can't leave a half-written table.
    """
    state = _load_state(db, run_id)
    if not state or state.get("project_id") != project_id:
        raise LookupError(f"Autopilot run {run_id} not found")
    if state["status"] in {STATUS_COMPLETED}:
        return autopilot_view(state)
    ctx = _Context(db, state, observer)
    _enforce_environment_policy(ctx.options)
    state.update({"status": STATUS_RUNNING, "started_at": state.get("started_at") or _now(), "ended_at": None})
    state["events"].append(_event("RUN_STARTED", None, "Autopilot executing Stages 3 → 8 in DEV."))
    _save_state(db, state)

    for key in STAGE_KEYS:
        stage = state["stages"][key]
        if stage["status"] == STATUS_COMPLETED:
            continue
        ctx.stage = key
        state["current_stage"] = key
        if should_stop is not None and should_stop():
            return _halt(ctx, STATUS_NEEDS_HUMAN, PAUSED_CODE, "Paused at your request. Resume when you are ready.",
                         f"Paused before {stage['label']}.")
        stage.update({"status": STATUS_RUNNING, "attempts": int(stage.get("attempts") or 0) + 1,
                      "started_at": _now(), "ended_at": None, "error": None, "fix_hint": None})
        state["status"] = STATUS_RUNNING
        state["events"].append(_event("STAGE_STARTED", key, f"{stage['label']} started."))
        _save_state(db, state)
        ctx.notify(state["events"][-1])

        outcome = _run_stage(ctx, key)
        if outcome is not None:
            return outcome

        stage.update({"status": STATUS_COMPLETED, "ended_at": _now()})
        state["events"].append(_event("STAGE_COMPLETED", key, f"{stage['label']} completed."))
        _save_state(db, state)
        ctx.notify(state["events"][-1])

    state.update({"status": STATUS_COMPLETED, "ended_at": _now(), "current_stage": None})
    state["events"].append(_event("RUN_COMPLETED", None, "Autopilot completed all DEV stages with row-count parity."))
    _save_state(db, state)
    return autopilot_view(state)


def _halt(ctx: _Context, status: str, code: str, fix_hint: str, message: str) -> dict[str, Any]:
    try:
        ctx.db.rollback()
    except Exception:
        pass
    state = ctx.state
    stage = state["stages"][ctx.stage]
    stage.update({"status": status, "ended_at": _now(), "error": message[:2000], "fix_hint": fix_hint})
    stage["logs"].append(f"{_now()[11:19]} [{status}] {code}: {message[:300]}")
    state.update({"status": status, "ended_at": _now(), "error": message[:2000]})
    if status == STATUS_NEEDS_HUMAN:
        state["needs_human"] = {"stage": ctx.stage, "code": code, "fix_hint": fix_hint, "message": message[:1000]}
    state["events"].append(_event(status, ctx.stage, f"{code}: {fix_hint}", code=code))
    _save_state(ctx.db, state)
    return autopilot_view(state)


def _run_stage(ctx: _Context, key: str) -> dict[str, Any] | None:
    """Run one stage with stage-level transient backoff; returns a view when the run halts."""
    handler = STAGE_HANDLERS[key]
    transient_retries = 0
    while True:
        try:
            snapshot = ctx.schema_snapshot() if key == "DEPLOY_DEV" else None
            with deployment.autopilot_healing_context(
                remediate=ctx.remediator(), schema_snapshot=snapshot, on_event=ctx.emit,
                max_heal_attempts=ctx.options["max_heal_attempts"], sleep=_sleep,
                backoff_base=BACKOFF_BASE_SECONDS,
            ):
                summary = handler(ctx)
            ctx.state["stages"][key]["summary"] = summary
            return None
        except AutopilotNeedsHuman as exc:
            return _halt(ctx, STATUS_NEEDS_HUMAN, exc.code, exc.fix_hint, str(exc))
        except AutopilotStageFailure as exc:
            return _halt(ctx, STATUS_FAILED, exc.code, exc.fix_hint, str(exc))
        except Exception as exc:  # noqa: BLE001 - classified into the Autopilot taxonomy
            info = deployment.classify_runtime_error(exc)
            if info["kind"] == deployment.ERROR_TRANSIENT and transient_retries < MAX_STAGE_TRANSIENT_RETRIES:
                try:
                    ctx.db.rollback()
                except Exception:
                    pass
                delay = BACKOFF_BASE_SECONDS * (2 ** transient_retries)
                transient_retries += 1
                ctx.emit({"type": "TRANSIENT_RETRY", "attempt": transient_retries, "delay_seconds": delay,
                          "message": f"Stage retry {transient_retries}/{MAX_STAGE_TRANSIENT_RETRIES} in {delay:.0f}s: {info['message'][:200]}"})
                _sleep(delay)
                continue
            if info["kind"] == deployment.ERROR_HUMAN_BOUNDARY:
                return _halt(ctx, STATUS_NEEDS_HUMAN, info["code"], info["fix_hint"], str(exc))
            return _halt(ctx, STATUS_FAILED, info["code"], info["fix_hint"], str(exc))


# ------------------------------------------------------------------------------------------------
# Stage handlers
# ------------------------------------------------------------------------------------------------

def _name_matches(schema: str, name: str, pattern: str) -> bool:
    """``orders`` matches Orders / dbo.Orders / order; ``*temp*`` is a wildcard."""
    pattern = str(pattern or "").strip().strip('`"[]').lower()
    if not pattern:
        return False
    plain, full = name.lower(), f"{schema}.{name}".lower()
    if any(ch in pattern for ch in "*?"):
        return fnmatch.fnmatchcase(plain, pattern) or fnmatch.fnmatchcase(full, pattern)
    if pattern in (plain, full):
        return True
    squash = lambda value: re.sub(r"[^a-z0-9]", "", value)  # noqa: E731
    singular = lambda value: value[:-3] + "y" if value.endswith("ies") else value.removesuffix("s")  # noqa: E731
    return singular(squash(pattern)) == singular(squash(plain))


def object_in_scope(schema: str, name: str, object_filter: dict[str, Any] | None) -> bool:
    include = (object_filter or {}).get("include") or []
    exclude = (object_filter or {}).get("exclude") or []
    if any(_name_matches(schema, name, p) for p in exclude):
        return False
    return not include or any(_name_matches(schema, name, p) for p in include)


def reset_dev_design(db: Session, project_id: str, object_ids: list[str] | None = None) -> None:
    """Forget generated DEV plan rows (all, or only those of the given objects). Databricks is never touched."""
    nodes = select(MigrationMedallionNode.id).where(
        MigrationMedallionNode.project_id == project_id, MigrationMedallionNode.environment == "DEV")
    mappings = delete(MigrationMapping).where(
        MigrationMapping.project_id == project_id, MigrationMapping.environment == "DEV")
    if object_ids is not None:
        nodes = nodes.where(MigrationMedallionNode.source_object_id.in_(object_ids))
        mappings = mappings.where(MigrationMapping.object_id.in_(object_ids))
    node_ids = list(db.scalars(nodes).all())
    if node_ids:
        for model, column in ((MigrationStageArtifactVersion, MigrationStageArtifactVersion.node_id),
                              (MigrationStageArtifact, MigrationStageArtifact.node_id),
                              (MigrationMedallionEdge, MigrationMedallionEdge.from_node_id),
                              (MigrationMedallionEdge, MigrationMedallionEdge.to_node_id),
                              (MigrationMedallionNode, MigrationMedallionNode.id)):
            db.execute(delete(model).where(model.project_id == project_id, column.in_(node_ids))
                       .execution_options(synchronize_session=False))
    db.execute(mappings.execution_options(synchronize_session=False))
    db.commit()
    db.expire_all()


def remove_objects(db: Session, project_id: str, object_ids: list[str]) -> None:
    """Take discovered objects out of the project's catalog. The source database is never touched."""
    if not object_ids:
        return
    reset_dev_design(db, project_id, object_ids)
    for model in (MigrationColumn, MigrationDependency, MigrationClassification, MigrationSemanticDefinition,
                  MigrationMapping, CanonicalRecord):
        db.execute(delete(model).where(model.project_id == project_id, model.object_id.in_(object_ids))
                   .execution_options(synchronize_session=False))
    db.execute(delete(MigrationConsumer).where(
        MigrationConsumer.project_id == project_id, MigrationConsumer.producer_object_id.in_(object_ids),
    ).execution_options(synchronize_session=False))
    db.execute(delete(MigrationObject).where(
        MigrationObject.project_id == project_id, MigrationObject.id.in_(object_ids),
    ).execution_options(synchronize_session=False))
    db.commit()
    db.expire_all()


def _discover_snapshot(ctx: _Context, src: MigrationSource) -> dict[str, Any]:
    """Same routing as the Discovery page: local agent for private engines, direct adapter for cloud."""
    from app.services.demo_mock import get_demo_mock_snapshot, is_demo_user
    from app.services.source_adapters import adapter_for_source, normalize_engine
    from app.services.source_connector import connector_info, request as connector_request

    if is_demo_user(ctx.actor):
        return get_demo_mock_snapshot(src.database_name or "LogisticsMiniDemo")
    is_cloud_direct = normalize_engine(src.engine) in {"SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"}
    meta = connector_info(src.id)
    if not is_cloud_direct and meta.get("mode") == "CONNECTOR" and meta.get("status") == "ONLINE":
        ctx.log("Dispatching DISCOVER to the local migration-agent.")
        connector_request(src.id, "test")
        return connector_request(src.id, "discover")
    try:
        adapter = adapter_for_source(src)
        adapter.test_connection()
        ctx.log(f"Discovering {src.engine} catalog directly.")
        return adapter.discover_catalog()
    except Exception as direct_err:
        if not is_cloud_direct and meta.get("mode") == "CONNECTOR":
            try:
                connector_request(src.id, "test")
                return connector_request(src.id, "discover")
            except Exception as agent_err:
                raise AutopilotNeedsHuman(
                    "SOURCE_UNAVAILABLE",
                    "The local source requires migration-agent.exe to be running (and the database started). "
                    "Start it, wait for ONLINE, then click Resume Autopilot.",
                    f"Direct: {direct_err}; agent: {agent_err}",
                ) from agent_err
        raise


def _stage_discover(ctx: _Context) -> dict[str, Any]:
    src = ctx.source()
    existing = ctx.objects()
    reused = bool(existing) and not ctx.options["rediscover"]
    counts: dict[str, Any] = {}
    if reused:
        ctx.log(f"Reusing {len(existing)} discovered object(s) for {src.database_name}.")
    else:
        snapshot = _discover_snapshot(ctx, src)
        counts = dict(ingest_snapshot(ctx.db, ctx.project_id, src.id, snapshot))
        ctx.log(f"Ingested discovery snapshot: {json.dumps(counts, default=str)[:300]}")
    objects = ctx.objects()
    if not objects:
        raise AutopilotNeedsHuman(
            "NO_OBJECTS",
            "Discovery found no tables or views. Check the database/schema selection and read permissions, "
            "then click Resume Autopilot.",
        )
    if not reused:
        # Remembered before the selection is applied, so the Co-Pilot can widen it again later.
        ctx.state["discovered"] = [{"schema": o.schema_name, "name": o.object_name, "type": o.object_type}
                                   for o in objects[:2000]]
    object_filter = ctx.options.get("object_filter") or {}
    out_of_scope = [o for o in objects if not object_in_scope(o.schema_name, o.object_name, object_filter)]
    if out_of_scope:
        if len(out_of_scope) == len(objects):
            raise AutopilotNeedsHuman(
                "FILTER_MATCHED_NOTHING",
                "None of the discovered objects match your table selection. Change the selection, then try again.")
        remove_objects(ctx.db, ctx.project_id, [o.id for o in out_of_scope])
        ctx.log(f"Your table selection keeps {len(objects) - len(out_of_scope)} object(s) and leaves out {len(out_of_scope)}.")
        objects = ctx.objects()
    classified = {c.object_id for c in ctx.db.scalars(select(MigrationClassification).where(
        MigrationClassification.project_id == ctx.project_id)).all()}
    unclassified = [o.id for o in objects if o.id not in classified]
    if unclassified:
        classify_project(ctx.db, ctx.project_id, unclassified)
    prev_catalog = ctx.catalog()
    try:
        if environment_provisioning.get_configuration(ctx.db, ctx.project_id):
            existing_plan = environment_provisioning.get_dev_plan(ctx.db, ctx.project_id)
            if not existing_plan or existing_plan.status != "PROVISIONED":
                resolved_plan = environment_provisioning.create_dev_plan(ctx.db, ctx.project_id, ctx.actor)
                if resolved_plan.catalog_name:
                    ctx._catalog = resolved_plan.catalog_name
                    if resolved_plan.catalog_name != prev_catalog:
                        ctx.log(f"Auto-incremented DEV catalog to {resolved_plan.catalog_name} (base catalog already exists).")
    except Exception:
        pass
    mapped = {m.object_id for m in ctx.db.scalars(select(MigrationMapping).where(
        MigrationMapping.project_id == ctx.project_id, MigrationMapping.environment == "DEV")).all()}
    if ctx.catalog() != prev_catalog or any(o.id not in mapped for o in objects):
        create_mappings(ctx.db, ctx.project_id, "DEV", ctx.catalog())
    tables = sum(1 for o in objects if o.object_type == "TABLE")
    ctx.log(f"{len(objects)} object(s) ready ({tables} table(s)); target catalog {ctx.catalog()}.")
    return {"objects": len(objects), "tables": tables, "reused": reused, "counts": counts,
            "classified": len(unclassified), "catalog": ctx.catalog(), "left_out": len(out_of_scope)}


def _stage_plan_medallion_prompt_native(ctx: _Context) -> dict[str, Any]:
    """Parse & analyze the Migration Studio native prompt, auto-fill recommended defaults, and generate SQL."""
    explicit_prompt = str(ctx.options.get("studio_prompt") or "").strip()
    if (
        ctx.options.get("ask_studio_prompt")
        and not explicit_prompt
        and not ctx.options.get("use_default_studio_prompt")
    ):
        raise AutopilotNeedsHuman(
            "STUDIO_PROMPT_REQUIRED",
            "Choose whether to use the recommended 3-layer Medallion prompt or enter your own custom prompt for Migration Studio.",
        )
    objs = list(ctx.db.scalars(select(MigrationObject).where(
        MigrationObject.project_id == ctx.project_id,
        MigrationObject.source_id == ctx.source_id,
    )).all())
    if explicit_prompt:
        prompt_text = explicit_prompt
    else:
        existing = None if ctx.options.get("object_filter") else prompt_specification.latest(ctx.db, ctx.project_id)
        if existing and existing.get("source_id") == ctx.source_id and str(existing.get("prompt") or "").strip():
            prompt_text = str(existing["prompt"]).strip()
        else:
            names = [o.object_name for o in objs[:25]]
            if ctx.options.get("object_filter") and names:
                tstr = ", ".join(names)
                silver_views = ", ".join(f"vw_{prompt_specification._snake(n)}_clean" for n in names)
                prompt_text = (
                    f"Bronze: Ingest raw tables {tstr}.\n"
                    f"Silver: Create cleaned views {silver_views}.\n"
                    f"Gold: Build dimensional and fact summary tables for {tstr}."
                )
            else:
                src_row = ctx.db.get(MigrationSource, ctx.source_id)
                db_label = (src_row.database_name or src_row.schema_name or "source") if src_row else "source"
                eng_label = (src_row.engine or "SQL Server") if src_row else "SQL Server"
                prompt_text = (
                    f"Migrate the {eng_label} database {db_label} to Databricks DEV. "
                    "Bronze: Ingest all discovered source tables into Delta Lake with 100% schema fidelity and raw auditing. "
                    "Silver: Create cleaned and conformed views for all tables with canonical column naming, deduplication, and data quality validation; "
                    "create an idempotent daily summary MERGE loader usp_MergeDailySummary keyed by primary keys. "
                    "Gold: Construct a dimensional star schema with conformed dimension tables, line-item fact tables with dimensional foreign keys, "
                    "and monthly executive KPI aggregation marts."
                )

    spec = prompt_specification.submit(
        ctx.db, ctx.project_id, prompt_text, ctx.actor,
        source_id=ctx.source_id, object_ids=[o.id for o in objs] if objs else None,
    )
    for _ in range(3):
        if spec.get("status") != "NEEDS_USER_INPUT":
            break
        open_qs = [q for q in (spec.get("clarifications") or []) if q.get("status") == "OPEN"]
        if not open_qs:
            break
        answers = {
            q["key"]: (q.get("recommended_answer") or (q["choices"][0] if q.get("choices") else "yes"))
            for q in open_qs
        }
        spec = prompt_specification.answer_clarifications(ctx.db, ctx.project_id, spec["id"], answers, ctx.actor)
        summary_pairs = ", ".join(f"{k}={v}" for k, v in answers.items())
        ctx.emit({"type": "AUTO_APPROVED", "message": f"Auto-answered {len(answers)} prompt clarification(s) with recommended defaults ({summary_pairs[:160]})."})

    if spec.get("status") == "PENDING_PLAN_APPROVAL":
        spec = prompt_specification.approve_plan(
            ctx.db, ctx.project_id, spec["id"], ctx.actor, "APPROVED", "Auto-approved by Migration Co-Pilot"
        )
    elif spec.get("status") != "PLAN_APPROVED":
        raise AutopilotStageFailure(
            "PROMPT_PLAN_BLOCKED",
            f"Migration Studio prompt plan is in status {spec.get('status')} and could not be approved automatically. "
            "Review the prompt or clarifications in Migration Studio, then Resume.",
        )

    gen = prompt_specification.generate(ctx.db, ctx.project_id, spec["id"], ctx.actor)
    if gen.get("status") == "VALIDATING":
        prompt_specification.validate_target(ctx.db, ctx.project_id, spec["id"])
    for item in gen.get("generated") or []:
        avid = item.get("artifact_version_id")
        if avid:
            try:
                prompt_specification.review_artifact(
                    ctx.db, ctx.project_id, spec["id"], avid, "APPROVED", f"autopilot:{ctx.actor}",
                    "Auto-approved DEV artifact by Migration Co-Pilot",
                )
            except Exception:
                pass

    node_count = len(spec.get("artifacts") or [])
    generated = len(gen.get("generated") or [])
    if generated < 1:
        raise AutopilotStageFailure(
            "NO_ARTIFACTS",
            "Prompt-native generation produced no deployable artifacts. Review the prompt in Migration Studio, then Resume.",
        )
    ctx.log(f"Prompt-native plan ({spec['id']}): planned {node_count} node(s); generated {generated} artifact(s).")
    return {
        "nodes": node_count,
        "artifacts_generated": generated,
        "semantics_inferred": None,
        "semantics_auto_approved": 0,
        "remediated": 0,
        "specification_id": spec["id"],
        "prompt_native": True,
    }


def _stage_plan_medallion(ctx: _Context) -> dict[str, Any]:
    if (ctx.options.get("prompt_native") or ctx.options.get("studio_prompt")) and get_settings().prompt_native_design_enabled:
        return _stage_plan_medallion_prompt_native(ctx)
    semantics = medallion.infer_semantics_hybrid(ctx.db, ctx.project_id)
    pending = [s for s in medallion.list_semantics(ctx.db, ctx.project_id) if s.get("status") != "APPROVED"]
    auto_semantics = 0
    if pending:
        if not ctx.options["auto_approve_dev"]:
            raise AutopilotNeedsHuman(
                "SEMANTIC_APPROVAL_REQUIRED",
                f"{len(pending)} semantic definition(s) need approval in Medallion Design (auto-approve DEV is off). "
                "Approve them, then click Resume Autopilot.",
            )
        result = medallion.approve_all_semantics(ctx.db, ctx.project_id, f"autopilot:{ctx.actor}")
        auto_semantics = int(result.get("approved_count") or 0)
        ctx.emit({"type": "AUTO_APPROVED", "message": f"Auto-approved {auto_semantics} DEV semantic definition(s)."})
        still = [s for s in medallion.list_semantics(ctx.db, ctx.project_id) if s.get("status") != "APPROVED"]
        if still:
            raise AutopilotNeedsHuman(
                "SEMANTIC_APPROVAL_REQUIRED",
                f"{len(still)} semantic definition(s) could not be auto-approved: "
                + "; ".join(result.get("errors") or [])[:300] + ". Review them in Medallion Design, then Resume.",
            )
    plan = medallion.build_medallion_plan(ctx.db, ctx.project_id, environment="DEV", catalog=ctx.catalog())
    artifacts = medallion.generate_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
    generated = int(artifacts.get("generated_count", artifacts.get("generated", 0)) or 0)
    if generated < 1:
        raise AutopilotStageFailure("NO_ARTIFACTS", "Medallion generation produced no deployable artifacts. "
                                    "Review semantic roles in Medallion Design, then Resume.")
    node_count = len(plan.get("nodes") or []) if isinstance(plan.get("nodes"), list) else int(plan.get("node_count") or 0)
    ctx.log(f"Planned {node_count} medallion node(s); generated {generated} artifact(s).")
    remediated = 0
    try:
        batch = ai_remediation.run_remediation_batch(
            ctx.db, ctx.project_id, environment="DEV",
            use_ai=bool(ctx.options["use_ai"] and get_settings().llm_enabled),
            apply_valid_candidates=True, reviewer=f"autopilot:{ctx.actor}", max_objects=50,
        )
        remediated = int(batch.get("applied_count") or 0)
        if remediated:
            ctx.emit({"type": "SELF_HEALED", "message": f"Static remediation applied to {remediated} artifact(s)."})
    except Exception as exc:  # remediation is best effort; validation in APPROVE_DEV is authoritative
        ctx.log(f"Static remediation skipped: {str(exc)[:200]}")
    return {"nodes": node_count, "artifacts_generated": generated,
            "semantics_inferred": len(semantics.get("definitions") or []) if isinstance(semantics, dict) else None,
            "semantics_auto_approved": auto_semantics, "remediated": remediated}


def _prune_unready_dev_artifacts(ctx: _Context, bad_items: list[dict[str, Any]]) -> list[str]:
    """Delete ungrounded / user-input-blocked DEV artifacts so grounded objects can complete migration."""
    # The validation report identifies artifacts by version only, so resolve the artifact and node from the
    # current list, then follow the lineage: a view built on a removed object can't be deployed either.
    current = medallion.list_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
    by_version = {a["artifact_version_id"]: a for a in current}
    node_ids = {str(item.get("node_id") or (by_version.get(item.get("artifact_version_id")) or {}).get("node_id") or "")
                for item in bad_items} - {""}
    edges = [(e.from_node_id, e.to_node_id) for e in ctx.db.scalars(select(MigrationMedallionEdge).where(
        MigrationMedallionEdge.project_id == ctx.project_id, MigrationMedallionEdge.environment == "DEV")).all()]
    grew = True
    while grew:
        downstream = {to for source, to in edges if source in node_ids} - node_ids
        node_ids |= downstream
        grew = bool(downstream)
    removed = [a for a in current if a["node_id"] in node_ids]
    art_ids = [str(a["artifact_id"]) for a in removed]
    removed_fqns = [str(a["target_fqn"]) for a in removed]
    if art_ids:
        for ver in ctx.db.scalars(select(MigrationStageArtifactVersion).where(
            MigrationStageArtifactVersion.project_id == ctx.project_id,
            MigrationStageArtifactVersion.artifact_id.in_(art_ids),
        )).all():
            ctx.db.delete(ver)
        for art in ctx.db.scalars(select(MigrationStageArtifact).where(
            MigrationStageArtifact.project_id == ctx.project_id,
            MigrationStageArtifact.id.in_(art_ids),
        )).all():
            ctx.db.delete(art)
    if node_ids:
        for edge in ctx.db.scalars(select(MigrationMedallionEdge).where(
            MigrationMedallionEdge.project_id == ctx.project_id,
        )).all():
            if edge.from_node_id in node_ids or edge.to_node_id in node_ids:
                ctx.db.delete(edge)
        for node in ctx.db.scalars(select(MigrationMedallionNode).where(
            MigrationMedallionNode.project_id == ctx.project_id,
            MigrationMedallionNode.id.in_(node_ids),
        )).all():
            ctx.db.delete(node)
    if art_ids or node_ids:
        ctx.db.commit()
    return removed_fqns


def _stage_approve_dev(ctx: _Context) -> dict[str, Any]:
    pruned: list[str] = []
    skip = {t.replace("`", "").lower() for t in ctx.options["skip_targets"]}
    if skip:
        skipped = [a for a in medallion.list_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
                   if str(a["target_fqn"]).replace("`", "").lower() in skip]
        if skipped:
            pruned.extend(_prune_unready_dev_artifacts(ctx, skipped))
            ctx.log(f"Left out {len(pruned)} artifact(s) you chose to skip.")
    report = medallion.medallion_validation_report(ctx.db, ctx.project_id, environment="DEV")
    if report.get("status") != "PASSED":
        failed = report.get("failed_artifacts") or []
        if ctx.options["auto_approve_dev"] and failed:
            pruned.extend(_prune_unready_dev_artifacts(ctx, failed))
            ctx.log(
                f"Removed {len(pruned)} ungrounded/invalid DEV artifact(s) needing user input "
                f"({', '.join(pruned[:5])}); continuing with remaining grounded artifacts."
            )
            ctx.emit({
                "type": "SELF_HEALED",
                "message": f"Skipped and removed {len(failed)} ungrounded artifact(s); proceeding with grounded objects.",
            })
            report = medallion.medallion_validation_report(ctx.db, ctx.project_id, environment="DEV")
        if report.get("status") != "PASSED":
            failed = report.get("failed_artifacts") or []
            detail = "; ".join(
                f"{item.get('target_fqn', 'artifact')}: {', '.join(item.get('errors') or ['validation failed'])}"
                for item in failed[:3]
            )
            raise AutopilotNeedsHuman(
                "ARTIFACT_VALIDATION_FAILED",
                f"{report.get('failed_count', len(failed))} DEV artifact(s) still fail static validation after "
                "remediation. Fix or remediate them in Medallion Design, then click Resume Autopilot.",
                detail or None,
            )
    artifacts_now = medallion.list_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
    if not artifacts_now:
        raise AutopilotStageFailure(
            "NO_ARTIFACTS",
            "No grounded/ready DEV artifacts remain after removing ungrounded items.",
        )
    pending = [a for a in artifacts_now if a.get("review_status") != "APPROVED"]
    approved = 0
    if pending:
        if not ctx.options["auto_approve_dev"]:
            raise AutopilotNeedsHuman(
                "DEV_APPROVAL_REQUIRED",
                f"{len(pending)} validated DEV artifact(s) await review (auto-approve DEV is off). Approve them in "
                "Reviews, then click Resume Autopilot.",
            )
        result = medallion.approve_all_medallion_artifacts(
            ctx.db, ctx.project_id, environment="DEV", reviewer=f"autopilot:{ctx.actor}")
        approved = int(result.get("approved_count") or 0)
        ctx.emit({"type": "AUTO_APPROVED", "message": f"Auto-approved {approved} validated DEV artifact(s) (DEV only)."})
        remaining = [a for a in medallion.list_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
                     if a.get("review_status") != "APPROVED"]
        if remaining:
            pruned.extend(_prune_unready_dev_artifacts(ctx, remaining))
            ctx.log(
                f"Removed {len(remaining)} unapprovable DEV artifact(s); proceeding with remaining ready artifacts."
            )
            still_left = medallion.list_medallion_artifacts(ctx.db, ctx.project_id, environment="DEV")
            if not still_left:
                raise AutopilotNeedsHuman(
                    "DEV_APPROVAL_REQUIRED",
                    f"{len(remaining)} DEV artifact(s) could not be auto-approved. Review them, then Resume.",
                    "; ".join(result.get("errors") or [])[:500] or None,
                )
    return {"validated": report.get("passed_count"), "auto_approved": approved, "pruned": pruned, "environment": "DEV"}


def _stage_provision_dev(ctx: _Context) -> dict[str, Any]:
    env = environment_provisioning
    cfg = env.get_configuration(ctx.db, ctx.project_id)
    if not cfg:
        raise AutopilotNeedsHuman(
            "MISSING_SECRET",
            "No Databricks workspace is configured. Save the workspace host, SQL warehouse HTTP path and a personal "
            "access token in Environment Setup, then click Resume Autopilot.",
        )
    if not env._token(cfg):
        raise AutopilotNeedsHuman(
            "MISSING_SECRET",
            "The Databricks personal access token is missing. Register it in Environment Setup (tokens are never "
            "auto-generated), then click Resume Autopilot.",
        )
    env.test_connection(ctx.db, ctx.project_id, ctx.actor)
    ctx.log("Databricks connection verified (READY).")
    plan = env.get_dev_plan(ctx.db, ctx.project_id)
    if plan and plan.status == "PROVISIONED":
        ctx.log(f"Catalog {plan.catalog_name} already provisioned; reusing.")
        return {"catalog": plan.catalog_name, "reused": True, "executed": 0}
    if not plan or plan.status not in {"PREFLIGHT_PASSED", "APPROVED"}:
        plan = env.create_dev_plan(ctx.db, ctx.project_id, ctx.actor)
    if plan.status != "APPROVED":
        plan = env.preflight_dev_plan(ctx.db, ctx.project_id, ctx.actor)
        if not ctx.options["auto_approve_dev"]:
            raise AutopilotNeedsHuman(
                "DEV_ENVIRONMENT_APPROVAL_REQUIRED",
                f"Approve the DEV environment plan for catalog {plan.catalog_name} in Environment Setup, then Resume.",
            )
        env.approve_dev_plan(ctx.db, ctx.project_id, f"autopilot:{ctx.actor}")
        ctx.emit({"type": "AUTO_APPROVED", "message": f"Auto-approved DEV environment plan ({plan.catalog_name})."})
    result = env.provision_dev(ctx.db, ctx.project_id, ctx.actor)
    ctx._catalog = result.get("catalog_name") or ctx._catalog
    ctx.log(f"Provisioned {result.get('catalog_name')} with schemas {', '.join(result.get('schemas') or [])}.")
    return {"catalog": result.get("catalog_name"), "schemas": result.get("schemas"),
            "reused": bool(result.get("reused")), "executed": result.get("executed", 0)}


def _stage_deploy_dev(ctx: _Context) -> dict[str, Any]:
    tables = ctx.objects("TABLE")
    replace = ctx.options["replace_existing_data"]
    bronze = bronze_ingestion.verified_checkpoint(ctx.db, ctx.project_id, tables)
    if bronze:
        ctx.log("Reusing verified Bronze ingestion checkpoint.")
    else:
        ctx.log(f"Ingesting {len(tables)} table(s) into Bronze ({ctx.options['load_mode']}).")
        bronze = bronze_ingestion.run(ctx.db, ctx.project_id, actor=ctx.actor, source_id=ctx.source_id,
                                      load_mode=ctx.options["load_mode"], replace_existing_data=replace)
    if bronze.get("status") != "PASSED":
        failed = [i for i in bronze.get("results", []) if i.get("status") != "PASSED"]
        detail = "; ".join(f"{i.get('source', 'table')}: {i.get('error', 'load failed')}" for i in failed[:3])
        raise RuntimeError(f"Bronze ingestion did not fully pass: {detail or 'one or more tables failed'}")
    rows = sum(int(i.get("rows_loaded") or 0) for i in bronze.get("results", []) if i.get("status") == "PASSED")
    ctx.log(f"Bronze ready ({bronze.get('passed', len(tables))} table(s), {rows} row(s)). Deploying Silver/Gold.")
    deployed = medallion.deploy_medallion_dev(ctx.db, ctx.project_id, allow_destructive=False,
                                              replace_existing_data=replace, reuse_bronze=True,
                                              parent_run_id=ctx.run_id)
    if deployed.get("status") != "PASSED":
        raise RuntimeError(deployed.get("error") or f"DEV deployment failed at {deployed.get('failed_target')}")
    count = deployed.get("count", deployed.get("deployed_count", len(deployed.get("deployed", []) or [])))
    ctx.log(f"Deployed {count} medallion artifact(s) to DEV.")
    return {"bronze_tables": bronze.get("passed", len(tables)), "bronze_rows": rows,
            "bronze_checkpoint_reused": bool(bronze.get("checkpoint_reused")),
            "deployed_artifacts": count, "deployment_run_id": deployed.get("run_id")}


def _stage_validate_parity(ctx: _Context) -> dict[str, Any]:
    rec = deployment.run_reconciliation(ctx.db, ctx.project_id, "DEV", actor=ctx.actor)
    gate = deployment.evaluate_dev_gate(ctx.db, ctx.project_id)
    details = rec.get("details") or []
    tables = [{
        "object": d.get("object"), "target_fqn": d.get("target_fqn"), "layer": d.get("layer"),
        "source_count": d.get("source_count"), "target_count": d.get("target_count"),
        "status": d.get("status"), "error": d.get("error"),
    } for d in details]
    parity = {
        "status": rec.get("status"), "gate_status": gate.get("status"), "reconciliation_id": rec.get("reconciliation_id"),
        "passed": rec.get("passed", sum(1 for t in tables if t["status"] == "PASSED")),
        "failed": rec.get("failed", sum(1 for t in tables if t["status"] == "FAILED")),
        "checked": len(tables), "tables": tables[:300],
    }
    ctx.state["parity"] = parity
    ctx.log(f"Row-count parity: {parity['passed']}/{parity['checked']} PASSED; DEV gate {parity['gate_status']}.")
    if rec.get("status") != "PASSED" or gate.get("status") != "PASSED":
        mismatched = [t for t in tables if t["status"] != "PASSED"][:5]
        detail = "; ".join(f"{t['object']}: source={t['source_count']} target={t['target_count']}" for t in mismatched)
        raise AutopilotStageFailure(
            "ROW_COUNT_MISMATCH",
            "Source vs target row counts differ (or the DEV quality gate did not pass). Inspect DEV Deployment → "
            "Reconciliation, correct the load, then click Resume Autopilot.",
            detail or f"reconciliation={rec.get('status')}, gate={gate.get('status')}",
        )
    return {k: v for k, v in parity.items() if k != "tables"}


STAGE_HANDLERS: dict[str, Callable[[_Context], dict[str, Any]]] = {
    "DISCOVER": _stage_discover,
    "PLAN_MEDALLION": _stage_plan_medallion,
    "APPROVE_DEV": _stage_approve_dev,
    "PROVISION_DEV": _stage_provision_dev,
    "DEPLOY_DEV": _stage_deploy_dev,
    "VALIDATE_PARITY": _stage_validate_parity,
}
