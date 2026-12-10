"""Universal Local Connector Agent for Databricks Migration AI Studio.
Runs on the customer network. No inbound listener, open ports, or public IP needed.
Connects outward over HTTPS to Migration AI Studio.
Supports: SQL Server, MySQL, PostgreSQL, Oracle, Hive.
Universal mode (CONNECTOR_SOURCE=project:<id>): one agent per project serves preflight checks,
discovery and extraction for every local source, with no per-source agent.env.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time as time_type
from decimal import Decimal
import getpass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import gzip
import http.server
import socket
import socketserver
import sys
import tempfile
import threading
import webbrowser
import time
import random
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

AGENT_BUILD_VERSION = "2.5.0-remediation.1"


def get_safe_verify():
    """Resolve SSL certificate verification safely in frozen binaries and scripts."""
    try:
        import certifi
        cafile = certifi.where()
        if cafile and os.path.isfile(cafile):
            return cafile
    except Exception:
        pass
    try:
        import ssl
        return ssl.create_default_context()
    except Exception:
        return True


class ReconnectBackoff:
    """Capped jittered delays; reset after a successful gateway exchange."""
    def __init__(self):
        self.attempt = 0

    def reset(self):
        self.attempt = 0

    def next_delay(self, retry_after=None):
        self.attempt = min(self.attempt + 1, 6)
        delay = min(60.0, 2 ** self.attempt + random.uniform(0.5, 2.0))
        try:
            delay = max(delay, min(60.0, max(0.0, float(retry_after))))
        except (TypeError, ValueError):
            pass
        return delay

# Explicit imports so PyInstaller bundles all drivers into migration-agent.exe
try:
    import pyodbc
except ImportError:
    pyodbc = None
try:
    import pymysql
    import pymysql.cursors
except ImportError:
    pymysql = None
try:
    import psycopg2
except ImportError:
    psycopg2 = None
try:
    import oracledb
except ImportError:
    oracledb = None

try:
    import cryptography
    import cryptography.hazmat.primitives.kdf.pbkdf2
    import cryptography.hazmat.primitives.ciphers
    import cryptography.hazmat.primitives.hashes
except ImportError:
    pass


def normalize_engine(value: str | None) -> str:
    aliases = {
        "POSTGRES": "POSTGRESQL",
        "PG": "POSTGRESQL",
        "MARIADB": "MYSQL",
        "MSSQL": "SQLSERVER",
        "SQL_SERVER": "SQLSERVER",
        "APACHE_HIVE": "HIVE",
        "HIVESERVER2": "HIVE",
    }
    raw = str(value or "SQLSERVER").strip().upper()
    return aliases.get(raw, raw)


def quote_identifier(name: str, engine: str = "SQLSERVER") -> str:
    engine = normalize_engine(engine)
    clean = str(name).replace("\x00", "")
    if engine == "SQLSERVER":
        return "[" + clean.replace("]", "]]") + "]"
    if engine in {"MYSQL", "HIVE"}:
        return "`" + clean.replace("`", "``") + "`"
    return '"' + clean.replace('"', '""') + '"'


def qualified_table(schema: str | None, table: str, engine: str = "SQLSERVER") -> str:
    t = quote_identifier(table, engine)
    if schema and str(schema).strip():
        return f"{quote_identifier(schema, engine)}.{t}"
    return t


def odbc_value(value: str) -> str:
    return "{" + value.replace("}", "}}") + "}"


def encode_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Decimal):
        return {"kind": "decimal", "value": str(value)}
    if isinstance(value, (bytes, bytearray)):
        return {"kind": "bytes", "value": bytes(value).hex()}
    if isinstance(value, (datetime, date, time_type)):
        return {"kind": type(value).__name__, "value": value.isoformat()}
    if isinstance(value, UUID):
        return str(value)
    return str(value)


# ==============================================================================
# SQL SERVER DISCOVERY QUERIES
# ==============================================================================
SQLSERVER_DISCOVERY = r"""
SELECT DB_NAME() AS database_name, s.name AS schema_name, o.name AS object_name,
       CASE o.type WHEN 'U' THEN 'TABLE' WHEN 'V' THEN 'VIEW' WHEN 'P' THEN 'PROCEDURE'
                   WHEN 'FN' THEN 'FUNCTION' WHEN 'IF' THEN 'FUNCTION' WHEN 'TF' THEN 'FUNCTION'
                   WHEN 'TR' THEN 'TRIGGER' ELSE o.type_desc END AS object_type,
       m.definition
FROM sys.objects o
JOIN sys.schemas s ON s.schema_id=o.schema_id
LEFT JOIN sys.sql_modules m ON m.object_id=o.object_id
WHERE o.is_ms_shipped=0 AND o.type IN ('U','V','P','FN','IF','TF','TR');
"""

SQLSERVER_COLUMNS = r"""
SELECT s.name schema_name,o.name object_name,c.name column_name,c.column_id,
       t.name declared_data_type, TYPE_NAME(c.system_type_id) system_data_type, t.is_user_defined,
       c.max_length,c.precision,c.scale,c.is_nullable,c.is_identity,c.is_computed,
       dc.definition default_definition, c.collation_name
FROM sys.objects o JOIN sys.schemas s ON o.schema_id=s.schema_id
JOIN sys.columns c ON c.object_id=o.object_id JOIN sys.types t ON c.user_type_id=t.user_type_id
LEFT JOIN sys.default_constraints dc ON c.default_object_id=dc.object_id
WHERE o.is_ms_shipped=0 AND o.type IN ('U','V');
"""

SQLSERVER_KEYS = r"""
SELECT s.name AS schema_name, o.name AS object_name, kc.name AS constraint_name,
       kc.type_desc AS constraint_type, ic.key_ordinal, c.name AS column_name
FROM sys.key_constraints kc
JOIN sys.objects o ON o.object_id=kc.parent_object_id
JOIN sys.schemas s ON s.schema_id=o.schema_id
JOIN sys.index_columns ic ON ic.object_id=o.object_id AND ic.index_id=kc.unique_index_id
JOIN sys.columns c ON c.object_id=o.object_id AND c.column_id=ic.column_id
WHERE o.is_ms_shipped=0 AND kc.type IN ('PK','UQ')
ORDER BY s.name,o.name,kc.name,ic.key_ordinal;
"""

SQLSERVER_STATS = r"""
SELECT s.name AS schema_name,o.name AS object_name,
       SUM(CASE WHEN p.index_id IN (0,1) THEN p.row_count ELSE 0 END) AS approx_row_count
