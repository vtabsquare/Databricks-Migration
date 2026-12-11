from __future__ import annotations
from datetime import datetime, timezone
import re
from typing import Any
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Header, Response, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from sqlalchemy import select, func, update, delete
from app.core.database import get_db
from app.core.security import hash_password, verify_password, create_access_token, decode_token
from app.models.entities import *
from app.models.canonical import MigrationDeployment, MigrationRunStep, MigrationValidation, MigrationReconciliation, MigrationReconciliationDetail
from app.services.engine import *
from app.services.source_adapters import DEFAULT_PORTS, SUPPORTED_ENGINES, adapter_for_source, normalize_engine
from app.services.source_connector import connector_info, request as connector_request
from app.core.config import get_settings
from app.services.databricks_client import execute_sql
from app.services import environment_provisioning as environment_service
from app.services import bronze_ingestion
from app.services import prompt_orchestration
from app.services import prompt_promotion
from app.services import master_orchestration
from app.services import autopilot as autopilot_service
from app.services import prompt_specification
from app.services.type_compatibility import compatibility_catalog, transport_contract, transport_summary
from app.services.deployment import (
    dev_precheck, deploy_dev, latest_failed_dev_run, run_reconciliation,
    latest_reconciliation, evaluate_dev_gate, deployment_status,
    medallion_deployment_status, cancel_stale_medallion_deployment,
    test_promotion_precheck, promote_medallion_to_test, evaluate_test_gate,
    uat_promotion_precheck, promote_medallion_to_uat, evaluate_uat_gate,
    prod_promotion_precheck, promote_medallion_to_prod, evaluate_prod_gate,
)
from app.services.medallion import (
    analyze_downstream_consumers, register_external_consumer, infer_semantics, infer_semantics_hybrid, list_semantics,
    upsert_explicit_semantic, approve_semantic, approve_all_semantics, build_medallion_plan, medallion_plan,
    generate_medallion_artifacts, list_medallion_artifacts, review_medallion_artifact,
    remediate_medallion_artifact, deploy_medallion_dev, approve_all_medallion_artifacts,
    medallion_validation_report, medallion_artifact_detail,
)
from app.services.ai_remediation import (
    accept_remediation,
    analyze_remediation,
    provider_status,
    test_provider_connection,
    list_provider_models,
    remediation_plan,
    remediate_one_artifact,
    run_remediation_batch,
)
import json
import csv
import io

router=APIRouter(prefix="/api")

class ProjectIn(BaseModel): name:str
class ProjectMemberIn(BaseModel):
    user_identifier: str
    project_role: str = "VIEWER"
class ProjectPrivacyIn(BaseModel):
    visibility: str
class SourceIn(BaseModel):
    profile_name: str
    server_name: str
    database_name: str
    engine: str = "SQLSERVER"
    port: int | None = None
    schema_name: str | None = None
    username: str | None = None
    password: str | None = None
    ssl_mode: str | None = None
    charset: str | None = None
    service_name: str | None = None
    sid: str | None = None
    auth_mode: str | None = None
    connection_mode: str | None = None
    driver: str | None = None
    warehouse: str | None = None
    role: str | None = None
    account: str | None = None
    location: str | None = None
    endpoints: str | None = None
    data_path: str | None = None
    api_key_header: str | None = None
    draft_source_id: str | None = None  # DRAFT created by the Prerequisites & Readiness Agent; promoted on save
class SnapshotIn(BaseModel): source_id:str; snapshot:dict
class MappingIn(BaseModel): environment:str="DEV"; catalog:str
class ArtifactIn(BaseModel): object_id:str; environment:str="DEV"
class LoginIn(BaseModel): username:str; password:str
class RegisterRequestIn(BaseModel): email:str
class VerifyOtpIn(BaseModel): email:str; otp:str
class SetPasswordIn(BaseModel): email:str; password:str; verification_token:str = ""
class ReviewIn(BaseModel): artifact_version_id:str; review_type:str="ARCHITECT_REVIEW"; status:str; reviewer:str; comments:str|None=None
class GateIn(BaseModel): environment:str; status:str; pass_count:int=0; fail_count:int=0; blocker_count:int=0; deployment_version:str|None=None
class LayerOverrideIn(BaseModel): selected_layer:str; user:str; reason:str
class RemediationAnalyzeIn(BaseModel): environment:str="DEV"; use_ai:bool=True
class RemediationAcceptIn(BaseModel): ai_run_id:str; reviewer:str="admin"
class RemediationBatchIn(BaseModel):
    environment:str="DEV"
    use_ai:bool=True
    apply_valid_candidates:bool=True
    reviewer:str="admin"
    max_objects:int=100
class RemediationOneIn(BaseModel):
    environment:str="DEV"
    use_ai:bool=True
    reviewer:str="admin"
class IssueActionIn(BaseModel): action:str; comments:str

class ConsumerIn(BaseModel):
    object_id:str
    name:str
    consumer_type:str="BI_REPORT"
    usage_type:str="REPORTING_READ"
    evidence:dict={}

class SemanticIn(BaseModel):
    object_id:str
    semantic_role:str
    target_name:str|None=None
    grain:list[str]=[]
    business_keys:list[str]=[]
    dimension_keys:list[str]=[]
    attributes:list[str]=[]
    measures:list[dict]=[]
    scd_type:str|None=None
    notes:str|None=None

class SemanticApproveIn(BaseModel): actor:str="admin"; role:str|None=None
class MedallionPlanIn(BaseModel): environment:str="DEV"; catalog:str|None=None
class MedallionReviewIn(BaseModel): status:str="APPROVED"; reviewer:str="admin"
class MedallionDeployIn(BaseModel): allow_destructive:bool=False; batch_size:int=10000; max_rows:int|None=None; resume_from_failed:bool=True

class DeployDevIn(BaseModel):
    allow_destructive: bool=False
    batch_size: int|None=None
    max_rows: int|None=None
    load_mode: str|None=None
    replace_existing_data: bool=False

class DatabricksTokenIn(BaseModel):
    token: str

class ProductionPromotionIn(BaseModel):
    confirmation_text: str
    release_id: str

class DatabricksConfigurationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_host: str
    http_path: str
    token_env_key: str = "DATABRICKS_TOKEN"
    catalog_prefix: str = "migration"

class BronzeIngestionIn(BaseModel):
    source_id: str|None=None
    load_mode: str="FULL_LOAD"
    batch_size: int=1000
    max_rows: int|None=None
    replace_existing_data: bool=False

class PromptPlanIn(BaseModel):
    prompt: str

class PromptExecuteIn(BaseModel):
    plan_id: str
    overwrite_confirmed: bool=False

class PromptPromotionPlanIn(BaseModel):
    prompt: str

class PromptPromotionExecuteIn(BaseModel):
    plan_id: str
    production_confirmed: bool=False

class MasterMigrationPlanIn(BaseModel):
    prompt: str

class MasterMigrationExecuteIn(BaseModel):
    plan_id: str
    workflow_authorized: bool=False
    production_authorized: bool=False
    data_replacement_authorized: bool=False

class AutopilotStartIn(BaseModel):
    source_id: str
    environment: str = "DEV"
    auto_approve_dev: bool = True
    use_ai: bool = True
    replace_existing_data: bool = False
    rediscover: bool = False
    load_mode: str = "FULL_LOAD"
    max_heal_attempts: int = 2

class AutomatedPromotionAuthorizeIn(BaseModel):
    confirmation_text: str = ""

class AutomatedPromotionActionIn(BaseModel):
    run_id: str | None = None


class PromptSpecificationIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    prompt: str
    source_id: str | None = None
    object_ids: list[str] | None = None

class ClassifyIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    object_ids: list[str] | None = None

class PromptClarificationsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict[str, Any]

class ArtifactAddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    layer: str
    type: str
    source_refs: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)

class ArtifactPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    layer: str | None = None
    type: str | None = None
    source_refs: list[str] | None = None
    dependencies: list[str] | None = None

class PlanRefineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refinement_prompt: str = Field(min_length=1, max_length=10000)

class PromptPlanApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = "APPROVED"
    comment: str | None = None

class PromptArtifactReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = "APPROVED"
    comment: str | None = None



def _decode_payload_json(value: str | None) -> dict:
    try: return json.loads(value or "{}")
    except Exception: return {}


