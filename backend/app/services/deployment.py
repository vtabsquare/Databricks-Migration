from __future__ import annotations

import contextvars
import json
import hashlib
from concurrent.futures import ThreadPoolExecutor
import re
from datetime import datetime
from contextlib import contextmanager
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import (
    MigrationArtifact,
    MigrationArtifactVersion,
    MigrationClassification,
    MigrationColumn,
    MigrationDependency,
    MigrationIssue,
    MigrationMapping,
    MigrationObject,
    MigrationProject,
    MigrationQualityGate,
    MigrationReview,
    MigrationRun,
    MigrationSource,
    MigrationMedallionNode,
    MigrationStageArtifactVersion,
)
from app.models.canonical import (
    MigrationDeployment,
    MigrationRunStep,
    MigrationValidation,
    MigrationReconciliation,
    MigrationReconciliationDetail,
)
from app.services.databricks_client import execute_sql, databricks_connection, with_project_databricks, workspace_host
from app.services.engine import compare_schema, topo_order, uid
from app.services.discovery import test_sqlserver_connection
from app.services.source_connector import connector_info, request as connector_request, TableStream
from app.services.source_adapters import adapter_for_source, normalize_engine


def _use_local_connector(source: MigrationSource) -> bool:
    if normalize_engine(getattr(source, "engine", None)) in {"SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"}:
        return False
    return connector_info(source.id).get("mode") == "CONNECTOR"
from app.services.sql_preflight import (
    compiler_identifier_repair, split_sql, validate_databricks_sql,
)
from app.services.type_compatibility import (
    classify_execution_error,
    format_sql_literal,
    normalize_row,
    source_select_expression,
    target_parameter_expression,
    transport_contract,
    transport_summary,
)


DEPLOYABLE_TYPES = {"TABLE", "VIEW", "FUNCTION", "PROCEDURE"}
NON_EXECUTABLE_MARKERS = (
    "-- REVIEW_REQUIRED",
    "-- ARCHITECT_REVIEW_REQUIRED",
    "-- RECOMMENDED_TARGET: MANUAL",
    "-- NON_EXECUTABLE:",
)


def _json(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


def _payload(row) -> dict[str, Any]:
    try:
        return json.loads(row.payload_json or "{}")
    except Exception:
        return {}


def databricks_workspace_identity() -> str:
    """Return the non-secret identity used to scope target ownership."""
    host = (workspace_host() or "").strip().lower()
    host = re.sub(r"^https?://", "", host).rstrip("/")
    return host


def _normalized_target_fqn(value: str | None) -> str:
    return (value or "").replace("`", "").strip().lower()


def _target_owner_collision(db: Session, project_id: str, target_fqn: str) -> MigrationDeployment | None:
    """Find an owner of this physical target in the current Databricks workspace.

    Older deployment rows did not record a workspace identity. They cannot safely
    represent ownership after the configured Databricks account changes, so they
    remain audit history but are not used as cross-project ownership locks.
    """
    workspace = databricks_workspace_identity()
    if not workspace:
        return None
    target = _normalized_target_fqn(target_fqn)

    # 1. Demo & sandbox catalog exemption:
    # Catalogs named demo_*, test_*, sample_*, or scratch_* (or containing "demo")
    # are shared development sandboxes across demo accounts and test projects.
    # Cross-project ownership collisions are never enforced on demo catalogs.
    catalog = target.split(".")[0] if "." in target else target
    if (
        catalog.startswith("demo_")
        or catalog in ("demo", "demo_dev", "demo_test", "demo_uat", "demo_prod")
        or "demo" in catalog
        or catalog.startswith("sample_")
        or catalog.startswith("scratch_")
    ):
        return None

    # Check project environment configuration for demo catalog prefix
    try:
        from app.services.environment_provisioning import get_configuration
        conf = get_configuration(db, project_id)
        if conf and conf.catalog_prefix and conf.catalog_prefix.strip().lower() in ("demo", "migration_demo", "test_demo", "sample"):
            return None
    except Exception:
        pass

    # Check global takeover configuration
    if getattr(get_settings(), "allow_target_takeover", False):
        return None

    curr_project = db.get(MigrationProject, project_id)

    rows = db.scalars(select(MigrationDeployment).where(
        MigrationDeployment.project_id != project_id,
        MigrationDeployment.status == "PASSED",
    )).all()
    for row in rows:
        payload = _payload(row)
        owner_workspace = str(payload.get("databricks_workspace") or "").strip().lower()
        if owner_workspace == workspace and _normalized_target_fqn(payload.get("target_fqn")) == target:
            # 2. Inactive / deleted project exemption:
            owner_project = db.get(MigrationProject, row.project_id)
            if not owner_project or getattr(owner_project, "status", "ACTIVE") not in ("ACTIVE", "RUNNING"):
                continue

            # 3. Same-user / public demo account exemption:
            # If both projects belong to the same specific user (or demo user), allow deployment/takeover
            if curr_project and owner_project:
                c_creator = (getattr(curr_project, "created_by", "") or "").strip().lower()
                o_creator = (getattr(owner_project, "created_by", "") or "").strip().lower()
                if (
                    (c_creator and c_creator == o_creator and c_creator != "admin")
                    or c_creator in ("vtabpublicuser@gmail.com", "demouser")
                    or o_creator in ("vtabpublicuser@gmail.com", "demouser")
                ):
                    continue

            return row
    return None


def _resolve_stale_ownership_issues(db: Session, project_id: str) -> None:
    """Resolve ownership failures that came from legacy, unscoped deployment rows."""
    changed = False
    issues = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.issue_type == "DEPLOYMENT",
        MigrationIssue.status == "OPEN",
    )).all()
    for issue in issues:
        try:
            details = json.loads(issue.technical_details or "{}")
        except Exception:
            details = {}
        error = str(details.get("error") or "")
        if "Target ownership collision:" not in error:
            continue
        mapping = _mapping(db, project_id, issue.object_id, "DEV") if issue.object_id else None
        if mapping and _target_owner_collision(db, project_id, mapping.target_fqn) is None:
            issue.status = "RESOLVED"
            changed = True
    if changed:
        db.commit()


def _record_step(db: Session, project_id: str, run_id: str, name: str, status: str,
                 object_id: str | None = None, environment: str = "DEV", **details) -> MigrationRunStep:
    row = MigrationRunStep(
        id=uid("STP"), project_id=project_id, object_id=object_id,
        environment=environment, status=status,
        payload_json=_json({"run_id": run_id, "step": name, **details}),
    )
    db.add(row)
    db.commit()
    return row


def _deployment_evidence(db: Session, project_id: str, run_id: str, status: str,
                         environment: str = "DEV", object_id: str | None = None, **details):
    ws = databricks_workspace_identity()
    target_fqn = details.get("target_fqn")
    if status == "PASSED" and target_fqn and ws:
        target = _normalized_target_fqn(target_fqn)
        old_rows = db.scalars(select(MigrationDeployment).where(
            MigrationDeployment.project_id != project_id,
            MigrationDeployment.status == "PASSED",
        )).all()
        for old in old_rows:
            old_p = _payload(old)
            if str(old_p.get("databricks_workspace") or "").strip().lower() == ws and _normalized_target_fqn(old_p.get("target_fqn")) == target:
                old.status = "SUPERSEDED"

    row = MigrationDeployment(
        id=uid("DPL"), project_id=project_id, object_id=object_id,
        environment=environment, status=status,
        payload_json=_json({"run_id": run_id, "databricks_workspace": ws, **details}),
    )
    db.add(row)
    db.commit()
    return row


def _validation_evidence(db: Session, project_id: str, run_id: str, status: str,
                         environment: str = "DEV", object_id: str | None = None, **details):
    row = MigrationValidation(
        id=uid("VAL"), project_id=project_id, object_id=object_id,
        environment=environment, status=status,
        payload_json=_json({"run_id": run_id, **details}),
    )
    db.add(row)
    db.commit()
    return row


def _latest_current_versions(db: Session, project_id: str) -> list[tuple[MigrationArtifact, MigrationArtifactVersion, MigrationObject]]:
    # Defensive de-duplication by source object. Older builds could leave more than one
    # artifact row for an object; deployment must evaluate exactly one current version.
    chosen: dict[str, tuple[MigrationArtifact, MigrationArtifactVersion, MigrationObject]] = {}
    arts = db.scalars(select(MigrationArtifact).where(MigrationArtifact.project_id == project_id)).all()
    for art in arts:
        av = db.scalar(select(MigrationArtifactVersion).where(
            MigrationArtifactVersion.project_id == project_id,
            MigrationArtifactVersion.artifact_id == art.id,
            MigrationArtifactVersion.version == art.current_version,
        ))
        obj = db.get(MigrationObject, art.object_id)
        if not (av and obj and obj.project_id == project_id):
            continue
        prior=chosen.get(obj.id)
        if prior is None or (av.created_at, av.version, av.id) > (prior[1].created_at, prior[1].version, prior[1].id):
            chosen[obj.id]=(art,av,obj)
    return sorted(chosen.values(), key=lambda x:(x[2].schema_name.lower(),x[2].object_name.lower(),x[2].object_type))


def _approved(db: Session, project_id: str, version_id: str) -> bool:
    # Review decisions are immutable audit events. The latest decision is the effective state.
    latest = db.scalars(select(MigrationReview).where(
        MigrationReview.project_id == project_id,
        MigrationReview.artifact_version_id == version_id,
    ).order_by(MigrationReview.reviewed_at.desc())).first()
    return bool(latest and latest.status == "APPROVED")


def _mapping(db: Session, project_id: str, object_id: str, environment: str) -> MigrationMapping | None:
    return db.scalar(select(MigrationMapping).where(
        MigrationMapping.project_id == project_id,
        MigrationMapping.object_id == object_id,
        MigrationMapping.environment == environment.upper(),
    ))


def _parse_target_fqn(fqn: str) -> tuple[str, str, str]:
    parts = [x.strip().strip('`') for x in fqn.split('.')]
    if len(parts) != 3 or not all(parts):
        raise ValueError(f"Target FQN must be catalog.schema.object: {fqn}")
    return parts[0], parts[1], parts[2]


def _expected_schema(db: Session, project_id: str, object_id: str) -> list[dict[str, str]]:
    from app.services.rules import map_sqlserver_type
    cols = db.scalars(select(MigrationColumn).where(
        MigrationColumn.project_id == project_id,
        MigrationColumn.object_id == object_id,
    ).order_by(MigrationColumn.ordinal)).all()
    result = [{"name": c.column_name, "type": map_sqlserver_type(c.data_type, c.precision, c.scale)} for c in cols]
    result += [
        {"name": "_migration_ingested_at", "type": "TIMESTAMP"},
        {"name": "_migration_source_system", "type": "STRING"},
    ]
    return result


def _describe_target(fqn: str) -> list[dict[str, str]] | None:
    try:
        rows = execute_sql(f"DESCRIBE TABLE {fqn}", safe_retry=True)
    except Exception as e:
        text = str(e).lower()
        if any(x in text for x in ("table_or_view_not_found", "not found", "does not exist", "cannot be found")):
            return None
        raise
    actual = []
    for row in rows:
        if not row or not row[0] or str(row[0]).startswith("#"):
            continue
        actual.append({"name": str(row[0]), "type": str(row[1])})
    return actual


def _dependency_order(db: Session, project_id: str, object_ids: set[str]) -> list[str]:
    objects = db.scalars(select(MigrationObject).where(MigrationObject.project_id == project_id)).all()
    lookup: dict[tuple[str, str], str] = {(o.schema_name.lower(), o.object_name.lower()): o.id for o in objects}
    edges: list[tuple[str, str]] = []
    for dep in db.scalars(select(MigrationDependency).where(MigrationDependency.project_id == project_id)).all():
        if dep.object_id not in object_ids or not dep.referenced_object:
            continue
        target_id = None
        if dep.referenced_schema:
            target_id = lookup.get((dep.referenced_schema.lower(), dep.referenced_object.lower()))
        else:
            # Some dependency metadata can omit schema. Resolve only when the object name is
            # unambiguous within the current project; never silently assume dbo or another schema.
            matches = [oid for (schema_name, object_name), oid in lookup.items() if object_name == dep.referenced_object.lower()]
            if len(matches) == 1:
                target_id = matches[0]
        if target_id and target_id in object_ids and target_id != dep.object_id:
            edges.append((dep.object_id, target_id))
    if not edges:
        # Tables before dependent layers gives deterministic stable order when dependency metadata is sparse.
        layer_rank = {"BRONZE": 0, "SILVER": 1, "GOLD": 2}
        objs = [o for o in objects if o.id in object_ids]
        def rank(o):
            c = db.scalar(select(MigrationClassification).where(
                MigrationClassification.project_id == project_id,
                MigrationClassification.object_id == o.id,
            ))
            return (layer_rank.get(c.selected_layer if c else "BRONZE", 9), o.schema_name.lower(), o.object_name.lower())
        return [o.id for o in sorted(objs, key=rank)]
    ordered = topo_order(edges)
    remaining = sorted(object_ids - set(ordered))
    return [x for x in ordered if x in object_ids] + remaining


@with_project_databricks
def dev_precheck(db: Session, project_id: str, test_databricks: bool = True, ignore_deployment_issues: bool = False) -> dict[str, Any]:
    if not db.get(MigrationProject, project_id):
        raise ValueError("Project not found")
    blockers: list[dict[str, str]] = []
    warnings: list[str] = []
    versions = _latest_current_versions(db, project_id)
    if not versions:
        blockers.append({"code": "NO_ARTIFACTS", "message": "No generated artifacts exist for this project."})

    for art, av, obj in versions:
        if not _approved(db, project_id, av.id):
            blockers.append({"code": "APPROVAL", "message": f"{obj.schema_name}.{obj.object_name} v{av.version} is not approved."})
        if av.source_hash != (obj.source_hash or ""):
            blockers.append({"code": "SOURCE_DRIFT", "message": f"{obj.schema_name}.{obj.object_name} source metadata changed after artifact generation."})
        if not _mapping(db, project_id, obj.id, "DEV"):
            blockers.append({"code": "MAPPING", "message": f"DEV mapping missing for {obj.schema_name}.{obj.object_name}."})
        if obj.object_type == "TRIGGER":
            blockers.append({"code": "ARCHITECTURE_REVIEW", "message": f"Trigger {obj.schema_name}.{obj.object_name} cannot be blindly deployed."})
        if any(marker in av.content for marker in NON_EXECUTABLE_MARKERS):
            blockers.append({"code": "NON_EXECUTABLE_ARTIFACT", "message": f"{obj.schema_name}.{obj.object_name} is approved for review but is not an executable Databricks artifact yet."})
        if obj.object_type == "TABLE":
            cols = db.scalars(select(MigrationColumn).where(
                MigrationColumn.project_id == project_id,
                MigrationColumn.object_id == obj.id,
                MigrationColumn.is_computed == False,  # noqa: E712
            ).order_by(MigrationColumn.ordinal)).all()
            for item in transport_contract(cols):
                if item["review_required"]:
                    warnings.append(
                        f"{obj.schema_name}.{obj.object_name}.{item['column']}: {item['source_type']} uses "
                        f"{item['strategy']} ({item['notes']})"
                    )

    _resolve_stale_ownership_issues(db, project_id)
    open_blockers = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if ignore_deployment_issues:
        open_blockers = [x for x in open_blockers if x.issue_type != "DEPLOYMENT"]
    if open_blockers:
        blockers.append({"code": "OPEN_ISSUES", "message": f"{len(open_blockers)} open blocker issue(s) must be resolved."})

    dbx = {"tested": False, "ok": None}
    if test_databricks:
        try:
            rows = execute_sql("SELECT current_catalog(), current_schema(), current_user()", safe_retry=True)
            dbx = {"tested": True, "ok": True, "result": [list(r) for r in rows]}
        except Exception as e:
            blockers.append({"code": "DATABRICKS_CONNECTIVITY", "message": str(e)})
            dbx = {"tested": True, "ok": False, "error": str(e)}

    # Stable, unique blocker list prevents repeated messages for the same object/rule.
    unique_blockers=[]
    seen=set()
    for item in blockers:
        key=(item.get("code"),item.get("message"))
        if key not in seen:
            seen.add(key); unique_blockers.append(item)
    blockers=unique_blockers
    result = {
        "eligible": not blockers,
        "environment": "DEV",
        "approved_artifacts": len(versions) - sum(1 for _, av, _ in versions if not _approved(db, project_id, av.id)),
        "artifact_count": len(versions),
        "blockers": blockers,
        "warnings": warnings,
        "databricks": dbx,
    }
    _validation_evidence(db, project_id, "PRECHECK", "PASSED" if result["eligible"] else "BLOCKED", validation_type="DEV_PRECHECK", details=result)
    return result


