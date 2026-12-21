"""Interactive Migration Co-Pilot: the conversation, its guardrails, and the real Stage 4-9 engines behind it.

Only Databricks, the source database and the LLM provider are replaced. No test contacts a live service.
"""
import io
import json
import re
import zipfile
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.api import agent as agent_api
from app.api import connectors
from app.models.connector import SourceConnector
from app.models.entities import (AgentSession, MigrationMedallionNode, MigrationObject, MigrationProject, MigrationProjectMember,
                                 MigrationSource, User)
from app.services import agent_advisor, agent_brain, agent_copilot, ai_remediation, autopilot, deployment
from app.services import environment_provisioning as env
from app.services import medallion
from app.services.engine import add_source
from app.services.source_connector import universal_agent_info, universal_connector_id
from tests.test_autopilot import _mock_discovery, _mock_runtime

TOKEN = "dapi" + "0123456789abcdef" * 2
PASSWORD = "Sup3r-Secret-Pw!"
START = "/api/agent/sessions/start"
OPEN_STATUSES = {"WAITING_USER_INPUT", "WAITING_LOCAL_AGENT", "DIAGNOSING_ERROR", "COMPLETED", "FAILED"}


class Chat:
    """Drives a session through the public API like the panel does."""

    def __init__(self, client, headers, **start):
        self.client, self.headers = client, headers
        self.view = self._ok(client.post(START, headers=headers, json=start))
        self.id = self.view["session_id"]
        self.refresh()

    @staticmethod
    def _ok(response):
        assert response.status_code == 200, response.text
        return response.json()

    def refresh(self):
        self.view = self._ok(self.client.get(f"/api/agent/sessions/{self.id}", headers=self.headers))
        return self.view

    @property
    def card(self):
        return next((m["card"] for m in self.view["messages"] if (m.get("card") or {}).get("id") == self.view["active_card"]), None)

    @property
    def texts(self):
        return [m["text"] for m in self.view["messages"] if m["role"] == "agent" and m["text"]]

    def post(self, body):
        return self.client.post(f"/api/agent/sessions/{self.id}/respond", headers=self.headers, json=body)

    def answer(self, option=None, **answer):
        assert self.card, f"no open card; last: {self.texts[-2:]}"
        self._ok(self.post({"card_id": self.card["id"], "answer": {"option_id": option, **answer}}))
        return self.refresh()

    def say(self, text):
        self._ok(self.post({"message": text}))
        return self.refresh()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No LLM, no real waiting, no look at this computer's own credential files."""
    monkeypatch.setattr(ai_remediation, "provider_status", lambda: {"ready": False})
    monkeypatch.setattr(agent_brain, "_llm_paused_until", 0.0)
    monkeypatch.setattr(agent_copilot, "_sleep", lambda seconds: None)
    monkeypatch.setattr(agent_copilot.source_preflight, "detect_local_config", lambda engine: None)


@pytest.fixture
def databricks(monkeypatch):
    """A fake workspace: records SQL, knows which catalogs exist, can reject the token."""
    class Workspace:
        executed, catalogs, reject = [], [], None

    Workspace.executed, Workspace.catalogs = [], []

    def execute(row, statement, *, safe_retry=True):
        if Workspace.reject:
            raise RuntimeError(Workspace.reject)
        Workspace.executed.append(statement)
        created = re.match(r"CREATE CATALOG IF NOT EXISTS `(\w+)`", statement)
        if created:
            Workspace.catalogs.append(created.group(1))
        return [(c,) for c in Workspace.catalogs] if statement == "SHOW CATALOGS" else []
    monkeypatch.setattr(env, "feature_enabled", lambda: True)
    monkeypatch.setattr(env, "_execute", execute)
    monkeypatch.setattr(env, "_get_trial_token", lambda: TOKEN)
    return Workspace


CHECKS = ("network", "data", "permissions", "sample")


@pytest.fixture
def source_db(monkeypatch):
    """A fake source server behind the real preflight endpoint (direct route and agent route)."""
    class Source:
        targets = [{"name": "MigrationDemo", "table_count": 6, "field": "database_name"},
                   {"name": "Empty", "table_count": 0, "field": "database_name"}]
        requests, fail = [], {}

    Source.requests, Source.fail = [], {}
    from app.services.source_preflight import check_item

    def preflight(project_id, data, db, user):
        row = db.get(MigrationSource, data.draft_source_id)
        Source.requests.append({"phase": data.phase, "route": data.route, "config": dict(data.draft_config),
                                "has_secret": bool(row and row.credential_ciphertext)})
        if data.route == "agent" and universal_agent_info(project_id, db)["status"] != "ONLINE":
            return {"mode": "AGENT_REQUIRED", "checks": []}
        failed = Source.fail.get(data.phase)
        if failed:
            return {"mode": "DIRECT", "overall_status": "FAIL", "detected_defaults": {}, "checks": [
                check_item(failed[0], "FAIL", failed[1], "Fix it and click Re-Check.")]}
        detected = {"available_targets": Source.targets}
        if data.phase == "env":
            return {"mode": "DIRECT", "overall_status": "PARTIAL", "detected_defaults": detected,
                    "checks": [check_item("network", "PASS", "Connected")]}
        return {"mode": "DIRECT", "overall_status": "PASS", "detected_defaults": detected,
                "checks": [check_item(c, "PASS", "ok") for c in CHECKS]}
    monkeypatch.setattr(connectors, "source_preflight", preflight)
    return Source