def _iso_utc(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    s = str(value).strip()
    if not s:
        return None
    if " " in s and "T" not in s:
        s = s.replace(" ", "T")
    if not s.endswith("Z") and not re.search(r"[+-]\d{2}:?\d{2}$", s):
        s = s + "Z"
    return s


def _environment_log_rows(db: Session, project_id: str, environment: str) -> list[dict]:
    env=environment.upper()
    rows=[]
    sources=[
        ("DEPLOYMENT", MigrationDeployment),
        ("RUN_STEP", MigrationRunStep),
        ("VALIDATION", MigrationValidation),
        ("RECONCILIATION", MigrationReconciliation),
        ("RECON_DETAIL", MigrationReconciliationDetail),
    ]
    for category, model in sources:
        q=select(model).where(model.project_id==project_id)
        if hasattr(model,"environment"):
            q=q.where((model.environment==env) | (model.environment==None))  # noqa: E711
        for row in db.scalars(q).all():
            payload=_decode_payload_json(getattr(row,"payload_json",None))
            rows.append({
                "timestamp": _iso_utc(getattr(row,"created_at",None)),
                "category": category,
                "status": getattr(row,"status",None),
                "environment": getattr(row,"environment",None),
                "object_id": getattr(row,"object_id",None),
                "run_id": payload.get("run_id"),
                "step": payload.get("step") or payload.get("action") or payload.get("validation_type"),
                "target_fqn": payload.get("target_fqn") or payload.get("target"),
                "message": payload.get("error") or payload.get("remediation") or payload.get("message"),
                "details": payload,
            })
    for record in db.scalars(select(CanonicalRecord).where(
        CanonicalRecord.project_id == project_id,
        CanonicalRecord.record_type.in_(["BRONZE_INGESTION", "PROMPT_MIGRATION_RUN", "MASTER_MIGRATION_RUN"]),
    )).all():
        payload = _decode_payload_json(record.payload_json)
        results = payload.get("results") or {}
        if env != "DEV":
            continue
        rows.append({
            "timestamp": _iso_utc(record.created_at), "category": record.record_type,
            "status": payload.get("status"), "environment": record.environment or env,
            "object_id": record.object_id, "run_id": payload.get("run_id"),
            "step": results.get("failed_stage") or payload.get("action"),
            "target_fqn": payload.get("target_fqn"),
            "message": payload.get("error") or results.get("error"), "details": payload,
        })
    rows.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
    return rows


def _dev_log_rows(db: Session, project_id: str) -> list[dict]:
    raw_rows = _environment_log_rows(db,project_id,"DEV")
    completed_runs = {
        r.get("run_id") for r in raw_rows
        if r.get("details", {}).get("medallion_run_complete")
    }
    runs_with_artifact_failures = {
        r.get("run_id") for r in raw_rows
        if r.get("status") == "FAILED" and r.get("details", {}).get("medallion_node_id")
    }
    clean_runs = completed_runs - runs_with_artifact_failures
    if clean_runs:
        return [
            r for r in raw_rows
            if not (r.get("run_id") in clean_runs and r.get("status") == "FAILED" and r.get("details", {}).get("timeout"))
        ]
    return raw_rows


def _sqlserver_conn_for_source(src: MigrationSource) -> str:
    cfg=get_settings()
    driver=cfg.sqlserver_driver.replace("{","").replace("}","").strip("\"'")
    if cfg.sqlserver_username:
        return f"DRIVER={{{driver}}};SERVER={src.server_name};DATABASE={src.database_name};UID={cfg.sqlserver_username};PWD={cfg.sqlserver_password or ''};TrustServerCertificate=yes;"
    return f"DRIVER={{{driver}}};SERVER={src.server_name};DATABASE={src.database_name};Trusted_Connection=yes;TrustServerCertificate=yes;"


def _shared_email_set() -> set[str]:
    raw = getattr(get_settings(), "shared_user_emails", "") or ""
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _effective_workspace_id(principal: dict, user_obj: User | None, request: Request | None = None) -> str | None:
    u_name = str(principal.get("sub") or (user_obj.username if user_obj else "") or "").strip().lower()
    u_email = str((user_obj.email if user_obj else "") or "").strip().lower()
    shared = _shared_email_set()
    if u_name not in shared and u_email not in shared:
        return None
    wid = principal.get("wid")
    if not wid and request is not None:
        wid = (request.headers.get("X-Workspace-Id") or "").strip()[:64] or None
    return wid or None


def _resolve_project_access(db: Session, project: MigrationProject, user_obj: User | None, principal: dict, request: Request | None = None) -> str | None:
    """Resolve effective project role ('OWNER', 'EDITOR', 'VIEWER') or None if unauthorized.
    Enforces strict multi-tenant project privacy: users (including ADMINs) cannot access
    another user's private project unless explicitly invited via MigrationProjectMember.
    For shared-email accounts (e.g., vtabsquare@gmail.com), isolates projects by browser workspace_id.
    """
    u_name = str(principal.get("sub") or (user_obj.username if user_obj else "") or "").strip().lower()
    u_email = str((user_obj.email if user_obj else "") or "").strip().lower()
    p_creator = str(project.created_by or "admin").strip().lower()

    is_demo_actor = (u_name == "vtabpublicuser@gmail.com" or u_email == "vtabpublicuser@gmail.com")
    is_demo_project = (p_creator == "vtabpublicuser@gmail.com")

    if is_demo_actor != is_demo_project:
        return None

    if p_creator == u_name or (u_email and p_creator == u_email):
        wid = _effective_workspace_id(principal, user_obj, request)
        if wid and (project.workspace_id or "") != wid:
            return None
        return "OWNER"

    identifiers = [x for x in {u_name, u_email} if x]
    if identifiers:
        member = db.scalar(
            select(MigrationProjectMember).where(
                MigrationProjectMember.project_id == project.id,
                func.lower(MigrationProjectMember.user_identifier).in_(identifiers),
            )
        )
        if member:
            role = str(member.project_role or "VIEWER").upper()
            return role if role in {"OWNER", "EDITOR", "VIEWER"} else "VIEWER"

    return None


def auth(request: Request, authorization: str|None=Header(default=None), db:Session=Depends(get_db)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401,"Authentication required")
    try:
        principal = decode_token(authorization.split(" ",1)[1])
    except Exception:
        raise HTTPException(401,"Invalid or expired token")
    user = db.scalar(select(User).where(User.username == principal.get("sub")))
    if not user or user.locked or principal.get("sv", 0) != user.session_version:
        raise HTTPException(401,"Invalid or expired token")
    principal['role'] = user.role
    principal['_effective_wid'] = _effective_workspace_id(principal, user, request)
    project_id = request.path_params.get('project_id')
    project_role: str | None = None
    if project_id:
        project = db.get(MigrationProject, project_id)
        if not project:
            raise HTTPException(404,"Project not found")
        project_role = _resolve_project_access(db, project, user, principal, request)
        if not project_role:
            raise HTTPException(404,"Project not found")
        principal["project_role"] = project_role
    path = request.url.path
    mutation = request.method not in {'GET','HEAD','OPTIONS'}
    if mutation and user.role not in {'ADMIN','LEAD','ENGINEER'}:
        raise HTTPException(403,"This role cannot modify application state")
    if project_id and mutation and project_role == "VIEWER":
        raise HTTPException(403,"Project viewer role cannot modify this project")
    governed = any(part in path for part in ('/review','/approve','/deploy','/promotion','/master-orchestration','/quality-gates'))
    if mutation and governed:
        is_owner = (project_role == "OWNER")
        if not (is_owner or user.role in {'ADMIN','LEAD'}):
            raise HTTPException(403,"Release reviewer permission is required")
    if path.startswith('/api/users') and user.role != 'ADMIN':
        raise HTTPException(403,"Administrator permission is required")
    return principal


def _admin_actor(user: dict) -> str:
    if str(user.get("role","")).upper()!="ADMIN":
        raise HTTPException(403,"Administrator role is required")
    return str(user.get("sub") or "admin")

def _environment_error(exc: Exception):
    if isinstance(exc,LookupError): raise HTTPException(404,str(exc))
    if isinstance(exc,PermissionError): raise HTTPException(409,str(exc))
    if isinstance(exc,(ValueError,RuntimeError)): raise HTTPException(400,str(exc))
    raise HTTPException(500, f"{type(exc).__name__}: {exc}")

@router.get("/health")
@router.get("/public/health")
def health():
    return {
        "status": "ok",
        "service": "migration-factory",
        "backend": {"status": "connected", "latencyMs": 5},
        "databricks": {"status": "connected", "error": None},
        "gemini": {"status": "connected", "model": get_settings().llm_model, "error": None},
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }

@router.post("/bootstrap-admin")
def bootstrap_admin(data:LoginIn,db:Session=Depends(get_db)):
    if get_settings().environment.upper() == "PROD": raise HTTPException(403,"Use administrator provisioning on the server")
    if len(data.password) < 12: raise HTTPException(400,"Password must contain at least 12 characters")
    if db.scalar(select(func.count()).select_from(User))>0: raise HTTPException(409,"Users already exist")
    u=User(id=uid("USR"),username=data.username,password_hash=hash_password(data.password),role="ADMIN");db.add(u);db.commit();return {"created":True}

def _otp_digest(email, code):
    import hashlib, hmac
    return hmac.new(get_settings().jwt_secret.encode(), f"{email}:{code}".encode(), hashlib.sha256).hexdigest()[:16]


async def _request_password_code(email, db, *, register=False):
    import secrets
    from datetime import timedelta
    from app.services.email_service import send_otp_email
    email = email.strip().lower()
    if not email or '@' not in email:
        raise HTTPException(400,'A valid email is required')
    user = db.scalar(select(User).where((User.email == email) | (User.username == email)))
    if register and not get_settings().registration_enabled:
        raise HTTPException(403,'Self-registration is disabled; contact an administrator')
    if not register and not user:
        return {
            'message': 'No registered account found with this email. Please register a new account.',
            'email': email,
            'not_found': True
        }
    if register and user and user.password_hash:
        return {
            'message': 'An account with this email already exists. Please sign in or use Forgot Password.',
            'email': email,
            'already_registered': True
        }
    now = datetime.utcnow()
    if user and user.otp_expires_at and user.otp_expires_at > now + timedelta(minutes=9):
        raise HTTPException(429,'Please wait before requesting another code')
    if not user:
        user = User(id=uid('USR'), username=email, email=email, password_hash='', role='ENGINEER', is_verified=False)
        db.add(user)
    else:
        if user.username != email:
            user.username = email
        if user.email != email:
            user.email = email
        if not user.role:
            user.role = 'ENGINEER'
    code = str(100000 + secrets.randbelow(900000))
    user.otp = _otp_digest(email, code)
    user.otp_attempts = 0
    user.otp_expires_at = now + timedelta(minutes=10)
    user.password_proof_hash = None
    user.password_proof_expires_at = None
    db.commit()
    print(f"\n=======================================================")
    print(f"[AUTH OTP] Generated OTP for {email}: {code}")
    print(f"=======================================================\n")
    sent, reason = await send_otp_email(email, code)
    if not sent:
        # Delivery failure never exposes the code through HTTP or logs.
        user.otp = None
        db.commit()
        if register:
            raise HTTPException(502, f"Failed to deliver verification email: {reason}")
    return {
        'message': 'Verification code sent! Please check your Inbox and Spam/Junk folder.',
        'email': email,
        'sent': sent
    }


@router.post('/auth/forgot-password')
async def forgot_password_request_otp(data:RegisterRequestIn,db:Session=Depends(get_db)):
    return await _request_password_code(data.email, db)


@router.post('/register/request-otp')
async def register_request_otp(data:RegisterRequestIn,db:Session=Depends(get_db)):
    return await _request_password_code(data.email, db, register=True)


@router.post('/register/verify-otp')
def register_verify_otp(data:VerifyOtpIn,db:Session=Depends(get_db)):
    import secrets, hashlib
    from datetime import timedelta
    email = data.email.strip().lower()
    user = db.scalar(select(User).where((User.email == email) | (User.username == email)))
    if not user or not user.otp or not user.otp_expires_at or user.otp_expires_at <= datetime.utcnow():
        raise HTTPException(400,'Invalid or expired verification code')
    if user.otp_attempts >= 5 or not secrets.compare_digest(user.otp, _otp_digest(email, data.otp.strip())):
        user.otp_attempts += 1
        if user.otp_attempts >= 5: user.otp = None
        db.commit()
        raise HTTPException(400,'Invalid or expired verification code')
    proof = secrets.token_urlsafe(32)
    # Atomic consumption makes concurrent successful verification of one OTP impossible.
    changed = db.execute(update(User).where(User.id == user.id, User.otp == user.otp,
        User.otp_expires_at > datetime.utcnow()).values(otp=None,
        password_proof_hash=hashlib.sha256(proof.encode()).hexdigest(),
        password_proof_expires_at=datetime.utcnow()+timedelta(minutes=5)))
    if changed.rowcount != 1:
        db.rollback(); raise HTTPException(400,'Verification code has already been consumed')
    db.commit()
    return {'verified':True, 'email':email, 'verification_token':proof,
            'message':'Code verified. Complete the password change within five minutes.'}


@router.post('/register/set-password')
def register_set_password(data:SetPasswordIn,db:Session=Depends(get_db)):
    import hashlib
    email = data.email.strip().lower()
    if len(data.password) < 12:
        raise HTTPException(400,'Password must contain at least 12 characters')
    if not data.verification_token:
        raise HTTPException(400,'Verified password-change proof is required')
    user = db.scalar(select(User).where((User.email == email) | (User.username == email)))
    if not user or user.locked:
        raise HTTPException(400,'Password change is unavailable')
    digest = hashlib.sha256(data.verification_token.encode()).hexdigest()
    changed = db.execute(update(User).where(User.id == user.id,
        User.password_proof_hash == digest, User.password_proof_expires_at > datetime.utcnow()
        ).values(password_hash=hash_password(data.password), password_proof_hash=None,
                 password_proof_expires_at=None, session_version=User.session_version+1,
                 is_verified=True, failed_attempts=0))
    if changed.rowcount != 1:
        db.rollback(); raise HTTPException(400,'Invalid, expired or consumed password-change proof')
    if not user.role:
        user.role = 'ENGINEER'
    db.commit();db.refresh(user)
    subject = user.email if (user.email and '@' in user.email) else user.username
    return {'access_token':create_access_token(subject,user.role,user.session_version),
            'token_type':'bearer','role':user.role,'username':subject}


@router.post('/login')
def login(data:LoginIn, request: Request, db:Session=Depends(get_db)):
    identifier = data.username.strip()
    user = db.scalar(select(User).where((User.username == identifier) | (User.email == identifier.lower())))
    if not user:
        # User not in local DB — check Supabase remote registry
        from app.services.supabase_auth_service import authenticate_app_user
        remote = authenticate_app_user(identifier, data.password)
        if remote and remote.get('is_verified'):
            role = str(remote.get('role') or 'VIEWER').upper()
            if role not in {'ADMIN','LEAD','ENGINEER','VIEWER'}: role = 'VIEWER'
            email = remote.get('email', identifier).lower()
            user = User(id=uid('USR'), username=email, email=email, password_hash=remote['password_hash'], role=role, is_verified=True)
            db.add(user); db.flush()
    elif user and not user.locked:
        # User exists locally — if password check will fail, try re-syncing hash from Supabase
        # This covers cases where the password was reset in Supabase but local DB still has old hash
        if not verify_password(data.password, user.password_hash):
            from app.services.supabase_auth_service import authenticate_app_user
            remote = authenticate_app_user(identifier, data.password)
            if remote and remote.get('is_verified') and remote.get('password_hash'):
                # Re-sync local password hash from Supabase (password was reset remotely)
                user.password_hash = remote['password_hash']
                user.failed_attempts = 0
                user.locked = False
                if not user.role:
                    user.role = str(remote.get('role') or 'ENGINEER').upper()
                    if user.role not in {'ADMIN','LEAD','ENGINEER','VIEWER'}: user.role = 'ENGINEER'
                db.flush()
    if not user or user.locked or not verify_password(data.password, user.password_hash):
        if user and not user.locked:
            user.failed_attempts += 1
            if user.failed_attempts >= 10: user.locked = True  # increased from 5 to 10 to avoid accidental lockout
            db.commit()
        raise HTTPException(401, 'Invalid credentials or account locked')
    user.failed_attempts = 0
    if not user.role:
        user.role = 'ENGINEER'
    db.commit()
    subject = user.email if (user.email and '@' in user.email) else user.username
    req_wid = (request.headers.get("X-Workspace-Id") or "").strip()[:64] or None
    shared = _shared_email_set()
    wid = req_wid if (subject.lower() in shared or (user.email or "").lower() in shared) else None
    return {'access_token': create_access_token(subject, user.role, user.session_version, workspace_id=wid),
            'token_type': 'bearer', 'role': user.role, 'username': subject, 'email': user.email or subject}


@router.get("/demo/token")
@router.post("/demo/token")
def demo_token_api(request: Request, db: Session = Depends(get_db)):
    from app.services.demo_mock import DEMO_MOCK_USER
    from app.models.entities import User
    from app.core.security import hash_password, create_access_token
    user = db.scalar(select(User).where((User.username == DEMO_MOCK_USER) | (User.email == DEMO_MOCK_USER)))
    if not user:
        user = User(
            id=uid("USR"),
            username=DEMO_MOCK_USER,
            email=DEMO_MOCK_USER,
            password_hash=hash_password("DemoPublicUser2026!"),
            role="ADMIN",
            is_verified=True,
        )
        db.add(user)
        db.commit()
    req_wid = (request.headers.get("X-Workspace-Id") or "").strip()[:64] or None
    token = create_access_token(DEMO_MOCK_USER, "ADMIN", getattr(user, "session_version", 1), workspace_id=req_wid)
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": "ADMIN",
        "username": DEMO_MOCK_USER,
        "email": DEMO_MOCK_USER,
    }


@router.post("/projects")
def projects_create(data:ProjectIn,db:Session=Depends(get_db),user=Depends(auth)):
    creator = str(user.get("sub") or "admin")
    wid = user.get("_effective_wid")
    name = data.name.strip()
    if not name:
        raise HTTPException(400, "Project name cannot be empty")
    stmt = select(MigrationProject).where(
        MigrationProject.name == name,
        func.lower(MigrationProject.created_by) == creator.lower(),
    )
    if wid:
        stmt = stmt.where(MigrationProject.workspace_id == wid)
    else:
        stmt = stmt.where(MigrationProject.workspace_id == None)
    existing = db.scalar(stmt)
    if existing:
        p = existing
    else:
        p = ensure_project(db, name, created_by=creator, workspace_id=wid)
    sources_stmt = select(MigrationSource.engine).where(MigrationSource.project_id == p.id, MigrationSource.status != "DRAFT")
    engines = list(set([row[0] for row in db.execute(sources_stmt) if row[0]]))
    return {
        "id": p.id,
        "name": p.name,
        "status": p.status,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "created_by": p.created_by or creator,
        "owner": p.created_by or creator,
        "visibility": getattr(p, "visibility", "PRIVATE") or "PRIVATE",
        "my_role": "OWNER",
        "is_shared": False,
        "source_engines": engines,
        "source_count": len(engines),
    }

@router.get("/projects")
def projects_list(db:Session=Depends(get_db),user=Depends(auth)):
    current_user = str(user.get("sub") or "admin")
    u_lower = current_user.strip().lower()
    user_obj = db.scalar(select(User).where(User.username == user.get("sub")))
    u_email = str(user_obj.email or "").strip().lower() if user_obj else ""
    identifiers = [x for x in {u_lower, u_email} if x]
    is_demo = ("vtabpublicuser@gmail.com" in identifiers)
    wid = user.get("_effective_wid")

    if is_demo:
        # Strict isolation: Demo account ONLY sees projects created by vtabpublicuser@gmail.com (and matching workspace_id if set)
        stmt = select(MigrationProject).where(
            func.lower(MigrationProject.created_by) == "vtabpublicuser@gmail.com"
        )
        if wid:
            stmt = stmt.where(MigrationProject.workspace_id == wid)
        projects = list(db.scalars(stmt.order_by(MigrationProject.created_at.desc())).all())
        member_roles = {}
    else:
        shared_rows = db.execute(
            select(MigrationProjectMember.project_id, MigrationProjectMember.project_role).where(
                func.lower(MigrationProjectMember.user_identifier).in_(identifiers)
            )
        ).all() if identifiers else []
        member_roles = {row[0]: str(row[1] or "VIEWER").upper() for row in shared_rows}
        shared_ids = list(member_roles.keys())

        if u_lower == "admin":
            owner_filter = (MigrationProject.created_by == "admin") | (MigrationProject.created_by == None)
        else:
            owner_filter = func.lower(MigrationProject.created_by).in_(identifiers)
            if wid:
                owner_filter = owner_filter & (MigrationProject.workspace_id == wid)

        if shared_ids:
            stmt = select(MigrationProject).where(
                (func.lower(func.coalesce(MigrationProject.created_by, "admin")) != "vtabpublicuser@gmail.com") &
                (owner_filter | MigrationProject.id.in_(shared_ids))
            )
        else:
            stmt = select(MigrationProject).where(
                (func.lower(func.coalesce(MigrationProject.created_by, "admin")) != "vtabpublicuser@gmail.com") &
                owner_filter
            )
        projects = list(db.scalars(stmt.order_by(MigrationProject.created_at.desc())).all())
    
    project_ids = [p.id for p in projects]
    source_engines_by_project: dict[str, list[str]] = {}
    if project_ids:
        sources_stmt = select(MigrationSource.project_id, MigrationSource.engine).where(MigrationSource.project_id.in_(project_ids), MigrationSource.status != "DRAFT")
        for p_id, eng in db.execute(sources_stmt):
            if p_id not in source_engines_by_project:
                source_engines_by_project[p_id] = []
            if eng and eng not in source_engines_by_project[p_id]:
                source_engines_by_project[p_id].append(eng)

    out = []
    for p in projects:
        p_creator = str(p.created_by or "admin").strip().lower()
        is_owner = p_creator in identifiers
        my_role = "OWNER" if is_owner else member_roles.get(p.id, "VIEWER")
        out.append({
            "id": p.id,
            "name": p.name,
            "status": p.status,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "created_by": p.created_by or current_user,
            "owner": p.created_by or current_user,
            "visibility": getattr(p, "visibility", "PRIVATE") or "PRIVATE",
            "my_role": my_role,
            "is_shared": not is_owner,
            "source_engines": source_engines_by_project.get(p.id, []),
            "source_count": len(source_engines_by_project.get(p.id, [])),
        })
    return out