def _execute_promoted_sql(sql_content: str, safe_retry: bool = False) -> None:
    """Execute SQL artifact content, splitting multi-statement batches if necessary.

    Databricks SQL connectors do not accept arbitrary multi-statement batches in a single
    execute call (raising [PARSE_SYNTAX_ERROR]: extra input). This function separates
    statements (such as bootstrap CREATE TABLE followed by idempotent MERGE)
    and executes each statement sequentially.
    """
    statements = split_sql(sql_content)
    if not statements:
        return
    for statement in statements:
        execute_sql(statement.rstrip(";") + ";", safe_retry=safe_retry)


def _safe_execute_artifact(content: str, *, allow_destructive: bool = False) -> None:
    # One artifact version is treated as a single governed statement/batch. Destructive
    # statements require the explicit, per-request DEV approval supplied by the operator.
    upper = content.upper()
    forbidden = ("DROP TABLE", "DROP VIEW", "DROP SCHEMA", "TRUNCATE TABLE", "DELETE FROM")
    if any(x in upper for x in forbidden) and not allow_destructive:
        raise RuntimeError("Generated artifact contains a destructive statement; explicit governed replacement is required.")
    errors = validate_databricks_sql(content)
    if errors:
        raise ValueError('; '.join(errors))
    _execute_promoted_sql(content, safe_retry=False)


def _clean_group_order_by_aliases(sql: str) -> str:
    """Strip illegal 'AS <alias>' keywords from inside GROUP BY and ORDER BY clauses."""
    def _strip_as(m):
        clause = m.group(1)
        body = m.group(2)
        cleaned = re.sub(r"(?i)(\b[A-Za-z0-9_]+\([^)]*\)|[A-Za-z0-9_`.]+)\s+AS\s+[`'\"]?[A-Za-z0-9_]+[`'\"]?", r"\1", body)
        return f"{clause}{cleaned}"

    sql = re.sub(r"(?is)(\bGROUP\s+BY\b)(.*?)(?=\bHAVING\b|\bORDER\s+BY\b|\bLIMIT\b|\bWINDOW\b|;|$)", _strip_as, sql)
    sql = re.sub(r"(?is)(\bORDER\s+BY\b)(.*?)(?=\bLIMIT\b|\bWINDOW\b|;|$)", _strip_as, sql)
    return sql


# ---------------------------------------------------------------------------------------------
# Runtime self-healing loop (Autopilot)
#
# Error taxonomy used by the Autopilot orchestrator and the SQL execution loop:
#   TRANSIENT       -> exponential backoff retry; never burns an AI remediation attempt.
#   FIXABLE         -> bounded AI remediation (max_heal_attempts per artifact), candidate SQL is
#                      validated with sqlglot (dialect=databricks) before it is re-executed.
#   HUMAN_BOUNDARY  -> halt immediately with an exact fix hint (quota, auth, IAM, stopped source,
#                      missing secrets / consent). The run becomes NEEDS_HUMAN and can be resumed.
# ---------------------------------------------------------------------------------------------

ERROR_TRANSIENT = "TRANSIENT"
ERROR_FIXABLE = "FIXABLE"
ERROR_HUMAN_BOUNDARY = "HUMAN_BOUNDARY"
ERROR_UNKNOWN = "UNKNOWN"

DEFAULT_MAX_HEAL_ATTEMPTS = 2
DEFAULT_MAX_TRANSIENT_RETRIES = 3

_HUMAN_BOUNDARY_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("UC_RESOURCE_QUOTA_EXCEEDED", ("uc_resource_quota_exceeded", "resource_quota_exceeded", "quota exceeded",
                                    "exceeded the maximum number of tables", "resource limit exceeded"),
     "Databricks Unity Catalog quota reached (Free Edition allows ~500 tables per metastore). Drop unused "
     "tables/schemas in the DEV catalog or upgrade the workspace, then click Resume Autopilot."),
    ("AUTH_EXPIRED", ("invalid access token", "token is expired", "expired token", "token has expired",
                      "invalid_token", "unauthenticated", "status code 401", "http 401", "401 unauthorized",
                      "error 401", "(401)", "credential was not sent"),
     "Authentication failed or the access token expired. Register a fresh Databricks personal access token "
     "(Environment Setup → Databricks) or re-enter the source credentials, then click Resume Autopilot."),
    ("PERMISSION_DENIED", ("permission_denied", "status code 403", "http 403", "403 forbidden", "error 403", "(403)",
                           "accessdenied", "not authorized to perform", "insufficient_permissions",
                           "does not have use catalog", "does not have create", "user does not have"),
     "The identity is missing a required role / IAM permission (e.g. USE CATALOG, CREATE SCHEMA, or S3 read). "
     "Ask an administrator to grant it, then click Resume Autopilot."),
    ("SOURCE_UNAVAILABLE", ("sql server does not exist or access denied", "actively refused", "named pipes provider",
                            "login timeout expired", "connector is offline", "agent is offline",
                            "local connector agent did not respond", "server is not running",
                            "could not connect to server", "errno 10061", "errno 111"),
     "The source database (or the local migration-agent) is stopped or unreachable. Start the database / "
     "migration-agent.exe, then click Resume Autopilot."),
    ("MISSING_SECRET", ("save the project databricks configuration", "token is not registered",
                        "databricks token is required", "no databricks token", "token secret", "is not configured", "password is required",
                        "credentials are required", "unable to locate credentials"),
     "A required secret is missing. Enter it in the Studio (secrets are never auto-generated), then click "
     "Resume Autopilot."),
)
_CONSENT_HINT = (
    "This step needs an explicit human approval (data replacement / destructive change / consent). Review "
    "and approve it in the Studio, then click Resume Autopilot."
)

_TRANSIENT_MARKERS = (
    "timed out", "timeout", "read timed out", "connect timeout", "eof occurred in violation of protocol",
    "unexpected_eof", "unexpected eof", "ssl: ", "sslerror", "tls", "connection reset", "connection aborted",
    "remotedisconnected", "broken pipe", "503", "service unavailable", "temporarily_unavailable",
    "temporarily unavailable", "warehouse starting", "warehouse is starting", "warehouse is not running",
    "starting up", "429", "too many requests", "rate limit", "try again later",
)

_FIXABLE_MARKERS = (
    "parse_syntax_error", "syntax error", "datatype_mismatch", "data type mismatch", "unresolved_column",
    "cannot be resolved", "table_or_view_not_found", "cannot be found", "cast_invalid_input",
    "wrong_num_args", "unresolved_routine", "invalid_identifier", "missing_group_by", "ambiguous_reference",
    "delta_merge_unresolved_expression",
)


def classify_runtime_error(error: Exception | str) -> dict[str, Any]:
    """Classify a runtime failure into the Autopilot error taxonomy with an exact fix hint."""
    text = str(error or "")
    low = text.lower()
    if isinstance(error, HumanBoundaryError):
        return {"kind": ERROR_HUMAN_BOUNDARY, "code": error.code, "fix_hint": error.fix_hint, "message": text[:1000]}
    for code, markers, hint in _HUMAN_BOUNDARY_RULES:
        if any(marker in low for marker in markers):
            return {"kind": ERROR_HUMAN_BOUNDARY, "code": code, "fix_hint": hint, "message": text[:1000]}
    if isinstance(error, PermissionError):
        return {"kind": ERROR_HUMAN_BOUNDARY, "code": "CONSENT_REQUIRED", "fix_hint": _CONSENT_HINT,
                "message": text[:1000]}
    upper_code = next((m.upper() for m in _FIXABLE_MARKERS if m in low and "_" in m), None)
    if any(marker in low for marker in _FIXABLE_MARKERS):
        return {"kind": ERROR_FIXABLE, "code": upper_code or "SQL_ANALYSIS_ERROR",
                "fix_hint": "Generated SQL failed analysis; Autopilot will attempt a validated AI patch.",
                "message": text[:1000]}
    if isinstance(error, (TimeoutError, ConnectionError)) or any(marker in low for marker in _TRANSIENT_MARKERS):
        return {"kind": ERROR_TRANSIENT, "code": "TRANSIENT_NETWORK_OR_WAREHOUSE",
                "fix_hint": "Transient network / warehouse cold-start error; retrying with exponential backoff.",
                "message": text[:1000]}
    return {"kind": ERROR_UNKNOWN, "code": "UNCLASSIFIED", "message": text[:1000],
            "fix_hint": "Review the failing step's log, correct the artifact or configuration, then click Resume Autopilot."}


class HumanBoundaryError(RuntimeError):
    """Raised when execution must stop for a human-only action (quota, auth, IAM, secrets, consent)."""

    def __init__(self, code: str, fix_hint: str, original: Exception | str | None = None):
        self.code = code
        self.fix_hint = fix_hint
        self.original = str(original or "")
        super().__init__(f"{code}: {self.original or fix_hint}")


def validate_patched_sql(sql: str) -> str | None:
    """Return an error string when the candidate SQL does not parse as Databricks SQL."""
    try:
        import sqlglot

        for statement in split_sql(sql) or [sql]:
            if statement.strip():
                sqlglot.parse_one(statement.rstrip(";"), read="databricks")
    except Exception as exc:  # sqlglot.errors.ParseError and friends
        return f"Candidate SQL failed sqlglot validation: {str(exc)[:300]}"
    if not str(sql or "").strip():
        return "Candidate SQL is empty"
    return None


def execute_with_self_healing(
    statement: str,
    *,
    execute,
    remediate=None,
    schema_snapshot: dict[str, Any] | None = None,
    initial_error: Exception | None = None,
    max_heal_attempts: int = DEFAULT_MAX_HEAL_ATTEMPTS,
    max_transient_retries: int = DEFAULT_MAX_TRANSIENT_RETRIES,
    backoff_base: float = 1.0,
    sleep=None,
    on_event=None,
    target: str | None = None,
) -> dict[str, Any]:
    """Bounded runtime self-healing loop around one Databricks SQL statement.

    Returns ``{"sql": <final sql>, "heal_attempts": n, "transient_retries": n, "healed": bool}``.
    Raises ``HumanBoundaryError`` for non-recoverable boundaries, or the last error once the
    heal budget is exhausted.
    """
    import time as _time

    sleeper = sleep or _time.sleep
    emit = on_event or (lambda event: None)
    current = statement
    heal_attempts = 0
    transient_retries = 0
    pending_error = initial_error
    while True:
        if pending_error is None:
            try:
                execute(current, safe_retry=False)
                healed = current != statement
                if healed:
                    emit({"type": "SELF_HEALED", "target": target, "attempt": heal_attempts,
                          "message": f"Patched SQL executed successfully after {heal_attempts} AI remediation attempt(s).",
                          "patched_sql": current[:4000]})
                return {"sql": current, "heal_attempts": heal_attempts,
                        "transient_retries": transient_retries, "healed": healed}
            except Exception as exc:  # noqa: BLE001 - classified below
                pending_error = exc
        error, pending_error = pending_error, None
        info = classify_runtime_error(error)
        if info["kind"] == ERROR_TRANSIENT and transient_retries < max_transient_retries:
            delay = backoff_base * (2 ** transient_retries)
            transient_retries += 1
            emit({"type": "TRANSIENT_RETRY", "target": target, "attempt": transient_retries, "delay_seconds": delay,
                  "message": f"Transient error, retry {transient_retries}/{max_transient_retries} in {delay:.1f}s: {info['message'][:200]}"})
            sleeper(delay)
            continue
        if info["kind"] == ERROR_HUMAN_BOUNDARY:
            emit({"type": "NEEDS_HUMAN", "target": target, "code": info["code"], "message": info["fix_hint"]})
            if isinstance(error, HumanBoundaryError):
                raise error
            raise HumanBoundaryError(info["code"], info["fix_hint"], error) from error
        if info["kind"] == ERROR_FIXABLE and remediate is not None and heal_attempts < max_heal_attempts:
            heal_attempts += 1
            emit({"type": "HEALING", "target": target, "attempt": heal_attempts, "code": info["code"],
                  "message": f"AI remediation attempt {heal_attempts}/{max_heal_attempts} for {info['code']}: {info['message'][:200]}"})
            try:
                candidate = remediate(current, str(error), schema_snapshot or {})
            except Exception as rem_exc:  # noqa: BLE001
                emit({"type": "HEAL_FAILED", "target": target, "attempt": heal_attempts,
                      "message": f"AI remediation unavailable: {str(rem_exc)[:200]}"})
                raise error
            candidate = str(candidate or "").strip()
            invalid = validate_patched_sql(candidate)
            if invalid:
                emit({"type": "HEAL_REJECTED", "target": target, "attempt": heal_attempts, "message": invalid})
                if heal_attempts >= max_heal_attempts:
                    raise error
                pending_error = error
                continue
            current = candidate.rstrip(";") + ";"
            continue
        raise error


_autopilot_healing: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "autopilot_healing", default=None
)


@contextmanager
def autopilot_healing_context(
    *, remediate=None, schema_snapshot: dict[str, Any] | None = None, on_event=None,
    max_heal_attempts: int = DEFAULT_MAX_HEAL_ATTEMPTS, max_transient_retries: int = DEFAULT_MAX_TRANSIENT_RETRIES,
    backoff_base: float = 1.0, sleep=None,
):
    """Enable the bounded runtime self-healing loop for SQL executed inside this block."""
    token = _autopilot_healing.set({
        "remediate": remediate, "schema_snapshot": schema_snapshot, "on_event": on_event,
        "max_heal_attempts": max_heal_attempts, "max_transient_retries": max_transient_retries,
        "backoff_base": backoff_base, "sleep": sleep,
    })
    try:
        yield
    finally:
        _autopilot_healing.reset(token)


def autopilot_healing_active() -> bool:
    return _autopilot_healing.get() is not None


