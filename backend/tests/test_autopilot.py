"""End-to-End Autopilot Orchestrator (Stages 3 -> 8) + runtime self-healing + cloud auto-discovery."""
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.models.entities import MigrationRun, MigrationSource
from app.services import (
    autopilot,
    bronze_ingestion,
    deployment,
    environment_provisioning,
    master_orchestration,
    medallion,
)
from app.services.engine import add_source
from app.services.source_adapters import adapter_for_source
from app.services import source_preflight

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "migrationdemo_tables_only.json").read_text())
START = "/api/projects/{pid}/autopilot/start"


# ------------------------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------------------------

def _project_with_source(client, auth_headers, db, name="Autopilot Project"):
    pid = client.post("/api/projects", headers=auth_headers, json={"name": name}).json()["id"]
    source = add_source(db, pid, "SQLServer1", "localhost", "MigrationDemo")
    return pid, source.id


def _mock_databricks(monkeypatch, db, pid, executed=None):
    """Project Databricks workspace with a registered token; SQL calls are recorded, not sent."""
    executed = executed if executed is not None else []
    monkeypatch.setattr(environment_provisioning, "feature_enabled", lambda: True)
    environment_provisioning.save_configuration(
        db, pid, workspace_host="https://dbc-test.cloud.databricks.com", http_path="/sql/1.0/warehouses/abc",
        token_env_key="DATABRICKS_TOKEN", catalog_prefix="autopilot", actor="admin",
    )
    environment_provisioning.register_token(db, pid, "dapi-test-token", "admin")

    def fake_execute(row, statement, *, safe_retry=True):
        executed.append(statement)
        return []

    monkeypatch.setattr(environment_provisioning, "_execute", fake_execute)
    return executed


def _mock_discovery(monkeypatch):
    monkeypatch.setattr(autopilot, "_discover_snapshot", lambda ctx, src: json.loads(json.dumps(FIXTURE)))


def _mock_runtime(monkeypatch, *, deploy=None, recon_status="PASSED", calls=None):
    calls = calls if calls is not None else []
    monkeypatch.setattr(autopilot, "_sleep", lambda seconds: calls.append(("sleep", seconds)))
    monkeypatch.setattr(bronze_ingestion, "verified_checkpoint", lambda *a, **kw: None)

    def bronze_run(db, project_id, **kwargs):
        calls.append(("bronze", kwargs.get("source_id"), kwargs.get("load_mode")))
        return {"status": "PASSED", "passed": 6, "run_id": "BRZ_1",
                "results": [{"status": "PASSED", "rows_loaded": 10, "source": f"dbo.T{i}"} for i in range(6)]}

    def default_deploy(db, project_id, **kwargs):
        calls.append(("deploy", kwargs.get("parent_run_id"), kwargs.get("allow_destructive")))
        return {"status": "PASSED", "count": 18, "run_id": "DPL_RUN_1"}

    monkeypatch.setattr(bronze_ingestion, "run", bronze_run)
    monkeypatch.setattr(medallion, "deploy_medallion_dev", deploy or default_deploy)

    def recon(db, project_id, environment="DEV", actor="system"):
        calls.append(("recon", environment))
        details = [
            {"object": "dbo.Customers", "target_fqn": "autopilot_dev.bronze.customers", "layer": "BRONZE",
             "source_count": 10, "target_count": 10 if recon_status == "PASSED" else 7, "status": recon_status},
            {"object": "dbo.Orders", "target_fqn": "autopilot_dev.bronze.orders", "layer": "BRONZE",
             "source_count": 25, "target_count": 25, "status": "PASSED"},
        ]
        return {"status": recon_status, "run_id": "DPL_RUN_1", "reconciliation_id": "REC_1",
                "passed": sum(d["status"] == "PASSED" for d in details),
                "failed": sum(d["status"] != "PASSED" for d in details), "details": details}

    monkeypatch.setattr(deployment, "run_reconciliation", recon)
    monkeypatch.setattr(deployment, "evaluate_dev_gate", lambda db, pid: {"status": recon_status})
    return calls