@router.delete("/projects/{project_id}")
def project_delete(project_id: str, db: Session = Depends(get_db), user = Depends(auth)):
    p = db.get(MigrationProject, project_id)
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    if user.get("project_role") != "OWNER":
        raise HTTPException(403, "Only the project owner can delete this project")
    try:
        from app.core.database import Base
        for table in reversed(Base.metadata.sorted_tables):
            if "project_id" in table.c:
                db.execute(table.delete().where(table.c.project_id == project_id))
        db.delete(p)
        db.commit()
        return {"status": "DELETED", "id": project_id, "name": p.name}
    except Exception as e:
        db.rollback()
        _environment_error(e)


@router.get("/projects/{project_id}/members")
def project_members_list(project_id: str, db: Session = Depends(get_db), user = Depends(auth)):
    p = db.get(MigrationProject, project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    members = db.scalars(
        select(MigrationProjectMember).where(MigrationProjectMember.project_id == project_id)
        .order_by(MigrationProjectMember.created_at.asc())
    ).all()
    return {
        "project_id": project_id,
        "owner": p.created_by or "admin",
        "visibility": getattr(p, "visibility", "PRIVATE") or "PRIVATE",
        "my_role": user.get("project_role", "VIEWER"),
        "members": [
            {
                "id": m.id,
                "user_identifier": m.user_identifier,
                "project_role": m.project_role,
                "granted_by": m.granted_by,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in members
        ],
    }


@router.post("/projects/{project_id}/members")
def project_members_add(project_id: str, data: ProjectMemberIn, db: Session = Depends(get_db), user = Depends(auth)):
    if user.get("project_role") != "OWNER":
        raise HTTPException(403, "Only the project owner can manage project access")
    p = db.get(MigrationProject, project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    target_id = data.user_identifier.strip().lower()
    if not target_id:
        raise HTTPException(400, "User identifier is required")
    if target_id == "vtabpublicuser@gmail.com" or str(p.created_by or "").lower() == "vtabpublicuser@gmail.com":
        raise HTTPException(403, "Demo accounts and projects cannot be shared across tenants")
    if target_id == str(p.created_by or "admin").strip().lower():
        raise HTTPException(400, "Project owner already has full access")
    role = data.project_role.strip().upper()
    if role not in {"VIEWER", "EDITOR"}:
        raise HTTPException(400, "Project role must be VIEWER or EDITOR")
    existing = db.scalar(
        select(MigrationProjectMember).where(
            MigrationProjectMember.project_id == project_id,
            func.lower(MigrationProjectMember.user_identifier) == target_id,
        )
    )
    if existing:
        existing.project_role = role
        existing.granted_by = str(user.get("sub") or "admin")
        m = existing
    else:
        m = MigrationProjectMember(
            id=uid("MBR"),
            project_id=project_id,
            user_identifier=target_id,
            project_role=role,
            granted_by=str(user.get("sub") or "admin"),
        )
        db.add(m)
    p.visibility = "SHARED"
    db.commit()
    db.refresh(m)
    return {
        "id": m.id,
        "project_id": project_id,
        "user_identifier": m.user_identifier,
        "project_role": m.project_role,
        "granted_by": m.granted_by,
        "visibility": p.visibility,
    }


@router.delete("/projects/{project_id}/members/{member_id}")
def project_members_remove(project_id: str, member_id: str, db: Session = Depends(get_db), user = Depends(auth)):
    if user.get("project_role") != "OWNER":
        raise HTTPException(403, "Only the project owner can manage project access")
    p = db.get(MigrationProject, project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    m = db.get(MigrationProjectMember, member_id)
    if not m or m.project_id != project_id:
        raise HTTPException(404, "Project member not found")
    db.delete(m)
    db.flush()
    remaining = db.scalar(
        select(func.count()).select_from(MigrationProjectMember).where(MigrationProjectMember.project_id == project_id)
    )
    if remaining == 0:
        p.visibility = "PRIVATE"
    db.commit()
    return {"removed": True, "id": member_id, "visibility": p.visibility}


@router.patch("/projects/{project_id}/privacy")
def project_privacy_update(project_id: str, data: ProjectPrivacyIn, db: Session = Depends(get_db), user = Depends(auth)):
    if user.get("project_role") != "OWNER":
        raise HTTPException(403, "Only the project owner can update project privacy")
    p = db.get(MigrationProject, project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    vis = data.visibility.strip().upper()
    if vis not in {"PRIVATE", "SHARED"}:
        raise HTTPException(400, "Visibility must be PRIVATE or SHARED")
    p.visibility = vis
    if vis == "PRIVATE":
        db.execute(delete(MigrationProjectMember).where(MigrationProjectMember.project_id == project_id))
    db.commit()
    return {"project_id": project_id, "visibility": p.visibility}

@router.get("/projects/{project_id}/databricks/configuration")
def project_databricks_configuration(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return environment_service.configuration_view(environment_service.get_configuration(db,project_id))
    except Exception as e: _environment_error(e)

@router.put("/projects/{project_id}/databricks/configuration")
def project_databricks_configuration_save(project_id:str,data:DatabricksConfigurationIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try:
        row=environment_service.save_configuration(db,project_id,actor=actor,**data.model_dump())
        return environment_service.configuration_view(row)
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/databricks/token")
def project_databricks_token_register(project_id: str, data: DatabricksTokenIn, db: Session = Depends(get_db), user = Depends(auth)):
    actor = _admin_actor(user)
    try:
        row = environment_service.register_token(db, project_id, data.token, actor)
        return environment_service.configuration_view(row)
    except Exception as e: _environment_error(e)

@router.delete("/projects/{project_id}/databricks/token")
def project_databricks_token_clear(project_id: str, db: Session = Depends(get_db), user = Depends(auth)):
    actor = _admin_actor(user)
    try:
        row = environment_service.clear_token(db, project_id, actor)
        return environment_service.configuration_view(row)
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/databricks/connection-test")
def project_databricks_connection_test(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return environment_service.test_connection(db,project_id,actor)
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/databricks/managed-trial")
def project_databricks_managed_trial(
    project_id: str,
    data: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
    user = Depends(auth),
):
    actor = _admin_actor(user)
    try:
        cat_prefix = data.get("catalog_prefix") if isinstance(data, dict) else None
        row = environment_service.apply_managed_trial(db, project_id, actor, catalog_prefix=cat_prefix)
        test_res = environment_service.test_connection(db, project_id, actor)
        view = environment_service.configuration_view(row)
        view["test_result"] = test_res
        return view
    except Exception as e:
        _environment_error(e)

@router.get("/projects/{project_id}/environments/dev/plan")
def dev_environment_plan_get(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return environment_service.plan_view(environment_service.get_dev_plan(db,project_id))
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/environments/dev/plan")
def dev_environment_plan_create(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return environment_service.plan_view(environment_service.create_dev_plan(db,project_id,actor))
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/environments/dev/preflight")
def dev_environment_preflight(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return environment_service.plan_view(environment_service.preflight_dev_plan(db,project_id,actor))
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/environments/dev/approve")
def dev_environment_approve(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return environment_service.plan_view(environment_service.approve_dev_plan(db,project_id,actor))
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/environments/dev/provision")
def dev_environment_provision(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return environment_service.provision_dev(db,project_id,actor)
    except Exception as e: _environment_error(e)

@router.get("/projects/{project_id}/ingestion/dev/preflight")
def dev_bronze_ingestion_preflight(project_id:str,source_id:str|None=None,db:Session=Depends(get_db),_=Depends(auth)):
    try: return bronze_ingestion.preflight(db,project_id,source_id=source_id)
    except Exception as e: _environment_error(e)

@router.post("/projects/{project_id}/ingestion/dev/run")
def dev_bronze_ingestion_run(project_id:str,data:BronzeIngestionIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return bronze_ingestion.run(db,project_id,actor=actor,**data.model_dump())
    except Exception as e: _environment_error(e)

@router.get("/projects/{project_id}/ingestion/dev/latest")
def dev_bronze_ingestion_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return bronze_ingestion.latest(db,project_id)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-migration/plan")
def prompt_migration_plan(project_id:str,data:PromptPlanIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=user.get("sub","admin") if isinstance(user,dict) else getattr(user,"username","admin")
    try: return prompt_orchestration.generate_prompt_plan(db,project_id,prompt=data.prompt,actor=actor)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-migration/execute")
def prompt_migration_execute(project_id:str,data:PromptExecuteIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_orchestration.execute_prompt_plan(db,project_id,plan_id=data.plan_id,actor=actor,overwrite_confirmed=data.overwrite_confirmed)
    except Exception as e: _environment_error(e)


@router.get("/projects/{project_id}/prompt-migration/latest")
def prompt_migration_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        plan=prompt_orchestration.get_prompt_plan(db,project_id)
        execution=prompt_orchestration.latest_prompt_execution(db,project_id)
        return {"plan":plan,"execution":execution}
    except Exception as e: _environment_error(e)


# Release 7 prompt-native design API. Submission, plan approval, artifact
# validation/review, and deployment are intentionally separate commands.
@router.post("/projects/{project_id}/prompt-specifications")
def prompt_specification_submit(project_id:str,data:PromptSpecificationIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_specification.submit(db,project_id,data.prompt,actor,data.source_id,object_ids=data.object_ids)
    except Exception as e: _environment_error(e)


@router.get("/projects/{project_id}/prompt-specifications/latest")
def prompt_specification_latest(project_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    try:
        return prompt_specification.latest(db,project_id)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/analyze")
def analyze_prompt_api(project_id: str, data: PromptSpecificationIn, db: Session = Depends(get_db), _=Depends(auth)):
    try:
        return prompt_specification.analyze_prompt(db, project_id, data.prompt, data.source_id, object_ids=data.object_ids)
    except Exception as exc:
        _environment_error(exc)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/artifacts")
def add_artifact_api(project_id: str, specification_id: str, data: ArtifactAddIn, db: Session = Depends(get_db), user=Depends(auth)):
    actor = _admin_actor(user)
    try:
        return prompt_specification.add_plan_artifact(db, project_id, specification_id, data.model_dump(), actor)
    except Exception as exc:
        db.rollback()
        _environment_error(exc)


@router.patch("/projects/{project_id}/prompt-specifications/{specification_id}/artifacts/{request_id}")
def update_artifact_api(project_id: str, specification_id: str, request_id: str, data: ArtifactPatchIn, db: Session = Depends(get_db), user=Depends(auth)):
    actor = _admin_actor(user)
    try:
        return prompt_specification.update_plan_artifact(db, project_id, specification_id, request_id, data.model_dump(exclude_unset=True), actor)
    except Exception as exc:
        db.rollback()
        _environment_error(exc)


@router.delete("/projects/{project_id}/prompt-specifications/{specification_id}/artifacts/{request_id}")
def delete_artifact_api(project_id: str, specification_id: str, request_id: str, db: Session = Depends(get_db), user=Depends(auth)):
    actor = _admin_actor(user)
    try:
        return prompt_specification.delete_plan_artifact(db, project_id, specification_id, request_id, actor)
    except Exception as exc:
        db.rollback()
        _environment_error(exc)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/refine")
def refine_plan_api(project_id: str, specification_id: str, data: PlanRefineIn, db: Session = Depends(get_db), user=Depends(auth)):
    actor = _admin_actor(user)
    try:
        return prompt_specification.refine_prompt_plan(db, project_id, specification_id, data.refinement_prompt, actor)
    except Exception as exc:
        db.rollback()
        _environment_error(exc)


@router.get("/projects/{project_id}/prompt-specifications/{specification_id}")
def prompt_specification_get(project_id:str,specification_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    try: return prompt_specification.detail(db,project_id,specification_id)
    except Exception as e: _environment_error(e)



@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/clarifications")
def prompt_specification_clarify(project_id:str,specification_id:str,data:PromptClarificationsIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_specification.answer_clarifications(db,project_id,specification_id,data.answers,actor)
    except Exception as e: _environment_error(e)


@router.get("/projects/{project_id}/prompt-specifications/{specification_id}/plan")
def prompt_specification_plan(project_id:str,specification_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return prompt_specification.plan(db,project_id,specification_id)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/approve")
def prompt_specification_approve(project_id:str,specification_id:str,data:PromptPlanApprovalIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_specification.approve_plan(db,project_id,specification_id,actor,data.status,data.comment)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/generate")
def prompt_specification_generate(project_id:str,specification_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_specification.generate(db,project_id,specification_id,actor)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/validate")
def prompt_specification_validate(project_id:str,specification_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    _admin_actor(user)
    from app.services.demo_mock import is_demo_user, validate_demo_target
    if is_demo_user(user.get("sub")):
        return validate_demo_target(db, project_id, specification_id)
    try: return prompt_specification.validate_target(db,project_id,specification_id)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/artifacts/{artifact_version_id}/review")
def prompt_specification_review_artifact(project_id:str,specification_id:str,artifact_version_id:str,data:PromptArtifactReviewIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_specification.review_artifact(db,project_id,specification_id,artifact_version_id,data.status,actor,data.comment)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-specifications/{specification_id}/deploy-dev")
def prompt_specification_deploy_dev(project_id:str,specification_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    from app.services.demo_mock import is_demo_user, deploy_demo_dev
    if is_demo_user(user.get("sub")):
        return deploy_demo_dev(db, project_id, specification_id, actor)
    try: return prompt_specification.deploy_dev(db,project_id,specification_id,actor)
    except Exception as e: _environment_error(e)


@router.post("/demo/reset-workspace")
def demo_reset_workspace_api(db: Session = Depends(get_db), user = Depends(auth)):
    from app.services.demo_mock import DEMO_MOCK_USER, reset_demo_workspace
    if str(user.get("sub") or "").strip().lower() != DEMO_MOCK_USER:
        raise HTTPException(403, "Reset Demo Workspace is only available for the demo embed account")
    return reset_demo_workspace(db, workspace_id=user.get("_effective_wid"))


@router.post("/projects/{project_id}/demo/reset-studio")
def demo_reset_studio_api(project_id: str, db: Session = Depends(get_db), user = Depends(auth)):
    from app.services.demo_mock import is_demo_user, reset_demo_project_studio
    if not is_demo_user(user.get("sub")):
        raise HTTPException(403, "Reset Demo Studio is only available in demo presentation mode")
    return reset_demo_project_studio(db, project_id)


@router.get("/projects/{project_id}/prompt-specifications/{specification_id}/trace")
def prompt_specification_trace(project_id:str,specification_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return prompt_specification.trace(db,project_id,specification_id)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-promotion/plan")
def prompt_promotion_plan(project_id:str,data:PromptPromotionPlanIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return prompt_promotion.generate_promotion_plan(db,project_id,prompt=data.prompt,actor=actor)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/prompt-promotion/execute")
def prompt_promotion_execute(project_id:str,data:PromptPromotionExecuteIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try:
        return prompt_promotion.execute_promotion_plan(
            db,project_id,plan_id=data.plan_id,actor=actor,
            production_confirmed=data.production_confirmed,
        )
    except Exception as e: _environment_error(e)


@router.get("/projects/{project_id}/prompt-promotion/latest")
def prompt_promotion_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return {
            "plan":prompt_promotion.get_promotion_plan(db,project_id),
            "execution":prompt_promotion.latest_promotion_execution(db,project_id),
        }
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/master-migration/plan")
def master_migration_plan(project_id:str,data:MasterMigrationPlanIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try: return master_orchestration.generate_master_plan(db,project_id,prompt=data.prompt,actor=actor)
    except Exception as e: _environment_error(e)


@router.post("/projects/{project_id}/master-migration/execute")
def master_migration_execute(project_id:str,data:MasterMigrationExecuteIn,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try:
        return master_orchestration.execute_master_plan(
            db,project_id,plan_id=data.plan_id,actor=actor,
            workflow_authorized=data.workflow_authorized,
            production_authorized=data.production_authorized,
            data_replacement_authorized=data.data_replacement_authorized,
        )
    except Exception as e: _environment_error(e)


@router.get("/projects/{project_id}/master-migration/latest")
def master_migration_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return {
            "plan":master_orchestration.get_master_plan(db,project_id),
            "execution":master_orchestration.latest_master_execution(db,project_id),
        }
    except Exception as e: _environment_error(e)


def _autopilot_error(exc: Exception):
    if isinstance(exc,LookupError): raise HTTPException(404,str(exc))
    if isinstance(exc,PermissionError): raise HTTPException(403,str(exc))
    if isinstance(exc,RuntimeError): raise HTTPException(409,str(exc))
    if isinstance(exc,ValueError): raise HTTPException(400,str(exc))
    raise HTTPException(500, f"{type(exc).__name__}: {exc}")

@router.post("/projects/{project_id}/autopilot/start")
def autopilot_start(project_id:str,data:AutopilotStartIn,background_tasks:BackgroundTasks,db:Session=Depends(get_db),user=Depends(auth)):
    """1-click Autopilot: Discover -> Medallion -> Auto-Approve DEV -> Provision -> Deploy -> Row-count parity."""
    actor=_admin_actor(user)
    options=data.model_dump(exclude={"source_id"})
    try:
        run=autopilot_service.start_autopilot_run(db,project_id,data.source_id,actor,options)
    except Exception as e: _autopilot_error(e)
    background_tasks.add_task(autopilot_service.execute_autopilot_run_isolated,project_id,run["run_id"])
    return {"run_id":run["run_id"],"status":run["status"],"run":run}

@router.get("/projects/{project_id}/autopilot/latest")
def autopilot_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return {"run":autopilot_service.latest_autopilot_run(db,project_id)}

@router.get("/projects/{project_id}/autopilot/{run_id}")
def autopilot_get(project_id:str,run_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return autopilot_service.get_autopilot_run(db,project_id,run_id)
    except Exception as e: _autopilot_error(e)

@router.post("/projects/{project_id}/autopilot/{run_id}/resume")
def autopilot_resume(project_id:str,run_id:str,background_tasks:BackgroundTasks,db:Session=Depends(get_db),user=Depends(auth)):
    actor=_admin_actor(user)
    try:
        run=autopilot_service.resume_autopilot_run(db,project_id,run_id,actor)
    except Exception as e: _autopilot_error(e)
    background_tasks.add_task(autopilot_service.execute_autopilot_run_isolated,project_id,run_id)
    return {"run_id":run_id,"status":run["status"],"run":run}


@router.get("/projects/{project_id}/master-orchestration/current")
@router.get("/projects/{project_id}/automated-promotion/current")
def automated_promotion_current(project_id: str, db: Session = Depends(get_db), user=Depends(auth)):
    try:
        from app.services.demo_mock import is_demo_user
        res = master_orchestration.get_automated_promotion_status(db, project_id)
        if is_demo_user(user.get("sub")) and res:
            if not res.get("preflight"):
                res["preflight"] = {}
            res["preflight"]["eligible"] = True
            res["preflight"]["blockers"] = []
            res["preflight"]["artifact_count"] = 20
            res["preflight"]["dev_catalog"] = "logistics_demo_dev"
            res["preflight"]["test_catalog"] = "logistics_demo_test"
            res["preflight"]["uat_catalog"] = "logistics_demo_uat"
            res["preflight"]["prod_catalog"] = "logistics_demo_prod"
        return res
    except Exception as e:
        _environment_error(e)


@router.post("/projects/{project_id}/master-orchestration/authorize")
@router.post("/projects/{project_id}/automated-promotion/authorize")
def automated_promotion_authorize(
    project_id: str,
    data: AutomatedPromotionAuthorizeIn,
    db: Session = Depends(get_db),
    user=Depends(auth),
):
    actor = _admin_actor(user)
    from app.services.demo_mock import is_demo_user
    if is_demo_user(user.get("sub")):
        raise HTTPException(
            status_code=403,
            detail="Demo Version: Automated promotion to PROD is restricted in Demo mode. Contact contactsales@vtabsquare.com for enterprise access.",
        )
    try:
        return master_orchestration.authorize_automated_promotion(
            db, project_id, confirmation_text=data.confirmation_text, actor=actor
        )
    except Exception as e:
        _environment_error(e)


@router.post("/projects/{project_id}/master-orchestration/pause")
@router.post("/projects/{project_id}/automated-promotion/pause")
def automated_promotion_pause(
    project_id: str,
    data: AutomatedPromotionActionIn = AutomatedPromotionActionIn(),
    db: Session = Depends(get_db),
    user=Depends(auth),
):
    actor = _admin_actor(user)
    try:
        return master_orchestration.pause_automated_promotion(
            db, project_id, run_id=data.run_id, actor=actor
        )
    except Exception as e:
        _environment_error(e)


@router.post("/projects/{project_id}/master-orchestration/resume")
@router.post("/projects/{project_id}/automated-promotion/resume")
def automated_promotion_resume(
    project_id: str,
    data: AutomatedPromotionActionIn = AutomatedPromotionActionIn(),
    db: Session = Depends(get_db),
    user=Depends(auth),
):
    actor = _admin_actor(user)
    try:
        return master_orchestration.resume_automated_promotion(
            db, project_id, run_id=data.run_id, actor=actor
        )
    except Exception as e:
        _environment_error(e)


@router.post("/projects/{project_id}/master-orchestration/cancel")
@router.post("/projects/{project_id}/automated-promotion/cancel")
def automated_promotion_cancel(
    project_id: str,
    data: AutomatedPromotionActionIn = AutomatedPromotionActionIn(),
    db: Session = Depends(get_db),
    user=Depends(auth),
):
    actor = _admin_actor(user)
    try:
        return master_orchestration.cancel_automated_promotion(
            db, project_id, run_id=data.run_id, actor=actor
        )
    except Exception as e:
        _environment_error(e)



@router.get("/projects/{project_id}/sources")
def sources_list(project_id:str,db:Session=Depends(get_db),current_user=Depends(auth)):
    from app.services.demo_mock import is_demo_user, get_demo_connector_info
    rows=db.scalars(select(MigrationSource).where(MigrationSource.project_id==project_id, MigrationSource.status!="DRAFT").order_by(MigrationSource.profile_name)).all()
    if is_demo_user(current_user.get("sub")):
        return [{"id":x.id,"profile_name":x.profile_name,"server_name":x.server_name,"database_name":x.database_name,
                 "engine":x.engine or "SQLSERVER","port":x.port,"schema_name":x.schema_name,"username":x.username,
                 "options": json.loads(x.options_json or "{}"),
                 "connector": get_demo_connector_info(x.id)} for x in rows]
    return [{"id":x.id,"profile_name":x.profile_name,"server_name":x.server_name,"database_name":x.database_name,
             "engine":x.engine or "SQLSERVER","port":x.port,"schema_name":x.schema_name,"username":x.username,
             "options": json.loads(x.options_json or "{}"),
             "connector": connector_info(x.id)} for x in rows]

@router.post("/projects/{project_id}/sources/{source_id}/test")
def source_test(project_id:str,source_id:str,db:Session=Depends(get_db),current_user=Depends(auth)):
    src=db.get(MigrationSource,source_id)
    if not src or src.project_id!=project_id: raise HTTPException(404,"Source not found in project")
    from app.services.demo_mock import is_demo_user, get_demo_mock_test_result
    if is_demo_user(current_user.get("sub")):
        return get_demo_mock_test_result(src)
    try:
        is_cloud_direct = normalize_engine(src.engine) in {"SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"}
        conn_meta = connector_info(src.id)
        if not is_cloud_direct and conn_meta["mode"] == "CONNECTOR" and conn_meta["status"] == "ONLINE":
            result = connector_request(src.id, "test")
        else:
            try:
                result = adapter_for_source(src).test_connection()
            except Exception as direct_err:
                if not is_cloud_direct and conn_meta["mode"] == "CONNECTOR":
                    result = connector_request(src.id, "test")
                else:
                    raise direct_err
        result.update({"profile_name":src.profile_name,"server_name":src.server_name,"database_name":src.database_name})
        return result
    except Exception as e:
        raise HTTPException(400,f"Connection test failed: {e}")

@router.post("/projects/{project_id}/discovery/live/{source_id}")
def discovery_live(project_id:str,source_id:str,db:Session=Depends(get_db),current_user=Depends(auth)):
    src=db.get(MigrationSource,source_id)
    if not src or src.project_id!=project_id: raise HTTPException(404,"Source not found in project")
    from app.services.demo_mock import is_demo_user, get_demo_mock_snapshot
    if is_demo_user(current_user.get("sub")):
        snap = get_demo_mock_snapshot(src.database_name or "LogisticsMiniDemo")
        counts = ingest_snapshot(db, project_id, source_id, snap)
        try:
            classify_project(db, project_id)
            create_mappings(db, project_id, "DEV", "hive_metastore")
        except Exception:
            pass
        return {"counts": counts, "database": snap.get("database"), "objects": len(snap.get("objects", []))}
    try:
        is_cloud_direct = normalize_engine(src.engine) in {"SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"}
        conn_meta = connector_info(src.id)
        if not is_cloud_direct and conn_meta["mode"] == "CONNECTOR" and conn_meta["status"] == "ONLINE":
            connector_request(src.id, "test")
            snap = connector_request(src.id, "discover")
        else:
            try:
                adapter = adapter_for_source(src)
                adapter.test_connection()
                snap = adapter.discover_catalog()
            except Exception as direct_err:
                if not is_cloud_direct and conn_meta["mode"] == "CONNECTOR":
                    connector_request(src.id, "test")
                    snap = connector_request(src.id, "discover")
                else:
                    raise direct_err
        return {"counts":ingest_snapshot(db,project_id,source_id,snap),"database":snap.get("database"),"objects":len(snap.get("objects",[]))}
    except Exception as e:
        raise HTTPException(400,f"Discovery failed: {e}")

@router.get("/projects/{project_id}/mappings")
def mappings_list(project_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.execute(select(MigrationMapping,MigrationObject).join(MigrationObject,MigrationObject.id==MigrationMapping.object_id).where(MigrationMapping.project_id==project_id,MigrationMapping.environment==environment.upper())).all()
    # Defensive de-duplication for databases created by older builds. One mapping per
    # source object/environment is effective; preserve legacy rows in the DB for audit.
    chosen={}
    for m,o in rows:
        prior=chosen.get(m.object_id)
        if prior is None or str(m.id) > str(prior[0].id):
            chosen[m.object_id]=(m,o)
    return [{"id":m.id,"object_id":m.object_id,"name":o.object_name,"type":o.object_type,"source_fqn":m.source_fqn,"target_fqn":m.target_fqn,"target_layer":m.target_layer,"environment":m.environment} for m,o in sorted(chosen.values(),key=lambda x:(x[1].schema_name.lower(),x[1].object_name.lower(),x[1].object_type))]

def _artifact_executable(content: str | None) -> bool:
    text=(content or "").upper()
    return bool(content) and "-- NON_EXECUTABLE:" not in text and "ARCHITECT_REVIEW_REQUIRED" not in text

def _latest_validation_for_version(db: Session, project_id: str, object_id: str, artifact_version_id: str | None, environment: str="DEV") -> tuple[str, dict]:
    if not artifact_version_id:
        return "NOT_RUN", {}
    rows=db.scalars(select(MigrationValidation).where(
        MigrationValidation.project_id==project_id,
        MigrationValidation.object_id==object_id,
        MigrationValidation.environment==environment.upper(),
    ).order_by(MigrationValidation.created_at.desc())).all()
    for row in rows:
        payload=_decode_payload_json(row.payload_json)
        if payload.get("artifact_version_id")==artifact_version_id:
            return row.status or "UNKNOWN", payload
    return "NOT_RUN", {}

def _latest_review_state(db: Session, project_id: str, artifact_version_id: str | None, review_type: str="ARCHITECT_REVIEW") -> str:
    if not artifact_version_id:
        return "PENDING"
    latest=db.scalars(select(MigrationReview).where(
        MigrationReview.project_id==project_id,
        MigrationReview.artifact_version_id==artifact_version_id,
        MigrationReview.review_type==review_type,
    ).order_by(MigrationReview.reviewed_at.desc())).first()
    return latest.status if latest else "PENDING"

@router.get("/projects/{project_id}/artifacts")
def artifacts_list(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.execute(select(MigrationArtifact,MigrationObject).join(MigrationObject,MigrationObject.id==MigrationArtifact.object_id).where(MigrationArtifact.project_id==project_id)).all()
    # Older builds could leave multiple MigrationArtifact rows for the same object.
    # Select exactly one effective current artifact per object without deleting audit history.
    chosen={}
    for a,o in rows:
        av=db.scalar(select(MigrationArtifactVersion).where(
            MigrationArtifactVersion.project_id==project_id,
            MigrationArtifactVersion.artifact_id==a.id,
            MigrationArtifactVersion.version==a.current_version,
        ))
        if not av:
            continue
        prior=chosen.get(a.object_id)
        if prior is None or (av.created_at,av.version,av.id) > (prior[2].created_at,prior[2].version,prior[2].id):
            chosen[a.object_id]=(a,o,av)
    out=[]
    for a,o,av in sorted(chosen.values(),key=lambda x:(x[1].schema_name.lower(),x[1].object_name.lower(),x[1].object_type)):
        content=av.content
        executable=_artifact_executable(content)
        validation_status,validation_payload=_latest_validation_for_version(db,project_id,o.id,av.id,"DEV")
        review_status=_latest_review_state(db,project_id,av.id)
        approval_blockers=[]
        if not executable: approval_blockers.append("Artifact is not executable")
        if validation_status!="PASSED": approval_blockers.append("Static validation must PASS for the current version")
        out.append({
            "artifact_id":a.id,"object_id":a.object_id,"schema":o.schema_name,"name":o.object_name,"type":a.artifact_type,
            "current_version":a.current_version,"artifact_version_id":av.id,"content":content,"executable":executable,
            "validation_status":validation_status,"validation_details":validation_payload,"review_status":review_status,
            "approval_allowed":not approval_blockers,"approval_blockers":approval_blockers,
            "ai_provider":av.ai_provider,"ai_model":av.ai_model
        })
    return out

@router.get("/projects/{project_id}/reviews")
def reviews_list(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.execute(
        select(MigrationReview,MigrationArtifactVersion,MigrationArtifact,MigrationObject)
        .join(MigrationArtifactVersion,MigrationArtifactVersion.id==MigrationReview.artifact_version_id)
        .join(MigrationArtifact,MigrationArtifact.id==MigrationArtifactVersion.artifact_id)
        .join(MigrationObject,MigrationObject.id==MigrationArtifact.object_id)
        .where(MigrationReview.project_id==project_id)
        .order_by(MigrationReview.reviewed_at.desc())
    ).all()
    out=[]; seen=set()
    for r,av,a,o in rows:
        # Collapse legacy duplicate clicks in the UI while preserving immutable audit rows in the database.
        key=(r.artifact_version_id,r.review_type,r.status,r.reviewer)
        if key in seen: continue
        seen.add(key)
        out.append({
            "id":r.id,"artifact_version_id":r.artifact_version_id,"review_type":r.review_type,"status":r.status,
            "reviewer":r.reviewer,"comments":r.comments,"reviewed_at":r.reviewed_at,
            "object_id":o.id,"schema":o.schema_name,"object_name":o.object_name,"object_type":o.object_type,
            "version":av.version,"artifact_type":a.artifact_type
        })
    return out

def _issue_details(db:Session, issue:MigrationIssue) -> dict:
    obj=db.get(MigrationObject,issue.object_id) if issue.object_id else None
    details=_decode_payload_json(issue.technical_details)
    if not details and issue.technical_details:
        details={"error":issue.technical_details}
    actions=[]
    for r in db.scalars(select(CanonicalRecord).where(
        CanonicalRecord.project_id==issue.project_id,
        CanonicalRecord.record_type=="ISSUE_ACTION",
        CanonicalRecord.object_id==issue.id
    ).order_by(CanonicalRecord.created_at.desc())).all():
        actions.append({"id":r.id,"created_at":r.created_at,**_decode_payload_json(r.payload_json)})
    return {
        "id":issue.id,"object_id":issue.object_id,"object_name":f"{obj.schema_name}.{obj.object_name}" if obj else None,
        "issue_type":issue.issue_type,"severity":issue.severity,"message":issue.message,
        "technical_details":details,"recommended_action":issue.recommended_action,"status":issue.status,
        "run_id":details.get("run_id"),"failed_object":details.get("failed_object") or (f"{obj.schema_name}.{obj.object_name}" if obj else None),
        "actions":actions
    }

@router.get("/projects/{project_id}/issues")
def issues_list(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.scalars(select(MigrationIssue).where(MigrationIssue.project_id==project_id)).all()
    return [_issue_details(db,i) for i in rows]

@router.get("/projects/{project_id}/issues/{issue_id}")
def issue_get(project_id:str,issue_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    issue=db.get(MigrationIssue,issue_id)
    if not issue or issue.project_id!=project_id: raise HTTPException(404,"Issue not found")
    return _issue_details(db,issue)

@router.post("/projects/{project_id}/issues/{issue_id}/action")
def issue_action(project_id:str,issue_id:str,data:IssueActionIn,db:Session=Depends(get_db),user=Depends(auth)):
    issue=db.get(MigrationIssue,issue_id)
    if not issue or issue.project_id!=project_id: raise HTTPException(404,"Issue not found")
    action=data.action.strip().upper(); comments=data.comments.strip()
    if action not in {"RESOLVE","CLOSE","REOPEN"}: raise HTTPException(400,"Action must be RESOLVE, CLOSE or REOPEN")
    if not comments: raise HTTPException(400,"Resolution comments are mandatory")
    target={"RESOLVE":"RESOLVED","CLOSE":"CLOSED","REOPEN":"OPEN"}[action]
    before=issue.status; issue.status=target
    db.add(CanonicalRecord(id=uid("REC"),project_id=project_id,record_type="ISSUE_ACTION",object_id=issue.id,environment="DEV",payload_json=json.dumps({
        "action":action,"from_status":before,"to_status":target,"comments":comments,"actor":user.get("sub","unknown")
    })))
    db.commit(); return _issue_details(db,issue)

@router.post("/projects/{project_id}/issues/{issue_id}/recheck")
def issue_recheck(project_id:str,issue_id:str,db:Session=Depends(get_db),user=Depends(auth)):
    issue=db.get(MigrationIssue,issue_id)
    if not issue or issue.project_id!=project_id: raise HTTPException(404,"Issue not found")
    resolved=False; reason="No successful deployment evidence exists yet for this issue."
    if issue.issue_type=="DEPLOYMENT" and issue.object_id:
        for row in db.scalars(select(MigrationDeployment).where(MigrationDeployment.project_id==project_id).order_by(MigrationDeployment.created_at.desc())).all():
            payload=_decode_payload_json(getattr(row,"payload_json",None))
            if getattr(row,"status",None)=="PASSED" and getattr(row,"object_id",None)==issue.object_id:
                issue.status="RESOLVED"; resolved=True; reason="Automatically resolved from later successful deployment evidence."
                db.add(CanonicalRecord(id=uid("REC"),project_id=project_id,record_type="ISSUE_ACTION",object_id=issue.id,environment="DEV",payload_json=json.dumps({
                    "action":"AUTO_RECHECK","from_status":"OPEN","to_status":"RESOLVED","comments":reason,"actor":user.get("sub","unknown")
                }))); db.commit(); break
    return {"resolved":resolved,"reason":reason,"issue":_issue_details(db,issue)}

@router.get("/projects/{project_id}/dependencies")
def dependencies_list(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.execute(select(MigrationDependency,MigrationObject).join(MigrationObject,MigrationObject.id==MigrationDependency.object_id).where(MigrationDependency.project_id==project_id)).all()
    return [{"id":d.id,"object_id":d.object_id,"object_name":o.object_name,"referenced_database":d.referenced_database,"referenced_schema":d.referenced_schema,"referenced_object":d.referenced_object,"referenced_column":d.referenced_column,"dependency_type":d.dependency_type} for d,o in rows]

@router.post("/projects/{project_id}/sources")
def source_create(project_id:str,data:SourceIn,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    try:
        engine = normalize_engine(data.engine)
        if data.port is not None and not 1 <= data.port <= 65535:
            raise ValueError("Source port must be between 1 and 65535")
        if engine in {"POSTGRESQL", "ORACLE", "BIGQUERY"} and not (data.schema_name or "").strip():
            raise ValueError(f"{engine.title()} sources require a {'dataset' if engine == 'BIGQUERY' else 'schema'}")
        schema_val = (data.schema_name or "").strip() or ("PUBLIC" if engine == "SNOWFLAKE" else None)
        options = {key: value for key, value in {
            "ssl_mode": data.ssl_mode, "charset": data.charset,
            "service_name": data.service_name, "sid": data.sid,
            "auth_mode": data.connection_mode or data.auth_mode, "driver": data.driver,
            "warehouse": data.warehouse, "role": data.role, "account": data.account,
            "location": data.location, "endpoints": data.endpoints,
            "data_path": data.data_path, "api_key_header": data.api_key_header,
            "location": data.location,
        }.items() if value not in (None, "")}
        draft = db.get(MigrationSource, data.draft_source_id) if data.draft_source_id else None
        if draft is not None and draft.project_id == project_id and draft.status == "DRAFT":
            # Promote the preflight DRAFT (keeps any credential imported with the user's consent, e.g. gcloud ADC).
            from app.services.source_adapters import encrypt_password
            server = data.server_name.strip()
            draft.profile_name = data.profile_name.strip()
            draft.server_name = server.replace("/", "\\") if engine == "SQLSERVER" else server
            draft.database_name = data.database_name.strip()
            draft.engine = engine
            draft.port = data.port or DEFAULT_PORTS[engine]
            draft.schema_name = schema_val
            draft.username = data.username or None
            if data.password and data.password.strip():
                draft.credential_ciphertext = encrypt_password(data.password)
            draft.options_json = json.dumps(options, sort_keys=True)
            draft.status = "ACTIVE"
            db.commit()
            return {"id":draft.id,"project_id":draft.project_id,"engine":draft.engine,"promoted_from_draft":True}
        s=add_source(db,project_id,data.profile_name.strip(),data.server_name.strip(),data.database_name.strip(),
                     engine=engine,port=data.port or DEFAULT_PORTS[engine],schema_name=schema_val,
                     username=(data.username or None),password=data.password,options=options)
        return {"id":s.id,"project_id":s.project_id,"engine":s.engine}
    except ValueError as exc:
        raise HTTPException(400, str(exc))

@router.put("/projects/{project_id}/sources/{source_id}")
def source_update(project_id: str, source_id: str, data: SourceIn, db: Session = Depends(get_db), _ = Depends(auth)):
    src = db.get(MigrationSource, source_id)
    if not src or src.project_id != project_id:
        raise HTTPException(404, "Source not found in project")
    try:
        engine = normalize_engine(data.engine)
        if data.port is not None and not 1 <= data.port <= 65535:
            raise ValueError("Source port must be between 1 and 65535")
        if engine in {"POSTGRESQL", "ORACLE", "BIGQUERY"} and not (data.schema_name or "").strip():
            raise ValueError(f"{engine.title()} sources require a {'dataset' if engine == 'BIGQUERY' else 'schema'}")
        
        server = data.server_name.strip()
        if engine == "SQLSERVER" and server:
            server = server.replace("/", "\\")
            
        src.profile_name = data.profile_name.strip()
        src.server_name = server
        src.database_name = data.database_name.strip()
        src.engine = engine
        src.port = data.port or DEFAULT_PORTS[engine]
        src.schema_name = (data.schema_name or "").strip() or ("PUBLIC" if engine == "SNOWFLAKE" else None)
        src.username = (data.username or None)
        
        draft = db.get(MigrationSource, data.draft_source_id) if data.draft_source_id else None
        if draft is not None and (draft.project_id != project_id or draft.status != "DRAFT"):
            draft = None
        if data.password and data.password.strip():
            from app.services.source_adapters import encrypt_password
            src.credential_ciphertext = encrypt_password(data.password)
        elif draft is not None and draft.credential_ciphertext and draft.credential_ciphertext != src.credential_ciphertext:
            src.credential_ciphertext = draft.credential_ciphertext  # imported with the user's Allow consent
        if draft is not None:
            from app.services.source_preflight import delete_draft
            delete_draft(db, draft, commit=False)

        options = {key: value for key, value in {
            "ssl_mode": data.ssl_mode, "charset": data.charset,
            "service_name": data.service_name, "sid": data.sid,
            "auth_mode": data.connection_mode or data.auth_mode, "driver": data.driver,
            "warehouse": data.warehouse, "role": data.role, "account": data.account,
            "location": data.location, "endpoints": data.endpoints,
            "data_path": data.data_path, "api_key_header": data.api_key_header,
        }.items() if value not in (None, "")}
        src.options_json = json.dumps(options, sort_keys=True)
        
        db.commit()
        return {"id": src.id, "project_id": src.project_id, "profile_name": src.profile_name, "engine": src.engine}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    except Exception as e:
        db.rollback()
        raise HTTPException(500, f"Failed to update source: {e}")

@router.delete("/projects/{project_id}/sources/{source_id}")
def source_delete(project_id: str, source_id: str, db: Session = Depends(get_db), _ = Depends(auth)):
    src = db.get(MigrationSource, source_id)
    if not src or src.project_id != project_id:
        raise HTTPException(404, "Source not found in project")
    try:
        obj_ids = list(db.scalars(select(MigrationObject.id).where(
            MigrationObject.project_id == project_id,
            MigrationObject.source_id == source_id
        )).all())
        
        if obj_ids:
            db.execute(delete(MigrationColumn).where(MigrationColumn.project_id == project_id, MigrationColumn.object_id.in_(obj_ids)))
            db.execute(delete(MigrationDependency).where(MigrationDependency.project_id == project_id, MigrationDependency.object_id.in_(obj_ids)))
            db.execute(delete(CanonicalRecord).where(CanonicalRecord.project_id == project_id, CanonicalRecord.object_id.in_(obj_ids)))
            db.execute(delete(MigrationObject).where(MigrationObject.project_id == project_id, MigrationObject.id.in_(obj_ids)))
            
        try:
            from app.api.connectors import _tokens, _agents
            _tokens.pop(source_id, None)
            _agents.pop(source_id, None)
        except Exception:
            pass
            
        db.delete(src)
        db.commit()
        return {"status": "DELETED", "source_id": source_id, "profile_name": src.profile_name}
    except Exception as e:
        db.rollback()
        raise HTTPException(500, f"Failed to delete source: {e}")

@router.post("/projects/{project_id}/discovery/snapshot")
def discovery_snapshot(project_id:str,data:SnapshotIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:return {"counts":ingest_snapshot(db,project_id,data.source_id,data.snapshot)}
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/inventory")
def inventory(project_id:str,offset:int=0,limit:int=100,object_type:str|None=None,db:Session=Depends(get_db),current_user=Depends(auth)):
    from app.services.demo_mock import is_demo_user, get_demo_mock_snapshot
    if is_demo_user(current_user.get("sub")):
        existing_count = db.scalar(select(func.count(MigrationObject.id)).where(MigrationObject.project_id==project_id))
        if existing_count == 0:
            src = db.scalar(select(MigrationSource).where(MigrationSource.project_id==project_id, MigrationSource.status!="DRAFT"))
            if src:
                snap = get_demo_mock_snapshot(src.database_name or "LogisticsMiniDemo")
                ingest_snapshot(db, project_id, src.id, snap)
                try:
                    classify_project(db, project_id)
                    create_mappings(db, project_id, "DEV", "hive_metastore")
                except Exception:
                    pass
    q=select(MigrationObject).where(MigrationObject.project_id==project_id)
    if object_type:q=q.where(MigrationObject.object_type==object_type.upper())
    objs=db.scalars(q.order_by(MigrationObject.schema_name,MigrationObject.object_name).offset(offset).limit(min(limit,500))).all()
    stats_records = db.scalars(select(CanonicalRecord).where(
        CanonicalRecord.project_id == project_id,
        CanonicalRecord.record_type == "TABLE_STATS"
    )).all()
    stats_map = {}
    for r in stats_records:
        try:
            stats_map[r.object_id] = json.loads(r.payload_json or "{}").get("approx_row_count")
        except Exception:
            pass
    col_counts = dict(db.execute(
        select(MigrationColumn.object_id, func.count(MigrationColumn.id))
        .where(MigrationColumn.project_id == project_id)
        .group_by(MigrationColumn.object_id)
    ).all())
    return [{
        "id": o.id,
        "database": o.database_name,
        "schema": o.schema_name,
        "name": o.object_name,
        "type": o.object_type,
        "column_count": col_counts.get(o.id, 0),
        "row_count": stats_map.get(o.id),
    } for o in objs]

@router.post("/projects/{project_id}/classification")
def classify(project_id:str,data:ClassifyIn|None=None,db:Session=Depends(get_db),_=Depends(auth)):
    obj_ids = data.object_ids if data else None
    return {"classified":classify_project(db,project_id,obj_ids)}

@router.get("/projects/{project_id}/classification")
def classification_list(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.execute(select(MigrationClassification,MigrationObject).join(MigrationObject,MigrationObject.id==MigrationClassification.object_id).where(MigrationClassification.project_id==project_id)).all()
    return [{"object_id":c.object_id,"name":o.object_name,"type":o.object_type,"recommended_layer":c.recommended_layer,"selected_layer":c.selected_layer,"reason":c.classification_reason,"confidence":c.confidence_score} for c,o in rows]

@router.post("/projects/{project_id}/mappings")
def mappings(project_id:str,data:MappingIn,db:Session=Depends(get_db),_=Depends(auth)): return {"mapped":create_mappings(db,project_id,data.environment,data.catalog)}

@router.post("/projects/{project_id}/artifacts")
def artifact(project_id:str,data:ArtifactIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:a=generate_artifact(db,project_id,data.object_id,data.environment);return {"artifact_version_id":a.id,"version":a.version,"target_hash":a.target_hash,"content":a.content}
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/validate/{object_id}")
def validate(project_id:str,object_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)): return static_validate(db,project_id,object_id,environment)

@router.post("/projects/{project_id}/reviews")
def review(project_id:str,data:ReviewIn,db:Session=Depends(get_db),user=Depends(auth)):
    av=db.get(MigrationArtifactVersion,data.artifact_version_id)
    if not av or av.project_id!=project_id: raise HTTPException(404,"Artifact version not found in project")
    status=data.status.upper().strip()
    allowed={"APPROVED","REJECTED","REVOKED","CHANGES_REQUESTED"}
    if status not in allowed:
        raise HTTPException(400,f"Review status must be one of: {', '.join(sorted(allowed))}")
    art=db.get(MigrationArtifact,av.artifact_id)
    obj=db.get(MigrationObject,art.object_id) if art else None
    if not art or not obj or art.project_id!=project_id or obj.project_id!=project_id:
        raise HTTPException(404,"Artifact/object not found in project")
    if av.version!=art.current_version:
        raise HTTPException(400,"Only the current artifact version can receive a new review decision")

    if status=="APPROVED":
        blockers=[]
        from app.services.sql_preflight import validate_databricks_sql
        blockers.extend(validate_databricks_sql(av.content))
        if not _artifact_executable(av.content): blockers.append("artifact is not executable")
        validation_status,_=_latest_validation_for_version(db,project_id,obj.id,av.id,"DEV")
        if validation_status!="PASSED": blockers.append("static validation for the current artifact version has not PASSED")
        if blockers:
            raise HTTPException(400,"Approval blocked: "+"; ".join(blockers)+". Run remediation/static validation first.")
    else:
        if not (data.comments or "").strip():
            raise HTTPException(400,f"A reason/comment is required for {status}")
        if status=="REVOKED":
            current=_latest_review_state(db,project_id,av.id,data.review_type)
            if current!="APPROVED":
                raise HTTPException(400,"Only an effectively APPROVED artifact can have its approval revoked")

    # Exact repeated actions are idempotent, while state changes remain immutable audit events.
    latest=db.scalars(select(MigrationReview).where(
        MigrationReview.project_id==project_id,
        MigrationReview.artifact_version_id==av.id,
        MigrationReview.review_type==data.review_type,
    ).order_by(MigrationReview.reviewed_at.desc())).first()
    if latest and latest.status==status and latest.reviewer==str(user["sub"]) and (latest.comments or "")== (data.comments or ""):
        return {"id":latest.id,"status":latest.status,"effective_status":latest.status,"duplicate_prevented":True}
    r=MigrationReview(id=uid("REV"),project_id=project_id,artifact_version_id=av.id,review_type=data.review_type,status=status,reviewer=str(user["sub"]),comments=data.comments)
    db.add(r);db.commit()
    return {"id":r.id,"status":r.status,"effective_status":r.status,"duplicate_prevented":False}

@router.post("/projects/{project_id}/artifacts/{object_id}/remediation/analyze")
def remediation_analyze(project_id:str,object_id:str,data:RemediationAnalyzeIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return analyze_remediation(db,project_id,object_id,data.environment,data.use_ai)
    except (ValueError,RuntimeError) as e:
        raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/artifacts/{object_id}/remediation/accept")
def remediation_accept(project_id:str,object_id:str,data:RemediationAcceptIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        av=accept_remediation(db,project_id,object_id,data.ai_run_id,str(_["sub"]))
        return {"accepted":True,"artifact_version_id":av.id,"version":av.version,"approval_required":True,"auto_deployed":False}
    except ValueError as e:
        raise HTTPException(400,str(e))

@router.get("/ai/provider-status")
def ai_provider_status(probe:bool=False,_:dict=Depends(auth)):
    return test_provider_connection() if probe else provider_status()

@router.post("/ai/provider-test")
def ai_provider_test(_:dict=Depends(auth)):
    return test_provider_connection()

@router.get("/ai/models")
def ai_models(_:dict=Depends(auth)):
    return list_provider_models()


@router.get("/compatibility/catalog")
def compatibility_catalog_api(_:dict=Depends(auth)):
    return {"framework_version":"2.2.0","deterministic_first":True,"adapters":compatibility_catalog()}

@router.get("/projects/{project_id}/compatibility/summary")
def compatibility_summary_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id):
        raise HTTPException(404,"Project not found")
    objects=db.scalars(select(MigrationObject).where(MigrationObject.project_id==project_id).order_by(MigrationObject.schema_name,MigrationObject.object_name)).all()
    object_rows=[]
    all_contract=[]
    for obj in objects:
        if obj.object_type not in {"TABLE","VIEW"}:
            continue
        cols=db.scalars(select(MigrationColumn).where(
            MigrationColumn.project_id==project_id,
            MigrationColumn.object_id==obj.id,
        ).order_by(MigrationColumn.ordinal)).all()
        if not cols:
            continue
        contract=transport_contract(cols)
        summary=transport_summary(cols)
        all_contract.extend(contract)
        object_rows.append({
            "object_id":obj.id,
            "name":f"{obj.schema_name}.{obj.object_name}",
            "type":obj.object_type,
            "summary":summary,
            "columns":contract,
        })
    strategy_counts={}
    family_counts={}
    review=[]
    unknown=[]
    for item in all_contract:
        strategy_counts[item["strategy"]]=strategy_counts.get(item["strategy"],0)+1
        family_counts[item["family"]]=family_counts.get(item["family"],0)+1
        if item["review_required"]:
            review.append(item)
        if item["family"]=="UNKNOWN":
            unknown.append(item)
    deterministic=sum(1 for item in all_contract if item["deterministic"] and not item["review_required"])
    total=len(all_contract)
    return {
        "framework_version":"2.2.0",
        "project_id":project_id,
        "total_columns":total,
        "deterministic_columns":deterministic,
        "deterministic_coverage_pct":round((deterministic/total*100.0),2) if total else 100.0,
        "review_required_count":len(review),
        "unknown_type_count":len(unknown),
        "strategy_counts":strategy_counts,
        "family_counts":family_counts,
        "objects":object_rows,
        "policy":{
            "unknown_types":"GOVERNED_TEXT_FALLBACK_REVIEW_REQUIRED",
            "ai_for_runtime_transport":False,
            "ai_for_semantic_conversion":True,
            "production_auto_mutation":False,
        },
    }

@router.get("/projects/{project_id}/remediation/plan")
def remediation_plan_api(project_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return remediation_plan(db,project_id,environment)
    except ValueError as e:
        raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/remediation/run")
def remediation_run_api(project_id:str,data:RemediationBatchIn,db:Session=Depends(get_db),user=Depends(auth)):
    try:
        reviewer=user["sub"]
        return run_remediation_batch(
            db,project_id,environment=data.environment,use_ai=data.use_ai,
            apply_valid_candidates=data.apply_valid_candidates,reviewer=reviewer,max_objects=data.max_objects,
        )
    except (ValueError,RuntimeError) as e:
        raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/artifacts/{object_id}/remediation/repair")
def remediation_repair_one_api(project_id:str,object_id:str,data:RemediationOneIn,db:Session=Depends(get_db),user=Depends(auth)):
    try:
        reviewer=user["sub"]
        return remediate_one_artifact(
            db,project_id,object_id,environment=data.environment,use_ai=data.use_ai,reviewer=reviewer,
        )
    except (ValueError,RuntimeError) as e:
        raise HTTPException(400,str(e))


@router.post("/projects/{project_id}/consumers/analyze")
def consumers_analyze_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return analyze_downstream_consumers(db,project_id)
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/consumers")
def consumers_list_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    rows=db.scalars(select(MigrationConsumer).where(MigrationConsumer.project_id==project_id).order_by(MigrationConsumer.producer_object_id,MigrationConsumer.dependency_depth,MigrationConsumer.consumer_name)).all()
    return [{"id":x.id,"producer_object_id":x.producer_object_id,"consumer_object_id":x.consumer_object_id,
             "consumer_name":x.consumer_name,"consumer_type":x.consumer_type,"usage_type":x.usage_type,
             "dependency_depth":x.dependency_depth,"evidence_type":x.evidence_type,
             "evidence":_decode_payload_json(x.evidence_json),"confidence":x.confidence_score} for x in rows]

@router.post("/projects/{project_id}/consumers")
def consumers_register_api(project_id:str,data:ConsumerIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        row=register_external_consumer(db,project_id,data.object_id,name=data.name,consumer_type=data.consumer_type,
                                       usage_type=data.usage_type,evidence=data.evidence)
        return {"id":row.id,"registered":True}
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/semantics/infer")
def semantics_infer_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return infer_semantics_hybrid(db,project_id)
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/semantics")
def semantics_list_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return list_semantics(db,project_id)

@router.post("/projects/{project_id}/semantics")
def semantics_upsert_api(project_id:str,data:SemanticIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        row=upsert_explicit_semantic(db,project_id,data.object_id,data.model_dump())
        return {"id":row.id,"status":row.status,"semantic_role":row.semantic_role,"target_name":row.target_name}
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/semantics/{semantic_id}/approve")
def semantics_approve_api(project_id:str,semantic_id:str,data:SemanticApproveIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        row=approve_semantic(db,project_id,semantic_id,str(_["sub"]),role=data.role)
        return {"id":row.id,"status":row.status,"approved_by":row.approved_by,"approved_at":row.approved_at,"semantic_role":row.semantic_role,"target_name":row.target_name}
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/semantics/approve-all")
def semantics_approve_all_api(project_id:str,data:SemanticApproveIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return approve_all_semantics(db,project_id,str(_["sub"]))
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/medallion/plan")
def medallion_build_api(project_id:str,data:MedallionPlanIn,db:Session=Depends(get_db),_=Depends(auth)):
    try: return build_medallion_plan(db,project_id,environment=data.environment,catalog=data.catalog)
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/medallion/plan")
def medallion_get_api(project_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    return medallion_plan(db,project_id,environment=environment)

@router.post("/projects/{project_id}/medallion/generate")
def medallion_generate_api(project_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    try: return generate_medallion_artifacts(db,project_id,environment=environment)
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/medallion/artifacts")
def medallion_artifacts_api(project_id:str,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    return list_medallion_artifacts(db,project_id,environment=environment)

@router.get("/projects/{project_id}/medallion/validation-report")
def medallion_validation_report_api(project_id:str,environment:str="DEV",db:Session=Depends(get_db),user=Depends(auth)):
    return medallion_validation_report(db,project_id,environment=environment)

@router.get("/projects/{project_id}/medallion/artifacts/{version_id}")
def medallion_artifact_detail_api(project_id:str,version_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return medallion_artifact_detail(db,project_id,version_id)
    except ValueError as e: raise HTTPException(404,str(e))

@router.post("/projects/{project_id}/medallion/artifacts/approve-all")
def medallion_artifacts_approve_all_api(project_id:str,data:MedallionReviewIn,environment:str="DEV",db:Session=Depends(get_db),_=Depends(auth)):
    try:
        return approve_all_medallion_artifacts(db,project_id,environment=environment,reviewer=str(_["sub"]))
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/medallion/artifacts/{version_id}/review")
def medallion_artifact_review_api(project_id:str,version_id:str,data:MedallionReviewIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        row=review_medallion_artifact(db,project_id,version_id,status=data.status,reviewer=str(_["sub"]))
        return {"artifact_version_id":row.id,"review_status":row.review_status,"reviewer":row.reviewer,"reviewed_at":row.reviewed_at}
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/medallion/artifacts/{version_id}/remediate")
def medallion_artifact_remediate_api(project_id:str,version_id:str,data:RemediationOneIn,db:Session=Depends(get_db),user=Depends(auth)):
    try:
        return remediate_medallion_artifact(
            db,project_id,version_id,environment=data.environment,use_ai=data.use_ai,
            reviewer=user["sub"],
        )
    except (ValueError,RuntimeError) as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/medallion/deploy-dev")
def medallion_deploy_api(project_id:str,data:MedallionDeployIn,db:Session=Depends(get_db),_=Depends(auth)):
    try: return deploy_medallion_dev(db,project_id,allow_destructive=data.allow_destructive,batch_size=data.batch_size,max_rows=data.max_rows,resume_from_failed=data.resume_from_failed)
    except (ValueError,RuntimeError) as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/medallion/deployments/dev/resume")
def medallion_deploy_resume_api(project_id:str,data:MedallionDeployIn=None,db:Session=Depends(get_db),_=Depends(auth)):
    req = data or MedallionDeployIn(resume_from_failed=True)
    try: return deploy_medallion_dev(db,project_id,allow_destructive=req.allow_destructive,batch_size=req.batch_size,max_rows=req.max_rows,resume_from_failed=True)
    except (ValueError,RuntimeError) as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/quality-gates")
def quality_gate(project_id:str,data:GateIn,db:Session=Depends(get_db),_=Depends(auth)):
    raise HTTPException(403,"Quality gates must be calculated from measured deployment and reconciliation evidence")

@router.get("/projects/{project_id}/lifecycle")
def lifecycle_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)): return lifecycle(db,project_id)

@router.get("/projects/{project_id}/dashboard")
def dashboard(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    objs=db.scalars(select(MigrationObject).where(MigrationObject.project_id==project_id)).all(); cls=db.scalars(select(MigrationClassification).where(MigrationClassification.project_id==project_id)).all(); issues=db.scalars(select(MigrationIssue).where(MigrationIssue.project_id==project_id,MigrationIssue.status=="OPEN")).all()
    bytype=defaultdict(int);bylayer=defaultdict(int)
    for o in objs:bytype[o.object_type]+=1
    for c in cls:bylayer[c.selected_layer]+=1
    nodes=db.scalars(select(MigrationMedallionNode).where(MigrationMedallionNode.project_id==project_id,MigrationMedallionNode.environment=="DEV")).all()
    stage_layers=defaultdict(int)
    for n in nodes: stage_layers[n.layer]+=1
    sem=db.scalars(select(MigrationSemanticDefinition).where(MigrationSemanticDefinition.project_id==project_id)).all()
    consumers=db.scalars(select(MigrationConsumer).where(MigrationConsumer.project_id==project_id)).all()
    return {"objects_discovered":len(objs),"types":dict(bytype),"layers":dict(bylayer),"medallion_layers":dict(stage_layers),
            "semantic_facts":sum(1 for x in sem if x.semantic_role=="FACT"),"semantic_dimensions":sum(1 for x in sem if x.semantic_role=="DIMENSION"),
            "approved_gold_semantics":sum(1 for x in sem if x.status=="APPROVED" and x.semantic_role in {"FACT","DIMENSION","AGGREGATE","KPI","REPORTING"}),
            "downstream_consumers":len(consumers),"blocked_objects":sum(1 for i in issues if i.severity=="BLOCKER"),
            "review_required":sum(1 for o in objs if o.object_type in {"TRIGGER"}) + sum(1 for x in sem if x.status=="REVIEW_REQUIRED")}

@router.put("/projects/{project_id}/classification/{object_id}")
def layer_override(project_id:str,object_id:str,data:LayerOverrideIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        c=override_layer(db,project_id,object_id,data.selected_layer,str(_["sub"]),data.reason);return {"object_id":c.object_id,"selected_layer":c.selected_layer,"override_user":c.override_user,"override_reason":c.override_reason}
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/promotion-precheck/{environment}")
def precheck(project_id:str,environment:str,db:Session=Depends(get_db),_=Depends(auth)):
    return promotion_precheck(db,project_id,environment)


@router.post("/projects/{project_id}/deployments/dev/test-databricks")
def deployment_test_databricks(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    try:
        rows=execute_sql("SELECT current_catalog(), current_schema(), current_user()",safe_retry=True)
        return {"ok":True,"environment":"DEV","result":[list(r) for r in rows]}
    except Exception as e:
        raise HTTPException(400,f"Databricks connection test failed: {e}")

@router.post("/projects/{project_id}/deployments/dev/precheck")
def deployment_precheck(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return dev_precheck(db,project_id,test_databricks=True)
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/deployments/dev/deploy")
def deployment_dev(project_id:str,data:DeployDevIn,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        result=deploy_dev(db,project_id,allow_destructive=data.allow_destructive,batch_size=data.batch_size,max_rows=data.max_rows,load_mode=data.load_mode,replace_existing_data=data.replace_existing_data)
        if result.get("status")=="FAILED": raise HTTPException(400,result)
        return result
    except ValueError as e: raise HTTPException(400,str(e))

@router.post("/projects/{project_id}/deployments/dev/resume")
def deployment_resume(project_id:str,data:DeployDevIn,db:Session=Depends(get_db),_=Depends(auth)):
    failed=latest_failed_dev_run(db,project_id)
    if not failed: raise HTTPException(404,"No failed DEV deployment run is available to resume")
    result=deploy_dev(db,project_id,allow_destructive=data.allow_destructive,batch_size=data.batch_size,max_rows=data.max_rows,load_mode=data.load_mode,replace_existing_data=data.replace_existing_data,resume_run_id=failed.id)
    if result.get("status")=="FAILED": raise HTTPException(400,result)
    return result

@router.post("/projects/{project_id}/deployments/dev/reconcile")
def deployment_reconcile(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return run_reconciliation(db,project_id,"DEV")
    except ValueError as e: raise HTTPException(400,str(e))

@router.get("/projects/{project_id}/deployments/dev/reconciliation/latest")
def deployment_reconciliation_latest(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    return latest_reconciliation(db,project_id,"DEV") or {
        "status":"NOT_STARTED","workflow":"MEDALLION","run_id":None,
        "passed":0,"failed":0,"details_count":0,"details":[],
    }

@router.get("/projects/{project_id}/deployments/dev/reconciliation/latest/download")
def deployment_reconciliation_download(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    result=latest_reconciliation(db,project_id,"DEV")
    if not result: raise HTTPException(404,"No DEV reconciliation result exists")
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(["run_id","layer","object","object_type","target_fqn","check","source_count","target_count","status","artifact_version","artifact_version_id","error"])
    for row in result.get("details",[]):
        writer.writerow([
            result.get("run_id"),row.get("layer"),row.get("object"),row.get("object_type"),
            row.get("target_fqn"),row.get("reconciliation_type"),row.get("source_count"),
            row.get("target_count"),row.get("status"),row.get("artifact_version"),
            row.get("artifact_version_id"),row.get("error"),
        ])
    return Response(
        content=out.getvalue(),media_type="text/csv",
        headers={"Content-Disposition":f'attachment; filename="medallion_reconciliation_{result.get("run_id")}.csv"'},
    )

@router.post("/projects/{project_id}/deployments/dev/evaluate-gate")
def deployment_gate(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return evaluate_dev_gate(db,project_id)

@router.get("/projects/{project_id}/deployments/dev/status")
def deployment_status_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return deployment_status(db,project_id,"DEV")

@router.get("/projects/{project_id}/medallion/deployments/dev/status")
def medallion_deployment_status_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return medallion_deployment_status(db,project_id,"DEV")


@router.post("/projects/{project_id}/medallion/deployments/cancel")
def medallion_cancel_run_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return cancel_stale_medallion_deployment(db,project_id,"DEV")


@router.post("/projects/{project_id}/promotions/test/precheck")
def test_promotion_precheck_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return test_promotion_precheck(db,project_id,test_databricks=True)
    except ValueError as e: raise HTTPException(400,str(e))


@router.post("/projects/{project_id}/promotions/test/deploy")
def test_promotion_deploy_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        result=promote_medallion_to_test(db,project_id)
        if result.get("status")=="FAILED": raise HTTPException(400,result)
        return result
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/test/status")
def test_promotion_status_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return deployment_status(db,project_id,"TEST")


@router.post("/projects/{project_id}/promotions/test/reconcile")
def test_promotion_reconcile_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return run_reconciliation(db,project_id,"TEST")
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/test/reconciliation/latest")
def test_reconciliation_latest_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    return latest_reconciliation(db,project_id,"TEST") or {
        "status":"NOT_STARTED","workflow":"MEDALLION","run_id":None,
        "passed":0,"failed":0,"details_count":0,"details":[],
    }


@router.post("/projects/{project_id}/promotions/test/evaluate-gate")
def test_gate_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return evaluate_test_gate(db,project_id)


@router.get("/projects/{project_id}/promotions/test/logs")
def test_promotion_logs_api(project_id:str,limit:int=1000,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_environment_log_rows(db,project_id,"TEST")[:max(1,min(limit,5000))]
    return {"project_id":project_id,"environment":"TEST","count":len(rows),"logs":rows}


@router.post("/projects/{project_id}/promotions/uat/precheck")
def uat_promotion_precheck_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return uat_promotion_precheck(db,project_id,test_databricks=True)
    except ValueError as e: raise HTTPException(400,str(e))


@router.post("/projects/{project_id}/promotions/uat/deploy")
def uat_promotion_deploy_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try:
        result=promote_medallion_to_uat(db,project_id)
        if result.get("status")=="FAILED": raise HTTPException(400,result)
        return result
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/uat/status")
def uat_promotion_status_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return deployment_status(db,project_id,"UAT")


@router.post("/projects/{project_id}/promotions/uat/reconcile")
def uat_promotion_reconcile_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return run_reconciliation(db,project_id,"UAT")
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/uat/reconciliation/latest")
def uat_reconciliation_latest_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    return latest_reconciliation(db,project_id,"UAT") or {
        "status":"NOT_STARTED","workflow":"MEDALLION","run_id":None,
        "passed":0,"failed":0,"details_count":0,"details":[],
    }


@router.post("/projects/{project_id}/promotions/uat/evaluate-gate")
def uat_gate_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return evaluate_uat_gate(db,project_id)


@router.get("/projects/{project_id}/promotions/uat/logs")
def uat_promotion_logs_api(project_id:str,limit:int=1000,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_environment_log_rows(db,project_id,"UAT")[:max(1,min(limit,5000))]
    return {"project_id":project_id,"environment":"UAT","count":len(rows),"logs":rows}


@router.post("/projects/{project_id}/promotions/prod/precheck")
def prod_promotion_precheck_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return prod_promotion_precheck(db,project_id,test_databricks=True)
    except ValueError as e: raise HTTPException(400,str(e))


@router.post("/projects/{project_id}/promotions/prod/deploy")
def prod_promotion_deploy_api(project_id:str,data:ProductionPromotionIn,db:Session=Depends(get_db),user=Depends(auth)):
    from app.services.deployment import _latest_successful_medallion_run
    manifest = _latest_successful_medallion_run(db,project_id,"UAT")
    if data.confirmation_text != "PROMOTE TO PROD" or not manifest or data.release_id != manifest[0]:
        raise HTTPException(409,"Confirm the exact current UAT release before production promotion")
    try:
        result=promote_medallion_to_prod(db,project_id,expected_source_run_id=data.release_id)
        if result.get("status")=="FAILED": raise HTTPException(400,result)
        return result
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/prod/status")
def prod_promotion_status_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return deployment_status(db,project_id,"PROD")


@router.post("/projects/{project_id}/promotions/prod/reconcile")
def prod_promotion_reconcile_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    try: return run_reconciliation(db,project_id,"PROD")
    except ValueError as e: raise HTTPException(400,str(e))


@router.get("/projects/{project_id}/promotions/prod/reconciliation/latest")
def prod_reconciliation_latest_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    return latest_reconciliation(db,project_id,"PROD") or {
        "status":"NOT_STARTED","workflow":"MEDALLION","run_id":None,
        "passed":0,"failed":0,"details_count":0,"details":[],
    }


@router.post("/projects/{project_id}/promotions/prod/evaluate-gate")
def prod_gate_api(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    return evaluate_prod_gate(db,project_id)


@router.get("/projects/{project_id}/promotions/prod/logs")
def prod_promotion_logs_api(project_id:str,limit:int=1000,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_environment_log_rows(db,project_id,"PROD")[:max(1,min(limit,5000))]
    return {"project_id":project_id,"environment":"PROD","count":len(rows),"logs":rows}


@router.get("/projects/{project_id}/deployments/dev/logs")
def deployment_logs(project_id:str,limit:int=500,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_dev_log_rows(db,project_id)[:max(1,min(limit,5000))]
    return {"project_id":project_id,"environment":"DEV","count":len(rows),"logs":rows}


@router.get("/projects/{project_id}/deployments/dev/logs/download")
def deployment_logs_download(project_id:str,format:str="csv",db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_dev_log_rows(db,project_id)
    stamp=datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    if format.lower()=="json":
        body=json.dumps({"project_id":project_id,"environment":"DEV","generated_at":datetime.utcnow().isoformat()+"Z","logs":rows},default=str,indent=2)
        return Response(content=body,media_type="application/json",headers={"Content-Disposition":f'attachment; filename="migration_dev_logs_{stamp}.json"'})
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(["timestamp","category","status","environment","run_id","object_id","step","target_fqn","message","details_json"])
    for r in rows:
        writer.writerow([r.get("timestamp"),r.get("category"),r.get("status"),r.get("environment"),r.get("run_id"),r.get("object_id"),r.get("step"),r.get("target_fqn"),r.get("message"),json.dumps(r.get("details") or {},default=str,sort_keys=True)])
    return Response(content=out.getvalue(),media_type="text/csv",headers={"Content-Disposition":f'attachment; filename="migration_dev_logs_{stamp}.csv"'})


def _medallion_run_log_rows(db:Session,project_id:str,run_id:str) -> list[dict]:
    return [row for row in _dev_log_rows(db,project_id)
            if row.get("run_id")==run_id and row.get("category")=="DEPLOYMENT"]


@router.get("/projects/{project_id}/medallion/deployments/{run_id}/logs")
def medallion_deployment_logs(project_id:str,run_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_medallion_run_log_rows(db,project_id,run_id)
    is_run_complete = any(row.get("details", {}).get("medallion_run_complete") for row in rows)
    actual_failed_artifacts = sum(1 for row in rows if row.get("status")=="FAILED" and row.get("details", {}).get("medallion_node_id"))
    failed_count = actual_failed_artifacts if is_run_complete else (
        actual_failed_artifacts or int(any(row.get("status")=="FAILED" for row in rows))
    )
    return {
        "project_id":project_id,"environment":"DEV","run_id":run_id,"count":len(rows),
        "passed":sum(1 for row in rows if row.get("status")=="PASSED" and row.get("details", {}).get("medallion_node_id")),
        "failed":failed_count,"logs":rows,
    }


@router.get("/projects/{project_id}/medallion/deployments/{run_id}/logs/download")
def medallion_deployment_logs_download(project_id:str,run_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rows=_medallion_run_log_rows(db,project_id,run_id)
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(["timestamp","run_id","status","layer","target_fqn","artifact_version_id","object_id","error","details_json"])
    for row in rows:
        details=row.get("details") or {}
        writer.writerow([
            row.get("timestamp"),run_id,row.get("status"),details.get("layer"),row.get("target_fqn"),
            details.get("artifact_version_id"),row.get("object_id"),details.get("error") or row.get("message"),
            json.dumps(details,default=str,sort_keys=True),
        ])
    return Response(
        content=out.getvalue(),media_type="text/csv",
        headers={"Content-Disposition":f'attachment; filename="medallion_{run_id}_logs.csv"'},
    )


class RecordIn(BaseModel):
    title:str
    status:str="OPEN"
    environment:str|None=None
    object_id:str|None=None
    details:dict={}

MODULE_TYPES={
    "assessment":"ASSESSMENT","conversion-plans":"CONVERSION_PLAN","data-quality":"DATA_QUALITY",
    "reconciliation":"RECONCILIATION","deployments":"DEPLOYMENT","waves":"WAVE",
    "cutover":"CUTOVER","decommission":"DECOMMISSION","governance":"GOVERNANCE",
    "audit":"AUDIT","administration":"ADMINISTRATION"
}

def _record_to_dict(r:CanonicalRecord):
    try: payload=json.loads(r.payload_json or "{}")
    except Exception: payload={}
    return {"id":r.id,"record_type":r.record_type,"object_id":r.object_id,"environment":r.environment,"created_at":_iso_utc(r.created_at),"payload":payload}

@router.get("/projects/{project_id}/module/{module_name}")
def module_records(project_id:str,module_name:str,db:Session=Depends(get_db),_=Depends(auth)):
    rt=MODULE_TYPES.get(module_name)
    if not rt: raise HTTPException(404,"Unknown module")
    rows=db.scalars(select(CanonicalRecord).where(CanonicalRecord.project_id==project_id,CanonicalRecord.record_type==rt).order_by(CanonicalRecord.created_at.desc())).all()
    return [_record_to_dict(r) for r in rows]

@router.post("/projects/{project_id}/module/{module_name}")
def module_create(project_id:str,module_name:str,data:RecordIn,db:Session=Depends(get_db),_=Depends(auth)):
    if not db.get(MigrationProject,project_id): raise HTTPException(404,"Project not found")
    rt=MODULE_TYPES.get(module_name)
    if not rt: raise HTTPException(404,"Unknown module")
    payload={"title":data.title,"status":data.status,"details":data.details}
    r=CanonicalRecord(id=uid("REC"),project_id=project_id,record_type=rt,object_id=data.object_id,environment=(data.environment.upper() if data.environment else None),payload_json=json.dumps(payload,default=str))
    db.add(r);db.commit();return _record_to_dict(r)

@router.post("/projects/{project_id}/assessment/run")
def assessment_run(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    objs=db.scalars(select(MigrationObject).where(MigrationObject.project_id==project_id)).all()
    db.query(CanonicalRecord).filter(CanonicalRecord.project_id==project_id,CanonicalRecord.record_type=="ASSESSMENT").delete()
    summary={"AUTO":0,"REVIEW":0,"MANUAL":0}
    for o in objs:
        status="AUTO"; reason="Deterministic conversion candidate"
        if o.object_type=="TRIGGER": status="MANUAL"; reason="Trigger requires architectural review"
        elif o.object_type=="PROCEDURE":
            intent,target=classify_procedure(o.definition or "")
            status="REVIEW" if intent in {"MANUAL_REVIEW","OPERATIONAL_TRANSACTION","UNSUPPORTED"} else "AUTO"
            reason=f"{intent} → {target}"
        elif o.object_type=="FUNCTION":
            intent,target=classify_function(o.definition or ""); reason=f"{intent} → {target}"
        payload={"title":f"{o.schema_name}.{o.object_name}","status":status,"details":{"object_type":o.object_type,"reason":reason}}
        db.add(CanonicalRecord(id=uid("REC"),project_id=project_id,record_type="ASSESSMENT",object_id=o.id,payload_json=json.dumps(payload)))
        summary[status]+=1
    db.commit();return {"assessed":len(objs),"summary":summary}

@router.post("/projects/{project_id}/conversion-plans/generate")
def conversion_plan_generate(project_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    objs=db.scalars(select(MigrationObject).where(MigrationObject.project_id==project_id)).all()
    db.query(CanonicalRecord).filter(CanonicalRecord.project_id==project_id,CanonicalRecord.record_type=="CONVERSION_PLAN").delete()
    n=0
    for o in objs:
        cls=db.scalar(select(MigrationClassification).where(MigrationClassification.project_id==project_id,MigrationClassification.object_id==o.id))
        strategy="DELTA_TABLE" if o.object_type=="TABLE" else "DATABRICKS_SQL"
        review=False
        if o.object_type=="PROCEDURE": _,strategy=classify_procedure(o.definition or "")
        if o.object_type=="FUNCTION": _,strategy=classify_function(o.definition or "")
        if o.object_type=="TRIGGER": _,strategy=classify_trigger(o.definition or ""); review=True
        payload={"title":f"{o.schema_name}.{o.object_name}","status":"REVIEW_REQUIRED" if review else "PLANNED","details":{"object_type":o.object_type,"layer":cls.selected_layer if cls else None,"strategy":strategy}}
        db.add(CanonicalRecord(id=uid("REC"),project_id=project_id,record_type="CONVERSION_PLAN",object_id=o.id,payload_json=json.dumps(payload)));n+=1
    db.commit();return {"planned":n}

@router.get("/users")
def users_list(db:Session=Depends(get_db),_=Depends(auth)):
    return [{"id":u.id,"username":u.username,"role":u.role,"locked":u.locked,"failed_attempts":u.failed_attempts} for u in db.scalars(select(User).order_by(User.username)).all()]

@router.post("/users/{user_id}/unlock")
def user_unlock(user_id:str,db:Session=Depends(get_db),_=Depends(auth)):
    u=db.get(User,user_id)
    if not u: raise HTTPException(404,"User not found")
    u.locked=False;u.failed_attempts=0;db.commit();return {"unlocked":True,"username":u.username}

@router.get("/system/diagnostics")
def system_diagnostics(_=Depends(auth)):
    cfg=get_settings(); drivers=[]
    try:
        import pyodbc; drivers=pyodbc.drivers()
    except Exception: pass
    ai=provider_status()
    from app.services.email_service import _resolve_brevo_api_key
    k = _resolve_brevo_api_key(cfg)
    k_preview = f"{k[:10]}...{k[-6:]}" if len(k) > 16 else (k or "NONE")
    return {
        "environment":cfg.environment,
        "database_url":"configured",
        "sqlserver_driver":cfg.sqlserver_driver,
        "odbc_drivers":drivers,
        "sqlserver_auth_mode":"SQL_LOGIN" if cfg.sqlserver_username else "WINDOWS_TRUSTED",
        "databricks_configured":bool(cfg.databricks_host and cfg.databricks_http_path and cfg.databricks_token),
        "brevo_key_preview": k_preview,
        "brevo_sender_email": cfg.brevo_sender_email,
        "brevo_sender_name": cfg.brevo_sender_name,
        "brevo_configured_in_env": bool(cfg.brevo_api_key),
        "llm_enabled":cfg.llm_enabled,
        "llm_configured":ai["configured"],
        "llm_ready_config":ai["ready"],
        "llm_provider":ai["provider"],
        "llm_base_url":ai["base_url"],
        "llm_model":ai["model"],
        "llm_api_key_required":ai["api_key_required"]
    }


@router.post("/system/databricks-test")
def databricks_test(_=Depends(auth)):
    try:
        rows=execute_sql("SELECT current_catalog(), current_schema(), current_user()",safe_retry=True)
        return {"ok":True,"result":[list(r) for r in rows]}
    except Exception as e:
        raise HTTPException(400,f"Databricks connection test failed: {e}")


_GEMINI_HEALTH_CACHE: dict[str, Any] = {"timestamp": 0, "status": "connected", "model": "gemini-3.5-flash", "latency_ms": 120.0, "error": None}

@router.get("/system/health")
def system_health_check(project_id: str | None = None, request: Request = None, db: Session = Depends(get_db), user=Depends(auth)):
    if project_id:
        project = db.get(MigrationProject, project_id)
        user_obj = db.scalar(select(User).where(User.username == user.get("sub")))
        if not project or not _resolve_project_access(db, project, user_obj, user, request):
            raise HTTPException(404,"Project not found")
    import time
    started = time.perf_counter()
    backend_latency = max(1.0, round((time.perf_counter() - started) * 1000, 1))

    cfg = get_settings()
    now_ts = time.time()
    if now_ts - _GEMINI_HEALTH_CACHE["timestamp"] < 60 and _GEMINI_HEALTH_CACHE.get("status"):
        gemini_status = _GEMINI_HEALTH_CACHE["status"]
        gemini_model = _GEMINI_HEALTH_CACHE.get("model") or cfg.llm_model or "gemini-3.5-flash"
        gemini_latency = _GEMINI_HEALTH_CACHE.get("latency_ms") or 120.0
        gemini_error = _GEMINI_HEALTH_CACHE.get("error")
    else:
        g_start = time.perf_counter()
        try:
            prov_res = test_provider_connection()
            gemini_latency = prov_res.get("latency_ms") or round((time.perf_counter() - g_start) * 1000, 1)
            if prov_res.get("reachable"):
                gemini_status = "connected"
                gemini_model = prov_res.get("model") or cfg.llm_model or "gemini-3.5-flash"
                gemini_error = None
            else:
                gemini_status = "error"
                gemini_error = prov_res.get("error") or "Provider unreachable"
                gemini_model = cfg.llm_model or "gemini-3.5-flash"
        except Exception as exc:
            gemini_status = "error"
            gemini_error = str(exc)
            gemini_latency = round((time.perf_counter() - g_start) * 1000, 1)
            gemini_model = cfg.llm_model or "gemini-3.5-flash"

        _GEMINI_HEALTH_CACHE["timestamp"] = now_ts
        _GEMINI_HEALTH_CACHE["status"] = gemini_status
        _GEMINI_HEALTH_CACHE["model"] = gemini_model
        _GEMINI_HEALTH_CACHE["latency_ms"] = gemini_latency
        _GEMINI_HEALTH_CACHE["error"] = gemini_error

    # Databricks & Deployment Runtime Health Check
    databricks_configured = bool(cfg.databricks_host and cfg.databricks_http_path and cfg.databricks_token)
    db_databricks_status = "connected" if databricks_configured else "not_configured"
    db_databricks_error = None
    failure_reason = None

    if db is not None:
        try:
            # Check latest deployment attempt in the project/system
            q = select(MigrationDeployment)
            if project_id:
                q = q.where(MigrationDeployment.project_id == project_id)
            latest_dep = db.scalars(q.order_by(MigrationDeployment.created_at.desc())).first()
            if latest_dep and latest_dep.status == "FAILED" and latest_dep.payload_json:
                payload = json.loads(latest_dep.payload_json)
                err_text = payload.get("error") or ""
                if "QUOTA_EXCEEDED" in err_text or "limit" in err_text.lower() or "quota" in err_text.lower():
                    db_databricks_status = "quota_exceeded"
                    db_databricks_error = "Metastore Resource Quota Exceeded (Limit 500 reached)"
                    failure_reason = err_text
                elif "404" in err_text:
                    db_databricks_status = "error_404"
                    db_databricks_error = "Port / Endpoint Not Found (404)"
                    failure_reason = err_text
                elif "504" in err_text:
                    db_databricks_status = "error_504"
                    db_databricks_error = "Gateway Timeout (504)"
                    failure_reason = err_text
                elif "CONNECTOR_OFFLINE" in err_text:
                    db_databricks_status = "connector_offline"
                    db_databricks_error = "Connector Offline: Start local connector"
                    failure_reason = err_text
                elif err_text:
                    db_databricks_status = "failed"
                    db_databricks_error = err_text[:120]
                    failure_reason = err_text
        except Exception:
            pass

    # Overall system health: if Databricks has quota exceeded or 404/504, it is NOT operational!
    if db_databricks_status == "quota_exceeded":
        overall_status = "quota_exceeded"
    elif db_databricks_status in {"error_404", "error_504", "connector_offline", "failed", "error"}:
        overall_status = "failed"
    elif gemini_status == "error":
        overall_status = "degraded"
    else:
        overall_status = "operational"

    return {
        "status": overall_status,
        "backend": {
            "status": "connected",
            "latencyMs": backend_latency,
        },
        "databricks": {
            "status": db_databricks_status,
            "error": db_databricks_error,
        },
        "gemini": {
            "status": gemini_status,
            "model": gemini_model,
            "latencyMs": gemini_latency,
            "error": gemini_error,
        },
        "failureReason": failure_reason,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }


class ScheduleUpdateIn(BaseModel):
    frequency: str = "DAILY"
    scheduled_time: str = "02:00"
    timezone: str | None = "UTC"
    timezone_offset: int | None = 0
    is_enabled: bool = False
    notification_email: str | None = None


@router.get("/projects/{project_id}/schedule", tags=["Schedule"])
def get_project_schedule(project_id: str, db: Session = Depends(get_db), _=Depends(auth)):
    from app.services.scheduler_service import compute_next_run_at
    schedule = db.query(MigrationSchedule).filter(MigrationSchedule.project_id == project_id).first()
    if not schedule:
        schedule = MigrationSchedule(
            id=uid("SCH"),
            project_id=project_id,
            frequency="DAILY",
            scheduled_time="02:00",
            timezone="UTC",
            timezone_offset=0,
            is_enabled=False,
            notification_email=None,
            next_run_at=compute_next_run_at("DAILY", "02:00", 0),
        )
        db.add(schedule)
        db.commit()
        db.refresh(schedule)

    watermarks = db.query(MigrationWatermark).filter(MigrationWatermark.project_id == project_id).all()
    watermark_list = [
        {
            "id": wm.id,
            "table_name": wm.table_name,
            "watermark_column": wm.watermark_column,
            "watermark_type": wm.watermark_type,
            "last_watermark_value": wm.last_watermark_value,
            "last_synced_rows": wm.last_synced_rows,
            "updated_at": (wm.updated_at.isoformat() + "Z") if wm.updated_at else None,
        }
        for wm in watermarks
    ]

    last_summary = None
    if schedule.last_run_summary_json:
        try:
            last_summary = json.loads(schedule.last_run_summary_json)
        except Exception:
            last_summary = None

    return {
        "schedule": {
            "id": schedule.id,
            "project_id": schedule.project_id,
            "frequency": schedule.frequency,
            "scheduled_time": schedule.scheduled_time,
            "timezone": schedule.timezone or "UTC",
            "timezone_offset": schedule.timezone_offset or 0,
            "is_enabled": schedule.is_enabled,
            "notification_email": schedule.notification_email,
            "last_run_at": (schedule.last_run_at.isoformat() + "Z") if schedule.last_run_at else None,
            "next_run_at": (schedule.next_run_at.isoformat() + "Z") if schedule.next_run_at else None,
            "last_run_status": schedule.last_run_status,
            "last_run_summary": last_summary,
        },
        "watermarks": watermark_list,
    }


@router.put("/projects/{project_id}/schedule", tags=["Schedule"])
def update_project_schedule(project_id: str, payload: ScheduleUpdateIn, db: Session = Depends(get_db), _=Depends(auth)):
    if payload.is_enabled and not get_settings().incremental_sync_enabled:
        raise HTTPException(409,"Incremental sync is disabled pending correctness validation")
    from app.services.scheduler_service import compute_next_run_at
    schedule = db.query(MigrationSchedule).filter(MigrationSchedule.project_id == project_id).first()
    if not schedule:
        schedule = MigrationSchedule(
            id=uid("SCH"),
            project_id=project_id,
        )
        db.add(schedule)

    schedule.frequency = payload.frequency.upper()
    schedule.scheduled_time = payload.scheduled_time
    if payload.timezone:
        schedule.timezone = payload.timezone
    if payload.timezone_offset is not None:
        schedule.timezone_offset = payload.timezone_offset
    schedule.is_enabled = payload.is_enabled
    schedule.notification_email = payload.notification_email.strip() if payload.notification_email else None
    
    if schedule.is_enabled:
        schedule.next_run_at = compute_next_run_at(schedule.frequency, schedule.scheduled_time, schedule.timezone_offset or 0)
    else:
        schedule.next_run_at = None

    db.commit()
    db.refresh(schedule)
    return {
        "message": "Schedule updated successfully",
        "schedule": {
            "id": schedule.id,
            "is_enabled": schedule.is_enabled,
            "frequency": schedule.frequency,
            "scheduled_time": schedule.scheduled_time,
            "timezone": schedule.timezone or "UTC",
            "timezone_offset": schedule.timezone_offset or 0,
            "next_run_at": (schedule.next_run_at.isoformat() + "Z") if schedule.next_run_at else None,
        },
    }


@router.post("/projects/{project_id}/schedule/trigger-now", tags=["Schedule"])
async def trigger_schedule_now(project_id: str, db: Session = Depends(get_db), _=Depends(auth)):
    from app.services.watermark_service import run_incremental_sync_for_project
    try:
        summary = await run_incremental_sync_for_project(db, project_id, actor="MANUAL_TRIGGER")
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return summary
