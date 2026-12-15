from __future__ import annotations
from datetime import datetime
from sqlalchemy import String, Integer, DateTime, Text, Float, Boolean, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class ProjectScoped:
    project_id: Mapped[str] = mapped_column(String(64), index=True)

class MigrationProject(Base):
    __tablename__ = "migration_project"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True, default="admin")
    workspace_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    visibility: Mapped[str] = mapped_column(String(32), default="PRIVATE")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("name", "created_by", "workspace_id", name="uq_project_name_owner_ws"),)

class MigrationProjectMember(Base, ProjectScoped):
    __tablename__ = "migration_project_member"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_identifier: Mapped[str] = mapped_column(String(255), index=True)
    project_role: Mapped[str] = mapped_column(String(32), default="VIEWER")  # OWNER / EDITOR / VIEWER
    granted_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "user_identifier", name="uq_project_member"),)

class MigrationDatabricksConfiguration(Base, ProjectScoped):
    """Project-scoped workspace coordinates; secrets stay in the runtime secret store."""
    __tablename__ = "migration_databricks_configuration"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_host: Mapped[str] = mapped_column(String(512))
    http_path: Mapped[str] = mapped_column(String(512))
    token_env_key: Mapped[str] = mapped_column(String(255), default="DATABRICKS_TOKEN")
    token_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    catalog_prefix: Mapped[str] = mapped_column(String(255), default="migration")
    status: Mapped[str] = mapped_column(String(32), default="NOT_TESTED")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", name="uq_databricks_config_project"),)

class MigrationEnvironmentPlan(Base, ProjectScoped):
    __tablename__ = "migration_environment_plan"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    environment: Mapped[str] = mapped_column(String(16), index=True)
    catalog_name: Mapped[str] = mapped_column(String(255))
    schemas_json: Mapped[str] = mapped_column(Text, default='["bronze","silver","gold"]')
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)
    preflight_json: Mapped[str] = mapped_column(Text, default="{}")
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    provisioned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "environment", name="uq_environment_plan_scope"),)

class MigrationSource(Base, ProjectScoped):
    __tablename__ = "migration_source"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    server_name: Mapped[str] = mapped_column(String(255))
    database_name: Mapped[str] = mapped_column(String(255))
    profile_name: Mapped[str] = mapped_column(String(255))
    engine: Mapped[str] = mapped_column(String(32), default="SQLSERVER")
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schema_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    credential_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    # DRAFT rows are created by the Prerequisites & Readiness Agent for unsaved sources and promoted to ACTIVE on Add Source.
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", server_default="ACTIVE", index=True)

class MigrationObject(Base, ProjectScoped):
    __tablename__ = "migration_object"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    database_name: Mapped[str] = mapped_column(String(255))
    schema_name: Mapped[str] = mapped_column(String(255))
    object_name: Mapped[str] = mapped_column(String(255))
    object_type: Mapped[str] = mapped_column(String(64), index=True)
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    __table_args__ = (UniqueConstraint("project_id","source_id","database_name","schema_name","object_name","object_type", name="uq_obj_scope"),)

class MigrationColumn(Base, ProjectScoped):
    __tablename__ = "migration_column"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    column_name: Mapped[str] = mapped_column(String(255))
    ordinal: Mapped[int] = mapped_column(Integer)
    data_type: Mapped[str] = mapped_column(String(128))
    max_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    precision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scale: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nullable: Mapped[bool] = mapped_column(Boolean, default=True)
    is_identity: Mapped[bool] = mapped_column(Boolean, default=False)
    is_computed: Mapped[bool] = mapped_column(Boolean, default=False)
    default_definition: Mapped[str | None] = mapped_column(Text, nullable=True)

class MigrationDependency(Base, ProjectScoped):
    __tablename__ = "migration_dependency"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    referenced_database: Mapped[str | None] = mapped_column(String(255), nullable=True)
    referenced_schema: Mapped[str | None] = mapped_column(String(255), nullable=True)
    referenced_object: Mapped[str] = mapped_column(String(255))
    referenced_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dependency_type: Mapped[str] = mapped_column(String(32), default="LOCAL")