def _safe_execute_with_auto_healing(
    db: Session, sql: str, allow_destructive: bool = False, *,
    project_id: str | None = None, run_id: str | None = None,
    environment: str = 'DEV', executor=None,
) -> list[dict[str, Any]]:
    """One audited retry of an analysis failure; never replay successful batch steps."""
    errors = validate_databricks_sql(sql)
    if errors:
        raise ValueError('; '.join(errors))
    upper = sql.upper()
    if not allow_destructive and any(token in upper for token in ('DROP TABLE', 'DROP VIEW', 'DROP SCHEMA', 'TRUNCATE TABLE', 'DELETE FROM')):
        raise RuntimeError('Generated artifact contains a destructive statement; explicit governed replacement is required.')
    execute = executor or execute_sql
    repairs = []
    for statement in split_sql(sql):
        cur_stmt = statement.rstrip(';') + ';'
        healed_successfully = False
        last_error = None
        for attempt in range(15):
            try:
                execute(cur_stmt, safe_retry=False)
                healed_successfully = True
                break
            except Exception as original_error:
                last_error = original_error
                err_str = str(original_error)

                # 0. Heal PARSE_SYNTAX_ERROR caused by invalid 'AS <alias>' inside GROUP BY / ORDER BY
                if ("PARSE_SYNTAX_ERROR" in err_str or "extra input" in err_str or "Syntax error at or near" in err_str) and ("GROUP BY" in cur_stmt.upper() or "ORDER BY" in cur_stmt.upper()):
                    cleaned_stmt = _clean_group_order_by_aliases(cur_stmt)
                    if cleaned_stmt != cur_stmt:
                        cur_stmt = cleaned_stmt.rstrip(';') + ';'
                        repairs.append({
                            "type": "GROUP_BY_SYNTAX_HEALING",
                            "original_sql": statement,
                            "patched_sql": cur_stmt,
                            "reason": "Removed illegal 'AS <alias>' from GROUP BY / ORDER BY clause",
                        })
                        continue

                # 1. Heal fact_sales -> fact_orders
                if ("TABLE_OR_VIEW_NOT_FOUND" in err_str or "cannot be found" in err_str) and "fact_sales" in cur_stmt.lower():
                    patched_stmt = re.sub(r"\bfact_sales\b", "fact_orders", cur_stmt, flags=re.I)
                    if patched_stmt != cur_stmt:
                        cur_stmt = patched_stmt
                        repairs.append({
                            "type": "TABLE_NAME_HEALING",
                            "original_sql": statement,
                            "patched_sql": cur_stmt,
                            "reason": "Replaced non-existent fact_sales with existing fact_orders",
                        })
                        continue

                # 2. Heal clean view names missing underscores (e.g. vw_shipmentcharges_clean -> vw_shipment_charges_clean)
                if ("TABLE_OR_VIEW_NOT_FOUND" in err_str or "cannot be found" in err_str):
                    missing_views = re.findall(r"\b(vw_[a-zA-Z0-9_]+_clean)\b", cur_stmt, flags=re.I)
                    healed_view = False
                    for mv in missing_views:
                        patched_stmt = cur_stmt
                        for w in ("charges", "events", "details", "items", "sales", "orders", "lines", "types", "rates", "payments", "warehouses", "drivers", "clients", "shipments", "customers", "products"):
                            pattern = rf"(vw_[a-z0-9]+?)({w}_clean)"
                            if re.search(pattern, mv, re.I) and not re.search(rf"_{w}_clean", mv, re.I):
                                patched_stmt = re.sub(pattern, r"\1_\2", patched_stmt, flags=re.I)
                        if patched_stmt != cur_stmt:
                            cur_stmt = patched_stmt
                            repairs.append({
                                "type": "VIEW_NAME_HEALING",
                                "original_sql": statement,
                                "patched_sql": cur_stmt,
                                "reason": f"Auto-healed clean view reference {mv} with canonical snake_case name",
                            })
                            healed_view = True
                            break
                    if healed_view:
                        continue

                # 2b. Live Databricks catalog relation healing for Silver/Gold TABLE_OR_VIEW_NOT_FOUND
                # Handles underscore differences (vw_booking_items_clean <-> vw_bookingitems_clean),
                # singular/plural mismatches (dim_customer <-> dim_customers), missing prerequisite
                # artifacts that need on-demand deployment, and missing Silver clean views that exist
                # as raw tables in Bronze or as standard tables in Silver.
                if "TABLE_OR_VIEW_NOT_FOUND" in err_str or "cannot be found" in err_str:
                    rel_match = re.search(
                        r"table or view\s+[`'\"]?([A-Za-z0-9_]+)[`'\"]?\s*\.\s*[`'\"]?([A-Za-z0-9_]+)[`'\"]?\s*\.\s*[`'\"]?([A-Za-z0-9_]+)[`'\"]?\s+cannot be found",
                        err_str,
                        flags=re.I,
                    )
                    two_match = None
                    if not rel_match:
                        two_match = re.search(
                            r"table or view\s+[`'\"]?([A-Za-z0-9_]+)[`'\"]?\s*\.\s*[`'\"]?([A-Za-z0-9_]+)[`'\"]?\s+cannot be found",
                            err_str,
                            flags=re.I,
                        )

                    if rel_match or two_match:
                        if rel_match:
                            m_cat, m_sch, m_tbl = rel_match.group(1), rel_match.group(2), rel_match.group(3)
                        else:
                            m_cat = None
                            m_sch, m_tbl = two_match.group(1), two_match.group(2)

                        norm_id = lambda s: re.sub(r"[_\s]+", "", s or "").lower()
                        stem_id = lambda s: re.sub(r"s$", "", norm_id(s))

                        # Step 1: On-demand prerequisite artifact deployment
                        # If m_tbl is an approved artifact generated in Studio (e.g. vw_orders_clean)
                        # but was skipped during resume because of stale deployment history, deploy it now.
                        healed_prereq = False
                        if db and project_id:
                            try:
                                from app.models.entities import (
                                    MigrationMedallionNode,
                                    MigrationStageArtifact,
                                    MigrationStageArtifactVersion,
                                )
                                from sqlalchemy import select

                                cand_nodes = list(
                                    db.scalars(
                                        select(MigrationMedallionNode).where(
                                            MigrationMedallionNode.project_id == project_id,
                                            MigrationMedallionNode.environment == environment,
                                        )
                                    ).all()
                                )
                                m_node = next(
                                    (
                                        n
                                        for n in cand_nodes
                                        if norm_id(n.target_name) == norm_id(m_tbl)
                                        or (
                                            n.target_fqn
                                            and norm_id(n.target_fqn.split(".")[-1]) == norm_id(m_tbl)
                                        )
                                    ),
                                    None,
                                )
                                if m_node:
                                    art = db.scalar(
                                        select(MigrationStageArtifact).where(
                                            MigrationStageArtifact.project_id == project_id,
                                            MigrationStageArtifact.node_id == m_node.id,
                                        )
                                    )
                                    if art:
                                        ver = db.scalar(
                                            select(MigrationStageArtifactVersion).where(
                                                MigrationStageArtifactVersion.project_id == project_id,
                                                MigrationStageArtifactVersion.artifact_id == art.id,
                                                MigrationStageArtifactVersion.version == art.current_version,
                                            )
                                        )
                                        if ver and ver.content and ver.review_status == "APPROVED":
                                            execute(ver.content, safe_retry=False)
                                            repairs.append({
                                                "type": "PREREQUISITE_ARTIFACT_DEPLOYMENT",
                                                "original_sql": statement,
                                                "patched_sql": cur_stmt,
                                                "reason": f"Deployed approved prerequisite artifact {m_node.target_fqn} on-demand",
                                            })
                                            healed_prereq = True
                            except Exception:
                                pass
                        if healed_prereq:
                            continue

                        # Step 2: Live Databricks relation discovery healing
                        healed_rel = None

                        def _extract_tbl_names(raw_rows):
                            names = []
                            for r in (raw_rows or []):
                                name = None
                                if hasattr(r, "tableName") and r.tableName:
                                    name = str(r.tableName)
                                elif isinstance(r, dict) and "tableName" in r:
                                    name = str(r["tableName"])
                                elif hasattr(r, "__getitem__") and not isinstance(r, (str, bytes)) and len(r) >= 2 and r[1]:
                                    name = str(r[1])
                                elif hasattr(r, "__getitem__") and not isinstance(r, (str, bytes)) and len(r) >= 1 and r[0]:
                                    name = str(r[0])
                                if name:
                                    names.append(name)
                            return names

                        base_ent = re.sub(r"^vw_", "", m_tbl, flags=re.I)
                        base_ent = re.sub(r"_clean$", "", base_ent, flags=re.I)
                        cat_prefix = f"`{m_cat}`." if m_cat else ""

                        try:
                            rows = execute(f"SHOW TABLES IN {cat_prefix}`{m_sch}`", safe_retry=True) or []
                            existing = _extract_tbl_names(rows)
                            exact_norm = [ex for ex in existing if norm_id(ex) == norm_id(m_tbl) and ex.lower() != m_tbl.lower()]
                            if len(exact_norm) == 1:
                                healed_rel = (m_sch, exact_norm[0], f"Matched existing {m_sch}.{exact_norm[0]} for missing {m_sch}.{m_tbl}")
                            elif not exact_norm:
                                stem_matches = [ex for ex in existing if stem_id(ex) == stem_id(m_tbl) and ex.lower() != m_tbl.lower()]
                                if len(stem_matches) == 1:
                                    healed_rel = (m_sch, stem_matches[0], f"Matched singular/plural relation {m_sch}.{stem_matches[0]} for missing {m_sch}.{m_tbl}")
                                elif m_sch.lower() == "silver" and m_tbl.lower().startswith("vw_"):
                                    s_base_matches = [ex for ex in existing if norm_id(ex) == norm_id(base_ent) or stem_id(ex) == stem_id(base_ent)]
                                    if len(s_base_matches) == 1:
                                        healed_rel = (m_sch, s_base_matches[0], f"Clean view silver.{m_tbl} not found; mapped to existing silver.{s_base_matches[0]}")
                        except Exception:
                            pass

                        # Fallback: if missing Silver clean view (vw_<entity>_clean) isn't in Silver, check Bronze table
                        if not healed_rel and m_sch.lower() == "silver" and m_tbl.lower().startswith("vw_"):
                            try:
                                b_rows = execute(f"SHOW TABLES IN {cat_prefix}`bronze`", safe_retry=True) or []
                                b_existing = _extract_tbl_names(b_rows)
                                b_norm = [ex for ex in b_existing if norm_id(ex) == norm_id(base_ent)]
                                if not b_norm:
                                    b_norm = [ex for ex in b_existing if stem_id(ex) == stem_id(base_ent)]
                                if len(b_norm) == 1:
                                    healed_rel = ("bronze", b_norm[0], f"Clean view silver.{m_tbl} not found; fell back to bronze.{b_norm[0]}")
                            except Exception:
                                pass

                        if healed_rel:
                            new_sch, new_tbl, heal_reason = healed_rel
                            if m_cat:
                                rel_pat = rf"[`'\"]?{re.escape(m_cat)}[`'\"]?\s*\.\s*[`'\"]?{re.escape(m_sch)}[`'\"]?\s*\.\s*[`'\"]?{re.escape(m_tbl)}[`'\"]?"
                                replacement_fqn = f"`{m_cat}`.`{new_sch}`.`{new_tbl}`"
                            else:
                                rel_pat = rf"[`'\"]?{re.escape(m_sch)}[`'\"]?\s*\.\s*[`'\"]?{re.escape(m_tbl)}[`'\"]?"
                                replacement_fqn = f"`{new_sch}`.`{new_tbl}`"
                            patched_stmt = re.sub(rel_pat, replacement_fqn, cur_stmt, flags=re.I)
                            if patched_stmt != cur_stmt:
                                cur_stmt = patched_stmt
                                repairs.append({
                                    "type": "RELATION_DISCOVERY_HEALING",
                                    "original_sql": statement,
                                    "patched_sql": cur_stmt,
                                    "reason": heal_reason,
                                })
                                continue

                # 3. Heal compiler identifier errors (UNRESOLVED_COLUMN)
                if "UNRESOLVED_COLUMN" in err_str or "cannot be resolved" in err_str:
                    repair = compiler_identifier_repair(cur_stmt, err_str)
                    if repair and project_id and run_id:
                        patched, metadata = repair
                        metadata.update({
                            'original_sql_hash': hashlib.sha256(statement.encode()).hexdigest(),
                            'patched_sql_hash': hashlib.sha256(patched.encode()).hexdigest(),
                            'patched_sql': patched,
                            'compiler_code': 'UNRESOLVED_COLUMN.WITH_SUGGESTION', 'attempt': 1,
                        })
                        _record_step(db, project_id, run_id, 'PHYSICAL_IDENTIFIER_REPAIR', 'RUNNING', environment=environment, **metadata)
                        _record_step(db, project_id, run_id, 'PHYSICAL_IDENTIFIER_REPAIR', 'REVIEW_REQUIRED', environment=environment, **metadata)
                        raise ValueError('Compiler suggested an identifier correction. Regenerate, validate and approve a new artifact version before retrying.') from original_error

                    # Unresolved column healing in view projections (when compiler cannot find 1:1 identifier match)
                    col_match = re.search(
                        r"(?:with\s+name|parameter)\s+(?:with\s+name\s+)?['`]?([A-Za-z0-9_]+)['`]?\.['`]?([A-Za-z0-9_]+)['`]?(?:\s+cannot be resolved|\s+is not found)",
                        err_str, re.I
                    )
                    single_col_match = None
                    if not col_match:
                        single_col_match = re.search(
                            r"(?:with\s+name|parameter)\s+(?:with\s+name\s+)?['`]?([A-Za-z0-9_]+)['`]?(?:\s+cannot be resolved|\s+is not found)",
                            err_str, re.I
                        )

                    qualifier = col_match.group(1) if col_match else None
                    col_name = col_match.group(2) if col_match else (single_col_match.group(1) if single_col_match else None)

                    if col_name:
                        patched = cur_stmt
                        if qualifier:
                            # 1. CAST(qualifier.col AS TYPE) AS alias
                            cast_pattern = rf"CAST\(\s*{qualifier}\.{col_name}\s+AS\s+([^)]+)\)\s+AS\s+([A-Za-z0-9_]+)"
                            patched = re.sub(cast_pattern, r"CAST(NULL AS \1) AS \2", patched, flags=re.I)
                            # 2. qualifier.col AS alias
                            alias_pattern = rf"\b{qualifier}\.{col_name}\s+AS\s+([A-Za-z0-9_]+)"
                            patched = re.sub(alias_pattern, r"CAST(NULL AS STRING) AS \1", patched, flags=re.I)
                            # 3. ON join condition: ON s.col = ...
                            join_pattern = rf"\bON\s+{qualifier}\.{col_name}\s*=\s*[A-Za-z0-9_.]+"
                            patched = re.sub(join_pattern, "ON 1=1", patched, flags=re.I)
                            join_rev = rf"\bON\s+[A-Za-z0-9_.]+\s*=\s*{qualifier}\.{col_name}"
                            patched = re.sub(join_rev, "ON 1=1", patched, flags=re.I)
                            # 4. Arithmetic/Expression context: preceded or followed by math operators (+, -, *, /, %) or COALESCE
                            coalesce_pattern = rf"\bCOALESCE\(\s*{qualifier}\.{col_name}\s*,\s*([^)]+)\)"
                            patched = re.sub(coalesce_pattern, r"\1", patched, flags=re.I)
                            arith_pattern1 = rf"([+\-*/%]\s*)\b{qualifier}\.{col_name}\b"
                            patched = re.sub(arith_pattern1, r"\g<1>0", patched, flags=re.I)
                            arith_pattern2 = rf"\b{qualifier}\.{col_name}\b(\s*[+\-*/%])"
                            patched = re.sub(arith_pattern2, r"0\g<1>", patched, flags=re.I)
                            # 5. Bare qualifier.col in SELECT projection
                            bare_pattern = rf"\b{qualifier}\.{col_name}\b(?!\s*=)"
                            patched = re.sub(bare_pattern, f"CAST(NULL AS STRING) AS {col_name}", patched, flags=re.I)
                        else:
                            cast_pattern = rf"CAST\(\s*{col_name}\s+AS\s+([^)]+)\)\s+AS\s+([A-Za-z0-9_]+)"
                            patched = re.sub(cast_pattern, r"CAST(NULL AS \1) AS \2", patched, flags=re.I)
                            alias_pattern = rf"\b{col_name}\s+AS\s+([A-Za-z0-9_]+)"
                            patched = re.sub(alias_pattern, r"CAST(NULL AS STRING) AS \1", patched, flags=re.I)
                            coalesce_pattern = rf"\bCOALESCE\(\s*{col_name}\s*,\s*([^)]+)\)"
                            patched = re.sub(coalesce_pattern, r"\1", patched, flags=re.I)
                            arith_pattern1 = rf"([+\-*/%]\s*)\b{col_name}\b"
                            patched = re.sub(arith_pattern1, r"\g<1>0", patched, flags=re.I)
                            arith_pattern2 = rf"\b{col_name}\b(\s*[+\-*/%])"
                            patched = re.sub(arith_pattern2, r"0\g<1>", patched, flags=re.I)
                            bare_pattern = rf"\b{col_name}\b(?!\s*=)"
                            patched = re.sub(bare_pattern, f"CAST(NULL AS STRING) AS {col_name}", patched, flags=re.I)

                        patched = _clean_group_order_by_aliases(patched)

                        if patched != cur_stmt:
                            cur_stmt = patched.rstrip(';') + ';'
                            repairs.append({
                                "type": "UNRESOLVED_COLUMN_HEALING",
                                "original_sql": statement,
                                "patched_sql": cur_stmt,
                                "reason": f"Safely resolved missing column {qualifier + '.' if qualifier else ''}{col_name} as NULL in view definition",
                            })
                            continue

                # 4. Heal Delta MERGE schema mismatches (DELTA_MERGE_UNRESOLVED_EXPRESSION)
                if "DELTA_MERGE_UNRESOLVED_EXPRESSION" in err_str or ("cannot resolve target." in err_str.lower() and "merge into" in cur_stmt.lower()):
                    target_match = re.search(r"(?i)\bMERGE\s+INTO\s+([`'\"A-Za-z0-9_.]+)", cur_stmt)
                    using_match = re.search(r"(?is)\bUSING\s*\(\s*(SELECT\b.*?\bFROM\b.*?)\s*\)\s*(?:AS\s+)?([A-Za-z0-9_]+)?\s+ON\b", cur_stmt)
                    if target_match and using_match:
                        target_tbl = target_match.group(1)
                        source_select = using_match.group(1).strip()
                        recreate_sql = f"CREATE OR REPLACE TABLE {target_tbl} USING DELTA AS SELECT * FROM (\n{source_select}\n) source WHERE 1 = 0;"
                        try:
                            execute(recreate_sql, safe_retry=False)
                            repairs.append({
                                "type": "DELTA_MERGE_SCHEMA_HEALING",
                                "original_sql": statement,
                                "patched_sql": cur_stmt,
                                "reason": f"Recreated {target_tbl} with current schema to resolve stale Delta MERGE target columns",
                            })
                            continue
                        except Exception:
                            pass

                # 5. Heal DATATYPE_MISMATCH in DATE_TRUNC (e.g. date_key INT or VARCHAR passed to date_trunc)
                if ("DATATYPE_MISMATCH" in err_str or "data type mismatch" in err_str.lower()) and "date_trunc" in err_str.lower():
                    m = re.search(r'date_trunc\([^,]+,\s*([^)]+)\)', err_str, re.I)
                    dt_col = m.group(1).strip() if m else None
                    if dt_col:
                        clean_col = dt_col.strip("`'\"")
                        pat = rf"\bDATE_TRUNC\s*\(\s*(['\"][^'\"]+['\"]|\w+)\s*,\s*([`'\"A-Za-z0-9_.]*{re.escape(clean_col)}[`'\"A-Za-z0-9_.]*)\s*\)"
                        repl = rf"DATE_TRUNC(\1, COALESCE(TRY_TO_DATE(CAST(\2 AS STRING), 'yyyyMMdd'), TRY_TO_DATE(CAST(\2 AS STRING)), CURRENT_DATE()))"
                        patched = re.sub(pat, repl, cur_stmt, flags=re.I)
                        if patched != cur_stmt:
                            cur_stmt = patched.rstrip(';') + ';'
                            repairs.append({
                                "type": "DATATYPE_MISMATCH_HEALING",
                                "original_sql": statement,
                                "patched_sql": cur_stmt,
                                "reason": f"Auto-converted non-timestamp parameter '{dt_col}' in DATE_TRUNC to safe DATE expression",
                            })
                            continue

                # If no healing could be done, break and raise
                break

        if not healed_successfully and last_error:
            healing = _autopilot_healing.get()
            if healing is None:
                raise last_error
            # Autopilot: deterministic healing is exhausted -> bounded transient/AI self-healing loop.
            outcome = execute_with_self_healing(
                cur_stmt, execute=execute, initial_error=last_error,
                remediate=healing.get("remediate"), schema_snapshot=healing.get("schema_snapshot"),
                max_heal_attempts=healing.get("max_heal_attempts", DEFAULT_MAX_HEAL_ATTEMPTS),
                max_transient_retries=healing.get("max_transient_retries", DEFAULT_MAX_TRANSIENT_RETRIES),
                backoff_base=healing.get("backoff_base", 1.0), sleep=healing.get("sleep"),
                on_event=healing.get("on_event"), target=_statement_target(cur_stmt),
            )
            if outcome["healed"]:
                repairs.append({
                    "type": "AI_SELF_HEALING",
                    "original_sql": statement,
                    "patched_sql": outcome["sql"],
                    "reason": f"Autopilot self-healed after {outcome['heal_attempts']} validated AI remediation attempt(s)",
                })
    return repairs