def _bring_agent_online(db, pid):
    db.execute(update(SourceConnector).where(SourceConnector.source_id == universal_connector_id(pid)).values(last_seen=datetime.utcnow()))
    db.commit()


def _to_source(client, headers, name="Retail"):
    chat = Chat(client, headers, client_hosted=True)
    chat.answer("create", name=name)
    chat.answer("trial")
    return chat


def _to_pipeline(chat, client, headers, db):
    """SQL Server through the downloaded agent, up to the database picker."""
    chat.answer("SQLSERVER")
    pid = chat.view["project"]["id"]
    assert client.get(f"/api/projects/{pid}/agent/download-bundle", headers=headers).status_code == 200
    _bring_agent_online(db, pid)
    chat.refresh()  # notices the agent; the probe runs after the response
    chat.refresh()
    return pid


def _state(db, chat):
    db.expire_all()
    return db.get(AgentSession, chat.id).state_json


# ------------------------------------------------------------------------------------------------
# Stage 1 and the session itself
# ------------------------------------------------------------------------------------------------

def test_session_starts_at_projects_and_survives_reload(client, auth_headers, databricks):
    chat = Chat(client, auth_headers)
    assert chat.view["stage"] == 1 and chat.view["page"] == "Projects" and chat.view["status"] == "WAITING_USER_INPUT"
    assert chat.card["type"] == "choice" and [o["id"] for o in chat.card["payload"]["options"]] == ["create"]

    again = Chat(client, auth_headers)  # browser refresh
    assert again.id == chat.id and len(again.view["messages"]) == len(chat.view["messages"])

    again.answer("create", name="Retail")
    pid = again.view["project"]["id"]
    assert again.view["project"]["name"] == "Retail" and again.view["stage"] == 2
    latest = client.get(f"/api/projects/{pid}/agent/latest", headers=auth_headers).json()["session"]
    assert latest["session_id"] == chat.id and latest["active_card"] == again.view["active_card"]
    assert Chat(client, auth_headers, fresh=True).id != chat.id

    unchanged = client.get(f"/api/agent/sessions/{chat.id}?since={again.view['version']}", headers=auth_headers).json()
    assert unchanged["unchanged"] is True and "messages" not in unchanged


def test_a_question_can_be_answered_only_once(client, auth_headers, databricks):
    chat = Chat(client, auth_headers)
    card = chat.card["id"]
    assert chat.post({"card_id": card, "answer": {"option_id": "create", "name": "  "}}).status_code == 400
    chat.answer("create", name="Once")
    second = chat.post({"card_id": card, "answer": {"option_id": "create", "name": "Twice"}})
    assert second.status_code == 409
    names = [p["name"] for p in client.get("/api/projects", headers=auth_headers).json()]
    assert names == ["Once"]


def test_existing_project_can_be_chosen_by_card_or_by_name(client, auth_headers, databricks):
    for name in ("Alpha", "Beta"):
        client.post("/api/projects", headers=auth_headers, json={"name": name})
    chat = Chat(client, auth_headers)
    assert chat.post({"card_id": chat.card["id"], "answer": {"option_id": "create", "name": "alpha"}}).status_code == 400
    chat.say("Beta")
    assert chat.view["project"]["name"] == "Beta" and chat.view["stage"] == 2


def test_sessions_are_private_and_need_the_administrator_role(client, auth_headers, db, databricks):
    chat = Chat(client, auth_headers)
    from app.core.security import create_access_token
    for username, role in (("other@example.com", "ADMIN"), ("engineer@example.com", "ENGINEER")):
        db.add(User(id=f"USR_{role}", username=username, email=username, password_hash="", role=role, is_verified=True))
    db.commit()
    other = {"Authorization": f"Bearer {create_access_token('other@example.com', 'ADMIN', 1)}"}
    engineer = {"Authorization": f"Bearer {create_access_token('engineer@example.com', 'ENGINEER', 1)}"}
    for user in db.scalars(select(User)).all():
        user.session_version = 1
    db.commit()
    assert client.get(f"/api/agent/sessions/{chat.id}", headers=other).status_code == 404
    assert client.post(f"/api/agent/sessions/{chat.id}/respond", headers=other, json={"message": "hi"}).status_code == 404
    assert client.post(START, headers=engineer, json={}).status_code == 403
    assert client.post(START, json={}).status_code == 401


# ------------------------------------------------------------------------------------------------
# Stage 2
# ------------------------------------------------------------------------------------------------

def test_trial_account_provisions_a_unique_dev_catalog(client, auth_headers, db, databricks):
    databricks.catalogs = ["demo_dev"]
    chat = _to_source(client, auth_headers)
    assert chat.view["catalog"] == "demo_dev_1"
    assert "CREATE CATALOG IF NOT EXISTS `demo_dev_1`" in databricks.executed
    assert any("`demo_dev_1`.`gold`" in s for s in databricks.executed)
    assert chat.view["stage"] == 3 and chat.view["page"] == "Sources"
    engines = {o["id"]: o["group"] for o in chat.card["payload"]["options"]}
    assert set(engines) == {"SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE", "SNOWFLAKE", "BIGQUERY", "AWS_S3", "REST_API"}
    assert [p["page"] for p in chat.view["pages"]] == ["Projects", "Environment Setup", "Sources"]
    tools = [t for m in chat.view["messages"] for t in m.get("tools") or []]
    assert tools and all(t["status"] == "done" and t["seconds"] >= 0 for t in tools)