FROM sys.objects o
JOIN sys.schemas s ON s.schema_id=o.schema_id
JOIN sys.dm_db_partition_stats p ON p.object_id=o.object_id
WHERE o.is_ms_shipped=0 AND o.type='U'
GROUP BY s.name,o.name;
"""


def connection_diagnostic(error: Exception, engine: str = "SQLSERVER") -> str:
    message = str(error).lower()
    if "access denied" in message or "28000" in message or "18456" in message or "password authentication failed" in message:
        return "AUTHENTICATION_FAILED: Verify database username and password in agent.env."
    if "unknown database" in message or "does not exist" in message or "4060" in message:
        return "DATABASE_NOT_FOUND: Verify database name in agent.env."
    if any(k in message for k in ("connection refused", "timeout", "hyt00", "08001", "not accessible", "network-related")):
        return f"NETWORK_UNREACHABLE: Could not reach {engine} server on specified host and port. Verify service is running."
    return f"{type(error).__name__}: {error}"


# ==============================================================================
# UNIVERSAL LOCAL AGENT CLASS
# ==============================================================================

# ==============================================================================
# EMBEDDED REAL-TIME WEB DASHBOARD & TELEMETRY
# ==============================================================================
AGENT_TELEMETRY = {
    "status": "ONLINE & STREAMING",
    "source_id": "-",
    "engine": "-",
    "database": "-",
    "server": "-",
    "studio_url": "-",
    "current_table": "Idle",
    "current_operation": "Awaiting batch requests...",
    "total_rows": 0,
    "speed": 0,
    "compression_ratio": "85%",
    "total_bytes_sent": 0,
    "total_compressed_bytes": 0,
    "last_calc_time": time.time(),
    "last_rows_count": 0,
    "logs": [],
}

def log_telemetry(op: str, status: str, details: str = ""):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "op": op,
        "status": status,
        "details": details,
    }
    AGENT_TELEMETRY["logs"].append(entry)
    if len(AGENT_TELEMETRY["logs"]) > 60:
        AGENT_TELEMETRY["logs"].pop(0)

HTML_DASHBOARD = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Databricks Migration AI Studio - Agent Hub</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  :root {
    --bg-main: #070a11;
    --bg-card: rgba(13, 19, 33, 0.85);
    --border-color: rgba(30, 41, 59, 0.7);
    --text-primary: #f8fafc;
    --text-secondary: #94a3b8;
    --text-muted: #64748b;
    --accent-blue: #38bdf8;
    --accent-purple: #c084fc;
    --accent-emerald: #10b981;
    --accent-amber: #f59e0b;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background-color: var(--bg-main);
    background-image: 
      radial-gradient(ellipse 60% 40% at 50% -10%, rgba(56, 189, 248, 0.08), transparent 70%),
      radial-gradient(ellipse 40% 30% at 80% 50%, rgba(192, 132, 252, 0.04), transparent 60%);
    color: var(--text-primary);
    font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.5;
    padding: 20px 28px;
    min-height: 100vh;
  }
  .container { max-width: 1280px; margin: 0 auto; }
  
  /* Top Nav Header */
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 18px;
    border-bottom: 1px solid var(--border-color);
    margin-bottom: 20px;
  }
  .brand { display: flex; align-items: center; gap: 14px; }
  .logo-icon {
    width: 38px;
    height: 38px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .brand-title { font-size: 17px; font-weight: 800; letter-spacing: -0.3px; color: #fff; }
  .brand-subtitle { font-size: 11.5px; color: var(--text-secondary); margin-top: 1px; }

  /* Navigation Tabs */
  .nav-tabs {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .nav-tab {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 7px 15px;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--text-secondary);
    text-decoration: none;
    cursor: pointer;
    border: 1px solid transparent;
    transition: all 0.2s ease;
  }
  .nav-tab:hover {
    color: #fff;
    background: rgba(255, 255, 255, 0.04);
  }
  .nav-tab.active {
    color: var(--accent-blue);
    background: rgba(56, 189, 248, 0.08);
    border-color: rgba(56, 189, 248, 0.35);
  }

  /* Hero Section */
  .hero-banner {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: linear-gradient(135deg, rgba(15, 23, 42, 0.85) 0%, rgba(20, 31, 54, 0.75) 100%);
    border: 1px solid rgba(56, 189, 248, 0.16);
    border-radius: 16px;
    padding: 22px 30px;
    margin-bottom: 22px;
    position: relative;
    overflow: hidden;
    box-shadow: 0 10px 28px -10px rgba(0, 0, 0, 0.5);
  }
  .hero-left h1 {
    font-size: 23px;
    font-weight: 800;
    letter-spacing: -0.5px;
    color: #fff;
  }
  .hero-left p {
    font-size: 13px;
    color: var(--text-secondary);
    margin-top: 4px;
  }
  .hero-graphic {
    position: absolute;
    left: 48%;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    justify-content: center;
    pointer-events: none;
  }
  .hero-right {
    display: flex;
    align-items: center;
    gap: 14px;
    z-index: 2;
  }
  .btn-studio {
    background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
    color: #fff;
    text-decoration: none;
    padding: 9px 18px;
    border-radius: 9px;
    font-size: 13px;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    box-shadow: 0 4px 14px rgba(37, 99, 235, 0.35);
    transition: all 0.2s ease;
  }
  .btn-studio:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 18px rgba(37, 99, 235, 0.45);
  }
  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 8px 18px;
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid rgba(16, 185, 129, 0.4);
    color: #10b981;
    border-radius: 9999px;
    font-weight: 700;
    font-size: 12.5px;
    letter-spacing: 0.2px;
  }
  .pulse-dot {
    width: 8px;
    height: 8px;
    background: #10b981;
    border-radius: 50%;
    box-shadow: 0 0 10px #10b981;
    animation: pulse 1.5s infinite;
  }
  @keyframes pulse {
    0% { transform: scale(0.9); opacity: 0.8; }
    50% { transform: scale(1.3); opacity: 1; }
    100% { transform: scale(0.9); opacity: 0.8; }
  }

  /* 4 Metric Cards */
  .grid-stats {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 16px;
    margin-bottom: 22px;
  }
  @media(max-width: 1024px) {
    .grid-stats { grid-template-columns: repeat(2, 1fr); }
  }
  @media(max-width: 600px) {
    .grid-stats { grid-template-columns: 1fr; }
  }
  .metric-card {
    background: var(--bg-card);
    border-radius: 14px;
    padding: 18px 20px;
    position: relative;
    overflow: hidden;
    transition: all 0.2s ease;
  }
  .metric-card:hover {
    transform: translateY(-2px);
  }
  .card-cyan {
    border: 1px solid rgba(14, 165, 233, 0.35);
    background: linear-gradient(180deg, rgba(14, 165, 233, 0.08) 0%, rgba(13, 19, 33, 0.95) 100%);
  }
  .card-purple {
    border: 1px solid rgba(168, 85, 247, 0.35);
    background: linear-gradient(180deg, rgba(168, 85, 247, 0.08) 0%, rgba(13, 19, 33, 0.95) 100%);
  }
  .card-emerald {
    border: 1px solid rgba(34, 197, 94, 0.35);
    background: linear-gradient(180deg, rgba(34, 197, 94, 0.08) 0%, rgba(13, 19, 33, 0.95) 100%);
  }
  .card-amber {
    border: 1px solid rgba(245, 158, 11, 0.35);
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.08) 0%, rgba(13, 19, 33, 0.95) 100%);
  }
  .metric-header {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  }
  .metric-icon {
    width: 28px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .metric-label {
    font-size: 11px;
    font-weight: 700;
    color: var(--text-secondary);
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }
  .metric-value {
    font-size: 26px;
    font-weight: 800;
    color: #fff;
    letter-spacing: -0.5px;
    line-height: 1.2;
  }
  .metric-sub {
    font-size: 12px;
    margin-top: 5px;
    font-weight: 500;
  }
  .sub-cyan { color: var(--accent-blue); }
  .sub-purple { color: var(--accent-purple); }
  .sub-emerald { color: #4ade80; }
  .sub-amber { color: #fbbf24; }

  /* Main Two-Panel Layout */
  .main-layout {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
  }
  @media(max-width: 900px) {
    .main-layout { grid-template-columns: 1fr; }
  }
  .panel-card {
    background: var(--bg-card);
    border: 1px solid var(--border-color);
    border-radius: 14px;
    padding: 22px 24px;
    display: flex;
    flex-direction: column;
  }
  .panel-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 16px;
    border-bottom: 1px solid var(--border-color);
    margin-bottom: 16px;
  }
  .panel-title {
    font-size: 15px;
    font-weight: 700;
    color: #fff;
    display: flex;
    align-items: center;
    gap: 9px;
  }
  .badge-tls {
    background: rgba(59, 130, 246, 0.12);
    border: 1px solid rgba(59, 130, 246, 0.35);
    color: #60a5fa;
    padding: 3px 10px;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .toggle-wrap {
    display: flex;
    align-items: center;
    gap: 9px;
    font-size: 12px;
    color: var(--text-secondary);
  }
  .switch {
    position: relative;
    display: inline-block;
    width: 34px;
    height: 18px;
  }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider {
    position: absolute;
    cursor: pointer;
    top: 0; left: 0; right: 0; bottom: 0;
    background-color: #334155;
    transition: .3s;
    border-radius: 18px;
  }
  .slider:before {
    position: absolute;
    content: "";
    height: 14px;
    width: 14px;
    left: 2px;
    bottom: 2px;
    background-color: white;
    transition: .3s;
    border-radius: 50%;
  }
  input:checked + .slider { background-color: #3b82f6; }
  input:checked + .slider:before { transform: translateX(16px); }

  /* Info list in Profile */
  .info-list { list-style: none; display: flex; flex-direction: column; gap: 12px; }
  .info-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12.5px;
  }
  .info-label {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text-secondary);
  }
  .info-val {
    font-weight: 600;
    color: #e2e8f0;
    font-family: 'JetBrains Mono', monospace;
  }
  .info-val.highlight {
    color: var(--accent-blue);
    font-weight: 700;
  }

  /* Progress Bar in Profile */
  .throughput-wrap {
    margin-top: 18px;
    padding-top: 14px;
    border-top: 1px solid var(--border-color);
  }
  .throughput-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
    font-size: 12px;
  }
  .badge-optimal {
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid rgba(16, 185, 129, 0.35);
    color: #34d399;
    padding: 2px 8px;
    border-radius: 6px;
    font-size: 10.5px;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .progress-bar-bg {
    width: 100%;
    height: 6px;
    background: #1e293b;
    border-radius: 999px;
    overflow: hidden;
  }
  .progress-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, #38bdf8 0%, #10b981 100%);
    width: 100%;
    box-shadow: 0 0 10px rgba(56, 189, 248, 0.5);
  }

  /* Real-Time Feed Console */
  .feed-box {
    background: #05080e;
    border: 1px solid #1e293b;
    border-radius: 10px;
    padding: 12px;
    font-family: 'JetBrains Mono', Consolas, monospace;
    font-size: 11.5px;
    height: 250px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .feed-item {
    display: flex;
    align-items: baseline;
    gap: 10px;
    padding: 4px 6px;
    border-radius: 6px;
    background: rgba(15, 23, 42, 0.4);
    border: 1px solid rgba(255, 255, 255, 0.03);
  }
  .feed-time {
    color: var(--text-muted);
    font-size: 11px;
    flex-shrink: 0;
  }
  .feed-badge {
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.3px;
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .feed-badge.completed {
    background: rgba(16, 185, 129, 0.15);
    color: #34d399;
    border: 1px solid rgba(16, 185, 129, 0.3);
  }
  .feed-badge.running {
    background: rgba(56, 189, 248, 0.15);
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.3);
  }
  .feed-badge.failed {
    background: rgba(239, 68, 68, 0.15);
    color: #f87171;
    border: 1px solid rgba(239, 68, 68, 0.3);
  }
  .feed-text {
    color: #cbd5e1;
    word-break: break-word;
  }
</style>
</head>
<body>
<div class="container">
  <!-- Header Bar -->
  <header>
    <div class="brand">
      <div class="logo-icon">
        <svg width="34" height="34" viewBox="0 0 40 40" fill="none">
          <path d="M20 4L34 12V28L20 36L6 28V12L20 4Z" fill="#ff3621" fill-opacity="0.12"/>
          <path d="M20 4L34 12L20 20L6 12L20 4Z" fill="#ff4a36"/>
          <path d="M6 16L20 24L34 16L20 22L6 16Z" fill="#ff3621"/>
          <path d="M6 24L20 32L34 24L20 30L6 24Z" fill="#d92411"/>
        </svg>
      </div>
      <div>
        <div class="brand-title">Databricks Migration AI Studio</div>
        <div class="brand-subtitle">Universal High-Speed Local Agent Hub</div>
      </div>
    </div>
    
    <div class="nav-tabs">
      <div class="nav-tab active">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
        Overview
      </div>
      <div class="nav-tab">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>
        Migration
      </div>
      <div class="nav-tab">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
        Connections
      </div>
      <div class="nav-tab">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
        Logs
      </div>
      <div class="nav-tab">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
        Settings
      </div>
    </div>
  </header>

  <!-- Hero Section -->
  <div class="hero-banner">
    <div class="hero-left">
      <h1>Migration Overview</h1>
      <p>Monitor and manage your database migration to Databricks</p>
    </div>
    
    <div class="hero-graphic">
      <svg width="120" height="70" viewBox="0 0 120 70" fill="none">
        <path d="M60 4L105 24L60 44L15 24L60 4Z" fill="url(#hero-grad1)" stroke="#ff4a36" stroke-width="1.5"/>
        <path d="M15 32L60 52L105 32L60 40L15 32Z" fill="url(#hero-grad2)" stroke="#ff3621" stroke-width="1.2"/>
        <path d="M15 42L60 62L105 42L60 50L15 42Z" fill="url(#hero-grad3)" stroke="#38bdf8" stroke-width="1.2"/>
        <defs>
          <linearGradient id="hero-grad1" x1="15" y1="4" x2="105" y2="44" gradientUnits="userSpaceOnUse">
            <stop stop-color="#ff735c"/>
            <stop offset="1" stop-color="#ff3621" stop-opacity="0.8"/>
          </linearGradient>
          <linearGradient id="hero-grad2" x1="15" y1="32" x2="105" y2="52" gradientUnits="userSpaceOnUse">
            <stop stop-color="#ff3621" stop-opacity="0.9"/>
            <stop offset="1" stop-color="#c084fc" stop-opacity="0.8"/>
          </linearGradient>
          <linearGradient id="hero-grad3" x1="15" y1="42" x2="105" y2="62" gradientUnits="userSpaceOnUse">
            <stop stop-color="#38bdf8" stop-opacity="0.9"/>
            <stop offset="1" stop-color="#1e40af" stop-opacity="0.8"/>
          </linearGradient>
        </defs>
      </svg>
    </div>

    <div class="hero-right">
      <a id="studio-link" href="#" target="_blank" class="btn-studio">Open Studio Deployment ↗</a>
      <div class="status-pill" id="status-pill">
        <div class="pulse-dot" id="pulse-dot"></div>
        <span id="agent-status">ONLINE & STREAMING</span>
      </div>
    </div>
  </div>

  <!-- 4 Metric Cards -->
  <div class="grid-stats">
    <!-- Card 1 -->
    <div class="metric-card card-cyan">
      <div class="metric-header">
        <div class="metric-icon">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>
        </div>
        <div class="metric-label">Active Migration Target</div>
      </div>
      <div class="metric-value" id="current-table">Idle</div>
      <div class="metric-sub sub-cyan" id="current-op">Awaiting batch requests...</div>
    </div>

    <!-- Card 2 -->
    <div class="metric-card card-purple">
      <div class="metric-header">
        <div class="metric-icon">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#c084fc" stroke-width="2.2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>
        </div>
        <div class="metric-label">Total Rows Migrated</div>
      </div>
      <div class="metric-value" id="total-rows">0</div>
      <div class="metric-sub sub-purple">Streaming in real-time</div>
    </div>

    <!-- Card 3 -->
    <div class="metric-card card-emerald">
      <div class="metric-header">
        <div class="metric-icon">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#4ade80" stroke-width="2.2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
        </div>
        <div class="metric-label">Instantaneous Speed</div>
      </div>
      <div class="metric-value" id="transfer-speed">0 rows/s</div>
      <div class="metric-sub sub-emerald" id="compression-savings">Gzip Acceleration: Active</div>
    </div>

    <!-- Card 4 -->
    <div class="metric-card card-amber">
      <div class="metric-header">
        <div class="metric-icon">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2.2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
        </div>
        <div class="metric-label">Bandwidth Efficiency</div>
      </div>
      <div class="metric-value" id="bandwidth-saved">0% saved</div>
      <div class="metric-sub sub-amber">In-Flight Compression</div>
    </div>
  </div>

  <!-- Bottom Two Panels -->
  <div class="main-layout">
    <!-- Left: Connection Profile -->
    <div class="panel-card">
      <div class="panel-header">
        <div class="panel-title">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
          Connection Profile
        </div>
        <div class="badge-tls">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
          TLS 1.3 Outbound
        </div>
      </div>
      <ul class="info-list">
        <li class="info-item">
          <span class="info-label">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>
            Source Profile:
          </span>
          <span class="info-val" id="source-id">-</span>
        </li>
        <li class="info-item">
          <span class="info-label">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
            Database Engine:
          </span>
          <span class="info-val highlight" id="db-engine">SQLSERVER</span>
        </li>
        <li class="info-item">
          <span class="info-label">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><rect x="2" y="2" width="20" height="8" rx="2" ry="2"/><rect x="2" y="14" width="20" height="8" rx="2" ry="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/></svg>
            Local Database:
          </span>
          <span class="info-val" id="db-name">-</span>
        </li>
        <li class="info-item">
          <span class="info-label">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2" ry="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
            Server Host:
          </span>
          <span class="info-val" id="db-server">-</span>
        </li>
        <li class="info-item">
          <span class="info-label">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
            Target Studio URL:
          </span>
          <span class="info-val" id="studio-url" style="max-width: 250px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">-</span>
        </li>
      </ul>

      <div class="throughput-wrap">
        <div class="throughput-header">
          <span style="color: var(--text-secondary); display: flex; align-items: center; gap: 6px;">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 14 14"/></svg>
            Batch Throughput
          </span>
          <span class="badge-optimal">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><polyline points="20 6 9 17 4 12"/></svg>
            Optimal
          </span>
        </div>
        <div class="progress-bar-bg">
          <div class="progress-bar-fill" id="progress-fill"></div>
        </div>
      </div>
    </div>

    <!-- Right: Real-Time Operation Feed -->
    <div class="panel-card">
      <div class="panel-header">
        <div class="panel-title">
          <span style="color: #38bdf8; font-family: monospace;">&gt;_</span>
          Real-Time Operation Feed
        </div>
        <div class="toggle-wrap">
          <span>Auto-refreshing</span>
          <label class="switch">
            <input type="checkbox" id="auto-refresh-toggle" checked>
            <span class="slider"></span>
          </label>
        </div>
      </div>
      
      <div class="feed-box" id="log-box">
        <div class="feed-item">
          <span class="feed-time">[Init]</span>
          <span class="feed-badge completed">✔ COMPLETED</span>
          <span class="feed-text">Universal Agent initialized successfully</span>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
let autoRefresh = true;
document.getElementById('auto-refresh-toggle').addEventListener('change', function(e) {
  autoRefresh = e.target.checked;
});

async function updateHUD() {
  if (!autoRefresh) return;
  try {
    const res = await fetch('/api/status');
    if (!res.ok) return;
    const data = await res.json();
    
    const statusText = data.status || 'ONLINE & STREAMING';
    document.getElementById('agent-status').textContent = statusText;
    const pulseDot = document.getElementById('pulse-dot');
    const statusPill = document.getElementById('status-pill');
    
    if (pulseDot && statusPill) {
      if (statusText.includes('ONLINE')) {
        pulseDot.style.background = '#10b981';
        pulseDot.style.boxShadow = '0 0 10px #10b981';
        statusPill.style.color = '#10b981';
        statusPill.style.borderColor = 'rgba(16, 185, 129, 0.4)';
        statusPill.style.background = 'rgba(16, 185, 129, 0.12)';
      } else if (statusText.includes('RECONNECT')) {
        pulseDot.style.background = '#f59e0b';
        pulseDot.style.boxShadow = '0 0 10px #f59e0b';
        statusPill.style.color = '#f59e0b';
        statusPill.style.borderColor = 'rgba(245, 158, 11, 0.4)';
        statusPill.style.background = 'rgba(245, 158, 11, 0.12)';
      } else {
        pulseDot.style.background = '#ef4444';
        pulseDot.style.boxShadow = '0 0 10px #ef4444';
        statusPill.style.color = '#ef4444';
        statusPill.style.borderColor = 'rgba(239, 68, 68, 0.4)';
        statusPill.style.background = 'rgba(239, 68, 68, 0.12)';
      }
    }
    const studioLink = document.getElementById('studio-link');
    if (studioLink && data.studio_url) {
      studioLink.href = data.studio_url;
    }

    document.getElementById('current-table').textContent = data.current_table || 'Idle';
    document.getElementById('current-op').textContent = data.current_operation || 'Ready for tasks';
    document.getElementById('total-rows').textContent = Number(data.total_rows || 0).toLocaleString();
    document.getElementById('transfer-speed').textContent = `${Number(data.speed || 0).toLocaleString()} rows/s`;
    document.getElementById('source-id').textContent = data.source_id || '-';
    document.getElementById('db-engine').textContent = data.engine || 'SQLSERVER';
    document.getElementById('db-name').textContent = data.database || '-';
    document.getElementById('db-server').textContent = data.server || '-';
    document.getElementById('studio-url').textContent = data.studio_url || '-';
    document.getElementById('bandwidth-saved').textContent = data.compression_ratio || '0% saved';

    if (data.logs && data.logs.length) {
      const box = document.getElementById('log-box');
      box.innerHTML = data.logs.map(l => {
        const isOk = l.status === 'completed';
        const isFail = l.status === 'failed';
        const badgeClass = isOk ? 'completed' : isFail ? 'failed' : 'running';
        const badgeText = isOk ? '✔ COMPLETED' : isFail ? '❌ FAILED' : '⏳ RUNNING';
        return `<div class="feed-item">
          <span class="feed-time">[${l.time}]</span>
          <span class="feed-badge ${badgeClass}">${badgeText}</span>
          <span class="feed-text"><strong>${l.op}:</strong> ${l.details || l.status}</span>
        </div>`;
      }).join('');
      box.scrollTop = box.scrollHeight;
    }
  } catch(e) {}
}
setInterval(updateHUD, 1000);
updateHUD();
</script>
</body>
</html>
"""

class AgentDashboardHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_DASHBOARD.encode("utf-8"))
        elif self.path == "/api/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(AGENT_TELEMETRY).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass

class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

def start_dashboard_server(start_port=8585):
    if not 0 <= int(start_port) <= 65535:
        raise ValueError("Dashboard port must be between 0 and 65535")
    ports_to_try = [start_port] + list(range(start_port + 1, min(start_port + 15, 65536))) + [38585, 48585, 58585, 0]
    for p in ports_to_try:
        try:
            server = ReusableTCPServer(("127.0.0.1", p), AgentDashboardHandler)
            assigned_port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            return assigned_port
        except Exception:
            try:
                server = ReusableTCPServer(("localhost", p), AgentDashboardHandler)
                assigned_port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                return assigned_port
            except Exception:
                continue
    return None

def encode_staging_value(value, contract):
    if value is None:
        return None
    if hasattr(value, 'read') and callable(value.read):
        value = value.read()
    if contract.get('strategy') == 'HEX_STRING_TO_BINARY':
        if isinstance(value, (bytes, bytearray, memoryview)):
            return bytes(value).hex()
        if isinstance(value, str) and re.fullmatch(r'(?:[0-9a-fA-F]{2})*', value):
            return value
        raise ValueError('Binary staging value does not match the canonical hex contract')
    if isinstance(value, (date, datetime, time_type)):
        return value.isoformat()
    return str(value)