class MigrationClassification(Base, ProjectScoped):
    __tablename__ = "migration_classification"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    recommended_layer: Mapped[str] = mapped_column(String(16))
    selected_layer: Mapped[str] = mapped_column(String(16))
    classification_reason: Mapped[str] = mapped_column(Text)
    confidence_score: Mapped[float] = mapped_column(Float)
    classification_method: Mapped[str] = mapped_column(String(64))
    override_user: Mapped[str | None] = mapped_column(String(255), nullable=True)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

class MigrationMapping(Base, ProjectScoped):
    __tablename__ = "migration_mapping"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    source_fqn: Mapped[str] = mapped_column(String(1024))
    target_fqn: Mapped[str] = mapped_column(String(1024))
    target_layer: Mapped[str] = mapped_column(String(16))
    environment: Mapped[str] = mapped_column(String(16))

class MigrationArtifact(Base, ProjectScoped):
    __tablename__ = "migration_artifact"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    artifact_type: Mapped[str] = mapped_column(String(64))
    current_version: Mapped[int] = mapped_column(Integer, default=0)

class MigrationArtifactVersion(Base, ProjectScoped):
    __tablename__ = "migration_artifact_version"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    source_hash: Mapped[str] = mapped_column(String(64))
    target_hash: Mapped[str] = mapped_column(String(64))
    generator_version: Mapped[str] = mapped_column(String(64), default="enterprise-1.0")
    rule_version: Mapped[str] = mapped_column(String(64), default="rules-1.0")
    ai_provider: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("artifact_id","version", name="uq_artifact_version"),)

class MigrationReview(Base, ProjectScoped):
    __tablename__ = "migration_review"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_version_id: Mapped[str] = mapped_column(String(64), index=True)
    review_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    reviewer: Mapped[str] = mapped_column(String(255))
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class MigrationIssue(Base, ProjectScoped):
    __tablename__ = "migration_issue"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    issue_type: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    technical_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="OPEN")

class MigrationRun(Base, ProjectScoped):
    __tablename__ = "migration_run"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stage: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(32), default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checkpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)

class MigrationQualityGate(Base, ProjectScoped):
    __tablename__ = "migration_quality_gate"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(32))
    pass_count: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    blocker_count: Mapped[int] = mapped_column(Integer, default=0)
    deployment_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class MigrationSchemaDrift(Base, ProjectScoped):
    __tablename__ = "migration_schema_drift"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    drift_type: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(32))
    details: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class User(Base):
    __tablename__ = "migration_user"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(32), default="VIEWER")
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    otp: Mapped[str | None] = mapped_column(String(16), nullable=True)
    otp_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    otp_attempts: Mapped[int] = mapped_column(Integer, default=0)
    password_proof_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_proof_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    session_version: Mapped[int] = mapped_column(Integer, default=0)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)

# Generic project-scoped control tables required by the canonical model but represented compactly.
class CanonicalRecord(Base, ProjectScoped):
    __tablename__ = "migration_canonical_record"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    record_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    environment: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

# 2.3.0 semantic Medallion planning models. These are intentionally separate from
# the source-object mapping tables because one SQL Server object can produce
# multiple Databricks targets across Bronze, Silver and Gold.
class MigrationSemanticDefinition(Base, ProjectScoped):
    __tablename__ = "migration_semantic_definition"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    semantic_role: Mapped[str] = mapped_column(String(32), index=True)  # FACT/DIMENSION/AGGREGATE/KPI/REPORTING/ENTITY
    target_name: Mapped[str] = mapped_column(String(255))
    grain_json: Mapped[str] = mapped_column(Text, default="[]")
    business_keys_json: Mapped[str] = mapped_column(Text, default="[]")
    dimension_keys_json: Mapped[str] = mapped_column(Text, default="[]")
    attributes_json: Mapped[str] = mapped_column(Text, default="[]")
    measures_json: Mapped[str] = mapped_column(Text, default="[]")
    scd_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    definition_source: Mapped[str] = mapped_column(String(32), default="INFERRED")
    status: Mapped[str] = mapped_column(String(32), default="INFERRED", index=True)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id","object_id","semantic_role","target_name", name="uq_semantic_scope"),)