def test_own_databricks_credentials_are_verified_and_never_enter_the_chat(client, auth_headers, db, databricks):
    chat = Chat(client, auth_headers)
    chat.answer("create", name="Custom")
    chat.answer("custom")
    assert chat.card["type"] == "form"
    assert next(f for f in chat.card["payload"]["fields"] if f["name"] == "token")["type"] == "password"
    values = {"workspace_host": "https://my.cloud.databricks.com", "http_path": "/sql/1.0/warehouses/abc", "token": TOKEN,
              "catalog_prefix": "sales"}
    assert chat.post({"card_id": chat.card["id"], "answer": {"values": {**values, "token": ""}}}).status_code == 400

    databricks.reject = f"401 Unauthorized: invalid access token {TOKEN}"
    chat.answer(values=values)
    assert chat.card["type"] == "form" and "401" in chat.card["payload"]["error"]
    kept = {f["name"]: f.get("default") for f in chat.card["payload"]["fields"]}
    assert kept["workspace_host"] == "https://my.cloud.databricks.com" and not kept["token"]

    databricks.reject = None
    chat.answer(values=values)
    assert chat.view["catalog"] == "sales_dev" and chat.view["stage"] == 3
    assert TOKEN not in _state(db, chat) and TOKEN not in json.dumps(chat.view)
    assert env._token(env.get_configuration(db, chat.view["project"]["id"])) == TOKEN


def test_ready_environment_is_confirmed_without_asking(client, auth_headers, db, databricks):
    chat = _to_source(client, auth_headers, "Ready")
    second = Chat(client, auth_headers, fresh=True, project_id=chat.view["project"]["id"])
    assert second.view["stage"] == 3 and second.view["catalog"] == chat.view["catalog"]
    assert any("already set up" in t for t in second.texts)


def test_new_account_waits_for_credentials(client, auth_headers, databricks):
    chat = Chat(client, auth_headers)
    chat.answer("create", name="Signup")
    chat.answer("new")
    assert chat.card["type"] == "form" and any("databricks.com/try" in link["url"] for link in chat.card["payload"]["links"])
    assert chat.view["status"] == "WAITING_USER_INPUT"
    chat.answer(cancel=True)
    assert [o["id"] for o in chat.card["payload"]["options"]] == ["trial", "custom", "new"]


def test_disabled_provisioning_is_explained_before_any_work(client, auth_headers, databricks, monkeypatch):
    monkeypatch.setattr(env, "feature_enabled", lambda: False)
    chat = _to_source(client, auth_headers)
    assert chat.view["status"] == "DIAGNOSING_ERROR"
    assert "DATABRICKS_ENVIRONMENT_PROVISIONING_ENABLED" in json.dumps(chat.card)
    monkeypatch.setattr(env, "feature_enabled", lambda: True)
    chat.answer("retry")
    assert chat.view["stage"] == 3


# ------------------------------------------------------------------------------------------------
# Stage 3
# ------------------------------------------------------------------------------------------------

def test_download_bundle_holds_agent_pairing_and_launcher(client, auth_headers, db, databricks, monkeypatch, tmp_path):
    exe = tmp_path / "migration-agent.exe"
    exe.write_bytes(b"MZ-fake-agent")
    monkeypatch.setattr(agent_api, "_agent_exe", lambda: exe)
    pid = client.post("/api/projects", headers=auth_headers, json={"name": "Bundle"}).json()["id"]
    url = f"/api/projects/{pid}/agent/download-bundle"
    response = client.get(url, headers={**auth_headers, "host": "studio.example.com"})
    assert response.status_code == 200 and "migration-agent-bundle.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert sorted(bundle.namelist()) == ["Start_Migration_Agent.bat", "agent.env"]
        config = dict(line.split("=", 1) for line in bundle.read("agent.env").decode().splitlines() if "=" in line)
        launcher = bundle.read("Start_Migration_Agent.bat").decode()
    assert config["CONNECTOR_URL"] == "https://studio.example.com" and config["CONNECTOR_MODE"] == "UNIVERSAL"
    assert config["CONNECTOR_SOURCE"] == f"project:{pid}" and "migration-agent.exe" in launcher
    assert "raw.githubusercontent.com/vtabsquare/Databricks-Migration" in launcher

    full = client.get(f"{url}?include_exe=true", headers={**auth_headers, "host": "studio.example.com"})
    assert full.status_code == 200
    with zipfile.ZipFile(io.BytesIO(full.content)) as bundle:
        assert sorted(bundle.namelist()) == ["Start_Migration_Agent.bat", "agent.env", "migration-agent.exe"]
        assert bundle.read("migration-agent.exe") == b"MZ-fake-agent"
        config = dict(line.split("=", 1) for line in bundle.read("agent.env").decode().splitlines() if "=" in line)

    beat = client.post("/api/connector/heartbeat", headers={"Authorization": f"Bearer {config['CONNECTOR_TOKEN']}", "X-Connector-Instance": "pc-1"})
    assert beat.status_code == 200 and universal_agent_info(pid, db)["status"] == "ONLINE"

    monkeypatch.setattr(agent_api, "_agent_exe", lambda: None)
    assert client.get(f"{url}?include_exe=true", headers=auth_headers).status_code == 503
    assert universal_agent_info(pid)["status"] == "ONLINE"  # a failed download must not unpair a working agent
    assert client.get(url, headers=auth_headers).status_code == 200