# ------------------------------------------------------------------------------------------------
# Part 1: full 6-stage DEV Autopilot
# ------------------------------------------------------------------------------------------------

def test_full_autopilot_dev_run_completes_all_six_stages(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db)
    executed = _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    calls = _mock_runtime(monkeypatch)

    response = client.post(START.format(pid=pid), headers=auth_headers,
                           json={"source_id": source_id, "environment": "DEV", "auto_approve_dev": True})
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    assert response.json()["status"] == "PENDING"

    # Background task has executed (TestClient runs it before returning); poll the live endpoint.
    run = client.get(f"/api/projects/{pid}/autopilot/{run_id}", headers=auth_headers).json()
    assert run["status"] == "COMPLETED", json.dumps(run, indent=1)[:4000]
    assert [s["key"] for s in run["stages"]] == list(autopilot.STAGE_KEYS)
    assert [s["key"] for s in run["stages"]] == [
        "DISCOVER", "PLAN_MEDALLION", "APPROVE_DEV", "PROVISION_DEV", "DEPLOY_DEV", "VALIDATE_PARITY"]
    assert all(s["status"] == "COMPLETED" for s in run["stages"])
    assert run["progress"] == {"completed": 6, "total": 6}

    discover = run["stages"][0]["summary"]
    assert discover["tables"] == len(FIXTURE["objects"]) and discover["catalog"] == "autopilot_dev"
    assert run["stages"][1]["summary"]["artifacts_generated"] > 0
    assert run["stages"][1]["summary"]["nodes"] > 0
    assert run["stages"][1]["summary"]["semantics_inferred"] == len(FIXTURE["objects"])
    assert run["stages"][3]["summary"]["catalog"] == "autopilot_dev"
    assert any("CREATE CATALOG IF NOT EXISTS `autopilot_dev`" in s for s in executed)
    assert any("`autopilot_dev`.`gold`" in s for s in executed)

    # DEV-only auto approval of generated artifacts; every DEV artifact is APPROVED.
    assert any(e["type"] == "AUTO_APPROVED" and e["stage"] == "APPROVE_DEV" for e in run["events"])
    artifacts = medallion.list_medallion_artifacts(db, pid, environment="DEV")
    assert artifacts and all(a["review_status"] == "APPROVED" for a in artifacts)

    assert ("bronze", source_id, "FULL_LOAD") in calls
    assert ("deploy", run_id, False) in calls  # never destructive, linked to the autopilot run
    assert run["parity"]["status"] == "PASSED" and run["parity"]["checked"] == 2
    assert run["parity"]["tables"][1]["source_count"] == run["parity"]["tables"][1]["target_count"] == 25

    header = db.get(MigrationRun, run_id)
    db.refresh(header)
    assert header.stage == "AUTOPILOT" and header.environment == "DEV" and header.status == "COMPLETED"
    latest = client.get(f"/api/projects/{pid}/autopilot/latest", headers=auth_headers).json()["run"]
    assert latest["run_id"] == run_id