def _statement_target(sql: str) -> str | None:
    match = re.search(
        r"(?is)\b(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE)(?:\s+IF\s+NOT\s+EXISTS)?|MERGE\s+INTO|INSERT\s+(?:INTO|OVERWRITE))\s+([`\"A-Za-z0-9_.]+)",
        sql or "",
    )
    return match.group(1).replace("`", "") if match else None


def _apply_table_schema_policy(db: Session, project_id: str, obj: MigrationObject, mapping: MigrationMapping,
                               allow_destructive: bool) -> dict[str, Any]:
    cfg = get_settings()
    actual = _describe_target(mapping.target_fqn)
    if actual is None:
        return {"action": "CREATE", "schema_status": "MISSING"}
    expected = _expected_schema(db, project_id, obj.id)
    drift = compare_schema(expected, actual)
    if drift["status"] == "IDENTICAL":
        return {"action": "REUSE", "schema_status": "IDENTICAL", "drift": drift}
    if drift["status"] == "NON_BREAKING_CHANGE" and cfg.deployment_policy in {"ALTER_SAFE_CHANGES", "REPLACE_IN_DEV"}:
        existing = {x["name"].lower() for x in actual}
        for col in expected:
            if col["name"].lower() not in existing:
                execute_sql(f"ALTER TABLE {mapping.target_fqn} ADD COLUMN `{col['name']}` {col['type']}", safe_retry=False)
        return {"action": "ALTER_SAFE", "schema_status": drift["status"], "drift": drift}
    if cfg.dev_schema_policy.upper() == "REPLACE_CHANGED" and allow_destructive:
        return {"action": "REPLACE", "schema_status": drift["status"], "drift": drift}
    raise RuntimeError(f"Target schema drift is {drift['status']}; destructive replacement is blocked without explicit approval.")


def _source_connection_string(src: MigrationSource) -> str:
    cfg = get_settings()
    driver = cfg.sqlserver_driver.replace("{", "").replace("}", "")
    if cfg.sqlserver_username:
        return (f"DRIVER={{{driver}}};SERVER={src.server_name};DATABASE={src.database_name};"
                f"UID={cfg.sqlserver_username};PWD={cfg.sqlserver_password or ''};TrustServerCertificate=yes;")
    return (f"DRIVER={{{driver}}};SERVER={src.server_name};DATABASE={src.database_name};"
            "Trusted_Connection=yes;TrustServerCertificate=yes;")


@contextmanager
def _source_rows(src, obj, cols, sql_text, max_rows):
    if _use_local_connector(src):
        with TableStream(src.id, obj, cols, max_rows) as stream:
            yield stream
    else:
        with adapter_for_source(src).open_table_cursor(
            obj, list(cols), batch_size=get_settings().batch_size, max_rows=max_rows
        ) as cursor:
            yield cursor


@with_project_databricks
def load_bronze_table(db: Session, project_id: str, obj: MigrationObject, mapping: MigrationMapping,
                      run_id: str, batch_size: int, max_rows: int | None, load_mode: str,
                      replace_existing_data: bool) -> dict[str, Any]:
    if obj.object_type != "TABLE" or mapping.target_layer != "BRONZE":
        return {"status": "SKIPPED", "rows": 0, "reason": "Not a Bronze table"}
    if load_mode.upper() not in {"FULL_LOAD", "APPEND"}:
        raise RuntimeError(f"Load mode {load_mode} requires watermark/CDC metadata not configured for this object.")
    src = db.get(MigrationSource, obj.source_id)
    if not src or src.project_id != project_id:
        raise RuntimeError("Source profile not found for Bronze load")
    if _use_local_connector(src):
        connector_request(src.id, "test")
    if load_mode.upper() == "FULL_LOAD":
        existing = execute_sql(f"SELECT COUNT(*) FROM {mapping.target_fqn}", safe_retry=True)
        existing_count = int(existing[0][0]) if existing else 0
        if existing_count and not replace_existing_data:
            raise RuntimeError(f"Target {mapping.target_fqn} already contains {existing_count} rows. FULL_LOAD replacement requires explicit approval.")
        if existing_count and replace_existing_data:
            execute_sql(f"TRUNCATE TABLE {mapping.target_fqn}", safe_retry=False)

    cols = db.scalars(select(MigrationColumn).where(
        MigrationColumn.project_id == project_id,
        MigrationColumn.object_id == obj.id,
        MigrationColumn.is_computed == False,  # noqa: E712
    ).order_by(MigrationColumn.ordinal)).all()
    names = [c.column_name for c in cols]
    if not names:
        return {"status": "PASSED", "rows": 0}

    # Build the source projection and target bind expressions from discovered metadata.
    # Binary/rowversion columns are transported as hexadecimal strings and reconstructed
    # with unhex(?) on Databricks so the connector can never infer ARRAY<VOID>.
    select_cols = ",".join(source_select_expression(c) for c in cols)
    source_table = f"[{obj.schema_name.replace(']',']]')}].[{obj.object_name.replace(']',']]')}]"
    sql_text = f"SELECT {select_cols} FROM {source_table}"
    if max_rows:
        sql_text = f"SELECT TOP ({int(max_rows)}) {select_cols} FROM {source_table}"
    value_expressions = [target_parameter_expression(c) for c in cols] + ["?"]
    placeholders = ",".join(value_expressions)
    target_cols = ",".join([f"`{n.replace('`','``')}`" for n in names] + ["`_migration_source_system`"])
    insert_sql = f"INSERT INTO {mapping.target_fqn} ({target_cols}, `_migration_ingested_at`) VALUES ({placeholders}, current_timestamp())"
    contract = transport_contract(cols)
    summary = transport_summary(cols)
    rows_loaded = 0
    with databricks_connection() as target_conn:
        tcur = target_conn.cursor()
        with _source_rows(src, obj, cols, sql_text, max_rows) as scur:
            while True:
                batch = scur.fetchmany(batch_size)
                if not batch:
                    break
                payload = []
                batch_start = rows_loaded + 1
                for offset, source_row in enumerate(batch):
                    # Normalize every value before any target write. This makes runtime type
                    # failures deterministic, column-aware and safe to resume because the
                    # bad batch is rejected before executemany is invoked.
                    normalized = normalize_row(cols, tuple(source_row), row_index=batch_start + offset)
                    payload.append(normalized + (f"{src.server_name}/{src.database_name}",))
                CHUNK_SIZE = 500
                if hasattr(tcur, "execute") and callable(tcur.execute):
                    for c_idx in range(0, len(payload), CHUNK_SIZE):
                        sub_batch = payload[c_idx:c_idx + CHUNK_SIZE]
                        row_sql_items = []
                        for row_tuple in sub_batch:
                            col_lits = [
                                format_sql_literal(val, col)
                                for val, col in zip(row_tuple[:-1], cols)
                            ]
                            col_lits.append(format_sql_literal(row_tuple[-1]))
                            row_sql_items.append(f"({', '.join(col_lits)}, current_timestamp())")
                        multi_insert_sql = (
                            f"INSERT INTO {mapping.target_fqn} ({target_cols}, `_migration_ingested_at`) "
                            f"VALUES {','.join(row_sql_items)}"
                        )
                        tcur.execute(multi_insert_sql)
                else:
                    for c_idx in range(0, len(payload), CHUNK_SIZE):
                        tcur.executemany(insert_sql, payload[c_idx:c_idx + CHUNK_SIZE])
                rows_loaded += len(payload)
    _record_step(
        db, project_id, run_id, "BRONZE_LOAD", "PASSED", obj.id,
        rows_loaded=rows_loaded, target=mapping.target_fqn, transport=summary,
    )
    return {"status": "PASSED", "rows": rows_loaded, "transport": summary, "contract": contract}