class UniversalLocalAgent:
    def __init__(
        self,
        source_id: str,
        engine: str,
        server: str,
        port: int | None,
        database: str,
        schema: str | None = None,
        username: str | None = None,
        password: str | None = None,
        connection_string: str | None = None,
        driver: str | None = None,
        trust_cert: bool = True,
    ):
        self.source_id = source_id
        self.engine = normalize_engine(engine)
        self.server = server
        self.port = port or {"SQLSERVER": 1433, "MYSQL": 3306, "POSTGRESQL": 5432, "ORACLE": 1521, "HIVE": 10000}.get(self.engine, 3306)
        self.database = database
        self.configured_database = database
        self.schema = schema or ("public" if self.engine == "POSTGRESQL" else database if self.engine in {"MYSQL", "HIVE"} else "")
        self.username = username
        self.password = password
        self.connection_string = connection_string
        self.driver = driver or "ODBC Driver 18 for SQL Server"
        self.trust_cert = trust_cert
        self.streams: dict[str, list[Any]] = {}

    def connect(self):
        eng = self.engine
        if eng == "SQLSERVER":
            try:
                import pyodbc
            except ImportError:
                raise RuntimeError("pyodbc module missing. Install with: pip install pyodbc")
            return self._connect_sqlserver(pyodbc)

        if eng == "MYSQL":
            try:
                import pymysql
                import pymysql.cursors
            except ImportError:
                raise RuntimeError("pymysql module missing. Install with: pip install pymysql")
            return pymysql.connect(
                host=self.server,
                port=int(self.port or 3306),
                user=self.username or "root",
                password=self.password or "",
                database=self.database,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.Cursor,
                connect_timeout=10,
                autocommit=True,
            )

        if eng == "POSTGRESQL":
            try:
                import psycopg2
            except ImportError:
                raise RuntimeError("psycopg2 module missing. Install with: pip install psycopg2-binary")
            return psycopg2.connect(
                host=self.server,
                port=int(self.port or 5432),
                user=self.username or "postgres",
                password=self.password or "",
                dbname=self.database,
                connect_timeout=10,
            )

        if eng == "ORACLE":
            try:
                import oracledb
            except ImportError:
                raise RuntimeError("oracledb module missing. Install with: pip install oracledb")
            candidates = [self.database] if self.database else []
            for default_candidate in ["freepdb1", "FREE", "orclpdb", "XEPDB1", "ORCL", "XE"]:
                if default_candidate.lower() not in [c.lower() for c in candidates]:
                    candidates.append(default_candidate)
            last_err = None
            for cand in candidates:
                if not cand:
                    continue
                try:
                    dsn = oracledb.makedsn(self.server, int(self.port or 1521), service_name=cand)
                    conn = oracledb.connect(user=self.username, password=self.password or "", dsn=dsn)
                    if cand != self.database:
                        print(f"[Oracle] Service '{self.database}' not registered with listener; auto-connected via '{cand}'.")
                        self.database = cand
                    return conn
                except Exception as e:
                    last_err = e
                    try:
                        dsn = oracledb.makedsn(self.server, int(self.port or 1521), sid=cand)
                        conn = oracledb.connect(user=self.username, password=self.password or "", dsn=dsn)
                        if cand != self.database:
                            print(f"[Oracle] SID '{self.database}' not registered with listener; auto-connected via SID '{cand}'.")
                            self.database = cand
                        return conn
                    except Exception as e_sid:
                        last_err = e_sid
                        continue
            raise last_err

        if eng == "HIVE":
            try:
                from pyhive import hive
            except ImportError:
                raise RuntimeError("pyhive module missing. Install with: pip install pyhive thrift pure-sasl thrift_sasl")
            auth_mode = "CUSTOM" if self.password else "NONE"
            kwargs = {
                "host": self.server,
                "port": int(self.port or 10000),
                "database": self.database or "default",
                "username": self.username or "hive",
                "auth": auth_mode,
            }
            if self.password:
                kwargs["password"] = self.password
            return hive.connect(**kwargs)

        raise ValueError(f"Unsupported database engine: {eng}")

    def _connect_sqlserver(self, pyodbc):
        cs = self.connection_string
        if not cs:
            credentials = "Trusted_Connection=yes;"
            if self.username:
                credentials = f"UID={odbc_value(self.username)};PWD={odbc_value(self.password or '')};"
            clean_driver = self.driver.strip("\"'{}")
            port_str = f",{self.port}" if self.port and "\\" not in self.server else ""
            cs = (f"DRIVER={odbc_value(clean_driver)};SERVER={odbc_value(self.server + port_str)};"
                  f"DATABASE={odbc_value(self.database)};{credentials}Encrypt=yes;"
                  f"TrustServerCertificate={'yes' if self.trust_cert else 'no'};")
            self.connection_string = cs

        try:
            conn = pyodbc.connect(cs, timeout=10, autocommit=True)
            conn.timeout = 60
            return conn
        except pyodbc.Error as exc:
            err_str = str(exc)
            if "IM002" in err_str:
                installed = [d for d in pyodbc.drivers() if "SQL Server" in d]
                for alt in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "SQL Server"]:
                    if alt in installed and alt not in cs:
                        alt_cs = re.sub(r"DRIVER=\{[^}]+\}", lambda _, a=alt: f"DRIVER={{{a}}}", cs)
                        try:
                            conn = pyodbc.connect(alt_cs, timeout=10, autocommit=True)
                            conn.timeout = 60
                            self.connection_string = alt_cs
                            return conn
                        except Exception:
                            continue
            if any(k in err_str for k in ("08001", "HYT00", "network-related", "not accessible", "server is not found")):
                if self.server.lower() in ("localhost", "127.0.0.1", ".", "localhost:1433"):
                    for candidate in [r"localhost\SQLEXPRESS", r".\SQLEXPRESS"]:
                        alt_cs = re.sub(r"SERVER=\{?[^;}]+\}?", lambda _, c=candidate: f"SERVER={{{c}}}", cs)
                        try:
                            conn = pyodbc.connect(alt_cs, timeout=10, autocommit=True)
                            conn.timeout = 60
                            self.connection_string = alt_cs
                            self.server = candidate
                            return conn
                        except Exception:
                            continue
            raise

    def cleanup(self, all_streams: bool = False):
        timeout = int(os.environ.get("CONNECTOR_STREAM_TIMEOUT_SECONDS", "3600"))
        for key, item in list(self.streams.items()):
            if all_streams or time.monotonic() - item[2] > timeout:
                try:
                    item[0].close()
                finally:
                    self.streams.pop(key, None)

    def handle(self, task: dict[str, Any]) -> dict[str, Any]:
        op = task["operation"]
        data = task.get("payload", {})
        if op == "preflight":
            # Prerequisites & Readiness Agent: runs against the task's own (draft) connection details.
            return run_agent_preflight(task)
        if op not in {"test", "discover", "count", "open", "fetch", "close", "stage_and_upload"}:
            raise ValueError("Unsupported operation")
        configured_db = getattr(self, "configured_database", self.database)
        db_match = (
            not task.get("database")
            or task["database"].casefold() == self.database.casefold()
            or task["database"].casefold() == (configured_db or "").casefold()
            or (self.engine == "ORACLE")
        )
        def _server_matches(task_s, local_s):
            if not task_s or not local_s:
                return True
            ts, ls = task_s.casefold().strip(), local_s.casefold().strip()
            if ts == ls:
                return True
            local_aliases = {"localhost", "127.0.0.1", ".", "(local)"}
            if ts in local_aliases and (ls in local_aliases or any(ls.startswith(a + "\\") for a in local_aliases)):
                return True
            if ls in local_aliases and (ts in local_aliases or any(ts.startswith(a + "\\") for a in local_aliases)):
                return True
            return False

        if (task.get("source_id") != self.source_id
                or not _server_matches(task.get("server"), self.server)
                or not db_match
                or (task.get("engine") and normalize_engine(task["engine"]) != self.engine)):
            raise ValueError("Connector source identity mismatch; reconfigure the agent explicitly")
        self.cleanup()

        # Dynamically adapt to target engine and port if specified in task from Studio
        if task.get("engine"):
            task_engine = normalize_engine(task["engine"])
            if task_engine != self.engine:
                self.engine = task_engine
                if not self.port or self.port in {1433, 3306, 5432, 1521, 10000}:
                    self.port = int(task.get("port") or {"SQLSERVER": 1433, "MYSQL": 3306, "POSTGRESQL": 5432, "ORACLE": 1521, "HIVE": 10000}.get(self.engine, 5432))
        if task.get("schema") and not self.schema:
            self.schema = task["schema"]

        # Operation 1: TEST CONNECTION
        if op == "test":
            conn = self.connect()
            try:
                if self.engine == "SQLSERVER":
                    cur = conn.cursor()
                    cur.execute("SELECT DB_NAME(), SUSER_SNAME(), @@VERSION")
                    row = cur.fetchone()
                    return {"ok": True, "engine": "SQLSERVER", "database": row[0], "user": row[1], "product_version": row[2]}
                elif self.engine == "MYSQL":
                    cur = conn.cursor()
                    cur.execute("SELECT DATABASE(), CURRENT_USER(), VERSION()")
                    row = cur.fetchone()
                    return {"ok": True, "engine": "MYSQL", "database": row[0], "user": row[1], "product_version": row[2]}
                elif self.engine == "POSTGRESQL":
                    cur = conn.cursor()
                    cur.execute("SELECT current_database(), current_user, version()")
                    row = cur.fetchone()
                    return {"ok": True, "engine": "POSTGRESQL", "database": row[0], "user": row[1], "product_version": row[2]}
                elif self.engine == "ORACLE":
                    cur = conn.cursor()
                    cur.execute("SELECT SYS_CONTEXT('USERENV','DB_NAME'), USER FROM dual")
                    row = cur.fetchone()
                    return {"ok": True, "engine": "ORACLE", "database": row[0], "user": row[1], "product_version": "Oracle"}
                elif self.engine == "HIVE":
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT current_database(), version()")
                        row = cur.fetchone()
                        db_n = row[0] if row else (self.database or "default")
                        ver = row[1] if row and len(row) > 1 else "HiveServer2"
                    except Exception:
                        cur.execute("SELECT 1")
                        cur.fetchone()
                        db_n = self.database or "default"
                        ver = "HiveServer2"
                    return {"ok": True, "engine": "HIVE", "database": db_n, "user": self.username or "hive", "product_version": f"Apache Hive {ver}"}
            finally:
                conn.close()

        # Operation 2: DISCOVER CATALOG
        if op == "discover":
            return self.discover_catalog()

        # Operation 3: COUNT ROWS
        if op == "count":
            schema = data.get("schema") or self.schema
            table = data.get("table")
            table_sql = qualified_table(schema, table, self.engine)
            conn = self.connect()
            try:
                cur = conn.cursor()
                count_sql = f"SELECT COUNT(*) FROM {table_sql}"
                cur.execute(count_sql)
                row = cur.fetchone()
                return {"count": int(row[0]) if row else 0}
            finally:
                conn.close()

        # Operation 4: OPEN STREAM
        if op == "open":
            schema = data.get("schema") or self.schema
            table = data.get("table")
            table_key = f"{schema}.{table}"
            # Smart eviction of old stream on same table
            for existing_id, existing_item in list(self.streams.items()):
                if len(existing_item) > 4 and existing_item[4] == table_key:
                    try:
                        existing_item[0].close()
                    finally:
                        self.streams.pop(existing_id, None)

            if len(self.streams) >= 32:
                raise ValueError("Connector stream capacity reached")

            conn = self.connect()
            try:
                cur = conn.cursor()
                requested = data.get("columns") or ["*"]
                if self.engine == "SQLSERVER":
                    cur.execute("""SELECT c.name, t.name, c.precision, c.scale
                        FROM sys.columns c JOIN sys.objects o ON o.object_id=c.object_id
                        JOIN sys.schemas s ON s.schema_id=o.schema_id
                        JOIN sys.types t ON t.user_type_id=c.user_type_id
                        WHERE s.name=? AND o.name=? ORDER BY c.column_id""", schema, table)
                    available = {str(row[0]).casefold() for row in cur.fetchall()}
                    if requested != ["*"] and any(str(name).casefold() not in available for name in requested):
                        raise ValueError("Source columns changed; rediscover before extracting")
                proj = ",".join(quote_identifier(c, self.engine) for c in requested) if requested != ["*"] else "*"
                limit = data.get("max_rows")
                table_sql = qualified_table(schema, table, self.engine)

                wm_col = data.get("watermark_column")
                wm_val = data.get("watermark_value")

                where_clause = ""
                order_clause = ""
                params = []

                if wm_col:
                    wm_ident = quote_identifier(wm_col, self.engine)
                    order_clause = f" ORDER BY {wm_ident} ASC"
                    if wm_val is not None and str(wm_val).strip():
                        if self.engine == "SQLSERVER":
                            where_clause = f" WHERE {wm_ident} > ?"
                            params.append(wm_val)
                        elif self.engine in {"MYSQL", "POSTGRESQL", "HIVE"}:
                            where_clause = f" WHERE {wm_ident} > %s"
                            params.append(wm_val)
                        elif self.engine == "ORACLE":
                            where_clause = f" WHERE {wm_ident} > :wm"
                            params.append(wm_val)

                if self.engine == "SQLSERVER":
                    top = f"TOP ({int(limit)}) " if limit else ""
                    sql = f"SELECT {top}{proj} FROM {table_sql}{where_clause}{order_clause}"
                elif self.engine in {"MYSQL", "POSTGRESQL", "HIVE"}:
                    lim = f" LIMIT {int(limit)}" if limit else ""
                    sql = f"SELECT {proj} FROM {table_sql}{where_clause}{order_clause}{lim}"
                elif self.engine == "ORACLE":
                    lim = f" FETCH FIRST {int(limit)} ROWS ONLY" if limit else ""
                    sql = f"SELECT {proj} FROM {table_sql}{where_clause}{order_clause}{lim}"
                else:
                    sql = f"SELECT {proj} FROM {table_sql}{where_clause}{order_clause}"

                if params:
                    cur.execute(sql, params)
                else:
                    cur.execute(sql)
                stream_id = secrets.token_hex(24)
                self.streams[stream_id] = [conn, cur, time.monotonic(), None, table_key]
                conn = None  # Handed off to streams
                return {"stream_id": stream_id}
            finally:
                if conn is not None:
                    conn.close()

        # Operation 5: FETCH BATCH
        if op == "fetch":
            stream = self.streams.get(data.get("stream_id"))
            if not stream:
                raise ValueError("Source stream expired; restart operation")
            stream[2] = time.monotonic()
            size = min(max(int(data.get("size", 20000)), 1), 20000)
            rows, byte_count = [], 0
            for _ in range(size):
                row = stream[3] if stream[3] is not None else stream[1].fetchone()
                stream[3] = None
                if row is None:
                    break
                encoded = [encode_value(v) for v in row]
                length = len(json.dumps(encoded, allow_nan=False).encode())
                if length > 3 * 1024 * 1024:
                    raise ValueError("Source row exceeds connector 3 MiB row limit")
                if rows and byte_count + length > 3 * 1024 * 1024:
                    stream[3] = row
                    break
                rows.append(encoded)
                byte_count += length
            return {"rows": rows}

        # Operation 6: DIRECT STAGE AND UPLOAD TO DATABRICKS VOLUME
        if op == "stage_and_upload":
            import pyarrow as pa
            import pyarrow.parquet as pq
            from urllib.parse import quote
            import httpx

            schema = data.get("source_schema") or self.schema
            table = data.get("table")
            columns = data.get("columns") or ["*"]
            max_rows = data.get("max_rows")
            contracts = {item["column"]: item for item in data.get("transport_contract", [])}
            if set(contracts) != set(columns) or columns == ["*"]:
                raise ValueError("Bulk staging requires an exact versioned transport contract; update Studio and agent together")
            target_volume_file = data.get("target_volume_file")
            databricks_host = data.get("databricks_host")
            databricks_token = data.get("databricks_token")

            if not (target_volume_file and databricks_host and databricks_token):
                raise ValueError("Missing direct staging parameters: target_volume_file, databricks_host, or databricks_token")

            table_sql = qualified_table(schema, table, self.engine)
            proj = ",".join(quote_identifier(c, self.engine) for c in columns) if columns != ["*"] else "*"

            if self.engine == "SQLSERVER":
                top = f"TOP ({int(max_rows)}) " if max_rows else ""
                sql = f"SELECT {top}{proj} FROM {table_sql}"
            elif self.engine in {"MYSQL", "POSTGRESQL", "HIVE"}:
                lim = f" LIMIT {int(max_rows)}" if max_rows else ""
                sql = f"SELECT {proj} FROM {table_sql}{lim}"
            elif self.engine == "ORACLE":
                lim = f" FETCH FIRST {int(max_rows)} ROWS ONLY" if max_rows else ""
                sql = f"SELECT {proj} FROM {table_sql}{lim}"
            else:
                sql = f"SELECT {proj} FROM {table_sql}"

            handle = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
            local_parquet_path = handle.name
            handle.close()

            count = 0
            file_size = 0
            conn = self.connect()
            try:
                cur = conn.cursor()
                cur.execute(sql)
                col_names = [desc[0] for desc in cur.description]
                arrow_schema = pa.schema([(c, pa.string()) for c in col_names])

                with pq.ParquetWriter(local_parquet_path, arrow_schema, compression="snappy") as writer:
                    while True:
                        rows = cur.fetchmany(50000)
                        if not rows:
                            break
                        data_dict = {
                            col_names[idx]: [encode_staging_value(r[idx], contracts[col_names[idx]]) for r in rows]
                            for idx in range(len(col_names))
                        }
                        writer.write_table(pa.Table.from_pydict(data_dict, schema=arrow_schema))
                        count += len(rows)

                file_size = os.path.getsize(local_parquet_path)
                if file_size > 5 * 1024 ** 3:
                    raise ValueError("Staging file exceeds 5 GiB; partition the source load")
                upload_url = f"https://{databricks_host}/api/2.0/fs/files{quote(target_volume_file, safe='/')}"
                headers = {
                    "Authorization": f"Bearer {databricks_token}",
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(file_size),
                }

                with httpx.Client(timeout=httpx.Timeout(900, connect=30), follow_redirects=False, verify=get_safe_verify()) as upload_client:
                    with open(local_parquet_path, "rb") as f_stream:
                        resp = upload_client.put(upload_url, headers=headers, content=f_stream)
                    if resp.status_code >= 300:
                        raise RuntimeError(f"Databricks Volume upload failed (HTTP {resp.status_code}): {resp.text}")

                return {
                    "ok": True,
                    "row_count": count,
                    "volume_path": target_volume_file,
                    "file_size_bytes": file_size,
                    "manifest": {
                        "table": table,
                        "row_count": count,
                        "volume_path": target_volume_file,
                        "file_size": file_size,
                    }
                }
            finally:
                conn.close()
                if os.path.exists(local_parquet_path):
                    try:
                        os.unlink(local_parquet_path)
                    except OSError:
                        pass

        # Operation 7: CLOSE STREAM
        if op == "close":
            item = self.streams.pop(data.get("stream_id"), None)
            if item:
                item[0].close()
            return {"closed": True}

        raise ValueError(f"Unsupported connector operation: {op}")

    def discover_catalog(self) -> dict[str, Any]:
        eng = self.engine
        conn = self.connect()
        try:
            cur = conn.cursor()
            if eng == "SQLSERVER":
                cur.execute(SQLSERVER_DISCOVERY)
                objs = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                cur.execute(SQLSERVER_COLUMNS)
                cols = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                cur.execute(SQLSERVER_KEYS)
                keys = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                cur.execute(SQLSERVER_STATS)
                stats = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                return self._build_canonical(self.database, objs, cols, keys, stats)

            elif eng == "MYSQL":
                cur.execute(
                    """SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name,
                       CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
                       FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME""",
                    (self.database,),
                )
                objs = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name, COLUMN_NAME AS column_name,
                       ORDINAL_POSITION AS ordinal, DATA_TYPE AS data_type, CHARACTER_MAXIMUM_LENGTH AS max_length,
                       NUMERIC_PRECISION AS `precision`, NUMERIC_SCALE AS `scale`, IS_NULLABLE AS is_nullable,
                       COLUMN_DEFAULT AS column_default, COLUMN_KEY AS column_key, EXTRA AS extra
                       FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME, ORDINAL_POSITION""",
                    (self.database,),
                )
                cols = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS object_name, CONSTRAINT_NAME AS constraint_name,
                       'PRIMARY KEY' AS constraint_type, COLUMN_NAME AS column_name, ORDINAL_POSITION AS ordinal
                       FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND CONSTRAINT_NAME='PRIMARY'""",
                    (self.database,),
                )
                keys = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                return self._build_canonical(self.database, objs, cols, keys, [])

            elif eng == "POSTGRESQL":
                schema = self.schema or "public"
                cur.execute(
                    """SELECT table_schema AS schema_name, table_name AS object_name,
                       CASE table_type WHEN 'BASE TABLE' THEN 'TABLE' ELSE 'VIEW' END AS object_type
                       FROM information_schema.tables WHERE table_schema=%s ORDER BY table_name""",
                    (schema,),
                )
                objs = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT table_schema AS schema_name, table_name AS object_name, column_name,
                       ordinal_position AS ordinal, data_type, character_maximum_length AS max_length,
                       numeric_precision AS "precision", numeric_scale AS "scale", is_nullable, column_default
                       FROM information_schema.columns WHERE table_schema=%s ORDER BY table_name, ordinal_position""",
                    (schema,),
                )
                cols = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT tc.table_schema AS schema_name, tc.table_name AS object_name, tc.constraint_name AS constraint_name,
                       tc.constraint_type AS constraint_type, kcu.column_name AS column_name, kcu.ordinal_position AS ordinal
                       FROM information_schema.table_constraints tc
                       JOIN information_schema.key_column_usage kcu
                         ON tc.constraint_name=kcu.constraint_name AND tc.table_schema=kcu.table_schema
                       WHERE tc.table_schema=%s AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE')""",
                    (schema,),
                )
                keys = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                return self._build_canonical(self.database, objs, cols, keys, [])

            elif eng == "ORACLE":
                schema = (self.schema or self.username or "").upper()
                cur.execute(
                    """SELECT OWNER AS schema_name, TABLE_NAME AS object_name, 'TABLE' AS object_type
                       FROM ALL_TABLES WHERE OWNER=:schema
                       UNION ALL
                       SELECT OWNER, VIEW_NAME, 'VIEW' FROM ALL_VIEWS WHERE OWNER=:schema ORDER BY 2""",
                    {"schema": schema},
                )
                objs = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT OWNER AS schema_name, TABLE_NAME AS object_name, COLUMN_NAME AS column_name,
                       COLUMN_ID AS ordinal, DATA_TYPE AS data_type, DATA_LENGTH AS max_length,
                       DATA_PRECISION AS "precision", DATA_SCALE AS "scale", NULLABLE AS is_nullable,
                       DATA_DEFAULT AS column_default
                       FROM ALL_TAB_COLUMNS WHERE OWNER=:schema ORDER BY TABLE_NAME, COLUMN_ID""",
                    {"schema": schema},
                )
                cols = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]

                cur.execute(
                    """SELECT c.OWNER AS schema_name, c.TABLE_NAME AS object_name, c.CONSTRAINT_NAME AS constraint_name,
                       CASE c.CONSTRAINT_TYPE WHEN 'P' THEN 'PRIMARY KEY' ELSE 'UNIQUE' END AS constraint_type,
                       cc.COLUMN_NAME AS column_name, cc.POSITION AS ordinal
                       FROM ALL_CONSTRAINTS c
                       JOIN ALL_CONS_COLUMNS cc ON c.OWNER=cc.OWNER AND c.CONSTRAINT_NAME=cc.CONSTRAINT_NAME
                       WHERE c.OWNER=:schema AND c.CONSTRAINT_TYPE IN ('P','U')""",
                    {"schema": schema},
                )
                keys = [dict(zip([d[0].lower() for d in cur.description], r)) for r in cur.fetchall()]
                return self._build_canonical(self.database, objs, cols, keys, [])

            elif eng == "HIVE":
                import re as _re
                db_name = (self.database or "default").strip()
                objs = []
                cols = []
                views = set()
                try:
                    cur.execute(f"SHOW VIEWS IN {quote_identifier(db_name, 'HIVE')}")
                    views = {str(r[0]).strip().lower() for r in cur.fetchall() if r and r[0]}
                except Exception:
                    views = set()
                cur.execute(f"SHOW TABLES IN {quote_identifier(db_name, 'HIVE')}")
                table_names = [str(r[0]).strip() for r in cur.fetchall() if r and r[0]]
                for tbl in table_names:
                    objs.append({
                        "schema_name": db_name,
                        "object_name": tbl,
                        "object_type": "VIEW" if tbl.lower() in views else "TABLE",
                    })
                    cur.execute(f"DESCRIBE {qualified_table(db_name, tbl, 'HIVE')}")
                    ordinal = 0
                    for row in cur.fetchall():
                        col_name = str(row[0] or "").strip() if len(row) > 0 else ""
                        raw_type = str(row[1] or "").strip() if len(row) > 1 else ""
                        if not col_name or col_name.startswith("#"):
                            if col_name.startswith("# Partition"):
                                break
                            continue
                        ordinal += 1
                        precision = None
                        scale = None
                        m_dec = _re.match(r"^(?:decimal|numeric)\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)$", raw_type.lower())
                        if m_dec:
                            precision = int(m_dec.group(1))
                            scale = int(m_dec.group(2))
                        cols.append({
                            "schema_name": db_name,
                            "object_name": tbl,
                            "column_name": col_name,
                            "ordinal": ordinal,
                            "data_type": raw_type,
                            "max_length": None,
                            "precision": precision,
                            "scale": scale,
                            "is_nullable": "YES",
                            "column_default": None,
                        })
                return self._build_canonical(db_name, objs, cols, [], [])

        finally:
            conn.close()

    def _build_canonical(self, database: str, objs: list[dict], cols: list[dict], keys: list[dict], stats: list[dict]) -> dict[str, Any]:
        by_object: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for column in cols:
            key = (str(column["schema_name"]), str(column["object_name"]))
            data_type = str(column.get("data_type") or column.get("declared_data_type") or "").lower()
            if self.engine in {"POSTGRESQL", "MYSQL", "ORACLE", "HIVE"} and data_type.startswith("timestamp"):
                data_type = "datetime"
            default = column.get("column_default") or column.get("default_definition")
            extra_val = str(column.get("extra") or "").lower()
            is_ident = bool(column.get("is_identity")) or "auto_increment" in extra_val or "nextval" in str(default or "").lower()
            by_object.setdefault(key, []).append({
                "name": str(column["column_name"]),
                "ordinal": int(column.get("ordinal") or column.get("column_id") or 0),
                "type": data_type,
                "declared_type": data_type,
                "system_type": data_type,
                "max_length": column.get("max_length"),
                "precision": column.get("precision"),
                "scale": column.get("scale"),
                "nullable": str(column.get("is_nullable", "YES")).upper() in {"YES", "Y", "TRUE", "1"},
                "identity": is_ident,
                "computed": bool(column.get("is_computed")),
                "default": None if default is None else str(default),
            })

        grouped: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        for item in keys:
            k = (str(item["schema_name"]), str(item["object_name"]))
            name = str(item["constraint_name"])
            target = grouped.setdefault(k, {}).setdefault(name, {
                "name": name,
                "type": "PRIMARY_KEY" if str(item.get("constraint_type", "")).upper().startswith("P") else "UNIQUE",
                "columns": [],
            })
            target["columns"].append(str(item["column_name"]))

        stats_by = {(r["schema_name"], r["object_name"]): int(r.get("approx_row_count") or 0) for r in stats}

        return {
            "database": database,
            "objects": [{
                "database": database,
                "schema": str(obj["schema_name"]),
                "name": str(obj["object_name"]),
                "type": str(obj["object_type"]).upper(),
                "definition": obj.get("definition") or "",
                "columns": by_object.get((str(obj["schema_name"]), str(obj["object_name"])), []),
                "dependencies": [],
                "parameters": [],
                "constraints": list(grouped.get((str(obj["schema_name"]), str(obj["object_name"])), {}).values()),
                "approx_row_count": stats_by.get((str(obj["schema_name"]), str(obj["object_name"]))),
            } for obj in objs]
        }


# ===========================================================================
# Prerequisites & Readiness Agent: PREFLIGHT_CHECK tasks (run on the client machine)
# Keep the check vocabulary in sync with backend/app/services/source_adapters.py.
# ===========================================================================
AGENT_DB_ENGINES = {"SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE"}
PREFLIGHT_ORDER = ("network", "data", "permissions", "sample")
PREFLIGHT_TITLES = {
    "network": "Apps & Network Reachability",
    "data": "Data & Objects Present",
    "permissions": "Auth & Read Permissions",
    "sample": "Dry-Run Sample Read",
}
PREFLIGHT_PHASE = {"network": "A", "data": "B", "permissions": "B", "sample": "B"}
PREFLIGHT_DEFAULT_PORTS = {"SQLSERVER": 1433, "POSTGRESQL": 5432, "MYSQL": 3306, "ORACLE": 1521, "HIVE": 10000, "BIGQUERY": 443}
PREFLIGHT_NETWORK_HINTS = {
    "SQLSERVER": "Start the SQL Server service and enable TCP/IP on port {port} (SQL Server Configuration Manager).",
    "POSTGRESQL": "Start PostgreSQL and make sure it listens on port {port} (listen_addresses / pg_hba.conf).",
    "MYSQL": "Start MySQL and make sure it listens on port {port} (bind-address).",
    "ORACLE": "Start the Oracle listener (lsnrctl start) and confirm port {port} is reachable.",
    "HIVE": "Start HiveServer2 (e.g. `docker start hive4`) and confirm Thrift port {port} is published.",
    "BIGQUERY": "Allow outbound HTTPS to bigquery.googleapis.com:443 from this machine.",
}
PREFLIGHT_PERMISSION_HINTS = {
    "SQLSERVER": "Grant the login db_datareader and VIEW DEFINITION on the target database (or use Windows Auth).",
    "POSTGRESQL": "Grant CONNECT on the database, USAGE on the schema and SELECT on its tables to this role.",
    "MYSQL": "Grant SELECT and SHOW VIEW on the target database to this user.",
    "ORACLE": "Grant CREATE SESSION and SELECT on the target schema tables (and ALL_TAB_COLUMNS) to this user.",
    "HIVE": "Match the HiveServer2 auth mode (leave the password blank for NONE / NOSASL; default user: hive).",
}
PREFLIGHT_DATA_HINTS = {
    "SQLSERVER": "Select a database that contains tables/views (pick one from the detected list).",
    "POSTGRESQL": "Check the Database Name and Target Schema (default: public) and make sure it contains tables.",
    "MYSQL": "Select a database that contains tables (pick one from the detected list).",
    "ORACLE": "Check the Service Name and Schema / Owner and make sure the schema owns tables.",
    "HIVE": "Create/load tables in the Hive database (Parquet, ORC or delimited Text/CSV).",
}
_PF_SECRET_KEYS = re.compile(r"^(password|passwd|pwd|secret|client_secret|token|access_token|refresh_token|id_token|private_key|private_key_id|credentials?|credential_upload|api_key|secret_access_key|aws_secret_access_key)$", re.I)


def _pf_item(cid: str, status: str, detail: str, hint: str | None = None) -> dict[str, Any]:
    return {"id": cid, "phase": PREFLIGHT_PHASE[cid], "title": PREFLIGHT_TITLES[cid], "status": status,
            "detail": str(detail)[:500], "fix_hint": hint}


def _pf_scrub(value: Any, secrets_list: list[str]) -> Any:
    known = [s for s in secrets_list if s and len(s) >= 4]
    if isinstance(value, dict):
        return {k: _pf_scrub(v, secrets_list) for k, v in value.items() if not _PF_SECRET_KEYS.search(str(k))}
    if isinstance(value, list):
        return [_pf_scrub(v, secrets_list) for v in value]
    if isinstance(value, str):
        for s in known:
            value = value.replace(s, "********")
        return re.sub(r"(?i)(pwd|password)=([^;\s]+)", r"\1=********", value)
    return value


def _pf_hint(engine: str, cid: str, error: Exception | str, port: Any) -> str:
    text = str(error).lower()
    net = PREFLIGHT_NETWORK_HINTS.get(engine, "Check host and port.").format(port=port)
    if any(k in text for k in ("module missing", "no module named", "im002", "data source name not found")):
        return f"A client driver is missing on this machine: {str(error)[:160]}"
    if any(k in text for k in ("timed out", "timeout", "refused", "could not connect", "unreachable", "08001", "hyt00",
                               "network-related", "ora-12541", "getaddrinfo", "no route", "errno 111", "10061")):
        return net
    if any(k in text for k in ("password authentication failed", "login failed", "access denied for user", "ora-01017",
                               "authentication failed", "invalid username")):
        return "The credentials were rejected. Re-enter the username and password, then click Re-Check."
    if any(k in text for k in ("does not exist", "unknown database", "cannot open database", "ora-12514", "ora-12505", "not found")):
        return "The database / schema was not found. Pick one of the detected databases or correct the name, then click Re-Check."
    if any(k in text for k in ("permission", "denied", "insufficient privileges", "ora-01031", "ora-00942")):
        return PREFLIGHT_PERMISSION_HINTS.get(engine, "Grant read permissions and click Re-Check.")
    if cid == "network":
        return net
    if cid == "data":
        return PREFLIGHT_DATA_HINTS.get(engine, "Make sure the target contains at least one table.")
    return PREFLIGHT_PERMISSION_HINTS.get(engine, "Check credentials and read permissions, then click Re-Check.")


def _pf_port_open(host: str, port: int, timeout: float = 4.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, ""
    except OSError as exc:
        return False, str(exc)


def _pf_home() -> Path:
    return Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())


def _pf_gcloud_adc() -> Path | None:
    candidates = []
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        candidates.append(Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]))
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "gcloud" / "application_default_credentials.json")
    candidates.append(_pf_home() / ".config" / "gcloud" / "application_default_credentials.json")
    return next((p for p in candidates if p.is_file()), None)


def detect_local_config(engine: str) -> dict[str, Any] | None:
    """Consent-first discovery: returns only non-secret auto-fill fields (mirrors backend source_preflight)."""
    import configparser

    engine = normalize_engine(engine)
    home = _pf_home()
    try:
        if engine == "BIGQUERY":
            path = _pf_gcloud_adc()
            if not path:
                return None
            info = json.loads(path.read_text(encoding="utf-8"))
            fields = {}
            if info.get("quota_project_id") or info.get("project_id"):
                fields["database_name"] = info.get("quota_project_id") or info.get("project_id")
            if info.get("client_email"):
                fields["username"] = info["client_email"]
            return {"engine": engine, "source_file": path.name, "kind": "gcloud ADC", "fields": fields, "credential_available": True,
                    "message": f"Local configuration detected for BigQuery ({path.name}) on the agent machine. Allow Migration AI Studio to import it (encrypted) and auto-fill the GCP Project ID?"}
        if engine == "ORACLE":
            for d in filter(None, [os.environ.get("TNS_ADMIN"),
                                   str(Path(os.environ["ORACLE_HOME"]) / "network" / "admin") if os.environ.get("ORACLE_HOME") else None]):
                tns = Path(d) / "tnsnames.ora"
                if not tns.is_file():
                    continue
                text = tns.read_text(encoding="utf-8", errors="ignore")
                fields: dict[str, Any] = {}
                for pattern, key in ((r"HOST\s*=\s*([^\s)]+)", "server_name"), (r"PORT\s*=\s*(\d+)", "port"),
                                     (r"SERVICE_NAME\s*=\s*([^\s)]+)", "service_name"), (r"\bSID\s*=\s*([^\s)]+)", "sid")):
                    m = re.search(pattern, text, re.I)
                    if m:
                        fields[key] = int(m.group(1)) if key == "port" else m.group(1)
                if fields:
                    fields["oracle_connection_type"] = "SID" if "sid" in fields and "service_name" not in fields else "SERVICE"
                    return {"engine": engine, "source_file": "tnsnames.ora", "kind": "Oracle Net config", "fields": fields,
                            "credential_available": (Path(d) / "cwallet.sso").is_file(),
                            "message": "Local configuration detected for Oracle (tnsnames.ora). Allow Migration AI Studio to auto-fill Host, Port and Service Name?"}
            return None
        if engine == "POSTGRESQL":
            pgpass = Path(os.environ.get("PGPASSFILE") or ((Path(os.environ.get("APPDATA", "")) / "postgresql" / "pgpass.conf") if os.name == "nt" else home / ".pgpass"))
            if pgpass.is_file():
                for line in pgpass.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.split(":")
                    if line.strip() and not line.startswith("#") and len(parts) >= 5:
                        fields = {"server_name": parts[0] if parts[0] != "*" else "localhost"}
                        if parts[1].isdigit():
                            fields["port"] = int(parts[1])
                        if parts[2] not in ("*", ""):
                            fields["database_name"] = parts[2]
                        if parts[3] not in ("*", ""):
                            fields["username"] = parts[3]
                        return {"engine": engine, "source_file": pgpass.name, "kind": "PostgreSQL password file", "fields": fields,
                                "credential_available": True,
                                "message": f"Local configuration detected for PostgreSQL ({pgpass.name}). Allow Migration AI Studio to auto-fill Host, Port, Database and Username?"}
        if engine == "MYSQL":
            cnf = home / ".my.cnf"
            if cnf.is_file():
                parser = configparser.ConfigParser(allow_no_value=True, strict=False)
                parser.read(cnf)
                if parser.has_section("client"):
                    fields = {}
                    if parser.get("client", "host", fallback=None):
                        fields["server_name"] = parser.get("client", "host")
                    if (parser.get("client", "port", fallback="") or "").isdigit():
                        fields["port"] = int(parser.get("client", "port"))
                    if parser.get("client", "user", fallback=None):
                        fields["username"] = parser.get("client", "user")
                    if fields:
                        return {"engine": engine, "source_file": cnf.name, "kind": "MySQL option file", "fields": fields,
                                "credential_available": False,
                                "message": "Local configuration detected for MySQL (.my.cnf). Allow Migration AI Studio to auto-fill Host, Port and User?"}
        port = PREFLIGHT_DEFAULT_PORTS.get(engine)
        if engine in AGENT_DB_ENGINES and port and _pf_port_open("127.0.0.1", port, 0.6)[0]:
            fields = {"server_name": "localhost", "port": port}
            if engine == "SQLSERVER":
                fields["auth_mode"] = "WINDOWS"
            if engine == "HIVE":
                fields.update({"username": "hive", "auth_mode": "NONE"})
            return {"engine": engine, "source_file": f"localhost:{port}", "kind": "Running local instance", "fields": fields,
                    "credential_available": engine in {"SQLSERVER", "HIVE"},
                    "message": f"A {engine.title()} server is listening on localhost:{port} on the agent machine. Allow Migration AI Studio to auto-fill the connection and discover databases?"}
    except Exception:
        return None
    return None


def _pf_agent(conn: dict[str, Any], source_id: str, database: str | None = None) -> "UniversalLocalAgent":
    options = conn.get("options") or {}
    engine = normalize_engine(conn.get("engine"))
    db_name = conn.get("database") if database is None else database
    if engine == "ORACLE" and database is None:
        db_name = options.get("service_name") or options.get("sid") or db_name
    return UniversalLocalAgent(
        source_id=source_id, engine=engine, server=str(conn.get("server") or "localhost"),
        port=int(conn["port"]) if str(conn.get("port") or "").isdigit() else None, database=db_name or "",
        schema=conn.get("schema"), username=conn.get("username") or None, password=conn.get("password") or None,
        driver=options.get("driver"), trust_cert=True,
    )


def _pf_rows(agent: "UniversalLocalAgent", sql: str, params: tuple | dict | None = None) -> list[tuple]:
    conn = agent.connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params) if params else cur.execute(sql)
        return [tuple(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _pf_tables(agent: "UniversalLocalAgent") -> list[tuple[str, str]]:
    eng = agent.engine
    if eng == "SQLSERVER":
        return [(str(r[0]), str(r[1])) for r in _pf_rows(agent, "SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES ORDER BY CASE TABLE_TYPE WHEN 'BASE TABLE' THEN 0 ELSE 1 END, TABLE_SCHEMA, TABLE_NAME")]
    if eng == "MYSQL":
        return [(str(r[0]), str(r[1])) for r in _pf_rows(agent, "SELECT TABLE_SCHEMA, TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME", (agent.database,))]
    if eng == "POSTGRESQL":
        return [(str(r[0]), str(r[1])) for r in _pf_rows(agent, "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema=%s ORDER BY table_name", (agent.schema or "public",))]
    if eng == "ORACLE":
        owner = str(agent.schema or agent.username or "").upper()
        return [(str(r[0]), str(r[1])) for r in _pf_rows(agent, "SELECT OWNER, TABLE_NAME FROM ALL_TABLES WHERE OWNER = :1 ORDER BY TABLE_NAME", (owner,))]
    if eng == "HIVE":
        db_name = agent.database or "default"
        return [(db_name, str(r[0])) for r in _pf_rows(agent, f"SHOW TABLES IN {quote_identifier(db_name, 'HIVE')}") if r and r[0]]
    return []


def _pf_sample(agent: "UniversalLocalAgent", schema: str, table: str) -> list[tuple]:
    eng = agent.engine
    name = qualified_table(schema, table, eng)
    if eng == "SQLSERVER":
        sql = f"SELECT TOP 5 * FROM {name}"
    elif eng == "ORACLE":
        sql = f"SELECT * FROM {name} FETCH FIRST 5 ROWS ONLY"
    else:
        sql = f"SELECT * FROM {name} LIMIT 5"
    return _pf_rows(agent, sql)


def _pf_targets(conn: dict[str, Any], source_id: str) -> list[dict[str, Any]]:
    eng = normalize_engine(conn.get("engine"))
    cap = 25
    if eng == "SQLSERVER":
        root = _pf_agent(conn, source_id, database="master")
        names = [str(r[0]) for r in _pf_rows(root, "SELECT name FROM sys.databases WHERE database_id > 4 AND state_desc = 'ONLINE' ORDER BY name")]
        out = []
        for i, n in enumerate(names):
            count = None
            if i < cap:
                try:
                    count = int(_pf_rows(root, f"SELECT COUNT(*) FROM {quote_identifier(n)}.INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE='BASE TABLE'")[0][0])
                except Exception:
                    count = None
            out.append({"name": n, "table_count": count, "field": "database_name"})
        return out
    if eng == "MYSQL":
        root = _pf_agent(conn, source_id, database="")
        rows = _pf_rows(root, """SELECT s.SCHEMA_NAME, COUNT(t.TABLE_NAME) FROM information_schema.SCHEMATA s
            LEFT JOIN information_schema.TABLES t ON t.TABLE_SCHEMA = s.SCHEMA_NAME
            WHERE s.SCHEMA_NAME NOT IN ('information_schema','mysql','performance_schema','sys')
            GROUP BY s.SCHEMA_NAME ORDER BY s.SCHEMA_NAME""")
        return [{"name": str(r[0]), "table_count": int(r[1]), "field": "database_name"} for r in rows]
    if eng == "POSTGRESQL":
        root = _pf_agent(conn, source_id, database=conn.get("database") or "postgres")
        names = [str(r[0]) for r in _pf_rows(root, "SELECT datname FROM pg_database WHERE datistemplate = false AND datallowconn ORDER BY datname")]
        out = []
        for i, n in enumerate(names):
            count = None
            if i < cap:
                try:
                    count = int(_pf_rows(_pf_agent(conn, source_id, database=n), "SELECT COUNT(*) FROM information_schema.tables WHERE table_type='BASE TABLE' AND table_schema NOT IN ('pg_catalog','information_schema')")[0][0])
                except Exception:
                    count = None
            out.append({"name": n, "table_count": count, "field": "database_name"})
        return out
    if eng == "ORACLE":
        agent = _pf_agent(conn, source_id)
        try:
            rows = _pf_rows(agent, "SELECT t.OWNER, COUNT(*) FROM ALL_TABLES t JOIN ALL_USERS u ON u.USERNAME = t.OWNER WHERE u.ORACLE_MAINTAINED = 'N' GROUP BY t.OWNER ORDER BY t.OWNER")
        except Exception:
            rows = _pf_rows(agent, "SELECT OWNER, COUNT(*) FROM ALL_TABLES WHERE OWNER NOT IN ('SYS','SYSTEM','OUTLN','XDB','MDSYS','CTXSYS','DBSNMP','WMSYS','APPQOSSYS','LBACSYS','AUDSYS') GROUP BY OWNER ORDER BY OWNER")
        return [{"name": str(r[0]), "table_count": int(r[1]), "field": "schema_name"} for r in rows]
    if eng == "HIVE":
        root = _pf_agent(conn, source_id, database="default")
        names = [str(r[0]).strip() for r in _pf_rows(root, "SHOW DATABASES") if r and r[0]]
        out = []
        for i, n in enumerate(names):
            count = None
            if i < cap:
                try:
                    count = len(_pf_rows(root, f"SHOW TABLES IN {quote_identifier(n, 'HIVE')}"))
                except Exception:
                    count = None
            out.append({"name": n, "table_count": count, "field": "database_name"})
        return out
    return []


def run_agent_preflight(task: dict[str, Any]) -> dict[str, Any]:
    """Execute a PREFLIGHT_CHECK on this machine and return sanitized PASS / FAIL / PENDING checks."""
    from concurrent.futures import ThreadPoolExecutor

    payload = task.get("payload") or {}
    conn = dict(task.get("connection") or {
        "engine": task.get("engine"), "server": task.get("server"), "port": task.get("port"),
        "database": task.get("database"), "schema": task.get("schema"), "username": "", "password": "", "options": {}})
    engine = normalize_engine(conn.get("engine"))
    phase = "env" if str(payload.get("phase", "full")).lower() in {"env", "a"} else "full"
    check_ids = payload.get("check_ids") or None
    source_id = str(task.get("source_id") or "PREFLIGHT")
    secrets_list = [str(conn.get("password") or "")]
    result: dict[str, Any] = {"engine": engine, "phase": phase, "executed_by": "local-agent", "detected_defaults": {}}

    local = detect_local_config(engine)
    result["local_config"] = local
    if payload.get("use_local_config") and local:
        options = dict(conn.get("options") or {})
        for key, value in (local.get("fields") or {}).items():
            target = {"server_name": "server", "database_name": "database", "schema_name": "schema"}.get(key, key)
            if target in {"server", "port", "database", "schema", "username"}:
                if not conn.get(target) or (target == "server" and str(conn.get(target)).lower() in {"", "localhost"}):
                    conn[target] = value
            elif not options.get(key):
                options[key] = value
        conn["options"] = options
        result["detected_defaults"]["auto_filled"] = local.get("fields", {})

    checks: dict[str, dict[str, Any]] = {}
    port = int(conn.get("port") or PREFLIGHT_DEFAULT_PORTS.get(engine, 443))

    if engine == "BIGQUERY":
        ok, err = _pf_port_open("bigquery.googleapis.com", 443)
        checks["network"] = _pf_item("network", "PASS" if ok else "FAIL",
                                     "Connected to bigquery.googleapis.com:443 from the agent machine" if ok else f"bigquery.googleapis.com:443 unreachable ({err})",
                                     None if ok else PREFLIGHT_NETWORK_HINTS["BIGQUERY"])
        if payload.get("import_credential"):
            adc = _pf_gcloud_adc()
            if adc:
                result["credential_upload"] = adc.read_text(encoding="utf-8")
                result["detected_defaults"]["credential_source"] = adc.name
        for cid in ("data", "permissions", "sample"):
            checks[cid] = _pf_item(cid, "PENDING", "Runs on Studio after the key is imported (click Allow) or uploaded.")
    elif engine not in AGENT_DB_ENGINES:
        checks["network"] = _pf_item("network", "FAIL", f"{engine} checks are not run by the local agent.", "Run this check from Studio directly.")
    else:
        server = str(conn.get("server") or "").strip()
        if not server:
            checks["network"] = _pf_item("network", "FAIL", "Host is empty.", "Enter the server host and click Re-Check.")
        elif engine == "SQLSERVER" and "\\" in server:
            try:
                _pf_agent(conn, source_id).connect().close()
                checks["network"] = _pf_item("network", "PASS", f"Connected to {server} from the agent machine")
            except Exception as exc:
                checks["network"] = _pf_item("network", "FAIL", f"Could not connect to {server}: {exc}", _pf_hint(engine, "network", exc, port))
        else:
            ok, err = _pf_port_open(server, port)
            if not ok and engine == "SQLSERVER" and server.lower() in {"localhost", "127.0.0.1", "."}:
                for inst in ("localhost\\SQLEXPRESS", "localhost\\SQLEXPRESS01", "(localdb)\\MSSQLLocalDB"):
                    try:
                        probe_conn = {**conn, "server": inst}
                        _pf_agent(probe_conn, source_id).connect().close()
                        conn["server"] = inst
                        server = inst
                        ok = True
                        auto = dict(result["detected_defaults"].get("auto_filled") or {})
                        auto["server_name"] = inst
                        result["detected_defaults"]["auto_filled"] = auto
                        break
                    except Exception:
                        continue
            checks["network"] = _pf_item("network", "PASS" if ok else "FAIL",
                                         f"Connected to {server} (auto-detected instance)" if ok and "\\" in server else (f"{server}:{port} is listening (checked from the agent machine)" if ok else f"{server}:{port} is not reachable from the agent machine ({err})"),
                                         None if ok else PREFLIGHT_NETWORK_HINTS[engine].format(port=port))
        network_ok = checks["network"]["status"] == "PASS"
        passwordless = bool(conn.get("password")) or (engine == "SQLSERVER" and not conn.get("username")) or \
            (engine == "HIVE" and str((conn.get("options") or {}).get("auth_mode") or "NONE").upper() in {"NONE", "NOSASL"}) or \
            (engine == "POSTGRESQL" and bool(local and local.get("credential_available")))

        def do_targets():
            try:
                return _pf_targets(conn, source_id), None
            except Exception as exc:
                return [], str(exc)

        if phase == "env":
            if network_ok and passwordless:
                targets, err = do_targets()
                if targets:
                    result["detected_defaults"].update({"available_targets": targets, "target_count": len(targets)})
                    checks["permissions"] = _pf_item("permissions", "PASS", f"Passwordless connection succeeded; found {len(targets)} database(s)")
                elif err:
                    result["detected_defaults"]["discovery_error"] = err[:300]
            for cid in ("data", "permissions", "sample"):
                checks.setdefault(cid, _pf_item(cid, "PENDING", "Runs after you enter target details and click Run Agent Check."))
        elif not network_ok:
            for cid in ("data", "permissions", "sample"):
                checks[cid] = _pf_item(cid, "PENDING", "Waiting for Apps & Network Reachability to pass.")
        else:
            agent = _pf_agent(conn, source_id)

            def do_permissions():
                try:
                    agent.handle({"operation": "test", "payload": {}, "source_id": source_id, "engine": engine})
                    return _pf_item("permissions", "PASS", f"Authenticated as {conn.get('username') or 'current Windows / default user'} on the agent machine")
                except Exception as exc:
                    return _pf_item("permissions", "FAIL", f"Authentication / read access failed: {exc}", _pf_hint(engine, "permissions", exc, port))

            def do_data_and_sample():
                out = []
                try:
                    tables = _pf_tables(_pf_agent(conn, source_id))
                except Exception as exc:
                    return [_pf_item("data", "FAIL", f"Could not list tables: {exc}", _pf_hint(engine, "data", exc, port)),
                            _pf_item("sample", "PENDING", "Waiting for Data & Objects check to pass.")]
                scope = f"{conn.get('database') or ''}{('.' + str(conn.get('schema'))) if conn.get('schema') else ''}" or "the target"
                if not tables:
                    return [_pf_item("data", "FAIL", f"No tables found in {scope}.", PREFLIGHT_DATA_HINTS[engine]),
                            _pf_item("sample", "PENDING", "Waiting for Data & Objects check to pass.")]
                out.append(_pf_item("data", "PASS", f"Found {len(tables)} table(s) in {scope}"))
                empty, last_err = [], None
                for schema, table in tables[:3]:
                    try:
                        rows = _pf_sample(_pf_agent(conn, source_id), schema, table)
                    except Exception as exc:
                        last_err = exc
                        continue
                    if rows:
                        try:
                            json.dumps([[encode_value(v) for v in r] for r in rows], default=str)
                            out.append(_pf_item("sample", "PASS", f"Sampled {len(rows)} row(s) from {schema}.{table} cleanly"))
                        except Exception as exc:
                            out.append(_pf_item("sample", "FAIL", f"Sampled rows from {schema}.{table} cannot be serialized: {exc}",
                                                "Cast or clean those columns (dates / binary) at the source, then click Re-Check."))
                        return out
                    empty.append(f"{schema}.{table}")
                if last_err is not None and not empty:
                    out.append(_pf_item("sample", "FAIL", f"Dry-run read failed: {last_err}", _pf_hint(engine, "sample", last_err, port)))
                else:
                    out.append(_pf_item("sample", "FAIL", f"Sampled tables are empty: {', '.join(empty)}.",
                                        "Load data into the source tables (or pick another database), then click Re-Check."))
                return out

            with ThreadPoolExecutor(max_workers=3) as pool:
                f_perm = pool.submit(do_permissions)
                f_data = pool.submit(do_data_and_sample)
                f_targets = pool.submit(do_targets)
                checks["permissions"] = f_perm.result()
                for item in f_data.result():
                    checks[item["id"]] = item
                targets, err = f_targets.result()
            if targets:
                result["detected_defaults"].update({"available_targets": targets, "target_count": len(targets)})
            elif err:
                result["detected_defaults"]["discovery_error"] = err[:300]

    wanted = [c for c in PREFLIGHT_ORDER if not check_ids or c in check_ids or c == "network" or phase == "env"]
    ordered = [checks[c] for c in PREFLIGHT_ORDER if c in checks and c in wanted]
    statuses = {c["status"] for c in ordered}
    result["checks"] = ordered
    result["overall_status"] = "FAIL" if "FAIL" in statuses else ("PASS" if statuses == {"PASS"} and phase == "full" else "PARTIAL")
    upload = result.pop("credential_upload", None)
    clean = _pf_scrub(result, secrets_list)
    if upload:
        clean["credential_upload"] = upload  # encrypted by Studio on receipt; never stored in task results
    return clean


def resolve_task_agent(default_agent: "UniversalLocalAgent", task: dict[str, Any],
                       cache: dict[str, tuple[str, "UniversalLocalAgent"]]) -> "UniversalLocalAgent":
    """Universal mode: tasks carry their source's connection, so one agent serves every source of the project."""
    conn = task.get("connection")
    if not conn or task.get("operation") == "preflight":
        return default_agent
    key = str(task.get("source_id") or "")
    fingerprint = hashlib.sha256(json.dumps(conn, sort_keys=True, default=str).encode()).hexdigest()
    entry = cache.get(key)
    if entry and entry[0] == fingerprint:
        return entry[1]
    if entry:
        entry[1].cleanup(all_streams=True)
    sub_agent = _pf_agent(conn, key)
    cache[key] = (fingerprint, sub_agent)
    return sub_agent


