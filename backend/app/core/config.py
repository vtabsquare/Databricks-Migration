from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT_DIR / ".env"
DEFAULT_DB = ROOT_DIR / "migration_factory.db"

class Settings(BaseSettings):
    app_name: str = "SQL Server to Databricks AI Migration Factory"
    environment: str = "DEV"
    database_url: str = f"sqlite:///{DEFAULT_DB.as_posix()}"
    jwt_secret: str = "change-me-in-production-minimum-32-characters"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 1440
    allowed_origins: str = "http://localhost:5173,http://localhost:5174"
    bootstrap_admin_username: str | None = None
    bootstrap_admin_password: str | None = None
    registration_enabled: bool = True
    incremental_sync_enabled: bool = True
    shared_user_emails: str = "vtabsquare@gmail.com,vtabpublicuser@gmail.com"

    sqlserver_host: str | None = None
    sqlserver_database: str | None = None
    sqlserver_driver: str = "ODBC Driver 18 for SQL Server"
    sqlserver_username: str | None = None
    sqlserver_password: str | None = None
    source_db_engine: str = "SQLSERVER"
    postgres_host: str | None = None
    postgres_port: int = 5432
    postgres_database: str | None = None
    postgres_schema: str = "public"
    postgres_username: str | None = None
    postgres_password: str | None = None
    postgres_ssl_mode: str = "prefer"
    mysql_host: str | None = None
    mysql_port: int = 3306
    mysql_database: str | None = None
    mysql_username: str | None = None
    mysql_password: str | None = None
    mysql_charset: str = "utf8mb4"
    oracle_host: str | None = None
    oracle_port: int = 1521
    oracle_service_name: str | None = None
    oracle_schema: str | None = None
    oracle_username: str | None = None
    oracle_password: str | None = None
    snowflake_account: str | None = None
    snowflake_warehouse: str | None = None
    snowflake_role: str | None = None
    snowflake_schema: str = "PUBLIC"
    snowflake_username: str | None = None
    snowflake_password: str | None = None
    bigquery_project_id: str | None = None
    bigquery_dataset: str | None = None
    bigquery_location: str | None = None
    bigquery_credentials_json: str | None = None
    hive_host: str | None = None
    hive_port: int = 10000
    hive_auth: str = "NONE"
    hive_username: str | None = None
    hive_password: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_region: str = "us-east-1"

    databricks_host: str | None = None
    databricks_http_path: str | None = None
    databricks_token: str | None = None
    databricks_environment_provisioning_enabled: bool = False
    dev_catalog: str = "migration_dev"
    test_catalog: str = "migration_test"
    uat_catalog: str = "migration_uat"
    prod_catalog: str = "migration_prod"
    control_catalog: str = "migration_control"
    control_schema: str = "migration_control"
    allow_target_takeover: bool = False

    llm_enabled: bool = False
    llm_provider: str = "OLLAMA"
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_timeout_seconds: int = 120
    llm_max_attempts: int = 3
    llm_num_ctx: int = 8192
    llm_num_predict: int = 4096
    llm_max_prompt_chars: int = 160000
    ollama_keep_alive: str = "5m"
    deployment_policy: str = "FAIL_ON_SCHEMA_DRIFT"
    dev_schema_policy: str = "REPLACE_CHANGED"
    batch_size: int = 10000
    parallelism: int = 4
    max_rows: int | None = None
    load_mode: str = "FULL_LOAD"
    # SQL Server datetime/datetime2 values do not carry a timezone.  Release 4
    # requires the operator to make that assumption explicit and then emits
    # deterministic UTC conversion in generated Silver SQL.
    source_timestamp_timezone: str = "UTC"
    prompt_native_design_enabled: bool = True
    databricks_sql_procedures_supported: bool = False
    prompt_target_validation_required: bool = True
    prompt_native_dynamic_generators_enabled: bool = True
    enable_legacy_rollback_mode: bool = False
    function_parameter_naming_pattern: str = r"^[A-Za-z_][A-Za-z0-9_]*$"
    brevo_api_key: str | None = None
    brevo_sender_email: str = "sanjay.vtab@gmail.com"
    brevo_sender_name: str = "Vtab Migration Studio"
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_service_role_key: str | None = None

    model_config = SettingsConfigDict(env_file=str(ENV_FILE), env_file_encoding="utf-8", case_sensitive=False, extra="ignore")

    @property
    def origins(self) -> list[str]:
        return [x.strip() for x in self.allowed_origins.split(",") if x.strip()]

    def validate_production_security(self) -> None:
        if not 1 <= self.llm_max_attempts <= 5:
            raise RuntimeError("LLM_MAX_ATTEMPTS must be between 1 and 5")
        if not 2048 <= self.llm_num_ctx <= 131072:
            raise RuntimeError("LLM_NUM_CTX must be between 2048 and 131072")
        if not 128 <= self.llm_num_predict <= 32768:
            raise RuntimeError("LLM_NUM_PREDICT must be between 128 and 32768")
        if not 10000 <= self.llm_max_prompt_chars <= 1000000:
            raise RuntimeError("LLM_MAX_PROMPT_CHARS must be between 10000 and 1000000")
        if self.environment.upper() == "PROD":
            weak = {"change-me", "secret", "changeme", "change-me-in-production-minimum-32-characters"}
            if len(self.jwt_secret) < 32 or self.jwt_secret.lower() in weak:
                raise RuntimeError("Production requires a strong JWT_SECRET of at least 32 characters")

_settings_cache: tuple[float, Settings] | None = None


def get_settings() -> Settings:
    global _settings_cache
    mtime = ENV_FILE.stat().st_mtime if ENV_FILE.exists() else 0.0
    if _settings_cache is None or _settings_cache[0] != mtime:
        if ENV_FILE.exists():
            try:
                from dotenv import load_dotenv
                load_dotenv(ENV_FILE, override=True)
            except Exception:
                pass
        s = Settings()
        s.validate_production_security()
        _settings_cache = (mtime, s)
    return _settings_cache[1]


def _cache_clear() -> None:
    global _settings_cache
    _settings_cache = None


get_settings.cache_clear = _cache_clear