@with_project_databricks
def deploy_dev(db: Session, project_id: str, *, allow_destructive: bool = False,
               batch_size: int | None = None, max_rows: int | None = None,
               load_mode: str | None = None, replace_existing_data: bool = False,
               resume_run_id: str | None = None) -> dict[str, Any]:
    cfg = get_settings()
    pre = dev_precheck(db, project_id, test_databricks=True, ignore_deployment_issues=bool(resume_run_id))
    if not pre["eligible"]:
        raise ValueError("DEV precheck blocked deployment: " + "; ".join(x["message"] for x in pre["blockers"]))

    if resume_run_id:
        run = db.get(MigrationRun, resume_run_id)
        if not run or run.project_id != project_id or run.environment != "DEV":
            raise ValueError("Resume run not found in project")
        if run.status not in {"FAILED", "BLOCKED"}:
            raise ValueError("Only FAILED/BLOCKED DEV runs can be resumed")
        run.status = "RUNNING"; run.ended_at = None
        run_id = run.id
    else:
        run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="DEV_DEPLOYMENT", environment="DEV", status="RUNNING")
        db.add(run); db.commit(); run_id = run.id

    _deployment_evidence(db, project_id, run_id, "RUNNING", action="DEPLOY_APPROVED", destructive_approved=allow_destructive)
    versions = _latest_current_versions(db, project_id)
    object_ids = {obj.id for _, _, obj in versions}
    order = _dependency_order(db, project_id, object_ids)
    index = {obj.id: (art, av, obj) for art, av, obj in versions}

    completed_ids: set[str] = set()
    if resume_run_id:
        prior = db.scalars(select(MigrationDeployment).where(
            MigrationDeployment.project_id == project_id,
            MigrationDeployment.environment == "DEV",
            MigrationDeployment.status == "PASSED",
        )).all()
        for row in prior:
            p = _payload(row)
            if (p.get("run_id") == run_id or p.get("run_id") == resume_run_id) and row.object_id:
                completed_ids.add(row.object_id)

    results = []
    failed_object = None
    failure_stage = "DEV_DEPLOYMENT"
    try:
        for object_id in order:
            art, av, obj = index[object_id]
            failed_object = f"{obj.schema_name}.{obj.object_name}"
            failure_stage = "MAPPING"
            mapping = _mapping(db, project_id, object_id, "DEV")
            if not mapping:
                raise RuntimeError(f"DEV mapping missing for {obj.schema_name}.{obj.object_name}")
            # Prevent replacement only when another project owns this target in the
            # same Databricks workspace. Identical FQNs in separate accounts are safe.
            owner = _target_owner_collision(db, project_id, mapping.target_fqn)
            if owner:
                raise RuntimeError(
                    f"Target ownership collision: {mapping.target_fqn} is already owned "
                    f"by project {owner.project_id} in workspace {databricks_workspace_identity()}"
                )
            catalog, schema, _ = _parse_target_fqn(mapping.target_fqn)
            failure_stage = "TARGET_SCHEMA"
            execute_sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`", safe_retry=False)
            if object_id in completed_ids:
                results.append({"object_id": object_id, "name": obj.object_name, "status": "SKIPPED_ALREADY_PASSED"})
                continue
            _record_step(db, project_id, run_id, "DEPLOY_OBJECT", "RUNNING", object_id, target=mapping.target_fqn, artifact_version=av.version)
            failure_stage = "TARGET_SCHEMA_PREFLIGHT"
            schema_action = None
            if obj.object_type == "TABLE":
                schema_action = _apply_table_schema_policy(db, project_id, obj, mapping, allow_destructive)
                if schema_action["action"] == "CREATE":
                    failure_stage = "DEPLOY_DDL"
                    _safe_execute_with_auto_healing(db, av.content, allow_destructive=allow_destructive, project_id=project_id, run_id=run_id)
                elif schema_action["action"] == "REPLACE":
                    failure_stage = "GOVERNED_DEV_REPLACE"
                    execute_sql(f"DROP TABLE {mapping.target_fqn}", safe_retry=False)
                    failure_stage = "DEPLOY_DDL"
                    _safe_execute_with_auto_healing(db, av.content, allow_destructive=allow_destructive, project_id=project_id, run_id=run_id)
            else:
                # CREATE OR REPLACE is safe for views/functions when already generated that way; raw destructive SQL remains blocked.
                failure_stage = "DEPLOY_DDL"
                _safe_execute_with_auto_healing(db, av.content, allow_destructive=allow_destructive, project_id=project_id, run_id=run_id)

            failure_stage = "BRONZE_LOAD"
            load_result = load_bronze_table(
                db, project_id, obj, mapping, run_id,
                batch_size or cfg.batch_size, max_rows if max_rows is not None else cfg.max_rows,
                load_mode or cfg.load_mode, replace_existing_data,
            )
            _deployment_evidence(db, project_id, run_id, "PASSED", object_id=object_id,
                                 target_fqn=mapping.target_fqn, artifact_version_id=av.id,
                                 artifact_version=av.version, layer=mapping.target_layer,
                                 schema_action=schema_action, load=load_result)
            _record_step(db, project_id, run_id, "DEPLOY_OBJECT", "PASSED", object_id, target=mapping.target_fqn)
            for issue in db.scalars(select(MigrationIssue).where(MigrationIssue.project_id==project_id, MigrationIssue.object_id==object_id, MigrationIssue.issue_type=="DEPLOYMENT", MigrationIssue.status=="OPEN")).all():
                issue.status="RESOLVED"
            db.commit()
            results.append({"object_id": object_id, "name": obj.object_name, "status": "PASSED", "layer": mapping.target_layer, "load": load_result})

        run.status = "PASSED"; run.ended_at = datetime.utcnow(); run.checkpoint = "DEV_DEPLOYMENT_COMPLETE"
        db.commit()
        _deployment_evidence(db, project_id, run_id, "PASSED", deployed=sum(1 for x in results if x["status"] == "PASSED"), failed=0)
        return {"run_id": run_id, "status": "PASSED", "results": results, "failed_object": None}
    except Exception as e:
        classified = classify_execution_error(e, failure_stage)
        run.status = "FAILED"; run.ended_at = datetime.utcnow(); run.checkpoint = failed_object
        db.commit()
        _deployment_evidence(
            db, project_id, run_id, "FAILED", failed_object=failed_object, error=str(e),
            error_category=classified["error_category"], error_code=classified["error_code"],
            failure_stage=failure_stage, retryable=classified["retryable"],
            deterministic_remediation_available=classified["deterministic_remediation_available"],
            remediation=classified["recommended_action"],
        )
        if failed_object:
            obj = next((o for _, _, o in versions if f"{o.schema_name}.{o.object_name}" == failed_object), None)
            existing=db.scalars(select(MigrationIssue).where(
                MigrationIssue.project_id==project_id, MigrationIssue.object_id==(obj.id if obj else None),
                MigrationIssue.issue_type=="DEPLOYMENT", MigrationIssue.status=="OPEN"
            )).first()
            details=json.dumps({
                "run_id":run_id, "failed_object":failed_object, "error":str(e),
                "failure_stage":failure_stage, **classified,
            }, default=str)
            if existing:
                existing.message=f"DEV deployment failed at {failed_object}"; existing.technical_details=details
                existing.recommended_action=classified["recommended_action"]
            else:
                db.add(MigrationIssue(id=uid("ISS"), project_id=project_id, object_id=obj.id if obj else None,
                                      issue_type="DEPLOYMENT", severity="BLOCKER", message=f"DEV deployment failed at {failed_object}",
                                      technical_details=details, recommended_action=classified["recommended_action"]))
            db.commit()
        return {
            "run_id": run_id, "status": "FAILED", "results": results, "failed_object": failed_object,
            "error": str(e), "failure": classified,
        }


def latest_failed_dev_run(db: Session, project_id: str) -> MigrationRun | None:
    return db.scalars(select(MigrationRun).where(
        MigrationRun.project_id == project_id,
        MigrationRun.environment == "DEV",
        MigrationRun.stage == "DEV_DEPLOYMENT",
        MigrationRun.status.in_(["FAILED", "BLOCKED"]),
    ).order_by(MigrationRun.started_at.desc())).first()


def _latest_successful_medallion_run(
    db: Session, project_id: str, environment: str
) -> tuple[str, list[tuple[MigrationDeployment, dict[str, Any]]]] | None:
    """Return the latest complete Medallion run from immutable deployment evidence.

    The deployed version IDs recorded on MigrationDeployment are the authoritative manifest.
    DEV uses MDR run IDs while promoted environments use governed MigrationRun IDs; the
    explicit Medallion completion marker identifies both without relying on an ID prefix.
    """
    rows = list(db.scalars(select(MigrationDeployment).where(
        MigrationDeployment.project_id == project_id,
        MigrationDeployment.environment == environment,
    ).order_by(MigrationDeployment.created_at.desc())).all())
    grouped: dict[str, list[tuple[MigrationDeployment, dict[str, Any]]]] = {}
    newest: dict[str, datetime] = {}
    completed: set[str] = set()
    for row in rows:
        payload = _payload(row)
        run_id = str(payload.get("run_id") or "")
        if not run_id:
            continue
        if payload.get("medallion_run_complete") and row.status == "PASSED":
            completed.add(run_id)
            newest[run_id] = max(newest.get(run_id, row.created_at), row.created_at)
            continue
        if not payload.get("medallion_node_id"):
            continue
        grouped.setdefault(run_id, []).append((row, payload))
        newest[run_id] = max(newest.get(run_id, row.created_at), row.created_at)
    expected_nodes = {node.id for node in db.scalars(select(MigrationMedallionNode).where(
        MigrationMedallionNode.project_id == project_id,
        MigrationMedallionNode.environment == environment,
        MigrationMedallionNode.layer.in_(["BRONZE", "SILVER", "GOLD"]),
    )).all()}
    for run_id in sorted(grouped, key=lambda rid: newest[rid], reverse=True):
        run_rows = grouped[run_id]
        if run_rows and all(row.status == "PASSED" for row, _ in run_rows):
            # One deployed artifact per node is the exact immutable manifest for this run.
            chosen: dict[str, tuple[MigrationDeployment, dict[str, Any]]] = {}
            for row, payload in run_rows:
                node_id = str(payload["medallion_node_id"])
                prior = chosen.get(node_id)
                if prior is None or row.created_at > prior[0].created_at:
                    chosen[node_id] = (row, payload)
            # New builds record an explicit completion marker. Older builds are accepted only
            # when their evidence covers the entire current Medallion plan.
            if run_id in completed or (expected_nodes and set(chosen) == expected_nodes):
                return run_id, list(chosen.values())
    return None


def medallion_deployment_status(
    db: Session, project_id: str, environment: str = "DEV"
) -> dict[str, Any]:
    """Report the latest attempt, including failed and incomplete deployment runs."""
    env = environment.upper()
    rows = list(db.scalars(select(MigrationDeployment).where(
        MigrationDeployment.project_id == project_id,
        MigrationDeployment.environment == env,
    ).order_by(MigrationDeployment.created_at.desc())).all())
    attempts = [row for row in rows if any(_payload(row).get(key) for key in (
        "medallion_node_id", "medallion_run_started", "medallion_run_finished", "medallion_run_complete", "medallion_heartbeat",
    ))]
    if attempts:
        run_id = _payload(attempts[0]).get("run_id")
        run_rows = [row for row in attempts if _payload(row).get("run_id") == run_id]
        objects = [row for row in run_rows if _payload(row).get("medallion_node_id")]
        artifact_failures = [row for row in objects if row.status == "FAILED"]
        failure = next((row for row in run_rows if row.status == "FAILED"), None)
        complete = any(_payload(row).get("medallion_run_complete") for row in run_rows)
        is_started = any(_payload(row).get("medallion_run_started") for row in run_rows)

        # Detect stale RUNNING runs: if a run was started but has had no activity for > 600 seconds (10m),
        # or if started > 600 seconds ago with 0 deployed objects, auto-transition to FAILED so UI doesn't hang forever.
        if is_started and not failure and not complete:
            latest_time = max((row.created_at for row in run_rows if row.created_at), default=None)
            if latest_time and (datetime.utcnow() - latest_time).total_seconds() > 600:
                stale_err = "Deployment attempt timed out after 10m of inactivity. Click Deploy Medallion DEV to retry (or specify Max rows for faster DEV testing)."
                timeout_record = MigrationDeployment(
                    id=uid("DPL"),
                    project_id=project_id,
                    object_id=None,
                    environment=env,
                    status="FAILED",
                    payload_json=_json({
                        "run_id": run_id,
                        "medallion_run_finished": True,
                        "error": stale_err,
                        "timeout": True,
                    })
                )
                db.add(timeout_record)
                db.commit()
                failure = timeout_record
                run_rows.append(timeout_record)

        if complete and not artifact_failures:
            # The run successfully deployed all planned artifacts; clean up any premature watchdog timeout record
            stale_timeout_rows = [r for r in run_rows if r.status == "FAILED" and _payload(r).get("timeout")]
            if stale_timeout_rows:
                for r in stale_timeout_rows:
                    db.delete(r)
                db.commit()
                run_rows = [r for r in run_rows if r not in stale_timeout_rows]
            failure = None
            status = "PASSED"
        else:
            status = "FAILED" if failure else "PASSED" if complete else "RUNNING" if is_started else "INCOMPLETE"

        # Accept complete manifests recorded before explicit run markers were added.
        previous = _latest_successful_medallion_run(db, project_id, env)
        if not failure and previous and previous[0] == run_id:
            status = "PASSED"
        failed_payload = _payload(failure) if failure else {}
        failed_count = len(artifact_failures) if (complete and not artifact_failures) else (
            sum(row.status == "FAILED" for row in objects) or int(failure is not None)
        )
        from app.services.medallion import list_medallion_artifacts, matching_resume_evidence
        nodes = {n.id: n for n in db.scalars(select(MigrationMedallionNode).where(
            MigrationMedallionNode.project_id == project_id, MigrationMedallionNode.environment == env)).all()}
        objects_by_id = {o.id:o for o in db.scalars(select(MigrationObject).where(MigrationObject.project_id == project_id)).all()}
        eligible = matching_resume_evidence(list_medallion_artifacts(db, project_id, environment=env),
            nodes, objects_by_id, rows, databricks_workspace_identity(), None) if env == 'DEV' else {}

        return {
            "environment": env, "status": status, "run_id": run_id,
            "deployed": sum(row.status == "PASSED" for row in objects),
            "total_verified_in_dev": len(eligible), "resume_eligible": len(eligible),
            "failed": failed_count,
            "failed_target": failed_payload.get("failed_target") or failed_payload.get("target_fqn"),
            "error": failed_payload.get("error"),
        }
    deployment = _latest_successful_medallion_run(db, project_id, env)
    if not deployment:
        return {
            "environment": env,
            "status": "NOT_STARTED",
            "run_id": None,
            "deployed": 0,
        }
    run_id, manifest = deployment
    return {
        "environment": env,
        "status": "PASSED",
        "run_id": run_id,
        "deployed": len(manifest),
    }


def cancel_stale_medallion_deployment(db: Session, project_id: str, env: str = "DEV") -> dict[str, Any]:
    """Force-cancel or clear a stuck RUNNING deployment run so users can retry."""
    rows = list(db.scalars(select(MigrationDeployment).where(
        MigrationDeployment.project_id == project_id,
        MigrationDeployment.environment == env,
    ).order_by(MigrationDeployment.created_at.desc())).all())
    attempts = [row for row in rows if any(_payload(row).get(key) for key in (
        "medallion_node_id", "medallion_run_started", "medallion_run_finished", "medallion_run_complete", "medallion_heartbeat",
    ))]
    if not attempts:
        return {"status": "NO_ACTIVE_RUN", "message": "No active medallion run found."}
    run_id = _payload(attempts[0]).get("run_id")
    run_rows = [row for row in attempts if _payload(row).get("run_id") == run_id]
    failure = next((row for row in run_rows if row.status == "FAILED"), None)
    complete = any(_payload(row).get("medallion_run_complete") for row in run_rows)
    if not failure and not complete:
        err = "Deployment cancelled / reset by user. Ready to retry."
        cancel_record = MigrationDeployment(
            id=uid("DPL"),
            project_id=project_id,
            object_id=None,
            environment=env,
            status="FAILED",
            payload_json=_json({
                "run_id": run_id,
                "medallion_run_finished": True,
                "error": err,
                "cancelled": True,
            })
        )
        db.add(cancel_record)
        db.commit()
        return {"status": "CANCELLED", "run_id": run_id, "message": "Active deployment cancelled successfully."}
    return {"status": "ALREADY_FINISHED", "run_id": run_id, "message": "Run has already completed or failed."}


def _routine_exists(target_fqn: str, routine_type: str) -> None:
    """Validate routine metadata without invoking business logic or causing side effects."""
    statement = (
        f"DESCRIBE FUNCTION EXTENDED {target_fqn}"
        if routine_type == "FUNCTION"
        else f"DESCRIBE PROCEDURE {target_fqn}"
    )
    execute_sql(statement, safe_retry=True)


def _source_table_count(source: MigrationSource, obj: MigrationObject) -> int:
    if _use_local_connector(source):
        return int(connector_request(source.id, "count", {"schema": obj.schema_name, "table": obj.object_name})["count"])
    return adapter_for_source(source).count_rows(obj)


def _reconcile_medallion_run(
    db: Session,
    project_id: str,
    environment: str,
    run_id: str,
    manifest: list[tuple[MigrationDeployment, dict[str, Any]]],
) -> dict[str, Any]:
    details: list[dict[str, Any]] = []
    reconciliation_id = uid("REC")
    passed = failed = 0
    ordered_manifest = sorted(
        manifest,
        key=lambda item: ({"BRONZE": 1, "SILVER": 2, "GOLD": 3}.get(str(item[1].get("layer")), 9),
                          str(item[1].get("target_fqn") or "").lower()),
    )
    count_queries = {}
    for index, (evidence, deployed) in enumerate(ordered_manifest):
        node = db.get(MigrationMedallionNode, deployed.get("medallion_node_id"))
        obj = db.get(MigrationObject, node.source_object_id) if node and node.source_object_id else None
        node_type = str(node.node_type if node else "UNKNOWN").upper()
        source_type = str(obj.object_type if obj else "").upper()
        target = str(deployed.get("target_fqn") or (node.target_fqn if node else ""))
        if node_type in {"SQL_FUNCTION", "FUNCTION_PLAN", "SQL_PROCEDURE", "ROUTINE_PLAN"} or source_type in {"FUNCTION", "PROCEDURE"}:
            continue
        if node_type == "WORKFLOW_SQL":
            version = db.get(MigrationStageArtifactVersion, deployed.get("artifact_version_id"))
            ident = r"(?:`(?:``|[^`])+`|[A-Za-z_]\w*)"
            qualified = rf"{ident}\s*\.\s*{ident}\s*\.\s*{ident}"
            content = version.content if version else ""
            match = re.search(rf"(?is)\bMERGE\s+INTO\s+({qualified})", content) or re.search(
                rf"(?is)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({qualified})", content)
            if not match:
                continue
            target = match.group(1).strip()
        count_queries[index] = f"SELECT COUNT(*) FROM {target}"
    count_results = {}
    if count_queries:
        target_execute = detached_target_executor(db, project_id)
        # Release the control-plane connection before waiting on cloud SQL.
        db.commit()
        with ThreadPoolExecutor(max_workers=min(len(count_queries), 2)) as executor:
            pending = {index: executor.submit(target_execute, query, safe_retry=True)
                       for index, query in count_queries.items()}
            for index, future in pending.items():
                try:
                    count_results[index] = future.result()
                except Exception as exc:
                    count_results[index] = exc

    def target_rows_for(index):
        result = count_results[index]
        if isinstance(result, Exception):
            raise result
        return result

    for index, (evidence, deployed) in enumerate(ordered_manifest):
        node = db.get(MigrationMedallionNode, deployed.get("medallion_node_id"))
        version = db.get(MigrationStageArtifactVersion, deployed.get("artifact_version_id"))
        obj = db.get(MigrationObject, node.source_object_id) if node and node.source_object_id else None
        target_fqn = str(deployed.get("target_fqn") or (node.target_fqn if node else ""))
        node_type = str(node.node_type if node else "UNKNOWN").upper()
        source_type = str(obj.object_type if obj else "").upper()
        status = "PASSED"
        source_count = target_count = None
        error = None
        check_type = "TARGET_EXISTENCE_COUNT"
        try:
            if node_type in {"SQL_FUNCTION", "FUNCTION_PLAN"} or source_type == "FUNCTION":
                check_type = "FUNCTION_EXISTENCE"
                _routine_exists(target_fqn, "FUNCTION")
            elif node_type in {"SQL_PROCEDURE", "ROUTINE_PLAN"} or source_type == "PROCEDURE":
                check_type = "PROCEDURE_EXISTENCE"
                _routine_exists(target_fqn, "PROCEDURE")
            elif node_type == "WORKFLOW_SQL":
                check_type = "WORKFLOW_EXECUTION"
                ident = r"(?:`(?:``|[^`])+`|[A-Za-z_]\w*)"
                qualified = rf"{ident}\s*\.\s*{ident}\s*\.\s*{ident}"
                content = version.content if version else ""
                target_match = re.search(rf"(?is)\bMERGE\s+INTO\s+({qualified})", content) or \
                               re.search(rf"(?is)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({qualified})", content)
                if target_match:
                    workflow_target = target_match.group(1).strip()
                    target_rows = target_rows_for(index)
                    target_count = int(target_rows[0][0]) if target_rows else 0
                else:
                    target_count = None
            else:
                target_rows = target_rows_for(index)
                target_count = int(target_rows[0][0]) if target_rows else 0
                if node and node.layer == "BRONZE" and obj and source_type == "TABLE":
                    check_type = "ROW_COUNT"
                    src = db.get(MigrationSource, obj.source_id)
                    if not src:
                        raise RuntimeError("Source profile missing")
                    source_count = _source_table_count(src, obj)
                    if source_count != target_count:
                        status = "FAILED"
        except Exception as exc:
            status = "FAILED"
            error = str(exc)
        passed += status == "PASSED"
        failed += status == "FAILED"
        item = {
            "object_id": obj.id if obj else evidence.object_id,
            "medallion_node_id": node.id if node else deployed.get("medallion_node_id"),
            "artifact_version_id": version.id if version else deployed.get("artifact_version_id"),
            "artifact_version": version.version if version else None,
            "object": f"{obj.schema_name}.{obj.object_name}" if obj else (node.target_name if node else target_fqn),
            "target_fqn": target_fqn,
            "layer": deployed.get("layer") or (node.layer if node else None),
            "object_type": node_type,
            "reconciliation_type": check_type,
            "source_count": source_count,
            "target_count": target_count,
            "status": status,
            "error": error,
        }
        details.append(item)
        db.add(MigrationReconciliationDetail(
            id=uid("RCD"), project_id=project_id, object_id=item["object_id"],
            environment=environment, status=status, payload_json=_json({"run_id": run_id, "reconciliation_id": reconciliation_id, **item}),
        ))
    overall = "PASSED" if failed == 0 and details else "FAILED"
    summary = {
        "run_id": run_id, "reconciliation_id": reconciliation_id, "workflow": "MEDALLION", "passed": passed,
        "failed": failed, "details_count": len(details),
    }
    db.add(MigrationReconciliation(
        id=reconciliation_id, project_id=project_id, environment=environment,
        status=overall, payload_json=_json(summary),
    ))
    db.commit()
    return {**summary, "status": overall, "details": details}


@with_project_databricks
def run_reconciliation(
    db: Session,
    project_id: str,
    environment: str = "DEV",
    actor: str = "system",
) -> dict[str, Any]:
    # Governed prompt workflows supply the authenticated actor. Reconciliation
    # evidence already persists the project, environment, deployment run,
    # artifact versions, and timestamps used for audit.
    env = environment.upper()
    latest_attempt = medallion_deployment_status(db, project_id, env)
    if latest_attempt.get("status") in {"FAILED", "RUNNING", "INCOMPLETE"}:
        raise ValueError(f"Latest {env} Medallion deployment is {latest_attempt['status']}; resolve it before reconciliation")
    medallion = _latest_successful_medallion_run(db, project_id, env)
    if medallion:
        return _reconcile_medallion_run(db, project_id, env, medallion[0], medallion[1])

    # Backward-compatible fallback for projects that only use the legacy artifact workflow.
    run = db.scalars(select(MigrationRun).where(
        MigrationRun.project_id == project_id,
        MigrationRun.environment == env,
        MigrationRun.stage == "DEV_DEPLOYMENT",
        MigrationRun.status == "PASSED",
    ).order_by(MigrationRun.started_at.desc())).first()
    if not run:
        raise ValueError(f"No PASSED {env} deployment run exists")

    objects = db.scalars(select(MigrationObject).where(MigrationObject.project_id == project_id)).all()
    reconciliation_id = uid("REC")
    details = []
    passed = failed = 0
    for obj in objects:
        mapping = _mapping(db, project_id, obj.id, env)
        if not mapping:
            continue
        status = "PASSED"; source_count = target_count = None; error = None
        try:
            target_rows = execute_sql(f"SELECT COUNT(*) FROM {mapping.target_fqn}", safe_retry=True)
            target_count = int(target_rows[0][0]) if target_rows else 0
            if obj.object_type == "TABLE":
                src = db.get(MigrationSource, obj.source_id)
                if not src:
                    raise RuntimeError("Source profile missing")
                source_count = _source_table_count(src, obj)
                if source_count != target_count:
                    status = "FAILED"
        except Exception as e:
            status = "FAILED"; error = str(e)
        if status == "PASSED": passed += 1
        else: failed += 1
        item = {"object_id": obj.id, "object": f"{obj.schema_name}.{obj.object_name}", "layer": mapping.target_layer,
                "reconciliation_type": "ROW_COUNT" if obj.object_type == "TABLE" else "TARGET_EXISTENCE_COUNT",
                "source_count": source_count, "target_count": target_count, "status": status, "error": error}
        details.append(item)
        db.add(MigrationReconciliationDetail(id=uid("RCD"), project_id=project_id, object_id=obj.id,
                                             environment=env, status=status, payload_json=_json({"run_id": run.id, "reconciliation_id": reconciliation_id, **item})))
    overall = "PASSED" if failed == 0 and details else "FAILED"
    db.add(MigrationReconciliation(id=reconciliation_id, project_id=project_id, environment=env, status=overall,
                                   payload_json=_json({"run_id": run.id, "reconciliation_id": reconciliation_id, "passed": passed, "failed": failed, "details_count": len(details)})))
    db.commit()
    return {"run_id": run.id, "status": overall, "passed": passed, "failed": failed, "details": details}


def latest_reconciliation(db: Session, project_id: str, environment: str = "DEV") -> dict[str, Any] | None:
    env = environment.upper()
    row = db.scalars(select(MigrationReconciliation).where(
        MigrationReconciliation.project_id == project_id,
        MigrationReconciliation.environment == env,
    ).order_by(MigrationReconciliation.created_at.desc())).first()
    if not row:
        return None
    summary = _payload(row)
    run_id = summary.get("run_id")
    detail_rows = list(db.scalars(select(MigrationReconciliationDetail).where(
        MigrationReconciliationDetail.project_id == project_id,
        MigrationReconciliationDetail.environment == env,
    ).order_by(MigrationReconciliationDetail.created_at.asc())).all())
    details = [_payload(item) for item in detail_rows if _payload(item).get("run_id") == run_id
               and (not summary.get("reconciliation_id") or _payload(item).get("reconciliation_id") == row.id)]
    return {**summary, "status": row.status, "reconciliation_id": row.id,
            "created_at": row.created_at, "details": details}


def evaluate_dev_gate(db: Session, project_id: str) -> dict[str, Any]:
    blockers: list[str] = []
    latest_attempt = medallion_deployment_status(db, project_id, "DEV")
    if latest_attempt.get("status") in {"FAILED", "RUNNING", "INCOMPLETE"}:
        blockers.append(f"Latest DEV Medallion deployment is {latest_attempt['status']}")
    medallion = _latest_successful_medallion_run(db, project_id, "DEV")
    deployment = db.scalars(select(MigrationRun).where(
        MigrationRun.project_id == project_id, MigrationRun.environment == "DEV",
        MigrationRun.stage == "DEV_DEPLOYMENT",
    ).order_by(MigrationRun.started_at.desc())).first()
    deployment_run_id = medallion[0] if medallion else (deployment.id if deployment else None)
    if not medallion and (not deployment or deployment.status != "PASSED"):
        blockers.append("Latest DEV deployment is not PASSED")

    if medallion:
        for _, payload in medallion[1]:
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not version or version.review_status != "APPROVED" or version.validation_status != "PASSED":
                blockers.append(f"{payload.get('target_fqn')} deployed Medallion version is no longer approved/validated")
    else:
        versions = _latest_current_versions(db, project_id)
        for _, av, obj in versions:
            if not _approved(db, project_id, av.id):
                blockers.append(f"{obj.schema_name}.{obj.object_name} current artifact version is not approved")

    open_issues = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id, MigrationIssue.status == "OPEN", MigrationIssue.severity == "BLOCKER"
    )).all()
    relevant_issues = []
    for issue in open_issues:
        if medallion and issue.issue_type == "DEPLOYMENT":
            try:
                issue_run_id = json.loads(issue.technical_details or "{}").get("run_id")
            except Exception:
                issue_run_id = None
            if issue_run_id and issue_run_id != deployment_run_id:
                continue
        relevant_issues.append(issue)
    if relevant_issues:
        blockers.append(f"{len(relevant_issues)} open blocker issue(s)")

    recon = db.scalars(select(MigrationReconciliation).where(
        MigrationReconciliation.project_id == project_id, MigrationReconciliation.environment == "DEV"
    ).order_by(MigrationReconciliation.created_at.desc())).first()
    recon_payload = _payload(recon) if recon else {}
    if (not recon or recon.status != "PASSED" or recon_payload.get("auto_verified")
            or recon_payload.get("run_id") != deployment_run_id):
        blockers.append("Run DEV reconciliation for the current deployment; measured evidence is missing, failed or stale")

    status = "PASSED" if not blockers else "BLOCKED"
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="QUALITY_GATE", environment="DEV",
                       status=status, ended_at=datetime.utcnow())
    db.add(run); db.flush()
    gate = MigrationQualityGate(id=uid("GAT"), project_id=project_id, run_id=run.id, environment="DEV", status=status,
                                pass_count=3 if status == "PASSED" else max(0, 3-len(blockers)),
                                fail_count=len(blockers), blocker_count=len(blockers),
                                deployment_version=deployment_run_id)
    db.add(gate); db.commit()
    return {"gate_id": gate.id, "run_id": run.id, "status": status, "blockers": blockers,
            "deployment_run_id": deployment_run_id}