def test_project_viewer_cannot_pair_an_agent(client, auth_headers, db):
    from app.core.security import create_access_token
    pid = client.post("/api/projects", headers=auth_headers, json={"name": "Shared"}).json()["id"]
    db.add(User(id="USR_V", username="viewer@example.com", email="viewer@example.com", password_hash="", role="ADMIN",
                is_verified=True, session_version=1))
    db.add(MigrationProjectMember(id="MEM_V", project_id=pid, user_identifier="viewer@example.com", project_role="VIEWER",
                                  granted_by="admin"))
    db.commit()
    viewer = {"Authorization": f"Bearer {create_access_token('viewer@example.com', 'ADMIN', 1)}"}
    assert client.get(f"/api/projects/{pid}/agent/download-bundle", headers=viewer).status_code == 403
    assert client.post(START, headers=viewer, json={"project_id": pid}).status_code == 403


def test_local_source_waits_for_agent_then_probes_by_itself(client, auth_headers, db, databricks, source_db, monkeypatch):
    _mock_discovery(monkeypatch)
    _mock_runtime(monkeypatch)
    chat = _to_source(client, auth_headers)
    chat.answer("SQLSERVER")
    assert chat.view["status"] == "WAITING_LOCAL_AGENT" and chat.card["type"] == "bundle_download"
    assert chat.card["payload"]["auto"] is True and not chat.card["payload"]["direct"]
    assert chat.post({"card_id": chat.card["id"], "answer": {"option_id": "direct"}}).status_code == 400
    chat.refresh()
    assert chat.view["status"] == "WAITING_LOCAL_AGENT" and not source_db.requests

    pid = chat.view["project"]["id"]
    connectors.universal_register(pid, db, {})
    _bring_agent_online(db, pid)
    chat.refresh()
    chat.refresh()
    assert chat.card["type"] == "db_picker"
    assert [(t["label"], t["count"]) for t in chat.card["payload"]["targets"]] == [("MigrationDemo", 6), ("Empty", 0)]
    assert source_db.requests[-1]["route"] == "agent"

    chat.answer("MigrationDemo")
    chat.answer("use_default")
    assert chat.view["status"] == "COMPLETED", chat.texts[-3:]
    readiness = next(m["card"] for m in chat.view["messages"] if (m.get("card") or {}).get("type") == "progress")
    assert [c["status"] for c in readiness["payload"]["checks"]] == ["PASS"] * 4


def test_password_source_asks_once_and_hides_the_password(client, auth_headers, db, databricks, source_db, monkeypatch):
    source_db.fail = {"env": ("permissions", "login needed")}
    chat = Chat(client, auth_headers, client_hosted=False)
    chat.answer("create", name="Pg")
    chat.answer("trial")
    chat.say("postgres")
    assert chat.card["payload"]["direct"] is True
    chat.answer("direct")
    assert chat.card["type"] == "form", chat.texts[-2:]
    source_db.fail = {"full": ("permissions", f"password authentication failed for {PASSWORD}")}
    values = {"server_name": "localhost", "port": "5432", "username": "app", "password": PASSWORD, "schema_name": "public"}
    assert chat.post({"card_id": chat.card["id"], "answer": {"values": {**values, "port": "99999"}}}).status_code == 400
    chat.answer(values=values)
    chat.answer("MigrationDemo")
    assert chat.card["type"] == "form" and chat.card["payload"]["error"]
    field = next(f for f in chat.card["payload"]["fields"] if f["name"] == "password")
    assert field["stored"] is True and "default" not in field
    assert source_db.requests[-1]["has_secret"] and "password" not in source_db.requests[-1]["config"]
    moved = chat.answer(values={**values, "password": "", "server_name": "elsewhere.example.com"})
    assert "enter the password" in chat.card["payload"]["error"]
    assert PASSWORD not in json.dumps({k: v for k, v in moved.items()}) or "failed for" in json.dumps(moved)


def test_bigquery_key_is_validated_and_encrypted(client, auth_headers, db, databricks, source_db):
    source_db.targets = [{"name": "sales_ds", "table_count": 3, "project_id": "gcp-1", "field": "schema_name"}]
    chat = _to_source(client, auth_headers)
    chat.answer("BIGQUERY")
    assert next(f for f in chat.card["payload"]["fields"] if f["name"] == "password")["type"] == "file"
    chat.answer(values={"password": "not json"})
    assert "isn't a Google Cloud key" in chat.card["payload"]["error"]
    key = json.dumps({"type": "service_account", "project_id": "gcp-1", "private_key": "-----BEGIN PRIVATE KEY-----\nAAA\n-----END PRIVATE KEY-----"})
    chat.answer(values={"password": key})
    assert chat.card["type"] == "db_picker" and chat.card["payload"]["field"] == "schema_name"
    assert source_db.requests[-1]["config"]["database_name"] == "gcp-1"
    assert "BEGIN PRIVATE KEY" not in _state(db, chat)