def validate_url(url: str) -> str:
    parts = urlsplit(url)
    hostname = (parts.hostname or "").lower()
    loopback = hostname in {"localhost", "127.0.0.1", "::1"}
    secure_transport = parts.scheme == "https" or (parts.scheme == "http" and loopback)
    if not secure_transport or not hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(
            "Connector requires HTTPS; HTTP is allowed only for localhost/127.0.0.1/::1 development URLs. "
            "Embedded credentials and query parameters are not allowed"
        )
    return url.rstrip("/") + "/api"


def load_config_file(filepath: Path | None) -> dict[str, str]:
    config: dict[str, str] = {}
    if not filepath or not filepath.is_file():
        return config
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    config[k.strip()] = v.strip().strip("'\"")
    except Exception:
        pass
    return config


def find_config_path(cli_path: str | None = None) -> Path | None:
    if cli_path:
        p = Path(cli_path)
        if p.is_file():
            return p

    dirs = [Path.cwd()]
    base_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    if base_dir not in dirs:
        dirs.append(base_dir)

    for d in dirs:
        all_env = list(d.glob("agent*.env")) + list(d.glob("connector*.env")) + list(d.glob(".env*"))
        existing_env = [f for f in all_env if f.is_file() and f.stat().st_size > 0]
        if existing_env:
            existing_env.sort(key=lambda x: x.stat().st_mtime, reverse=True)
            return existing_env[0]

    return None