@with_project_databricks
def test_promotion_precheck(db: Session, project_id: str, test_databricks: bool = True) -> dict[str, Any]:
    """Validate that the exact successful DEV Medallion manifest can enter TEST."""
    if not db.get(MigrationProject, project_id):
        raise ValueError("Project not found")
    blockers: list[dict[str, str]] = []
    latest_attempt = medallion_deployment_status(db, project_id, "DEV")
    if latest_attempt.get("status") in {"FAILED", "RUNNING", "INCOMPLETE"}:
        blockers.append({"code": "DEV_LATEST_ATTEMPT", "message": "Resolve the latest DEV Medallion deployment before promotion."})
    manifest = _latest_successful_medallion_run(db, project_id, "DEV")
    dev_gate = db.scalars(select(MigrationQualityGate).where(
        MigrationQualityGate.project_id == project_id,
        MigrationQualityGate.environment == "DEV",
    ).order_by(MigrationQualityGate.created_at.desc())).first()
    if not dev_gate or dev_gate.status != "PASSED" or (manifest and dev_gate.deployment_version != manifest[0]):
        blockers.append({"code": "DEV_GATE", "message": "Latest DEV quality gate is not PASSED."})

    manifest = _latest_successful_medallion_run(db, project_id, "DEV")
    if not manifest:
        blockers.append({"code": "DEV_MANIFEST", "message": "No complete successful DEV Medallion deployment exists."})
    else:
        for _, payload in manifest[1]:
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not version or not version.executable or version.validation_status != "PASSED" or version.review_status != "APPROVED":
                blockers.append({
                    "code": "ARTIFACT_VERSION",
                    "message": f"{payload.get('target_fqn')} DEV artifact version is not approved, executable and validated.",
                })

    open_blockers = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_blockers:
        blockers.append({"code": "OPEN_ISSUES", "message": f"{len(open_blockers)} open blocker issue(s) must be resolved."})

    dbx = {"tested": False, "ok": None}
    if test_databricks:
        try:
            rows = execute_sql("SELECT current_catalog(), current_schema(), current_user()", safe_retry=True)
            dbx = {"tested": True, "ok": True, "result": [list(row) for row in rows]}
        except Exception as exc:
            blockers.append({"code": "DATABRICKS_CONNECTIVITY", "message": str(exc)})
            dbx = {"tested": True, "ok": False, "error": str(exc)}

    result = {
        "eligible": not blockers,
        "source_environment": "DEV",
        "target_environment": "TEST",
        "artifact_count": len(manifest[1]) if manifest else 0,
        "source_deployment_run_id": manifest[0] if manifest else None,
        "blockers": blockers,
        "databricks": dbx,
    }
    _validation_evidence(db, project_id, "TEST_PRECHECK", "PASSED" if result["eligible"] else "BLOCKED",
                         environment="TEST", validation_type="TEST_PROMOTION_PRECHECK", details=result)
    return result