def test_local_cloud_credentials_need_consent(client, auth_headers, databricks, source_db, monkeypatch):
    monkeypatch.setattr(agent_copilot.source_preflight, "detect_local_config", lambda engine: {
        "kind": "gcloud ADC", "source_file": "adc.json", "credential_available": True, "fields": {}})
    chat = Chat(client, auth_headers, client_hosted=False)
    chat.answer("create", name="Adc")
    chat.answer("trial")
    chat.answer("BIGQUERY")
    assert [o["id"] for o in chat.card["payload"]["options"]] == ["allow", "deny"] and not source_db.requests
    chat.answer("deny")
    assert chat.card["type"] == "form" and not source_db.requests


# ------------------------------------------------------------------------------------------------
# Stages 4-9
# ------------------------------------------------------------------------------------------------

@pytest.fixture
def ready(client, auth_headers, db, databricks, source_db, monkeypatch):
    """A conversation that stands at the database picker, with the runtime mocked."""
    _mock_discovery(monkeypatch)
    calls = _mock_runtime(monkeypatch)
    monkeypatch.setattr("app.services.prompt_specification._build_requests_llm", lambda *a, **kw: None)
    chat = _to_source(client, auth_headers)
    chat.pid = _to_pipeline(chat, client, auth_headers, db)
    chat.calls = calls
    assert chat.card["type"] == "db_picker"
    return chat


def _tables(db, pid):
    db.expire_all()
    return sorted(o.object_name for o in db.scalars(select(MigrationObject).where(MigrationObject.project_id == pid)).all())


def test_full_run_syncs_pages_and_hands_over_without_touching_prod(ready, db):
    ready.answer("MigrationDemo")
    assert ready.card["type"] == "choice"
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED" and ready.view["status_label"] == "COMPLETED"
    pages = [p["page"] for p in ready.view["pages"]]
    assert pages[-5:] == ["Discovery", "Inventory", "Layer Classification", "Migration Workflow", "Deployments"]
    summary = ready.card["payload"]
    assert summary["catalog"] == "demo_dev" and summary["parity"] == {"passed": 2, "checked": 2} and summary["tables"] == 6
    assert "TEST/UAT" in ready.texts[-1]
    assert not any(env_name in json.dumps(ready.calls) for env_name in ("PROD", "TEST", "UAT"))
    ready.answer("review_test")
    assert ready.view["page"] == "Waves" and "can't approve it for you" in ready.texts[-1]


def test_natural_language_selection_filters_objects_after_confirmation(ready, db):
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    everything = _tables(db, ready.pid)
    ready.say("only migrate customers")
    assert ready.view["status"] == "WAITING_USER_INPUT" and [o["id"] for o in ready.card["payload"]["options"]] == ["yes", "no"]
    assert _tables(db, ready.pid) == everything  # nothing happens before the confirmation
    ready.answer("no")
    assert ready.view["status"] == "COMPLETED" and _tables(db, ready.pid) == everything

    ready.say("Only migrate customers")
    ready.answer("yes")
    assert ready.view["status"] == "COMPLETED", ready.texts[-3:]
    assert [t.lower() for t in _tables(db, ready.pid)] == ["customers"]
    nodes = db.scalars(select(MigrationMedallionNode).where(MigrationMedallionNode.project_id == ready.pid)).all()
    assert nodes and all("customer" in n.target_fqn.lower() for n in nodes)

    ready.say("include all tables")  # widening reads the source again
    ready.answer("yes")
    assert _tables(db, ready.pid) == everything


def test_selection_made_before_discovery_is_applied(ready, db):
    ready.say("skip customers")
    ready.answer("yes")
    assert ready.card["type"] == "db_picker"
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED"
    names = [t.lower() for t in _tables(db, ready.pid)]
    assert names and "customers" not in names


def test_unknown_table_name_changes_nothing(ready, db):
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    before = _tables(db, ready.pid)
    ready.say("only migrate custmers")
    assert "Did you mean Customers" in ready.texts[-1] and ready.view["status"] == "COMPLETED"
    assert _tables(db, ready.pid) == before


def test_catalog_can_be_changed_by_text(ready, databricks):
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    ready.say("Use catalog sales_dev")
    assert "sales_dev" in ready.texts[-1]
    ready.answer("yes")
    assert ready.view["catalog"] == "sales_dev" and ready.view["status"] == "COMPLETED"
    assert ready.card["payload"]["catalog"] == "sales_dev" and "sales_dev" in databricks.catalogs
    assert not any("DROP" in s.upper() for s in databricks.executed)


def test_message_during_the_run_takes_over_at_the_next_safe_point(ready, db, monkeypatch):
    original = autopilot.STAGE_HANDLERS["PLAN_MEDALLION"]
    spoke = []

    def plan(ctx):
        if not spoke:
            spoke.append(True)
            assert ready.refresh()["status"] == "RUNNING_STAGE"
            ready.say("what are you doing?")
            assert "generating bronze" in ready.texts[-1].lower()
            ready.say("skip customers")
            ready.answer("yes")
            assert ready.view["status"] == "RUNNING_STAGE" and "current step finishes" in ready.texts[-1]
        return original(ctx)
    monkeypatch.setitem(autopilot.STAGE_HANDLERS, "PLAN_MEDALLION", plan)
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED", ready.texts[-3:]
    assert "customers" not in [t.lower() for t in _tables(db, ready.pid)]
    assert sum(c[0] == "deploy" for c in ready.calls) == 1  # the first plan never reached deployment