def test_run_autopilot_pipeline_is_exposed_on_master_orchestration(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Service")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    _mock_runtime(monkeypatch)
    result = master_orchestration.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert result["status"] == "COMPLETED"
    assert result["environment"] == "DEV"


def test_autopilot_without_auto_approve_stops_for_human_review(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Manual Review")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    _mock_runtime(monkeypatch)
    result = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": False})
    assert result["status"] == "NEEDS_HUMAN"
    assert result["needs_human"]["code"] in {"SEMANTIC_APPROVAL_REQUIRED", "DEV_APPROVAL_REQUIRED"}
    assert result["resumable"] is True


# ------------------------------------------------------------------------------------------------
# Part 2: bounded runtime self-healing loop
# ------------------------------------------------------------------------------------------------

def test_self_healing_fixes_parse_error_on_retry_1_and_succeeds_on_retry_2():
    original = "CREATE OR REPLACE VIEW dev.silver.v AS SELEC id FROM dev.bronze.t"
    patch_1 = "CREATE OR REPLACE VIEW dev.silver.v AS SELECT CAST(id AS DATE) AS id FROM dev.bronze.t"
    patch_2 = "CREATE OR REPLACE VIEW dev.silver.v AS SELECT CAST(id AS INT) AS id FROM dev.bronze.t"
    executed, events, remediation_calls = [], [], []

    def execute(sql, safe_retry=False):
        executed.append(sql)
        if "SELEC id" in sql:
            raise RuntimeError("[PARSE_SYNTAX_ERROR] Syntax error at or near 'SELEC'.")
        if "AS DATE" in sql:
            raise RuntimeError("[DATATYPE_MISMATCH.CAST_WITHOUT_SUGGESTION] Cannot resolve CAST(id AS DATE).")
        return []

    def remediate(sql, error, schema):
        remediation_calls.append((sql, error, schema))
        return patch_1 if len(remediation_calls) == 1 else patch_2

    outcome = deployment.execute_with_self_healing(
        original, execute=execute, remediate=remediate, schema_snapshot={"tables": {"dbo.t": ["id int"]}},
        max_heal_attempts=2, sleep=lambda s: None, on_event=events.append, target="dev.silver.v",
    )
    assert outcome["healed"] is True and outcome["heal_attempts"] == 2 and outcome["transient_retries"] == 0
    assert outcome["sql"].rstrip(";") == patch_2
    assert len(executed) == 3
    assert "PARSE_SYNTAX_ERROR" in remediation_calls[0][1] and "DATATYPE_MISMATCH" in remediation_calls[1][1]
    assert remediation_calls[0][2] == {"tables": {"dbo.t": ["id int"]}}
    assert [e["type"] for e in events] == ["HEALING", "HEALING", "SELF_HEALED"]
    assert events[-1]["attempt"] == 2 and events[-1]["target"] == "dev.silver.v"


def test_self_healing_budget_is_bounded():
    calls = []

    def execute(sql, safe_retry=False):
        raise RuntimeError("[UNRESOLVED_COLUMN.WITH_SUGGESTION] A column `x` cannot be resolved.")

    with pytest.raises(RuntimeError, match="UNRESOLVED_COLUMN"):
        deployment.execute_with_self_healing(
            "SELECT x FROM t", execute=execute, max_heal_attempts=2, sleep=lambda s: None,
            remediate=lambda sql, err, schema: calls.append(sql) or "SELECT y FROM t",
        )
    assert len(calls) == 2


def test_self_healing_rejects_candidate_that_fails_sqlglot_validation():
    events = []

    def execute(sql, safe_retry=False):
        raise RuntimeError("[PARSE_SYNTAX_ERROR] Syntax error at or near 'FROM'.")

    with pytest.raises(RuntimeError, match="PARSE_SYNTAX_ERROR"):
        deployment.execute_with_self_healing(
            "SELECT FROM t", execute=execute, max_heal_attempts=1, sleep=lambda s: None,
            remediate=lambda sql, err, schema: "SELECT ((( FROM", on_event=events.append,
        )
    assert [e["type"] for e in events] == ["HEALING", "HEAL_REJECTED"]
    assert deployment.validate_patched_sql("SELECT CAST(a AS INT) AS a FROM cat.sch.t") is None


def test_transient_errors_back_off_without_burning_ai_attempts():
    attempts, sleeps, remediation_calls = [], [], []

    def execute(sql, safe_retry=False):
        attempts.append(sql)
        if len(attempts) == 1:
            raise RuntimeError("HTTP 503 Service Unavailable: warehouse is starting")
        if len(attempts) == 2:
            raise ConnectionError("EOF occurred in violation of protocol (_ssl.c:2427)")
        return []

    outcome = deployment.execute_with_self_healing(
        "SELECT 1", execute=execute, remediate=lambda *a: remediation_calls.append(a) or "SELECT 2",
        sleep=sleeps.append, backoff_base=1.0,
    )
    assert outcome == {"sql": "SELECT 1", "heal_attempts": 0, "transient_retries": 2, "healed": False}
    assert sleeps == [1.0, 2.0] and remediation_calls == []


def test_quota_error_halts_immediately_without_remediation():
    calls = []

    def execute(sql, safe_retry=False):
        raise RuntimeError("[UC_RESOURCE_QUOTA_EXCEEDED] Cannot create Table in Metastore: quota of 500 exceeded.")

    with pytest.raises(deployment.HumanBoundaryError) as exc:
        deployment.execute_with_self_healing(
            "CREATE TABLE a.b.c (id INT)", execute=execute, sleep=lambda s: None,
            remediate=lambda *a: calls.append(a) or "SELECT 1",
        )
    assert exc.value.code == "UC_RESOURCE_QUOTA_EXCEEDED" and calls == []


def test_safe_execute_runs_ai_loop_only_inside_autopilot_context():
    def execute(sql, safe_retry=False):
        if "CAST(d AS INT)" in sql:
            raise RuntimeError("[DATATYPE_MISMATCH] Cannot resolve CAST(d AS INT): DATE cannot be cast to INT.")
        return []

    bad = "CREATE OR REPLACE VIEW c.silver.v AS SELECT CAST(d AS INT) AS one FROM c.bronze.t"
    with pytest.raises(RuntimeError, match="DATATYPE_MISMATCH"):
        deployment._safe_execute_with_auto_healing(None, bad, executor=execute)  # manual flows unchanged

    events = []
    with deployment.autopilot_healing_context(
        remediate=lambda sql, err, schema: "CREATE OR REPLACE VIEW c.silver.v AS SELECT CAST(d AS DATE) AS one FROM c.bronze.t",
        on_event=events.append, sleep=lambda s: None,
    ):
        repairs = deployment._safe_execute_with_auto_healing(None, bad, executor=execute)
    assert repairs[-1]["type"] == "AI_SELF_HEALING"
    assert "CAST(d AS DATE)" in repairs[-1]["patched_sql"]
    assert events[-1]["type"] == "SELF_HEALED" and events[-1]["target"] == "c.silver.v"


def test_autopilot_records_self_healed_event_in_run_trace(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Healing Trace")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)

    def failing_execute(sql, safe_retry=False):
        if "CAST(order_date AS INT)" in sql:
            raise RuntimeError("[DATATYPE_MISMATCH] cannot cast DATE to INT")
        return []

    def deploy(db, project_id, **kwargs):
        deployment._safe_execute_with_auto_healing(
            db, "CREATE OR REPLACE VIEW autopilot_dev.gold.v_sales AS SELECT CAST(order_date AS INT) AS d FROM x",
            project_id=project_id, run_id="DPL_X", executor=failing_execute)
        return {"status": "PASSED", "count": 1, "run_id": "DPL_X"}

    _mock_runtime(monkeypatch, deploy=deploy)
    monkeypatch.setattr(autopilot, "_remediator", lambda options: (
        lambda sql, err, schema: sql.replace("CAST(order_date AS INT)", "CAST(order_date AS DATE)")))
    run = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert run["status"] == "COMPLETED"
    healed = [e for e in run["self_healing_events"] if e["type"] == "SELF_HEALED" and e["stage"] == "DEPLOY_DEV"]
    assert healed and healed[0]["target"] == "autopilot_dev.gold.v_sales"
    deploy_stage = next(s for s in run["stages"] if s["key"] == "DEPLOY_DEV")
    assert deploy_stage["heal_events"] >= 2  # HEALING + SELF_HEALED


@pytest.mark.parametrize("message,kind,code", [
    ("[UC_RESOURCE_QUOTA_EXCEEDED] metastore limit", deployment.ERROR_HUMAN_BOUNDARY, "UC_RESOURCE_QUOTA_EXCEEDED"),
    ("Error during request to server: 401 Unauthorized: Invalid access token", deployment.ERROR_HUMAN_BOUNDARY, "AUTH_EXPIRED"),
    ("[PERMISSION_DENIED] User does not have USE CATALOG on Catalog 'x'", deployment.ERROR_HUMAN_BOUNDARY, "PERMISSION_DENIED"),
    ("Login timeout expired; SQL Server does not exist or access denied", deployment.ERROR_HUMAN_BOUNDARY, "SOURCE_UNAVAILABLE"),
    ("[PARSE_SYNTAX_ERROR] Syntax error at or near ')'", deployment.ERROR_FIXABLE, "PARSE_SYNTAX_ERROR"),
    ("[TABLE_OR_VIEW_NOT_FOUND] The table or view `c`.`s`.`t` cannot be found", deployment.ERROR_FIXABLE, "TABLE_OR_VIEW_NOT_FOUND"),
    ("Read timed out. (read timeout=30)", deployment.ERROR_TRANSIENT, "TRANSIENT_NETWORK_OR_WAREHOUSE"),
    ("TEMPORARILY_UNAVAILABLE: Warehouse starting", deployment.ERROR_TRANSIENT, "TRANSIENT_NETWORK_OR_WAREHOUSE"),
])
def test_runtime_error_classification(message, kind, code):
    info = deployment.classify_runtime_error(RuntimeError(message))
    assert info["kind"] == kind and info["code"] == code and info["fix_hint"]


# ------------------------------------------------------------------------------------------------
# NEEDS_HUMAN boundaries + Resume
# ------------------------------------------------------------------------------------------------

def test_quota_exceeded_halts_needs_human_then_resume_completes(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Quota")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    state = {"fail": True}

    def deploy(db, project_id, **kwargs):
        if state["fail"]:
            return {"status": "FAILED", "failed_target": "autopilot_dev.bronze.orders",
                    "error": "[UC_RESOURCE_QUOTA_EXCEEDED] Cannot create Table in Metastore: quota limit 500 reached."}
        return {"status": "PASSED", "count": 18, "run_id": "DPL_OK"}

    calls = _mock_runtime(monkeypatch, deploy=deploy)
    run_id = client.post(START.format(pid=pid), headers=auth_headers,
                         json={"source_id": source_id, "auto_approve_dev": True}).json()["run_id"]
    run = client.get(f"/api/projects/{pid}/autopilot/{run_id}", headers=auth_headers).json()
    assert run["status"] == "NEEDS_HUMAN"
    assert run["needs_human"]["code"] == "UC_RESOURCE_QUOTA_EXCEEDED"
    assert run["needs_human"]["stage"] == "DEPLOY_DEV"
    assert "500" in run["needs_human"]["fix_hint"] and run["resumable"] is True
    stages = {s["key"]: s for s in run["stages"]}
    assert stages["DEPLOY_DEV"]["status"] == "NEEDS_HUMAN"
    assert stages["VALIDATE_PARITY"]["status"] == "PENDING"
    assert all(stages[k]["status"] == "COMPLETED" for k in ("DISCOVER", "PLAN_MEDALLION", "APPROVE_DEV", "PROVISION_DEV"))
    assert not [c for c in calls if c[0] == "sleep"]  # human boundaries never retry

    state["fail"] = False  # human dropped unused tables
    resumed = client.post(f"/api/projects/{pid}/autopilot/{run_id}/resume", headers=auth_headers)
    assert resumed.status_code == 200, resumed.text
    run = client.get(f"/api/projects/{pid}/autopilot/{run_id}", headers=auth_headers).json()
    assert run["status"] == "COMPLETED" and run["resume_count"] == 1
    stages = {s["key"]: s for s in run["stages"]}
    assert stages["DISCOVER"]["attempts"] == 1  # completed checkpoints are reused
    assert stages["DEPLOY_DEV"]["attempts"] == 2
    assert any(e["type"] == "RESUMED" for e in run["events"])


def test_auth_failure_401_halts_needs_human(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Auth")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    calls = _mock_runtime(monkeypatch)

    def unauthorized(row, statement, *, safe_retry=True):
        raise RuntimeError("Error during request to server: 401 Unauthorized: Invalid access token.")

    monkeypatch.setattr(environment_provisioning, "_execute", unauthorized)
    run = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert run["status"] == "NEEDS_HUMAN"
    assert run["needs_human"] == {
        "stage": "PROVISION_DEV", "code": "AUTH_EXPIRED",
        "fix_hint": run["needs_human"]["fix_hint"], "message": run["needs_human"]["message"],
    }
    assert "token" in run["needs_human"]["fix_hint"].lower()
    assert not [c for c in calls if c[0] in {"bronze", "deploy", "sleep"}]


def test_missing_databricks_token_is_a_human_boundary(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot No Token")
    _mock_discovery(monkeypatch)
    _mock_runtime(monkeypatch)
    run = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert run["status"] == "NEEDS_HUMAN"
    assert run["needs_human"]["code"] == "MISSING_SECRET" and run["needs_human"]["stage"] == "PROVISION_DEV"


def test_row_count_mismatch_fails_validate_parity(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Parity")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    _mock_runtime(monkeypatch, recon_status="FAILED")
    run = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert run["status"] == "FAILED" and run["resumable"] is True
    parity_stage = next(s for s in run["stages"] if s["key"] == "VALIDATE_PARITY")
    assert parity_stage["status"] == "FAILED" and "source=10 target=7" in parity_stage["error"]
    assert run["parity"]["failed"] == 1


def test_transient_stage_failure_is_retried_with_backoff(client, auth_headers, db, monkeypatch):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Transient")
    _mock_databricks(monkeypatch, db, pid)
    _mock_discovery(monkeypatch)
    attempts = []

    def deploy(db, project_id, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("Read timed out connecting to Databricks SQL warehouse")
        return {"status": "PASSED", "count": 3, "run_id": "DPL_T"}

    calls = _mock_runtime(monkeypatch, deploy=deploy)
    run = autopilot.run_autopilot_pipeline(db, pid, source_id, "admin", {"auto_approve_dev": True})
    assert run["status"] == "COMPLETED" and len(attempts) == 2
    assert ("sleep", autopilot.BACKOFF_BASE_SECONDS) in calls
    assert any(e["type"] == "TRANSIENT_RETRY" and e["stage"] == "DEPLOY_DEV" for e in run["events"])


# ------------------------------------------------------------------------------------------------
# PROD boundary + concurrency
# ------------------------------------------------------------------------------------------------

def test_prod_auto_approve_is_rejected(client, auth_headers, db):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot PROD")
    response = client.post(START.format(pid=pid), headers=auth_headers,
                           json={"source_id": source_id, "environment": "PROD", "auto_approve_dev": True})
    assert response.status_code == 403
    assert "PROD" in response.json()["detail"]
    with pytest.raises(PermissionError, match="never auto-approves"):
        autopilot.start_autopilot_run(db, pid, source_id, "admin", {"environment": "PROD", "auto_approve_dev": True})
    assert db.query(MigrationRun).filter_by(project_id=pid, stage="AUTOPILOT").count() == 0
    assert client.post(START.format(pid=pid), headers=auth_headers,
                       json={"source_id": source_id, "environment": "UAT"}).status_code == 403


def test_second_concurrent_run_is_refused(client, auth_headers, db):
    pid, source_id = _project_with_source(client, auth_headers, db, "Autopilot Concurrency")
    first = autopilot.start_autopilot_run(db, pid, source_id, "admin", {})
    with pytest.raises(RuntimeError, match="already"):
        autopilot.start_autopilot_run(db, pid, source_id, "admin", {})
    with pytest.raises(ValueError):
        autopilot.resume_autopilot_run(db, pid, first["run_id"], "admin")


def test_unknown_source_and_run_return_404(client, auth_headers, db):
    pid, _ = _project_with_source(client, auth_headers, db, "Autopilot 404")
    assert client.post(START.format(pid=pid), headers=auth_headers, json={"source_id": "nope"}).status_code == 404
    assert client.get(f"/api/projects/{pid}/autopilot/APR_missing", headers=auth_headers).status_code == 404


# ------------------------------------------------------------------------------------------------
# Part 3: cloud initial auto-discovery
# ------------------------------------------------------------------------------------------------

class _FakeCursor:
    def __init__(self, results):
        self.results = results
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        key = next(k for k in self.results if sql.upper().startswith(k))
        cols, rows = self.results[key]
        self.description = [(c,) for c in cols]
        self._rows = rows

    def fetchall(self):
        return self._rows


def test_snowflake_preflight_returns_schema_and_warehouse_chips(monkeypatch):
    src = source_preflight.transient_source("P", {"engine": "SNOWFLAKE", "server_name": "xy123", "database_name": "SALES",
                                                  "username": "u", "password": "p"})
    adapter = adapter_for_source(src)
    cursor = _FakeCursor({
        "SHOW SCHEMAS IN DATABASE": (["created_on", "name"], [(None, "PUBLIC"), (None, "INFORMATION_SCHEMA"), (None, "RAW")]),
        "SHOW WAREHOUSES": (["name", "state", "size"], [("COMPUTE_WH", "SUSPENDED", "X-Small")]),
    })

    @contextmanager
    def fake_cursor():
        yield cursor

    monkeypatch.setattr(adapter, "_cursor", fake_cursor)
    extra = adapter._preflight_extra_detected("full")
    assert [s["name"] for s in extra["available_schemas"]] == ["PUBLIC", "RAW"]
    assert all(s["field"] == "schema_name" for s in extra["available_schemas"])
    assert extra["available_warehouses"] == [{"name": "COMPUTE_WH", "field": "warehouse", "state": "SUSPENDED", "size": "X-Small"}]


def test_s3_preflight_lists_prefixes_for_selected_bucket(monkeypatch):
    src = source_preflight.transient_source("P", {"engine": "AWS_S3", "server_name": "us-east-1",
                                                  "database_name": "demo-bucket", "username": "AKIA", "password": "s"})
    adapter = adapter_for_source(src)
    seen = {}

    class FakeS3:
        def list_objects_v2(self, **kwargs):
            seen.update(kwargs)
            return {"CommonPrefixes": [{"Prefix": "sales/"}, {"Prefix": "hr/"}]}

        def list_buckets(self):
            return {"Buckets": [{"Name": "demo-bucket"}, {"Name": "archive"}]}

    adapter._cached_s3_client = FakeS3()
    assert [t["name"] for t in adapter._preflight_targets()] == ["demo-bucket", "archive"]
    extra = adapter._preflight_extra_detected("full")
    assert [p["name"] for p in extra["available_prefixes"]] == ["sales/", "hr/"]
    assert seen == {"Bucket": "demo-bucket", "Prefix": "", "Delimiter": "/", "MaxKeys": 1000}


def test_s3_local_profile_only_used_after_allow_consent():
    base = {"engine": "AWS_S3", "server_name": "us-east-1", "database_name": "b"}
    denied = adapter_for_source(source_preflight.transient_source("P", base))
    allowed = adapter_for_source(source_preflight.transient_source("P", {**base, "local_profile_allowed": True}))
    assert denied.preflight_passwordless() is False
    assert allowed.preflight_passwordless() is True


def test_rest_https_base_url_auto_fills_port_443():
    https = adapter_for_source(source_preflight.transient_source(
        "P", {"engine": "REST_API", "server_name": "https://dummyjson.com", "database_name": "api", "port": 9000}))
    assert https._preflight_extra_detected("env") == {"auto_filled": {"port": 443}}
    explicit = adapter_for_source(source_preflight.transient_source(
        "P", {"engine": "REST_API", "server_name": "https://api.local:8443", "database_name": "api", "port": 9000}))
    assert explicit._preflight_extra_detected("env") == {}
    plain = adapter_for_source(source_preflight.transient_source(
        "P", {"engine": "REST_API", "server_name": "http://127.0.0.1:9000", "database_name": "api", "port": 9000}))
    assert plain._preflight_extra_detected("env") == {}