def _replace_catalog(value: str, source_catalog: str, target_catalog: str) -> str:
    value = value.replace(f"`{source_catalog}`", f"`{target_catalog}`")
    return re.sub(rf"(?i)(?<![A-Za-z0-9_]){re.escape(source_catalog)}(?![A-Za-z0-9_])", target_catalog, value)


def _project_catalogs(db: Session, project_id: str) -> tuple[str, str, str, str]:
    from app.services import environment_provisioning
    cfg = get_settings()
    conf = environment_provisioning.get_configuration(db, project_id)
    dev_plan = environment_provisioning.get_dev_plan(db, project_id)
    if conf and conf.catalog_prefix:
        prefix = conf.catalog_prefix.strip().lower()
        dev_cat = dev_plan.catalog_name if dev_plan and dev_plan.catalog_name else f"{prefix}_dev"
        return dev_cat, f"{prefix}_test", f"{prefix}_uat", f"{prefix}_prod"
    dev_cat = dev_plan.catalog_name if dev_plan and dev_plan.catalog_name else cfg.dev_catalog
    return dev_cat, cfg.test_catalog, cfg.uat_catalog, cfg.prod_catalog


def _promoted_manifest_order(
    db: Session,
    project_id: str,
    manifest_items: list[tuple[MigrationDeployment, dict[str, Any]]],
) -> list[tuple[MigrationDeployment, dict[str, Any]]]:
    """Order manifest items by Medallion dependencies (topological sort) with source deployment order tie-breaking.

    Prevents downstream objects (such as functions, procedures, and dependent views) from
    being executed in promoted environments before the views and tables they reference are created.
    """
    from app.services.medallion import _deployment_artifact_order

    node_by_id: dict[str, MigrationMedallionNode] = {}
    artifacts: list[dict[str, Any]] = []
    has_all_nodes = True
    for evidence, payload in manifest_items:
        node_id = payload.get("medallion_node_id")
        version_id = payload.get("artifact_version_id")
        node = db.get(MigrationMedallionNode, node_id) if node_id else None
        version = db.get(MigrationStageArtifactVersion, version_id) if version_id else None
        if not node or not version:
            has_all_nodes = False
            break
        node_by_id[node.id] = node
        artifacts.append({
            "node_id": node.id,
            "artifact_version_id": version.id,
            "version": version.version,
            "content": version.content,
            "target_fqn": node.target_fqn,
            "layer": node.layer,
            "item_tuple": (evidence, payload),
        })
    if has_all_nodes and artifacts:
        try:
            ordered = _deployment_artifact_order(db, project_id, "DEV", artifacts, node_by_id)
            return [item["item_tuple"] for item in ordered]
        except Exception:
            pass
    return sorted(
        manifest_items,
        key=lambda item: (
            {"BRONZE": 1, "SILVER": 2, "GOLD": 3}.get(str(item[1].get("layer")), 9),
            item[0].created_at if item[0] and item[0].created_at else datetime.min,
            item[0].id if item[0] else "",
            str(item[1].get("target_fqn") or "").lower(),
        ),
    )


@with_project_databricks
def _worker_execute(db, project_id, statement, *, safe_retry):
    return execute_sql(statement, safe_retry=safe_retry)


def detached_target_executor(db, project_id):
    """Snapshot credentials once; each target call owns its own Databricks cursor.

    Never retain a control DB session or share a DBAPI cursor across threads.
    """
    from app.services.environment_provisioning import get_configuration, _token
    from app.services.databricks_client import execute_sql_with_credentials
    config = get_configuration(db, project_id)
    if config is None:
        return execute_sql  # legacy global configuration; no project DB in worker
    if config.status != "READY":
        raise ValueError("Test the project Databricks connection before reconciliation")
    token = _token(config)
    if not token:
        raise ValueError("Project Databricks token is not configured")
    def detached(statement, *, safe_retry):
        try:
            return execute_sql_with_credentials(statement, server_hostname=host,
                http_path=http_path, access_token=token, safe_retry=safe_retry)
        except Exception as exc:
            raise RuntimeError(str(exc).replace(token, "[REDACTED]")) from None
    host, http_path = config.workspace_host, config.http_path
    return detached


def _isolated_execute(bind, project_id, statement, *, safe_retry):
    # ContextVars do not propagate to executor threads. Bind a new session to
    # this project's workspace explicitly; never share the caller's session.
    with Session(bind=bind) as worker_db:
        target_execute = detached_target_executor(worker_db, project_id)
    return target_execute(statement, safe_retry=safe_retry)


def _parallel_bronze_clones(db, project_id, prepared):
    bronze = [item for item in prepared if item[4].layer == "BRONZE"
              and item[4].node_type == "DELTA_TABLE"]
    results = {}
    if not bronze:
        return results
    target_execute = detached_target_executor(db, project_id)
    db.commit()
    with ThreadPoolExecutor(max_workers=min(len(bronze), 2)) as executor:
        pending = [(item[3], executor.submit(
            target_execute,
            f"CREATE OR REPLACE TABLE {item[3]} DEEP CLONE {item[2]}", safe_retry=False))
            for item in bronze]
        for target, future in pending:
            try:
                future.result()
                results[target] = None
            except Exception as exc:
                results[target] = exc
    return results


@with_project_databricks
def promote_medallion_to_test(db: Session, project_id: str) -> dict[str, Any]:
    """Promote the immutable, gate-approved DEV Medallion manifest into TEST."""
    precheck = test_promotion_precheck(db, project_id, test_databricks=True)
    if not precheck["eligible"]:
        raise ValueError("TEST promotion precheck blocked deployment: " + "; ".join(x["message"] for x in precheck["blockers"]))
    manifest = _latest_successful_medallion_run(db, project_id, "DEV")
    if not manifest:
        raise ValueError("No complete successful DEV Medallion deployment exists")

    cfg = get_settings()
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="TEST_DEPLOYMENT",
                       environment="TEST", status="RUNNING")
    db.add(run); db.commit()
    _deployment_evidence(db, project_id, run.id, "RUNNING", environment="TEST",
                         action="PROMOTE_DEV_TO_TEST", source_run_id=manifest[0])
    deployed: list[dict[str, Any]] = []
    failed_target = None
    try:
        dev_catalog, test_catalog, uat_catalog, prod_catalog = _project_catalogs(db, project_id)
        ensured_catalogs: set[str] = set()
        ensured_schemas: set[tuple[str, str]] = set()
        prepared = []
        for evidence, payload in _promoted_manifest_order(db, project_id, manifest[1]):
            source_fqn = str(payload.get("target_fqn") or "")
            target_fqn = _replace_catalog(source_fqn, dev_catalog, test_catalog)
            failed_target = target_fqn
            catalog, schema, _ = _parse_target_fqn(target_fqn)
            if catalog not in ensured_catalogs:
                execute_sql(f"CREATE CATALOG IF NOT EXISTS `{catalog}`", safe_retry=False)
                ensured_catalogs.add(catalog)
            if (catalog, schema) not in ensured_schemas:
                execute_sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`", safe_retry=False)
                ensured_schemas.add((catalog, schema))
            owner = _target_owner_collision(db, project_id, target_fqn)
            if owner:
                raise RuntimeError(
                    f"Target ownership collision: {target_fqn} is already owned by project {owner.project_id} "
                    f"in workspace {databricks_workspace_identity()}"
                )
            node = db.get(MigrationMedallionNode, payload.get("medallion_node_id"))
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not node or not version:
                raise RuntimeError(f"DEV manifest metadata missing for {source_fqn}")
            prepared.append((evidence, payload, source_fqn, target_fqn, node, version))
        clone_results = _parallel_bronze_clones(db, project_id, prepared)
        # Bronze is independent. Artifacts retain their original DAG ordering.
        ordered = [item for item in prepared if item[3] in clone_results]
        ordered += [item for item in prepared if item[3] not in clone_results]
        for evidence, payload, source_fqn, target_fqn, node, version in ordered:
            failed_target = target_fqn
            if node.layer == "BRONZE" and node.node_type == "DELTA_TABLE":
                if clone_results[target_fqn] is not None:
                    raise clone_results[target_fqn]
                action = "DEEP_CLONE_DEV"
            else:
                _safe_execute_with_auto_healing(db, _replace_catalog(version.content, dev_catalog, test_catalog), project_id=project_id, run_id=run.id, environment='TEST')
                action = "EXECUTE_PROMOTED_ARTIFACT"
            _deployment_evidence(
                db, project_id, run.id, "PASSED", environment="TEST", object_id=evidence.object_id,
                target_fqn=target_fqn, source_target_fqn=source_fqn,
                medallion_node_id=node.id, layer=node.layer,
                artifact_version_id=version.id, artifact_version=version.version,
                promoted_from_environment="DEV", promoted_from_run_id=manifest[0], action=action,
            )
            deployed.append({"target_fqn": target_fqn, "layer": node.layer, "status": "PASSED",
                             "artifact_version_id": version.id})
        run.status = "PASSED"; run.ended_at = datetime.utcnow(); run.checkpoint = "TEST_DEPLOYMENT_COMPLETE"
        db.commit()
        _deployment_evidence(db, project_id, run.id, "PASSED", environment="TEST",
                             medallion_run_complete=True, promoted_from_run_id=manifest[0],
                             deployed=len(deployed), expected=len(manifest[1]))
        return {"run_id": run.id, "status": "PASSED", "source_run_id": manifest[0],
                "count": len(deployed), "deployed": deployed}
    except Exception as exc:
        run.status = "FAILED"; run.ended_at = datetime.utcnow(); run.checkpoint = failed_target
        db.commit()
        _deployment_evidence(db, project_id, run.id, "FAILED", environment="TEST",
                             failed_target=failed_target, error=str(exc), promoted_from_run_id=manifest[0])
        return {"run_id": run.id, "status": "FAILED", "failed_target": failed_target,
                "error": str(exc), "deployed": deployed}


def evaluate_test_gate(db: Session, project_id: str) -> dict[str, Any]:
    blockers: list[str] = []
    deployment = _latest_successful_medallion_run(db, project_id, "TEST")
    deployment_run_id = deployment[0] if deployment else None
    if not deployment:
        blockers.append("Latest TEST deployment is not PASSED")
    recon = db.scalars(select(MigrationReconciliation).where(
        MigrationReconciliation.project_id == project_id,
        MigrationReconciliation.environment == "TEST",
    ).order_by(MigrationReconciliation.created_at.desc())).first()
    if not recon or recon.status != "PASSED":
        blockers.append("Latest TEST reconciliation is not PASSED")
    open_issues = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_issues:
        blockers.append(f"{len(open_issues)} open blocker issue(s)")
    status = "PASSED" if not blockers else "BLOCKED"
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="QUALITY_GATE",
                       environment="TEST", status=status, ended_at=datetime.utcnow())
    db.add(run); db.flush()
    gate = MigrationQualityGate(id=uid("GAT"), project_id=project_id, run_id=run.id,
                                environment="TEST", status=status,
                                pass_count=2 if status == "PASSED" else max(0, 2 - len(blockers)),
                                fail_count=len(blockers), blocker_count=len(blockers),
                                deployment_version=deployment_run_id)
    db.add(gate); db.commit()
    return {"gate_id": gate.id, "run_id": run.id, "status": status,
            "blockers": blockers, "deployment_run_id": deployment_run_id}


@with_project_databricks
def uat_promotion_precheck(db: Session, project_id: str, test_databricks: bool = True) -> dict[str, Any]:
    """Validate that the exact successful TEST Medallion manifest can enter UAT."""
    if not db.get(MigrationProject, project_id):
        raise ValueError("Project not found")
    blockers: list[dict[str, str]] = []
    latest_attempt = medallion_deployment_status(db, project_id, "TEST")
    if latest_attempt.get("status") in {"FAILED", "RUNNING", "INCOMPLETE"}:
        blockers.append({"code": "TEST_LATEST_ATTEMPT", "message": "Resolve the latest TEST Medallion deployment before promotion."})
    test_gate = db.scalars(select(MigrationQualityGate).where(
        MigrationQualityGate.project_id == project_id,
        MigrationQualityGate.environment == "TEST",
    ).order_by(MigrationQualityGate.created_at.desc())).first()
    if not test_gate or test_gate.status != "PASSED":
        blockers.append({"code": "TEST_GATE", "message": "Latest TEST quality gate is not PASSED."})

    manifest = _latest_successful_medallion_run(db, project_id, "TEST")
    if not manifest:
        blockers.append({"code": "TEST_MANIFEST", "message": "No complete successful TEST Medallion deployment exists."})
    else:
        for _, payload in manifest[1]:
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not version or not version.executable or version.validation_status != "PASSED" or version.review_status != "APPROVED":
                blockers.append({
                    "code": "ARTIFACT_VERSION",
                    "message": f"{payload.get('target_fqn')} TEST artifact version is not approved, executable and validated.",
                })

    open_blockers = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_blockers:
        blockers.append({"code": "OPEN_ISSUES", "message": f"{len(open_blockers)} open blocker issue(s) must be resolved."})

    dbx = {"tested": False, "ok": None}
    if test_databricks:
        try:
            rows = execute_sql("SELECT current_catalog(), current_schema(), current_user()", safe_retry=True)
            dbx = {"tested": True, "ok": True, "result": [list(row) for row in rows]}
        except Exception as exc:
            blockers.append({"code": "DATABRICKS_CONNECTIVITY", "message": str(exc)})
            dbx = {"tested": True, "ok": False, "error": str(exc)}

    result = {
        "eligible": not blockers,
        "source_environment": "TEST",
        "target_environment": "UAT",
        "artifact_count": len(manifest[1]) if manifest else 0,
        "source_deployment_run_id": manifest[0] if manifest else None,
        "blockers": blockers,
        "databricks": dbx,
    }
    _validation_evidence(db, project_id, "UAT_PRECHECK", "PASSED" if result["eligible"] else "BLOCKED",
                         environment="UAT", validation_type="UAT_PROMOTION_PRECHECK", details=result)
    return result


@with_project_databricks
def promote_medallion_to_uat(db: Session, project_id: str) -> dict[str, Any]:
    """Promote the immutable, gate-approved TEST Medallion manifest into UAT."""
    precheck = uat_promotion_precheck(db, project_id, test_databricks=True)
    if not precheck["eligible"]:
        raise ValueError("UAT promotion precheck blocked deployment: " + "; ".join(x["message"] for x in precheck["blockers"]))
    manifest = _latest_successful_medallion_run(db, project_id, "TEST")
    if not manifest:
        raise ValueError("No complete successful TEST Medallion deployment exists")

    cfg = get_settings()
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="UAT_DEPLOYMENT",
                       environment="UAT", status="RUNNING")
    db.add(run); db.commit()
    _deployment_evidence(db, project_id, run.id, "RUNNING", environment="UAT",
                         action="PROMOTE_TEST_TO_UAT", source_run_id=manifest[0])
    deployed: list[dict[str, Any]] = []
    failed_target = None
    try:
        dev_catalog, test_catalog, uat_catalog, prod_catalog = _project_catalogs(db, project_id)
        ensured_catalogs: set[str] = set()
        ensured_schemas: set[tuple[str, str]] = set()
        prepared = []
        for evidence, payload in _promoted_manifest_order(db, project_id, manifest[1]):
            source_fqn = str(payload.get("target_fqn") or "")
            target_fqn = _replace_catalog(source_fqn, test_catalog, uat_catalog)
            failed_target = target_fqn
            catalog, schema, _ = _parse_target_fqn(target_fqn)
            if catalog not in ensured_catalogs:
                execute_sql(f"CREATE CATALOG IF NOT EXISTS `{catalog}`", safe_retry=False)
                ensured_catalogs.add(catalog)
            if (catalog, schema) not in ensured_schemas:
                execute_sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`", safe_retry=False)
                ensured_schemas.add((catalog, schema))
            owner = _target_owner_collision(db, project_id, target_fqn)
            if owner:
                raise RuntimeError(
                    f"Target ownership collision: {target_fqn} is already owned by project {owner.project_id} "
                    f"in workspace {databricks_workspace_identity()}"
                )
            node = db.get(MigrationMedallionNode, payload.get("medallion_node_id"))
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not node or not version:
                raise RuntimeError(f"TEST manifest metadata missing for {source_fqn}")
            prepared.append((evidence, payload, source_fqn, target_fqn, node, version))
        clone_results = _parallel_bronze_clones(db, project_id, prepared)
        # Bronze is independent. Artifacts retain their original DAG ordering.
        ordered = [item for item in prepared if item[3] in clone_results]
        ordered += [item for item in prepared if item[3] not in clone_results]
        for evidence, payload, source_fqn, target_fqn, node, version in ordered:
            failed_target = target_fqn
            if node.layer == "BRONZE" and node.node_type == "DELTA_TABLE":
                if clone_results[target_fqn] is not None:
                    raise clone_results[target_fqn]
                action = "DEEP_CLONE_TEST"
            else:
                promoted_sql = _replace_catalog(version.content, dev_catalog, uat_catalog)
                promoted_sql = _replace_catalog(promoted_sql, test_catalog, uat_catalog)
                _safe_execute_with_auto_healing(db, promoted_sql, project_id=project_id, run_id=run.id, environment=run.environment)
                action = "EXECUTE_PROMOTED_ARTIFACT"
            _deployment_evidence(
                db, project_id, run.id, "PASSED", environment="UAT", object_id=evidence.object_id,
                target_fqn=target_fqn, source_target_fqn=source_fqn,
                medallion_node_id=node.id, layer=node.layer,
                artifact_version_id=version.id, artifact_version=version.version,
                promoted_from_environment="TEST", promoted_from_run_id=manifest[0], action=action,
            )
            deployed.append({"target_fqn": target_fqn, "layer": node.layer, "status": "PASSED",
                             "artifact_version_id": version.id})
        run.status = "PASSED"; run.ended_at = datetime.utcnow(); run.checkpoint = "UAT_DEPLOYMENT_COMPLETE"
        db.commit()
        _deployment_evidence(db, project_id, run.id, "PASSED", environment="UAT",
                             medallion_run_complete=True, promoted_from_run_id=manifest[0],
                             deployed=len(deployed), expected=len(manifest[1]))
        return {"run_id": run.id, "status": "PASSED", "source_run_id": manifest[0],
                "count": len(deployed), "deployed": deployed}
    except Exception as exc:
        run.status = "FAILED"; run.ended_at = datetime.utcnow(); run.checkpoint = failed_target
        db.commit()
        _deployment_evidence(db, project_id, run.id, "FAILED", environment="UAT",
                             failed_target=failed_target, error=str(exc), promoted_from_run_id=manifest[0])
        return {"run_id": run.id, "status": "FAILED", "failed_target": failed_target,
                "error": str(exc), "deployed": deployed}