def test_stop_pauses_between_steps_and_resume_finishes(ready, monkeypatch):
    original = autopilot.STAGE_HANDLERS["DISCOVER"]

    def discover(ctx):
        ready._ok(ready.post({"stop": True}))
        return original(ctx)
    monkeypatch.setitem(autopilot.STAGE_HANDLERS, "DISCOVER", discover)
    ready.answer("MigrationDemo")
    assert ready.view["status"] == "WAITING_USER_INPUT" and "paused" in ready.texts[-1]
    assert not any(c[0] == "deploy" for c in ready.calls)
    ready.say("continue")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED"


def test_backtrack_returns_to_earlier_stages(client, auth_headers, ready, db):
    ready.answer("MigrationDemo")
    ready.answer("use_default")

    def back(stage):
        response = client.post(f"/api/agent/sessions/{ready.id}/backtrack", headers=auth_headers, json={"stage": stage})
        ready.refresh()
        return response.status_code
    assert back("PROD") == 400
    assert back("DISCOVERY") == 200 and ready.view["status"] == "COMPLETED"
    assert back("SOURCE") == 200 and ready.view["stage"] == 3 and [o["id"] for o in ready.card["payload"]["options"]][-1] == "add"
    assert back("ENVIRONMENT") == 200 and ready.view["stage"] == 2
    assert back("PROJECT") == 200 and ready.view["stage"] == 1 and ready.view["project"] is None
    assert db.get(MigrationProject, ready.pid) is not None


def test_second_source_is_not_mixed_in_silently(ready, db):
    other = add_source(db, ready.pid, "Old", "localhost", "OldDb")
    db.add(MigrationObject(id="OBJ_OLD", project_id=ready.pid, source_id=other.id, database_name="OldDb", schema_name="dbo", object_name="Legacy", object_type="TABLE"))
    db.commit()
    ready.answer("MigrationDemo")
    assert [o["id"] for o in ready.card["payload"]["options"]] == ["replace", "new_project", "mix"]
    ready.answer("replace")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED" and "Legacy" not in _tables(db, ready.pid)


def test_interrupted_worker_is_detected_and_resumed(ready, db):
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    stale = datetime.utcnow() - timedelta(minutes=5)

    def die(state):
        state["job"] = {"id": "JOB_DEAD", "name": "pipeline", "label": "x", "started_at": "x"}
        state["status"] = "RUNNING_STAGE"
        state["last_step"] = ["pipeline", {}]
    agent_copilot.mutate(ready.id, die)
    db.execute(update(AgentSession).values(heartbeat_at=stale))
    db.commit()
    ready.refresh()
    assert ready.view["status"] == "DIAGNOSING_ERROR" and "interrupted" in ready.texts[-1]
    ready.answer("retry")
    assert ready.view["status"] == "COMPLETED"


# ------------------------------------------------------------------------------------------------
# Error Advisor
# ------------------------------------------------------------------------------------------------

def _failing_deploy(errors, calls):
    def deploy(db, project_id, **kwargs):
        calls.append(kwargs)
        if len(calls) <= len(errors):
            raise RuntimeError(errors[len(calls) - 1])
        return {"status": "PASSED", "count": 18, "run_id": "DPL"}
    return deploy


def test_sql_error_is_explained_and_auto_fix_recovers(ready, monkeypatch):
    calls = []
    monkeypatch.setattr(medallion, "deploy_medallion_dev", _failing_deploy(
        [f"[DATATYPE_MISMATCH] Cannot cast DATE to INT. token={TOKEN}"], calls))
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert ready.view["status"] == "DIAGNOSING_ERROR" and ready.view["status_label"] == "DIAGNOSING"
    card = ready.card["payload"]
    assert card["title"] == "A data type doesn't fit" and card["what_happened"] and card["steps"]
    assert card["actions"][0]["label"] == "Auto-Fix & Retry" and card["actions"][-1]["label"] == "I Fixed It — Resume"
    assert TOKEN not in json.dumps(ready.view)
    ready.say("explain this error")
    assert "data type" in ready.texts[-1].lower()
    ready.say("fix it")
    assert ready.view["status"] == "COMPLETED" and len(calls) == 2


def test_external_problem_offers_resume_only(ready, monkeypatch):
    calls = []
    monkeypatch.setattr(medallion, "deploy_medallion_dev", _failing_deploy(["[UC_RESOURCE_QUOTA_EXCEEDED] quota"], calls))
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert [a["id"] for a in ready.card["payload"]["actions"]] == ["resume"]
    ready.say("I fixed it")
    assert ready.view["status"] == "COMPLETED" and len(calls) == 2


def test_existing_data_is_replaced_only_by_an_explicit_click(ready, monkeypatch):
    calls = []
    monkeypatch.setattr(medallion, "deploy_medallion_dev", _failing_deploy(
        ["Target demo_dev.bronze.orders already contains 25 rows. FULL_LOAD replacement requires explicit approval."], calls))
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert ready.card["payload"]["code"] == "DATA_REPLACEMENT" and ready.card["payload"]["actions"][0]["id"] == "replace_data"
    ready.say("fix it")
    assert ready.view["status"] == "DIAGNOSING_ERROR" and len(calls) == 1
    ready.answer("replace_data")
    assert ready.view["status"] == "COMPLETED"
    assert [c["replace_existing_data"] for c in calls] == [False, True] and not any(c["allow_destructive"] for c in calls)


