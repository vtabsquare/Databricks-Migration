-- Interactive AI Migration Agent (Co-Pilot) conversations.
-- Created automatically at startup; run this only where the application role may not create tables.
CREATE TABLE IF NOT EXISTS agent_session (
  id VARCHAR(64) PRIMARY KEY,
  project_id VARCHAR(64),
  owner VARCHAR(255) NOT NULL,
  workspace_id VARCHAR(64),
  status VARCHAR(32) NOT NULL DEFAULT 'WAITING_USER_INPUT',
  version INTEGER NOT NULL DEFAULT 0,
  state_json TEXT NOT NULL DEFAULT '{}',
  heartbeat_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_agent_session_project_id ON agent_session (project_id);
CREATE INDEX IF NOT EXISTS ix_agent_session_owner ON agent_session (owner);
CREATE INDEX IF NOT EXISTS ix_agent_session_workspace_id ON agent_session (workspace_id);
CREATE INDEX IF NOT EXISTS ix_agent_session_status ON agent_session (status);