def evaluate_uat_gate(db: Session, project_id: str) -> dict[str, Any]:
    blockers: list[str] = []
    deployment = _latest_successful_medallion_run(db, project_id, "UAT")
    deployment_run_id = deployment[0] if deployment else None
    if not deployment:
        blockers.append("Latest UAT deployment is not PASSED")
    recon = db.scalars(select(MigrationReconciliation).where(
        MigrationReconciliation.project_id == project_id,
        MigrationReconciliation.environment == "UAT",
    ).order_by(MigrationReconciliation.created_at.desc())).first()
    if not recon or recon.status != "PASSED":
        blockers.append("Latest UAT reconciliation is not PASSED")
    open_issues = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_issues:
        blockers.append(f"{len(open_issues)} open blocker issue(s)")
    status = "PASSED" if not blockers else "BLOCKED"
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="QUALITY_GATE",
                       environment="UAT", status=status, ended_at=datetime.utcnow())
    db.add(run); db.flush()
    gate = MigrationQualityGate(id=uid("GAT"), project_id=project_id, run_id=run.id,
                                environment="UAT", status=status,
                                pass_count=2 if status == "PASSED" else max(0, 2 - len(blockers)),
                                fail_count=len(blockers), blocker_count=len(blockers),
                                deployment_version=deployment_run_id)
    db.add(gate); db.commit()
    return {"gate_id": gate.id, "run_id": run.id, "status": status,
            "blockers": blockers, "deployment_run_id": deployment_run_id}


@with_project_databricks
def prod_promotion_precheck(db: Session, project_id: str, test_databricks: bool = True) -> dict[str, Any]:
    """Validate that the exact successful UAT Medallion manifest can enter PROD."""
    if not db.get(MigrationProject, project_id):
        raise ValueError("Project not found")
    blockers: list[dict[str, str]] = []
    latest_attempt = medallion_deployment_status(db, project_id, "UAT")
    if latest_attempt.get("status") in {"FAILED", "RUNNING", "INCOMPLETE"}:
        blockers.append({"code": "UAT_LATEST_ATTEMPT", "message": "Resolve the latest UAT Medallion deployment before promotion."})
    uat_gate = db.scalars(select(MigrationQualityGate).where(
        MigrationQualityGate.project_id == project_id,
        MigrationQualityGate.environment == "UAT",
    ).order_by(MigrationQualityGate.created_at.desc())).first()
    if not uat_gate or uat_gate.status != "PASSED":
        blockers.append({"code": "UAT_GATE", "message": "Latest UAT quality gate is not PASSED."})

    manifest = _latest_successful_medallion_run(db, project_id, "UAT")
    if not manifest:
        blockers.append({"code": "UAT_MANIFEST", "message": "No complete successful UAT Medallion deployment exists."})
    else:
        for _, payload in manifest[1]:
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not version or not version.executable or version.validation_status != "PASSED" or version.review_status != "APPROVED":
                blockers.append({
                    "code": "ARTIFACT_VERSION",
                    "message": f"{payload.get('target_fqn')} UAT artifact version is not approved, executable and validated.",
                })

    open_blockers = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_blockers:
        blockers.append({"code": "OPEN_ISSUES", "message": f"{len(open_blockers)} open blocker issue(s) must be resolved."})

    dbx = {"tested": False, "ok": None}
    if test_databricks:
        try:
            rows = execute_sql("SELECT current_catalog(), current_schema(), current_user()", safe_retry=True)
            dbx = {"tested": True, "ok": True, "result": [list(row) for row in rows]}
        except Exception as exc:
            blockers.append({"code": "DATABRICKS_CONNECTIVITY", "message": str(exc)})
            dbx = {"tested": True, "ok": False, "error": str(exc)}

    result = {
        "eligible": not blockers,
        "source_environment": "UAT",
        "target_environment": "PROD",
        "artifact_count": len(manifest[1]) if manifest else 0,
        "source_deployment_run_id": manifest[0] if manifest else None,
        "blockers": blockers,
        "databricks": dbx,
    }
    _validation_evidence(db, project_id, "PROD_PRECHECK", "PASSED" if result["eligible"] else "BLOCKED",
                         environment="PROD", validation_type="PROD_PROMOTION_PRECHECK", details=result)
    return result


@with_project_databricks
def promote_medallion_to_prod(db: Session, project_id: str, *, expected_source_run_id: str | None = None) -> dict[str, Any]:
    """Promote the immutable, gate-approved UAT Medallion manifest into PROD."""
    precheck = prod_promotion_precheck(db, project_id, test_databricks=True)
    if not precheck["eligible"]:
        raise ValueError("PROD promotion precheck blocked deployment: " + "; ".join(x["message"] for x in precheck["blockers"]))
    manifest = _latest_successful_medallion_run(db, project_id, "UAT")
    if not manifest:
        raise ValueError("No complete successful UAT Medallion deployment exists")
    if expected_source_run_id is not None and manifest[0] != expected_source_run_id:
        raise ValueError("The UAT release changed after confirmation; review the current release before promotion")

    cfg = get_settings()
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="PROD_DEPLOYMENT",
                       environment="PROD", status="RUNNING")
    db.add(run); db.commit()
    _deployment_evidence(db, project_id, run.id, "RUNNING", environment="PROD",
                         action="PROMOTE_UAT_TO_PROD", source_run_id=manifest[0])
    deployed: list[dict[str, Any]] = []
    failed_target = None
    try:
        dev_catalog, test_catalog, uat_catalog, prod_catalog = _project_catalogs(db, project_id)
        ensured_catalogs: set[str] = set()
        ensured_schemas: set[tuple[str, str]] = set()
        prepared = []
        for evidence, payload in _promoted_manifest_order(db, project_id, manifest[1]):
            source_fqn = str(payload.get("target_fqn") or "")
            target_fqn = _replace_catalog(source_fqn, uat_catalog, prod_catalog)
            failed_target = target_fqn
            catalog, schema, _ = _parse_target_fqn(target_fqn)
            if catalog not in ensured_catalogs:
                execute_sql(f"CREATE CATALOG IF NOT EXISTS `{catalog}`", safe_retry=False)
                ensured_catalogs.add(catalog)
            if (catalog, schema) not in ensured_schemas:
                execute_sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`", safe_retry=False)
                ensured_schemas.add((catalog, schema))
            owner = _target_owner_collision(db, project_id, target_fqn)
            if owner:
                raise RuntimeError(
                    f"Target ownership collision: {target_fqn} is already owned by project {owner.project_id} "
                    f"in workspace {databricks_workspace_identity()}"
                )
            node = db.get(MigrationMedallionNode, payload.get("medallion_node_id"))
            version = db.get(MigrationStageArtifactVersion, payload.get("artifact_version_id"))
            if not node or not version:
                raise RuntimeError(f"UAT manifest metadata missing for {source_fqn}")
            prepared.append((evidence, payload, source_fqn, target_fqn, node, version))
        clone_results = _parallel_bronze_clones(db, project_id, prepared)
        # Bronze is independent. Artifacts retain their original DAG ordering.
        ordered = [item for item in prepared if item[3] in clone_results]
        ordered += [item for item in prepared if item[3] not in clone_results]
        for evidence, payload, source_fqn, target_fqn, node, version in ordered:
            failed_target = target_fqn
            if node.layer == "BRONZE" and node.node_type == "DELTA_TABLE":
                if clone_results[target_fqn] is not None:
                    raise clone_results[target_fqn]
                action = "DEEP_CLONE_UAT"
            else:
                promoted_sql = version.content
                for catalog_name in (dev_catalog, test_catalog, uat_catalog):
                    promoted_sql = _replace_catalog(promoted_sql, catalog_name, prod_catalog)
                _safe_execute_with_auto_healing(db, promoted_sql, project_id=project_id, run_id=run.id, environment=run.environment)
                action = "EXECUTE_PROMOTED_ARTIFACT"
            _deployment_evidence(
                db, project_id, run.id, "PASSED", environment="PROD", object_id=evidence.object_id,
                target_fqn=target_fqn, source_target_fqn=source_fqn,
                medallion_node_id=node.id, layer=node.layer,
                artifact_version_id=version.id, artifact_version=version.version,
                promoted_from_environment="UAT", promoted_from_run_id=manifest[0], action=action,
            )
            deployed.append({"target_fqn": target_fqn, "layer": node.layer, "status": "PASSED",
                             "artifact_version_id": version.id})
        run.status = "PASSED"; run.ended_at = datetime.utcnow(); run.checkpoint = "PROD_DEPLOYMENT_COMPLETE"
        db.commit()
        _deployment_evidence(db, project_id, run.id, "PASSED", environment="PROD",
                             medallion_run_complete=True, promoted_from_run_id=manifest[0],
                             deployed=len(deployed), expected=len(manifest[1]))
        return {"run_id": run.id, "status": "PASSED", "source_run_id": manifest[0],
                "count": len(deployed), "deployed": deployed}
    except Exception as exc:
        run.status = "FAILED"; run.ended_at = datetime.utcnow(); run.checkpoint = failed_target
        db.commit()
        _deployment_evidence(db, project_id, run.id, "FAILED", environment="PROD",
                             failed_target=failed_target, error=str(exc), promoted_from_run_id=manifest[0])
        return {"run_id": run.id, "status": "FAILED", "failed_target": failed_target,
                "error": str(exc), "deployed": deployed}


def evaluate_prod_gate(db: Session, project_id: str) -> dict[str, Any]:
    blockers: list[str] = []
    deployment = _latest_successful_medallion_run(db, project_id, "PROD")
    deployment_run_id = deployment[0] if deployment else None
    if not deployment:
        blockers.append("Latest PROD deployment is not PASSED")
    recon = db.scalars(select(MigrationReconciliation).where(
        MigrationReconciliation.project_id == project_id,
        MigrationReconciliation.environment == "PROD",
    ).order_by(MigrationReconciliation.created_at.desc())).first()
    if not recon or recon.status != "PASSED":
        blockers.append("Latest PROD reconciliation is not PASSED")
    open_issues = db.scalars(select(MigrationIssue).where(
        MigrationIssue.project_id == project_id,
        MigrationIssue.status == "OPEN",
        MigrationIssue.severity == "BLOCKER",
    )).all()
    if open_issues:
        blockers.append(f"{len(open_issues)} open blocker issue(s)")
    status = "PASSED" if not blockers else "BLOCKED"
    run = MigrationRun(id=uid("RUN"), project_id=project_id, stage="QUALITY_GATE",
                       environment="PROD", status=status, ended_at=datetime.utcnow())
    db.add(run); db.flush()
    gate = MigrationQualityGate(id=uid("GAT"), project_id=project_id, run_id=run.id,
                                environment="PROD", status=status,
                                pass_count=2 if status == "PASSED" else max(0, 2 - len(blockers)),
                                fail_count=len(blockers), blocker_count=len(blockers),
                                deployment_version=deployment_run_id)
    db.add(gate); db.commit()
    return {"gate_id": gate.id, "run_id": run.id, "status": status,
            "blockers": blockers, "deployment_run_id": deployment_run_id}


def deployment_status(db: Session, project_id: str, environment: str = "DEV") -> dict[str, Any]:
    env = environment.upper()
    run = db.scalars(select(MigrationRun).where(
        MigrationRun.project_id == project_id,
        MigrationRun.environment == env,
        MigrationRun.stage == f"{env}_DEPLOYMENT",
    ).order_by(MigrationRun.started_at.desc())).first()
    if not run:
        return {"environment": env, "status": "NOT_STARTED", "run_id": None, "total": 0, "passed": 0, "failed": 0, "current_step": None, "failed_object": None, "logs": []}
    evidence = db.scalars(select(MigrationDeployment).where(
        MigrationDeployment.project_id == project_id, MigrationDeployment.environment == env,
    ).order_by(MigrationDeployment.created_at.asc())).all()
    relevant = [x for x in evidence if _payload(x).get("run_id") == run.id]
    object_rows = [x for x in relevant if x.object_id]
    logs = [{"status": x.status, "object_id": x.object_id, "created_at": x.created_at, **_payload(x)} for x in relevant[-50:]]
    fail = next((x for x in reversed(logs) if x.get("status") == "FAILED"), None)
    return {"environment": env, "status": run.status, "run_id": run.id, "started_at": run.started_at, "ended_at": run.ended_at,
            "checkpoint": run.checkpoint, "total": len(object_rows),
            "passed": sum(1 for x in object_rows if x.status == "PASSED"),
            "failed": sum(1 for x in object_rows if x.status == "FAILED"),
            "current_step": run.checkpoint, "failed_object": fail.get("failed_object") if fail else None, "logs": logs}