class MigrationConsumer(Base, ProjectScoped):
    __tablename__ = "migration_consumer"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    producer_object_id: Mapped[str] = mapped_column(String(64), index=True)
    consumer_object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    consumer_name: Mapped[str] = mapped_column(String(512))
    consumer_type: Mapped[str] = mapped_column(String(64))
    usage_type: Mapped[str] = mapped_column(String(64), default="READ")
    dependency_depth: Mapped[int] = mapped_column(Integer, default=1)
    evidence_type: Mapped[str] = mapped_column(String(64), default="SQL_DEPENDENCY")
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    confidence_score: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class MigrationMedallionNode(Base, ProjectScoped):
    __tablename__ = "migration_medallion_node"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    semantic_definition_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    environment: Mapped[str] = mapped_column(String(16), index=True)
    layer: Mapped[str] = mapped_column(String(16), index=True)  # SOURCE/BRONZE/SILVER/GOLD
    node_type: Mapped[str] = mapped_column(String(64), index=True)  # DATA/VIEW/ROUTINE/FUNCTION/SEMANTIC_MODEL
    model_role: Mapped[str] = mapped_column(String(32), default="ENTITY")
    target_name: Mapped[str] = mapped_column(String(255))
    target_fqn: Mapped[str] = mapped_column(String(1024))
    generation_strategy: Mapped[str] = mapped_column(String(64))
    confidence_score: Mapped[float] = mapped_column(Float, default=1.0)
    status: Mapped[str] = mapped_column(String(32), default="PLANNED")
    review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    lineage_json: Mapped[str] = mapped_column(Text, default="{}")
    transformation_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id","environment","target_fqn", name="uq_medallion_target"),)

class MigrationMedallionEdge(Base, ProjectScoped):
    __tablename__ = "migration_medallion_edge"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    environment: Mapped[str] = mapped_column(String(16), index=True)
    from_node_id: Mapped[str] = mapped_column(String(64), index=True)
    to_node_id: Mapped[str] = mapped_column(String(64), index=True)
    edge_type: Mapped[str] = mapped_column(String(64), default="LINEAGE")
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id","environment","from_node_id","to_node_id","edge_type", name="uq_medallion_edge"),)

class MigrationStageArtifact(Base, ProjectScoped):
    __tablename__ = "migration_stage_artifact"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(64), index=True)
    artifact_type: Mapped[str] = mapped_column(String(64))
    current_version: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("project_id","node_id", name="uq_stage_artifact_node"),)

class MigrationStageArtifactVersion(Base, ProjectScoped):
    __tablename__ = "migration_stage_artifact_version"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(64), index=True)
    node_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    executable: Mapped[bool] = mapped_column(Boolean, default=True)
    validation_status: Mapped[str] = mapped_column(String(32), default="NOT_RUN")
    validation_json: Mapped[str] = mapped_column(Text, default="{}")
    review_status: Mapped[str] = mapped_column(String(32), default="PENDING_REVIEW")
    reviewer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    generator_version: Mapped[str] = mapped_column(String(64), default="medallion-2.3.0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("artifact_id","version", name="uq_stage_artifact_version"),)


# Release 7 prompt-native design. Prompt requirements are versioned separately from
# generated artifacts so an approval can always be tied to the exact prompt,
# metadata snapshot, mappings, and clarification answers that produced it.
class MigrationMetadataSnapshot(Base, ProjectScoped):
    __tablename__ = "migration_metadata_snapshot"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PromptSpecification(Base, ProjectScoped):
    __tablename__ = "migration_prompt_specification"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    target_environment: Mapped[str] = mapped_column(String(16), default="DEV")
    current_status: Mapped[str] = mapped_column(String(48), default="PROMPT_SUBMITTED", index=True)
    current_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PromptSpecificationVersion(Base, ProjectScoped):
    __tablename__ = "migration_prompt_specification_version"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    specification_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    original_prompt: Mapped[str] = mapped_column(Text)
    parsed_json: Mapped[str] = mapped_column(Text, default="{}")
    metadata_snapshot_id: Mapped[str] = mapped_column(String(64), index=True)
    parser_provider: Mapped[str] = mapped_column(String(64), default="DETERMINISTIC")
    parser_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checksum: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("specification_id", "version", name="uq_prompt_specification_version"),)


