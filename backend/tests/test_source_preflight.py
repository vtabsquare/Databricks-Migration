"""Prerequisites & Readiness Agent: adapter checks, routing, DRAFT lifecycle, agent dispatch and sanitization."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import http.server
import importlib.util
import json
from pathlib import Path
import socket
import threading

import pytest
from sqlalchemy import select

from app.models.connector import ConnectorTask, SourceConnector
from app.models.entities import MigrationProject, MigrationSource
from app.services import source_preflight as svc
from app.services.source_adapters import BaseDatabaseAdapter, encrypt_password

spec = importlib.util.spec_from_file_location("local_connector_pf", Path(__file__).parents[2] / "scripts/local_connector.py")
agent_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent_module)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def listening_port():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    yield server.getsockname()[1]
    server.close()


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Cursor:
    def __init__(self, rows):
        self.rows, self.description = rows, [("id",), ("name",)]

    def fetchmany(self, n):
        return self.rows[:n]


class FakeAdapter(BaseDatabaseAdapter):
    engine = "POSTGRESQL"
    auth_error: Exception | None = None
    tables: list = [("public", "orders")]
    rows: list = [(1, "a"), (2, "b")]

    def test_connection(self):
        if self.auth_error:
            raise self.auth_error
        return {"ok": True, "user": "reader", "product_version": "PostgreSQL 16"}

    def discover_catalog(self):
        return {"objects": []}

    def _preflight_objects(self):
        return list(self.tables)

    def _preflight_targets(self):
        return [{"name": "LogisticsMiniDemo", "table_count": 8}, {"name": "retail", "table_count": 7}]

    @contextmanager
    def open_table_cursor(self, table, columns, *, batch_size, offset=0, max_rows=None):
        yield _Cursor(self.rows)

    def open_delta_cursor(self, *a, **k):
        raise NotImplementedError

    def qualified(self, schema, name):
        return f"{schema}.{name}"

    def quote_identifier(self, value):
        return value


def fake(port, **attrs):
    src = MigrationSource(id="S", project_id="P", profile_name="p", server_name="127.0.0.1", database_name="db",
                          engine="POSTGRESQL", port=port, schema_name="public", username="reader",
                          credential_ciphertext=encrypt_password("pw-secret-1"), options_json="{}")
    adapter = FakeAdapter(src)
    for k, v in attrs.items():
        setattr(adapter, k, v)
    return adapter


def by_id(result):
    return {c["id"]: c for c in result["checks"]}


# ---------------------------------------------------------------------------
# run_preflight_checks()
# ---------------------------------------------------------------------------
def test_full_preflight_all_pass_with_targets(listening_port):
    result = fake(listening_port).run_preflight_checks("full")
    checks = by_id(result)
    assert [c["id"] for c in result["checks"]] == ["network", "data", "permissions", "sample"]
    assert all(c["status"] == "PASS" for c in result["checks"])
    assert result["overall_status"] == "PASS"
    assert "Found 1 table" in checks["data"]["detail"]
    assert "Sampled 2 row" in checks["sample"]["detail"]
    assert result["detected_defaults"]["target_count"] == 2
    assert result["detected_defaults"]["available_targets"][0]["field"] == "database_name"


def test_network_fail_has_fix_hint_and_blocks_phase_b():
    port = closed_port()
    result = fake(port).run_preflight_checks("full")
    checks = by_id(result)
    assert result["overall_status"] == "FAIL"
    assert checks["network"]["status"] == "FAIL"
    assert str(port) in checks["network"]["fix_hint"]
    assert {checks[c]["status"] for c in ("data", "permissions", "sample")} == {"PENDING"}


def test_auth_failure_and_empty_data_report_actionable_hints(listening_port):
    result = fake(listening_port, auth_error=RuntimeError('password authentication failed for user "reader"'),
                  rows=[]).run_preflight_checks("full")
    checks = by_id(result)
    assert checks["permissions"]["status"] == "FAIL"
    assert "credentials were rejected" in checks["permissions"]["fix_hint"].lower()
    assert checks["sample"]["status"] == "FAIL" and "empty" in checks["sample"]["detail"]
    assert result["overall_status"] == "FAIL"


def test_no_tables_fails_data_check(listening_port):
    checks = by_id(fake(listening_port, tables=[]).run_preflight_checks("full"))
    assert checks["data"]["status"] == "FAIL"
    assert checks["data"]["fix_hint"]
    assert checks["sample"]["status"] == "PENDING"


def test_env_phase_passwordless_discovery_and_selective_recheck(listening_port):
    env = fake(listening_port).run_preflight_checks("env")
    checks = by_id(env)
    assert checks["network"]["status"] == "PASS"
    assert checks["permissions"]["status"] == "PASS"  # credential present -> passwordless-first probe ran
    assert checks["data"]["status"] == "PENDING"
    assert env["overall_status"] == "PARTIAL"
    assert env["detected_defaults"]["target_count"] == 2
    partial = fake(listening_port).run_preflight_checks("full", check_ids=["sample"])
    assert [c["id"] for c in partial["checks"]] == ["network", "sample"]


# ---------------------------------------------------------------------------
# sanitization, routing, local config
# ---------------------------------------------------------------------------
def test_sanitize_drops_secret_keys_and_redacts_values():
    payload = {"password": "x", "checks": [{"detail": "login PWD=hunter22; failed for hunter22", "token": "t"}],
               "local_config": {"credential_available": True}}
    clean = svc.sanitize(payload, ["hunter22"])
    text = json.dumps(clean)
    assert "hunter22" not in text and '"password"' not in text and '"token"' not in text
    assert clean["local_config"]["credential_available"] is True


@pytest.mark.parametrize("host,private", [("localhost", True), ("127.0.0.1", True), ("10.0.0.4", True), ("PC\\SQLEXPRESS", True),
                                          ("db.example.com", False), ("8.8.8.8", False)])
def test_private_host_detection(host, private):
    assert svc.is_private_host(host) is private


def test_local_config_detection_returns_no_secrets(tmp_path, monkeypatch):
    adc = tmp_path / "gcloud" / "application_default_credentials.json"
    adc.parent.mkdir()
    adc.write_text(json.dumps({"type": "authorized_user", "client_secret": "s3cr3t-value", "refresh_token": "r-token",
                               "quota_project_id": "my-proj"}))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    found = svc.detect_local_config("BIGQUERY")
    assert found["fields"] == {"database_name": "my-proj"}
    assert "s3cr3t-value" not in json.dumps(found) and "r-token" not in json.dumps(found)


# ---------------------------------------------------------------------------
# API: DRAFT lifecycle, agent dispatch, timeout, demo
# ---------------------------------------------------------------------------
def project(db, pid="PROJ"):
    db.add(MigrationProject(id=pid, name=pid, created_by="admin"))
    db.commit()
    return pid


def hosted_sqlserver(**extra):
    return {"phase": "full", "client_hosted": True, "draft_config": {
        "engine": "SQLSERVER", "profile_name": "Local", "server_name": "localhost", "port": 1433,
        "database_name": "Demo", "username": "sa", "password": "Sup3r-Secret!", **extra}}


def test_hosted_local_source_without_agent_requires_agent(client, db, auth_headers):
    pid = project(db)
    res = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json=hosted_sqlserver()).json()
    assert res["mode"] == "AGENT_REQUIRED"
    assert res["agent"]["status"] == "UNPAIRED"
    assert by_id(res)["network"]["status"] == "FAIL" and "Local Connector Agent" in by_id(res)["network"]["fix_hint"]
    assert db.scalar(select(MigrationSource)) is None  # no draft created while the agent is offline


def test_universal_agent_preflight_dispatch_draft_promotion(client, db, auth_headers):
    pid = project(db)
    token = client.post(f"/api/projects/{pid}/agent", headers=auth_headers).json()["token"]
    agent_headers = {"Authorization": "Bearer " + token, "X-Connector-Instance": "agent-1"}
    assert client.post("/api/connector/poll", headers=agent_headers).json()["task"] is None
    assert client.get(f"/api/projects/{pid}/agent", headers=auth_headers).json()["status"] == "ONLINE"
    info = client.get("/api/connector/info", headers={"Authorization": "Bearer " + token}).json()
    assert info["mode"] == "UNIVERSAL"

    res = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json=hosted_sqlserver()).json()
    assert res["mode"] == "AGENT_DISPATCHED"
    draft_id, task_id = res["source_id"], res["task_id"]
    assert db.get(MigrationSource, draft_id).status == "DRAFT"
    assert draft_id not in [s["id"] for s in client.get(f"/api/projects/{pid}/sources", headers=auth_headers).json()]
    assert "Sup3r-Secret!" not in json.dumps(res)

    pending = client.get(f"/api/projects/{pid}/sources/{draft_id}/preflight/{task_id}", headers=auth_headers).json()
    assert pending["status"] == "QUEUED"

    task = client.post("/api/connector/poll", headers=agent_headers).json()["task"]
    assert task["operation"] == "preflight" and task["source_id"] == draft_id
    assert task["connection"]["password"] == "Sup3r-Secret!"  # only the authenticated agent receives it
    agent_result = {"engine": "SQLSERVER", "phase": "full", "overall_status": "PASS",
                    "detected_defaults": {"available_targets": [{"name": "Demo", "table_count": 8, "field": "database_name"}]},
                    "checks": [{"id": c, "phase": "B", "title": c, "status": "PASS", "detail": f"ok Sup3r-Secret! {c}", "fix_hint": None}
                               for c in ("network", "data", "permissions", "sample")],
                    "password": "Sup3r-Secret!"}
    assert client.post(f"/api/connector/tasks/{task_id}/result", headers=agent_headers,
                       json={"lease": task["lease"], "ok": True, "result": agent_result}).status_code == 200
    stored = db.get(ConnectorTask, task_id)
    db.refresh(stored)
    assert "Sup3r-Secret!" not in (stored.result or "")  # ConnectorTask.result is sanitized at rest

    done = client.get(f"/api/projects/{pid}/sources/{draft_id}/preflight/{task_id}", headers=auth_headers).json()
    assert done["status"] == "COMPLETED" and done["overall_status"] == "PASS"
    assert "Sup3r-Secret!" not in json.dumps(done)

    payload = {**hosted_sqlserver()["draft_config"], "draft_source_id": draft_id}
    created = client.post(f"/api/projects/{pid}/sources", headers=auth_headers, json=payload).json()
    assert created["id"] == draft_id and created.get("promoted_from_draft")
    db.expire_all()
    assert db.get(MigrationSource, draft_id).status == "ACTIVE"
    assert draft_id in [s["id"] for s in client.get(f"/api/projects/{pid}/sources", headers=auth_headers).json()]


def test_universal_agent_serves_discovery_for_local_sources(client, db, auth_headers):
    from app.services.source_connector import connector_info
    pid = project(db)
    db.add(MigrationSource(id="SRC_LOCAL", project_id=pid, profile_name="L", server_name="localhost", database_name="Demo", engine="MYSQL"))
    db.add(MigrationSource(id="SRC_CLOUD", project_id=pid, profile_name="C", server_name="us-east-1", database_name="b", engine="AWS_S3"))
    db.commit()
    assert connector_info("SRC_LOCAL")["mode"] == "DIRECT"
    token = client.post(f"/api/projects/{pid}/agent", headers=auth_headers).json()["token"]
    client.post("/api/connector/heartbeat", headers={"Authorization": "Bearer " + token, "X-Connector-Instance": "a"})
    assert connector_info("SRC_LOCAL") == {**connector_info("SRC_LOCAL"), "mode": "CONNECTOR", "status": "ONLINE", "universal": True}
    assert connector_info("SRC_CLOUD")["mode"] == "DIRECT"


def test_agent_timeout_and_draft_cleanup(client, db, auth_headers):
    pid = project(db)
    token = client.post(f"/api/projects/{pid}/agent", headers=auth_headers).json()["token"]
    client.post("/api/connector/heartbeat", headers={"Authorization": "Bearer " + token, "X-Connector-Instance": "a"})
    res = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json=hosted_sqlserver()).json()
    task = db.get(ConnectorTask, res["task_id"])
    task.expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    timed_out = client.get(f"/api/projects/{pid}/sources/{res['source_id']}/preflight/{res['task_id']}", headers=auth_headers).json()
    assert timed_out["status"] == "FAILED"
    assert by_id(timed_out)["network"]["fix_hint"] == svc.AGENT_TIMEOUT_HINT

    assert client.delete(f"/api/projects/{pid}/sources/drafts/{res['source_id']}", headers=auth_headers).json() == {"deleted": True}
    db.expire_all()
    assert db.get(MigrationSource, res["source_id"]) is None

    stale = MigrationSource(id="SRC_OLD", project_id=pid, profile_name="old", server_name="h", database_name="d", engine="MYSQL",
                            status="DRAFT", options_json=json.dumps({"__draft_created": (datetime.utcnow() - timedelta(days=2)).isoformat()}))
    db.add(stale)
    db.commit()
    assert svc.cleanup_stale_drafts(db, pid) == 1


def test_direct_rest_api_preflight_end_to_end(client, db, auth_headers):
    pid = project(db)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps([{"id": 1, "name": "Ada"}, {"id": 2, "name": "Linus"}] if self.path.startswith("/customers") else {"detail": "nope"})
            self.send_response(200 if self.path.startswith("/customers") else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        res = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json={
            "phase": "full", "client_hosted": False,
            "draft_config": {"engine": "REST_API", "profile_name": "Api", "server_name": f"http://127.0.0.1:{port}",
                             "port": port, "database_name": "Api", "endpoints": "customers", "auth_mode": "NONE"}}).json()
        assert res["mode"] == "DIRECT"
        assert res["overall_status"] == "PASS", res
        bad = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json={
            "phase": "full", "client_hosted": False, "check_ids": ["data", "sample"],
            "draft_config": {"engine": "REST_API", "profile_name": "Api", "server_name": f"http://127.0.0.1:{port}",
                             "port": port, "database_name": "Api", "endpoints": "customers, missing", "auth_mode": "NONE"}}).json()
        assert by_id(bad)["data"]["status"] == "FAIL" and "missing" in by_id(bad)["data"]["detail"]
    finally:
        server.shutdown()


def test_demo_mode_returns_simulated_pass(client, db, auth_headers, monkeypatch):
    import app.services.demo_mock as demo
    monkeypatch.setattr(demo, "is_demo_user", lambda _: True)
    pid = project(db)
    res = client.post(f"/api/projects/{pid}/sources/preflight", headers=auth_headers, json=hosted_sqlserver()).json()
    assert res["mock"] is True and res["overall_status"] == "PASS"


# ---------------------------------------------------------------------------
# Local Connector Agent: PREFLIGHT_CHECK handler
# ---------------------------------------------------------------------------
def test_agent_preflight_reports_closed_port_and_scrubs_secrets():
    port = closed_port()
    task = {"operation": "preflight", "source_id": "SRC_DRAFT", "payload": {"phase": "full"},
            "connection": {"engine": "HIVE", "server": "127.0.0.1", "port": port, "database": "default",
                           "username": "hive", "password": "Agent-Secret-9", "options": {}}}
    agent = agent_module.UniversalLocalAgent(source_id="project:X", engine="SQLSERVER", server="localhost", port=None, database="")
    result = agent.handle(task)
    checks = {c["id"]: c for c in result["checks"]}
    assert checks["network"]["status"] == "FAIL" and "HiveServer2" in checks["network"]["fix_hint"]
    assert checks["sample"]["status"] == "PENDING"
    assert result["executed_by"] == "local-agent"
    assert "Agent-Secret-9" not in json.dumps(result)


def test_agent_resolves_per_source_connection_in_universal_mode():
    default = agent_module.UniversalLocalAgent(source_id="project:X", engine="SQLSERVER", server="localhost", port=None, database="")
    cache = {}
    task = {"operation": "discover", "source_id": "SRC_A", "connection": {"engine": "MYSQL", "server": "db1", "port": 3306,
                                                                       "database": "shop", "username": "u", "password": "p", "options": {}}}
    sub = agent_module.resolve_task_agent(default, task, cache)
    assert sub is not default and sub.engine == "MYSQL" and sub.database == "shop"
    assert agent_module.resolve_task_agent(default, task, cache) is sub
    assert agent_module.resolve_task_agent(default, {"operation": "test", "source_id": "X"}, cache) is default