def test_unexpected_crash_is_shown_with_retry(ready, monkeypatch):
    original = agent_copilot.STEPS["verify"]
    failed = []

    def broken(agent):
        if not failed:
            failed.append(True)
            raise KeyError("boom")
        return original(agent)
    monkeypatch.setitem(agent_copilot.STEPS, "verify", broken)
    ready.answer("MigrationDemo")
    assert ready.view["status"] == "FAILED" and ready.card["payload"]["actions"][0]["id"] == "retry"
    ready.answer("retry")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED"


def test_unready_artifacts_and_everything_built_on_them_are_pruned(ready, db):
    """Regression: the report names artifacts by version only, so pruning used to delete nothing."""
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    state = autopilot._load_state(db, ready.view["run_id"])
    ctx = autopilot._Context(db, state)
    artifacts = medallion.list_medallion_artifacts(db, ready.pid, environment="DEV")
    bronze = next(a for a in artifacts if a["layer"] == "BRONZE")
    removed = autopilot._prune_unready_dev_artifacts(ctx, [{"artifact_version_id": bronze["artifact_version_id"], "errors": ["x"]}])
    left = {a["target_fqn"] for a in medallion.list_medallion_artifacts(db, ready.pid, environment="DEV")}
    assert bronze["target_fqn"] in removed and len(removed) > 1 and not left & set(removed)
    assert len(left) == len(artifacts) - len(removed)


# ------------------------------------------------------------------------------------------------
# Guardrails and language
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,reply", [
    ("approve and deploy to PROD", agent_brain.PROD_REFUSAL),
    ("please push this to production now", agent_brain.PROD_REFUSAL),
    ("drop all tables in the catalog", agent_brain.DROP_REFUSAL),
    ("truncate the orders table", agent_brain.DROP_REFUSAL),
])
def test_prod_and_destructive_requests_are_refused(ready, databricks, text, reply):
    before = len(databricks.executed)
    card = ready.view["active_card"]
    ready.say(text)
    assert ready.texts[-1] == reply and ready.view["active_card"] == card and len(databricks.executed) == before


def test_prod_run_is_rejected_by_the_engine_too(ready, db):
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    source = db.scalar(select(MigrationSource.id).where(MigrationSource.project_id == ready.pid))
    with pytest.raises(PermissionError, match="never auto-approves"):
        autopilot.start_autopilot_run(db, ready.pid, source, "admin", {"environment": "PROD"})


def test_secret_typed_in_chat_is_hidden_everywhere(ready, db):
    ready.say(f"my token is {TOKEN} and password: {PASSWORD}")
    assert TOKEN not in _state(db, ready) and PASSWORD not in _state(db, ready)
    assert any("I hid it" in t for t in ready.texts)


def test_llm_prompt_contains_no_secret_and_its_choice_still_needs_confirmation(ready, db, monkeypatch):
    prompts = []

    def provider(prompt):
        prompts.append(prompt)
        replies = [{"tool": "list_objects", "args": {}}, {"tool": "drop_everything", "args": {}},
                   {"tool": "filter_objects", "args": {"exclude": ["Customers"]}, "thought": "The user wants fewer tables"}]
        return replies[len(prompts) - 1], "GEMINI", "test"
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    before = _tables(db, ready.pid)
    monkeypatch.setattr(ai_remediation, "provider_status", lambda: {"ready": True})
    monkeypatch.setattr(ai_remediation, "call_structured_llm", provider)
    ready.say(f"I would rather not carry the client list over, pwd={PASSWORD} {TOKEN}")
    assert len(prompts) == 3  # read tool, rejected unknown tool, change
    assert not any(PASSWORD in p or TOKEN in p for p in prompts)
    assert ready.card["payload"]["options"][0]["id"] == "yes" and _tables(db, ready.pid) == before
    assert ready.view["messages"][-1]["thought"]["summary"] == "The user wants fewer tables"


def test_rate_limited_llm_falls_back_to_rules_and_rests(ready, monkeypatch):
    calls = []

    def limited(prompt):
        calls.append(prompt)
        raise RuntimeError("429 Too Many Requests")
    monkeypatch.setattr(ai_remediation, "provider_status", lambda: {"ready": True})
    monkeypatch.setattr(ai_remediation, "call_structured_llm", limited)
    ready.say("where are we?")
    ready.say("what's the status?")
    assert "stage 3 of 9" in ready.texts[-1] and len(calls) == 1


def test_llm_may_reword_an_error_but_not_unlock_actions(ready, monkeypatch):
    monkeypatch.setattr(medallion, "deploy_medallion_dev", _failing_deploy(["[UC_RESOURCE_QUOTA_EXCEEDED] quota"], []))
    monkeypatch.setattr(agent_brain, "call_llm", lambda prompt, secrets=None, deadline=0: {
        "what_happened": "Databricks has no room left.", "steps": ["Remove old tables."], "actions": [{"id": "replace_data"}]})
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    card = ready.card["payload"]
    assert card["what_happened"] == "Databricks has no room left." and card["explained_by"] == "ai"
    assert [a["id"] for a in card["actions"]] == ["resume"]