class PromptArtifactRequest(Base, ProjectScoped):
    __tablename__ = "migration_prompt_artifact_request"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    spec_version_id: Mapped[str] = mapped_column(String(64), index=True)
    request_id: Mapped[str] = mapped_column(String(96), index=True)
    name: Mapped[str] = mapped_column(String(255))
    artifact_type: Mapped[str] = mapped_column(String(48), index=True)
    layer: Mapped[str] = mapped_column(String(16), index=True)
    structured_json: Mapped[str] = mapped_column(Text, default="{}")
    grounding_status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    source_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    dependencies_json: Mapped[str] = mapped_column(Text, default="[]")
    identifier_mappings_json: Mapped[str] = mapped_column(Text, default="[]")
    assumptions_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("spec_version_id", "request_id", name="uq_prompt_request_version"),)


class PromptClarification(Base, ProjectScoped):
    __tablename__ = "migration_prompt_clarification"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    spec_version_id: Mapped[str] = mapped_column(String(64), index=True)
    question_key: Mapped[str] = mapped_column(String(128), index=True)
    question: Mapped[str] = mapped_column(Text)
    affected_request_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    choices_json: Mapped[str] = mapped_column(Text, default="[]")
    recommended_answer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    inference_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", index=True)
    asked_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    answered_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    __table_args__ = (UniqueConstraint("spec_version_id", "question_key", name="uq_prompt_question_version"),)


class MigrationDestructiveApproval(Base, ProjectScoped):
    __tablename__ = "migration_destructive_approval"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(64), index=True)
    artifact_version: Mapped[int] = mapped_column(Integer)
    sql_content_hash: Mapped[str] = mapped_column(String(64), index=True)
    environment: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    confirmed_token: Mapped[str] = mapped_column(String(64))
    destructive_operations_json: Mapped[str] = mapped_column(Text, default="[]")
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PromptPlanApproval(Base, ProjectScoped):
    __tablename__ = "migration_prompt_plan_approval"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    spec_version_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    reviewer: Mapped[str] = mapped_column(String(255))
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RequirementArtifactTrace(Base, ProjectScoped):
    __tablename__ = "migration_requirement_artifact_trace"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    specification_id: Mapped[str] = mapped_column(String(64), index=True)
    spec_version_id: Mapped[str] = mapped_column(String(64), index=True)
    request_id: Mapped[str] = mapped_column(String(96), index=True)
    node_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    artifact_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    artifact_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("spec_version_id", "request_id", name="uq_requirement_trace_version"),)


class AgentSession(Base):
    """One interactive Co-Pilot conversation. It starts before a project exists, so project_id is nullable."""
    __tablename__ = "agent_session"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="WAITING_USER_INPUT", index=True)
    # Compare-and-set counter: the request thread and the worker thread both write state_json.
    version: Mapped[int] = mapped_column(Integer, default=0)
    state_json: Mapped[str] = mapped_column(Text, default="{}")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class MigrationSchedule(Base, ProjectScoped):
    __tablename__ = "migration_schedule"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    frequency: Mapped[str] = mapped_column(String(32), default="DAILY")
    scheduled_time: Mapped[str] = mapped_column(String(16), default="02:00")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True, default="UTC")
    timezone_offset: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    notification_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_run_summary_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", name="uq_schedule_project"),)


class MigrationWatermark(Base, ProjectScoped):
    __tablename__ = "migration_watermark"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(255), index=True)
    watermark_column: Mapped[str] = mapped_column(String(128))
    watermark_type: Mapped[str] = mapped_column(String(32), default="DATETIME")
    last_watermark_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_synced_rows: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("project_id", "table_name", name="uq_watermark_project_table"),)