def fetch_studio_profile(url: str, token: str) -> dict:
    if not (url and token):
        return {}
    try:
        import httpx
        with httpx.Client(timeout=10, follow_redirects=True, verify=get_safe_verify()) as client:
            resp = client.get(
                f"{url.rstrip('/')}/api/connector/info",
                headers={"Authorization": f"Bearer {token}"}
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception:
        pass
    return {}


def main():
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Migration AI Studio URL (e.g. https://databricks-migration-factory-9ym2.onrender.com)")
    parser.add_argument("--source", help="Migration source profile ID (e.g. SRC_xxxx)")
    parser.add_argument("--engine", default=None, help="Source database engine: SQLSERVER, MYSQL, POSTGRESQL, ORACLE")
    parser.add_argument("--server", help="Local database host/server (e.g. localhost, 127.0.0.1, or localhost\\SQLEXPRESS)")
    parser.add_argument("--version", action="version", version=f"Migration agent {AGENT_BUILD_VERSION}")
    parser.add_argument("--dashboard-port", type=int, default=int(os.environ.get("CONNECTOR_DASHBOARD_PORT", "8585")))
    parser.add_argument("--port", type=int, help="Database port (e.g. 3306, 5432, 1433, 1521)")
    parser.add_argument("--database", help="Target source database name")
    parser.add_argument("--schema", help="Source schema name (e.g. public)")
    parser.add_argument("--driver", default=None, help="ODBC Driver for SQL Server (default: ODBC Driver 18 for SQL Server)")
    parser.add_argument("--username", help="Database login username")
    parser.add_argument("--password", help="Database login password")
    parser.add_argument("--trust-server-certificate", dest="trust_cert", action="store_true", default=None, help="Trust SQL Server certificate")
    parser.add_argument("--no-trust-server-certificate", dest="trust_cert", action="store_false", help="Do not trust SQL Server certificate")
    parser.add_argument("--token", help="Connector registration token")
    parser.add_argument("--config", help="Path to custom agent.env file")
    args = parser.parse_args()

    is_interactive = sys.stdin.isatty()
    need_save = False

    config_path = find_config_path(args.config)
    file_cfg = load_config_file(config_path)

    url = args.url or os.environ.get("CONNECTOR_URL") or file_cfg.get("CONNECTOR_URL")
    if not url:
        if is_interactive:
            url = input("Migration Studio Application URL (e.g. https://...): ").strip()
            need_save = True
        else:
            raise SystemExit("Error: --url or CONNECTOR_URL is required.")

    source = (
        args.source
        or os.environ.get("CONNECTOR_SOURCE")
        or os.environ.get("CONNECTOR_SOURCE_ID")
        or file_cfg.get("CONNECTOR_SOURCE")
        or file_cfg.get("CONNECTOR_SOURCE_ID")
    )
    if not source:
        if is_interactive:
            source = input("Source Profile ID (from Studio UI, e.g. SRC_xxxx): ").strip()
            need_save = True
        else:
            raise SystemExit("Error: --source or CONNECTOR_SOURCE is required.")

    token = args.token or os.environ.get("CONNECTOR_TOKEN") or file_cfg.get("CONNECTOR_TOKEN")
    if not token:
        if is_interactive:
            token = getpass.getpass("Connector registration token (from Studio UI): ").strip()
            need_save = True
        else:
            raise SystemExit("Error: Registration token is required via --token or CONNECTOR_TOKEN.")

    # 1. Fetch official source profile configuration from Migration AI Studio
    studio_info = fetch_studio_profile(url, token)
    studio_engine = studio_info.get("engine")
    studio_db = studio_info.get("database_name")
    studio_server = studio_info.get("server_name")
    studio_port = studio_info.get("port")
    studio_schema = studio_info.get("schema_name")

    # Universal mode: one agent paired per project serves every local source (no per-source .env).
    universal = (str(source).startswith("project:") or studio_info.get("mode") == "UNIVERSAL"
                 or str(os.environ.get("CONNECTOR_MODE") or file_cfg.get("CONNECTOR_MODE") or "").upper() == "UNIVERSAL")
    if universal:
        engine, server, port, database, schema = "SQLSERVER", "localhost", None, "", None
        username, password, trust_cert = None, None, True
        driver = args.driver or os.environ.get("CONNECTOR_DRIVER") or file_cfg.get("CONNECTOR_DRIVER") or "ODBC Driver 18 for SQL Server"
        if need_save and is_interactive and not config_path:
            try:
                with open(Path.cwd() / "agent.env", "w", encoding="utf-8") as f:
                    f.write("# Databricks Migration AI Studio - Universal Agent\n")
                    f.write(f"CONNECTOR_URL={url}\nCONNECTOR_SOURCE={source}\nCONNECTOR_MODE=UNIVERSAL\nCONNECTOR_TOKEN={token}\n")
                print("[OK] Universal configuration saved to agent.env")
            except Exception as e:
                print(f"[Notice] Could not save agent.env: {e}")
    else:
        # 2. Check if local configuration file belongs to a different source
        env_source = file_cfg.get("CONNECTOR_SOURCE") or file_cfg.get("CONNECTOR_SOURCE_ID")
        source_mismatch = bool(env_source and env_source != source)
        if source_mismatch:
            print(f"\n[Notice] Local configuration ({config_path.name if config_path else 'agent.env'}) belongs to source '{env_source}'.")
            print(f"         Syncing official configuration from Studio for active source '{source}'.\n")

        # 3. Resolve engine accurately
        engine_val = args.engine or studio_engine
        if not engine_val and not source_mismatch:
            engine_val = os.environ.get("CONNECTOR_ENGINE") or file_cfg.get("CONNECTOR_ENGINE")

        if not engine_val:
            if is_interactive:
                engine_prompt = input("Database Engine [SQLSERVER / MYSQL / POSTGRESQL / ORACLE] (default: SQLSERVER): ").strip()
                engine_val = engine_prompt if engine_prompt else "SQLSERVER"
                need_save = True
            else:
                engine_val = "SQLSERVER"
        engine = normalize_engine(engine_val)

        # 4. Resolve server
        server = (
            args.server
            or studio_server
            or (None if source_mismatch else (os.environ.get("CONNECTOR_SERVER") or file_cfg.get("CONNECTOR_SERVER")))
            or "localhost"
        )
        if engine == "SQLSERVER":
            server = server.replace("/", "\\")

        # 5. Default ports by engine
        default_ports = {"SQLSERVER": 1433, "MYSQL": 3306, "POSTGRESQL": 5432, "ORACLE": 1521}

        # 6. Resolve port
        port_val = (
            args.port
            or studio_port
            or (None if source_mismatch else (os.environ.get("CONNECTOR_PORT") or file_cfg.get("CONNECTOR_PORT")))
            or default_ports.get(engine, 1433)
        )
        port = int(port_val) if port_val and str(port_val).isdigit() else default_ports.get(engine, 1433)

        # 7. Resolve database
        database = (
            args.database
            or (None if source_mismatch else (os.environ.get("CONNECTOR_DATABASE") or file_cfg.get("CONNECTOR_DATABASE")))
            or studio_db
        )
        if not database:
            if is_interactive:
                database = input(f"Target {engine} Database name: ").strip()
                need_save = True
            else:
                raise SystemExit(f"Error: Target database name is required for {engine}.")

        # 8. Resolve schema
        schema = (
            args.schema
            or (None if source_mismatch else (os.environ.get("CONNECTOR_SCHEMA") or file_cfg.get("CONNECTOR_SCHEMA")))
            or studio_schema
        )
        if not schema and engine == "POSTGRESQL":
            schema = "public"

        # 9. Resolve driver & cert
        driver = args.driver or os.environ.get("CONNECTOR_DRIVER") or file_cfg.get("CONNECTOR_DRIVER") or "ODBC Driver 18 for SQL Server"
        if args.trust_cert is not None:
            trust_cert = args.trust_cert
        elif "CONNECTOR_TRUST_CERT" in os.environ:
            trust_cert = os.environ.get("CONNECTOR_TRUST_CERT", "").lower() in ("1", "true", "yes")
        elif "CONNECTOR_TRUST_CERT" in file_cfg:
            trust_cert = file_cfg.get("CONNECTOR_TRUST_CERT", "").lower() in ("1", "true", "yes")
        else:
            trust_cert = True

        # 10. Resolve username
        username = args.username
        if not username and not source_mismatch:
            username = os.environ.get("CONNECTOR_USERNAME") or file_cfg.get("CONNECTOR_USERNAME")
        if not username:
            if engine == "MYSQL":
                username = "root"
            elif engine == "POSTGRESQL":
                username = "postgres"

        # 11. Resolve password
        password = args.password
        if not password and not source_mismatch:
            password = os.environ.get("CONNECTOR_PASSWORD") or os.environ.get("CONNECTOR_SQL_PASSWORD") or file_cfg.get("CONNECTOR_PASSWORD")

        # Prompt for password if in interactive mode and none was provided
        if password is None and is_interactive and engine in ("MYSQL", "POSTGRESQL", "ORACLE"):
            pwd_input = getpass.getpass(f"Database password for user '{username}' (leave blank if none): ")
            password = pwd_input if pwd_input else ""
            need_save = True

        if need_save and is_interactive and not config_path:
            save_choice = input(f"\nSave these settings to 'agent.env' for source {source} ({engine})? [Y/n]: ").strip().lower()
            if save_choice in ("", "y", "yes"):
                save_target = Path.cwd() / "agent.env"
                try:
                    with open(save_target, "w", encoding="utf-8") as f:
                        f.write("# Databricks Migration AI Studio - Saved Agent Configuration\n")
                        f.write(f"CONNECTOR_URL={url}\n")
                        f.write(f"CONNECTOR_SOURCE={source}\n")
                        f.write(f"CONNECTOR_ENGINE={engine}\n")
                        f.write(f"CONNECTOR_SERVER={server}\n")
                        if port:
                            f.write(f"CONNECTOR_PORT={port}\n")
                        f.write(f"CONNECTOR_DATABASE={database}\n")
                        if schema:
                            f.write(f"CONNECTOR_SCHEMA={schema}\n")
                        f.write(f"CONNECTOR_TOKEN={token}\n")
                        if username:
                            f.write(f"CONNECTOR_USERNAME={username}\n")
                        if password:
                            f.write(f"CONNECTOR_PASSWORD={password}\n")
                        if engine == "SQLSERVER":
                            f.write(f"CONNECTOR_DRIVER={driver}\n")
                            f.write(f"CONNECTOR_TRUST_CERT={'true' if trust_cert else 'false'}\n")
                    print(f"[OK] Configuration saved to {save_target.name}")
                except Exception as e:
                    print(f"[Notice] Could not save agent.env: {e}")

    base = validate_url(url)

    agent = UniversalLocalAgent(
        source_id=source,
        engine=engine,
        server=server,
        port=port,
        database=database,
        schema=schema,
        username=username,
        password=password,
        driver=driver,
        trust_cert=trust_cert,
    )

    try:
        import httpx
    except ImportError:
        raise SystemExit("httpx module missing. Install with: pip install httpx")

    stopped = threading.Event()
    instance_id = hashlib.sha256(f"{source}_{socket.gethostname()}_{platform.node()}_{os.getpid()}".encode()).hexdigest()[:32]

    # Single-instance mutex lock per source to prevent duplicate agents conflicting on same machine
    lock_file = None
    try:
        lock_path = Path(tempfile.gettempdir()) / f"migration_agent_{re.sub(r'[^A-Za-z0-9_]', '_', source)}.lock"
        if os.name == "nt":
            import msvcrt
            lock_file = open(lock_path, "w")
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            lock_file = open(lock_path, "w")
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        print("\n" + "!" * 68)
        print(" [WARNING] Another migration-agent process is ALREADY RUNNING for this source!")
        print(" Only ONE agent instance is permitted per source profile to avoid conflicts.")
        print(" Please close any other open migration-agent windows before continuing.")
        print("!" * 68 + "\n")
        if getattr(sys, "frozen", False):
            input("Press Enter to exit...")
        sys.exit(1)

    print("\n" + "=" * 68)
    print("      Databricks Migration AI Studio - Universal Agent Online")
    print("=" * 68)
    print(f"  Target Studio:   {url}")
    if universal:
        print(f"  Mode:            UNIVERSAL (project {studio_info.get('project_name') or source[len('project:'):]})")
        print("  Serves:          preflight checks, discovery & extraction for every local source")
        print("                   (connection details arrive per task; nothing to configure here)")
    else:
        print(f"  Source Profile:  {source}")
        print(f"  Database Engine: {engine}")
        print(f"  Host / Server:   {server}:{agent.port}")
        print(f"  Database Name:   {database}")
        if schema:
            print(f"  Target Schema:   {schema}")
        print(f"  Authentication:  {'User (' + username + ')' if username else 'Default / Trusted'}")
    print("-" * 68)
    # Initialize Telemetry
    AGENT_TELEMETRY["source_id"] = source
    AGENT_TELEMETRY["engine"] = engine
    AGENT_TELEMETRY["database"] = database
    AGENT_TELEMETRY["server"] = f"{server}:{agent.port}"
    AGENT_TELEMETRY["studio_url"] = url
    AGENT_TELEMETRY["status"] = "ONLINE & STREAMING"

    # Launch Local Embedded Visual Web Dashboard
    print(f"  Agent Build: {AGENT_BUILD_VERSION}")
    dashboard_port = start_dashboard_server(args.dashboard_port)
    if dashboard_port:
        dashboard_url = f"http://localhost:{dashboard_port}"
        print(f"  Visual Web GUI:  {dashboard_url}")
        print("-" * 68)
        print("Universal Connector started. Keep this process running.")
        print(f"Opening Local Dashboard at: {dashboard_url}")
        print(f"[Tip] If browser does not open automatically, visit: {dashboard_url}")
        print("Press Ctrl+C to stop.")
        print("=" * 68 + "\n")
        try:
            webbrowser.open(dashboard_url)
        except Exception:
            pass
    else:
        print("-" * 68)
        print("Universal Connector started. Keep this process running.")
        print("Press Ctrl+C to stop.")
        print("=" * 68 + "\n")

    backoff = ReconnectBackoff()
    cloud_ready = threading.Event()
    source_agents: dict[str, tuple[str, UniversalLocalAgent]] = {}
    try:
        with httpx.Client(
            headers={"Authorization": "Bearer " + token, "X-Connector-Instance": instance_id},
            timeout=httpx.Timeout(90, connect=10),
            follow_redirects=False,
            verify=get_safe_verify(),
        ) as client:
            def keep_alive():
                while not stopped.wait(15):
                    if not cloud_ready.is_set():
                        continue
                    try:
                        heartbeat = client.post(base + "/connector/heartbeat")
                        if heartbeat.status_code in {401, 403, 409}:
                            print("Connector registration revoked or another instance is active. Stopping.")
                            stopped.set()
                    except httpx.HTTPError:
                        pass

            worker = threading.Thread(target=keep_alive, daemon=True)
            worker.start()

            while not stopped.is_set():
                agent.cleanup()
                for _fp, _sub in list(source_agents.values()):
                    _sub.cleanup()
                try:
                    response = client.post(base + "/connector/poll")
                    if response.status_code in {401, 403, 409}:
                        raise SystemExit("Registration rejected, revoked, or another connector is active. Check Sources in Studio.")
                    response.raise_for_status()
                    task = response.json().get("task")
                    backoff.reset()
                    cloud_ready.set()
                    if AGENT_TELEMETRY.get("status") != "ONLINE & STREAMING":
                        AGENT_TELEMETRY["status"] = "ONLINE & STREAMING"
                    if task:
                        try:
                            result = resolve_task_agent(agent, task, source_agents).handle(task)
                            ok = True
                            if len(json.dumps(result, allow_nan=False).encode()) > 3500000:
                                raise ValueError("Result exceeds connector payload limit; reduce the source scope")
                        except Exception as error:
                            ok = False
                            message = str(error) if isinstance(error, (ValueError, RuntimeError)) else connection_diagnostic(error, engine)
                            result = {"error": message}

                        payload = {"lease": task["lease"], "ok": ok, "result": result}
                        json_bytes = json.dumps(payload, allow_nan=False).encode("utf-8")
                        raw_size = len(json_bytes)
                        headers = {"Content-Type": "application/json"}

                        # In-Flight Gzip Payload Compression (5x - 10x Bandwidth Reduction)
                        if raw_size > 1024:
                            compressed = gzip.compress(json_bytes, compresslevel=6)
                            if len(compressed) < raw_size:
                                json_bytes = compressed
                                headers["Content-Encoding"] = "gzip"

                        comp_size = len(json_bytes)
                        AGENT_TELEMETRY["total_bytes_sent"] += raw_size
                        AGENT_TELEMETRY["total_compressed_bytes"] += comp_size
                        if AGENT_TELEMETRY["total_bytes_sent"] > 0:
                            saved = 100 - int((AGENT_TELEMETRY["total_compressed_bytes"] / AGENT_TELEMETRY["total_bytes_sent"]) * 100)
                            AGENT_TELEMETRY["compression_ratio"] = f"{max(saved, 0)}% saved"

                        for attempt in range(3):
                            try:
                                reply = client.post(base + f"/connector/tasks/{task['id']}/result", content=json_bytes, headers=headers)
                                if reply.status_code in {404, 409}:
                                    break
                                reply.raise_for_status()
                                break
                            except httpx.HTTPError:
                                if attempt == 2:
                                    raise
                                time.sleep(1)
                        status_str = "completed" if ok else "failed"
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] {task['operation']}: {status_str}")

                        # Update Live Telemetry
                        op = task.get("operation")
                        p = task.get("payload") or {}
                        detail_msg = ""
                        if op == "open":
                            tbl = f"{p.get('schema', '')}.{p.get('table', '')}"
                            AGENT_TELEMETRY["current_table"] = tbl
                            AGENT_TELEMETRY["current_operation"] = f"Streaming {tbl}"
                            detail_msg = tbl
                        elif op == "stage_and_upload" and ok:
                            rows_cnt = result.get("row_count", 0)
                            AGENT_TELEMETRY["total_rows"] += rows_cnt
                            AGENT_TELEMETRY["current_table"] = p.get("table", "")
                            AGENT_TELEMETRY["current_operation"] = f"Direct Staged {p.get('table', '')} ({rows_cnt} rows)"
                            detail_msg = f"{rows_cnt} rows direct staged to Databricks"
                        elif op == "fetch" and ok:
                            rows_cnt = len(result.get("rows", []))
                            AGENT_TELEMETRY["total_rows"] += rows_cnt
                            detail_msg = f"{rows_cnt} rows"
                            now = time.time()
                            dt = now - AGENT_TELEMETRY["last_calc_time"]
                            if dt >= 1.0:
                                AGENT_TELEMETRY["speed"] = int((AGENT_TELEMETRY["total_rows"] - AGENT_TELEMETRY["last_rows_count"]) / dt)
                                AGENT_TELEMETRY["last_rows_count"] = AGENT_TELEMETRY["total_rows"]
                                AGENT_TELEMETRY["last_calc_time"] = now
                        elif op == "close":
                            AGENT_TELEMETRY["current_operation"] = "Table stream closed"

                        log_telemetry(op, status_str, detail_msg)
                    else:
                        time.sleep(2)
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code if e.response else 0
                    AGENT_TELEMETRY["status"] = f"RECONNECTING (HTTP {code})"
                    cloud_ready.clear()
                    delay = backoff.next_delay(e.response.headers.get("Retry-After"))
                    message = "Cloud backend waking up or temporarily unavailable" if code in {429, 502, 503, 504} else f"Gateway returned HTTP {code}"
                    print(f"{message}. Retrying in {delay:.1f}s...")
                    stopped.wait(delay)
                except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError):
                    cloud_ready.clear()
                    delay = backoff.next_delay()
                    AGENT_TELEMETRY["status"] = "RECONNECTING (Studio unreachable)"
                    print(f"Studio unreachable or warming up. Retrying in {delay:.1f}s...")
                    stopped.wait(delay)
                except httpx.HTTPError:
                    cloud_ready.clear()
                    delay = backoff.next_delay()
                    AGENT_TELEMETRY["status"] = "RECONNECTING"
                    print(f"Gateway connection interrupted. Retrying in {delay:.1f}s...")
                    stopped.wait(delay)
    except KeyboardInterrupt:
        print("\nConnector stopped by user.")
    except SystemExit as e:
        print(f"\n[Connector Stopped] {e}")
        print("Tip: If you re-registered in Studio, update CONNECTOR_TOKEN in 'agent.env'.")
    except Exception as e:
        print(f"\n[Error] {e}")
    finally:
        stopped.set()
        agent.cleanup(all_streams=True)
        for _fp, _sub in list(source_agents.values()):
            _sub.cleanup(all_streams=True)
        if getattr(sys, "frozen", False):
            input("\nPress Enter to exit...")


if __name__ == "__main__":
    main()