@pytest.mark.parametrize("text,tool,args", [
    ("Only migrate customers and orders, skip temp tables", "filter_objects", {"include": ["customers", "orders"], "exclude": ["*temp*", "*tmp*"]}),
    ("Only include customers and orders tables", "filter_objects", {"include": ["customers", "orders"], "exclude": []}),
    ("just the order details table", "filter_objects", {"include": ["order_details"], "exclude": []}),
    ("don't migrate audit tables", "filter_objects", {"include": [], "exclude": ["*audit*"]}),
    ("include all tables", "filter_objects", {"include": [], "exclude": []}),
    ("Use catalog sales_dev", "update_catalog_prefix", {"prefix": "sales_dev"}),
    ("change the catalog prefix to finance", "update_catalog_prefix", {"prefix": "finance"}),
    ("Change database to RetailDB", "use_database", {"name": "RetailDB"}),
    ("Go back and change source", "backtrack_stage", {"stage": "SOURCE"}),
    ("go back to databricks setup", "backtrack_stage", {"stage": "ENVIRONMENT"}),
    ("start over", "backtrack_stage", {"stage": "PROJECT"}),
    ("start a new project", "backtrack_stage", {"stage": "PROJECT"}),
    ("re-run discovery", "backtrack_stage", {"stage": "DISCOVERY"}),
    ("stop", "pause", {}), ("I fixed it", "resume", {}), ("auto-fix it please", "auto_fix", {}),
    ("show me the tables", "list_objects", {}), ("why did it fail?", "explain_error", {}), ("where are we?", "get_status", {}),
    ("use prompt: Build Bronze for Customers", "set_studio_prompt", {"prompt": "Build Bronze for Customers"}),
])
def test_rule_based_intents(text, tool, args):
    assert agent_brain.guard(text) is None
    call = agent_brain.rules(text, {"options": []})
    assert call == {"tool": tool, "args": args}


def test_redaction_keeps_ordinary_text():
    plain = "Only migrate dbo.Customers and order_details into sales_dev, 120 rows at /sql/1.0/warehouses/fac90d59ba6c380e"
    assert agent_brain.redact(plain) == plain
    for secret in (TOKEN, "AKIAABCDEFGHIJKLMNOP", "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY1", "ya29.a0AfH6SMB"):
        assert secret not in agent_brain.redact(f"here: {secret}")
    assert "hunter2" not in agent_brain.redact("postgresql://app:hunter2@db/x")


def test_changed_table_structure_never_offers_a_replace(ready, monkeypatch):
    monkeypatch.setattr(medallion, "deploy_medallion_dev", _failing_deploy(
        ["DEV replacement requires explicit destructive approval"], []))
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert [a["id"] for a in ready.card["payload"]["actions"]] == ["resume"]
    assert "never do" in ready.card["payload"]["what_happened"]


def test_prompt_native_studio_flow_parses_and_uses_recommended_defaults(ready, db):
    from app.services import prompt_specification
    ready.answer("MigrationDemo")
    assert ready.card["type"] == "choice"
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED"
    spec = prompt_specification.latest(db, ready.pid)
    assert spec is not None and spec["artifacts"]
    assert {a["layer"] for a in spec["artifacts"]} == {"BRONZE", "SILVER", "GOLD"}
    assert all(c["status"] == "ANSWERED" for c in spec["clarifications"])
    assert any("Parsed the Migration Studio prompt" in t for t in ready.texts)
    ready.say("use prompt: Build Bronze and Silver for Customers only")
    assert ready.card["type"] == "choice"
    ready.answer("yes")
    assert ready.view["status"] == "COMPLETED"
    updated = prompt_specification.latest(db, ready.pid)
    assert updated is not None and updated["prompt"] == "Build Bronze and Silver for Customers only"


def test_custom_studio_prompt_typed_into_open_card_builds_plan(ready, db):
    from app.services import prompt_specification
    ready.answer("MigrationDemo")
    assert ready.card["type"] == "choice"
    custom = "Bronze: Ingest Customers and Orders.\nSilver: Create cleaned views vw_customers_clean, vw_orders_clean.\nGold: Build dim_customers and fact_orders."
    ready.say(custom)
    assert ready.view["status"] == "COMPLETED"
    spec = prompt_specification.latest(db, ready.pid)
    assert spec is not None and spec["prompt"] == custom
    assert {a["layer"] for a in spec["artifacts"]} == {"BRONZE", "SILVER", "GOLD"}


def test_prod_promotion_detected_asks_to_schedule_data_refresh(ready, db):
    from app.models.entities import MigrationRun, MigrationSchedule
    ready.answer("MigrationDemo")
    ready.answer("use_default")
    assert ready.view["status"] == "COMPLETED"
    ready.answer("review_test")
    db.add(MigrationRun(id="RUN_PROD_1", project_id=ready.pid, stage="PROD_DEPLOYMENT", environment="PROD", status="PASSED"))
    db.commit()
    ready.refresh()
    assert ready.view["status"] == "WAITING_USER_INPUT"
    assert [o["id"] for o in ready.card["payload"]["options"]] == ["schedule_daily", "configure_schedule", "skip_refresh"]
    assert any("PROD promotion is complete" in t for t in ready.texts)
    ready.answer("schedule_daily")
    assert ready.view["status"] == "COMPLETED" and ready.view["page"] == "Waves"
    sched = db.scalars(select(MigrationSchedule).where(MigrationSchedule.project_id == ready.pid)).first()
    assert sched is not None and sched.is_enabled is True and sched.frequency == "DAILY"
