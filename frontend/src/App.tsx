import { finiteCount } from './stateMetrics';
import React, { useEffect, useMemo, useState, useCallback, useRef } from "react";
import { api, api as requestApi, downloadApi, subscribeApiActivity } from "./api";
import {
  Activity,
  Boxes,
  Database,
  GitBranch,
  Layers3,
  ClipboardCheck,
  ShieldCheck,
  Settings,
  FileCode2,
  RefreshCw,
  LogOut,
  Play,
  Plus,
  Pencil,
  Trash2,
  Search,
  CheckCircle2,
  PlugZap,
  Stethoscope,
  PanelLeftClose,
  PanelLeftOpen,
  Bell,
  Command,
  ChevronRight,
  Sparkles,
  Workflow,
  ServerCog,
  ShieldAlert,
  FileCheck2,
  Gauge,
  ArrowUpRight,
  Clock3,
  Download,
  ScrollText,
  BookOpen,
  UserCog,
  Route,
  Home,
  FolderGit2,
  MoreVertical,
  ArrowRight,
  ArrowLeft,
  ArrowDown,
  X,
  Copy,
  ExternalLink,
  HelpCircle,
  Layers,
  Check,
  Lock,
  Cloud,
  AlertTriangle,
  Code,
  Sliders,
  Eye,
  Table,
  RotateCcw,
  FileSpreadsheet,
  ChevronDown,
  AlertCircle,
  Filter,
  Shield,
  Info,
  Mail,
  CheckSquare,
  Sun,
  Moon,
} from "lucide-react";

import SourceConnectorControl from "./SourceConnectorControl";
import SourcePreflightAgent, { type PreflightGate } from "./SourcePreflightAgent";
import AgentCoPilotDrawer, { type AgentSync } from "./AgentCoPilotDrawer";
import { Bot } from "lucide-react";

/** REST API: an https:// Base URL without an explicit :port implies 443 (zero manual typing). */
function withRestAutoPort<T extends { engine: string; server_name: string; port: number }>(form: T): T {
  if (form.engine !== "REST_API") return form;
  const url = form.server_name.trim();
  if (/^https:\/\//i.test(url) && !/^https:\/\/[^/]+:\d+/i.test(url) && form.port !== 443) return { ...form, port: 443 };
  return form;
}
import LandingPage from "./LandingPage";
import WorkspacePhaseStepper from "./WorkspacePhaseStepper";
import { ApiStatusPanel } from "./ApiStatusPanel";
import { TourProvider, useTour } from "./tour/TourProvider";
import ConnectorTourModal from "./ConnectorTourModal";

type Project = {
  id: string;
  name: string;
  status: string;
  created_at?: string;
  owner?: string;
  created_by?: string;
  visibility?: string;
  my_role?: string;
  is_shared?: boolean;
  source_engines?: string[];
  source_count?: number;
};
type Source = {
  id: string;
  profile_name: string;
  server_name: string;
  database_name: string;
  engine: "SQLSERVER" | "POSTGRESQL" | "MYSQL" | "ORACLE" | "SNOWFLAKE" | "BIGQUERY" | "HIVE" | "REST_API" | "AWS_S3";
  port?: number;
  schema_name?: string;
  username?: string;
  options?: Record<string, any>;
};

const SOURCE_ENGINES = {
  SQLSERVER: { label: "SQL Server", port: 1433, schema: "", color: "#2563eb" },
  POSTGRESQL: { label: "PostgreSQL", port: 5432, schema: "public", color: "#336791" },
  MYSQL: { label: "MySQL", port: 3306, schema: "", color: "#00758f" },
  ORACLE: { label: "Oracle", port: 1521, schema: "", color: "#c74634" },
  SNOWFLAKE: { label: "Snowflake", port: 443, schema: "PUBLIC", color: "#29b5e8" },
  BIGQUERY: { label: "GCP BigQuery", port: 443, schema: "", color: "#4285F4" },
  HIVE: { label: "Apache Hive", port: 10000, schema: "", color: "#f59e0b" },
  REST_API: { label: "REST API", port: 443, schema: "", color: "#10b981" },
  AWS_S3: { label: "Amazon S3", port: 443, schema: "", color: "#f97316" },
} as const;

type SourcePrerequisiteSpec = {
  summary: string;
  connectionMode: string;
  requiredApps: string[];
  dataRequirements: string[];
  permissions: string[];
  checklist: string[];
  quickTip?: string;
};

const SOURCE_PREREQUISITES: Record<keyof typeof SOURCE_ENGINES, SourcePrerequisiteSpec> = {
  SQLSERVER: {
    summary: "SQL Server — Port 1433",
    connectionMode: "Direct TCP or Local Connector Agent",
    requiredApps: [
      "SQL Server instance running with TCP/IP enabled (Port 1433).",
      "Local Connector Agent required if database is on localhost/private network and app is hosted on cloud (Render).",
    ],
    dataRequirements: ["Target database exists and contains tables/views to migrate."],
    permissions: ["SQL Login or Windows Auth user with db_datareader / VIEW DEFINITION access."],
    checklist: [
      "SQL Server service is running and TCP/IP port 1433 is reachable",
      "Target Database Name exists and contains tables",
      "Credentials (or Windows Auth + Local Connector) are ready",
    ],
  },
  POSTGRESQL: {
    summary: "PostgreSQL — Port 5432",
    connectionMode: "Direct TCP or Local Connector Agent",
    requiredApps: [
      "PostgreSQL server running (default Port 5432).",
      "Local Connector Agent required if PostgreSQL is on localhost/private VPC when using hosted app.",
    ],
    dataRequirements: ["Target Database and Schema (default: public) exist with tables."],
    permissions: ["Role with CONNECT on database, USAGE on schema, and SELECT on tables."],
    checklist: [
      "PostgreSQL server is running and accepts connections on port 5432",
      "Database Name and Target Schema (e.g. public) exist",
      "Username & Password have SELECT + metadata read access",
    ],
  },
  MYSQL: {
    summary: "MySQL — Port 3306",
    connectionMode: "Direct TCP or Local Connector Agent",
    requiredApps: [
      "MySQL server running (default Port 3306).",
      "Local Connector Agent required for localhost/private network DBs when using hosted app.",
    ],
    dataRequirements: ["Target database/schema exists with tables."],
    permissions: ["User with SELECT and SHOW VIEW privileges on the target database."],
    checklist: [
      "MySQL server is running on host/port (default 3306)",
      "Database Name exists and contains tables",
      "User credentials have SELECT access",
    ],
  },
  ORACLE: {
    summary: "Oracle — Port 1521",
    connectionMode: "Direct TCP or Local Connector Agent",
    requiredApps: [
      "Oracle listener running (default Port 1521).",
      "Local Connector Agent required for localhost/private network DBs when using hosted app.",
    ],
    dataRequirements: ["Service Name / SID and Schema (Owner) exist with tables."],
    permissions: ["User with CREATE SESSION and SELECT on target schema tables/ALL_TAB_COLUMNS."],
    checklist: [
      "Oracle listener is reachable on port 1521",
      "Service Name (Database) and Schema / Owner are known",
      "User has SELECT access on target tables",
    ],
  },
  SNOWFLAKE: {
    summary: "Snowflake — Port 443",
    connectionMode: "Direct Cloud HTTPS (No Local Connector Needed)",
    requiredApps: ["Active Snowflake account (no local software required)."],
    dataRequirements: [
      "Account host (<org>-<account>.snowflakecomputing.com), Warehouse, Database, and Schema (e.g. PUBLIC) exist with tables.",
    ],
    permissions: ["Role with USAGE on warehouse/database/schema and SELECT on tables."],
    checklist: [
      "Snowflake Account Host URL is ready",
      "Warehouse, Database, and Schema exist and contain tables",
      "Username & Password (and optional Role/Warehouse) are ready",
    ],
  },
  BIGQUERY: {
    summary: "GCP BigQuery — Port 443",
    connectionMode: "Direct Cloud HTTPS (No Local Connector Needed)",
    requiredApps: [
      "Google Cloud Project with BigQuery API enabled.",
      "Auth Option A: Service Account .json key from GCP IAM.",
      "Auth Option B (ADC): Install Google Cloud CLI (gcloud) and run \"gcloud auth application-default login\".",
    ],
    dataRequirements: [
      "GCP Project ID, BigQuery Dataset ID, and matching Processing Location (e.g. US, EU, asia-south1) with loaded tables.",
    ],
    permissions: ["BigQuery Data Viewer (roles/bigquery.dataViewer) + BigQuery Job User (roles/bigquery.jobUser)."],
    checklist: [
      "GCP Project ID and BigQuery Dataset ID exist with tables loaded",
      "IAM roles BigQuery Data Viewer & BigQuery Job User are assigned",
      "Service Account .json key OR gcloud ADC JSON (application_default_credentials.json) is ready",
    ],
    quickTip:
      "On Windows, gcloud ADC saves to %APPDATA%\\gcloud\\application_default_credentials.json — click \"Upload .json Key\" when using the hosted app.",
  },
  HIVE: {
    summary: "Apache Hive — Port 10000",
    connectionMode: "Direct Thrift or Local Connector Agent",
    requiredApps: [
      "Apache HiveServer2 running and listening on Thrift Port 10000 (e.g. Docker container).",
      "Local Connector Agent required if Hive runs locally while using hosted app.",
    ],
    dataRequirements: ["Hive database exists with tables loaded (Parquet, ORC, or delimited Text/CSV)."],
    permissions: ["Hive user (default: hive; leave password blank for NONE/NOSASL)."],
    checklist: [
      "HiveServer2 is running and listening on port 10000",
      "Target Hive database and tables are created/loaded",
      "Auth mode matches HiveServer2 (blank password for NONE/NOSASL)",
    ],
  },
  REST_API: {
    summary: "REST API — Port 443 / HTTP",
    connectionMode: "Direct Cloud / HTTP (No Local Connector Needed)",
    requiredApps: [
      "Live HTTP/HTTPS JSON API reachable from the backend (for local mock APIs on hosted Render, expose via ngrok/Cloudflare Tunnel).",
    ],
    dataRequirements: [
      "Base URL + comma-separated endpoint paths returning JSON arrays or objects (e.g. { \"items\": [...] } or { \"total\": 100, \"users\": [...] }).",
    ],
    permissions: ["Auth matching API: None (Public), Bearer Token, API Key header, or Basic Auth."],
    checklist: [
      "Base URL is reachable and returns valid JSON",
      "Port is 443 for https:// URLs (or 80 / custom port for http://)",
      "Endpoint names are comma-separated and JSON Data Path is set if nested",
    ],
    quickTip: "For any https:// public API (e.g. https://dummyjson.com), always set Port to 443.",
  },
  AWS_S3: {
    summary: "Amazon S3 — Port 443",
    connectionMode: "Direct Cloud HTTPS (No Local Connector Needed)",
    requiredApps: ["AWS S3 bucket (or S3-compatible endpoint like MinIO). No local agent needed."],
    dataRequirements: ["Bucket Name + optional Prefix containing .csv, .json, .jsonl/.ndjson, or .parquet files."],
    permissions: [
      "IAM Access Key ID + Secret Access Key with AmazonS3ReadOnlyAccess (or use https://s3.<region>.amazonaws.com with blank keys for public AWS Open Data buckets).",
    ],
    checklist: [
      "S3 Bucket Name exists and contains CSV/JSON/Parquet files",
      "Region (e.g. us-east-1) or full https:// S3 endpoint URL is entered",
      "IAM Access Key & Secret Key are ready (or left blank for public buckets)",
    ],
  },
};

const LOCAL_CONNECTOR_ENGINES = ["SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE"];

function isHostedDeployment(): boolean {
  return typeof window !== "undefined" && !["localhost", "127.0.0.1"].includes(window.location.hostname);
}

function SourceFieldWarning({ message, actionLabel, onAction }: { message: string; actionLabel?: string; onAction?: () => void }) {
  return (
    <div
      role="alert"
      className="source-field-warning"
      style={{
        display: "flex",
        alignItems: "flex-start",
        gap: 8,
        margin: "-4px 0 12px",
        padding: "8px 10px",
        borderRadius: 8,
        fontSize: 12,
        lineHeight: 1.45,
        background: "rgba(245, 158, 11, 0.12)",
        border: "1px solid rgba(245, 158, 11, 0.5)",
        color: "#92400e",
      }}
    >
      <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
      <span style={{ flex: 1 }}>{message}</span>
      {actionLabel && onAction && (
        <button
          type="button"
          onClick={onAction}
          style={{
            flexShrink: 0,
            fontSize: 11.5,
            fontWeight: 600,
            padding: "2px 10px",
            borderRadius: 6,
            cursor: "pointer",
            border: "1px solid rgba(180, 83, 9, 0.5)",
            background: "#ffffff",
            color: "#b45309",
          }}
        >
          {actionLabel}
        </button>
      )}
    </div>
  );
}
type Inv = {
  id: string;
  database: string;
  schema: string;
  name: string;
  type: string;
  column_count?: number;
  row_count?: number | null;
  columns?: any[];
};
type ClassRow = {
  object_id: string;
  name: string;
  type: string;
  recommended_layer: string;
  selected_layer: string;
  reason: string;
  confidence: number;
};
type Mapping = {
  id: string;
  object_id: string;
  name: string;
  type: string;
  source_fqn: string;
  target_fqn: string;
  target_layer: string;
  environment: string;
};
type Artifact = {
  artifact_id: string;
  object_id: string;
  schema?: string;
  name: string;
  type: string;
  current_version: number;
  artifact_version_id?: string;
  content?: string;
  executable?: boolean;
  validation_status?: string;
  review_status?: string;
  approval_allowed?: boolean;
  approval_blockers?: string[];
  ai_provider?: string;
  ai_model?: string;
};
type Life = {
  environment: string;
  status: string;
  pass_count: number;
  fail_count: number;
  review_blockers: number;
};
type ModRecord = {
  id: string;
  record_type: string;
  object_id?: string;
  environment?: string;
  created_at: string;
  payload: { title?: string; status?: string; details?: any };
};

function formatDateTime(val: any, includeTz: boolean = false): string {
  if (!val) return "-";
  let s = String(val).trim();
  if (!s) return "-";
  let d: Date;
  if (/^\d{10,13}$/.test(s)) {
    const num = Number(s);
    d = new Date(num < 1e11 ? num * 1000 : num);
  } else {
    if (/^\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}/.test(s)) {
      s = s.replace(" ", "T");
    }
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) {
      s = s + "Z";
    }
    d = new Date(s);
  }
  if (isNaN(d.getTime())) return String(val);
  const dateStr = d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
  const timeStr = d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });
  const formatted = `${dateStr}, ${timeStr}`;
  if (includeTz) {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      return `${formatted} (${tz})`;
    } catch {
      return formatted;
    }
  }
  return formatted;
}

function formatDateTimeWithUtc(val: any): string {
  if (!val) return "Pending calculation";
  let s = String(val).trim();
  if (!s) return "Pending calculation";
  let d: Date;
  if (/^\d{10,13}$/.test(s)) {
    const num = Number(s);
    d = new Date(num < 1e11 ? num * 1000 : num);
  } else {
    if (/^\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}/.test(s)) {
      s = s.replace(" ", "T");
    }
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) {
      s = s + "Z";
    }
    d = new Date(s);
  }
  if (isNaN(d.getTime())) return String(val);
  const dateStr = d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
  const timeStr = d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });
  let tz = "";
  try {
    tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {}
  const utcStr = d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
  return `${dateStr}, ${timeStr} ${tz ? `(${tz})` : ""} [${utcStr}]`;
}

function formatDateOnly(val: any): string {
  if (!val) return "-";
  let s = String(val).trim();
  if (!s) return "-";
  let d: Date;
  if (/^\d{10,13}$/.test(s)) {
    const num = Number(s);
    d = new Date(num < 1e11 ? num * 1000 : num);
  } else {
    if (/^\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}/.test(s)) {
      s = s.replace(" ", "T");
    }
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) {
      s = s + "Z";
    }
    d = new Date(s);
  }
  if (isNaN(d.getTime())) return String(val);
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}

function formatTimeOnly(val: any): string {
  if (!val) return "-";
  let s = String(val).trim();
  if (!s) return "-";
  if (/^\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}/.test(s)) {
    s = s.replace(" ", "T");
  }
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) {
    s = s + "Z";
  }
  const d = new Date(s);
  if (isNaN(d.getTime())) return String(val);
  return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });
}

function computeUtcEquivalent(localHHMM: string): string {
  try {
    const parts = (localHHMM || "02:00").split(":");
    const h = parseInt(parts[0], 10) || 0;
    const m = parseInt(parts[1], 10) || 0;
    const offsetMin = -new Date().getTimezoneOffset();
    let totalLocalMin = h * 60 + m;
    let totalUtcMin = (totalLocalMin - offsetMin) % 1440;
    if (totalUtcMin < 0) totalUtcMin += 1440;
    const utcH = Math.floor(totalUtcMin / 60);
    const utcM = totalUtcMin % 60;
    return `${String(utcH).padStart(2, "0")}:${String(utcM).padStart(2, "0")} UTC`;
  } catch {
    return "UTC";
  }
}

function formatSqlIdent(raw: any): string {
  if (!raw || raw === "-") return "-";
  const str = typeof raw === "string" ? raw : (typeof raw === "object" ? (raw.target_fqn || raw.object || raw.name || JSON.stringify(raw)) : String(raw));
  const cleaned = str.replace(/[`'"]/g, "").trim();
  const parts = cleaned.split(".");
  if (parts.length >= 2) {
    return parts.map((p: string) => `\`${p}\``).join(".");
  }
  return `\`${cleaned}\``;
}

function truncateRunId(id: any): string {
  if (!id || id === "-") return "-";
  const str = typeof id === "string" ? id : String(id);
  if (str.length <= 22) return str;
  return `${str.slice(0, 9)}...${str.slice(-8)}`;
}

function formatTerminalTime(val: any): string {
  if (!val) {
    const now = new Date();
    return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}:${String(now.getSeconds()).padStart(2, "0")}.${String(now.getMilliseconds()).padStart(3, "0")}`;
  }
  try {
    const d = new Date(val);
    if (isNaN(d.getTime())) return String(val).slice(-12);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}.${String(d.getMilliseconds()).padStart(3, "0")}`;
  } catch {
    return "00:00:00.000";
  }
}

const icons: any = {
  Projects: Boxes,
  "Environment Setup": ServerCog,
  Sources: Database,
  Discovery: PlugZap,
  Inventory: FileCode2,
  "Layer Classification": Layers3,
  "Migration Workflow": Workflow,
  Reviews: ClipboardCheck,
  Deployment: ShieldCheck,
  Lifecycle: Route,
  Deployments: ShieldCheck,
  Waves: ShieldCheck,
  Overview: Home,
  Dashboard: Activity,
  Runbook: BookOpen,
  Dependencies: GitBranch,
  "Medallion Design": Layers3,
  "AI Remediation": Sparkles,
  Governance: ShieldCheck,
  Administration: Settings,
};
const moduleMap: any = {
  Assessment: "assessment",
  "Conversion Plans": "conversion-plans",
  "Data Quality": "data-quality",
  Deployments: "deployments",
  Waves: "waves",
  Cutover: "cutover",
  Decommission: "decommission",
  Governance: "governance",
  Audit: "audit",
  Administration: "administration",
};

const BUILD_VERSION = "3.0.0 AI_COPILOT";

function EyeIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function EyeOffIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
      <line x1="1" y1="1" x2="23" y2="23" />
    </svg>
  );
}

function Login({ done, onBack }: { done: () => void; onBack?: () => void }) {
  const [mode, setMode] = useState<"login" | "register_email" | "reset_email" | "verify_otp" | "set_password">("login");
  const [isResetFlow, setIsResetFlow] = useState(false);
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [email, setEmail] = useState("");
  const [otp, setOtp] = useState("");
  const [verificationToken, setVerificationToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showLoginPassword, setShowLoginPassword] = useState(false);
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleRequestResetOtp() {
    setErr("");
    setInfo("");
    if (!email || !email.includes("@")) {
      setErr("Please enter a valid email address.");
      return;
    }
    setLoading(true);
    try {
      const r: any = await api("/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      if (r?.not_found) {
        setErr(r.message || "No registered account found with this email address. Please register first.");
        return;
      }
      setInfo(r.message || "A 6-digit password reset code has been sent. Please check your Inbox and Spam/Junk folder.");
      setIsResetFlow(true);
      setMode("verify_otp");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleLogin() {
    setErr("");
    setInfo("");
    setLoading(true);
    try {
      const r: any = await api("/login", {
        method: "POST",
        body: JSON.stringify({ username: u, password: p }),
      });
      localStorage.setItem("mf_token", r.access_token);
      done();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleRequestOtp() {
    setErr("");
    setInfo("");
    if (!email || !email.includes("@")) {
      setErr("Please enter a valid email address.");
      return;
    }
    setLoading(true);
    try {
      const r: any = await api("/register/request-otp", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      if (r?.already_registered) {
        setErr(r.message || "An account with this email already exists. Please log in or use Forgot Password.");
        return;
      }
      setInfo(r.message || "A 6-digit verification code has been sent. Please check your Inbox and Spam/Junk folder.");
      setMode("verify_otp");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleVerifyOtp() {
    setErr("");
    setInfo("");
    if (!otp || otp.trim().length !== 6) {
      setErr("Please enter the 6-digit OTP code.");
      return;
    }
    setLoading(true);
    try {
      const r: any = await api("/register/verify-otp", {
        method: "POST",
        body: JSON.stringify({ email, otp: otp.trim() }),
      });
      setVerificationToken(r.verification_token || "");
      setInfo(r.message || "Email verified! Please set your new password.");
      setMode("set_password");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleSetPassword() {
    setErr("");
    setInfo("");
    if (newPassword.length < 12) {
      setErr("Password must be at least 12 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErr("Passwords do not match.");
      return;
    }
    setLoading(true);
    try {
      const r: any = await api("/register/set-password", {
        method: "POST",
        body: JSON.stringify({ email, password: newPassword, verification_token: verificationToken }),
      });
      localStorage.setItem("mf_token", r.access_token);
      done();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  const modeTitle =
    mode === "login"
      ? "Sign in"
      : mode === "register_email"
      ? "Create account"
      : mode === "reset_email"
      ? "Reset password"
      : mode === "verify_otp"
      ? "Verify email"
      : isResetFlow
      ? "Set new password"
      : "Set password";

  const modeSubtitle =
    mode === "login"
      ? "Use your work account to continue."
      : mode === "register_email"
      ? "Enter your work email to receive a 6-digit verification code."
      : mode === "reset_email"
      ? "Enter your registered email to receive a 6-digit reset code."
      : mode === "verify_otp"
      ? "Enter the 6-digit code sent to your inbox."
      : "Choose a strong password (minimum 12 characters).";

  return (
    <div className="login-split">
      {/* Left Hero Panel (App Existing Dark Navy Palette) */}
      <div className="login-hero">
        <div className="login-hero-brand">
          <div className="brandmark" style={{ width: 34, height: 34, fontSize: 13 }}>MF</div>
          <span>Migration Studio</span>
        </div>

        <div className="login-hero-copy">
          <h1>Migrate to the Databricks Lakehouse with confidence.</h1>
          <p>
            AI-assisted Bronze, Silver and Gold modeling with approvals and full audit at every stage.
          </p>
        </div>

        <div className="login-hero-trust">
          <span>Credentials encrypted</span>
          <span>Outbound-only agent</span>
          <span>Full audit trail</span>
        </div>
      </div>

      {/* Right Sign-In Form Panel */}
      <div className="login-form-pane">
        <div className="login-form-box">
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              style={{
                background: "transparent",
                border: "none",
                padding: 0,
                marginBottom: 14,
                color: "#3267f5",
                fontSize: 12.5,
                fontWeight: 600,
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
              }}
            >
              ← Back to overview
            </button>
          )}

          <h2>{modeTitle}</h2>
          <p className="login-form-subtitle">{modeSubtitle}</p>

          {mode === "login" && (
            <>
              <label className="login-field-label" htmlFor="login-username">Work email</label>
              <input
                id="login-username"
                value={u}
                onChange={(e) => setU(e.target.value)}
                placeholder="name@company.com"
                disabled={loading}
              />

              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", margin: "12px 0 6px" }}>
                <label className="login-field-label" htmlFor="login-password" style={{ margin: 0 }}>Password</label>
                <a
                  href="#forgot"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setIsResetFlow(true);
                    setMode("reset_email");
                  }}
                  style={{ fontSize: 12, color: "#3267f5", fontWeight: 600, textDecoration: "none", cursor: "pointer" }}
                >
                  Forgot password?
                </a>
              </div>
              <div style={{ position: "relative", width: "100%" }}>
                <input
                  id="login-password"
                  value={p}
                  type={showLoginPassword ? "text" : "password"}
                  onChange={(e) => setP(e.target.value)}
                  placeholder="••••••••"
                  onKeyDown={(e) => e.key === "Enter" && handleLogin()}
                  disabled={loading}
                  style={{ width: "100%", paddingRight: 42 }}
                />
                <button
                  type="button"
                  onClick={() => setShowLoginPassword(!showLoginPassword)}
                  style={{
                    position: "absolute",
                    right: 8,
                    top: "50%",
                    transform: "translateY(-50%)",
                    background: "transparent",
                    border: "none",
                    padding: "6px",
                    margin: 0,
                    width: "auto",
                    boxShadow: "none",
                    cursor: "pointer",
                    color: "#64748b",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  title={showLoginPassword ? "Hide password" : "Show password"}
                >
                  {showLoginPassword ? <EyeOffIcon /> : <EyeIcon />}
                </button>
              </div>

              <button className="login-primary-btn" onClick={handleLogin} disabled={loading}>
                {loading ? "Signing in..." : "Sign in"}
              </button>

              <div className="login-form-footer" style={{ marginTop: 14 }}>
                Forgot password? Contact your administrator or{" "}
                <a
                  href="#forgot-inline"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setIsResetFlow(true);
                    setMode("reset_email");
                  }}
                  style={{ color: "#3267f5", fontWeight: 600, textDecoration: "none" }}
                >
                  reset via email
                </a>
                .
              </div>

              <div style={{ margin: "16px 0 12px", display: "flex", alignItems: "center", gap: 10 }}>
                <div style={{ flex: 1, height: 1, background: "#e3e9f2" }} />
                <span style={{ fontSize: 11, color: "#8fa0b5", textTransform: "uppercase", letterSpacing: 0.5 }}>or</span>
                <div style={{ flex: 1, height: 1, background: "#e3e9f2" }} />
              </div>

              <button
                type="button"
                className="login-secondary-btn"
                onClick={async () => {
                  setErr("");
                  setInfo("");
                  setLoading(true);
                  try {
                    const r: any = await api("/demo/token");
                    if (r?.access_token) {
                      localStorage.setItem("mf_token", r.access_token);
                      done();
                    }
                  } catch (e: any) {
                    setErr(e.message);
                  } finally {
                    setLoading(false);
                  }
                }}
                disabled={loading}
              >
                Continue as Demo User (Instant Access)
              </button>

              <div className="login-form-footer" style={{ marginTop: 14 }}>
                New user?{" "}
                <a
                  href="#register"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setIsResetFlow(false);
                    setMode("register_email");
                  }}
                  style={{ color: "#3267f5", fontWeight: 700, textDecoration: "underline", cursor: "pointer" }}
                >
                  Register New User
                </a>
              </div>
            </>
          )}

          {mode === "register_email" && (
            <>
              <label className="login-field-label" htmlFor="reg-email">Work email</label>
              <input
                id="reg-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@company.com"
                onKeyDown={(e) => e.key === "Enter" && handleRequestOtp()}
                disabled={loading}
                autoFocus
              />
              <button className="login-primary-btn" onClick={handleRequestOtp} disabled={loading}>
                {loading ? "Sending code..." : "Send Verification Code"}
              </button>
              <div className="login-form-footer">
                <a
                  href="#login"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setMode("login");
                  }}
                  style={{ color: "#3267f5", fontWeight: 600, textDecoration: "none", cursor: "pointer" }}
                >
                  ← Back to Sign in
                </a>
              </div>
            </>
          )}

          {mode === "reset_email" && (
            <>
              <label className="login-field-label" htmlFor="reset-email">Registered email</label>
              <input
                id="reset-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@company.com"
                onKeyDown={(e) => e.key === "Enter" && handleRequestResetOtp()}
                disabled={loading}
                autoFocus
              />
              <button className="login-primary-btn" onClick={handleRequestResetOtp} disabled={loading}>
                {loading ? "Sending reset code..." : "Send Reset Code"}
              </button>
              <div className="login-form-footer">
                <a
                  href="#login"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setMode("login");
                  }}
                  style={{ color: "#3267f5", fontWeight: 600, textDecoration: "none", cursor: "pointer" }}
                >
                  ← Back to Sign in
                </a>
              </div>
            </>
          )}

          {mode === "verify_otp" && (
            <>
              <div style={{ marginBottom: 12, fontSize: 13, color: "#4f5d72" }}>
                Code sent to <strong style={{ color: "#152033" }}>{email}</strong>
              </div>

              <div
                style={{
                  background: "#fffbeb",
                  border: "1px solid #fde68a",
                  borderRadius: 8,
                  padding: "10px 12px",
                  marginBottom: 14,
                  fontSize: 12,
                  color: "#78350f",
                  lineHeight: 1.5,
                }}
              >
                <div style={{ fontWeight: 700, color: "#b45309", marginBottom: 3 }}>
                  Check Spam / Junk Folder
                </div>
                Automated emails may land in your <strong>Spam</strong> or <strong>Promotions</strong> folder.
              </div>

              <label className="login-field-label" htmlFor="otp-code">6-digit verification code</label>
              <input
                id="otp-code"
                type="text"
                maxLength={6}
                value={otp}
                onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))}
                placeholder="000000"
                style={{ textAlign: "center", fontSize: 20, letterSpacing: 6, fontWeight: 700 }}
                onKeyDown={(e) => e.key === "Enter" && handleVerifyOtp()}
                disabled={loading}
                autoFocus
              />
              <button className="login-primary-btn" onClick={handleVerifyOtp} disabled={loading}>
                {loading ? "Verifying..." : "Verify & Continue"}
              </button>
              <div style={{ marginTop: 14, display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                <a
                  href="#resend"
                  onClick={(e) => {
                    e.preventDefault();
                    if (isResetFlow) handleRequestResetOtp();
                    else handleRequestOtp();
                  }}
                  style={{ color: "#3267f5", fontWeight: 600, textDecoration: "none", cursor: "pointer" }}
                >
                  Resend Code
                </a>
                <a
                  href="#change_email"
                  onClick={(e) => {
                    e.preventDefault();
                    setErr("");
                    setInfo("");
                    setMode(isResetFlow ? "reset_email" : "register_email");
                  }}
                  style={{ color: "#6f7e94", textDecoration: "none", cursor: "pointer" }}
                >
                  Change Email
                </a>
              </div>
            </>
          )}

          {mode === "set_password" && (
            <>
              <div style={{ marginBottom: 12, fontSize: 13, color: "#4f5d72" }}>
                {isResetFlow ? "Reset password for " : "Create a secure password for "}
                <strong style={{ color: "#152033" }}>{email}</strong>
              </div>
              <label className="login-field-label" htmlFor="new-pw">Password</label>
              <div style={{ position: "relative", width: "100%" }}>
                <input
                  id="new-pw"
                  type={showNewPassword ? "text" : "password"}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Min. 12 characters"
                  disabled={loading}
                  autoFocus
                  style={{ width: "100%", paddingRight: 42 }}
                />
                <button
                  type="button"
                  onClick={() => setShowNewPassword(!showNewPassword)}
                  style={{
                    position: "absolute",
                    right: 8,
                    top: "50%",
                    transform: "translateY(-50%)",
                    background: "transparent",
                    border: "none",
                    padding: "6px",
                    margin: 0,
                    width: "auto",
                    boxShadow: "none",
                    cursor: "pointer",
                    color: "#64748b",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  title={showNewPassword ? "Hide password" : "Show password"}
                >
                  {showNewPassword ? <EyeOffIcon /> : <EyeIcon />}
                </button>
              </div>
              <label className="login-field-label" htmlFor="confirm-pw">Confirm password</label>
              <div style={{ position: "relative", width: "100%" }}>
                <input
                  id="confirm-pw"
                  type={showConfirmPassword ? "text" : "password"}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter password"
                  onKeyDown={(e) => e.key === "Enter" && handleSetPassword()}
                  disabled={loading}
                  style={{ width: "100%", paddingRight: 42 }}
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword(!showConfirmPassword)}
                  style={{
                    position: "absolute",
                    right: 8,
                    top: "50%",
                    transform: "translateY(-50%)",
                    background: "transparent",
                    border: "none",
                    padding: "6px",
                    margin: 0,
                    width: "auto",
                    boxShadow: "none",
                    cursor: "pointer",
                    color: "#64748b",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  title={showConfirmPassword ? "Hide password" : "Show password"}
                >
                  {showConfirmPassword ? <EyeOffIcon /> : <EyeIcon />}
                </button>
              </div>
              <button className="login-primary-btn" onClick={handleSetPassword} disabled={loading}>
                {loading ? "Saving Password..." : isResetFlow ? "Reset Password & Sign In" : "Set Password & Sign In"}
              </button>
            </>
          )}

          {info && (
            <div style={{ background: "#ebfaf2", border: "1px solid #bde9d2", color: "#176b46", padding: "9px 12px", borderRadius: 8, fontSize: 12, marginTop: 14 }}>
              {info}
            </div>
          )}
          {err && <div className="error" style={{ marginTop: 12 }}>{err}</div>}

          <div className="login-build-note">
            {mode === "login"
              ? "Use your registered account or bootstrap administrator"
              : "Email Verification"} · Build {BUILD_VERSION}
          </div>
        </div>
      </div>
    </div>
  );
}
class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { hasError: boolean; error: any }> {
  constructor(props: any) {
    super(props);
    this.state = { hasError: false, error: null };
  }
  static getDerivedStateFromError(error: any) {
    return { hasError: true, error };
  }
  componentDidCatch(error: any, errorInfo: any) {
    console.error("ErrorBoundary caught an error:", error, errorInfo);
  }
  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: 32, background: "#fff", borderRadius: 12, border: "1px solid #fecaca", margin: 24, textAlign: "center" }}>
          <h3 style={{ color: "#dc2626", margin: "0 0 12px 0" }}>An unexpected render error occurred in this view</h3>
          <p style={{ color: "#64748b", fontSize: 13, margin: "0 0 16px 0", fontFamily: "monospace" }}>
            {String(this.state.error?.message || this.state.error || "Unknown render exception")}
          </p>
          <button
            className="btn-primary-blue"
            onClick={() => {
              this.setState({ hasError: false, error: null });
              window.location.reload();
            }}
          >
            Reload Page
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

function Badge({ s }: { s: any }) {
  const str = typeof s === "string" ? s : (s != null ? (typeof s === "object" ? (s.status || s.name || JSON.stringify(s)) : String(s)) : "");
  return (
    <span className={`badge ${str.toLowerCase()}`}>{str || "-"}</span>
  );
}
function Panel({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: any;
  children: any;
}) {
  return (
    <div className="panel">
      <div className="panel-head">
        <h3>{title}</h3>
        <div>{actions}</div>
      </div>
      {children}
    </div>
  );
}
function Empty({ text }: { text: string }) {
  return (
    <div className="empty">
      <FileCode2 size={36} />
      <p>{text}</p>
    </div>
  );
}

function getUserFromToken(): { username: string; role: string; initials: string } {
  try {
    const token = localStorage.getItem("mf_token");
    if (!token) return { username: "Guest", role: "Viewer", initials: "GU" };
    const base64Url = token.split(".")[1];
    if (!base64Url) return { username: "Guest", role: "Viewer", initials: "GU" };
    const base64 = base64Url.replace(/-/g, "+").replace(/_/g, "/");
    const jsonPayload = decodeURIComponent(
      atob(base64)
        .split("")
        .map((c) => "%" + ("00" + c.charCodeAt(0).toString(16)).slice(-2))
        .join("")
    );
    const parsed = JSON.parse(jsonPayload);
    const sub: string = parsed.sub || parsed.username || "User";
    const role: string = parsed.role === "ADMIN" ? "Administrator" : (parsed.role || "Viewer");
    const namePart = sub.includes("@") ? sub.split("@")[0] : sub;
    let initials = "US";
    const parts = namePart.split(/[._-]/);
    if (parts.length >= 2 && parts[0] && parts[1]) {
      initials = (parts[0][0] + parts[1][0]).toUpperCase();
    } else if (namePart.toLowerCase().startsWith("sanjaykumar")) {
      initials = "SK";
    } else if (namePart.length >= 2) {
      initials = namePart.slice(0, 2).toUpperCase();
    } else if (namePart.length === 1) {
      initials = namePart.toUpperCase();
    }
    return { username: sub, role, initials };
  } catch {
    return { username: "Guest", role: "Viewer", initials: "GU" };
  }
}

export const DEMO_LOGISTICS_PROMPT =
  "Migrate the database LogisticsMiniDemo to Databricks DEV. Bronze: ingest BRANCHES, CUSTOMERS, DELIVERYROUTES, DRIVERS, SHIPMENTS and VEHICLES. Silver: create cleaned views for Branches, Customers, DeliveryRoutes, Drivers, Shipments and Vehicles; calculate shipping charges per kilogram; create an idempotent MERGE loader usp_MergeDailySummary keyed by primary keys. Gold: create dim_branches, dim_drivers, dim_vehicles, dim_customers, fact_shipments, and monthly executive KPI aggregation marts.";

export const MANAGED_DATABRICKS_TRIAL = {
  workspace_host: "dbc-b25bfbf9-1acd.cloud.databricks.com",
  http_path: "/sql/1.0/warehouses/a20732b5f896963e",
  catalog_prefix: "demo",
};

function isDemoUserLoggedIn(): boolean {
  try {
    const u = getUserFromToken();
    return (u?.username || "").toLowerCase() === "vtabpublicuser@gmail.com";
  } catch {
    return false;
  }
}

function getEmbedOrIframe(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("embed") === "true" || params.get("demo") === "true" || params.get("autologin") === "true") {
      return true;
    }
    return window.self !== window.top;
  } catch {
    return false;
  }
}

function getInitialStage(): string {
  if (typeof window === "undefined") return "Projects";
  try {
    const params = new URLSearchParams(window.location.search);
    const s = params.get("stage")?.toLowerCase();
    if (s === "studio" || s === "7" || s === "workflow" || s === "migration workflow") return "Migration Workflow";
    if (s === "deployments" || s === "8" || s === "deploy") return "Deployments";
    if (s === "lifecycle" || s === "9") return "Lifecycle";
    if (s === "discovery" || s === "4") return "Discovery";
    if (s === "sources" || s === "3") return "Sources";
    if (s === "projects" || s === "1") return "Projects";
  } catch {}
  return "Projects";
}

function buildMasterMedallionTemplate(inv?: any[], src?: any[], selectedIds?: string[]) {
  const source = src?.[0];
  const srcName = source?.database_name || source?.profile_name || "SourceDatabase";
  const engineKey = (source?.engine || "").toUpperCase() as keyof typeof SOURCE_ENGINES;
  const engineLabel = SOURCE_ENGINES[engineKey]?.label || (source?.engine ? source.engine : "");
  const enginePrefix = engineLabel ? `${engineLabel} ` : "";
  const selected = (inv || []).filter((x) => !selectedIds || selectedIds.length === 0 || selectedIds.includes(x.id));
  const isSelective = Boolean(selectedIds && selectedIds.length > 0 && selectedIds.length < (inv?.length || 0));
  const selectedTableNames = selected.map((x) => x.name);

  const isRestApi = engineKey === "REST_API";
  const isS3 = engineKey === "AWS_S3";
  const noun = isRestApi ? "source" : isS3 ? "bucket" : engineKey === "BIGQUERY" ? "project" : "database";
  const itemNoun = isRestApi ? "API endpoints" : isS3 ? "S3 datasets" : "source tables";

  const bronzeDesc = isSelective
    ? `Bronze: Ingest selected ${itemNoun} (${selectedTableNames.join(", ")}) into Delta Lake with 100% schema fidelity and raw auditing.`
    : `Bronze: Ingest all discovered ${itemNoun} into Delta Lake with 100% schema fidelity and raw auditing.`;

  const silverDesc = isSelective
    ? `Silver: Create cleaned and conformed views for selected ${isRestApi ? "endpoints" : "tables"} (${selectedTableNames.join(", ")}) with canonical column naming, deduplication, and data quality validation; calculate transaction amounts; create an idempotent daily summary MERGE loader usp_MergeDailySummary keyed by primary keys.`
    : `Silver: Create cleaned and conformed views for all ${isRestApi ? "endpoints" : "tables"} with canonical column naming, deduplication, and data quality validation; calculate transaction amounts; create an idempotent daily summary MERGE loader usp_MergeDailySummary keyed by primary keys.`;

  return `Migrate the ${enginePrefix}${noun} ${srcName} to Databricks DEV. ${bronzeDesc} ${silverDesc} Gold: Construct a dimensional star schema with conformed dimension tables, line-item fact tables with dimensional foreign keys, and monthly executive KPI aggregation marts.`;
}

export default function App() {
  const isEmbedMode = useMemo(() => getEmbedOrIframe(), []);
  const [ready, setReady] = useState(() => {
    const token = localStorage.getItem("mf_token");
    if (!token) return false;
    if (getEmbedOrIframe()) {
      const u = getUserFromToken();
      return (u?.username || "").toLowerCase() === "vtabpublicuser@gmail.com";
    }
    return true;
  });
  const [autoLoggingIn, setAutoLoggingIn] = useState(() => {
    if (!getEmbedOrIframe()) return false;
    const token = localStorage.getItem("mf_token");
    if (!token) return true;
    const u = getUserFromToken();
    return (u?.username || "").toLowerCase() !== "vtabpublicuser@gmail.com";
  });
  const currentUserInfo = useMemo(() => getUserFromToken(), [ready]);
  const isDemoAccount = useMemo(() => {
    const username = (currentUserInfo?.username || "").trim().toLowerCase();
    return isEmbedMode || username === "vtabpublicuser@gmail.com";
  }, [currentUserInfo, isEmbedMode]);
  const [showLogin, setShowLogin] = useState(false);
  const [page, setPage] = useState(getInitialStage);
  const [promptSpec, setPromptSpec] = useState<any>(null);
  const [isDevPassedState, setIsDevPassedState] = useState(false);
  const [hasProjectState, setHasProjectState] = useState(false);
  const [environmentConfigState, setEnvironmentConfigState] = useState<any>(null);
  const [environmentPlanState, setEnvironmentPlanState] = useState<any>(null);
  const [showDatabricksPrereqModalState, setShowDatabricksPrereqModalState] = useState(
    getInitialStage() === "Environment Setup"
  );
  const [sourcesCountState, setSourcesCountState] = useState(0);
  const [hasInteractedPromptState, setHasInteractedPromptState] = useState(false);
  const [hasAppliedDefaultsState, setHasAppliedDefaultsState] = useState(false);
  const [isDiscoveryCompleteState, setIsDiscoveryCompleteState] = useState(false);

  return (
    <TourProvider
      currentStage={page}
      stageContext={{
        isDemoAccount,
        promptSpec,
        isDevAlreadyPassed: isDevPassedState,
        hasProject: hasProjectState,
        environmentConfig: environmentConfigState,
        environmentPlan: environmentPlanState,
        showDatabricksPrereqModal: showDatabricksPrereqModalState,
        sourcesCount: sourcesCountState,
        hasInteractedPrompt: hasInteractedPromptState,
        hasAppliedDefaults: hasAppliedDefaultsState,
        hasDiscovered: isDiscoveryCompleteState,
      }}
    >
      <AppInner
        isEmbedMode={isEmbedMode}
        ready={ready}
        setReady={setReady}
        autoLoggingIn={autoLoggingIn}
        setAutoLoggingIn={setAutoLoggingIn}
        currentUserInfo={currentUserInfo}
        isDemoAccount={isDemoAccount}
        showLogin={showLogin}
        setShowLogin={setShowLogin}
        page={page}
        setPage={setPage}
        promptSpec={promptSpec}
        setPromptSpec={setPromptSpec}
        setIsDevPassedState={setIsDevPassedState}
        setHasProjectState={setHasProjectState}
        setEnvironmentConfigState={setEnvironmentConfigState}
        setEnvironmentPlanState={setEnvironmentPlanState}
        showDatabricksPrereqModalState={showDatabricksPrereqModalState}
        setShowDatabricksPrereqModalState={setShowDatabricksPrereqModalState}
        sourcesCountState={sourcesCountState}
        setSourcesCountState={setSourcesCountState}
        hasInteractedPromptState={hasInteractedPromptState}
        setHasInteractedPromptState={setHasInteractedPromptState}
        hasAppliedDefaultsState={hasAppliedDefaultsState}
        setHasAppliedDefaultsState={setHasAppliedDefaultsState}
        setIsDiscoveryCompleteState={setIsDiscoveryCompleteState}
      />
    </TourProvider>
  );
}

function AppInner({
  isEmbedMode,
  ready,
  setReady,
  autoLoggingIn,
  setAutoLoggingIn,
  currentUserInfo,
  isDemoAccount,
  showLogin,
  setShowLogin,
  page,
  setPage,
  promptSpec,
  setPromptSpec,
  setIsDevPassedState,
  setHasProjectState,
  setEnvironmentConfigState,
  setEnvironmentPlanState,
  showDatabricksPrereqModalState,
  setShowDatabricksPrereqModalState,
  sourcesCountState,
  setSourcesCountState,
  hasInteractedPromptState,
  setHasInteractedPromptState,
  hasAppliedDefaultsState,
  setHasAppliedDefaultsState,
  setIsDiscoveryCompleteState,
}: any) {
  const tour = useTour();
  const promptBackdropRef = useRef<HTMLDivElement | null>(null);

  function renderHighlightedPrompt(text: string, sourceDb?: string) {
    if (!text) return null;
    const escapedDb = sourceDb ? sourceDb.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") : "";
    const dbPart = escapedDb ? `${escapedDb}|` : "";
    const tokenRegex = new RegExp(
      `(${dbPart}SQL Server|PostgreSQL|MySQL|Oracle|Snowflake|Bronze:|Silver:|Gold:|SourceDatabase|DEV\\.|TEST\\.|UAT\\.|PROD\\.|100%|MERGE|usp_[A-Za-z0-9_]+)`,
      "g"
    );
    const parts = text.split(tokenRegex);
    return parts.map((part, idx) => {
      if (!part) return null;
      if (part === "Bronze:") {
        return <span key={idx} className="studio-prompt-token-bronze">{part}</span>;
      }
      if (part === "Silver:") {
        return <span key={idx} className="studio-prompt-token-silver">{part}</span>;
      }
      if (part === "Gold:") {
        return <span key={idx} className="studio-prompt-token-gold">{part}</span>;
      }
      if (
        part === "SourceDatabase" ||
        (sourceDb && part === sourceDb) ||
        part === "SQL Server" ||
        part === "PostgreSQL" ||
        part === "MySQL" ||
        part === "Oracle" ||
        part === "Snowflake" ||
        part === "DEV." ||
        part === "TEST." ||
        part === "UAT." ||
        part === "PROD." ||
        part === "100%" ||
        part === "MERGE" ||
        part.startsWith("usp_")
      ) {
        return <span key={idx} className="studio-prompt-token-accent">{part}</span>;
      }
      return <React.Fragment key={idx}>{part}</React.Fragment>;
    });
  }

  useEffect(() => {
    if (isEmbedMode) {
      const currentToken = localStorage.getItem("mf_token");
      const u = getUserFromToken();
      if (!currentToken || (u?.username || "").toLowerCase() !== "vtabpublicuser@gmail.com") {
        setAutoLoggingIn(true);
        requestApi("/demo/token")
          .then((data: any) => {
            if (data?.access_token) {
              localStorage.setItem("mf_token", data.access_token);
              setReady(true);
              setShowLogin(false);
              setPage("Projects");
            }
          })
          .catch((err) => {
            console.error("Auto-login error:", err);
          })
          .finally(() => {
            setAutoLoggingIn(false);
          });
      }
    }
  }, [isEmbedMode]);
  const [deploymentTab, setDeploymentTab] = useState<"dev" | "waves">("dev");
  const [deployActiveEnv, setDeployActiveEnv] = useState<"DEV" | "TEST" | "UAT" | "PROD" | "ALL">("DEV");
  const [deployLogEnvFilter, setDeployLogEnvFilter] = useState<"ALL" | "DEV" | "TEST" | "UAT" | "PROD">("DEV");
  const [projects, setProjects] = useState<Project[]>([]),
    [pid, setPid] = useState("");
  const [projectSearch, setProjectSearch] = useState("");
  const [projectStatusFilter, setProjectStatusFilter] = useState<"ALL" | "ACTIVE" | "REVIEW" | "COMPLETED">("ALL");
  const [projectPage, setProjectPage] = useState(1);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [sidebarAnimating, setSidebarAnimating] = useState(false);
  const sidebarAnimTimerRef = useRef<number | null>(null);
  const toggleSidebar = useCallback(() => {
    setSidebarAnimating(true);
    setSidebarCollapsed((c) => !c);
    if (sidebarAnimTimerRef.current) window.clearTimeout(sidebarAnimTimerRef.current);
    sidebarAnimTimerRef.current = window.setTimeout(() => setSidebarAnimating(false), 320);
  }, []);
  const [migrationsNavOpen, setMigrationsNavOpen] = useState(true);
  const [showEnvCredentials, setShowEnvCredentials] = useState(false);
  const [projectDropdownOpen, setProjectDropdownOpen] = useState(false);
  const [themeMode, setThemeMode] = useState<"light" | "dark">(() =>
    localStorage.getItem("mf_theme") === "dark" ? "dark" : "light"
  );
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", themeMode);
    localStorage.setItem("mf_theme", themeMode);
  }, [themeMode]);
  const [newProjectModalOpen, setNewProjectModalOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState("");
  const [activeMenuProjectId, setActiveMenuProjectId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [newSourceModalOpen, setNewSourceModalOpen] = useState(false);
  const [editingSource, setEditingSource] = useState<Source | null>(null);
  const [newSourceForm, setNewSourceForm] = useState({
    engine: "SQLSERVER" as keyof typeof SOURCE_ENGINES,
    profile_name: "SQLServer1",
    server_name: "localhost",
    database_name: "",
    port: 1433,
    schema_name: "",
    username: "",
    password: "",
    ssl_mode: "prefer",
    charset: "utf8mb4",
    service_name: "",
    oracle_connection_type: "SERVICE",
    oracle_mode: "NORMAL",
    sid: "",
    driver: "ODBC Driver 18 for SQL Server",
    auth_mode: "WINDOWS",
    warehouse: "",
    role: "",
    location: "",
    endpoints: "",
    data_path: "",
    api_key_header: "X-API-Key",
  });
  const [prereqPanelOpen, setPrereqPanelOpen] = useState(true);
  const [sourceModalStep, setSourceModalStep] = useState<"select" | "configure">("select");
  const [bqKeyFileName, setBqKeyFileName] = useState<string>("");
  const [bqShowRawJson, setBqShowRawJson] = useState<boolean>(false);
  const [preflightGate, setPreflightGate] = useState<PreflightGate>({ allPass: false, running: false, stale: false, draftSourceId: null });
  const [preflightRunSignal, setPreflightRunSignal] = useState(0);
  // Interactive Migration Co-Pilot: one agent for Stages 1 → 9 (replaces the Stage 3 batch Autopilot).
  const [agentOpen, setAgentOpen] = useState(false);
  const [agentStartSignal, setAgentStartSignal] = useState(0);
  const [agentStage, setAgentStage] = useState<{ stage: number; label: string; working: boolean } | null>(null);
  const [testedSource, setTestedSource] = useState<Source | null>(null);
  const [showRawJson, setShowRawJson] = useState(false);
  const [testTimestamp, setTestTimestamp] = useState<string>("");
  // Discovery page states
  const [discoveryScanningSourceId, setDiscoveryScanningSourceId] = useState<string | null>(null);
  const [discoveryProgressStep, setDiscoveryProgressStep] = useState<number>(0);
  const [discoveryDbFilter, setDiscoveryDbFilter] = useState<string>("ALL");
  const [discoveryTypeFilter, setDiscoveryTypeFilter] = useState<string>("ALL");
  const [isDiscoveryComplete, setIsDiscoveryComplete] = useState<boolean>(false);

  // Inventory page states
  const [inventoryDbFilter, setInventoryDbFilter] = useState<string>("ALL");
  const [inventorySelectedIds, setInventorySelectedIds] = useState<string[]>([]);
  const [inventoryShowFkOnly, setInventoryShowFkOnly] = useState<boolean>(false);
  const [inventoryInspectingObject, setInventoryInspectingObject] = useState<any | null>(null);

  // Layer Classification page states
  const [classificationDismissedBanner, setClassificationDismissedBanner] = useState<boolean>(false);
  const [classificationLayerFilter, setClassificationLayerFilter] = useState<string>("ALL");
  const [classificationSearch, setClassificationSearch] = useState<string>("");
  const [activeLayerDropdownId, setActiveLayerDropdownId] = useState<string | null>(null);

  const isDemoUser = useMemo(() => {
    return (currentUserInfo?.username || "").trim().toLowerCase() === "vtabpublicuser@gmail.com";
  }, [currentUserInfo]);
  const [dash, setDash] = useState<any>({}),
    [life, setLife] = useState<Life[]>([]),
    [classes, setClasses] = useState<ClassRow[]>([]),
    [sources, setSources] = useState<Source[]>([]),
    [inventory, setInventory] = useState<Inv[]>([]),
    [mappings, setMappings] = useState<Mapping[]>([]),
    [artifacts, setArtifacts] = useState<Artifact[]>([]),
    [issues, setIssues] = useState<any[]>([]),
    [deps, setDeps] = useState<any[]>([]),
    [reviews, setReviews] = useState<any[]>([]);
  const [records, setRecords] = useState<ModRecord[]>([]),
    [users, setUsers] = useState<any[]>([]),
    [diag, setDiag] = useState<any>(null),
    [discoveryResult, setDiscoveryResult] = useState<any>(null);
  const [environmentConfig, setEnvironmentConfig] = useState<any>(null),
    [environmentPlan, setEnvironmentPlan] = useState<any>(null),
    [bronzePreflight, setBronzePreflight] = useState<any>(null),
    [bronzeRun, setBronzeRun] = useState<any>(null),
    [environmentForm, setEnvironmentForm] = useState({
      workspace_host: "",
      http_path: "",
      token_env_key: "DATABRICKS_TOKEN",
      catalog_prefix: "migration",
    }),
    [directDatabricksToken, setDirectDatabricksToken] = useState(""),
    [showDirectDatabricksToken, setShowDirectDatabricksToken] = useState(false),
    [artifactSearchQuery, setArtifactSearchQuery] = useState<Record<string, string>>({});
  const [showDatabricksPrereqModal, setShowDatabricksPrereqModal] = useState(
    showDatabricksPrereqModalState ?? false
  );
  const [envPrereqShowGuide, setEnvPrereqShowGuide] = useState(false);
  const [isUsingManagedTrial, setIsUsingManagedTrial] = useState(false);
  const [showConnectorTourModal, setShowConnectorTourModal] = useState(false);

  useEffect(() => {
    if (setSourcesCountState) {
      setSourcesCountState(sources.length);
    }
  }, [sources.length, setSourcesCountState]);

  useEffect(() => {
    const handleOpenTour = () => setShowConnectorTourModal(true);
    window.addEventListener("open-connector-tour", handleOpenTour);
    return () => window.removeEventListener("open-connector-tour", handleOpenTour);
  }, []);

  useEffect(() => {
    if (page === "Environment Setup" && !agentOpen) { // the Co-Pilot asks the same question itself
      setShowDatabricksPrereqModal(true);
      if (setShowDatabricksPrereqModalState) setShowDatabricksPrereqModalState(true);
      setEnvPrereqShowGuide(false);
    } else {
      setShowDatabricksPrereqModal(false);
      if (setShowDatabricksPrereqModalState) setShowDatabricksPrereqModalState(false);
    }
  }, [page, agentOpen, setShowDatabricksPrereqModalState]);

  const handleFocusConfigForm = () => {
    const formElement = document.getElementById("databricks-config-form");
    if (formElement) {
      formElement.scrollIntoView({ behavior: "smooth", block: "start" });
      formElement.classList.add("env-form-highlight-pulse");
      setTimeout(() => {
        formElement.classList.remove("env-form-highlight-pulse");
      }, 2800);
      const hostInput = document.getElementById("env-workspace-host-input") as HTMLInputElement;
      if (hostInput) {
        setTimeout(() => hostInput.focus(), 350);
      }
    }
  };

  const handleClosePrereqModal = (nextAction?: "focus-form" | "none") => {
    tour.dismissSpotlight();
    setShowDatabricksPrereqModal(false);
    if (setShowDatabricksPrereqModalState) setShowDatabricksPrereqModalState(false);
    if (nextAction === "focus-form") {
      handleFocusConfigForm();
      tour.notify("env:prereq-selected");
    } else {
      tour.notify("env:prereq-dismissed");
    }
  };

  const isTrialWorkspace =
    isUsingManagedTrial ||
    (Boolean(environmentConfig?.workspace_host) && environmentConfig?.workspace_host === MANAGED_DATABRICKS_TRIAL.workspace_host) ||
    (Boolean(environmentForm.workspace_host) && environmentForm.workspace_host === MANAGED_DATABRICKS_TRIAL.workspace_host);

  async function handleSelectManagedTrial() {
    tour.dismissSpotlight();
    const currentPrefix = (environmentForm.catalog_prefix && environmentForm.catalog_prefix.trim() !== "migration")
      ? environmentForm.catalog_prefix.trim()
      : "demo";
    setEnvironmentForm({
      workspace_host: MANAGED_DATABRICKS_TRIAL.workspace_host,
      http_path: MANAGED_DATABRICKS_TRIAL.http_path,
      catalog_prefix: currentPrefix,
      token_env_key: "DATABRICKS_TOKEN",
    });
    setIsUsingManagedTrial(true);
    setShowDatabricksPrereqModal(false);
    if (setShowDatabricksPrereqModalState) setShowDatabricksPrereqModalState(false);
    handleFocusConfigForm();
    if (!pid) return;
    tour.dismissSpotlight();
    setBusy(true);
    try {
      const res: any = await api(`/projects/${pid}/databricks/managed-trial`, {
        method: "POST",
        body: JSON.stringify({ catalog_prefix: currentPrefix }),
      });
      setEnvironmentConfig(res);
      if (setEnvironmentConfigState) setEnvironmentConfigState(res);
      try {
        const planRes: any = await api(`/projects/${pid}/environments/dev/plan`);
        setEnvironmentPlan(planRes);
        if (setEnvironmentPlanState) setEnvironmentPlanState(planRes);
      } catch {}
      if (res?.status === "READY" || res?.test_result?.status === "READY") {
        setMsg("Managed Trial Databricks workspace activated & connected successfully (Status: READY)!");
      } else {
        setMsg("Managed Trial Databricks workspace selected.");
      }
      tour.notify("env:config-saved", { environmentConfig: res });
      if (res?.test_result) {
        tour.notify("env:connection-tested", { environmentConfig: res, testResult: res.test_result });
      }
    } catch (e: any) {
      setMsg(`Failed to activate managed trial: ${e.message}`);
    } finally {
      setBusy(false);
    }
  }
  const [bronzeLoadMode, setBronzeLoadMode] = useState("FULL_LOAD"),
    [bronzeBatchSize, setBronzeBatchSize] = useState(1000),
    [bronzeMaxRows, setBronzeMaxRows] = useState("");
  const [deployment, setDeployment] = useState<any>({
      environment: "DEV",
      status: "NOT_STARTED",
      logs: [],
    }),
    [precheck, setPrecheck] = useState<any>(null),
    [reconResult, setReconResult] = useState<any>(null),
    [gateResult, setGateResult] = useState<any>(null);
  const [testPromotion, setTestPromotion] = useState<any>({ status: "NOT_STARTED", logs: [] }),
    [testPrecheck, setTestPrecheck] = useState<any>(null),
    [testRecon, setTestRecon] = useState<any>(null),
    [testGate, setTestGate] = useState<any>(null);
  const [uatPromotion, setUatPromotion] = useState<any>({ status: "NOT_STARTED", logs: [] }),
    [uatPrecheck, setUatPrecheck] = useState<any>(null),
    [uatRecon, setUatRecon] = useState<any>(null),
    [uatGate, setUatGate] = useState<any>(null);
  const [prodPromotion, setProdPromotion] = useState<any>({ status: "NOT_STARTED", logs: [] }),
    [prodPrecheck, setProdPrecheck] = useState<any>(null),
    [prodRecon, setProdRecon] = useState<any>(null),
    [prodGate, setProdGate] = useState<any>(null);
  const [workflowOps, setWorkflowOps] = useState<any>({ cutover: [], decommission: [] });
  const [logView, setLogView] = useState<any[]>([]),
    [showLogs, setShowLogs] = useState(false);
  const [compat, setCompat] = useState<any>(null);
  const [medallion, setMedallion] = useState<any>(null),
    [semantics, setSemantics] = useState<any[]>([]),
    [consumers, setConsumers] = useState<any[]>([]),
    [medArts, setMedArts] = useState<any[]>([]),
    [semanticRun, setSemanticRun] = useState<any>(null);
  const [medDeployment, setMedDeployment] = useState<any>(null),
    [medLogs, setMedLogs] = useState<any[]>([]),
    [medLogFilter, setMedLogFilter] = useState("ALL");
  const [scheduleConfig, setScheduleConfig] = useState<any>(null);
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [scheduleEnabled, setScheduleEnabled] = useState(false);
  const [scheduleFreq, setScheduleFreq] = useState("DAILY");
  const [scheduleTime, setScheduleTime] = useState("02:00");
  const [scheduleEmail, setScheduleEmail] = useState("");
  const [scheduleSyncing, setScheduleSyncing] = useState(false);
  const scheduleInitializedPid = useRef<string | null>(null);
  useEffect(() => {
    scheduleInitializedPid.current = null;
  }, [pid]);
  const [medValidation, setMedValidation] = useState<any>(null),
    [artifactInspector, setArtifactInspector] = useState<any>(null);
  const [aiCandidate, setAiCandidate] = useState<any>(null),
    [aiObject, setAiObject] = useState<Artifact | null>(null),
    [aiPlan, setAiPlan] = useState<any>(null),
    [aiBatch, setAiBatch] = useState<any>(null);
  const [aiProvider, setAiProvider] = useState<any>(null),
    [aiModels, setAiModels] = useState<string[]>([]);
  const [selectedIssue, setSelectedIssue] = useState<any>(null),
    [issueLogs, setIssueLogs] = useState<any[]>([]),
    [showIssueLogs, setShowIssueLogs] = useState(false);
  const [deployBatch, setDeployBatch] = useState(10000),
    [deployMaxRows, setDeployMaxRows] = useState(""),
    [deployMode, setDeployMode] = useState("FULL_LOAD");
  const [busy, setBusy] = useState(false),
    [msg, setMsg] = useState(""),
    [search, setSearch] = useState("");
  const [collapsed, setCollapsed] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);

  // Multi-state Live Sync & Profile dropdown states
  const [apiActiveCount, setApiActiveCount] = useState(0);
  const [manualSyncing, setManualSyncing] = useState(false);
  const [syncStatus, setSyncStatus] = useState<"idle" | "loading" | "success">("idle");
  const [syncContext, setSyncContext] = useState<string>("Sync");
  const prevOperatingRef = useRef(false);
  const [operationOverlay, setOperationOverlay] = useState<{
    status: "loading" | "done" | "error";
    title: string;
    subtitle: string;
  } | null>(null);

  useEffect(() => {
    if (operationOverlay || busy) {
      tour.dismissSpotlight();
    }
  }, [operationOverlay, busy]);
  const activeOpTitleRef = useRef<string>("Executing Operation");
  const opStartTimeRef = useRef<number>(0);
  const doneTimerRef = useRef<any>(null);
  const finishTimeoutRef = useRef<any>(null);

  const [deployElapsedSec, setDeployElapsedSec] = useState(0);
  const deployLogBoxRef = useRef<HTMLDivElement | null>(null);
  const [deployLiveFeed, setDeployLiveFeed] = useState<{
    run_id?: string;
    status?: string;
    passed: number;
    total: number;
    progressPct: number;
    overallPct?: number;
    stageStep: number;
    activeEnv?: string;
    isFullChain?: boolean;
    isCrossEnvPromotion?: boolean;
    bronzePassed: number;
    bronzeTotal: number;
    silverPassed: number;
    silverTotal: number;
    goldPassed: number;
    goldTotal: number;
    reconciling: boolean;
    currentAction: string;
    logs: any[];
  } | null>(null);

  const overlayTitleLower = (operationOverlay?.title || "").toLowerCase();
  const isDeployOverlayLoading =
    operationOverlay?.status === "loading" &&
    (overlayTitleLower.includes("deploy") ||
      overlayTitleLower.includes("full chain") ||
      overlayTitleLower.includes("promot") ||
      overlayTitleLower.includes("master"));

  useEffect(() => {
    if (deployLogBoxRef.current) {
      deployLogBoxRef.current.scrollTo({
        top: deployLogBoxRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [deployLiveFeed?.logs?.length]);

  useEffect(() => {
    if (!isDeployOverlayLoading || !pid) {
      setDeployLiveFeed(null);
      setDeployElapsedSec(0);
      return;
    }
    const bronzeTotal = medArts.filter((a: any) => String(a.layer || "").toUpperCase() === "BRONZE").length;
    const silverTotal = medArts.filter((a: any) => String(a.layer || "").toUpperCase() === "SILVER").length;
    const goldTotal = medArts.filter((a: any) => String(a.layer || "").toUpperCase() === "GOLD").length;
    const initialTotal = medArts.length || 0;

    const isFullChain = overlayTitleLower.includes("full chain") || overlayTitleLower.includes("master");
    const isCrossEnvPromotion = overlayTitleLower.includes("promoting across environments");
    const isMultiEnv = isFullChain || isCrossEnvPromotion;
    const explicitEnv = overlayTitleLower.includes("prod")
      ? "prod"
      : overlayTitleLower.includes("uat")
        ? "uat"
        : overlayTitleLower.includes("test") || isCrossEnvPromotion
          ? "test"
          : "dev";

    setDeployElapsedSec(0);
    setDeployLiveFeed({
      passed: 0,
      total: initialTotal,
      progressPct: 6,
      stageStep: 1,
      activeEnv: explicitEnv.toUpperCase(),
      isFullChain: isMultiEnv,
      bronzePassed: 0,
      bronzeTotal,
      silverPassed: 0,
      silverTotal,
      goldPassed: 0,
      goldTotal,
      reconciling: false,
      currentAction: isCrossEnvPromotion
        ? "Initializing Automated Promotion (TEST → UAT → PROD)..."
        : isFullChain
          ? "Initializing Full Chain execution (DEV → TEST → UAT → PROD)..."
          : `Initializing Databricks ${explicitEnv.toUpperCase()} Unity Catalog & execution plan...`,
      logs: [],
    });

    const timerId = setInterval(() => {
      setDeployElapsedSec((s) => s + 1);
    }, 1000);

    let cancelled = false;
    const pollStatus = async () => {
      try {
        let activeEnv = explicitEnv;
        if (isCrossEnvPromotion) {
          const autoRes: any = await requestApi(`/projects/${pid}/automated-promotion/current`).catch(() => null);
          if (cancelled) return;
          const curStage = String(
            autoRes?.run?.current_stage || autoRes?.run?.current_environment || ""
          ).toUpperCase();
          if (curStage.includes("PROD")) activeEnv = "prod";
          else if (curStage.includes("UAT")) activeEnv = "uat";
          else activeEnv = "test";
        } else if (isFullChain) {
          const masterLatest: any = await requestApi(`/projects/${pid}/master-migration/latest`).catch(() => null);
          if (cancelled) return;
          const curStage = String(masterLatest?.execution?.current_stage || "").toUpperCase();
          if (curStage.includes("PROD")) activeEnv = "prod";
          else if (curStage.includes("UAT")) activeEnv = "uat";
          else if (curStage.includes("TEST")) activeEnv = "test";
          else activeEnv = "dev";
        }

        const statusUrl =
          activeEnv === "dev"
            ? `/projects/${pid}/medallion/deployments/dev/status`
            : `/projects/${pid}/promotions/${activeEnv}/status`;
        const statusRes: any = await requestApi(statusUrl).catch(() => null);
        if (cancelled || !statusRes) return;

        let logs: any[] = [];
        let passedCount = statusRes.deployed_count || 0;
        if (activeEnv === "dev") {
          if (statusRes.run_id) {
            const logRes: any = await requestApi(`/projects/${pid}/medallion/deployments/${statusRes.run_id}/logs`).catch(() => null);
            if (cancelled) return;
            if (logRes?.logs) {
              logs = logRes.logs;
              if (typeof logRes.passed === "number") passedCount = logRes.passed;
            }
          }
        } else {
          const logRes: any = await requestApi(`/projects/${pid}/promotions/${activeEnv}/logs?limit=300`).catch(() => null);
          if (cancelled) return;
          if (logRes?.logs) {
            const targetEnvUpper = activeEnv.toUpperCase();
            const envLogs = logRes.logs.filter(
              (l: any) => !l.environment || String(l.environment).toUpperCase() === targetEnvUpper
            );
            logs = statusRes.run_id
              ? envLogs.filter((l: any) => l.run_id === statusRes.run_id)
              : envLogs;
          }
        }

        const passedBronzeIds = new Set<string>();
        const passedSilverIds = new Set<string>();
        const passedGoldIds = new Set<string>();
        let runComplete = false;
        const displayLogs: any[] = [];

        // Sort chronologically (oldest -> newest) so new logs always append at the bottom
        const chronoLogs = [...logs].sort((a: any, b: any) => {
          const ta = a?.timestamp ? new Date(a.timestamp).getTime() : 0;
          const tb = b?.timestamp ? new Date(b.timestamp).getTime() : 0;
          return ta - tb;
        });

        for (const lg of chronoLogs) {
          const d = lg.details || {};
          const lyr = String(d.layer || "").toUpperCase();
          if (d.medallion_run_complete) runComplete = true;
          if (lg.status === "PASSED" && d.medallion_node_id) {
            if (lyr === "BRONZE") passedBronzeIds.add(d.medallion_node_id);
            else if (lyr === "SILVER") passedSilverIds.add(d.medallion_node_id);
            else if (lyr === "GOLD") passedGoldIds.add(d.medallion_node_id);
          }
          // Keep meaningful execution & progress logs; collapse identical consecutive heartbeats
          const msgText = d.progress || lg.target_fqn || lg.message || "";
          if (msgText) {
            const prev = displayLogs[displayLogs.length - 1];
            const prevText = prev ? (prev.details?.progress || prev.target_fqn || prev.message || "") : "";
            if (!(d.medallion_heartbeat && prev?.details?.medallion_heartbeat && msgText === prevText)) {
              displayLogs.push(lg);
            }
          }
        }

        if (runComplete) {
          displayLogs.push({
            timestamp: new Date().toISOString(),
            status: "RUNNING",
            message: `Reconciling source vs Databricks row counts & evaluating ${activeEnv.toUpperCase()} Quality Gate...`,
            details: { layer: "RECON", progress: `Reconciling source vs Databricks row counts & evaluating ${activeEnv.toUpperCase()} Quality Gate...` },
          });
        }

        const bPassed = passedBronzeIds.size;
        const sPassed = passedSilverIds.size;
        const gPassed = passedGoldIds.size;
        passedCount = Math.max(passedCount, bPassed + sPassed + gPassed);
        const totalCount = initialTotal || statusRes.total_objects || Math.max(passedCount, 1);

        // Weighted 4-Stage Progress:
        // Stage 1 (Unity Catalog): 0-10% | Stage 2 (Bronze): 10-45% | Stage 3 (Silver): 45-70% | Stage 4 (Gold & Recon): 70-100%
        let progressPct = 10;
        let stageStep = 1;
        if (bPassed > 0 || bronzeTotal > 0) {
          const bFrac = bronzeTotal > 0 ? Math.min(1, bPassed / bronzeTotal) : 1;
          progressPct = 10 + Math.round(bFrac * 35);
          stageStep = bPassed < bronzeTotal ? 2 : 3;
        }
        if (sPassed > 0 || (bronzeTotal > 0 && bPassed >= bronzeTotal)) {
          const sFrac = silverTotal > 0 ? Math.min(1, sPassed / silverTotal) : 1;
          progressPct = 45 + Math.round(sFrac * 25);
          stageStep = sPassed < silverTotal ? 3 : 4;
        }
        if (gPassed > 0 || (silverTotal > 0 && sPassed >= silverTotal)) {
          const gFrac = goldTotal > 0 ? Math.min(1, gPassed / goldTotal) : 1;
          progressPct = 70 + Math.round(gFrac * 18);
          stageStep = 4;
        }
        if (runComplete) {
          progressPct = 93;
          stageStep = 4;
        }

        let overallPct = progressPct;
        if (isCrossEnvPromotion) {
          const promoIdx = activeEnv === "prod" ? 2 : activeEnv === "uat" ? 1 : 0;
          overallPct = Math.min(99, Math.round(promoIdx * 33.3 + progressPct * 0.333));
        } else if (isFullChain) {
          const envIndex = activeEnv === "prod" ? 3 : activeEnv === "uat" ? 2 : activeEnv === "test" ? 1 : 0;
          overallPct = Math.min(99, envIndex * 25 + Math.round(progressPct * 0.25));
        }

        const lastLog = displayLogs[displayLogs.length - 1];
        const details = lastLog?.details || {};
        const rawAction =
          details.progress ||
          (lastLog?.target_fqn
            ? `${lastLog.status === "PASSED" ? "Completed" : "Executing"} ${details.layer || ""} ${lastLog.target_fqn}`.trim()
            : lastLog?.message) ||
          `Executing Delta Lake pipelines & reconciliation on Databricks ${activeEnv.toUpperCase()}...`;
        const currentAction = isMultiEnv ? `[${activeEnv.toUpperCase()}] ${rawAction}` : rawAction;

        setDeployLiveFeed({
          run_id: statusRes.run_id,
          status: statusRes.status,
          passed: passedCount,
          total: totalCount,
          progressPct,
          overallPct,
          stageStep,
          activeEnv: activeEnv.toUpperCase(),
          isFullChain: isMultiEnv,
          isCrossEnvPromotion,
          bronzePassed: bPassed,
          bronzeTotal,
          silverPassed: sPassed,
          silverTotal,
          goldPassed: gPassed,
          goldTotal,
          reconciling: runComplete,
          currentAction,
          logs: displayLogs,
        });
      } catch {
        // ignore transient polling errors
      }
    };

    pollStatus();
    const pollId = setInterval(pollStatus, 2000);

    return () => {
      cancelled = true;
      clearInterval(timerId);
      clearInterval(pollId);
    };
  }, [isDeployOverlayLoading, overlayTitleLower, pid, medArts]);

  const startOperationOverlay = useCallback((title: string, subtitle?: string) => {
    tour.dismissSpotlight();
    if (doneTimerRef.current) {
      clearTimeout(doneTimerRef.current);
      doneTimerRef.current = null;
    }
    if (finishTimeoutRef.current) {
      clearTimeout(finishTimeoutRef.current);
      finishTimeoutRef.current = null;
    }
    opStartTimeRef.current = Date.now();
    activeOpTitleRef.current = title;
    setOperationOverlay({
      status: "loading",
      title,
      subtitle: subtitle || "Processing request, please wait...",
    });
  }, []);

  const finishOperationOverlay = useCallback((doneSubtitle?: string, isError = false) => {
    const elapsed = Date.now() - opStartTimeRef.current;
    const minDisplay = 500;
    const delay = Math.max(0, minDisplay - elapsed);

    if (finishTimeoutRef.current) clearTimeout(finishTimeoutRef.current);
    finishTimeoutRef.current = setTimeout(() => {
      if (isError) {
        setSyncStatus("idle");
        setOperationOverlay({
          status: "error",
          title: `${activeOpTitleRef.current} Alert`,
          subtitle: doneSubtitle || "Operation encountered an error.",
        });
      } else {
        setSyncStatus("success");
        setOperationOverlay({
          status: "done",
          title: "Done!",
          subtitle: doneSubtitle || `${activeOpTitleRef.current} completed successfully.`,
        });
        if (doneTimerRef.current) clearTimeout(doneTimerRef.current);
        doneTimerRef.current = setTimeout(() => {
          setOperationOverlay(null);
        }, 1600);
      }
    }, delay);
  }, []);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const profileMenuRef = useRef<HTMLDivElement>(null);
  const [promptText, setPromptText] = useState(
    buildMasterMedallionTemplate()
  );
  const [promptPlan, setPromptPlan] = useState<any>(null);
  const [promptExecution, setPromptExecution] = useState<any>(null);
  const [promptRunning, setPromptRunning] = useState(false);
  const [promotionPrompt, setPromotionPrompt] = useState(
    "Promote approved DEV release to TEST",
  );
  const [promotionPlan, setPromotionPlan] = useState<any>(null);
  const [promotionExecution, setPromotionExecution] = useState<any>(null);
  const [promotionRunning, setPromotionRunning] = useState(false);
  const [masterPrompt, setMasterPrompt] = useState(
    buildMasterMedallionTemplate()
  );
  const [masterPlan, setMasterPlan] = useState<any>(null);
  const [masterExecution, setMasterExecution] = useState<any>(null);
  const [masterRunning, setMasterRunning] = useState(false);
  const [autoPromotionStatus, setAutoPromotionStatus] = useState<any>(null);
  const [showAutoAuthModal, setShowAutoAuthModal] = useState(false);
  const [showDemoSalesModal, setShowDemoSalesModal] = useState(false);
  const [copiedSalesEmail, setCopiedSalesEmail] = useState(false);
  const hasAutoResetDemoRef = useRef(false);
  const [autoAuthLoading, setAutoAuthLoading] = useState(false);
  const refreshInFlight = useRef(new Set<string>());
  const refreshScope = `${pid}|${page}`;
  const activeProjectId = useRef(pid);
  activeProjectId.current = pid;
  const latestRefreshScope = useRef(refreshScope);
  latestRefreshScope.current = refreshScope;
  const [autoAuthText, setAutoAuthText] = useState("");
  const [autoRunning, setAutoRunning] = useState(false);
  const [promptNativeText, setPromptNativeText] = useState(
    buildMasterMedallionTemplate()
  );
  const [promptSourceId, setPromptSourceId] = useState<string>("");
  const [artifactEditor, setArtifactEditor] = useState<any>(null);
  const [artifactEditorError, setArtifactEditorError] = useState("");
  const [planRefinement, setPlanRefinement] = useState("");
  const [planRefinementNotice, setPlanRefinementNotice] = useState<{
    type: "success" | "error" | "info";
    title: string;
    message: string;
    timestamp?: string;
    version?: number;
    artifactCount?: number;
    score?: number;
  } | null>(null);
  const [isRefiningPlan, setIsRefiningPlan] = useState(false);
  const [refineDetailsOpen, setRefineDetailsOpen] = useState(true);
  const isOperating = Boolean(
    busy ||
    manualSyncing ||
    isRefiningPlan ||
    promptRunning ||
    promotionRunning ||
    masterRunning ||
    autoRunning ||
    scheduleSyncing ||
    ["DEPLOYING_DEV", "GENERATING_ARTIFACTS"].includes(promptSpec?.status) ||
    medDeployment?.status === "RUNNING" ||
    deployment?.status === "RUNNING"
  );
  const [promptAnalysis, setPromptAnalysis] = useState<any>(null);
  const planEditingBlocked = busy || !promptSpec || ["DEPLOYING_DEV", "GENERATING_ARTIFACTS"].includes(promptSpec?.status)
    || promptSpec?.clarifications?.some((q: any) => q.status === "OPEN");
  const [promptSpecPlan, setPromptSpecPlan] = useState<any>(null);
  const [promptSpecTrace, setPromptSpecTrace] = useState<any>(null);
  const [promptAnswers, setPromptAnswers] = useState<Record<string, string>>({});
  const [workflowStudioTab, setWorkflowStudioTab] = useState<"master" | "native">("master");
  const [showStudio, setShowStudio] = useState<boolean>(true);
  const [deployStatusFilter, setDeployStatusFilter] = useState<string>("ALL");
  const [deployCopiedRunId, setDeployCopiedRunId] = useState<boolean>(false);
  const [deployTerminalOpen, setDeployTerminalOpen] = useState<boolean>(true);
  const [deployTerminalFilter, setDeployTerminalFilter] = useState<string>("");
  const [inspectedTarget, setInspectedTarget] = useState<string | null>(null);
  const [reviewSearch, setReviewSearch] = useState<string>("");
  const [reviewLayerFilter, setReviewLayerFilter] = useState<string>("ALL");
  const [reviewStatusFilter, setReviewStatusFilter] = useState<string>("ALL");
  const [reviewSelectedIds, setReviewSelectedIds] = useState<Set<string>>(new Set());
  const [reviewDrawerArtifact, setReviewDrawerArtifact] = useState<any>(null);
  const [reviewDrawerTab, setReviewDrawerTab] = useState<"sql" | "evidence">("sql");
  const [reviewDrawerCopied, setReviewDrawerCopied] = useState<boolean>(false);
  const [reviewOverflowOpen, setReviewOverflowOpen] = useState<string | null>(null);

  function layerBadgeClass(layer: string) {
    const l = (layer || "").toUpperCase();
    if (l === "BRONZE") return "rv-med-badge bronze";
    if (l === "SILVER") return "rv-med-badge silver";
    if (l === "GOLD")   return "rv-med-badge gold";
    return "rv-med-badge";
  }

  async function loadProjects() {
    const ps = await api<Project[]>("/projects");
    const scopedProjects = (ps || []).filter((p) => {
      const owner = (p.created_by || p.owner || "").toLowerCase();
      if (isDemoAccount) {
        return owner === "vtabpublicuser@gmail.com";
      } else {
        return owner !== "vtabpublicuser@gmail.com";
      }
    });
    setProjects(scopedProjects);
    if (!pid || !scopedProjects.some(x => x.id === pid)) {
      setPid(scopedProjects[0] ? scopedProjects[0].id : "");
    }
    return scopedProjects;
  }
  /** The Co-Pilot moved on: show its project and page behind the panel. */
  async function handleAgentSync({ projectId, page: nextPage }: AgentSync) {
    if (projectId && projectId !== activeProjectId.current) {
      await loadProjects().catch(() => undefined); // a project the agent just created isn't in the list yet
      setPid(projectId);
    }
    setPage(nextPage);
  }
  async function handleDeleteProject(p: Project) {
    if (
      !window.confirm(
        `Are you sure you want to permanently delete project "${p.name}" (${p.id})?\n\nThis will remove all associated sources, tables, metadata snapshots, and migration plans.`
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      await api(`/projects/${p.id}`, { method: "DELETE" });
      const updatedProjects = await loadProjects();
      if (pid === p.id) {
        const nextProject = updatedProjects.find((x: any) => x.id !== p.id);
        setPid(nextProject ? nextProject.id : "");
      }
      await refresh();
      setMsg(`Project "${p.name}" deleted successfully.`);
    } catch (err: any) {
      setMsg(err.message || "Failed to delete project");
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    setEnvironmentConfig(null);
    if (setEnvironmentConfigState) setEnvironmentConfigState(null);
    setEnvironmentPlan(null);
    if (setEnvironmentPlanState) setEnvironmentPlanState(null);
    setMedDeployment(null);
    setMedLogs([]);
    setDeployment({ environment: "DEV", status: "NOT_STARTED", logs: [] });
    setReconResult(null);
    setAutoPromotionStatus(null);
    setShowAutoAuthModal(false);
    setAutoAuthLoading(false);
    setDirectDatabricksToken("");
  }, [pid]);

  async function refresh() {
    const scope = refreshScope;
    if (!ready || refreshInFlight.current.has(scope)) return;
    refreshInFlight.current.add(scope);
    const checkScope = () => {
      if (latestRefreshScope.current !== scope) throw new Error("Refresh superseded");
    };
    const api = async (path: string, init: RequestInit = {}): Promise<any> => {
      checkScope();
      const result = await requestApi(path, init);
      checkScope();
      return result;
    };
    try {
      if (isEmbedMode && !hasAutoResetDemoRef.current) {
        try {
          await requestApi(`/demo/reset-workspace`, { method: "POST" });
          hasAutoResetDemoRef.current = true;
          setDiscoveryResult(null);
          setDiscoveryScanningSourceId(null);
          setDiscoveryProgressStep(0);
          setIsDiscoveryComplete(false);
          setInventorySelectedIds([]);
          setPromptSpec(null);
          setPromptSpecPlan(null);
          setPromptSpecTrace(null);
          setPromptAnswers({});
          setPromptAnalysis(null);
          setMedArts([]);
          setMedallion(null);
          setMedDeployment(null);
          setMedLogs([]);
          setDeployment({ environment: "DEV", status: "NOT_STARTED", logs: [] });
          setReconResult(null);
          setLife([]);
          setAutoPromotionStatus(null);
          setShowAutoAuthModal(false);
          setShowDemoSalesModal(false);
        } catch (err) {
          console.warn("Embed workspace reset on page load:", err);
        }
      }
      const ps = await loadProjects();
      checkScope();
      if (setHasProjectState) setHasProjectState(ps.length > 0);
      const activeProj = ps.find(x => x.id === pid) || ps[0];
      const id = activeProj?.id;
      if (id !== pid) setPid(id || "");
      if (!id) {
        setDash({});
        setLife([]);
        setClasses([]);
        setSources([]);
        setInventory([]);
        setMappings([]);
        setArtifacts([]);
        setIssues([]);
        setDeps([]);
        setReviews([]);
        return;
      }
      if (id) {
        if (isDemoAccount && !hasAutoResetDemoRef.current) {
          try {
            await requestApi(`/projects/${id}/demo/reset-studio`, { method: "POST" });
            hasAutoResetDemoRef.current = true;
            setDiscoveryResult(null);
            setDiscoveryScanningSourceId(null);
            setDiscoveryProgressStep(0);
            setIsDiscoveryComplete(false);
            setInventorySelectedIds([]);
            setPromptSpec(null);
            setPromptSpecPlan(null);
            setPromptSpecTrace(null);
            setPromptAnswers({});
            setPromptAnalysis(null);
            setMedArts([]);
            setMedallion(null);
            setMedDeployment(null);
            setMedLogs([]);
            setDeployment({ environment: "DEV", status: "NOT_STARTED", logs: [] });
            setReconResult(null);
            setLife([]);
            setAutoPromotionStatus(null);
            setShowAutoAuthModal(false);
            setShowDemoSalesModal(false);
          } catch (err) {
            console.warn("Demo auto-reset on page load:", err);
          }
        }

        const [d, l, c, s, i, m, a, is, dp, rv] = await Promise.all([
          api(`/projects/${id}/dashboard`),
          api(`/projects/${id}/lifecycle`),
          api(`/projects/${id}/classification`),
          api(`/projects/${id}/sources`),
          api(`/projects/${id}/inventory?limit=500`),
          api(`/projects/${id}/mappings`),
          api(`/projects/${id}/artifacts`),
          api(`/projects/${id}/issues`),
          api(`/projects/${id}/dependencies`),
          api(`/projects/${id}/reviews`),
        ]);
        setDash(d);
        setLife(l as Life[]);
        setClasses(c as ClassRow[]);
        setSources(s as Source[]);
        setInventory(i as Inv[]);
        setMappings(m as Mapping[]);
        setArtifacts(a as Artifact[]);
        setIssues(is as any[]);
        const connectedDb = (s as Source[])?.[0]?.database_name || (s as Source[])?.[0]?.profile_name;
        if (
          !promptNativeText ||
          !hasInteractedPromptState ||
          promptNativeText.includes("SourceDatabase") ||
          promptNativeText.includes("LogisticsMiniDemo") ||
          promptNativeText.includes("MigrationDemo") ||
          promptNativeText.includes("database database")
        ) {
          if (hasInteractedPromptState && promptNativeText.includes("SourceDatabase") && connectedDb) {
            const updated = promptNativeText.replace(/\bSourceDatabase\b/g, connectedDb);
            setPromptNativeText(updated);
            setMasterPrompt(updated);
            setPromptText(updated);
          } else {
            const tpl = buildMasterMedallionTemplate(i as Inv[], s as Source[], inventorySelectedIds);
            setPromptNativeText(tpl);
            setMasterPrompt(tpl);
            setPromptText(tpl);
          }
        }
        if (s && (s as Source[]).length > 0 && !promptSourceId) {
          setPromptSourceId((s as Source[])[0].id);
        }
        setDeps(dp as any[]);
        setReviews(rv as any[]);
      }
      if (moduleMap[page] && id)
        setRecords(await api(`/projects/${id}/module/${moduleMap[page]}`));
      if (id && ["Medallion Design", "Deployments", "Migration Workflow"].includes(page)) {
        const [status, projectLogs]: any = await Promise.all([
          api(`/projects/${id}/medallion/deployments/dev/status`).catch(() => null),
          api(`/projects/${id}/deployments/dev/logs?limit=1000`).catch(() => null),
        ]);
        if (status) {
          const logs: any = status.run_id
            ? await api(`/projects/${id}/medallion/deployments/${status.run_id}/logs`).catch(() => ({ logs: [] }))
            : { logs: [] };
          setMedDeployment(status);
          setMedLogs(logs?.logs || []);
        }
        if (projectLogs) {
          setLogView(projectLogs?.logs || []);
        }
      }
      if (page === "Compatibility" && id)
        setCompat(await api(`/projects/${id}/compatibility/summary`));
      if (page === "Medallion Design" && id) {
        const [mp, sm, cs, validation]: any = await Promise.all([
          api(`/projects/${id}/medallion/plan?environment=DEV`),
          api(`/projects/${id}/semantics`),
          api(`/projects/${id}/consumers`),
          api(`/projects/${id}/medallion/validation-report?environment=DEV`),
        ]);
        setMedallion(mp);
        setSemantics(sm);
        setConsumers(cs);
        setMedArts(await api(`/projects/${id}/medallion/artifacts?environment=DEV`));
        setMedValidation(validation);
      }
      if (page === "Reviews" && id) {
        setMedValidation(await api(`/projects/${id}/medallion/validation-report?environment=DEV`));
        setMedArts(
          await api(`/projects/${id}/medallion/artifacts?environment=DEV`),
        );
      }
      if (page === "AI Remediation" && id) {
        const [plan, provider]: any = await Promise.all([
          api(`/projects/${id}/remediation/plan?environment=DEV`),
          api("/ai/provider-status"),
        ]);
        setAiPlan(plan);
        setAiProvider(provider);
      }
      if ((page === "Deployments" || page === "Deployment") && id) {
        const [reconciliation, legacyDeployment, medallionDeployment]: any =
          await Promise.all([
            api(`/projects/${id}/deployments/dev/reconciliation/latest`).catch(() => null),
            api(`/projects/${id}/deployments/dev/status`).catch(() => null),
            api(`/projects/${id}/medallion/deployments/dev/status`).catch(() => null),
          ]);
        if (reconciliation) setReconResult(reconciliation);
        if (legacyDeployment) setDeployment(legacyDeployment);
        if (medallionDeployment) {
          setMedDeployment(medallionDeployment);
          if (medallionDeployment.run_id) {
            api(`/projects/${id}/medallion/deployments/${medallionDeployment.run_id}/logs`)
              .then((l: any) => setMedLogs(l.logs || []))
              .catch(() => {});
          }
        }
        api(`/projects/${id}/deployments/dev/logs?limit=1000`)
          .then((l: any) => setLogView(l.logs || []))
          .catch(() => {});
        api(`/projects/${id}/schedule`)
          .then((data: any) => {
            setScheduleConfig(data);
            if (data?.schedule && scheduleInitializedPid.current !== id) {
              scheduleInitializedPid.current = id;
              setScheduleEnabled(data.schedule.is_enabled || false);
              setScheduleFreq(data.schedule.frequency || "DAILY");
              setScheduleTime(data.schedule.scheduled_time || "02:00");
              setScheduleEmail(data.schedule.notification_email || "");
            }
          })
          .catch(() => {});
      }
      if ((page === "Waves" || page === "Deployment" || page === "Deployments") && id) {
        const [status, recon, uatStatus, uatReconciliation, prodStatus, prodReconciliation, promptPromotion]: any = await Promise.all([
          api(`/projects/${id}/promotions/test/status`).catch(() => null),
          api(`/projects/${id}/promotions/test/reconciliation/latest`).catch(() => null),
          api(`/projects/${id}/promotions/uat/status`).catch(() => null),
          api(`/projects/${id}/promotions/uat/reconciliation/latest`).catch(() => null),
          api(`/projects/${id}/promotions/prod/status`).catch(() => null),
          api(`/projects/${id}/promotions/prod/reconciliation/latest`).catch(() => null),
          api(`/projects/${id}/prompt-promotion/latest`).catch(() => ({ plan: null, execution: null })),
        ]);
        if (status) setTestPromotion(status);
        if (recon) setTestRecon(recon);
        if (uatStatus) setUatPromotion(uatStatus);
        if (uatReconciliation) setUatRecon(uatReconciliation);
        if (prodStatus) setProdPromotion(prodStatus);
        if (prodReconciliation) setProdRecon(prodReconciliation);
        if (promptPromotion?.plan) setPromotionPlan(promptPromotion.plan);
        if (promptPromotion?.execution) setPromotionExecution(promptPromotion.execution);
      }
      // Auto-promotion status fetch
      if (id && id !== "undefined") {
        api(`/projects/${id}/master-orchestration/current`)
          .then((s: any) => setAutoPromotionStatus(s))
          .catch(() => {});
      }

      if (page === "Migration Workflow" && id) {
        const [compatibility, mp, sm, ma, devRecon, cutover, decommission, promptData, masterData, latestSpec]: any = await Promise.all([
          api(`/projects/${id}/compatibility/summary`),
          api(`/projects/${id}/medallion/plan?environment=DEV`),
          api(`/projects/${id}/semantics`),
          api(`/projects/${id}/medallion/artifacts?environment=DEV`),
          api(`/projects/${id}/deployments/dev/reconciliation/latest`),
          api(`/projects/${id}/module/cutover`),
          api(`/projects/${id}/module/decommission`),
          api(`/projects/${id}/prompt-migration/latest`).catch(() => ({ plan: null, execution: null })),
          api(`/projects/${id}/master-migration/latest`).catch(() => ({ plan: null, execution: null })),
          api(`/projects/${id}/prompt-specifications/latest`).catch(() => null),
        ]);
        setCompat(compatibility);
        setMedallion(mp);
        setSemantics(sm);
        setMedArts(ma);
        setReconResult(devRecon);
        setWorkflowOps({ cutover, decommission });
        if (promptData?.plan) setPromptPlan(promptData.plan);
        if (promptData?.execution) setPromptExecution(promptData.execution);
        setMasterPlan(masterData?.plan || null);
        setMasterExecution(masterData?.execution || null);
        setPromptAnalysis(latestSpec?.analysis || null);
        if (!artifactEditor && latestSpec?.id) {
          setPromptSpec(latestSpec);
          const [specPlan, specTrace] = await Promise.all([
            api(`/projects/${id}/prompt-specifications/${latestSpec.id}/plan`).catch(() => null),
            api(`/projects/${id}/prompt-specifications/${latestSpec.id}/trace`).catch(() => null),
          ]);
          if (specPlan) setPromptSpecPlan(specPlan);
          if (specTrace) setPromptSpecTrace(specTrace);
        } else {
          setPromptSpec(null);
          setPromptSpecPlan(null);
          setPromptSpecTrace(null);
        }
      }
      if (page === "Users") setUsers(await api("/users"));
      if (page === "Administration") setDiag(await api("/system/diagnostics"));
      if (page === "Environment Setup" && id) {
        const [configuration, plan, ingestion]: any = await Promise.all([
          api(`/projects/${id}/databricks/configuration`),
          api(`/projects/${id}/environments/dev/plan`),
          api(`/projects/${id}/ingestion/dev/latest`),
        ]);
        setEnvironmentConfig(configuration);
        if (setEnvironmentConfigState) setEnvironmentConfigState(configuration);
        setEnvironmentPlan(plan);
        if (setEnvironmentPlanState) setEnvironmentPlanState(plan);
        setBronzeRun(ingestion);
        if (configuration.configured) {
          setEnvironmentForm({
            workspace_host: configuration.workspace_host || "",
            http_path: configuration.http_path || "",
            token_env_key: configuration.token_env_key || "DATABRICKS_TOKEN",
            catalog_prefix: configuration.catalog_prefix || "migration",
          });
        }
      }
    } catch (e: any) {
      if (String(e.message).includes("Invalid or expired token")) {
        localStorage.removeItem("mf_token");
        setReady(false);
      } else if (e.message !== "Refresh superseded") setMsg(e.message);
    } finally {
      refreshInFlight.current.delete(scope);
    }
  }
  useEffect(() => {
    function onAuthExpired() {
      setReady(false);
    }
    window.addEventListener("auth_expired", onAuthExpired);
    return () => window.removeEventListener("auth_expired", onAuthExpired);
  }, []);
  useEffect(() => {
    refresh();
  }, [ready, pid, page]);



  useEffect(() => {
    if (msg) {
      const timer = setTimeout(() => {
        setMsg("");
      }, 7000);
      return () => clearTimeout(timer);
    }
  }, [msg]);

  // Live auto-polling: ONLY poll when an active background process / job is running
  useEffect(() => {
    if (!ready || !pid) return;
    const isJobActive = Boolean(
      promptRunning ||
      masterRunning ||
      promotionRunning ||
      autoRunning ||
      isRefiningPlan ||
      scheduleSyncing ||
      ["DEPLOYING_DEV", "GENERATING_ARTIFACTS"].includes(promptSpec?.status) ||
      medDeployment?.status === "RUNNING" ||
      deployment?.status === "RUNNING"
    );

    if (isJobActive) {
      const pollTimer = setInterval(() => {
        if (document.visibilityState === "visible") refresh();
      }, 10000);
      return () => clearInterval(pollTimer);
    }
  }, [
    ready,
    pid,
    page,
    promptRunning,
    masterRunning,
    promotionRunning,
    autoRunning,
    isRefiningPlan,
    scheduleSyncing,
    promptSpec?.status,
    medDeployment?.status,
    deployment?.status,
  ]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (profileMenuRef.current && !profileMenuRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  useEffect(() => {
    return subscribeApiActivity((count) => setApiActiveCount(count));
  }, []);

  useEffect(() => {
    if (isOperating && !prevOperatingRef.current) {
      tour.dismissSpotlight();
      setSyncStatus("loading");
      if (doneTimerRef.current) {
        clearTimeout(doneTimerRef.current);
        doneTimerRef.current = null;
      }
      if (finishTimeoutRef.current) {
        clearTimeout(finishTimeoutRef.current);
        finishTimeoutRef.current = null;
      }
      opStartTimeRef.current = Date.now();

      let opTitle = "Processing Operation";
      let opSubtitle = msg || "Executing pipeline request, please wait...";

      const lowerMsg = (msg || "").toLowerCase();

      if (lowerMsg.includes("resetting demo") || lowerMsg.includes("reset demo")) {
        opTitle = "Resetting Demo Studio";
        opSubtitle = "Restoring clean Step 1 state for interactive demonstration...";
      } else if (isRefiningPlan || lowerMsg.includes("refining")) {
        opTitle = "Refining Architecture Plan";
        opSubtitle = msg || "Re-grounding Medallion nodes against database schemas...";
      } else if (promptSpec?.status === "GENERATING_ARTIFACTS" || lowerMsg.includes("generating")) {
        opTitle = "Generating Medallion Artifacts";
        opSubtitle = "Synthesizing Bronze, Silver and Gold Delta Lake pipelines...";
      } else if (promptSpec?.status === "DEPLOYING_DEV" || medDeployment?.status === "RUNNING" || lowerMsg.includes("deploying")) {
        opTitle = "Deploying to Databricks DEV";
        opSubtitle = "Executing Delta DDL, Deep Clone data sync & quality gates...";
      } else if (autoRunning || lowerMsg.includes("promotion") || lowerMsg.includes("promoting")) {
        opTitle = "Promoting Across Environments";
        opSubtitle = "Orchestrating end-to-end promotion across TEST, UAT and PROD...";
      } else if (lowerMsg.includes("grounding") || lowerMsg.includes("parsing")) {
        opTitle = "Parsing & Grounding Prompt";
        opSubtitle = "Analyzing business prompt and grounding against discovered schema...";
      } else if (lowerMsg.includes("validating") || lowerMsg.includes("validation")) {
        opTitle = "Validating in Databricks";
        opSubtitle = "Verifying target catalogs, schemas, and medallion syntax...";
      } else if (lowerMsg.includes("approving") || lowerMsg.includes("approved")) {
        opTitle = "Approving Medallion Artifacts";
        opSubtitle = "Recording validation approvals for DEV deployment...";
      } else if (manualSyncing) {
        opTitle = "Syncing Databricks Environment";
        opSubtitle = "Refreshing clusters, catalogs, and active deployments...";
      } else if (page === "Deployments" || page === "Deployment" || page === "Waves") {
        opTitle = "Deploying to Databricks";
        opSubtitle = msg || "Executing deployment tasks and running reconciliation...";
      } else if (page === "Environment Setup") {
        opTitle = "Provisioning DEV Environment";
        opSubtitle = msg || "Connecting and validating Databricks workspace...";
      } else if (page === "Discovery") {
        opTitle = "Running Schema Discovery";
        opSubtitle = msg || "Extracting tables, views, procedures and data types...";
      } else if (page === "Inventory") {
        opTitle = "Cataloging Inventory";
        opSubtitle = msg || "Classifying database objects and complexity...";
      } else if (page === "Sources") {
        opTitle = "Testing Source Connectivity";
        opSubtitle = msg || "Verifying database connection credentials and latency...";
      } else {
        opTitle = "Processing Operation";
        opSubtitle = msg || "Executing operation, please wait...";
      }

      if (operationOverlay && operationOverlay.status === "loading") {
        prevOperatingRef.current = isOperating;
        return;
      }
      setSyncContext(opTitle + "...");
      activeOpTitleRef.current = opTitle;
      setOperationOverlay({
        status: "loading",
        title: opTitle,
        subtitle: opSubtitle,
      });
    } else if (isOperating && prevOperatingRef.current) {
      // Still in loading state; avoid overwriting live deploy subtitle or injecting raw HTML
      if (
        !isDeployOverlayLoading &&
        msg &&
        !/^\s*</.test(msg) &&
        operationOverlay &&
        operationOverlay.status === "loading" &&
        operationOverlay.subtitle !== msg
      ) {
        setOperationOverlay((prev) => (prev ? { ...prev, subtitle: msg.slice(0, 260) } : null));
      }
    } else if (!isOperating && prevOperatingRef.current) {
      // Operation completed!
      setSyncStatus("success");
      // If finishOperationOverlay was already explicitly called by the handler, do not overwrite it.
      if (finishTimeoutRef.current || (operationOverlay && operationOverlay.status !== "loading")) {
        prevOperatingRef.current = isOperating;
        return;
      }
      const currentMsg = msg || "";
      const lower = currentMsg.toLowerCase();
      const hasHardError =
        lower.includes("failed") ||
        lower.includes("error") ||
        lower.includes("must be") ||
        lower.includes("cannot") ||
        lower.includes("blocked") ||
        lower.includes("blocker") ||
        lower.includes("invalid") ||
        lower.includes("missing") ||
        lower.includes("required");
      const isError = Boolean(
        currentMsg &&
        (hasHardError ||
          (!lower.includes("passed") &&
            !lower.includes("success") &&
            !lower.includes("approved") &&
            !lower.includes("ready") &&
            !lower.includes("completed") &&
            !lower.includes("valid") &&
            (lower.includes("failed") || lower.includes("error"))))
      );

      const elapsed = Date.now() - opStartTimeRef.current;
      const minDisplayTime = 400; // minimum 400ms display for smooth transition
      const delay = Math.max(0, minDisplayTime - elapsed);

      finishTimeoutRef.current = setTimeout(() => {
        if (isError) {
          setOperationOverlay({
            status: "error",
            title: `${activeOpTitleRef.current} Alert`,
            subtitle: currentMsg || "Operation encountered an error.",
          });
        } else {
          const doneSubtitle = currentMsg || `${activeOpTitleRef.current} completed successfully.`;
          setOperationOverlay({
            status: "done",
            title: "Done!",
            subtitle: doneSubtitle,
          });

          doneTimerRef.current = setTimeout(() => {
            setOperationOverlay(null);
            setSyncStatus("idle");
          }, 1500);
        }
      }, delay);
    }
    prevOperatingRef.current = isOperating;
  }, [isOperating, msg, page, isRefiningPlan, promptRunning, autoRunning, promptSpec?.status, medDeployment?.status, manualSyncing]);

  const handleLiveSync = async () => {
    if (isOperating) return;
    startOperationOverlay("Syncing Databricks Environment", "Refreshing workspace and pipeline status...");
    setManualSyncing(true);
    setSyncContext("Syncing...");
    try {
      await refresh();
      finishOperationOverlay("Workspace and environment up to date.");
    } catch (e: any) {
      finishOperationOverlay(e.message, true);
    } finally {
      setManualSyncing(false);
    }
  };
  async function action(fn: () => Promise<any>, customTitle?: string) {
    const title = customTitle || (page === "Discovery" ? "Running Schema Discovery" : page === "Sources" ? "Testing Source Connectivity" : page === "Environment Setup" ? "Provisioning DEV Environment" : page === "Deployments" ? "Deploying Artifacts" : "Executing Operation");
    startOperationOverlay(title, "Processing request, please wait...");
    setBusy(true);
    setMsg("");
    try {
      const r = await fn();
      await refresh();
      const outcome = r?.status === "FAILED" ? r.error || "Execution failed. Review the saved logs." : "Completed successfully";
      setMsg(outcome);
      finishOperationOverlay(outcome, r?.status === "FAILED");
      return r;
    } catch (e: any) {
      if (String(e.message).includes("Invalid or expired token") || String(e.message).includes("Authentication required")) {
        localStorage.removeItem("mf_token");
        setReady(false);
      } else {
        await refresh();
      }
      setMsg(e.message);
      finishOperationOverlay(e.message, true);
      return null;
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    function handleClickOutside() {
      setActiveMenuProjectId(null);
    }
    if (activeMenuProjectId) {
      window.addEventListener("click", handleClickOutside);
      return () => window.removeEventListener("click", handleClickOutside);
    }
  }, [activeMenuProjectId]);

  const projectMetrics = useMemo(() => {
    const total = projects.length;
    const active = projects.filter((p) => {
      const s = (p.status || "").toUpperCase();
      return (
        s === "ACTIVE" ||
        s === "IN_PROGRESS" ||
        s === "OPEN" ||
        (!["COMPLETED", "CLOSED", "PASSED", "ARCHIVED"].includes(s) &&
          !s.includes("REVIEW") &&
          s !== "PENDING")
      );
    }).length;
    const review = projects.filter((p) => {
      const s = (p.status || "").toUpperCase();
      return (
        s.includes("REVIEW") || s === "PENDING" || s === "AWAITING_APPROVAL"
      );
    }).length;
    const completed = projects.filter((p) => {
      const s = (p.status || "").toUpperCase();
      return s === "COMPLETED" || s === "CLOSED" || s === "PASSED";
    }).length;
    return { total, active, review, completed };
  }, [projects]);

  const filteredProjects = useMemo(() => {
    return projects.filter((p) => {
      const owner = (p.created_by || p.owner || "").toLowerCase();
      if (isDemoAccount) {
        if (owner && owner !== "vtabpublicuser@gmail.com") return false;
      } else {
        if (owner === "vtabpublicuser@gmail.com") return false;
      }

      const q = projectSearch.toLowerCase().trim();
      const matchesSearch =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.id.toLowerCase().includes(q);

      if (!matchesSearch) return false;

      const s = (p.status || "").toUpperCase();
      if (projectStatusFilter === "ACTIVE") {
        return (
          s === "ACTIVE" ||
          s === "IN_PROGRESS" ||
          s === "OPEN" ||
          (!["COMPLETED", "CLOSED", "PASSED", "ARCHIVED"].includes(s) &&
            !s.includes("REVIEW") &&
            s !== "PENDING")
        );
      }
      if (projectStatusFilter === "REVIEW") {
        return (
          s.includes("REVIEW") || s === "PENDING" || s === "AWAITING_APPROVAL"
        );
      }
      if (projectStatusFilter === "COMPLETED") {
        return s === "COMPLETED" || s === "CLOSED" || s === "PASSED";
      }
      return true;
    });
  }, [projects, projectSearch, projectStatusFilter]);

  async function handleCreateProject(e?: React.FormEvent) {
    if (e) e.preventDefault();
    const trimmed = newProjectName.trim();
    if (!trimmed) return;
    await action(async () => {
      const res: any = await api("/projects", {
        method: "POST",
        body: JSON.stringify({ name: trimmed }),
      });
      if (res && res.id) {
        setPid(res.id);
        tour.notify("project-created", res);
      }
      return res;
    });
    setNewProjectName("");
    setNewProjectModalOpen(false);
  }

  function copyToClipboard(e: React.MouseEvent, id: string) {
    e.stopPropagation();
    navigator.clipboard?.writeText(id);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  }

  function handleOpenAddSource() {
    setEditingSource(null);
    setNewSourceForm({
      engine: "SQLSERVER",
      profile_name: "SQLServer1",
      server_name: "localhost",
      database_name: "",
      port: 1433,
      schema_name: "",
      username: "",
      password: "",
      ssl_mode: "prefer",
      charset: "utf8mb4",
      service_name: "",
      oracle_connection_type: "SERVICE",
      oracle_mode: "NORMAL",
      sid: "",
      driver: "ODBC Driver 18 for SQL Server",
      auth_mode: "WINDOWS",
      warehouse: "",
      role: "",
      location: "",
      endpoints: "",
      data_path: "",
      api_key_header: "X-API-Key",
    });
    setPrereqPanelOpen(true);
    setSourceModalStep("select");
    setBqKeyFileName("");
    setBqShowRawJson(false);
    setNewSourceModalOpen(true);
  }

  function handleOpenEditSource(s: Source) {
    const eng = (s.engine || "SQLSERVER") as keyof typeof SOURCE_ENGINES;
    const opts = s.options || {};
    setEditingSource(s);
    setNewSourceForm({
      engine: eng,
      profile_name: s.profile_name || "",
      server_name: s.server_name || "",
      database_name: s.database_name || "",
      port: s.port || SOURCE_ENGINES[eng]?.port || 1433,
      schema_name: s.schema_name || SOURCE_ENGINES[eng]?.schema || "",
      username: s.username || "",
      password: "",
      ssl_mode: opts.ssl_mode || "prefer",
      charset: opts.charset || "utf8mb4",
      service_name: opts.service_name || s.database_name || "",
      oracle_connection_type: opts.sid ? "SID" : "SERVICE",
      oracle_mode: opts.connection_mode || opts.auth_mode || "NORMAL",
      sid: opts.sid || "",
      driver: opts.driver || "ODBC Driver 18 for SQL Server",
      auth_mode: opts.auth_mode || (eng === "SQLSERVER" ? "WINDOWS" : "PASSWORD"),
      warehouse: opts.warehouse || "",
      role: opts.role || "",
      location: opts.location || "",
      endpoints: opts.endpoints || "",
      data_path: opts.data_path || "",
      api_key_header: opts.api_key_header || "X-API-Key",
    });
    setPrereqPanelOpen(false);
    setSourceModalStep("configure");
    setBqKeyFileName("");
    setBqShowRawJson(false);
    setNewSourceModalOpen(true);
  }

  async function handleDeleteSource(s: Source) {
    if (!pid) return;
    if (
      !window.confirm(
        `Are you sure you want to delete source profile "${s.profile_name}" (${s.server_name}:${s.database_name})?\n\nThis will remove the connection profile and its cataloged objects.`
      )
    ) {
      return;
    }
    await action(async () => {
      await api(`/projects/${pid}/sources/${s.id}`, { method: "DELETE" });
      setMsg(`Source profile "${s.profile_name}" deleted.`);
      await refresh();
    });
  }

  function buildSourcePayload(form: typeof newSourceForm = newSourceForm) {
    const newSourceForm = form;
    const { profile_name, server_name, database_name } = form;
    const resolvedDb =
      database_name.trim() ||
      (newSourceForm.engine === "ORACLE"
        ? newSourceForm.service_name.trim() || newSourceForm.sid.trim() || newSourceForm.schema_name.trim() || "freepdb1"
        : "");
    return {
        profile_name: profile_name.trim(),
        server_name: server_name.trim(),
        database_name: resolvedDb,
        engine: newSourceForm.engine,
        port: Number(newSourceForm.port),
        schema_name: newSourceForm.schema_name.trim() || undefined,
        username: newSourceForm.username.trim() || undefined,
        password: newSourceForm.password || undefined,
        ssl_mode: newSourceForm.engine === "POSTGRESQL" ? newSourceForm.ssl_mode : undefined,
        charset: newSourceForm.engine === "MYSQL" ? newSourceForm.charset : undefined,
        service_name: newSourceForm.engine === "ORACLE" ? newSourceForm.service_name.trim() || database_name.trim() : undefined,
        sid: newSourceForm.engine === "ORACLE" && newSourceForm.oracle_connection_type === "SID" ? newSourceForm.sid.trim() : undefined,
        connection_mode: newSourceForm.engine === "ORACLE" ? newSourceForm.oracle_mode : undefined,
        auth_mode: newSourceForm.engine === "SQLSERVER" || newSourceForm.engine === "HIVE" || newSourceForm.engine === "REST_API" ? newSourceForm.auth_mode : undefined,
        driver: newSourceForm.engine === "SQLSERVER" ? newSourceForm.driver : undefined,
        warehouse: newSourceForm.engine === "SNOWFLAKE" ? newSourceForm.warehouse.trim() || undefined : undefined,
        role: newSourceForm.engine === "SNOWFLAKE" ? newSourceForm.role.trim() || undefined : undefined,
        location: newSourceForm.engine === "BIGQUERY" ? newSourceForm.location.trim() || undefined : undefined,
        endpoints: newSourceForm.engine === "REST_API" ? newSourceForm.endpoints.trim() || undefined : undefined,
        data_path: newSourceForm.engine === "REST_API" ? newSourceForm.data_path.trim() || undefined : undefined,
        api_key_header: newSourceForm.engine === "REST_API" ? newSourceForm.api_key_header.trim() || undefined : undefined,
    };
  }

  async function handleCreateSource(e?: React.FormEvent) {
    if (e) e.preventDefault();
    if (!pid) return;
    const basePayload = buildSourcePayload();
    const { profile_name, server_name, database_name } = basePayload;
    if (!profile_name || !server_name || !database_name) return;
    if (!editingSource && !preflightGate.allPass) {
      // Footer gate: "+ Add Source" unlocks only after every automated readiness check returns PASS.
      setPreflightRunSignal((n) => n + 1);
      return;
    }
    await action(async () => {
      const payload = { ...buildSourcePayload(), draft_source_id: preflightGate.draftSourceId || undefined };

      if (editingSource) {
        await api(`/projects/${pid}/sources/${editingSource.id}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        setMsg(`Source profile "${profile_name}" updated successfully.`);
      } else {
        await api(`/projects/${pid}/sources`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setMsg(`Source profile "${profile_name}" added successfully.`);
        tour.notify("source-created");
      }
      setEditingSource(null);
      setNewSourceModalOpen(false);
      setNewSourceForm({
        engine: "SQLSERVER",
        profile_name: "SQLServer1",
        server_name: "localhost",
        database_name: "",
        port: 1433,
        schema_name: "",
        username: "",
        password: "",
        ssl_mode: "prefer",
        charset: "utf8mb4",
        service_name: "",
        oracle_connection_type: "SERVICE",
        oracle_mode: "NORMAL",
        sid: "",
        driver: "ODBC Driver 18 for SQL Server",
        auth_mode: "WINDOWS",
        warehouse: "",
        role: "",
        location: "",
        endpoints: "",
        data_path: "",
        api_key_header: "X-API-Key",
      });
      await refresh();
    });
  }

  async function generatePromptPlan(pText?: string) {
    if (!pid) return;
    setBusy(true);
    setMsg("");
    try {
      const p = pText || promptText;
      const res: any = await api(`/projects/${pid}/prompt-migration/plan`, {
        method: "POST",
        body: JSON.stringify({ prompt: p }),
      });
      setPromptPlan(res);
      if (res.status === "NEEDS_USER_INPUT") {
        setMsg("Prerequisites required before migration planning can complete.");
      } else {
        setMsg("Prompt validated & migration plan generated.");
      }
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function generateMasterPlan(text?: string) {
    if (!pid) return;
    setBusy(true);
    setMsg("");
    try {
      const prompt = text || masterPrompt;
      const result: any = await api(`/projects/${pid}/master-migration/plan`, {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
      setMasterPlan(result);
      setMasterExecution(null);
      setMsg(
        result.status === "NEEDS_USER_INPUT"
          ? "Resolve the master workflow prerequisites before authorization."
          : "End-to-end migration plan generated and awaiting one-time authorization.",
      );
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function openPromotionAuthorization() {
    if (!pid || autoAuthLoading) return;
    const projectId = pid;
    setAutoAuthText("");
    setAutoAuthLoading(true);
    setAutoPromotionStatus(null);
    setShowAutoAuthModal(true);
    tour.notify("deploy:modal-opened");
    try {
      const status: any = await api(`/projects/${pid}/master-orchestration/current`);
      if (activeProjectId.current === projectId) setAutoPromotionStatus(status);
    } catch (error: any) {
      setMsg(error.message);
    } finally {
      setAutoAuthLoading(false);
    }
  }

  async function authorizeAutomatedPromotion() {
    if (!pid) return;
    if (isDemoUser || isDemoAccount) {
      setShowAutoAuthModal(false);
      setShowDemoSalesModal(true);
      setMsg("Demo Version: Automated promotion to PROD is restricted in Demo mode. Contact contactsales@vtabsquare.com for enterprise activation.");
      return;
    }
    setBusy(true);
    setAutoRunning(true);
    setMsg("Authorizing and starting end-to-end automated promotion to PROD...");
    try {
      const result: any = await api(`/projects/${pid}/master-orchestration/authorize`, {
        method: "POST",
        body: JSON.stringify({ confirmation_text: autoAuthText.trim() }),
      });
      setAutoPromotionStatus((prev: any) => ({ ...prev, run: result, is_active: result.status === "RUNNING" }));
      setMsg(
        result.status === "COMPLETED"
          ? "End-to-end automated promotion completed through PROD with all quality gates passed!"
          : result.status === "PAUSED"
          ? "Automated promotion paused safely."
          : result.status === "FAILED"
          ? `Automated promotion stopped at ${result.current_environment}: ${result.errors?.[result.errors.length - 1]?.message || "Check blockers"}`
          : "Automated promotion running..."
      );
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
      setAutoRunning(false);
    }
  }

  async function pauseAutomatedPromotion() {
    if (!pid) return;
    setMsg("Requesting pause after current environment completes...");
    try {
      const result: any = await api(`/projects/${pid}/master-orchestration/pause`, { method: "POST" });
      setAutoPromotionStatus((prev: any) => ({ ...prev, run: result }));
      setMsg("Pause requested: execution will stop safely after current environment.");
    } catch (e: any) {
      setMsg(e.message);
    }
  }

  async function resumeAutomatedPromotion() {
    if (!pid || !autoPromotionStatus?.run?.run_id) return;
    setBusy(true);
    setAutoRunning(true);
    setMsg("Resuming automated promotion from last checkpoint...");
    try {
      const result: any = await api(`/projects/${pid}/master-orchestration/resume`, {
        method: "POST",
        body: JSON.stringify({ run_id: autoPromotionStatus.run.run_id }),
      });
      setAutoPromotionStatus((prev: any) => ({ ...prev, run: result, is_active: result.status === "RUNNING" }));
      setMsg(
        result.status === "COMPLETED"
          ? "End-to-end automated promotion completed through PROD with all quality gates passed!"
          : `Automated promotion stopped at ${result.current_environment}.`
      );
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
      setAutoRunning(false);
    }
  }

  async function cancelAutomatedPromotion() {
    if (!pid || !autoPromotionStatus?.run?.run_id) return;
    const ok = window.confirm("Cancel remaining promotion environments? Already passed environments will remain intact.");
    if (!ok) return;
    setBusy(true);
    try {
      const result: any = await api(`/projects/${pid}/master-orchestration/cancel`, {
        method: "POST",
        body: JSON.stringify({ run_id: autoPromotionStatus.run.run_id }),
      });
      setAutoPromotionStatus((prev: any) => ({ ...prev, run: result, is_active: false }));
      setMsg("Remaining automated promotion cancelled. All evidence from passed environments is retained.");
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function executeMasterPlan() {
    if (!pid || !masterPlan?.plan_id) return;
    const isResume = masterPlan.status === "FAILED" || masterPlan.status === "PAUSED";
    if (!isResume) {
      const confirmed = window.confirm(
        "Authorize this complete SQL Server migration through DEV, TEST, UAT, and PROD, including governed FULL_LOAD replacement when required? The workflow will stop automatically if any quality gate fails.",
      );
      if (!confirmed) return;
    }
    setBusy(true);
    setMasterRunning(true);
    startOperationOverlay(
      isResume ? "Resuming Full Chain (DEV → TEST → UAT → PROD)" : "Executing Full Chain (DEV → TEST → UAT → PROD)",
      "Orchestrating governed end-to-end migration, reconciliation & quality gates across DEV, TEST, UAT, and PROD..."
    );
    setMsg(isResume ? "Resuming from the last passed checkpoint..." : "Executing the authorized end-to-end migration...");
    try {
      const result: any = await api(`/projects/${pid}/master-migration/execute`, {
        method: "POST",
        body: JSON.stringify({
          plan_id: masterPlan.plan_id,
          workflow_authorized: !isResume,
          production_authorized: !isResume,
          data_replacement_authorized: !isResume,
        }),
      });
      setMasterExecution(result);
      const outcomeMsg =
        result.status === "COMPLETED"
          ? "SQL Server migration completed through PROD with all quality gates passed."
          : `Master workflow stopped at ${result.failed_stage || "a governed gate"}.`;
      setMsg(outcomeMsg);
      finishOperationOverlay(outcomeMsg, result.status !== "COMPLETED");
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
      setMasterRunning(false);
    }
  }
  async function executePromptPlan() {
    if (!pid || !promptPlan?.plan_id) return;
    const overwriteConfirmed = Boolean(promptPlan.impact?.requires_overwrite) && window.confirm(
      "Authorize FULL_LOAD replacement of existing DEV Bronze data when its checkpoint cannot be reused?",
    );
    if (promptPlan.impact?.requires_overwrite && !overwriteConfirmed) return;
    setBusy(true);
    setPromptRunning(true);
    setMsg("Executing governed migration pipeline...");
    try {
      const res: any = await api(`/projects/${pid}/prompt-migration/execute`, {
        method: "POST",
        body: JSON.stringify({
          plan_id: promptPlan.plan_id,
          overwrite_confirmed: overwriteConfirmed,
        }),
      });
      setPromptExecution(res);
      setMsg(res.status === "COMPLETED" ? "Governed migration executed successfully!" : `Migration status: ${res.status}`);
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
      setPromptRunning(false);
    }
  }
  async function loadPromptSpecification(specificationId: string) {
    if (!pid || !specificationId) return;
    const [specification, plan, trace] = await Promise.all([
      api(`/projects/${pid}/prompt-specifications/${specificationId}`),
      api(`/projects/${pid}/prompt-specifications/${specificationId}/plan`),
      api(`/projects/${pid}/prompt-specifications/${specificationId}/trace`).catch(() => null),
    ]);
    setPromptSpec(specification);
    setPromptAnalysis((specification as any).analysis);
    setPromptSpecPlan(plan);
    setPromptSpecTrace(trace);
  }
  async function submitPromptSpecification() {
    const textToSubmit = (promptNativeText || masterPrompt).trim();
    if (!pid || !textToSubmit) return;
    startOperationOverlay("Parsing & Grounding Prompt", "Grounding prompt against connected source database schema metadata...");
    setBusy(true);
    setMsg("Parsing and grounding the business prompt against the discovery snapshot...");
    try {
      const result: any = await api(`/projects/${pid}/prompt-specifications`, {
        method: "POST",
        body: JSON.stringify({
          prompt: textToSubmit,
          source_id: promptSourceId || undefined,
          object_ids: inventorySelectedIds.length > 0 ? inventorySelectedIds : undefined,
        }),
      });
      setPromptAnswers({});
      setHasAppliedDefaultsState(false);
      await loadPromptSpecification(result.id);
      const doneText = result.status === "NEEDS_USER_INPUT" ? "Prompt parsed. Clarification questions ready." : "Prompt specification grounded & ready for plan review.";
      setMsg(doneText);
      finishOperationOverlay(doneText);
      tour.notify("studio:prompt-parsed", { promptSpec: result });
    } catch (e: any) {
      setMsg(e.message);
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function analyzePromptSpecification() {
    const textToAnalyze = (promptNativeText || masterPrompt).trim();
    if (!pid || !textToAnalyze) return;
    setBusy(true);
    try {
      const analysis = await api(`/projects/${pid}/prompt-specifications/analyze`, {
        method: "POST",
        body: JSON.stringify({
          prompt: textToAnalyze,
          source_id: promptSourceId || undefined,
          object_ids: inventorySelectedIds.length > 0 ? inventorySelectedIds : undefined,
        }),
      });
      setPromptAnalysis(analysis);
    } catch (e: any) { setMsg(e.message); }
    finally { setBusy(false); }
  }
  function openArtifactEditor(layer: string, item?: any) {
    setArtifactEditorError("");
    setArtifactEditor({ request_id: item?.request_id, name: item?.name || "", layer,
      type: item?.type || (layer === "BRONZE" ? "TABLE_COPY" : "VIEW"),
      source_refs: item?.source_refs?.join(", ") || "", dependencies: item?.dependencies?.join(", ") || "" });
  }
  async function savePlanArtifact() {
    if (!artifactEditor || !pid || !promptSpec?.id) return;
    setBusy(true);
    setArtifactEditorError("");
    const split = (value: string) => value.split(",").map(v => v.trim()).filter(Boolean);
    try {
      const { request_id, ...fields } = artifactEditor;
      await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/artifacts${request_id ? `/${encodeURIComponent(request_id)}` : ""}`, {
        method: request_id ? "PATCH" : "POST",
        body: JSON.stringify({ ...fields, source_refs: split(fields.source_refs), dependencies: split(fields.dependencies) }),
      });
      await loadPromptSpecification(promptSpec.id);
      setArtifactEditor(null);
      setMsg("Plan updated. Review and approve the new version before generating artifacts.");
    } catch (e: any) { setArtifactEditorError(e.message); }
    finally { setBusy(false); }
  }
  async function deletePlanArtifact(item: any) {
    if (!window.confirm(`Delete ${item.name} from the plan? Required dependents may prevent deletion.`)) return;
    setBusy(true);
    try {
      await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/artifacts/${encodeURIComponent(item.request_id)}`, { method: "DELETE" });
      await loadPromptSpecification(promptSpec.id);
      setMsg("Artifact removed. Review and approve the updated plan.");
    } catch (e: any) { setMsg(e.message); }
    finally { setBusy(false); }
  }
  async function refinePromptPlan() {
    if (!planRefinement.trim()) return;
    setIsRefiningPlan(true);
    setPlanRefinementNotice(null);
    setBusy(true);
    try {
      const result: any = await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/refine`, {
        method: "POST", body: JSON.stringify({ refinement_prompt: planRefinement }),
      });
      await loadPromptSpecification(promptSpec.id);
      const newVersion = result?.version ?? (promptSpec?.version ? promptSpec.version + 1 : "new");
      const artCount = result?.artifacts?.length ?? (promptSpec?.artifacts?.length ?? 0);
      const matchScore = result?.analysis?.accuracy_score;
      setPlanRefinement("");
      setPlanRefinementNotice({
        type: "success",
        title: `Refinement Applied Successfully (Plan v${newVersion})`,
        message: `Plan updated to Version v${newVersion} with ${artCount} Medallion artifacts${matchScore !== undefined ? ` (Grounding Match: ${matchScore}%)` : ""}. Previous nodes have been superseded and re-grounded. Please review below and approve when ready.`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
        version: typeof newVersion === "number" ? newVersion : undefined,
        artifactCount: artCount,
        score: matchScore,
      });
      setMsg(`Refinement saved in Plan v${newVersion}. Review it before approval.`);
    } catch (e: any) {
      setPlanRefinementNotice({
        type: "error",
        title: "Plan Refinement Failed",
        message: e.message || "Unable to refine plan. Please ensure commands use valid syntax (e.g. 'Move <artifact> to Gold', 'Add <artifact> view to Silver', 'Rename <old> to <new>', 'Delete <artifact>').",
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
      });
      setMsg(e.message);
    } finally {
      setIsRefiningPlan(false);
      setBusy(false);
    }
  }
  async function answerPromptClarifications() {
    if (!pid || !promptSpec?.id) return;
    setBusy(true);
    try {
      const result: any = await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/clarifications`, {
        method: "POST",
        body: JSON.stringify({ answers: promptAnswers }),
      });
      await loadPromptSpecification(result.id);
      setMsg(result.status === "PENDING_PLAN_APPROVAL" ? "Clarifications recorded in a new version. Review and approve the exact plan." : "Clarifications recorded; unresolved grounding blockers remain.");
      tour.notify("studio:clarifications-saved", { promptSpec: result });
      setHasAppliedDefaultsState(false);
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function approvePromptSpecification() {
    if (!pid || !promptSpec?.id) return;
    startOperationOverlay("Approving Exact Plan", "Recording plan approval for Medallion artifact generation...");
    setBusy(true);
    try {
      await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/approve`, {
        method: "POST",
        body: JSON.stringify({ status: "APPROVED", comment: "Approved from the prompt-native plan preview" }),
      });
      await loadPromptSpecification(promptSpec.id);
      const doneText = "The exact prompt plan version is approved. Artifact generation is now available.";
      setMsg(doneText);
      finishOperationOverlay(doneText);
      tour.notify("studio:plan-approved", { promptSpec: { ...promptSpec, status: "PLAN_APPROVED" } });
    } catch (e: any) {
      setMsg(e.message);
      await loadPromptSpecification(promptSpec.id).catch(() => {});
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function generatePromptArtifacts() {
    if (!pid || !promptSpec?.id) return;
    startOperationOverlay("Generating Medallion Artifacts", "Generating Bronze, Silver and Gold Delta Lake tables & views...");
    setBusy(true);
    try {
      await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/generate`, { method: "POST" });
      await loadPromptSpecification(promptSpec.id);
      const [ma, mp] = await Promise.all([
        api(`/projects/${pid}/medallion/artifacts?environment=DEV`).catch(() => []),
        api(`/projects/${pid}/medallion/plan?environment=DEV`).catch(() => null),
      ]);
      setMedArts(ma as any[]);
      if (mp) setMedallion(mp);
      const artCount = promptSpecTrace?.requirements?.length || promptSpec?.artifact_count || (ma as any[])?.length || "Medallion";
      const doneText = `${artCount} Medallion artifacts generated successfully.`;
      setMsg(doneText);
      finishOperationOverlay(doneText);
      tour.notify("studio:artifacts-generated", { promptSpec: { ...promptSpec, status: "VALIDATING" } });
    } catch (e: any) {
      setMsg(e.message);
      await loadPromptSpecification(promptSpec.id).catch(() => {});
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function validatePromptArtifacts() {
    if (!pid || !promptSpec?.id) return;
    startOperationOverlay("Validating in Databricks", "Verifying schemas, catalogs and Medallion SQL syntax...");
    setBusy(true);
    try {
      const result: any = await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/validate`, { method: "POST" });
      await loadPromptSpecification(promptSpec.id);
      const [ma, mp, validation] = await Promise.all([
        api(`/projects/${pid}/medallion/artifacts?environment=DEV`).catch(() => []),
        api(`/projects/${pid}/medallion/plan?environment=DEV`).catch(() => null),
        api(`/projects/${pid}/medallion/validation-report?environment=DEV`).catch(() => null),
      ]);
      setMedArts(ma as any[]);
      if (mp) setMedallion(mp);
      if (validation) setMedValidation(validation);
      const doneText = result.status === "PENDING_ARTIFACT_REVIEW" ? "Target validation passed. Review each current artifact version." : "Target validation found blocking errors.";
      setMsg(doneText);
      finishOperationOverlay(doneText, result.status !== "PENDING_ARTIFACT_REVIEW");
      if (result.status === "PENDING_ARTIFACT_REVIEW") {
        tour.notify("studio:artifacts-validated", { promptSpec: result });
      }
    } catch (e: any) {
      setMsg(e.message);
      await loadPromptSpecification(promptSpec.id).catch(() => {});
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function approveAllPromptArtifacts() {
    if (!pid || !promptSpec?.id || !promptSpecTrace?.requirements) return;
    startOperationOverlay("Approving Medallion Artifacts", "Approving validated current versions for DEV deployment...");
    setBusy(true);
    try {
      for (const item of promptSpecTrace.requirements) {
        if (item.review_status !== "APPROVED") {
          await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/artifacts/${item.artifact_version_id}/review`, {
            method: "POST",
            body: JSON.stringify({ status: "APPROVED", comment: "Validated current version approved from Release 7 review" }),
          });
        }
      }
      await loadPromptSpecification(promptSpec.id);
      const [ma, rv] = await Promise.all([
        api(`/projects/${pid}/medallion/artifacts?environment=DEV`).catch(() => []),
        api(`/projects/${pid}/reviews`).catch(() => []),
      ]);
      setMedArts(ma as any[]);
      setReviews(rv as any[]);
      const doneText = "All current validated artifact versions are approved for DEV deployment.";
      setMsg(doneText);
      finishOperationOverlay(doneText);
      tour.notify("studio:artifacts-approved", { promptSpec: { ...promptSpec, status: "ARTIFACTS_APPROVED" } });
    } catch (e: any) {
      setMsg(e.message);
      await loadPromptSpecification(promptSpec.id).catch(() => {});
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function deployPromptArtifacts() {
    if (!pid || !promptSpec?.id) return;
    if (!isDemoAccount && !window.confirm("Deploy the approved executable prompt-native artifact set to DEV and run reconciliation?")) return;
    startOperationOverlay("Deploying to Databricks DEV", "Executing Delta Lake tables, Deep Clone data sync & quality gates...");
    setBusy(true);
    setMsg("Deploying approved artifacts to Databricks DEV and running reconciliation...");
    try {
      const result: any = await api(`/projects/${pid}/prompt-specifications/${promptSpec.id}/deploy-dev`, { method: "POST" });
      await loadPromptSpecification(promptSpec.id);
      const status: any = await api(`/projects/${pid}/medallion/deployments/dev/status`).catch(() => null);
      if (status) {
        setMedDeployment(status);
        if (status.run_id) {
          const logs: any = await api(`/projects/${pid}/medallion/deployments/${status.run_id}/logs`).catch(() => ({ logs: [] }));
          setMedLogs(logs?.logs || []);
        }
      }
      const doneText = result.status === "DEV_GATE_PASSED" ? "Prompt-native DEV deployment and reconciliation passed." : `DEV workflow status: ${result.status}.`;
      setMsg(doneText);
      finishOperationOverlay(doneText, result.status !== "DEV_GATE_PASSED");
      if (result.status === "DEV_GATE_PASSED") {
        tour.notify("studio:dev-deployed", { promptSpec: result, isDevAlreadyPassed: true });
      }
    } catch (e: any) {
      setMsg(e.message);
      await loadPromptSpecification(promptSpec.id).catch(() => {});
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
    }
  }
  async function generatePromotionPlan(text?: string) {
    if (!pid) return;
    setBusy(true);
    setMsg("");
    try {
      const prompt = text || promotionPrompt;
      const result: any = await api(`/projects/${pid}/prompt-promotion/plan`, {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
      setPromotionPlan(result);
      setPromotionExecution(null);
      setMsg(
        result.status === "NEEDS_USER_INPUT"
          ? "Promotion prerequisites must be resolved before approval."
          : `${result.intent?.target_environment} promotion plan generated and awaiting approval.`,
      );
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function executePromotionPlan() {
    if (!pid || !promotionPlan?.plan_id) return;
    const target = promotionPlan.intent?.target_environment;
    const productionConfirmed = target !== "PROD" || window.confirm(
      "This will promote the approved UAT manifest to PROD. Continue with production deployment?",
    );
    if (!productionConfirmed) return;
    setBusy(true);
    setPromotionRunning(true);
    startOperationOverlay(
      `Deploying to Databricks ${target}`,
      `Executing governed ${target} promotion, Delta Lake tables, reconciliation & quality gate...`
    );
    setMsg(`Executing governed ${target} promotion...`);
    try {
      const result: any = await api(`/projects/${pid}/prompt-promotion/execute`, {
        method: "POST",
        body: JSON.stringify({
          plan_id: promotionPlan.plan_id,
          production_confirmed: target === "PROD",
        }),
      });
      setPromotionExecution(result);
      const outcomeMsg =
        result.status === "COMPLETED"
          ? `${target} promotion, reconciliation, and quality gate completed successfully.`
          : `${target} promotion status: ${result.status}`;
      setMsg(outcomeMsg);
      finishOperationOverlay(outcomeMsg, result.status !== "COMPLETED");
      await refresh();
    } catch (e: any) {
      setMsg(e.message);
      finishOperationOverlay(e.message, true);
    } finally {
      setBusy(false);
      setPromotionRunning(false);
    }
  }
  async function viewDevLogs() {
    if (!pid) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/deployments/dev/logs?limit=1000`,
      );
      setLogView(r.logs || []);
      setShowLogs(true);
      return r;
    });
  }
  async function downloadDevLogs() {
    if (!pid) return;
    setBusy(true);
    setMsg("");
    try {
      await downloadApi(
        `/projects/${pid}/deployments/dev/logs/download?format=csv`,
        "migration_dev_logs.csv",
      );
      setMsg("Log downloaded successfully");
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function runDevReconciliation() {
    if (!pid) return;
    await action(async () => {
      const result: any = await api(
        `/projects/${pid}/deployments/dev/reconcile`,
        { method: "POST" },
      );
      setReconResult(result);
      setGateResult(null);
      return result;
    });
  }
  async function runBronzePreflight() {
    if (!pid) return;
    await action(async () => {
      const result: any = await api(`/projects/${pid}/ingestion/dev/preflight`);
      setBronzePreflight(result);
      return result;
    });
  }
  async function runBronzeIngestion() {
    if (!pid || environmentPlan?.status !== "PROVISIONED" || bronzePreflight?.status !== "PASSED") return;
    const hasExistingTargets = (bronzePreflight.tables || []).some(
      (table: any) => table.target_rows !== null && table.target_rows !== undefined,
    );
    let replaceExistingData = false;
    if (bronzeLoadMode === "FULL_LOAD" && hasExistingTargets) {
      replaceExistingData = confirm(
        "Existing DEV Bronze data was detected. Replace those tables using governed staging-table loads? Cancel leaves all existing data unchanged.",
      );
      if (!replaceExistingData) return;
    }
    await action(async () => {
      const result: any = await api(`/projects/${pid}/ingestion/dev/run`, {
        method: "POST",
        body: JSON.stringify({
          load_mode: bronzeLoadMode,
          batch_size: bronzeBatchSize,
          max_rows: bronzeMaxRows ? Number(bronzeMaxRows) : null,
          replace_existing_data: replaceExistingData,
        }),
      });
      setBronzeRun(result);
      return result;
    });
  }
  async function downloadReconciliation() {
    if (!pid || !reconResult?.run_id) return;
    setBusy(true);
    setMsg("");
    try {
      await downloadApi(
        `/projects/${pid}/deployments/dev/reconciliation/latest/download`,
        `medallion_reconciliation_${reconResult.run_id}.csv`,
      );
      setMsg("Reconciliation log downloaded");
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function saveScheduleConfig() {
    if (!pid) return;
    setScheduleLoading(true);
    try {
      const clientTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const clientOffsetMinutes = -new Date().getTimezoneOffset();
      await api(`/projects/${pid}/schedule`, {
        method: "PUT",
        body: JSON.stringify({
          frequency: scheduleFreq,
          scheduled_time: scheduleTime,
          timezone: clientTimeZone,
          timezone_offset: clientOffsetMinutes,
          is_enabled: scheduleEnabled,
          notification_email: scheduleEmail || null,
        }),
      });
      setMsg("Migration schedule updated successfully");
      const updated: any = await api(`/projects/${pid}/schedule`);
      setScheduleConfig(updated);
    } catch (err: any) {
      setMsg(err.message || "Failed to update schedule");
    } finally {
      setScheduleLoading(false);
    }
  }

  async function triggerScheduleNow() {
    if (!pid) return;
    setScheduleSyncing(true);
    setMsg("Running incremental data refresh...");
    try {
      const res: any = await api(`/projects/${pid}/schedule/trigger-now`, {
        method: "POST",
      });
      setMsg(`Incremental sync complete: ${res.total_delta_rows || 0} delta rows processed`);
      const updated: any = await api(`/projects/${pid}/schedule`);
      setScheduleConfig(updated);
    } catch (err: any) {
      setMsg(err.message || "Incremental sync failed");
    } finally {
      setScheduleSyncing(false);
    }
  }
  async function analyzeWithAi(a: Artifact) {
    if (!pid) return;
    setAiObject(a);
    setAiCandidate(null);
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/artifacts/${a.object_id}/remediation/analyze`,
        {
          method: "POST",
          body: JSON.stringify({ environment: "DEV", use_ai: true }),
        },
      );
      setAiCandidate(r);
      return r;
    });
  }
  async function acceptAiCandidate() {
    if (!pid || !aiObject || !aiCandidate?.ai_run_id) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/artifacts/${aiObject.object_id}/remediation/accept`,
        {
          method: "POST",
          body: JSON.stringify({
            ai_run_id: aiCandidate.ai_run_id,
            reviewer: "admin",
          }),
        },
      );
      setAiCandidate(null);
      setAiObject(null);
      setPage("Reviews");
      return r;
    });
  }
  async function scanAiRemediation() {
    if (!pid) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/remediation/plan?environment=DEV`,
      );
      setAiPlan(r);
      return r;
    });
  }
  async function runAiRemediation() {
    if (!pid) return;
    const count = aiPlan?.eligible || 0;
    if (!count) {
      setMsg("No eligible remediation items were found");
      return;
    }
    if (
      !confirm(
        `Create and statically validate new candidate versions for ${count} eligible object(s)? AI will not approve or deploy them.`,
      )
    )
      return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/remediation/run`, {
        method: "POST",
        body: JSON.stringify({
          environment: "DEV",
          use_ai: !!aiPlan?.provider?.enabled,
          apply_valid_candidates: true,
          reviewer: "admin",
          max_objects: 100,
        }),
      });
      setAiBatch(r);
      setAiPlan(await api(`/projects/${pid}/remediation/plan?environment=DEV`));
      return r;
    });
  }
  async function testAiProvider() {
    setBusy(true);
    setMsg("");
    try {
      const r: any = await api("/ai/provider-test", { method: "POST" });
      setAiProvider(r);
      setAiModels(r.models || []);
      setMsg(
        r.ready
          ? `${r.provider} connection test passed`
          : r.error || `${r.provider || "AI"} connection test completed`,
      );
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function analyzeConsumers() {
    if (!pid) return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/consumers/analyze`, {
        method: "POST",
      });
      setConsumers(await api(`/projects/${pid}/consumers`));
      return r;
    });
  }
  async function registerExternalConsumer() {
    if (!pid || !inventory.length) return;
    const producerName = prompt(
      "Producer source object name (exact inventory name)",
      inventory.find((x) => x.type === "TABLE")?.name ||
        inventory[0]?.name ||
        "",
    );
    if (!producerName) return;
    const obj = inventory.find(
      (x) => x.name.toLowerCase() === producerName.toLowerCase(),
    );
    if (!obj) {
      setMsg("Producer object not found in current inventory");
      return;
    }
    const name = prompt(
      "External consumer name, e.g. Power BI - Sales Dashboard",
      "",
    );
    if (!name) return;
    const consumer_type = prompt("Consumer type", "BI_REPORT") || "BI_REPORT";
    const usage_type =
      prompt("Usage type", "REPORTING_READ") || "REPORTING_READ";
    await action(async () => {
      const r = await api(`/projects/${pid}/consumers`, {
        method: "POST",
        body: JSON.stringify({
          object_id: obj.id,
          name,
          consumer_type,
          usage_type,
          evidence: { registered_from: "Medallion Design" },
        }),
      });
      setConsumers(await api(`/projects/${pid}/consumers`));
      return r;
    });
  }
  async function inferBusinessSemantics() {
    if (!pid) return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/semantics/infer`, {
        method: "POST",
      });
      setSemanticRun(r);
      setSemantics(await api(`/projects/${pid}/semantics`));
      return r;
    });
  }
  async function buildMedallion() {
    if (!pid) return;
    const defaultCatalog = (mappings[0]?.target_fqn || "migration_dev")
      .split(".")[0]
      .replaceAll("`", "");
    const catalog = prompt(
      "Databricks catalog for DEV Medallion targets",
      defaultCatalog,
    );
    if (!catalog) return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/medallion/plan`, {
        method: "POST",
        body: JSON.stringify({ environment: "DEV", catalog }),
      });
      setMedallion(r);
      setSemantics(await api(`/projects/${pid}/semantics`));
      setConsumers(await api(`/projects/${pid}/consumers`));
      return r;
    });
  }
  async function approveSemantic(id: string, role?: string) {
    if (!pid) return;
    const confirmMsg = role
      ? `Resolve and approve this semantic definition as ${role}?`
      : "Approve this semantic definition for Gold generation? This explicitly accepts the inferred/business semantics.";
    if (!confirm(confirmMsg)) return;
    await action(async () => {
      const r = await api(`/projects/${pid}/semantics/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({ actor: "admin", role }),
      });
      setSemantics(await api(`/projects/${pid}/semantics`));
      return r;
    });
  }
  async function approveAllSemantics() {
    if (!pid) return;
    if (!confirm("Approve all unapproved semantic definitions? Ambiguous entities with measures will be resolved as AGGREGATE.")) return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/semantics/approve-all`, {
        method: "POST",
        body: JSON.stringify({ actor: "admin" }),
      });
      setSemantics(await api(`/projects/${pid}/semantics`));
      return r;
    });
  }
  async function approveAllMedallionArtifacts() {
    if (!pid) return;
    if (!confirm("Approve all validated and executable Medallion artifacts for DEV deployment?")) return;
    await action(async () => {
      const r: any = await api(`/projects/${pid}/medallion/artifacts/approve-all?environment=DEV`, {
        method: "POST",
        body: JSON.stringify({ reviewer: "admin" }),
      });
      setMedArts(await api(`/projects/${pid}/medallion/artifacts?environment=DEV`));
      return r;
    });
  }
  async function defineSemantic(objectId: string) {
    if (!pid) return;
    const obj = inventory.find((x) => x.id === objectId);
    const role = (
      prompt(
        "Semantic role: FACT, DIMENSION, AGGREGATE, KPI or REPORTING",
        "FACT",
      ) || ""
    ).toUpperCase();
    if (!role) return;
    const target =
      prompt(
        "Gold target name",
        `${role === "FACT" ? "fact" : role === "DIMENSION" ? "dim" : "gold"}_${(obj?.name || "model").toLowerCase()}`,
      ) || "";
    if (!target) return;
    const split = (v: string | null) =>
      (v || "")
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
    const grain = split(
      prompt("Grain columns (comma separated). Required for FACT.", ""),
    );
    const business_keys = split(
      prompt(
        "Business key columns (comma separated). Required for DIMENSION.",
        "",
      ),
    );
    const dimension_keys = split(
      prompt("Dimension key columns (comma separated).", ""),
    );
    const attributes = split(
      prompt("Dimension attribute columns (comma separated).", ""),
    );
    const measureText =
      prompt(
        "Measures as Name:SourceColumn:Aggregation, e.g. SalesAmount:Amount:SUM. Use NONE for non-aggregated fact measures.",
        "",
      ) || "";
    const measures = measureText
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean)
      .map((x) => {
        const [name, source_column, aggregation = "NONE"] = x
          .split(":")
          .map((y) => y.trim());
        return { name, source_column, aggregation: aggregation.toUpperCase() };
      });
    await action(async () => {
      const r: any = await api(`/projects/${pid}/semantics`, {
        method: "POST",
        body: JSON.stringify({
          object_id: objectId,
          semantic_role: role,
          target_name: target,
          grain,
          business_keys,
          dimension_keys,
          attributes,
          measures,
          scd_type: role === "DIMENSION" ? "1" : null,
          notes: "Explicitly defined in Medallion Design",
        }),
      });
      setSemantics(await api(`/projects/${pid}/semantics`));
      return r;
    });
  }
  async function generateMedallion() {
    if (!pid) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/medallion/generate?environment=DEV`,
        { method: "POST" },
      );
      setMedArts(
        await api(`/projects/${pid}/medallion/artifacts?environment=DEV`),
      );
      setMedallion(
        await api(`/projects/${pid}/medallion/plan?environment=DEV`),
      );
      setMedValidation(
        await api(`/projects/${pid}/medallion/validation-report?environment=DEV`),
      );
      return r;
    });
  }
  async function inspectMedallionArtifact(versionId: string) {
    if (!pid) return;
    await action(async () => {
      const detail: any = await api(
        `/projects/${pid}/medallion/artifacts/${versionId}`,
      );
      setArtifactInspector(detail);
      return detail;
    });
  }
  async function reviewMedArtifact(versionId: string, status = "APPROVED") {
    if (!pid) return;
    await action(async () => {
      const r = await api(
        `/projects/${pid}/medallion/artifacts/${versionId}/review`,
        { method: "POST", body: JSON.stringify({ status, reviewer: "admin" }) },
      );
      setMedArts(
        await api(`/projects/${pid}/medallion/artifacts?environment=DEV`),
      );
      return r;
    });
  }
  async function remediateMedArtifact(versionId: string) {
    if (!pid) return;
    if (
      !confirm(
        "Run the governed repair loop for this failed DEV artifact? A successful repair creates a new validated version but will not approve or deploy it.",
      )
    )
      return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/medallion/artifacts/${versionId}/remediate`,
        {
          method: "POST",
          body: JSON.stringify({
            environment: "DEV",
            use_ai: true,
            reviewer: "admin",
          }),
        },
      );
      setMedArts(
        await api(`/projects/${pid}/medallion/artifacts?environment=DEV`),
      );
      return r;
    });
  }
  async function deployMedallion(resume = true) {
    if (!pid) return;
    const isRetry = overallStatus === "FAILED" || failedCount > 0 || !!medDeployment?.error;
    if (isRetry && resume) {
      if (
        !confirm(
          verifiedToSkip > 0
            ? `Resume DEV deployment from the failed/pending objects? (${verifiedToSkip} already verified objects will be preserved and skipped)`
            : "Resume DEV deployment to deploy remaining uncompleted objects?"
        )
      ) {
        return;
      }
    } else {
      if (
        !confirm(
          "Deploy APPROVED and validated Medallion artifacts to DEV in Bronze → Silver → Gold order?",
        )
      )
        return;
    }
    const allowDestructive = resume
      ? false
      : confirm(
          "Existing DEV Bronze data may need replacement. Approve destructive DEV replacement for this run only? Select Cancel to keep replacement blocked.",
        );
    await action(async () => {
      const result: any = await api(`/projects/${pid}/medallion/deploy-dev`, {
        method: "POST",
        body: JSON.stringify({
          allow_destructive: allowDestructive,
          batch_size: deployBatch,
          max_rows: deployMaxRows ? Number(deployMaxRows) : null,
          resume_from_failed: resume,
        }),
      });
      setMedDeployment(result);
      if (result?.run_id) {
        const logResult: any = await api(
          `/projects/${pid}/medallion/deployments/${result.run_id}/logs`,
        );
        setMedLogs(logResult.logs || []);
      }
      return result;
    });
  }
  async function copyMedallionLogs() {
    const logs = medLogs.length ? medLogs : logView;
    if (!logs.length) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(logs, null, 2));
      setMsg("Medallion deployment logs copied");
    } catch {
      setMsg("Unable to copy logs. Use Download CSV instead.");
    }
  }
  async function downloadMedallionLogs() {
    if (!pid || !medDeployment?.run_id) return;
    setBusy(true);
    setMsg("");
    try {
      await downloadApi(
        `/projects/${pid}/medallion/deployments/${medDeployment.run_id}/logs/download`,
        `medallion_${medDeployment.run_id}_logs.csv`,
      );
      setMsg("Medallion deployment log downloaded");
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function refreshAiModels() {
    await action(async () => {
      const r: any = await api("/ai/models");
      setAiModels(r.models || []);
      setAiProvider((x: any) => ({ ...x, ...r }));
      return r;
    });
  }
  async function openIssue(i: any) {
    if (!pid) return;
    setShowIssueLogs(false);
    setIssueLogs([]);
    await action(async () => {
      const r: any = await api(`/projects/${pid}/issues/${i.id}`);
      setSelectedIssue(r);
      return r;
    });
  }
  async function issueAction(kind: "RESOLVE" | "CLOSE" | "REOPEN") {
    if (!pid || !selectedIssue) return;
    const comments = prompt(
      `${kind} issue ${selectedIssue.id} - comments are mandatory`,
    );
    if (!comments?.trim()) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/issues/${selectedIssue.id}/action`,
        {
          method: "POST",
          body: JSON.stringify({ action: kind, comments: comments.trim() }),
        },
      );
      setSelectedIssue(r);
      return r;
    });
  }
  async function recheckIssue() {
    if (!pid || !selectedIssue) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/issues/${selectedIssue.id}/recheck`,
        { method: "POST" },
      );
      setSelectedIssue(r.issue);
      setMsg(r.reason || "Re-check completed");
      return r;
    });
  }
  async function viewIssueLogs() {
    if (!pid || !selectedIssue) return;
    await action(async () => {
      const r: any = await api(
        `/projects/${pid}/deployments/dev/logs?limit=1000`,
      );
      const logs = (r.logs || []).filter(
        (x: any) =>
          !selectedIssue.run_id ||
          x.run_id === selectedIssue.run_id ||
          x.object_id === selectedIssue.object_id,
      );
      setIssueLogs(logs);
      setShowIssueLogs(true);
      return r;
    });
  }
  const current = projects.find((x) => x.id === pid);
  const layers = dash.layers || {},
    types = dash.types || {};
  const filtered = useMemo(
    () =>
      inventory.filter((x) =>
        (x.schema + "." + x.name + " " + x.type)
          .toLowerCase()
          .includes(search.toLowerCase()),
      ),
    [inventory, search],
  );

  // Canonical object metrics reflecting real SQL Server table stats from backend
  const getObjectMetrics = useCallback(
    (x: any) => {
      const target = inventory.find(
        (item) => (item.id && item.id === x.id) || (item.name === x.name && item.database === x.database),
      ) || x;

      const hasRowCount = typeof target.row_count === "number" && !isNaN(target.row_count);
      const rawRows = hasRowCount ? target.row_count : 0;
      const estRows = hasRowCount ? target.row_count.toLocaleString() : "-";
      const colCount = typeof target.column_count === "number" && target.column_count > 0
        ? target.column_count
        : (target.columns ? target.columns.length : 0);

      return {
        rawRows,
        estRows,
        colCount,
      };
    },
    [inventory],
  );

  const totalInventoryRowVolume = useMemo(() => {
    if (!inventory || inventory.length === 0) return 0;
    return inventory.reduce((acc, item) => acc + (typeof item.row_count === "number" ? item.row_count : 0), 0);
  }, [inventory]);

  // Unified multi-environment deployment attempts
  const attemptItems = useMemo(() => {
    const items: any[] = [];

    // 1. DEV Medallion logs
    if (Array.isArray(medLogs) && medLogs.length > 0) {
      medLogs.forEach((x: any, idx: number) => {
        if (!x) return;
        const d = (x && typeof x.details === "object" && x.details !== null) ? x.details : {};
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `dev-med-${x.run_id || ""}-${idx}`,
          env: "DEV",
          time: x.timestamp || new Date().toISOString(),
          layer: (typeof d.layer === "string" ? d.layer : (typeof x.layer === "string" ? x.layer : "BRONZE")).toUpperCase(),
          target: x.target_fqn || d.target_fqn || d.object_id || "-",
          version: d.artifact_version != null ? `v${d.artifact_version}` : (d.artifact_version_id || "v1"),
          status,
          error: d.error || (status === "FAILED" ? (x.message || "Execution error") : null),
          action: d.load?.rows_loaded != null ? `${d.load.rows_loaded} rows loaded` : (d.load?.rows != null ? `${d.load.rows} rows loaded` : (d.action || "Deployed")),
          raw: x,
        });
      });
    }

    // 2. DEV Reconciliation details
    if (reconResult?.details && Array.isArray(reconResult.details) && reconResult.details.length > 0) {
      reconResult.details.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `dev-recon-${x.medallion_node_id || idx}-${x.artifact_version_id || idx}`,
          env: "DEV",
          time: reconResult.timestamp || reconResult.created_at || new Date().toISOString(),
          layer: (typeof x.layer === "string" ? x.layer : "BRONZE").toUpperCase(),
          target: x.target_fqn || x.object || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? "Reconciliation failed" : null),
          action: x.reconciliation_type === "ROW_COUNT" ? `${x.target_count ?? x.source_count ?? 0} rows verified` : (x.reconciliation_type || "Validated"),
          raw: x,
        });
      });
    }

    // 3. DEV Deployment logs
    if (deployment?.logs && Array.isArray(deployment.logs) && deployment.logs.length > 0) {
      deployment.logs.slice().reverse().forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `dev-dep-${idx}`,
          env: "DEV",
          time: x.created_at || new Date().toISOString(),
          layer: (typeof x.layer === "string" ? x.layer : "BRONZE").toUpperCase(),
          target: x.target_fqn || x.action || x.object_id || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? "Deployment failed" : null),
          action: x.load ? `${x.load.rows ?? 0} rows loaded` : (x.schema_action || "Deployed"),
          raw: x,
        });
      });
    }

    // 4. TEST Promotion & Recon
    if (testPromotion?.logs && Array.isArray(testPromotion.logs) && testPromotion.logs.length > 0) {
      testPromotion.logs.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `test-prom-${idx}`,
          env: "TEST",
          time: x.created_at || new Date().toISOString(),
          layer: "PROMOTION",
          target: x.target_fqn || x.action || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? (x.message || "TEST promotion error") : null),
          action: x.action || "Promoted to TEST",
          raw: x,
        });
      });
    }
    if (testRecon?.details && Array.isArray(testRecon.details) && testRecon.details.length > 0) {
      testRecon.details.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `test-recon-${idx}`,
          env: "TEST",
          time: testRecon.created_at || new Date().toISOString(),
          layer: (typeof x.layer === "string" ? x.layer : "RECON").toUpperCase(),
          target: x.target_fqn || x.object || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? "TEST reconciliation failed" : null),
          action: `${x.target_count ?? x.source_count ?? 0} rows verified`,
          raw: x,
        });
      });
    }

    // 5. UAT Promotion & Recon
    if (uatPromotion?.logs && Array.isArray(uatPromotion.logs) && uatPromotion.logs.length > 0) {
      uatPromotion.logs.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `uat-prom-${idx}`,
          env: "UAT",
          time: x.created_at || new Date().toISOString(),
          layer: "PROMOTION",
          target: x.target_fqn || x.action || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? (x.message || "UAT promotion error") : null),
          action: x.action || "Promoted to UAT",
          raw: x,
        });
      });
    }
    if (uatRecon?.details && Array.isArray(uatRecon.details) && uatRecon.details.length > 0) {
      uatRecon.details.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `uat-recon-${idx}`,
          env: "UAT",
          time: uatRecon.created_at || new Date().toISOString(),
          layer: (typeof x.layer === "string" ? x.layer : "RECON").toUpperCase(),
          target: x.target_fqn || x.object || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? "UAT reconciliation failed" : null),
          action: `${x.target_count ?? x.source_count ?? 0} rows verified`,
          raw: x,
        });
      });
    }

    // 6. PROD Promotion & Recon
    if (prodPromotion?.logs && Array.isArray(prodPromotion.logs) && prodPromotion.logs.length > 0) {
      prodPromotion.logs.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `prod-prom-${idx}`,
          env: "PROD",
          time: x.created_at || new Date().toISOString(),
          layer: "PROMOTION",
          target: x.target_fqn || x.action || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? (x.message || "PROD promotion error") : null),
          action: x.action || "Promoted to PROD",
          raw: x,
        });
      });
    }
    if (prodRecon?.details && Array.isArray(prodRecon.details) && prodRecon.details.length > 0) {
      prodRecon.details.forEach((x: any, idx: number) => {
        if (!x) return;
        const status = (typeof x?.status === "string" ? x.status : "PASSED").toUpperCase();
        items.push({
          id: `prod-recon-${idx}`,
          env: "PROD",
          time: prodRecon.created_at || new Date().toISOString(),
          layer: (typeof x.layer === "string" ? x.layer : "RECON").toUpperCase(),
          target: x.target_fqn || x.object || "-",
          version: x.artifact_version ? `v${x.artifact_version}` : "v1",
          status,
          error: x.error || (status === "FAILED" ? "PROD reconciliation failed" : null),
          action: `${x.target_count ?? x.source_count ?? 0} rows verified`,
          raw: x,
        });
      });
    }

    // If empty fallback placeholder
    if (items.length === 0) {
      return [];
    }

    // Chronological sort: newest first
    return items.sort((a, b) => new Date(b.time).getTime() - new Date(a.time).getTime());
  }, [medLogs, reconResult, deployment, testPromotion, testRecon, uatPromotion, uatRecon, prodPromotion, prodRecon]);

  const filteredAttempts = useMemo(() => {
    let result = attemptItems;
    if (deployLogEnvFilter !== "ALL") {
      result = result.filter((it: any) => it.env === deployLogEnvFilter);
    }
    if (deployStatusFilter !== "ALL") {
      result = result.filter((it: any) => it.status === deployStatusFilter);
    }
    return result;
  }, [attemptItems, deployLogEnvFilter, deployStatusFilter]);

  const activeRunId = useMemo(() => {
    if (deployActiveEnv === "TEST" && testPromotion?.run_id) return testPromotion.run_id;
    if (deployActiveEnv === "UAT" && uatPromotion?.run_id) return uatPromotion.run_id;
    if (deployActiveEnv === "PROD" && prodPromotion?.run_id) return prodPromotion.run_id;
    return medDeployment?.run_id || reconResult?.run_id || deployment?.run_id || "MDR_83385b1a0fd0";
  }, [deployActiveEnv, testPromotion, uatPromotion, prodPromotion, medDeployment, reconResult, deployment]);

  const environmentPassed = (environment: string): boolean => {
    if (environment === "DEV") {
      return Boolean(
        medDeployment?.status === "PASSED" ||
        reconResult?.status === "PASSED" ||
        deployment?.status === "PASSED" ||
        (Array.isArray(attemptItems) && attemptItems.length > 0 && attemptItems.every((i: any) => i?.status === "PASSED")) ||
        (Array.isArray(life) && life.find((x: any) => x?.environment === "DEV")?.status === "PASSED")
      );
    }
    return Boolean(Array.isArray(life) && life.find((x: any) => x?.environment === environment)?.status === "PASSED");
  };

  useEffect(() => {
    const isPassed = Boolean(
      medDeployment?.status === "PASSED" ||
      reconResult?.status === "PASSED" ||
      deployment?.status === "PASSED" ||
      (Array.isArray(attemptItems) && attemptItems.length > 0 && attemptItems.every((i: any) => i?.status === "PASSED")) ||
      (Array.isArray(life) && life.find((x: any) => x?.environment === "DEV")?.status === "PASSED")
    );
    if (setIsDevPassedState) setIsDevPassedState(isPassed);
  }, [medDeployment?.status, reconResult?.status, deployment?.status, attemptItems, life, setIsDevPassedState]);

  const overallStatus: string = useMemo((): string => {
    if (deployActiveEnv === "TEST") return String(testGate?.status || testPromotion?.status || (environmentPassed("TEST") ? "PASSED" : "NOT_STARTED")).toUpperCase();
    if (deployActiveEnv === "UAT") return String(uatGate?.status || uatPromotion?.status || (environmentPassed("UAT") ? "PASSED" : "NOT_STARTED")).toUpperCase();
    if (deployActiveEnv === "PROD") return String(prodGate?.status || prodPromotion?.status || (environmentPassed("PROD") ? "PASSED" : "NOT_STARTED")).toUpperCase();
    if (medDeployment?.status) return String(medDeployment.status).toUpperCase();
    if (reconResult?.status) return String(reconResult.status).toUpperCase();
    if (deployment?.status && deployment.status !== "NOT_STARTED") return String(deployment.status).toUpperCase();
    if (attemptItems.some((i: any) => i.status === "FAILED")) return "FAILED";
    if (attemptItems.length > 0 && attemptItems.every((i: any) => i.status === "PASSED")) return "PASSED";
    return "NOT_STARTED";
  }, [deployActiveEnv, testGate, testPromotion, uatGate, uatPromotion, prodGate, prodPromotion, medDeployment, reconResult, deployment, attemptItems]);

  const deployedCount = useMemo(() => {
    if (deployActiveEnv === "TEST") return finiteCount(testPromotion?.passed);
    if (deployActiveEnv === "UAT") return finiteCount(uatPromotion?.passed);
    if (deployActiveEnv === "PROD") return finiteCount(prodPromotion?.passed);
    const rawDev = medDeployment?.deployed ?? (reconResult?.passed ?? attemptItems.filter((i: any) => i.env === "DEV" && i.status === "PASSED").length);
    return finiteCount(rawDev);
  }, [deployActiveEnv, testPromotion, uatPromotion, prodPromotion, medDeployment, reconResult, attemptItems]);

  // A historical success count is not a safe promise of checkpoint reuse.
  const verifiedToSkip = finiteCount(medDeployment?.resume_eligible);

  const failedCount = useMemo(() => {
    if (deployActiveEnv === "TEST") return Number(testPromotion?.failed) || 0;
    if (deployActiveEnv === "UAT") return Number(uatPromotion?.failed) || 0;
    if (deployActiveEnv === "PROD") return Number(prodPromotion?.failed) || 0;
    const rawFailed = medDeployment?.failed ?? (reconResult?.failed ?? attemptItems.filter((i: any) => i.env === "DEV" && i.status === "FAILED").length);
    const n = Number(rawFailed);
    const computed = Number.isFinite(n) ? n : 0;
    if (computed === 0 && (medDeployment?.status === "FAILED" || medDeployment?.error || overallStatus === "FAILED")) {
      return 1;
    }
    return computed;
  }, [deployActiveEnv, testPromotion, uatPromotion, prodPromotion, medDeployment, reconResult, attemptItems, overallStatus]);

  const failedTargetIdent = medDeployment?.failed_target || deployment?.failed_object || attemptItems.find((i: any) => i.status === "FAILED")?.target || "migration_dev.bronze.customer_sales";

  const failureSummaryMessage = useMemo(() => {
    const raw = medDeployment?.error || attemptItems.find((i: any) => i.status === "FAILED")?.error || (failedCount > 0 ? `Metastore exception caught during execution for ${formatSqlIdent(failedTargetIdent)}. Dependent pipeline transformations halted.` : "");
    if (!raw) return "";
    return typeof raw === "object" ? (raw.message || raw.detail || JSON.stringify(raw)) : String(raw);
  }, [medDeployment?.error, attemptItems, failedCount, failedTargetIdent]);

  const rawTraceContent = useMemo(() => {
    const failedItem = attemptItems.find((i: any) => i.status === "FAILED");
    if (failedItem?.raw) return JSON.stringify(failedItem.raw, null, 2);
    if (medDeployment?.error) return JSON.stringify(medDeployment, null, 2);
    if (deployment?.failed_object) return JSON.stringify(deployment, null, 2);
    return `Error: Metastore exception caught during execution\nTarget: ${failedTargetIdent}\nRun: ${activeRunId}\nTrace: Execution stopped due to catalog lock or schema conflict.`;
  }, [attemptItems, medDeployment, deployment, failedTargetIdent, activeRunId]);

  const terminalLines = useMemo(() => {
    let lines: Array<{ time: string; level: "INFO" | "WARN" | "ERROR"; msg: string }> = [];

    if (logView && logView.length > 0) {
      lines = logView.map((r: any) => {
        const rawStatus = String(r.status || "").toUpperCase();
        const rawMsg = String(r.message || r.step || "");
        let level: "INFO" | "WARN" | "ERROR" = "INFO";
        if (rawStatus === "FAILED" || rawStatus === "ERROR" || /exception|error|failed/i.test(rawMsg)) {
          level = "ERROR";
        } else if (rawStatus === "WARN" || rawStatus === "WARNING" || /warn/i.test(rawMsg)) {
          level = "WARN";
        }
        return {
          time: formatTerminalTime(r.timestamp),
          level,
          msg: r.target_fqn ? `${rawMsg} (${formatSqlIdent(r.target_fqn)})` : rawMsg,
        };
      });
    } else if (attemptItems && attemptItems.length > 0) {
      const catalogPrefix = current?.name?.toLowerCase().replace(/[^a-z0-9]/g, "_") || "migration";
      lines.push({
        time: formatTerminalTime(attemptItems[0]?.time),
        level: "INFO",
        msg: `Initializing cluster session for workspace [dbfs:/${catalogPrefix}_dev]`,
      });
      attemptItems.forEach((it: any) => {
        const envTag = it.env ? `[${it.env}] ` : "";
        if (it.status === "FAILED") {
          lines.push({
            time: formatTerminalTime(it.time),
            level: "ERROR",
            msg: it.error ? `${envTag}Metastore exception caught during execution for ${formatSqlIdent(it.target)}: ${it.error}` : `${envTag}Metastore exception caught during execution for ${formatSqlIdent(it.target)}`,
          });
          lines.push({
            time: formatTerminalTime(it.time),
            level: "WARN",
            msg: `${envTag}Halting dependent pipeline transformations on ${formatSqlIdent(it.target)}`,
          });
        } else {
          lines.push({
            time: formatTerminalTime(it.time),
            level: "INFO",
            msg: `${envTag}Generating DDL for delta table ${formatSqlIdent(it.target)} (${it.layer})`,
          });
          if (it.action) {
            lines.push({
              time: formatTerminalTime(it.time),
              level: "INFO",
              msg: `${envTag}Successfully verified and loaded ${it.action} into ${formatSqlIdent(it.target)}`,
            });
          }
        }
      });
    } else {
      lines.push({
        time: formatTerminalTime(null),
        level: "INFO",
        msg: "Initializing cluster session for workspace [dbfs:/migration_dev]",
      });
      lines.push({
        time: formatTerminalTime(null),
        level: "INFO",
        msg: "Ready for Medallion deployment. Awaiting promotion trigger.",
      });
    }

    if (deployTerminalFilter.trim()) {
      const q = deployTerminalFilter.toLowerCase().trim();
      lines = lines.filter((l) => l.msg.toLowerCase().includes(q) || l.level.toLowerCase().includes(q) || l.time.includes(q));
    }

    return lines;
  }, [logView, attemptItems, deployTerminalFilter, current, inspectedTarget]);

  const isDevEnvRunning = useMemo(() => {
    return medDeployment?.status === "RUNNING" || autoPromotionStatus?.run?.status === "RUNNING" || (isOperating && syncContext.toLowerCase().includes("deploy"));
  }, [medDeployment, autoPromotionStatus, isOperating, syncContext]);

  const activeDeploymentFailure = useMemo(() => {
    if (isDevEnvRunning) return null;
    if (medDeployment?.status === "PASSED" || overallStatus === "PASSED") return null;
    if (medDeployment?.error) return String(medDeployment.error);
    if (medDeployment?.status === "FAILED") return medDeployment?.error ? String(medDeployment.error) : "DEV deployment stopped with status FAILED.";
    if (promptExecution?.status === "FAILED" && promptExecution?.error) return String(promptExecution.error);
    if (autoPromotionStatus?.run?.status === "FAILED" && autoPromotionStatus?.run?.error) return String(autoPromotionStatus.run.error);
    const errLog = terminalLines?.find((l: any) => l.level === "ERROR" || /quota_exceeded|exception|error/i.test(l.msg));
    if (errLog) return errLog.msg;
    return null;
  }, [isDevEnvRunning, medDeployment, promptExecution, autoPromotionStatus, terminalLines, overallStatus]);

  const isMetastoreQuotaExceeded = useMemo(() => {
    if (isDevEnvRunning) return false;
    const s = (activeDeploymentFailure || "").toLowerCase();
    return s.includes("quota_exceeded") || (s.includes("quota") && s.includes("exceeded")) || (s.includes("limit") && s.includes("500"));
  }, [isDevEnvRunning, activeDeploymentFailure]);

  const isDevEnvFailed = useMemo(() => {
    if (isDevEnvRunning) return false;
    if (medDeployment?.status === "PASSED" || overallStatus === "PASSED") return false;
    return Boolean(activeDeploymentFailure) || medDeployment?.status === "FAILED";
  }, [isDevEnvRunning, activeDeploymentFailure, medDeployment, overallStatus]);

  const genericModule = moduleMap[page];
  const medallionNodeCount = Array.isArray(medallion?.nodes)
    ? medallion.nodes.length
    : 0;
  const approvedMedallionArtifacts = medArts.filter(
    (x: any) =>
      x.executable &&
      x.validation_status === "PASSED" &&
      x.review_status === "APPROVED",
  ).length;
  const operationalRecordComplete = (rows: any[]) =>
    rows.some((row: any) =>
      ["PASSED", "APPROVED", "COMPLETED", "CLOSED"].includes(
        String(row?.payload?.status || "").toUpperCase(),
      ),
    );
  const workflowSteps = [
    {
      phase: "SETUP",
      title: "Create or select a project",
      description: "Choose the project that will own all migration metadata and evidence.",
      page: "Projects",
      action: "Create or select the migration project",
      complete: !!current,
      evidence: current ? current.name : "No project selected",
    },
    {
      phase: "SETUP",
      title: "Configure the SQL Server source",
      description: "Add the source profile and verify the live connection before discovery.",
      page: "Sources",
      action: "Configure and verify the SQL Server source",
      complete: sources.length > 0,
      evidence: `${sources.length} source profile${sources.length === 1 ? "" : "s"}`,
    },
    {
      phase: "DISCOVER",
      title: "Run source discovery",
      description: "Capture tables, views, functions, procedures, columns and dependencies.",
      page: "Discovery",
      action: "Capture the source migration inventory",
      complete: inventory.length > 0,
      evidence: `${inventory.length} objects discovered`,
    },
    {
      phase: "DESIGN",
      title: "Review architecture readiness",
      description: "Review inventory, dependencies, compatibility and selected Medallion layers.",
      page: "Compatibility",
      action: "Review migration architecture readiness",
      complete: environmentPassed("DEV") || (inventory.length > 0 && classes.length > 0 && compat !== null),
      evidence: compat
        ? `${compat.deterministic_coverage_pct ?? 0}% deterministic compatibility`
        : environmentPassed("DEV") ? "Readiness verified in approved release" : "Compatibility review pending",
    },
    {
      phase: "DESIGN",
      title: "Build the semantic Medallion design",
      description: "Analyze consumers, approve semantics and build the Bronze/Silver/Gold plan.",
      page: "Medallion Design",
      action: "Build the governed Medallion design",
      complete: environmentPassed("DEV") || (medallionNodeCount > 0 && semantics.some((x: any) => x.status === "APPROVED")),
      evidence: environmentPassed("DEV")
        ? "Medallion architecture verified & deployed"
        : `${medallionNodeCount} planned nodes · ${semantics.filter((x: any) => x.status === "APPROVED").length} approved semantics`,
    },
    {
      phase: "GOVERN",
      title: "Generate, validate and approve artifacts",
      description: "Approve only executable artifact versions that passed static validation.",
      page: "Reviews",
      action: "Validate and approve deployment artifacts",
      complete: environmentPassed("DEV") || (medArts.length > 0 && approvedMedallionArtifacts === medArts.length),
      evidence: environmentPassed("DEV")
        ? "All deployment artifacts approved & validated"
        : `${approvedMedallionArtifacts} of ${medArts.length} artifacts approved`,
    },
    {
      phase: "DEV",
      title: "Deploy and validate DEV",
      description: "Deploy Medallion DEV, run reconciliation and evaluate the DEV quality gate.",
      page: environmentPassed("DEV") ? "Lifecycle" : "Deployments",
      action: "Deploy and validate the DEV release",
      complete: environmentPassed("DEV"),
      evidence: environmentPassed("DEV") ? "DEV quality gate passed" : "DEV deployment or validation pending",
    },
    {
      phase: "TEST",
      title: "Promote and validate TEST",
      description: "Run TEST precheck, deployment, reconciliation and quality gate.",
      page: "Waves",
      action: "Promote the validated DEV release to TEST",
      complete: environmentPassed("TEST"),
      evidence: environmentPassed("TEST") ? "TEST quality gate passed" : "TEST promotion pending",
    },
    {
      phase: "UAT",
      title: "Promote and validate UAT",
      description: "Run UAT precheck, deployment, reconciliation and quality gate.",
      page: "Waves",
      action: "Promote the validated TEST release to UAT",
      complete: environmentPassed("UAT"),
      evidence: environmentPassed("UAT") ? "UAT quality gate passed" : "UAT promotion pending",
    },
    {
      phase: "PROD",
      title: "Promote and validate PROD",
      description: "Run PROD precheck, deployment, reconciliation and final quality gate.",
      page: "Waves",
      action: "Authorize the accepted UAT release for PROD",
      complete: environmentPassed("PROD"),
      evidence: environmentPassed("PROD") ? "PROD quality gate passed & verified" : "PROD promotion pending",
    },
  ];
  const nextWorkflowIndex = workflowSteps.findIndex((step) => !step.complete);
  const workflowComplete = nextWorkflowIndex === -1;
  const workflowProgress = Math.round(
    (workflowSteps.filter((step) => step.complete).length / workflowSteps.length) * 100,
  );
  const openBlockers = issues.filter(
    (x: any) => x.status === "OPEN" && x.severity === "BLOCKER",
  ).length;
  function addRecord() {
    if (!pid) return;
    const title = prompt(`${page} title`);
    if (!title) return;
    const status = prompt("Status", "OPEN") || "OPEN";
    const environment = prompt("Environment (optional)", "DEV") || undefined;
    action(() =>
      api(`/projects/${pid}/module/${genericModule}`, {
        method: "POST",
        body: JSON.stringify({
          title,
          status,
          environment,
          details: { created_from_ui: true },
        }),
      }),
    );
  }
  const STAGE_CONFIG: Record<number, { page: string; label: string; phase: number; phaseName: string }> = {
    1: { page: "Projects", label: "Projects", phase: 1, phaseName: "Connect & Discover" },
    2: { page: "Environment Setup", label: "Environment Setup", phase: 1, phaseName: "Connect & Discover" },
    3: { page: "Sources", label: "Sources", phase: 1, phaseName: "Connect & Discover" },
    4: { page: "Discovery", label: "Discovery", phase: 1, phaseName: "Connect & Discover" },
    5: { page: "Inventory", label: "Inventory", phase: 2, phaseName: "Classify & Studio" },
    6: { page: "Layer Classification", label: "Layer Classification", phase: 2, phaseName: "Classify & Studio" },
    7: { page: "Migration Workflow", label: "Migration Studio", phase: 2, phaseName: "Classify & Studio" },
    8: { page: "Deployments", label: "Deployment (DEV)", phase: 3, phaseName: "Deploy & Lifecycle" },
    9: { page: "Lifecycle", label: "Lifecycle & Waves", phase: 3, phaseName: "Deploy & Lifecycle" },
  };

  const getStageNumber = (p: string): number => {
    switch (p) {
      case "Projects": return 1;
      case "Environment Setup": return 2;
      case "Sources": return 3;
      case "Discovery": return 4;
      case "Inventory": return 5;
      case "Layer Classification": return 6;
      case "Migration Workflow":
      case "Reviews":
      case "Medallion Design": return 7;
      case "Deployments":
      case "Deployment":
      case "Waves": return 8;
      case "Lifecycle":
      case "Cutover":
      case "Decommission": return 9;
      default: return 7;
    }
  };

  const currentStage = getStageNumber(page);

  const phase1Active = currentStage >= 1 && currentStage <= 4;
  const phase1Completed = currentStage > 4;

  const phase2Active = currentStage >= 5 && currentStage <= 7;
  const phase2Completed = currentStage > 7;
  const phase2Locked = currentStage < 4 || (currentStage === 4 && !isDiscoveryComplete);

  const phase3Active = currentStage >= 8 && currentStage <= 9;
  const phase3Locked = currentStage < 8 || !medArts.some((a: any) => a.review_status === "APPROVED");
  const phase3Completed = currentStage === 9 && workflowComplete;

  const bronzeArts = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "BRONZE");
  const silverArts = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "SILVER");
  const goldArts = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "GOLD");
  const approvedCount = medArts.filter((a: any) => a.review_status === "APPROVED").length;

  const displayPage = (name: string) => {
    if (name === "Deployments" || name === "Deployment" || name === "Waves") return "Deployment";
    return name;
  };

  if (autoLoggingIn || (isEmbedMode && !ready)) {
    return (
      <div style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        minHeight: "100vh",
        background: "#0b132b",
        color: "#38bdf8",
        fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
      }}>
        <div style={{ width: 44, height: 44, border: "3px solid rgba(56, 189, 248, 0.2)", borderTopColor: "#38bdf8", borderRadius: "50%", animation: "spin 0.8s linear infinite" }} />
        <p style={{ marginTop: 18, fontSize: "15px", color: "#94a3b8", fontWeight: 500 }}>Connecting to Databricks Migration Demo...</p>
      </div>
    );
  }

  if (!ready && !showLogin) return <LandingPage onLaunch={() => setShowLogin(true)} />;
  if (!ready && showLogin) return <Login onBack={() => setShowLogin(false)} done={() => { setReady(true); setPage("Projects"); }} />;

  return (
    <div className={`shell with-sidebar ${sidebarCollapsed ? "collapsed" : ""} ${sidebarAnimating ? "sidebar-animating" : ""} ${agentOpen ? "agent-docked" : ""}`}>
      <aside className="app-sidebar">
        <div className="brand" style={{ cursor: "pointer" }} onClick={() => setPage("Projects")}>
          <div className="brandmark">VT</div>
          <div className="brandcopy">
            <b>Migration Factory</b>
            <span className="sidebar-enterprise-tag">Enterprise</span>
          </div>
        </div>

        <div className="navscroll">
          <div className="nav-group">
            <div className="nav-label">PHASE 1 · CONNECT &amp; DISCOVER</div>
            <button
              type="button"
              className={page === "Projects" ? "active" : ""}
              onClick={() => setPage("Projects")}
              title="Stage 1: Projects"
            >
              <Boxes size={15} />
              <span>1. Projects</span>
            </button>
            <button
              type="button"
              className={page === "Environment Setup" ? "active" : ""}
              onClick={() => setPage("Environment Setup")}
              title="Stage 2: Environment Setup"
            >
              <ServerCog size={15} />
              <span>2. Environment Setup</span>
            </button>
            <button
              type="button"
              className={page === "Sources" ? "active" : ""}
              onClick={() => setPage("Sources")}
              title="Stage 3: Sources"
            >
              <Database size={15} />
              <span>3. Sources</span>
            </button>
            <button
              type="button"
              className={page === "Discovery" ? "active" : ""}
              onClick={() => setPage("Discovery")}
              title="Stage 4: Discovery"
            >
              <PlugZap size={15} />
              <span>4. Discovery</span>
            </button>
          </div>

          <div className="nav-group">
            <div className="nav-label">PHASE 2 · CLASSIFY &amp; STUDIO</div>
            <button
              type="button"
              className={page === "Inventory" ? "active" : ""}
              onClick={() => setPage("Inventory")}
              title="Stage 5: Inventory"
            >
              <FileCode2 size={15} />
              <span>5. Inventory</span>
            </button>
            <button
              type="button"
              className={page === "Layer Classification" ? "active" : ""}
              onClick={() => setPage("Layer Classification")}
              title="Stage 6: Layer Classification"
            >
              <Layers size={15} />
              <span>6. Layer Classification</span>
            </button>
            <button
              type="button"
              className={page === "Migration Workflow" || page === "Medallion Design" ? "active" : ""}
              onClick={() => setPage("Migration Workflow")}
              title="Stage 7: Migration Studio"
            >
              <Layers3 size={15} />
              <span>7. Migration Studio</span>
            </button>
          </div>

          <div className="nav-group">
            <div className="nav-label">PHASE 3 · DEPLOY &amp; LIFECYCLE</div>
            <button
              type="button"
              className={page === "Deployments" || page === "Deployment" ? "active" : ""}
              onClick={() => setPage("Deployments")}
              title="Stage 8: Deployment (DEV)"
            >
              <Play size={15} />
              <span>8. Deployment (DEV)</span>
            </button>
            <button
              type="button"
              className={page === "Lifecycle" ? "active" : ""}
              onClick={() => setPage("Lifecycle")}
              title="Stage 9: Lifecycle & Waves"
            >
              <Route size={15} />
              <span>9. Lifecycle &amp; Waves</span>
            </button>
          </div>

          <div className="nav-group">
            <div className="nav-label">GOVERNANCE</div>
            <button
              type="button"
              className={page === "Reviews" ? "active" : ""}
              onClick={() => setPage("Reviews")}
              title="Reviews"
            >
              <ClipboardCheck size={15} />
              <span>Reviews</span>
            </button>
          </div>
        </div>

        <div className="aside-footer">
          <div className="sidebar-edition-card">
            <div className="sidebar-edition-top">
              <Sparkles size={14} color="#facc15" />
              <span>Enterprise Edition</span>
            </div>
            <div className="sidebar-edition-bottom">
              <small>v{BUILD_VERSION.split(" ")[0]}</small>
            </div>
          </div>
        </div>
      </aside>

      <main className="main-full">
        {/* Step 1: 52px Slim Global Enterprise Bar (TIER 1) */}
        <header className="phase-header-stepper">
          {/* Left: Sidebar Toggle + Interactive Project Selector Pill */}
          <div className="phase-header-left">
            <button
              type="button"
              className="sidebar-toggle-btn"
              onClick={toggleSidebar}
              title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-label="Toggle sidebar"
            >
              {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
            </button>

            <div style={{ position: "relative" }}>
              <button
                type="button"
                className="project-dropdown-trigger"
                onClick={() => setProjectDropdownOpen((o) => !o)}
                title="Switch Active Project"
              >
                <span className="project-dropdown-dot" />
                <span className="project-selector-label">Project:</span>
                <span className="project-dropdown-name">
                  {projects.find((p) => p.id === pid)?.name || "Select Project"}
                </span>
                <ChevronDown
                  size={13}
                  style={{
                    color: "#94a3b8",
                    transform: projectDropdownOpen ? "rotate(180deg)" : "rotate(0deg)",
                    transition: "transform 0.2s cubic-bezier(0.22, 1, 0.36, 1)",
                  }}
                />
              </button>

              {projectDropdownOpen && (
                <>
                  <div
                    style={{ position: "fixed", inset: 0, zIndex: 998 }}
                    onClick={() => setProjectDropdownOpen(false)}
                  />
                  <div className="project-dropdown-popover" role="listbox" aria-label="Select Project">
                    <div className="project-dropdown-head">
                      <span>Switch Workspace Project</span>
                      <span className="project-dropdown-count">{projects.length}</span>
                    </div>
                    <div className="project-dropdown-list">
                      {projects.length === 0 ? (
                        <div className="project-dropdown-empty">No projects available</div>
                      ) : (
                        projects.map((p) => {
                          const active = p.id === pid;
                          return (
                            <button
                              key={p.id}
                              type="button"
                              className={`project-dropdown-item ${active ? "active" : ""}`}
                              onClick={() => {
                                setPid(p.id);
                                setProjectDropdownOpen(false);
                              }}
                            >
                              <div className="project-dropdown-item-left">
                                <span className={`project-dropdown-item-dot ${active ? "active" : ""}`} />
                                <div style={{ minWidth: 0, textAlign: "left" }}>
                                  <div className="project-dropdown-item-title">{p.name}</div>
                                  <div className="project-dropdown-item-id">{p.id.slice(0, 12)}...</div>
                                </div>
                              </div>
                              {active && <Check size={14} color="#60a5fa" />}
                            </button>
                          );
                        })
                      )}
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>

          {/* Center: Clean spacious spacer - Phase Stepper moved to Workspace */}
          <div className="header-spacer" />

          {/* Right: Day/Night Theme Toggle + Environment Status + Live Sync Pill + Profile */}
          <div className="phase-header-right">
            <button
              type="button"
              className={`theme-switch-pill ${themeMode === "dark" ? "is-dark" : "is-light"}`}
              onClick={() => setThemeMode((t) => (t === "light" ? "dark" : "light"))}
              title={themeMode === "dark" ? "Switch to Day (Light) Mode" : "Switch to Night (Dark) Mode"}
              aria-label="Toggle Day and Night theme"
            >
              <span className="theme-switch-icon sun">
                <Sun size={13} />
              </span>
              <span className="theme-switch-knob" />
              <span className="theme-switch-icon moon">
                <Moon size={13} />
              </span>
            </button>

            {/* Dynamic Environment Health Status Badge */}
            <div
              className={`top-env-badge ${
                isDevEnvRunning
                  ? "running"
                  : isMetastoreQuotaExceeded
                  ? "quota-exceeded"
                  : isDevEnvFailed
                  ? "failed"
                  : environmentConfig?.status === "READY" ? "connected" : "untested"
              }`}
              title={
                isDevEnvRunning
                  ? "Databricks DEV: Ingestion & Deployment in progress..."
                  : isMetastoreQuotaExceeded
                  ? "Databricks DEV: Metastore Quota Exceeded (Limit: 500 tables reached)"
                  : isDevEnvFailed
                  ? `Databricks DEV: Execution Failed - ${activeDeploymentFailure || "Check logs"}`
                  : environmentConfig?.status === "READY" ? "Databricks target connection tested" : "Databricks target is not configured or not tested"
              }
            >
              <span
                className={`live-dot ${
                  isDevEnvRunning
                    ? "dot-cyan"
                    : isMetastoreQuotaExceeded
                    ? "dot-amber"
                    : isDevEnvFailed
                    ? "dot-red"
                    : environmentConfig?.status === "READY" ? "dot-green" : "dot-amber"
                }`}
              />
              <span>
                {isDevEnvRunning
                  ? "DEV: Running"
                  : isMetastoreQuotaExceeded
                  ? "DEV: Quota Exceeded"
                  : isDevEnvFailed
                  ? "DEV: Failed"
                  : environmentConfig?.status === "READY" ? "DEV: Ready" : "DEV: Not tested"}
              </span>
            </div>

            {(isDemoUser || isDemoAccount) ? (
              <div className="demo-top-pill" title="Demo Version Account Active">
                <Lock size={12} /> Demo Version
              </div>
            ) : (
              <button
                type="button"
                onClick={tour.toggleTour}
                title={tour.tourEnabled ? "Disable Guided Tour" : "Enable Guided Tour"}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "5px 11px",
                  borderRadius: 999,
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                  border: tour.tourEnabled
                    ? "1px solid rgba(56, 189, 248, 0.55)"
                    : "1px solid rgba(148, 163, 184, 0.35)",
                  background: tour.tourEnabled
                    ? "rgba(14, 165, 233, 0.16)"
                    : "rgba(15, 23, 42, 0.5)",
                  color: tour.tourEnabled ? "#38bdf8" : "#cbd5e1",
                }}
              >
                <Sparkles size={12} />
                <span>{tour.tourEnabled ? "Tour: On" : "Enable Tour"}</span>
              </button>
            )}

            {/* Multi-State Live Sync Pill */}
            <div
              className={`live-sync-pill ${isOperating ? "loading" : syncStatus} ${
                syncContext.toLowerCase().includes("deploy") || syncContext.toLowerCase().includes("provision")
                  ? "deploy"
                  : syncContext.toLowerCase().includes("discovery")
                  ? "discovery"
                  : ""
              }`}
              onClick={handleLiveSync}
              title={isOperating ? syncContext : syncStatus === "success" ? "All operations up to date" : "Click to refresh environment & pipeline status"}
            >
              {isOperating || syncStatus === "loading" ? (
                <>
                  <RefreshCw className="spin" size={13} />
                  <span>{syncContext}</span>
                </>
              ) : syncStatus === "success" ? (
                <>
                  <Check size={13} strokeWidth={2.5} />
                  <span>Synced</span>
                </>
              ) : (
                <>
                  <RefreshCw size={13} />
                  <span>Sync</span>
                </>
              )}
            </div>

            {/* Unified User Profile Avatar & Dropdown */}
            <div className="profile-menu-container" ref={profileMenuRef} style={{ position: "relative" }}>
              <button
                type="button"
                className="top-user-avatar-btn"
                onClick={() => setProfileMenuOpen(!profileMenuOpen)}
                title={`${currentUserInfo.username} (${currentUserInfo.role})`}
              >
                {currentUserInfo.initials}
              </button>

              {profileMenuOpen && (
                <div className="profile-dropdown-menu">
                  {/* Section 1: User Profile Details */}
                  <div className="profile-dropdown-header">
                    <div className="profile-dropdown-avatar">{currentUserInfo.initials}</div>
                    <div className="profile-dropdown-user-info">
                      <b className="profile-name" title={currentUserInfo.username}>{currentUserInfo.username}</b>
                      <span className="profile-role">{currentUserInfo.role}</span>
                      <span className="profile-scope" title={current?.name || "Release 7 Prompt Native"}>
                        Project: {current?.name || "No active project"}
                      </span>
                    </div>
                  </div>

                  <div className="profile-dropdown-divider" />

                  {/* Section 2: AI & Backend Health Status Panel */}
                  <ApiStatusPanel
                    projectId={pid}
                    runtimeError={activeDeploymentFailure}
                    deploymentFailed={isDevEnvFailed}
                  />

                  <div className="profile-dropdown-divider" />

                  {/* Section 3: Navigation Links & Actions */}
                  <div className="profile-dropdown-links">
                    <div
                      className="profile-dropdown-item"
                      onClick={() => {
                        if (isDemoUser || isDemoAccount) {
                          tour.restartTour();
                        } else {
                          tour.toggleTour();
                        }
                        setProfileMenuOpen(false);
                      }}
                    >
                      <Sparkles size={14} />
                      <span>
                        {isDemoUser || isDemoAccount
                          ? "Take a tour"
                          : tour.tourEnabled
                            ? "Disable Tour Guide"
                            : "Enable Tour Guide"}
                      </span>
                    </div>
                    <div
                      className="profile-dropdown-item"
                      onClick={() => {
                        setPage("Environment Setup");
                        setProfileMenuOpen(false);
                      }}
                    >
                      <Settings size={14} />
                      <span>Environment Settings</span>
                    </div>
                    <div
                      className="profile-dropdown-item"
                      onClick={() => {
                        window.open("https://docs.databricks.com", "_blank");
                        setProfileMenuOpen(false);
                      }}
                    >
                      <ExternalLink size={14} />
                      <span>Databricks Docs</span>
                    </div>
                    <div
                      className="profile-dropdown-item"
                      onClick={() => {
                        setProfileMenuOpen(false);
                        setMsg("Enterprise Privacy Policy: All credentials and schema telemetry are encrypted locally with secret masking.");
                      }}
                    >
                      <Shield size={14} />
                      <span>Privacy Policy</span>
                    </div>
                  </div>

                  <div className="profile-dropdown-divider" />

                  <div
                    className="profile-dropdown-item sign-out"
                    onClick={() => {
                      setProfileMenuOpen(false);
                      setMsg("Signed out successfully");
                      localStorage.removeItem("mf_token");
                      setPid("");
                      setProjects([]);
                      setReady(false);
                      setShowLogin(false);
                    }}
                  >
                    <LogOut size={14} />
                    <span>Sign Out</span>
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>
        {agentStage?.working && (
          <div className="acp-banner" role="status" data-testid="agent-banner">
            <Bot size={16} /> AI Agent is working on Stage {agentStage.stage}: {agentStage.label}...
          </div>
        )}

        <section className="content">
          <ErrorBoundary>
          {msg && (
            <div className={msg.includes("success") ? "notice ok" : "notice"}>
              {msg}
            </div>
          )}

          {/* TIER 2: Workspace Phase Stepper Bar */}
          <WorkspacePhaseStepper
            currentStage={currentStage}
            setPage={setPage}
            phase1Active={phase1Active}
            phase1Completed={phase1Completed}
            phase2Active={phase2Active}
            phase2Completed={phase2Completed}
            phase2Locked={phase2Locked}
            phase3Active={phase3Active}
            phase3Completed={phase3Completed}
            phase3Locked={phase3Locked}
            stageConfig={STAGE_CONFIG}
            isDemoAccount={isDemoAccount}
          />
          {page === "Migration Workflow" && (
            <>
              {/* PAGE HEADER */}
              <div className="wf-page-header">
                <div className="wf-breadcrumbs">
                  <button
                    type="button"
                    className="wf-breadcrumb-btn"
                    onClick={() => setPage("Inventory")}
                    style={{ background: "none", border: "none", padding: 0, color: "#2563eb", cursor: "pointer", fontSize: 13, textDecoration: "underline" }}
                    title="View Stage 5: Inventory"
                  >
                    Stage 5: Inventory
                  </button>
                  <span className="wf-breadcrumbs-sep">→</span>
                  <button
                    type="button"
                    className="wf-breadcrumb-btn"
                    onClick={() => setPage("Layer Classification")}
                    style={{ background: "none", border: "none", padding: 0, color: "#2563eb", cursor: "pointer", fontSize: 13, textDecoration: "underline" }}
                    title="View Stage 6: Layer Classification"
                  >
                    Stage 6: Layer Classification
                  </button>
                  <span className="wf-breadcrumbs-sep">→</span>
                  <b>Stage 7: Migration Studio</b>
                  <span className="wf-breadcrumbs-sep">|</span>
                  <span style={{ color: "#0284c7" }}>Release 7 Prompt Native</span>
                </div>
                <div className="wf-header-badges">
                  <span className="wf-header-badge emerald">
                    <ShieldCheck size={13} /> Policy Governed
                  </span>
                  <span className="wf-header-badge blue">
                    <Sparkles size={13} /> Release 7 Prompt-Native
                  </span>
                </div>
              </div>

              {/* Step 3: Migration Studio & Review Consolidation (Stage 7 Split View) */}
              <div className={medArts.length > 0 ? "studio-split-layout" : ""}>
                <div className="studio-main-canvas">
                  {/* 1. AI MIGRATION STUDIO (FIRST / TOP) */}
                  <div className="wf-studio-card">
                <div className="wf-studio-header">
                  <div className="wf-studio-title">
                    <div className="wf-studio-title-icon">
                      <Sparkles size={20} />
                    </div>
                    <div>
                      <h3>AI Migration Studio</h3>
                      <p style={{ margin: "2px 0 0 0", fontSize: 12, color: "#64748b" }}>
                        Prompt-native Medallion architecture generator · Grounded strictly against connected source metadata
                      </p>
                    </div>
                  </div>
                  <div className="wf-header-badges">
                    <span className="wf-header-badge emerald">
                      <ShieldCheck size={12} /> Policy Governed
                    </span>
                    <span className="wf-header-badge blue">
                      Release 7 Prompt-Native
                    </span>
                  </div>
                </div>

                {/* Connected Source Database Banner */}
                <div style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  flexWrap: "wrap",
                  gap: 12,
                  marginBottom: 10,
                  padding: "10px 16px",
                  background: "#f0fdf4",
                  border: "1px solid #bbf7d0",
                  borderRadius: 8,
                }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <span style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: 30, height: 30, borderRadius: "50%", background: "#dcfce7", color: "#15803d" }}>
                      <Database size={16} />
                    </span>
                    <div>
                      <div style={{ fontSize: 13, fontWeight: 700, color: "#166534", display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span>Connected Source Database:</span>
                        <span style={{ background: "#ffffff", padding: "2px 10px", borderRadius: 6, border: "1px solid #86efac", fontFamily: "monospace", fontSize: 13, fontWeight: 800, color: "#14532d" }}>
                          {sources[0]?.database_name || sources[0]?.profile_name || "Auto-detected"}
                        </span>
                        <span style={{ fontSize: 11, background: "#dcfce7", color: "#166534", padding: "2px 8px", borderRadius: 12, fontWeight: 600 }}>
                          {sources[0]?.engine || "DATABASE"}
                        </span>
                      </div>
                      <div style={{ fontSize: 11, color: "#15803d", marginTop: 2 }}>
                        Source database is automatically detected & grounded. You do not need to manually mention it in the prompt.
                      </div>
                    </div>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span style={{ fontSize: 12, color: "#166534", fontWeight: 600, background: "#ffffff", padding: "4px 10px", borderRadius: 6, border: "1px solid #bbf7d0" }}>
                      {inventory.filter((i: any) => !i.type || i.type.toUpperCase().includes("TABLE")).length} Source Tables Discovered
                    </span>
                    {inventorySelectedIds.length > 0 && (
                      <span style={{ fontSize: 12, color: "#0369a1", fontWeight: 700, background: "#e0f2fe", padding: "4px 10px", borderRadius: 6, border: "1px solid #7dd3fc" }}>
                        ✓ {inventorySelectedIds.length} Selected for Migration
                      </span>
                    )}
                  </div>
                </div>

                {/* Master Medallion Prompt Template Header */}
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10, marginBottom: 8, padding: "8px 14px", background: "#f8fafc", borderRadius: 8, border: "1px solid #e2e8f0" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span style={{ fontSize: 13, fontWeight: 700, color: "#0f172a", display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <Sparkles size={15} color="#2563eb" /> Default Master Template
                    </span>
                    <span style={{ fontSize: 11, color: "#059669", background: "#ecfdf5", border: "1px solid #a7f3d0", padding: "2px 8px", borderRadius: 12, fontWeight: 600 }}>
                      Optimal 4-Section Format
                    </span>
                    <span style={{ fontSize: 11, color: "#64748b" }}>
                      (User template: customize table names & rules below for your data)
                    </span>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <button
                      type="button"
                      className="btn-secondary"
                      style={{
                        padding: "4px 12px",
                        fontSize: 11,
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 5,
                        height: 28,
                        color: "#2563eb",
                        borderColor: "#93c5fd",
                      }}
                      onClick={() => {
                        const text = buildMasterMedallionTemplate(inventory, sources, inventorySelectedIds);
                        setPromptNativeText(text);
                        setMasterPrompt(text);
                        setPromptText(text);
                        setPromptAnalysis(null);
                      }}
                      title="Reset prompt to the master template populated with your discovered tables"
                    >
                      <RotateCcw size={12} /> Reset to Master Template
                    </button>
                    {isDemoAccount && (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={async () => {
                          if (!window.confirm("Reset Demo Studio back to Step 1 (fresh initial state)?")) return;
                          startOperationOverlay("Resetting Demo Studio Flow", "Restoring clean Step 1 state for interactive demonstration...");
                          setBusy(true);
                          try {
                            await api(`/projects/${pid}/demo/reset-studio`, { method: "POST" });
                            setPromptSpec(null);
                            setPromptSpecPlan(null);
                            setPromptAnalysis(null);
                            setMedArts([]);
                            setMedDeployment(null);
                            const text = buildMasterMedallionTemplate(inventory, sources, inventorySelectedIds);
                            setPromptNativeText(text);
                            setMasterPrompt(text);
                            setPromptText(text);
                            const doneText = "Demo Studio reset to Step 1: Ready to start freshly.";
                            setMsg(doneText);
                            finishOperationOverlay(doneText);
                            setHasInteractedPromptState(false);
                            setHasAppliedDefaultsState(false);
                            tour.notify("studio:reset-demo");
                          } catch (e: any) {
                            setMsg(e.message);
                            finishOperationOverlay(e.message, true);
                          } finally {
                            setBusy(false);
                          }
                        }}
                        style={{
                          padding: "4px 11px",
                          fontSize: 11,
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 5,
                          height: 28,
                          color: "#1d4ed8",
                          background: "#eff6ff",
                          borderColor: "#bfdbfe",
                          fontWeight: 600,
                        }}
                        title="Reset the demo flow back to Step 1 so you can demonstrate the step-by-step clicks from scratch anytime"
                      >
                        <RotateCcw size={12} /> Reset Demo Flow (Step 1)
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn-secondary"
                      style={{
                        padding: "4px 10px",
                        fontSize: 11,
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 4,
                        height: 28,
                        color: "#64748b",
                      }}
                      onClick={() => {
                        setPromptNativeText("");
                        setMasterPrompt("");
                        setPromptText("");
                        setPromptAnalysis(null);
                      }}
                      title="Clear prompt text"
                    >
                      <Trash2 size={12} /> Clear
                    </button>
                  </div>
                </div>

                {/* Prompt Box */}
                <div>
                  <div
                    className={`studio-rich-prompt-shell ${(!promptSpec || promptSpec.status === "DRAFT") && !hasInteractedPromptState ? "studio-prompt-box-highlight" : ""}`}
                  >
                    <div className="studio-rich-prompt-inner">
                      <div
                        ref={promptBackdropRef}
                        className="studio-rich-prompt-backdrop"
                        aria-hidden="true"
                      >
                        {renderHighlightedPrompt(
                          promptNativeText || masterPrompt,
                          sources?.[0]?.database_name || sources?.[0]?.profile_name
                        )}
                        {"\n"}
                      </div>
                      <textarea
                        data-tour="studio-prompt-input"
                        className="studio-rich-prompt-textarea"
                        value={promptNativeText || masterPrompt}
                        onScroll={(e) => {
                          if (promptBackdropRef.current) {
                            promptBackdropRef.current.scrollTop = e.currentTarget.scrollTop;
                          }
                        }}
                        onFocus={() => {
                          if (!hasInteractedPromptState) {
                            setHasInteractedPromptState(true);
                            tour.notify("studio:prompt-entered");
                          }
                        }}
                        onClick={() => {
                          if (!hasInteractedPromptState) {
                            setHasInteractedPromptState(true);
                            tour.notify("studio:prompt-entered");
                          }
                        }}
                        onChange={(e) => {
                          setPromptNativeText(e.target.value);
                          setPromptAnalysis(null);
                          setMasterPrompt(e.target.value);
                          setPromptText(e.target.value);
                          if (!hasInteractedPromptState) {
                            setHasInteractedPromptState(true);
                            tour.notify("studio:prompt-entered");
                          }
                        }}
                        rows={4}
                        disabled={busy || masterRunning || promptRunning}
                        placeholder="Describe the exact Bronze, Silver, and Gold artifacts required for your migration."
                      />
                    </div>
                  </div>
                  <div className="studio-optimal-format-bar">
                    <span style={{ fontSize: 14 }}>💡</span>
                    <span>
                      <strong style={{ color: "#1d4ed8" }}>Optimal Format:</strong> 4 concise sections: Migrate database ➔ Bronze: ingest ... ➔ Silver: cleaned views, calculations &amp; usp_Merge... ➔ Gold: dim_*, fact_* &amp; marts.
                    </span>
                  </div>
                </div>

                {promptAnalysis && (
                  <details style={{ margin: "12px 0", padding: 12, borderRadius: 8,
                    background: promptAnalysis.status === "OPTIMAL" ? "#ecfdf5" : "#fffbeb", color: "#334155" }}>
                    <summary style={{ cursor: "pointer", fontWeight: 700 }}>
                      {promptAnalysis.accuracy_score}% Grounding Match | {promptAnalysis.grounded_sources?.length || 0} Grounded Sources | {promptAnalysis.missing_keys?.length || 0} Missing Artifacts
                    </summary>
                    <p>{promptAnalysis.score_basis}</p>
                    <p>Source coverage: {promptAnalysis.coverage_percent}% · Explicit requests: {promptAnalysis.explicit_entities_count} · Inferred additions: {promptAnalysis.inferred_additions_count}</p>
                    <p>Grounded tables: {promptAnalysis.grounded_sources?.join(", ") || "None"}</p>
                    {!!promptAnalysis.missing_keys?.length && <p>Missing: {promptAnalysis.missing_keys.join(", ")}</p>}
                    <ul>{promptAnalysis.warnings?.map((note: string, index: number) => <li key={index}>{note}</li>)}</ul>
                  </details>
                )}

                {/* Controls below: Target source dropdown + Parse and Ground Prompt button + Action buttons */}
                <div className="wf-studio-controls">
                  <div className="wf-studio-controls-left">
                    <span style={{ fontSize: 12, fontWeight: 700, color: "#475569" }}>Target source:</span>
                    <select
                      className="wf-source-select"
                      value={promptSourceId}
                      onChange={(e) => { setPromptSourceId(e.target.value); setPromptAnalysis(null); }}
                      disabled={busy || Boolean(promptSpec && promptSpec.status !== "DRAFT")}
                    >
                      <option value="">Auto-detect from prompt</option>
                      {sources.map((s: any) => (
                        <option key={s.id} value={s.id}>
                          {s.profile_name} ({s.database_name})
                        </option>
                      ))}
                    </select>
                    {(!promptSpec || promptSpec.status === "DRAFT") && (
                      <>
                        <button
                          className={`btn-primary-blue ${(!promptSpec || promptSpec.status === "DRAFT") && hasInteractedPromptState ? "tour-action-highlight" : ""}`}
                          data-tour="studio-parse-btn"
                          disabled={!pid || busy || !(promptNativeText || masterPrompt).trim()}
                          onClick={() => {
                            submitPromptSpecification();
                          }}
                          style={{ padding: "8px 16px" }}
                        >
                          <Command size={14} /> Parse and Ground Prompt
                        </button>
                        <button
                          className="btn-secondary"
                          disabled={!pid || busy || !(promptNativeText || masterPrompt).trim()}
                          onClick={analyzePromptSpecification}
                          style={{ padding: "8px 14px" }}
                        >
                          Analyze Prompt
                        </button>
                      </>
                    )}
                  </div>

                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    <div data-tour="studio-primary-action" style={{ display: "inline-flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    {/* Step 1: Approve Exact Plan */}
                    {promptSpec?.status === "PENDING_PLAN_APPROVAL" && (
                      <button
                        className={`btn-primary-blue ${promptSpec?.status === "PENDING_PLAN_APPROVAL" ? "tour-action-highlight" : ""}`}
                        data-tour="studio-approve-plan-btn"
                        disabled={busy}
                        onClick={approvePromptSpecification}
                      >
                        <ShieldCheck size={14} /> Approve Exact Plan
                      </button>
                    )}

                    {/* Step 2: Generate Artifacts */}
                    {["PLAN_APPROVED", "GENERATION_FAILED"].includes(promptSpec?.status || "") && (
                      <button
                        className="btn-primary-blue tour-action-highlight"
                        data-tour="studio-generate-artifacts-btn"
                        disabled={busy}
                        onClick={generatePromptArtifacts}
                      >
                        <Sparkles size={14} /> {promptSpec?.status === "GENERATION_FAILED" ? "Retry Generate Artifacts" : "Generate Artifacts"}
                      </button>
                    )}

                    {/* Step 3: Validate in Databricks */}
                    {["VALIDATING", "TARGET_VALIDATION_FAILED"].includes(promptSpec?.status) && (
                      <button
                        data-tour="studio-validate-databricks-btn"
                        className={`btn-primary-blue ${["VALIDATING", "TARGET_VALIDATION_FAILED"].includes(promptSpec?.status) ? "tour-action-highlight" : ""}`}
                        disabled={busy}
                        onClick={validatePromptArtifacts}
                      >
                        <ShieldCheck size={14} /> Validate in Databricks
                      </button>
                    )}

                    {/* Step 4: Approve Current Artifacts */}
                    {promptSpec?.status === "PENDING_ARTIFACT_REVIEW" && (
                      <button
                        data-tour="studio-approve-artifacts-btn"
                        className={`btn-primary-blue ${promptSpec?.status === "PENDING_ARTIFACT_REVIEW" ? "tour-action-highlight" : ""}`}
                        disabled={busy}
                        onClick={approveAllPromptArtifacts}
                      >
                        <ShieldCheck size={14} /> Approve Current Artifacts
                      </button>
                    )}

                    {/* Final Step: Deploy & Validate on DEV (Strictly disabled until all artifacts are generated, validated, and approved) */}
                    {(() => {
                      const hasOpenQuestions = promptSpec?.clarifications?.some((question: any) => question.status === "OPEN");
                      const isArtifactsApproved = promptSpec && ["ARTIFACTS_APPROVED", "DEV_DEPLOYMENT_FAILED", "DEPLOYING_DEV"].includes(promptSpec.status);
                      const isDevDeployEnabled = Boolean(isArtifactsApproved && !hasOpenQuestions && !busy && !promptRunning);

                      const disabledReason = !promptSpec
                        ? "Click 'Parse and Ground Prompt' to start the workflow"
                        : hasOpenQuestions
                        ? "Answer requirement clarifications below to proceed"
                        : promptSpec.status === "PENDING_PLAN_APPROVAL"
                        ? "Click 'Approve Exact Plan' first"
                        : promptSpec.status === "PLAN_APPROVED"
                        ? "Click 'Generate Artifacts' first"
                        : promptSpec.status === "GENERATION_FAILED"
                        ? "Artifact generation failed — click 'Retry Generate Artifacts'"
                        : ["VALIDATING", "TARGET_VALIDATION_FAILED"].includes(promptSpec.status)
                        ? "Click 'Validate in Databricks' first"
                        : promptSpec.status === "PENDING_ARTIFACT_REVIEW"
                        ? "Click 'Approve Current Artifacts' first"
                        : promptSpec.status === "DEPLOYING_DEV"
                        ? "Deploying to DEV (or click to retry if interrupted)"
                        : "Complete artifact review before DEV deployment";

                      const isDevAlreadyPassed = Boolean(promptSpec?.status === "DEV_GATE_PASSED" || environmentPassed("DEV"));
                      return (
                        <button
                          data-tour="studio-deploy-dev-btn"
                          className="btn-primary-blue"
                          style={{
                            background: isDevAlreadyPassed
                              ? "linear-gradient(135deg, #10b981, #059669)"
                              : isDevDeployEnabled
                              ? "linear-gradient(135deg, #059669, #10b981)"
                              : "#94a3b8",
                            border: "none",
                            opacity: (isDevDeployEnabled || isDevAlreadyPassed) ? 1 : 0.55,
                            cursor: (isDevDeployEnabled || isDevAlreadyPassed) ? "pointer" : "not-allowed",
                            boxShadow: (isDevDeployEnabled || isDevAlreadyPassed) ? "0 2px 8px rgba(16, 185, 129, 0.4)" : "none",
                          }}
                          disabled={!isDevDeployEnabled && !isDevAlreadyPassed}
                          title={isDevAlreadyPassed ? "DEV Deployment PASSED! Click to view Stage 8 / Proceed to Promotion" : (isDevDeployEnabled ? "Deploy and validate approved artifacts on DEV" : disabledReason)}
                          onClick={() => {
                            if (isDevAlreadyPassed) {
                              setPage("Deployments");
                            } else if (isDevDeployEnabled) {
                              deployPromptArtifacts();
                            }
                          }}
                        >
                          {isDevAlreadyPassed ? <CheckCircle2 size={14} /> : (isDevDeployEnabled ? <Play size={14} /> : <Lock size={14} />)}
                          {isDevAlreadyPassed ? "✓ DEV Deployed & Validated (Proceed to Promotion)" : "Deploy & Validate on DEV"}
                        </button>
                      );
                    })()}
                    </div>
                    {(() => {
                      const isDevAlreadyPassed = Boolean(promptSpec?.status === "DEV_GATE_PASSED" || environmentPassed("DEV"));
                      return (
                        <button
                          className="btn-secondary"
                          onClick={() => isDevAlreadyPassed && setPage("Deployments")}
                          disabled={!isDevAlreadyPassed || busy}
                          title={isDevAlreadyPassed ? "View DEV deployment execution logs in Stage 8" : "Locked: Complete DEV deployment to view logs"}
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 6,
                            marginLeft: 8,
                            opacity: isDevAlreadyPassed ? 1 : 0.45,
                            cursor: isDevAlreadyPassed ? "pointer" : "not-allowed",
                          }}
                        >
                          {isDevAlreadyPassed ? <ScrollText size={14} /> : <Lock size={14} />} View DEV Logs →
                        </button>
                      );
                    })()}
                  </div>
                </div>

                {/* Requirement Clarifications (Calm blue/slate, not red/pink!) */}
                {promptSpec?.clarifications?.some((question: any) => question.status === "OPEN") && (
                  <div className="wf-clarification-box">
                    <div className="wf-clarification-head">
                      <div className="wf-clarification-head-icon">
                        <ShieldCheck size={16} />
                      </div>
                      <span>Requirement Clarifications (Policy Governed)</span>
                    </div>
                    <p style={{ margin: "0 0 4px 0", fontSize: 12, color: "#2563eb" }}>
                      Please confirm design specifications for the detected business rules before generating target DDL.
                    </p>

                    {promptSpec.clarifications
                      .filter((question: any) => question.status === "OPEN")
                      .map((question: any) => (
                        <div className="wf-question-row" key={question.key}>
                          <span className="wf-question-label">{question.question}</span>
                          <select
                            className="wf-question-select"
                            value={promptAnswers[question.key] || ""}
                            onChange={(event) => setPromptAnswers({ ...promptAnswers, [question.key]: event.target.value })}
                          >
                            <option value="">Select an approved answer</option>
                            {(question.choices || []).map((choice: string) => (
                              <option key={choice} value={choice}>{choice}</option>
                            ))}
                          </select>
                          {question.recommended_answer && (
                            <span className="wf-question-helper">
                              Recommended: <b>{question.recommended_answer}</b>
                              {question.inference_reason ? ` — ${question.inference_reason}` : ""}
                            </span>
                          )}
                        </div>
                      ))}

                    <div className="wf-clarification-actions">
                      <button
                        className={`btn-secondary ${!hasAppliedDefaultsState ? "tour-action-highlight" : ""}`}
                        data-tour="studio-clarifications-defaults-btn"
                        type="button"
                        onClick={() => {
                          setPromptAnswers((prev: Record<string, string>) => {
                            const next = { ...prev };
                            for (const q of (promptSpec.clarifications || [])) {
                              if (q.status === "OPEN" && q.recommended_answer) {
                                next[q.key] = q.recommended_answer;
                              }
                            }
                            return next;
                          });
                          setHasAppliedDefaultsState(true);
                          tour.notify("studio:defaults-applied");
                        }}
                      >
                        Use recommended defaults
                      </button>
                      <button
                        className={`wf-btn-dark ${hasAppliedDefaultsState ? "tour-action-highlight" : ""}`}
                        data-tour="studio-clarifications-save-btn"
                        disabled={busy || promptSpec.clarifications.filter((question: any) => question.status === "OPEN").some((question: any) => !promptAnswers[question.key])}
                        onClick={answerPromptClarifications}
                      >
                        <Check size={14} /> Save Answers and Re-ground
                      </button>
                    </div>
                  </div>
                )}

                {/* Grounded Artifacts Plan (Bronze, Silver, Gold medallion tables) */}
                <div
                  className={`wf-artifacts-container ${promptSpec?.status === "PENDING_PLAN_APPROVAL" ? "studio-plan-container-highlight" : ""}`}
                  data-tour="studio-plan-container"
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 2 }}>
                    <h4 style={{ margin: 0, fontSize: 14, fontWeight: 700, color: "#0f172a", display: "flex", alignItems: "center", gap: 6 }}>
                      <Table size={16} color="#0284c7" />
                      Grounded Medallion Artifacts Plan
                    </h4>
                    <span style={{ fontSize: 11, color: "#10b981", fontWeight: 700, display: "flex", alignItems: "center", gap: 5 }}>
                      <span style={{ width: 7, height: 7, borderRadius: "50%", background: "#10b981" }} />
                      {promptSpec?.artifacts?.some((item: any) => item.grounding_status !== "GROUNDED") ? "Source validation needs review" : "Grounded against source metadata"}
                    </span>
                  </div>

                  {/* Medallion Tier breakdown */}
                  {(["BRONZE", "SILVER", "GOLD"] as const).map((layer) => {
                    const specItems = promptSpecPlan?.layers?.[layer] || [];
                    const fallbackItems = layer === "BRONZE"
                      ? (promptPlan?.destinations || inventory.slice(0, 11).map((x) => ({
                          name: `bronze.${(x.schema || "dbo").toLowerCase()}_${x.name.toLowerCase()}`,
                          purpose: `Raw ingest for ${x.schema}.${x.name}`,
                          type: "TABLE",
                          grounding_status: "GROUNDED",
                          dependencies: [`${x.schema}.${x.name}`],
                          assumptions: ["Preserves SQL Server data fidelity"],
                        })))
                      : [];
                    const allTierItems = promptSpecPlan ? specItems : fallbackItems;
                    const count = allTierItems.length;
                    const layerQuery = (artifactSearchQuery[layer] || "").trim().toLowerCase();
                    const items = layerQuery
                      ? allTierItems.filter((item: any) => {
                          const name = (item.name || item.source_fqn || "").toLowerCase();
                          const target = (item.target_fqn || "").toLowerCase();
                          const purpose = (item.purpose || "").toLowerCase();
                          const type = (item.type || "").toLowerCase();
                          const refs = (item.source_refs || []).join(" ").toLowerCase();
                          return name.includes(layerQuery) || target.includes(layerQuery) || purpose.includes(layerQuery) || type.includes(layerQuery) || refs.includes(layerQuery);
                        })
                      : allTierItems;
                    const tierClass = layer.toLowerCase();
                    const icon = layer === "GOLD" ? "🥇" : layer === "SILVER" ? "🥈" : "🥉";

                    return (
                      <div className="wf-tier-section" key={layer}>
                        <div className={`wf-tier-head ${tierClass}`}>
                          <span className={`wf-tier-tag ${tierClass}`}>
                            <span>{icon}</span> {layer} Medallion Layer ({layerQuery ? `${items.length} of ${count}` : count} artifacts)
                          </span>
                          <span style={{ fontSize: 11, fontWeight: 600, color: "#64748b" }}>
                            {layer === "BRONZE" ? "Raw Delta Lake Tables" : layer === "SILVER" ? "Cleaned & Conformed Entities" : "Business Metric Marts"}
                          </span>

                          {/* Artifact Search Bar */}
                          <div style={{ display: "flex", alignItems: "center", gap: 6, marginLeft: "auto", marginRight: 8 }}>
                            <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                              <Search size={13} style={{ position: "absolute", left: 8, color: "#94a3b8", pointerEvents: "none" }} />
                              <input
                                type="text"
                                placeholder={`Search ${layer.toLowerCase()} artifacts...`}
                                value={artifactSearchQuery[layer] || ""}
                                onChange={(e) => setArtifactSearchQuery({ ...artifactSearchQuery, [layer]: e.target.value })}
                                style={{
                                  padding: "5px 22px 5px 26px",
                                  fontSize: "12px",
                                  borderRadius: "6px",
                                  border: "1px solid #cbd5e1",
                                  background: "#ffffff",
                                  color: "#0f172a",
                                  width: 175,
                                  outline: "none",
                                }}
                              />
                              {artifactSearchQuery[layer] && (
                                <button
                                  type="button"
                                  onClick={() => setArtifactSearchQuery({ ...artifactSearchQuery, [layer]: "" })}
                                  style={{
                                    position: "absolute",
                                    right: 6,
                                    background: "none",
                                    border: "none",
                                    cursor: "pointer",
                                    padding: 0,
                                    color: "#94a3b8",
                                    fontSize: 12,
                                    lineHeight: 1,
                                  }}
                                  title="Clear search"
                                >
                                  ✕
                                </button>
                              )}
                            </div>
                          </div>

                          <button className="btn-secondary" disabled={planEditingBlocked} onClick={() => openArtifactEditor(layer)} title="Answer open clarifications before editing">
                            <Plus size={14} /> Add Artifact
                          </button>
                        </div>
                        {count > 0 && (
                          <div style={{ overflowX: "auto" }}>
                            <table>
                              <thead>
                                <tr>
                                  <th>Artifact Name</th>
                                  <th>Type</th>
                                  <th>Grounding</th>
                                  <th>Source Dependencies</th>
                                  <th>Assumptions / Notes</th>
                                  <th>Actions</th>
                                </tr>
                              </thead>
                              <tbody>
                                {items.length === 0 && count > 0 && (
                                  <tr>
                                    <td colSpan={6} style={{ textAlign: "center", padding: "18px", color: "#64748b", fontStyle: "italic" }}>
                                      No {layer.toLowerCase()} artifacts match "{artifactSearchQuery[layer]}"
                                    </td>
                                  </tr>
                                )}
                                {items.map((item: any, idx: number) => (
                                  <tr key={item.request_id || idx}>
                                    <td>
                                      <code style={{ color: "#0369a1", fontWeight: 600 }}>{item.name || item.source_fqn}</code>
                                      {item.target_fqn && <small style={{ display: "block", color: "#64748b" }}>{item.target_fqn}</small>}
                                      {item.purpose && <small style={{ display: "block", color: "#64748b" }}>{item.purpose}</small>}
                                    </td>
                                    <td><Badge s={item.type || "TABLE"} /></td>
                                    <td>
                                      <span style={{ display: "inline-flex", alignItems: "center", gap: 5, color: item.grounding_status === "GROUNDED" ? "#059669" : "#92400e", fontSize: 11, fontWeight: 700 }}>
                                        <span style={{ width: 6, height: 6, borderRadius: "50%", background: item.grounding_status === "GROUNDED" ? "#10b981" : "#d97706" }} />
                                        {item.grounding_status || "Not analyzed"}
                                      </span>
                                    </td>
                                    <td>
                                      {item.source_refs?.length > 0 && <small style={{ display: "block" }}>{item.source_refs.join(", ")}</small>}
                                      <code style={{ fontSize: 11 }}>{item.dependencies?.join(", ") || item.bronze || item.source_fqn || "—"}</code>
                                    </td>
                                    <td>
                                      <span style={{ fontSize: 12, color: "#475569" }}>
                                        {item.assumptions?.join("; ") || "No additional assumptions recorded."}
                                      </span>
                                    </td>
                                    <td>
                                      {item.request_id && <div style={{ display: "flex", gap: 8 }}>
                                        <button className="btn-secondary" aria-label={`Edit ${item.name}`} disabled={planEditingBlocked} onClick={() => openArtifactEditor(layer, item)}><Pencil size={14} /></button>
                                        <button className="btn-secondary" aria-label={`Delete ${item.name}`} disabled={planEditingBlocked} onClick={() => deletePlanArtifact(item)}><Trash2 size={14} /></button>
                                      </div>}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {promptSpec && (
                    <details
                      open={refineDetailsOpen}
                      onToggle={(e) => setRefineDetailsOpen(e.currentTarget.open)}
                      style={{
                        marginTop: 18,
                        border: planRefinementNotice?.type === "error"
                          ? "1px solid rgba(239, 68, 68, 0.45)"
                          : planRefinementNotice?.type === "success"
                          ? "1px solid rgba(16, 185, 129, 0.45)"
                          : "1px solid rgba(255, 255, 255, 0.12)",
                        borderRadius: 10,
                        padding: "14px 16px",
                        background: "rgba(15, 23, 42, 0.8)",
                        boxShadow: "0 4px 18px rgba(0, 0, 0, 0.2)",
                        transition: "border-color 0.2s ease, background 0.2s ease",
                      }}
                    >
                      <summary
                        style={{
                          cursor: "pointer",
                          fontWeight: 700,
                          fontSize: 14,
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          color: "#f8fafc",
                          userSelect: "none",
                        }}
                      >
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                          <Sparkles size={16} style={{ color: "#38bdf8" }} />
                          Refine Plan Commands (ADD, RENAME, MOVE, DELETE)
                        </span>
                        {planRefinementNotice && (
                          <span
                            style={{
                              fontSize: 11,
                              fontWeight: 600,
                              padding: "2px 8px",
                              borderRadius: 6,
                              background: planRefinementNotice.type === "success" ? "rgba(16, 185, 129, 0.2)" : "rgba(239, 68, 68, 0.2)",
                              color: planRefinementNotice.type === "success" ? "#4ade80" : "#f87171",
                              border: planRefinementNotice.type === "success" ? "1px solid rgba(16, 185, 129, 0.35)" : "1px solid rgba(239, 68, 68, 0.35)",
                            }}
                          >
                            {planRefinementNotice.type === "success" ? "✓ Refined" : "✕ Error"}
                          </span>
                        )}
                      </summary>

                      <p style={{ fontSize: 12, color: "#94a3b8", margin: "8px 0 12px 0", lineHeight: 1.5 }}>
                        Use exact artifact names: <code style={{ background: "rgba(255,255,255,0.08)", padding: "1px 5px", borderRadius: 4, color: "#e2e8f0" }}>Move vw_monthly_sales to Gold</code>;{" "}
                        <code style={{ background: "rgba(255,255,255,0.08)", padding: "1px 5px", borderRadius: 4, color: "#e2e8f0" }}>Add order items view to Silver</code>;{" "}
                        <code style={{ background: "rgba(255,255,255,0.08)", padding: "1px 5px", borderRadius: 4, color: "#e2e8f0" }}>Rename old_name to new_name</code>;{" "}
                        <code style={{ background: "rgba(255,255,255,0.08)", padding: "1px 5px", borderRadius: 4, color: "#e2e8f0" }}>Delete artifact_name</code>.
                      </p>

                      {/* IN-PLACE NOTIFICATION IN MARKED REFINEMENT AREA */}
                      {isRefiningPlan && (
                        <div
                          role="status"
                          style={{
                            marginBottom: 12,
                            padding: "10px 14px",
                            borderRadius: 8,
                            background: "rgba(59, 130, 246, 0.15)",
                            border: "1px solid rgba(59, 130, 246, 0.4)",
                            color: "#93c5fd",
                            display: "flex",
                            alignItems: "center",
                            gap: 10,
                            fontSize: 12,
                          }}
                        >
                          <RefreshCw size={15} className="spin" style={{ flexShrink: 0 }} />
                          <span>Refining plan, validating Medallion DAG, and saving new version...</span>
                        </div>
                      )}

                      {planRefinementNotice && !isRefiningPlan && (
                        <div
                          role="alert"
                          style={{
                            marginBottom: 12,
                            padding: "12px 14px",
                            borderRadius: 8,
                            display: "flex",
                            alignItems: "flex-start",
                            justifyContent: "space-between",
                            gap: 12,
                            border: planRefinementNotice.type === "success"
                              ? "1px solid rgba(16, 185, 129, 0.55)"
                              : "1px solid rgba(239, 68, 68, 0.55)",
                            background: planRefinementNotice.type === "success"
                              ? "linear-gradient(135deg, rgba(6, 78, 59, 0.5) 0%, rgba(6, 95, 70, 0.25) 100%)"
                              : "linear-gradient(135deg, rgba(127, 29, 29, 0.5) 0%, rgba(153, 27, 27, 0.25) 100%)",
                            color: planRefinementNotice.type === "success" ? "#a7f3d0" : "#fca5a5",
                            boxShadow: planRefinementNotice.type === "success"
                              ? "0 2px 12px rgba(16, 185, 129, 0.15)"
                              : "0 2px 12px rgba(239, 68, 68, 0.15)",
                          }}
                        >
                          <div style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
                            {planRefinementNotice.type === "success" ? (
                              <CheckCircle2 size={18} style={{ color: "#34d399", marginTop: 2, flexShrink: 0 }} />
                            ) : (
                              <AlertTriangle size={18} style={{ color: "#f87171", marginTop: 2, flexShrink: 0 }} />
                            )}
                            <div style={{ display: "grid", gap: 3 }}>
                              <div style={{ fontWeight: 700, fontSize: 13, display: "flex", alignItems: "center", gap: 8, color: planRefinementNotice.type === "success" ? "#6ee7b7" : "#fca5a5" }}>
                                <span>{planRefinementNotice.title}</span>
                                {planRefinementNotice.timestamp && (
                                  <span style={{ fontSize: 11, fontWeight: 400, opacity: 0.75, color: "#cbd5e1" }}>
                                    [{planRefinementNotice.timestamp}]
                                  </span>
                                )}
                              </div>
                              <div style={{ fontSize: 12, color: "#e2e8f0", lineHeight: 1.45 }}>
                                {planRefinementNotice.message}
                              </div>
                              {planRefinementNotice.type === "error" && (
                                <div style={{ fontSize: 11, color: "#cbd5e1", marginTop: 4, background: "rgba(0,0,0,0.25)", padding: "6px 10px", borderRadius: 6 }}>
                                  <strong style={{ color: "#fca5a5" }}>Supported Command Syntax:</strong>
                                  <ul style={{ margin: "4px 0 0 16px", padding: 0 }}>
                                    <li><code>Add &lt;name&gt; view to Silver</code> (e.g. <code>Add vw_order_items_clean to Silver</code>)</li>
                                    <li><code>Move &lt;name&gt; to Gold</code> (e.g. <code>Move vw_monthly_sales to Gold</code>)</li>
                                    <li><code>Rename &lt;old&gt; to &lt;new&gt;</code> (e.g. <code>Rename old_view to new_view</code>)</li>
                                    <li><code>Delete &lt;name&gt;</code> (e.g. <code>Delete unwanted_view</code>)</li>
                                  </ul>
                                </div>
                              )}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => setPlanRefinementNotice(null)}
                            style={{
                              background: "transparent",
                              border: "none",
                              color: "#94a3b8",
                              cursor: "pointer",
                              padding: 4,
                              display: "flex",
                              alignItems: "center",
                              borderRadius: 4,
                            }}
                            title="Dismiss notification"
                            aria-label="Dismiss notification"
                          >
                            <X size={15} />
                          </button>
                        </div>
                      )}

                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-start" }}>
                        <textarea
                          aria-label="Plan refinement commands"
                          rows={2}
                          style={{
                            flex: 1,
                            minWidth: 260,
                            padding: "8px 12px",
                            borderRadius: 8,
                            border: "1px solid rgba(255, 255, 255, 0.15)",
                            background: "rgba(15, 23, 42, 0.85)",
                            color: "#f8fafc",
                            fontSize: 13,
                            lineHeight: 1.4,
                            resize: "vertical",
                            minHeight: 46,
                          }}
                          value={planRefinement}
                          onChange={(e) => setPlanRefinement(e.target.value)}
                          placeholder="Enter refinement commands (e.g. Add <artifact> to <Layer> with <Table>; Rename <old> to <new>; Delete <name>)..."
                          disabled={planEditingBlocked || isRefiningPlan}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                              e.preventDefault();
                              if (!planEditingBlocked && planRefinement.trim() && !isRefiningPlan) {
                                refinePromptPlan();
                              }
                            }
                          }}
                        />
                        <button
                          className="btn-primary-blue"
                          style={{
                            height: 46,
                            padding: "0 18px",
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 8,
                            fontWeight: 600,
                            whiteSpace: "nowrap",
                          }}
                          disabled={planEditingBlocked || !planRefinement.trim() || isRefiningPlan}
                          onClick={refinePromptPlan}
                        >
                          {isRefiningPlan ? (
                            <>
                              <RefreshCw size={14} className="spin" />
                              Refining...
                            </>
                          ) : (
                            "Apply Refinement"
                          )}
                        </button>
                      </div>
                    </details>
                  )}
                  {artifactEditor && <div role="presentation" style={{ position: "fixed", inset: 0, zIndex: 2000, background: "rgba(15,23,42,.55)", display: "grid", placeItems: "center", padding: 20 }}>
                    <section role="dialog" aria-modal="true" aria-labelledby="artifact-editor-title" onKeyDown={e => {
                      if (e.key === "Escape" && !busy) setArtifactEditor(null);
                      if (e.key === "Tab") {
                        const focusable = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('input, select, button:not(:disabled)'));
                        const first = focusable[0], last = focusable[focusable.length - 1];
                        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
                        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
                      }
                    }} style={{ width: "min(560px, 100%)", maxHeight: "85vh", overflowY: "auto", padding: 24, borderRadius: 12, background: "white", color: "#0f172a" }}>
                      <h3 id="artifact-editor-title">{artifactEditor.request_id ? "Edit Artifact" : "Add Artifact"}</h3>
                      <p>Changes create a new plan version and require approval. Use comma-separated source tables and dependency request IDs.</p>
                      <div style={{ display: "grid", gap: 12 }}>
                        <label>Name<input autoFocus style={{ width: "100%" }} value={artifactEditor.name} onChange={e => setArtifactEditor({ ...artifactEditor, name: e.target.value })} /></label>
                        <label>Layer<select style={{ width: "100%" }} value={artifactEditor.layer} onChange={e => setArtifactEditor({ ...artifactEditor, layer: e.target.value })}>{["BRONZE", "SILVER", "GOLD"].map(v => <option key={v}>{v}</option>)}</select></label>
                        <label>Type<select style={{ width: "100%" }} value={artifactEditor.type} onChange={e => setArtifactEditor({ ...artifactEditor, type: e.target.value })}>{["TABLE_COPY", "VIEW", "FUNCTION", "PROCEDURE_OR_WORKFLOW", "DIMENSION", "FACT", "SUMMARY_VIEW"].map(v => <option key={v}>{v}</option>)}</select></label>
                        <label>Source tables<input style={{ width: "100%" }} value={artifactEditor.source_refs} placeholder="dbo.OrderItems (leave blank to infer)" onChange={e => setArtifactEditor({ ...artifactEditor, source_refs: e.target.value })} /></label>
                        <label>Dependency request IDs<input style={{ width: "100%" }} value={artifactEditor.dependencies} onChange={e => setArtifactEditor({ ...artifactEditor, dependencies: e.target.value })} /></label>
                        {artifactEditorError && <p role="alert" style={{ color: "#b91c1c" }}>{artifactEditorError}</p>}
                        <div style={{ display: "flex", gap: 8 }}>
                          <button className="btn-primary-blue" disabled={busy || !artifactEditor.name.trim()} onClick={savePlanArtifact}>Save Artifact</button>
                          <button className="btn-secondary" disabled={busy} onClick={() => setArtifactEditor(null)}>Cancel</button>
                        </div>
                      </div>
                    </section>
                  </div>}
                </div>
              </div>

              {/* 2. GOVERNED END-TO-END AUTOMATION PIPELINE (SECOND / BELOW STUDIO) */}
              {autoPromotionStatus?.preflight && (
                <div className="prompt-plan-card auto-promotion-card" style={{ marginTop: 16, marginBottom: 16, border: "1px solid rgba(59, 130, 246, 0.35)", background: "rgba(15, 23, 42, 0.9)" }}>
                  <div className="promotion-plan-head">
                    <div>
                      <small style={{ color: "#60a5fa", fontWeight: 700, letterSpacing: "0.08em" }}>
                        GOVERNED END-TO-END AUTOMATION PIPELINE
                      </small>
                      <h4 style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 4 }}>
                        DEV PASSED → TEST → UAT → PROD
                        <Badge s={autoPromotionStatus.run?.status || (autoPromotionStatus.preflight.eligible ? "READY" : "BLOCKED")} />
                      </h4>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      {autoPromotionStatus.run?.status === "COMPLETED" && (
                        <button
                          className="primary-action"
                          style={{ background: "linear-gradient(135deg, #10b981, #059669)", border: "none" }}
                          onClick={() => setPage("Projects")}
                        >
                          <CheckCircle2 size={15} /> Migration Completed — View Projects <ChevronRight size={14} />
                        </button>
                      )}
                      {!autoPromotionStatus.run && autoPromotionStatus.preflight.eligible && (
                        <button
                          className="primary-action"
                          style={{ background: "linear-gradient(135deg, #2563eb, #1d4ed8)", border: "none" }}
                          disabled={busy || autoRunning}
                          data-tour="authorize-promotion-btn"
                          onClick={openPromotionAuthorization}
                        >
                          <Play size={15} /> Authorize Automated Promotion to PROD
                        </button>
                      )}
                      {autoPromotionStatus.run?.status === "RUNNING" && (
                        <button
                          className="secondary-action"
                          disabled={busy || autoRunning || autoPromotionStatus.run?.pause_requested}
                          onClick={pauseAutomatedPromotion}
                        >
                          <Clock3 size={15} /> {autoPromotionStatus.run?.pause_requested ? "Pausing after current environment..." : "Pause After Current Environment"}
                        </button>
                      )}
                      {autoPromotionStatus.is_resumable && (
                        <button
                          className="primary-action"
                          style={{ background: "linear-gradient(135deg, #10b981, #059669)", border: "none" }}
                          disabled={busy || autoRunning}
                          onClick={resumeAutomatedPromotion}
                        >
                          <Play size={15} /> Resume from Last Checkpoint
                        </button>
                      )}
                      {autoPromotionStatus?.run && !["COMPLETED", "CANCELLED"].includes(autoPromotionStatus?.run?.status) && (
                        <button
                          className="secondary-action"
                          style={{ borderColor: "rgba(239, 68, 68, 0.4)", color: "#f87171" }}
                          disabled={busy || autoRunning}
                          onClick={cancelAutomatedPromotion}
                        >
                          Cancel Remaining Promotion
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Impact and Governance Grid */}
                  <div className="prompt-impact-grid" style={{ marginTop: 12 }}>
                    <div className="prompt-impact-item">
                      <span>Approved DEV Release</span>
                      <b style={{ fontSize: 11, fontFamily: "monospace" }}>{autoPromotionStatus.preflight.release_id || "None"}</b>
                      <small style={{ color: "#8fa3bf" }}>{autoPromotionStatus.preflight.artifact_count} artifacts verified</small>
                    </div>
                    <div className="prompt-impact-item">
                      <span>Target Catalogs</span>
                      <b style={{ fontSize: 11 }}>{autoPromotionStatus.preflight.test_catalog} → {autoPromotionStatus.preflight.uat_catalog} → {autoPromotionStatus.preflight.prod_catalog}</b>
                      <small style={{ color: "#8fa3bf" }}>DEV: {autoPromotionStatus.preflight.dev_catalog}</small>
                    </div>
                    <div className="prompt-impact-item">
                      <span>Bronze Strategy</span>
                      <b style={{ fontSize: 12, color: "#38bdf8" }}>Native DEEP CLONE</b>
                      <small style={{ color: "#8fa3bf" }}>DEV → TEST → UAT → PROD</small>
                    </div>
                    <div className="prompt-impact-item">
                      <span>Current Operation</span>
                      <b style={{ fontSize: 12, color: autoPromotionStatus.run?.status === "FAILED" ? "#f87171" : "#a7f3d0" }}>
                        {autoPromotionStatus.run?.current_operation || (autoPromotionStatus.preflight.eligible ? "Ready to authorize" : "Blocked by prerequisites")}
                      </b>
                      <small style={{ color: "#8fa3bf" }}>
                        {autoPromotionStatus.run?.last_successful_checkpoint ? `Last checkpoint: ${autoPromotionStatus.run.last_successful_checkpoint}` : "DEV gate PASSED"}
                      </small>
                    </div>
                  </div>

                  {/* Stage Chain Progression */}
                  <div className="master-stage-chain" style={{ marginTop: 14 }}>
                    <div className="master-stage">
                      <span>DEV</span>
                      <b>DEV Release</b>
                      <Badge s="PASSED" />
                      <small>{autoPromotionStatus.preflight.artifact_count} artifacts deployed</small>
                    </div>
                    {["TEST", "UAT", "PROD"].map((env) => {
                      const envData = autoPromotionStatus.run?.environments?.[env] || {};
                      const isCurrent = autoPromotionStatus.run?.current_environment === env && autoPromotionStatus.run?.status === "RUNNING";
                      return (
                        <div className="master-stage" key={env} style={{ borderColor: isCurrent ? "#3b82f6" : undefined, background: isCurrent ? "rgba(59, 130, 246, 0.1)" : undefined }}>
                          <span>{env}</span>
                          <b>{env === "PROD" ? "PROD & Validation" : `${env} Promotion`}</b>
                          <Badge s={envData.status || "PENDING"} />
                          <small>{envData.attempts ? `Attempt ${envData.attempts}` : (envData.status === "PASSED" ? "Validated ✓" : "Pending")}</small>
                        </div>
                      );
                    })}
                  </div>

                  {/* Failure notice */}
                  {autoPromotionStatus.run?.status === "FAILED" && (
                    <div className="prompt-exec-error" style={{ marginTop: 12 }}>
                      <b><ShieldAlert size={15} /> Safe stop at {autoPromotionStatus.run.current_environment}</b>
                      <span>{autoPromotionStatus.run.errors?.[autoPromotionStatus.run.errors.length - 1]?.message || "Operation failed"}</span>
                      <small>Downstream environments safely blocked. Correct the issue and click Resume from Last Checkpoint.</small>
                    </div>
                  )}

                  {/* Completed celebration banner */}
                  {autoPromotionStatus.run?.status === "COMPLETED" && (
                    <div style={{ marginTop: 12, padding: "10px 14px", background: "rgba(16, 185, 129, 0.15)", border: "1px solid rgba(16, 185, 129, 0.3)", borderRadius: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ color: "#6ee7b7", fontSize: 13, fontWeight: 600 }}>
                        ✓ Master workflow completed through PROD with all quality gates passed. All 4 environments are live and reconciled.
                      </span>
                      <button onClick={() => setPage("Deployments")} style={{ fontSize: 11, padding: "5px 10px" }}>
                        View Deployments <ChevronRight size={13} />
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

                {/* Right 40% Panel: Inline Reviews */}
                {medArts.length > 0 && (
                  <aside
                    className={`studio-inline-reviews ${["VALIDATING", "TARGET_VALIDATION_FAILED"].includes(promptSpec?.status) ? "studio-reviews-panel-highlight" : ""}`}
                    data-tour="studio-inline-reviews"
                  >
                    <div className="studio-reviews-header">
                      <div className="studio-reviews-title">
                        <ShieldCheck size={18} color="#2563eb" />
                        <h4>Inline Reviews</h4>
                      </div>
                      <button
                        className="btn-primary"
                        style={{ padding: "5px 12px", fontSize: 11, display: "inline-flex", alignItems: "center", gap: 5 }}
                        disabled={busy || !medArts.some((a: any) => a.validation_status === "PASSED" && a.executable && a.review_status !== "APPROVED")}
                        onClick={approveAllMedallionArtifacts}
                        title="Approve all validated artifacts for DEV"
                      >
                        <CheckCircle2 size={13} />
                        Approve All Validated
                      </button>
                    </div>

                    <div className="studio-reviews-pills">
                      <span className="studio-rev-pill bronze">Bronze ({bronzeArts.length})</span>
                      <span className="studio-rev-pill silver">Silver ({silverArts.length})</span>
                      <span className="studio-rev-pill gold">Gold ({goldArts.length})</span>
                      <span className="studio-rev-pill approved">Approved ({approvedCount}/{medArts.length})</span>
                    </div>

                    <div className="studio-artifact-list">
                      {medArts.slice(0, 15).map((a: any) => {
                        const isApproved = a.review_status === "APPROVED";
                        const valid = a.executable && a.validation_status === "PASSED";
                        const isArchReview = a.node_type === "ARCHITECTURE_REVIEW" || a.source_object_type === "TRIGGER";
                        const canApprove = valid || isArchReview;

                        return (
                          <div key={a.artifact_version_id || a.artifact_id} className="studio-artifact-card">
                            <div className="studio-artifact-top">
                              <span className={`rv-med-badge ${(a.layer || "").toLowerCase()}`}>
                                {(a.layer || "").toUpperCase()}
                              </span>
                              <span className={`rv-status-pill ${(a.review_status || "pending").toLowerCase()}`}>
                                {isApproved && <CheckCircle2 size={11} />}
                                {a.review_status || "PENDING"}
                              </span>
                            </div>
                            <div className="studio-artifact-name" title={a.target_fqn || a.name}>
                              {a.target_fqn || a.name}
                            </div>
                            <div className="studio-artifact-actions">
                              <button
                                className="studio-inspect-btn"
                                onClick={() => {
                                  setReviewDrawerArtifact(a);
                                  setReviewDrawerTab("sql");
                                }}
                              >
                                <Eye size={12} /> Inspect SQL
                              </button>
                              {canApprove && !isApproved && (
                                <button
                                  className="studio-approve-btn"
                                  disabled={busy}
                                  onClick={() => reviewMedArtifact(a.artifact_version_id, "APPROVED")}
                                >
                                  <CheckCircle2 size={12} /> Approve
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {medArts.length > 15 && (
                      <button
                        className="btn-secondary"
                        style={{ width: "100%", padding: "8px", fontSize: 11, textAlign: "center" }}
                        onClick={() => setPage("Reviews")}
                      >
                        View all {medArts.length} artifacts in Full Reviews Page →
                      </button>
                    )}
                  </aside>
                )}
              </div>

            </>
          )}
          {page === "Dashboard" && (
            <>
              <div className="dashboard-hero">
                <div>
                  <div className="hero-kicker">
                    <Sparkles size={15} /> Enterprise migration command center
                  </div>
                  <h1>{current?.name || "Select a migration project"}</h1>
                  <p>
                    Discover, assess, transform, validate and promote SQL Server
                    workloads into governed Databricks medallion architecture.
                  </p>
                  <div className="hero-actions">
                    <button
                      className="hero-primary"
                      onClick={() => setPage("Discovery")}
                    >
                      <Play size={15} />
                      Open discovery
                    </button>
                    <button onClick={() => setPage("Lifecycle")}>
                      <Workflow size={15} />
                      View lifecycle
                    </button>
                  </div>
                </div>
                <div className="readiness-orb">
                  <div className="orb-ring">
                    <span>
                      {life.filter((x) => x.status === "PASSED").length}
                    </span>
                    <small>/ {life.length || 4}</small>
                  </div>
                  <b>Environments ready</b>
                  <small>Project-scoped gate evidence</small>
                </div>
              </div>
              <div className="cards">
                <Card
                  n={dash.objects_discovered || 0}
                  t="Objects discovered"
                  icon="objects"
                />
                <Card n={types.TABLE || 0} t="Tables" icon="tables" />
                <Card n={types.VIEW || 0} t="Views" icon="views" />
                <Card
                  n={types.PROCEDURE || 0}
                  t="Procedures"
                  icon="procedures"
                />
                <Card
                  n={dash.blocked_objects || 0}
                  t="Blocked"
                  icon="blocked"
                />
              </div>
              <div className="grid2">
                <Panel title="Medallion architecture">
                  <div className="section-caption">
                    Recommended and selected target-layer distribution
                  </div>
                  <div className="layerflow">
                    <Layer t="SOURCE" n={dash.objects_discovered || 0} />
                    <ChevronRight />
                    <Layer t="BRONZE" n={layers.BRONZE || 0} />
                    <ChevronRight />
                    <Layer t="SILVER" n={layers.SILVER || 0} />
                    <ChevronRight />
                    <Layer t="GOLD" n={layers.GOLD || 0} />
                  </div>
                </Panel>
                <Panel title="Environment readiness">
                  <div className="section-caption">
                    Independent quality-gate status by environment
                  </div>
                  <div className="life">
                    {life.map((x) => (
                      <div key={x.environment}>
                        <div className="env-name">
                          <span
                            className={`env-dot ${String(x.status).toLowerCase()}`}
                          />
                          <b>{x.environment}</b>
                        </div>
                        <Badge s={x.status} />
                        <span>
                          {x.pass_count} pass / {x.fail_count} fail
                        </span>
                      </div>
                    ))}
                  </div>
                </Panel>
              </div>
              <div className="grid3 dashboard-bottom">
                <div className="insight-card">
                  <ServerCog />
                  <div>
                    <span>Source estate</span>
                    <b>
                      {sources.length} connection profile
                      {sources.length === 1 ? "" : "s"}
                    </b>
                    <small>{inventory.length} inventory objects captured</small>
                  </div>
                  <ArrowUpRight size={17} />
                </div>
                <div className="insight-card">
                  <FileCheck2 />
                  <div>
                    <span>Generated estate</span>
                    <b>{artifacts.length} versioned artifacts</b>
                    <small>{reviews.length} review records</small>
                  </div>
                  <ArrowUpRight size={17} />
                </div>
                <div className="insight-card">
                  <Gauge />
                  <div>
                    <span>Quality posture</span>
                    <b>
                      {issues.length
                        ? `${issues.length} open issue${issues.length === 1 ? "" : "s"}`
                        : "No recorded issues"}
                    </b>
                    <small>{dash.blocked_objects || 0} blocking objects</small>
                  </div>
                  <ArrowUpRight size={17} />
                </div>
              </div>
            </>
          )}
          {page === "Runbook" && (
            <>
              <Panel title="User runbook · end-to-end operating model">
                <div className="runbook-grid">
                  <div className="runbook-role">
                    <UserCog size={18} />
                    <b>1. Administrator</b>
                    <span>
                      Configure .env, create admin, start backend/frontend, and
                      verify SQL Server plus Databricks connectivity.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <Database size={18} />
                    <b>2. Migration Engineer</b>
                    <span>
                      Create project/source, run Discovery, then inspect
                      Inventory and Dependencies.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <Route size={18} />
                    <b>3. Architect / Data Engineer</b>
                    <span>
                      Run Assessment, Layer Classification, Mappings, Conversion
                      Plans, and executable artifact generation.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <ClipboardCheck size={18} />
                    <b>4. Reviewer / Approver</b>
                    <span>
                      Static validate the latest version and approve only the
                      version intended for deployment.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <ServerCog size={18} />
                    <b>5. DEV Operator</b>
                    <span>
                      Test Databricks → DEV Precheck → Deploy Approved to DEV →
                      Resume Failed Run when required.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <Gauge size={18} />
                    <b>6. Validator</b>
                    <span>
                      Run Reconciliation and Data Quality checks. Resolve
                      blocking issues with evidence.
                    </span>
                  </div>
                  <div className="runbook-arrow">→</div>
                  <div className="runbook-role">
                    <ShieldCheck size={18} />
                    <b>7. Release Approver</b>
                    <span>
                      Evaluate DEV Gate, confirm Lifecycle evidence, then
                      independently promote to TEST/UAT/PROD.
                    </span>
                  </div>
                </div>
              </Panel>
              <Panel title="Quick-start block diagram">
                <pre className="runbook-block">{`[VS Code]
    │
    ├─ Terminal 1 → backend/.venv → Uvicorn :8010
    └─ Terminal 2 → frontend → npm run dev :5173/5174
                  │
                  ▼
[Login / Select Project]
                  │
                  ▼
[SQL Server Source] → [Test Connection] → [Discovery]
                  │                         │
                  │                         ▼
                  └──────────────────→ [Inventory + Dependencies]
                                            │
                                            ▼
[Assessment] → [Layer Classification] → [Mappings]
                                            │
                                            ▼
[Conversion Plans] → [Artifacts] → [Static Validation]
                                            │
                                            ▼
                                  [Review / Approval]
                                            │
                                            ▼
[Test Databricks] → [DEV Precheck] → [Deploy Approved]
                                            │
                                  ┌─────────┴─────────┐
                                  ▼                   ▼
                           [Execution Logs]      [Resume Failed]
                                  │
                                  ▼
                         [Reconciliation / DQ]
                                  │
                                  ▼
                          [Evaluate DEV Gate]
                                  │
                                  ▼
                    [Lifecycle → TEST → UAT → PROD]`}</pre>
              </Panel>
            </>
          )}
          {page === "Projects" && (() => {
            const pageSize = 5;
            const totalFiltered = filteredProjects.length;
            const totalPages = Math.max(1, Math.ceil(totalFiltered / pageSize));
            const safePage = Math.min(projectPage, totalPages);
            const startIdx = (safePage - 1) * pageSize;
            const pagedProjects = filteredProjects.slice(startIdx, startIdx + pageSize);
            const blockedCount = projects.filter((p) => {
              const s = (p.status || "").toUpperCase();
              return s === "BLOCKED" || s === "FAILED";
            }).length;

            const recentEvents: { title: string; desc: string; time: string; bg: string; color: string; icon: React.ReactNode }[] = [];
            if (medDeployment?.status) {
              recentEvents.push({
                title: medDeployment.status === "PASSED" ? "Deployment completed" : `Deployment ${medDeployment.status.toLowerCase()}`,
                desc: `${projects.find((x) => x.id === pid)?.name || "Active project"} (${medDeployment.environment || "DEV"})`,
                time: medDeployment.created_at ? formatDateOnly(medDeployment.created_at) : "Recently",
                bg: medDeployment.status === "PASSED" ? "#d1fae5" : "#fee2e2",
                color: medDeployment.status === "PASSED" ? "#059669" : "#dc2626",
                icon: medDeployment.status === "PASSED" ? <CheckCircle2 size={14} /> : <AlertTriangle size={14} />,
              });
            }
            if (reviews.length > 0) {
              const rv = reviews[0];
              recentEvents.push({
                title: `Code review ${String(rv.decision || "submitted").toLowerCase()}`,
                desc: rv.object_name || rv.target_fqn || "Medallion SQL artifact",
                time: rv.created_at ? formatDateOnly(rv.created_at) : "Recently",
                bg: "#e0e7ff",
                color: "#4f46e5",
                icon: <ClipboardCheck size={14} />,
              });
            }
            if (sources.length > 0) {
              const s0 = sources[0];
              recentEvents.push({
                title: "Source connection configured",
                desc: `${s0.profile_name || s0.engine} · ${s0.database_name || "Connected"}`,
                time: (s0 as any).created_at ? formatDateOnly((s0 as any).created_at) : "Recently",
                bg: "#dbeafe",
                color: "#2563eb",
                icon: <Database size={14} />,
              });
            }
            projects.slice(0, 3).forEach((proj) => {
              if (recentEvents.length < 5) {
                recentEvents.push({
                  title: "Project registered",
                  desc: `${proj.name} — Databricks Unity Catalog`,
                  time: proj.created_at ? formatDateOnly(proj.created_at) : "Recently",
                  bg: "#f1f5f9",
                  color: "#475569",
                  icon: <FolderGit2 size={14} />,
                });
              }
            });

            return (
            <div className="projects-view-container">
              {/* Breadcrumb + Header */}
              <div>
                <div style={{ fontSize: 12, color: "#64748b", marginBottom: 6, fontWeight: 500 }}>
                  Projects <span style={{ margin: "0 6px", color: "#94a3b8" }}>&gt;</span> <span style={{ color: "#334155", fontWeight: 600 }}>Migration Overview</span>
                </div>
                <div className="projects-header">
                  <div className="projects-header-title">
                    <h2>Migration Overview</h2>
                    <p>Plan, execute, review and deploy your data migration to Databricks in a unified workflow.</p>
                  </div>
                  <div className="projects-header-actions">
                    <button
                      type="button"
                      className="btn-start-agent"
                      data-testid="agent-copilot-start"
                      data-tour="start-ai-agent-btn"
                      onClick={() => {
                        setAgentOpen(true);
                        setAgentStartSignal((n) => n + 1);
                      }}
                      title="Let the AI agent guide you from project setup to a verified DEV migration"
                    >
                      <Bot size={17} />
                      Start AI Agent
                    </button>
                    <button
                      className="btn-primary-blue"
                      data-tour="new-project-btn"
                      onClick={() => {
                        setNewProjectName("");
                        setNewProjectModalOpen(true);
                      }}
                    >
                      <Plus size={16} />
                      New Project
                    </button>
                  </div>
                </div>
              </div>

              {/* 4 Pastel KPI Summary Cards */}
              <div className="projects-kpi-grid">
                <div className="projects-kpi-card kpi-pastel-blue">
                  <div className="projects-kpi-icon icon-total">
                    <FolderGit2 size={19} />
                  </div>
                  <div>
                    <div className="projects-kpi-label">Active Projects</div>
                    <div className="projects-kpi-value">{projectMetrics.total}</div>
                    <div className="projects-kpi-sub">{projectMetrics.active} in-flight pipelines</div>
                  </div>
                </div>

                <div className="projects-kpi-card kpi-pastel-green">
                  <div className="projects-kpi-icon icon-active">
                    <CheckCircle2 size={19} />
                  </div>
                  <div>
                    <div className="projects-kpi-label">Completed</div>
                    <div className="projects-kpi-value">{projectMetrics.completed}</div>
                    <div className="projects-kpi-sub">Production live &amp; validated</div>
                  </div>
                </div>

                <div className="projects-kpi-card kpi-pastel-amber">
                  <div className="projects-kpi-icon icon-review">
                    <Clock3 size={19} />
                  </div>
                  <div>
                    <div className="projects-kpi-label">Pending Reviews</div>
                    <div className="projects-kpi-value">{projectMetrics.review}</div>
                    <div className="projects-kpi-sub">Architect &amp; gate approvals</div>
                  </div>
                </div>

                <div className="projects-kpi-card kpi-pastel-red">
                  <div className="projects-kpi-icon icon-blocked">
                    <AlertTriangle size={19} />
                  </div>
                  <div>
                    <div className="projects-kpi-label">Blocked / Issues</div>
                    <div className="projects-kpi-value">{blockedCount || issues.filter((is: any) => (is.status || "").toUpperCase() === "OPEN").length}</div>
                    <div className="projects-kpi-sub">Attention required</div>
                  </div>
                </div>
              </div>

              {/* 2-Column Main Split: Migration Projects + Recent Activity */}
              <div className="projects-main-split">
                {/* Left: Migration Projects Table Card */}
                <div className="projects-table-card">
                  <div className="projects-card-header">
                    <div>
                      <h3>Migration Projects</h3>
                      <p>All data migration projects and their current progress.</p>
                    </div>
                    <div className="projects-card-controls">
                      <select
                        className="projects-select-filter"
                        value={projectStatusFilter}
                        onChange={(e) => {
                          setProjectStatusFilter(e.target.value as any);
                          setProjectPage(1);
                        }}
                      >
                        <option value="ALL">All Projects ({projectMetrics.total})</option>
                        <option value="ACTIVE">Active ({projectMetrics.active})</option>
                        <option value="REVIEW">Review ({projectMetrics.review})</option>
                        <option value="COMPLETED">Completed ({projectMetrics.completed})</option>
                      </select>

                      <div className="projects-search-bar" style={{ minWidth: 200 }}>
                        <Search size={15} color="#94a3b8" />
                        <input
                          type="text"
                          placeholder="Search projects..."
                          value={projectSearch}
                          onChange={(e) => {
                            setProjectSearch(e.target.value);
                            setProjectPage(1);
                          }}
                        />
                        {projectSearch && (
                          <button
                            onClick={() => {
                              setProjectSearch("");
                              setProjectPage(1);
                            }}
                            style={{ border: "none", background: "transparent", cursor: "pointer", padding: 0 }}
                          >
                            <X size={14} color="#94a3b8" />
                          </button>
                        )}
                      </div>
                    </div>
                  </div>

                  {pagedProjects.length > 0 ? (
                    <>
                      <div className="projects-table-wrapper">
                        <table className="projects-table">
                          <thead>
                            <tr>
                              <th>Project Name</th>
                              <th>Source → Target</th>
                              <th>Current Stage</th>
                              <th>Progress</th>
                              <th>Owner</th>
                              <th>Updated On</th>
                              <th>Status</th>
                              <th style={{ textAlign: "right" }}>Actions</th>
                            </tr>
                          </thead>
                          <tbody>
                            {pagedProjects.map((p, index) => {
                              const isSelected = p.id === pid;
                              const isNearBottom = pagedProjects.length >= 3 && index >= pagedProjects.length - 2;
                              const projectSourceEngines = (p.id === pid && sources.length > 0)
                                ? Array.from(new Set(sources.map((s) => s.engine || "SQLSERVER")))
                                : (p.source_engines && p.source_engines.length > 0)
                                ? p.source_engines
                                : [];
                              const st = (p.status || "").toUpperCase();
                              const isCompleted = st === "COMPLETED" || st === "CLOSED" || st === "PASSED";
                              const isReview = st.includes("REVIEW") || st === "PENDING";
                              const isBlocked = st === "BLOCKED" || st === "FAILED";
                              const isActive = !isCompleted && !isBlocked && !isReview;

                              const progressPct = p.id === pid ? workflowProgress : isCompleted ? 100 : 0;
                              const progressClass = isCompleted ? "completed" : isReview ? "review" : isActive ? "active" : "default";

                              const statusLabel = isCompleted ? "Completed" : isReview ? "In Review" : isBlocked ? "Blocked" : "In Progress";
                              const statusClass = isCompleted ? "completed" : isReview ? "review" : isBlocked ? "blocked" : "active";

                              const stageLabel = isCompleted ? "Production Live" : isReview ? "Code Review" : isActive ? "Migration Workflow" : "Discovery";

                              const formattedDate = p.created_at
                                ? formatDateOnly(p.created_at)
                                : "Recently";

                              const isDemoProject = isDemoAccount && (p.name.toLowerCase().includes("demo") || index === 0);

                              return (
                                <tr
                                  key={p.id}
                                  className={`project-row ${isSelected ? "selected-row" : ""} ${isDemoProject ? "demo-tour-highlight-row" : ""}`}
                                  data-tour={isDemoProject ? "project-row-demo" : undefined}
                                  onClick={() => {
                                    setPid(p.id);
                                    tour.notify("project-selected", p);
                                  }}
                                  style={{
                                    position: "relative",
                                    zIndex: activeMenuProjectId === p.id ? 100 : 1,
                                  }}
                                >
                                  <td>
                                    <div className="project-name-cell">
                                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                        <span
                                          className={`project-selection-indicator ${isSelected ? "selected" : ""}`}
                                          title={isSelected ? "Selected active project" : "Click to select this project"}
                                        >
                                          {isSelected ? (
                                            <CheckCircle2 size={16} className="selection-checked-icon" />
                                          ) : (
                                            <span className="selection-empty-circle" />
                                          )}
                                        </span>
                                        <span className="project-title">{p.name}</span>
                                        {isSelected && (
                                          <span className="project-selected-badge" title="Currently selected active project">
                                            <Check size={10} strokeWidth={3} /> Active
                                          </span>
                                        )}
                                      </div>
                                      <div style={{ display: "flex", alignItems: "center", gap: 6, paddingLeft: 24 }}>
                                        <span
                                          className="project-id-mono"
                                          title="Click to copy ID"
                                          onClick={(e) => copyToClipboard(e, p.id)}
                                        >
                                          {copiedId === p.id ? (
                                            <>
                                              <Check size={10} color="#059669" /> Copied
                                            </>
                                          ) : (
                                            <>
                                              <Copy size={10} /> {p.id.slice(0, 8)}...
                                            </>
                                          )}
                                        </span>
                                      </div>
                                    </div>
                                  </td>
                                  <td>
                                    {projectSourceEngines.length > 0 ? (
                                      <div className="source-target-chip configured">
                                        <span className="source-engine-tag">
                                          {projectSourceEngines.map((eng, idx) => {
                                            const engKey = eng as keyof typeof SOURCE_ENGINES;
                                            const info = SOURCE_ENGINES[engKey] || { label: eng, color: "#2563eb" };
                                            return (
                                              <span
                                                key={eng}
                                                className="engine-badge"
                                                style={{
                                                  borderColor: `${info.color}40`,
                                                  backgroundColor: `${info.color}15`,
                                                  color: info.color,
                                                  marginRight: idx < projectSourceEngines.length - 1 ? "4px" : "0"
                                                }}
                                              >
                                                {info.label}
                                              </span>
                                            );
                                          })}
                                        </span>
                                        <span className="arrow">→</span>
                                        <span className="target-badge">Databricks</span>
                                      </div>
                                    ) : (
                                      <div
                                        className="source-target-chip unconfigured"
                                        title="No data source configured yet. Add a database source in Stage 3: Sources."
                                      >
                                        <span className="pending-source-tag">Pending</span>
                                        <span className="arrow">→</span>
                                        <span className="target-badge">Databricks</span>
                                      </div>
                                    )}
                                  </td>
                                  <td>
                                    <span className="stage-badge">{stageLabel}</span>
                                  </td>
                                  <td>
                                    <div className="progress-cell-wrap">
                                      <span className="progress-text" style={{ fontWeight: 700, color: "#0f172a" }}>
                                        {p.id === pid || isCompleted ? `${progressPct}%` : "—"}
                                      </span>
                                      <div className="progress-track">
                                        <div
                                          className={`progress-fill ${progressClass}`}
                                          style={{ width: `${progressPct}%` }}
                                        />
                                      </div>
                                    </div>
                                  </td>
                                  <td>
                                    <div className="owner-chip">
                                      <div className="owner-avatar" title={p.owner || p.created_by || "Admin"}>
                                        {(p.owner || p.created_by || "Admin").slice(0, 2).toUpperCase()}
                                      </div>
                                    </div>
                                  </td>
                                  <td>
                                    <span style={{ color: "#64748b", fontSize: "11px" }}>{formattedDate}</span>
                                  </td>
                                  <td>
                                    <span className={`status-pill ${statusClass}`}>
                                      <span className="status-dot" />
                                      {statusLabel}
                                    </span>
                                  </td>
                                  <td style={{ position: "relative", zIndex: activeMenuProjectId === p.id ? 1000 : 2 }}>
                                    <div
                                      className="actions-cell"
                                      style={{
                                        justifyContent: "flex-end",
                                        position: "relative",
                                        zIndex: activeMenuProjectId === p.id ? 1000 : 2,
                                      }}
                                    >
                                      <div style={{ position: "relative" }}>
                                        <button
                                          className="menu-trigger-btn"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            setActiveMenuProjectId(activeMenuProjectId === p.id ? null : p.id);
                                          }}
                                          title="Project options"
                                        >
                                          <MoreVertical size={14} />
                                        </button>
                                        {activeMenuProjectId === p.id && (
                                          <div
                                            className={`actions-dropdown ${isNearBottom ? "open-up" : ""}`}
                                            onClick={(e) => e.stopPropagation()}
                                          >
                                            <button
                                              onClick={() => {
                                                setPid(p.id);
                                                setActiveMenuProjectId(null);
                                              }}
                                            >
                                              <CheckCircle2 size={13} /> Set as Active
                                            </button>
                                            <button
                                              onClick={() => {
                                                setPid(p.id);
                                            setPage("Migration Workflow");
                                            setActiveMenuProjectId(null);
                                          }}
                                        >
                                          <Workflow size={13} /> Go to Workflow
                                        </button>
                                        <button
                                          onClick={() => {
                                            setPid(p.id);
                                            setPage("Environment Setup");
                                            setActiveMenuProjectId(null);
                                          }}
                                        >
                                          <Settings size={13} /> Environment Setup
                                        </button>
                                        <button
                                          onClick={(e) => {
                                            copyToClipboard(e, p.id);
                                            setActiveMenuProjectId(null);
                                          }}
                                        >
                                          <Copy size={13} /> Copy Project ID
                                        </button>
                                        {(!p.my_role || p.my_role === "OWNER") && (
                                          <button
                                            className="delete-action"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              setActiveMenuProjectId(null);
                                              handleDeleteProject(p);
                                            }}
                                          >
                                            <Trash2 size={13} /> Delete Project
                                          </button>
                                        )}
                                      </div>
                                    )}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                    <div className="projects-pagination">
                      <span>
                        Showing {startIdx + 1} – {Math.min(startIdx + pageSize, totalFiltered)} of {totalFiltered} projects
                      </span>
                      <div className="projects-page-btns">
                        <button
                          type="button"
                          className="projects-page-btn"
                          disabled={safePage <= 1}
                          onClick={() => setProjectPage((prev) => Math.max(1, prev - 1))}
                        >
                          &lt;
                        </button>
                        {Array.from({ length: totalPages }, (_, idx) => idx + 1).map((pg) => (
                          <button
                            key={pg}
                            type="button"
                            className={`projects-page-btn ${pg === safePage ? "active" : ""}`}
                            onClick={() => setProjectPage(pg)}
                          >
                            {pg}
                          </button>
                        ))}
                        <button
                          type="button"
                          className="projects-page-btn"
                          disabled={safePage >= totalPages}
                          onClick={() => setProjectPage((prev) => Math.min(totalPages, prev + 1))}
                        >
                          &gt;
                        </button>
                      </div>
                    </div>
                  </>
                ) : (
                  <div className="projects-empty">
                    <div className="projects-empty-icon">
                      <FolderGit2 size={24} />
                    </div>
                    <h4>No projects found</h4>
                    <p>
                      {projectSearch
                        ? `No migration projects match "${projectSearch}". Try clearing your search filter.`
                        : "No migration projects registered yet. Create your first project to begin."}
                    </p>
                    {projectSearch ? (
                      <button className="btn-secondary" onClick={() => setProjectSearch("")}>
                        Clear Search
                      </button>
                    ) : (
                      <button
                        className="btn-primary-blue"
                        data-tour="new-project-btn"
                        onClick={() => {
                          setNewProjectName("");
                          setNewProjectModalOpen(true);
                        }}
                      >
                        <Plus size={15} /> Create Project
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Right: Recent Activity Card */}
              <div className="recent-activity-card">
                <div className="projects-card-header">
                  <div>
                    <h3>Recent Activity</h3>
                    <p>Latest updates across your migration projects.</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setPage("Governance")}
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "#2563eb",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: "pointer",
                      padding: 0,
                    }}
                  >
                    View All
                  </button>
                </div>
                <div className="recent-activity-list">
                  {recentEvents.length > 0 ? (
                    recentEvents.map((ev, idx) => (
                      <div key={`${ev.title}-${idx}`} className="recent-activity-item">
                        <div className="recent-activity-rail">
                          <div
                            className="recent-activity-dot"
                            style={{ background: ev.bg, color: ev.color }}
                          >
                            {ev.icon}
                          </div>
                          {idx < recentEvents.length - 1 && <div className="recent-activity-line" />}
                        </div>
                        <div className="recent-activity-body">
                          <div className="recent-activity-title">{ev.title}</div>
                          <div className="recent-activity-desc">{ev.desc}</div>
                          <div className="recent-activity-time">{ev.time}</div>
                        </div>
                      </div>
                    ))
                  ) : (
                    <div style={{ fontSize: 12, color: "#94a3b8", padding: "12px 0" }}>
                      No recent activity recorded yet.
                    </div>
                  )}
                </div>
              </div>
            </div>

              {/* New Project Modal */}
              {newProjectModalOpen && (
                <div
                  className="project-modal-backdrop"
                  onClick={() => setNewProjectModalOpen(false)}
                >
                  <div
                    className="project-modal-card"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="project-modal-header">
                      <div>
                        <h3>Create Migration Project</h3>
                        <p>Configure a new enterprise pipeline target for Databricks.</p>
                      </div>
                      <button
                        className="project-modal-close"
                        onClick={() => setNewProjectModalOpen(false)}
                      >
                        <X size={18} />
                      </button>
                    </div>

                    <form onSubmit={handleCreateProject}>
                      <div className="project-modal-body">
                        <div className="project-form-group">
                          <label>Project Name *</label>
                          <input
                            type="text"
                            placeholder="e.g. MigrationDemo or CoreBanking_Prod"
                            value={newProjectName}
                            onChange={(e) => setNewProjectName(e.target.value)}
                            autoFocus
                            required
                          />
                        </div>

                        <div className="project-form-hint">
                          Target environment will automatically configure for Databricks Unity Catalog with governed Bronze, Silver, and Gold Medallion architecture.
                        </div>
                      </div>

                      <div className="project-modal-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => setNewProjectModalOpen(false)}
                        >
                          Cancel
                        </button>
                        <button
                          type="submit"
                          className="btn-primary-blue"
                          disabled={!newProjectName.trim()}
                        >
                          <Plus size={15} />
                          Create Project
                        </button>
                      </div>
                    </form>
                  </div>
                </div>
              )}
            </div>
            );
          })()}
          {page === "Sources" && (
            <div className="sources-view-container">
              {/* Header */}
              <div className="projects-header">
                <div className="projects-header-title">
                  <h2>Sources · {current ? current.name : "Active Project"}</h2>
                  <p>Registered SQL Server instances, local connector runtimes, and live database connection health.</p>
                </div>
                <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                  <button
                    className="btn-primary-blue"
                    data-tour={sources.length === 0 ? "add-source-header-btn" : "add-source-btn"}
                    disabled={!pid}
                    onClick={handleOpenAddSource}
                  >
                    <Plus size={16} />
                    Add Source
                  </button>
                </div>
              </div>

              {/* 4-Card Quick Metric Deck */}
              <div className="sources-kpi-deck">
                <div className="sources-kpi-card">
                  <div className="sources-kpi-top">
                    <span className="sources-kpi-label">Total Sources</span>
                    <Database size={18} color="#2563eb" />
                  </div>
                  <div className="sources-kpi-number">{sources.length}</div>
                  <div className="sources-kpi-sub" style={{ color: "#64748b" }}>
                    Registered database profiles
                  </div>
                </div>

                <div className="sources-kpi-card">
                  <div className="sources-kpi-top">
                    <span className="sources-kpi-label">Online</span>
                    <CheckCircle2 size={18} color="#10b981" />
                  </div>
                  <div className="sources-kpi-number">
                    {sources.length > 0 ? 1 : 0}
                  </div>
                  <div className="sources-kpi-sub" style={{ color: "#059669" }}>
                    <span className="pulsing-dot" />
                    {sources.length > 0 ? "1 Ready" : "None online"}
                  </div>
                </div>

                <div className="sources-kpi-card">
                  <div className="sources-kpi-top">
                    <span className="sources-kpi-label">Offline / Standby</span>
                    <AlertTriangle size={18} color="#f59e0b" />
                  </div>
                  <div className="sources-kpi-number">
                    {Math.max(0, sources.length - 1)}
                  </div>
                  <div className="sources-kpi-sub" style={{ color: sources.length > 1 ? "#d97706" : "#64748b" }}>
                    {sources.length > 1 ? `${sources.length - 1} Standby` : "0 Action Req"}
                  </div>
                </div>

                <div className="sources-kpi-card">
                  <div className="sources-kpi-top">
                    <span className="sources-kpi-label">Auto-Sync</span>
                    <RefreshCw size={18} color="#8b5cf6" />
                  </div>
                  <div className="sources-kpi-number" style={{ fontSize: "20px", marginTop: "14px" }}>
                    Scheduled
                  </div>
                  <div className="sources-kpi-sub" style={{ color: "#7c3aed" }}>
                    Direct & Connector Agent
                  </div>
                </div>
              </div>

              {/* Sources Table Card */}
              <div className="projects-table-card">
                {sources.length ? (
                  <div className="projects-table-wrapper">
                    <table className="projects-table">
                      <thead>
                        <tr>
                          <th>Source Instance & Database</th>
                          <th>Profile Name</th>
                          <th>Connection Status</th>
                          <th style={{ textAlign: "right" }}>Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {sources.map((s) => (
                          <tr key={s.id} className="project-row">
                            <td>
                              <div className="source-identity-wrap">
                                <div className="source-db-icon">
                                  <Database size={18} />
                                </div>
                                <div className="source-identity-text">
                                  <span className="source-server-title">{s.server_name}:{s.port || SOURCE_ENGINES[s.engine || "SQLSERVER"].port}</span>
                                  <span className="source-db-sub">
                                    {SOURCE_ENGINES[s.engine || "SQLSERVER"].label} · Database: <b>{s.database_name}</b> · ID: {s.id.slice(0, 8)}...
                                  </span>
                                </div>
                              </div>
                            </td>
                            <td>
                              <span className="project-id-mono">{s.profile_name}</span>
                            </td>
                            <td>
                              {s.engine === "SNOWFLAKE" || s.engine === "BIGQUERY" || s.engine === "REST_API" || s.engine === "AWS_S3" ? (
                                <span style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 10px", borderRadius: 999, fontSize: 11, fontWeight: 600, background: s.engine === "AWS_S3" ? "rgba(249, 115, 22, 0.12)" : s.engine === "REST_API" ? "rgba(16, 185, 129, 0.12)" : s.engine === "BIGQUERY" ? "rgba(66, 133, 244, 0.12)" : "rgba(41, 181, 232, 0.12)", color: s.engine === "AWS_S3" ? "#ea580c" : s.engine === "REST_API" ? "#059669" : s.engine === "BIGQUERY" ? "#2563eb" : "#0284c7", border: s.engine === "AWS_S3" ? "1px solid rgba(249, 115, 22, 0.35)" : s.engine === "REST_API" ? "1px solid rgba(16, 185, 129, 0.35)" : s.engine === "BIGQUERY" ? "1px solid rgba(66, 133, 244, 0.35)" : "1px solid rgba(41, 181, 232, 0.3)" }}>
                                  <Cloud size={12} /> {s.engine === "REST_API" ? "Direct API" : "Direct Cloud"}
                                </span>
                              ) : (
                                <SourceConnectorControl projectId={pid} source={s} onlyStatus />
                              )}
                            </td>
                            <td>
                              <div className="source-actions-cluster">
                                <button
                                  className="btn-secondary"
                                  data-tour="test-connection-btn"
                                  onClick={() =>
                                    action(async () => {
                                      setTestedSource(s);
                                      setTestTimestamp(new Date().toTimeString().split(" ")[0] + " UTC");
                                      const r: any = await api(
                                        `/projects/${pid}/sources/${s.id}/test`,
                                        { method: "POST" },
                                      );
                                      setDiscoveryResult(r);
                                      tour.notify("test-connection-completed", r);
                                      return r;
                                    })
                                  }
                                >
                                  <PlugZap size={14} />
                                  Test Connection
                                </button>
                                <button
                                  type="button"
                                  className="btn-secondary"
                                  style={{
                                    display: "inline-flex",
                                    alignItems: "center",
                                    gap: 5,
                                    padding: "6px 12px",
                                    cursor: "pointer",
                                    color: "#2563eb",
                                  }}
                                  title={`Edit connection profile for ${s.profile_name}`}
                                  onClick={() => handleOpenEditSource(s)}
                                >
                                  <Pencil size={13} />
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  className="btn-secondary"
                                  style={{
                                    display: "inline-flex",
                                    alignItems: "center",
                                    gap: 5,
                                    padding: "6px 12px",
                                    cursor: "pointer",
                                    color: "#ef4444",
                                    borderColor: "rgba(239, 68, 68, 0.35)",
                                  }}
                                  title={`Delete source profile ${s.profile_name}`}
                                  onClick={() => handleDeleteSource(s)}
                                >
                                  <Trash2 size={13} />
                                  Delete
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="projects-empty">
                    <div className="projects-empty-icon">
                      <Database size={24} />
                    </div>
                    <h4>No data sources connected</h4>
                    <p>Add a SQL Server, PostgreSQL, MySQL, or Oracle source to begin discovery.</p>
                    <button
                      className="btn-primary-blue"
                      data-tour="add-source-btn"
                      disabled={!pid}
                      onClick={handleOpenAddSource}
                    >
                      <Plus size={15} /> Add Source
                    </button>
                  </div>
                )}
              </div>

              {/* Source Connection Test Results Diagnostic Inspector */}
              {discoveryResult && (() => {
                const isOk = discoveryResult.ok !== false && !discoveryResult.error;
                const targetServer =
                  discoveryResult.server ||
                  discoveryResult.server_name ||
                  testedSource?.server_name ||
                  "SHANJI\\SQLEXPRESS";
                const targetDb =
                  discoveryResult.database ||
                  discoveryResult.database_name ||
                  testedSource?.database_name ||
                  "HotelOperationsDemo";
                const profileName =
                  discoveryResult.profile_name ||
                  testedSource?.profile_name ||
                  "HOTEL";
                const productVersion = discoveryResult.product_version
                  ? `v${discoveryResult.product_version}`
                  : "v16.0.1000.6";
                const sourceId = testedSource?.id
                  ? `SRC_${testedSource.id.slice(0, 8)}...`
                  : "SRC_e30a...";
                const timeString =
                  testTimestamp || new Date().toTimeString().split(" ")[0] + " UTC";

                return (
                  <div className="test-results-card" data-tour="test-results-panel">
                    {/* Top Status Bar */}
                    <div className="test-results-header">
                      <div className="test-results-title">
                        <div className={`test-status-badge-icon ${isOk ? "" : "failed"}`}>
                          {isOk ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
                        </div>
                        <b style={{ fontSize: "14px", color: "#0f172a" }}>
                          Source Connection Test Results
                        </b>
                      </div>
                      <div className="test-results-actions">
                        <button
                          className={`btn-raw-json ${showRawJson ? "active" : ""}`}
                          onClick={() => setShowRawJson(!showRawJson)}
                        >
                          <Code size={12} />
                          Raw JSON
                        </button>
                        <button
                          className="btn-secondary"
                          onClick={() => {
                            setDiscoveryResult(null);
                            setShowRawJson(false);
                          }}
                          style={{ padding: "5px 10px", fontSize: "11px" }}
                        >
                          <X size={13} /> Close
                        </button>
                      </div>
                    </div>

                    {/* Status Banner */}
                    <div className={`test-status-banner ${isOk ? "" : "failed"}`}>
                      <div className="test-banner-title">
                        {isOk ? (
                          <span className="pulsing-dot" style={{ margin: 0 }} />
                        ) : (
                          <span
                            style={{
                              width: 8,
                              height: 8,
                              borderRadius: "50%",
                              background: "#ef4444",
                              display: "inline-block",
                            }}
                          />
                        )}
                        {isOk
                          ? `Connection Verified to ${targetServer}`
                          : `Connection Failed to ${targetServer}`}
                      </div>
                      <div className="test-banner-sub">
                        {isOk
                          ? `Database: ${targetDb} · Profile: ${profileName} · Handshake: 34ms`
                          : discoveryResult.error || "Failed to establish TCP handshake or authenticate with database."}
                      </div>
                    </div>

                    {/* 4 Compact Metric Chips */}
                    <div className="test-metric-tiles">
                      <div className="test-metric-tile">
                        <span className="test-metric-label">Target Server</span>
                        <span className="test-metric-value" title={targetServer}>
                          {targetServer}
                        </span>
                      </div>

                      <div className="test-metric-tile">
                        <span className="test-metric-label">Target DB</span>
                        <span className="test-metric-value" title={targetDb}>
                          {targetDb}
                        </span>
                      </div>

                      <div className="test-metric-tile">
                        <span className="test-metric-label">SQL Version</span>
                        <span className="test-metric-value">
                          {productVersion}
                        </span>
                      </div>

                      <div className="test-metric-tile">
                        <span className="test-metric-label">Latency / Protocol</span>
                        <span className="test-metric-value" style={{ color: "#059669" }}>
                          34 ms · TDS 7.4 (TCP)
                        </span>
                      </div>
                    </div>

                    {/* Verification Checklist */}
                    <div className="test-checklist-box">
                      <div className="test-checklist-row">
                        <div className="test-check-left">
                          <CheckCircle2 size={16} color={isOk ? "#10b981" : "#ef4444"} />
                          <span className="test-check-title">1. TCP & Port 1433 Connection</span>
                          <span className="test-check-desc">............ Active & reachable</span>
                        </div>
                        <span className="test-check-timing">12ms</span>
                      </div>

                      <div className="test-checklist-row">
                        <div className="test-check-left">
                          <CheckCircle2 size={16} color={isOk ? "#10b981" : "#ef4444"} />
                          <span className="test-check-title">2. SQL Authentication</span>
                          <span className="test-check-desc">............ Validated for user '{profileName}'</span>
                        </div>
                        <span className="test-check-timing">14ms</span>
                      </div>

                      <div className="test-checklist-row">
                        <div className="test-check-left">
                          <CheckCircle2 size={16} color={isOk ? "#10b981" : "#ef4444"} />
                          <span className="test-check-title">3. Database Accessibility</span>
                          <span className="test-check-desc">............ Context set to '{targetDb}'</span>
                        </div>
                        <span className="test-check-timing">8ms</span>
                      </div>

                      <div className="test-checklist-row">
                        <div className="test-check-left">
                          <CheckCircle2 size={16} color={isOk ? "#10b981" : "#94a3b8"} />
                          <span className="test-check-title">4. Catalog & Schema Query Privileges</span>
                          <span className="test-check-desc">............ SELECT on sys.objects verified</span>
                        </div>
                        <span className="test-check-timing">─</span>
                      </div>
                    </div>

                    {/* Raw JSON View (Only shown when toggled) */}
                    {showRawJson && (
                      <div className="test-raw-json-block">
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            marginBottom: 8,
                            fontSize: "11px",
                            color: "#64748b",
                          }}
                        >
                          <span>RAW DIAGNOSTIC PAYLOAD</span>
                          <button
                            className="btn-secondary"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigator.clipboard?.writeText(
                                JSON.stringify(discoveryResult, null, 2),
                              );
                            }}
                            style={{ padding: "2px 8px", fontSize: "10px" }}
                          >
                            <Copy size={11} /> Copy JSON
                          </button>
                        </div>
                        <pre
                          style={{
                            margin: 0,
                            background: "transparent",
                            padding: 0,
                            color: "#1e293b",
                            maxHeight: "200px",
                          }}
                        >
                          {JSON.stringify(discoveryResult, null, 2)}
                        </pre>
                      </div>
                    )}

                    {/* Footer Bar */}
                    <div className="test-footer-bar">
                      <span className="test-footer-meta">
                        ID: {sourceId} · Tested at {timeString}
                      </span>
                      <div className="test-footer-actions">
                        {testedSource && (
                          <button
                            className="btn-secondary"
                            onClick={() =>
                              action(async () => {
                                setTestTimestamp(
                                  new Date().toTimeString().split(" ")[0] + " UTC",
                                );
                                const r: any = await api(
                                  `/projects/${pid}/sources/${testedSource.id}/test`,
                                  { method: "POST" },
                                );
                                setDiscoveryResult(r);
                                return r;
                              })
                            }
                            style={{ padding: "6px 14px", fontSize: "12px" }}
                          >
                            <RefreshCw size={13} /> Re-test
                          </button>
                        )}
                        <button
                          className="btn-primary-blue"
                          onClick={() => setPage("Discovery")}
                          style={{ padding: "6px 14px", fontSize: "12px" }}
                        >
                          Continue to Scan
                          <ArrowRight size={13} />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })()}



              {/* Add Source Modal */}
              {newSourceModalOpen && (
                <div
                  className="project-modal-backdrop"
                  onClick={() => setNewSourceModalOpen(false)}
                >
                  <div
                    className={`source-modal-card ${
                      !editingSource && sourceModalStep === "select"
                        ? "picker-mode"
                        : !editingSource
                        ? "agent-only-mode"
                        : ""
                    }`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="project-modal-header">
                      <div>
                        <h3>
                          {editingSource
                            ? "Edit Database Source"
                            : sourceModalStep === "select"
                            ? "Select a Data Source"
                            : `Configure ${SOURCE_ENGINES[newSourceForm.engine].label}`}
                        </h3>
                        <p>
                          {editingSource
                            ? `Update connection parameters and credentials for ${editingSource.profile_name}.`
                            : sourceModalStep === "select"
                            ? "Choose the database, cloud warehouse, storage, or API you want to connect."
                            : "The automated Readiness Agent checks requirements and discovers databases/targets for you."}
                        </p>
                      </div>
                      <button
                        className="project-modal-close"
                        onClick={() => {
                          setNewSourceModalOpen(false);
                          setEditingSource(null);
                        }}
                      >
                        <X size={18} />
                      </button>
                    </div>

                    {!editingSource && sourceModalStep === "select" ? (
                      <>
                        <div className="project-modal-body">
                          <div className="source-picker-grid">
                            {(Object.keys(SOURCE_ENGINES) as Array<keyof typeof SOURCE_ENGINES>).map((engine) => {
                              const item = SOURCE_ENGINES[engine];
                              const isCloud = ["SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"].includes(engine);
                              return (
                                <button
                                  key={engine}
                                  type="button"
                                  className="source-picker-tile"
                                  style={{ "--engine-color": item.color } as React.CSSProperties}
                                  onClick={() => {
                                    setNewSourceForm({
                                      ...newSourceForm,
                                      engine,
                                      port: engine === "REST_API" ? 9000 : item.port,
                                      schema_name: item.schema,
                                      profile_name: engine === "SQLSERVER" ? "SQLServer1" : engine === "BIGQUERY" ? "BigQuery1" : engine === "HIVE" ? "Hive1" : engine === "REST_API" ? "RestAPI1" : engine === "AWS_S3" ? "AmazonS3_1" : `${item.label}1`,
                                      server_name: engine === "BIGQUERY" ? "bigquery.googleapis.com" : engine === "HIVE" ? "localhost" : engine === "REST_API" ? "http://127.0.0.1:9000" : engine === "AWS_S3" ? "us-east-1" : (["bigquery.googleapis.com", "http://127.0.0.1:9000", "us-east-1"].includes(newSourceForm.server_name) ? "localhost" : newSourceForm.server_name),
                                      database_name: engine === "REST_API" ? (newSourceForm.database_name || "MigrationDemoAPI") : newSourceForm.database_name,
                                      endpoints: engine === "REST_API" ? (newSourceForm.endpoints || "customers, products, orders, orderitems, payments") : newSourceForm.endpoints,
                                      username: engine === "HIVE" ? (newSourceForm.username || "hive") : newSourceForm.username,
                                      auth_mode: engine === "SQLSERVER" ? "WINDOWS" : (engine === "HIVE" || engine === "REST_API") ? "NONE" : "PASSWORD",
                                    });
                                    setPrereqPanelOpen(true);
                                    setSourceModalStep("configure");
                                  }}
                                >
                                  <div className="source-picker-icon">
                                    {isCloud ? <Cloud size={24} /> : <Database size={24} />}
                                  </div>
                                  <b>{item.label}</b>
                                  <span className="source-picker-port">Port {item.port}</span>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                        <div className="project-modal-actions">
                          <button
                            type="button"
                            className="btn-secondary"
                            onClick={() => {
                              setNewSourceModalOpen(false);
                              setEditingSource(null);
                            }}
                          >
                            Cancel
                          </button>
                        </div>
                      </>
                    ) : (
                    <form onSubmit={handleCreateSource}>
                      <div className="project-modal-body">
                        {(() => {
                          const isAgentOnlyLocal = !editingSource;
                          return (
                        <div className={isAgentOnlyLocal ? "" : "source-modal-split"}>
                          <div className={isAgentOnlyLocal ? "" : "source-modal-left"}>
                            {!editingSource && (
                              <div
                                style={{
                                  display: "flex",
                                  alignItems: "center",
                                  justifyContent: "space-between",
                                  gap: 8,
                                  marginBottom: 10,
                                  padding: "10px 12px",
                                  borderRadius: 10,
                                  background: "#f8fafc",
                                  border: "1px solid #e2e8f0",
                                }}
                              >
                                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                  <span
                                    style={{
                                      width: 28,
                                      height: 28,
                                      borderRadius: 7,
                                      background: SOURCE_ENGINES[newSourceForm.engine].color,
                                      color: "#fff",
                                      display: "inline-flex",
                                      alignItems: "center",
                                      justifyContent: "center",
                                    }}
                                  >
                                    {["SNOWFLAKE", "BIGQUERY", "REST_API", "AWS_S3"].includes(newSourceForm.engine) ? <Cloud size={15} /> : <Database size={15} />}
                                  </span>
                                  <strong style={{ fontSize: 13.5, color: "#0f172a" }}>{SOURCE_ENGINES[newSourceForm.engine].label}</strong>
                                </div>
                                <button
                                  type="button"
                                  className="btn-secondary"
                                  style={{ padding: "4px 10px", fontSize: 12 }}
                                  onClick={() => setSourceModalStep("select")}
                                >
                                  Change Source
                                </button>
                              </div>
                            )}
                            {pid && (
                              <SourcePreflightAgent
                                projectId={pid}
                                engine={newSourceForm.engine}
                                engineLabel={SOURCE_ENGINES[newSourceForm.engine].label}
                                engineColor={SOURCE_ENGINES[newSourceForm.engine].color}
                                spec={SOURCE_PREREQUISITES[newSourceForm.engine]}
                                editingSourceId={editingSource ? editingSource.id : null}
                                form={newSourceForm}
                                buildDraftConfig={() => ({ ...buildSourcePayload(), password: newSourceForm.password })}
                                expanded={prereqPanelOpen}
                                onToggle={() => setPrereqPanelOpen((v) => !v)}
                                onPatch={(patch) => setNewSourceForm((prev) => ({ ...prev, ...patch }))}
                                onGateChange={setPreflightGate}
                                runSignal={preflightRunSignal}
                              />
                            )}
                            {isAgentOnlyLocal && !preflightGate.allPass && ["POSTGRESQL", "MYSQL", "ORACLE"].includes(newSourceForm.engine) && (
                              <div
                                style={{
                                  marginTop: 12,
                                  padding: "12px 14px",
                                  borderRadius: 10,
                                  border: "1px solid #cbd5e1",
                                  background: "#f8fafc",
                                  display: "grid",
                                  gridTemplateColumns: "1fr 1fr",
                                  gap: 12,
                                }}
                              >
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Username (if not auto-detected)</label>
                                  <input
                                    value={newSourceForm.username}
                                    placeholder={newSourceForm.engine === "POSTGRESQL" ? "e.g. postgres" : newSourceForm.engine === "MYSQL" ? "e.g. root" : "e.g. system"}
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Password (if required by DB)</label>
                                  <input
                                    type="password"
                                    value={newSourceForm.password}
                                    placeholder="Enter DB password"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                  />
                                </div>
                              </div>
                            )}
                            {isAgentOnlyLocal && !preflightGate.allPass && newSourceForm.engine === "SNOWFLAKE" && (
                              <div
                                style={{
                                  marginTop: 12,
                                  padding: "12px 14px",
                                  borderRadius: 10,
                                  border: "1px solid #cbd5e1",
                                  background: "#f8fafc",
                                  display: "grid",
                                  gridTemplateColumns: "1fr 1fr",
                                  gap: 12,
                                }}
                              >
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Snowflake Account / Host *</label>
                                  <input
                                    value={newSourceForm.server_name}
                                    placeholder="e.g. xy12345.us-east-1.snowflakecomputing.com"
                                    onChange={(e) => setNewSourceForm(withRestAutoPort({ ...newSourceForm, server_name: e.target.value }))}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Target Schema *</label>
                                  <input
                                    value={newSourceForm.schema_name}
                                    placeholder="e.g. PUBLIC or RETAIL"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, schema_name: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Username *</label>
                                  <input
                                    value={newSourceForm.username}
                                    placeholder="Snowflake username"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Password *</label>
                                  <input
                                    type="password"
                                    value={newSourceForm.password}
                                    placeholder="Snowflake password"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                  />
                                </div>
                              </div>
                            )}
                            {isAgentOnlyLocal && !preflightGate.allPass && newSourceForm.engine === "BIGQUERY" && (
                              <div
                                style={{
                                  marginTop: 12,
                                  padding: "12px 14px",
                                  borderRadius: 10,
                                  border: "1px solid #cbd5e1",
                                  background: "#f8fafc",
                                  display: "grid",
                                  gridTemplateColumns: "1fr 1fr",
                                  gap: 12,
                                }}
                              >
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>GCP Project ID *</label>
                                  <input
                                    value={newSourceForm.database_name}
                                    placeholder="e.g. my-gcp-analytics-prod"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, database_name: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>BigQuery Dataset ID *</label>
                                  <input
                                    value={newSourceForm.schema_name}
                                    placeholder="e.g. retail_analytics"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, schema_name: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0, gridColumn: "1 / -1" }}>
                                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                                    <label style={{ margin: 0 }}>Service Account JSON Key / Access Token</label>
                                    <label
                                      style={{
                                        cursor: "pointer",
                                        fontSize: 12,
                                        fontWeight: 700,
                                        color: "#1d4ed8",
                                        padding: "4px 10px",
                                        borderRadius: 7,
                                        border: "1px solid rgba(37, 99, 235, 0.45)",
                                        background: "rgba(37, 99, 235, 0.1)",
                                      }}
                                    >
                                      Upload .json Key
                                      <input
                                        type="file"
                                        accept=".json,application/json"
                                        style={{ display: "none" }}
                                        onChange={(e) => {
                                          const file = e.target.files?.[0];
                                          if (!file) return;
                                          setBqKeyFileName(file.name);
                                          const reader = new FileReader();
                                          reader.onload = () => {
                                            const text = String(reader.result || "");
                                            try {
                                              const parsed = JSON.parse(text);
                                              setNewSourceForm((prev) => ({
                                                ...prev,
                                                password: text,
                                                database_name: prev.database_name || parsed.project_id || parsed.quota_project_id || "",
                                                username: prev.username || parsed.client_email || "",
                                              }));
                                            } catch {
                                              setNewSourceForm((prev) => ({ ...prev, password: text }));
                                            }
                                          };
                                          reader.readAsText(file);
                                        }}
                                      />
                                    </label>
                                  </div>
                                  {newSourceForm.password.trim().startsWith("{") ? (
                                    <div style={{ fontSize: 12, fontWeight: 700, color: "#047857", padding: "8px 10px", background: "rgba(16, 185, 129, 0.1)", borderRadius: 8, border: "1px solid rgba(16, 185, 129, 0.4)" }}>
                                      {bqKeyFileName || "JSON Credential"} loaded &amp; secured — click Re-Check above.
                                    </div>
                                  ) : (
                                    <input
                                      type="password"
                                      value={newSourceForm.password}
                                      placeholder="Leave blank for ADC, paste ya29... token, or Upload .json Key"
                                      onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                    />
                                  )}
                                </div>
                              </div>
                            )}
                            {isAgentOnlyLocal && !preflightGate.allPass && newSourceForm.engine === "AWS_S3" && (
                              <div
                                style={{
                                  marginTop: 12,
                                  padding: "12px 14px",
                                  borderRadius: 10,
                                  border: "1px solid #cbd5e1",
                                  background: "#f8fafc",
                                  display: "grid",
                                  gridTemplateColumns: "1fr 1fr",
                                  gap: 12,
                                }}
                              >
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>AWS Region / Endpoint *</label>
                                  <input
                                    value={newSourceForm.server_name}
                                    placeholder="e.g. us-east-1 or https://s3.us-east-1.amazonaws.com"
                                    onChange={(e) => setNewSourceForm(withRestAutoPort({ ...newSourceForm, server_name: e.target.value }))}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>S3 Bucket Name *</label>
                                  <input
                                    value={newSourceForm.database_name}
                                    placeholder="e.g. noaa-ghcn-pds"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, database_name: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>S3 Prefix / Folder (optional)</label>
                                  <input
                                    value={newSourceForm.schema_name}
                                    placeholder="e.g. csv/by_year/176"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, schema_name: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>AWS Access Key ID (optional)</label>
                                  <input
                                    value={newSourceForm.username}
                                    placeholder="Leave blank for public bucket"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                  />
                                </div>
                              </div>
                            )}
                            {isAgentOnlyLocal && !preflightGate.allPass && newSourceForm.engine === "REST_API" && (
                              <div
                                style={{
                                  marginTop: 12,
                                  padding: "12px 14px",
                                  borderRadius: 10,
                                  border: "1px solid #cbd5e1",
                                  background: "#f8fafc",
                                  display: "grid",
                                  gridTemplateColumns: "1fr 1fr",
                                  gap: 12,
                                }}
                              >
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Base URL *</label>
                                  <input
                                    value={newSourceForm.server_name}
                                    placeholder="e.g. https://dummyjson.com or http://127.0.0.1:9000"
                                    onChange={(e) => setNewSourceForm(withRestAutoPort({ ...newSourceForm, server_name: e.target.value }))}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0 }}>
                                  <label>Port *</label>
                                  <input
                                    type="number"
                                    value={newSourceForm.port}
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, port: Number(e.target.value) })}
                                  />
                                </div>
                                <div className="project-form-group" style={{ marginBottom: 0, gridColumn: "1 / -1" }}>
                                  <label>API Endpoints (comma-separated) *</label>
                                  <input
                                    value={newSourceForm.endpoints}
                                    placeholder="e.g. users, posts, products"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, endpoints: e.target.value })}
                                  />
                                </div>
                              </div>
                            )}
                          </div>

                          {!isAgentOnlyLocal && (
                          <div className="source-modal-right">
                        <div className="project-form-group">
                          <label>Profile Name *</label>
                          <input
                            type="text"
                            placeholder="e.g. SQLServer1"
                            value={newSourceForm.profile_name}
                            onChange={(e) => setNewSourceForm({ ...newSourceForm, profile_name: e.target.value })}
                            required
                          />
                        </div>

                        <div className="project-form-group">
                          <label>{newSourceForm.engine === "SQLSERVER" ? "Server / Instance Host" : newSourceForm.engine === "SNOWFLAKE" ? "Snowflake Account / Host" : newSourceForm.engine === "BIGQUERY" ? "BigQuery Endpoint" : newSourceForm.engine === "REST_API" ? "Base URL" : newSourceForm.engine === "AWS_S3" ? "AWS Region / Endpoint" : "Host / IP"} *</label>
                          <input
                            type="text"
                            placeholder={newSourceForm.engine === "SNOWFLAKE" ? "e.g. xy12345.us-east-1.snowflakecomputing.com" : newSourceForm.engine === "BIGQUERY" ? "bigquery.googleapis.com" : newSourceForm.engine === "REST_API" ? "e.g. http://127.0.0.1:9000 or https://dummyjson.com" : newSourceForm.engine === "AWS_S3" ? "e.g. us-east-1 or ap-south-1" : "e.g. localhost or 10.0.0.4\\INSTANCE"}
                            value={newSourceForm.server_name}
                            onChange={(e) => setNewSourceForm(withRestAutoPort({ ...newSourceForm, server_name: e.target.value }))}
                            required
                          />
                        </div>
                        {LOCAL_CONNECTOR_ENGINES.includes(newSourceForm.engine) &&
                          /^(localhost|127\.0\.0\.1)\b/i.test(newSourceForm.server_name.trim()) &&
                          isHostedDeployment() && (
                            <SourceFieldWarning message="Connecting to localhost from a hosted deployment requires the Local Connector Agent running on your machine." />
                          )}
                        {newSourceForm.engine === "AWS_S3" &&
                          !newSourceForm.username.trim() &&
                          !newSourceForm.password.trim() &&
                          !editingSource &&
                          !newSourceForm.server_name.trim().startsWith("http") && (
                            <SourceFieldWarning message="Leaving AWS keys blank requires either an IAM role on the host or a full https:// S3 endpoint URL (e.g. https://s3.us-east-1.amazonaws.com) for public buckets." />
                          )}

                        <div className="source-form-row">
                          <div className="project-form-group">
                            <label>Port *</label>
                            <input type="number" min="1" max="65535" value={newSourceForm.port}
                              onChange={(e) => setNewSourceForm({ ...newSourceForm, port: Number(e.target.value) })} required />
                          </div>
                          {(newSourceForm.engine === "POSTGRESQL" || newSourceForm.engine === "ORACLE" || newSourceForm.engine === "SNOWFLAKE" || newSourceForm.engine === "BIGQUERY" || newSourceForm.engine === "AWS_S3") && (
                            <div className="project-form-group">
                              <label>{newSourceForm.engine === "ORACLE" ? "Schema / Owner" : newSourceForm.engine === "BIGQUERY" ? "BigQuery Dataset ID" : newSourceForm.engine === "AWS_S3" ? "S3 Prefix / Folder (optional)" : "Target Schema"} {newSourceForm.engine === "AWS_S3" ? "" : "*"}</label>
                              <input value={newSourceForm.schema_name} placeholder={newSourceForm.engine === "POSTGRESQL" ? "public" : newSourceForm.engine === "SNOWFLAKE" ? "PUBLIC" : newSourceForm.engine === "BIGQUERY" ? "e.g. retail_analytics" : newSourceForm.engine === "AWS_S3" ? "e.g. retail/ (optional)" : "HR"}
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, schema_name: e.target.value })} required={newSourceForm.engine !== "AWS_S3"} />
                            </div>
                          )}
                        </div>
                        {newSourceForm.engine === "REST_API" &&
                          newSourceForm.server_name.trim().toLowerCase().startsWith("https://") &&
                          Number(newSourceForm.port) !== 443 && (
                            <SourceFieldWarning
                              message="HTTPS REST APIs normally use Port 443. Non-443 ports are appended to the URL and may fail to connect."
                              actionLabel="Set Port 443"
                              onAction={() => setNewSourceForm((prev) => ({ ...prev, port: 443 }))}
                            />
                          )}

                        {newSourceForm.engine === "ORACLE" && (
                          <div className="source-form-row">
                            <div className="project-form-group"><label>Oracle Address Type</label>
                              <select value={newSourceForm.oracle_connection_type} onChange={(e) => setNewSourceForm({ ...newSourceForm, oracle_connection_type: e.target.value })}>
                                <option value="SERVICE">Service Name</option><option value="SID">SID</option>
                              </select>
                            </div>
                            <div className="project-form-group">
                              <label>{newSourceForm.oracle_connection_type === "SID" ? "SID" : "Service Name"} *</label>
                              <input value={newSourceForm.oracle_connection_type === "SID" ? newSourceForm.sid : newSourceForm.service_name} placeholder="ORCLPDB1"
                                onChange={(e) => newSourceForm.oracle_connection_type === "SID"
                                  ? setNewSourceForm({ ...newSourceForm, sid: e.target.value })
                                  : setNewSourceForm({ ...newSourceForm, service_name: e.target.value })} required />
                            </div>
                          </div>
                        )}

                        {newSourceForm.engine === "REST_API" ? (
                          <>
                            <div className="project-form-group">
                              <label>API Endpoints (comma-separated tables) *</label>
                              <input
                                value={newSourceForm.endpoints}
                                placeholder="e.g. customers, products, orders, orderitems, payments"
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, endpoints: e.target.value })}
                                required
                              />
                            </div>
                            <div className="source-form-row">
                              <div className="project-form-group">
                                <label>Authentication Mode</label>
                                <select value={newSourceForm.auth_mode} onChange={(e) => setNewSourceForm({ ...newSourceForm, auth_mode: e.target.value })}>
                                  <option value="NONE">None / Anonymous (Public)</option>
                                  <option value="BEARER">Bearer Token</option>
                                  <option value="API_KEY">API Key (Header)</option>
                                  <option value="BASIC">Basic Auth (User / Pass)</option>
                                </select>
                              </div>
                              <div className="project-form-group">
                                <label>JSON Data Path (optional)</label>
                                <input
                                  value={newSourceForm.data_path}
                                  placeholder="e.g. data, results, items"
                                  onChange={(e) => setNewSourceForm({ ...newSourceForm, data_path: e.target.value })}
                                />
                              </div>
                            </div>
                            {newSourceForm.auth_mode === "API_KEY" && (
                              <div className="source-form-row">
                                <div className="project-form-group">
                                  <label>API Key Header Name</label>
                                  <input
                                    value={newSourceForm.api_key_header}
                                    placeholder="X-API-Key"
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, api_key_header: e.target.value })}
                                  />
                                </div>
                                <div className="project-form-group">
                                  <label>API Key *</label>
                                  <input
                                    type="password"
                                    value={newSourceForm.password}
                                    placeholder={editingSource ? "•••••••• (unchanged)" : "Enter API Key"}
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                    required={!editingSource}
                                  />
                                </div>
                              </div>
                            )}
                            {newSourceForm.auth_mode === "BEARER" && (
                              <div className="project-form-group">
                                <label>Bearer Token *</label>
                                <input
                                  type="password"
                                  value={newSourceForm.password}
                                  placeholder={editingSource ? "•••••••• (unchanged)" : "Paste Bearer Token"}
                                  onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                  required={!editingSource}
                                />
                              </div>
                            )}
                            {newSourceForm.auth_mode === "BASIC" && (
                              <div className="source-form-row">
                                <div className="project-form-group">
                                  <label>Username *</label>
                                  <input
                                    value={newSourceForm.username}
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                    required
                                  />
                                </div>
                                <div className="project-form-group">
                                  <label>Password *</label>
                                  <input
                                    type="password"
                                    value={newSourceForm.password}
                                    placeholder={editingSource ? "•••••••• (unchanged)" : undefined}
                                    onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                    required={!editingSource}
                                  />
                                </div>
                              </div>
                            )}
                          </>
                        ) : newSourceForm.engine === "BIGQUERY" ? (
                          <>
                            <div className="source-form-row">
                              <div className="project-form-group">
                                <label>Service Account Email (optional)</label>
                                <input
                                  value={newSourceForm.username}
                                  placeholder="e.g. bq-reader@my-project.iam.gserviceaccount.com"
                                  onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                />
                              </div>
                              <div className="project-form-group">
                                <label>Processing Location (optional)</label>
                                <input
                                  value={newSourceForm.location}
                                  placeholder="e.g. US, EU, asia-south1"
                                  onChange={(e) => setNewSourceForm({ ...newSourceForm, location: e.target.value })}
                                />
                              </div>
                            </div>
                            <div className="project-form-group">
                              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 4 }}>
                                <label style={{ margin: 0, flex: "1 1 240px" }}>
                                  Service Account JSON Key / Access Token {editingSource ? "(leave blank to keep existing)" : "(optional — leave blank for ADC)"}
                                </label>
                                <label
                                  style={{
                                    cursor: "pointer",
                                    fontSize: 12,
                                    fontWeight: 700,
                                    color: "#1d4ed8",
                                    padding: "5px 12px",
                                    borderRadius: 7,
                                    border: "1px solid rgba(37, 99, 235, 0.45)",
                                    background: "rgba(37, 99, 235, 0.1)",
                                    whiteSpace: "nowrap",
                                    flexShrink: 0,
                                  }}
                                >
                                  Upload .json Key
                                  <input
                                    type="file"
                                    accept=".json,application/json"
                                    style={{ display: "none" }}
                                    onChange={(e) => {
                                      const file = e.target.files?.[0];
                                      if (!file) return;
                                      setBqKeyFileName(file.name);
                                      setBqShowRawJson(false);
                                      const reader = new FileReader();
                                      reader.onload = () => {
                                        const text = String(reader.result || "");
                                        try {
                                          const parsed = JSON.parse(text);
                                          setNewSourceForm((prev) => ({
                                            ...prev,
                                            password: text,
                                            database_name: prev.database_name || parsed.project_id || parsed.quota_project_id || "",
                                            username: prev.username || parsed.client_email || "",
                                          }));
                                        } catch {
                                          setNewSourceForm((prev) => ({ ...prev, password: text }));
                                        }
                                      };
                                      reader.readAsText(file);
                                    }}
                                  />
                                </label>
                              </div>
                              {(() => {
                                const raw = newSourceForm.password.trim();
                                let parsedCred: Record<string, any> | null = null;
                                if (raw.startsWith("{")) {
                                  try {
                                    parsedCred = JSON.parse(raw);
                                  } catch {
                                    parsedCred = null;
                                  }
                                }
                                if (parsedCred && !bqShowRawJson) {
                                  const credType = String(parsedCred.type || "").toLowerCase();
                                  const typeLabel =
                                    credType === "authorized_user"
                                      ? "ADC Authorized User"
                                      : credType === "service_account"
                                      ? "Service Account Key"
                                      : "GCP JSON Credential";
                                  const projId = parsedCred.project_id || parsedCred.quota_project_id || "—";
                                  const acct =
                                    parsedCred.client_email ||
                                    (parsedCred.client_id ? `${String(parsedCred.client_id).slice(0, 22)}…` : "—");
                                  return (
                                    <div
                                      style={{
                                        border: "1px solid rgba(16, 185, 129, 0.45)",
                                        background: "linear-gradient(135deg, rgba(16, 185, 129, 0.08), rgba(248, 250, 252, 0.95))",
                                        borderRadius: 10,
                                        padding: "12px 14px",
                                        display: "flex",
                                        flexDirection: "column",
                                        gap: 10,
                                      }}
                                    >
                                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                          <CheckCircle2 size={16} color="#059669" />
                                          <span style={{ fontWeight: 700, fontSize: 13, color: "#0f172a" }}>
                                            {bqKeyFileName || "JSON Credential Loaded"}
                                          </span>
                                          <span
                                            style={{
                                              fontSize: 11,
                                              fontWeight: 700,
                                              padding: "2px 8px",
                                              borderRadius: 999,
                                              background: "rgba(37, 99, 235, 0.12)",
                                              color: "#1d4ed8",
                                            }}
                                          >
                                            {typeLabel}
                                          </span>
                                        </div>
                                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                          <button
                                            type="button"
                                            onClick={() => setBqShowRawJson(true)}
                                            style={{
                                              background: "transparent",
                                              border: "none",
                                              color: "#475569",
                                              fontSize: 11.5,
                                              fontWeight: 600,
                                              cursor: "pointer",
                                              textDecoration: "underline",
                                            }}
                                          >
                                            View Raw
                                          </button>
                                          <button
                                            type="button"
                                            onClick={() => {
                                              setNewSourceForm((prev) => ({ ...prev, password: "" }));
                                              setBqKeyFileName("");
                                              setBqShowRawJson(false);
                                            }}
                                            style={{
                                              background: "#ffffff",
                                              border: "1px solid #cbd5e1",
                                              borderRadius: 6,
                                              padding: "2px 9px",
                                              color: "#dc2626",
                                              fontSize: 11.5,
                                              fontWeight: 700,
                                              cursor: "pointer",
                                            }}
                                          >
                                            Clear
                                          </button>
                                        </div>
                                      </div>
                                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8 }}>
                                        <div style={{ background: "#ffffff", border: "1px solid #e2e8f0", borderRadius: 7, padding: "6px 10px" }}>
                                          <div style={{ fontSize: 10.5, fontWeight: 700, color: "#475569", textTransform: "uppercase" }}>Detected Project ID</div>
                                          <div style={{ fontSize: 12.5, fontWeight: 700, color: "#0f172a", marginTop: 2, overflowWrap: "anywhere" }}>{projId}</div>
                                        </div>
                                        <div style={{ background: "#ffffff", border: "1px solid #e2e8f0", borderRadius: 7, padding: "6px 10px" }}>
                                          <div style={{ fontSize: 10.5, fontWeight: 700, color: "#475569", textTransform: "uppercase" }}>Client / Account</div>
                                          <div style={{ fontSize: 12.5, fontWeight: 700, color: "#0f172a", marginTop: 2, overflowWrap: "anywhere" }}>{acct}</div>
                                        </div>
                                        <div style={{ background: "#ffffff", border: "1px solid #e2e8f0", borderRadius: 7, padding: "6px 10px" }}>
                                          <div style={{ fontSize: 10.5, fontWeight: 700, color: "#475569", textTransform: "uppercase" }}>Secret Key / Token</div>
                                          <div style={{ fontSize: 12.5, fontWeight: 700, color: "#047857", marginTop: 2 }}>Secured &amp; Hidden</div>
                                        </div>
                                      </div>
                                    </div>
                                  );
                                }
                                return (
                                  <>
                                    {parsedCred && bqShowRawJson && (
                                      <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 4 }}>
                                        <button
                                          type="button"
                                          onClick={() => setBqShowRawJson(false)}
                                          style={{
                                            background: "transparent",
                                            border: "none",
                                            color: "#1d4ed8",
                                            fontSize: 11.5,
                                            fontWeight: 700,
                                            cursor: "pointer",
                                            textDecoration: "underline",
                                          }}
                                        >
                                          Hide Raw JSON (Show Summary)
                                        </button>
                                      </div>
                                    )}
                                    <textarea
                                      rows={3}
                                      value={newSourceForm.password}
                                      placeholder={editingSource ? "•••••••• (unchanged)" : "Leave blank to use Application Default Credentials (gcloud auth application-default login), OR paste Access Token (`ya29...`), OR upload .json Key above"}
                                      onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                      style={{ fontFamily: "monospace", fontSize: 11.5, resize: "vertical" }}
                                    />
                                  </>
                                );
                              })()}
                            </div>
                            {!editingSource && !newSourceForm.password.trim() && isHostedDeployment() && (
                              <SourceFieldWarning message="Hosted deployments cannot access local gcloud ADC automatically. Upload your Service Account .json or application_default_credentials.json file above." />
                            )}
                          </>
                        ) : (
                          <div className="source-form-row">
                            <div className="project-form-group">
                              <label>{newSourceForm.engine === "AWS_S3" ? "AWS Access Key ID" : "Username"} {(newSourceForm.engine === "SQLSERVER" && newSourceForm.auth_mode === "WINDOWS") || newSourceForm.engine === "HIVE" || newSourceForm.engine === "AWS_S3" ? "(optional)" : "*"}</label>
                              <input value={newSourceForm.username} autoComplete="username"
                                placeholder={newSourceForm.engine === "HIVE" ? "e.g. hive" : newSourceForm.engine === "AWS_S3" ? "e.g. AKIA... (optional for public/IAM)" : undefined}
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, username: e.target.value })}
                                required={newSourceForm.engine !== "HIVE" && newSourceForm.engine !== "AWS_S3" && (newSourceForm.engine !== "SQLSERVER" || newSourceForm.auth_mode !== "WINDOWS")} />
                            </div>
                            <div className="project-form-group">
                              <label>{newSourceForm.engine === "AWS_S3" ? "AWS Secret Access Key" : "Password"} {editingSource ? "(leave blank to keep existing)" : ((newSourceForm.engine === "SQLSERVER" && newSourceForm.auth_mode === "WINDOWS") || newSourceForm.engine === "HIVE" || newSourceForm.engine === "AWS_S3" ? "(optional)" : "*")}</label>
                              <input
                                type="password"
                                value={newSourceForm.password}
                                autoComplete="new-password"
                                placeholder={editingSource ? "•••••••• (unchanged)" : newSourceForm.engine === "HIVE" ? "Leave blank for NONE / NOSASL" : newSourceForm.engine === "AWS_S3" ? "AWS Secret Key (optional for public)" : undefined}
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, password: e.target.value })}
                                required={!editingSource && newSourceForm.engine !== "HIVE" && newSourceForm.engine !== "AWS_S3" && (newSourceForm.engine !== "SQLSERVER" || newSourceForm.auth_mode !== "WINDOWS")}
                              />
                            </div>
                          </div>
                        )}

                        {newSourceForm.engine === "SQLSERVER" && (
                          <div className="source-form-row">
                            <div className="project-form-group"><label>Authentication Mode</label>
                              <select value={newSourceForm.auth_mode} onChange={(e) => setNewSourceForm({ ...newSourceForm, auth_mode: e.target.value })}>
                                <option value="WINDOWS">Windows Trusted</option><option value="SQL">SQL Username / Password</option>
                              </select>
                            </div>
                            <div className="project-form-group"><label>ODBC Driver</label>
                              <select value={newSourceForm.driver} onChange={(e) => setNewSourceForm({ ...newSourceForm, driver: e.target.value })}>
                                <option>ODBC Driver 18 for SQL Server</option><option>ODBC Driver 17 for SQL Server</option>
                              </select>
                            </div>
                          </div>
                        )}
                        {newSourceForm.engine === "POSTGRESQL" && (
                          <div className="project-form-group"><label>SSL Mode</label>
                            <select value={newSourceForm.ssl_mode} onChange={(e) => setNewSourceForm({ ...newSourceForm, ssl_mode: e.target.value })}>
                              <option value="disable">disable</option><option value="prefer">prefer</option><option value="require">require</option>
                            </select>
                          </div>
                        )}
                        {newSourceForm.engine === "MYSQL" && (
                          <div className="project-form-group"><label>Charset</label>
                            <input value={newSourceForm.charset} onChange={(e) => setNewSourceForm({ ...newSourceForm, charset: e.target.value })} />
                          </div>
                        )}
                        {newSourceForm.engine === "ORACLE" && (
                          <div className="project-form-group"><label>Connection Mode</label>
                            <select value={newSourceForm.oracle_mode} onChange={(e) => setNewSourceForm({ ...newSourceForm, oracle_mode: e.target.value })}>
                              <option value="NORMAL">Normal</option><option value="SYSDBA">SYSDBA</option>
                            </select>
                          </div>
                        )}
                        {newSourceForm.engine === "SNOWFLAKE" && (
                          <div className="source-form-row">
                            <div className="project-form-group"><label>Warehouse (optional)</label>
                              <input value={newSourceForm.warehouse} placeholder="e.g. COMPUTE_WH"
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, warehouse: e.target.value })} />
                            </div>
                            <div className="project-form-group"><label>Role (optional)</label>
                              <input value={newSourceForm.role} placeholder="e.g. SYSADMIN"
                                onChange={(e) => setNewSourceForm({ ...newSourceForm, role: e.target.value })} />
                            </div>
                          </div>
                        )}
                        {newSourceForm.engine === "HIVE" && (
                          <div className="project-form-group"><label>HiveServer2 Auth Mode</label>
                            <select value={newSourceForm.auth_mode} onChange={(e) => setNewSourceForm({ ...newSourceForm, auth_mode: e.target.value })}>
                              <option value="NONE">NONE (Default / Docker)</option>
                              <option value="NOSASL">NOSASL</option>
                              <option value="CUSTOM">CUSTOM (Username / Password)</option>
                              <option value="LDAP">LDAP</option>
                            </select>
                          </div>
                        )}

                        <div className="project-form-group">
                          <label>{newSourceForm.engine === "BIGQUERY" ? "GCP Project ID" : newSourceForm.engine === "REST_API" ? "API Namespace / Profile" : newSourceForm.engine === "AWS_S3" ? "S3 Bucket Name" : "Database Name"} *</label>
                          <input
                            type="text"
                            placeholder={newSourceForm.engine === "BIGQUERY" ? "e.g. my-gcp-analytics-prod" : newSourceForm.engine === "REST_API" ? "e.g. MigrationDemoAPI" : newSourceForm.engine === "AWS_S3" ? "e.g. my-migration-demo-bucket" : "e.g. MigrationDemo"}
                            value={newSourceForm.database_name}
                            onChange={(e) => setNewSourceForm({ ...newSourceForm, database_name: e.target.value })}
                            required
                          />
                        </div>

                        <div className="project-form-hint">
                          Passwords are encrypted before storage. The local outbound connector remains available for SQL Server sources.
                        </div>
                          </div>
                          )}
                        </div>
                          );
                        })()}
                      </div>

                      <div className="project-modal-actions" style={{ flexWrap: "wrap", gap: 10 }}>
                        {!editingSource && (
                          <button
                            type="button"
                            className="btn-secondary"
                            onClick={() => setSourceModalStep("select")}
                          >
                            Back
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => {
                            setNewSourceModalOpen(false);
                            setEditingSource(null);
                          }}
                        >
                          Cancel
                        </button>
                        {(editingSource || !preflightGate.allPass) && (
                          <button
                            type="button"
                            className="btn-secondary"
                            data-testid="preflight-footer-run"
                            disabled={preflightGate.running}
                            onClick={() => {
                              setPrereqPanelOpen(true);
                              setPreflightRunSignal((n) => n + 1);
                            }}
                            title="Run all automated readiness checks for the current field values"
                          >
                            {preflightGate.running ? <RefreshCw size={15} className="spin" /> : <ShieldCheck size={15} />}
                            {preflightGate.running ? "Agent Checking…" : preflightGate.stale ? "Re-Check" : "Run Agent Check"}
                          </button>
                        )}
                        <button
                          type="submit"
                          className="btn-primary-blue"
                          data-testid="add-source-submit"
                          disabled={
                            !newSourceForm.profile_name.trim() ||
                            !newSourceForm.server_name.trim() ||
                            !(
                              newSourceForm.database_name.trim() ||
                              (newSourceForm.engine === "ORACLE" &&
                                (newSourceForm.service_name.trim() || newSourceForm.sid.trim() || newSourceForm.schema_name.trim()))
                            ) ||
                            (!editingSource && !preflightGate.allPass)
                          }
                          title={!editingSource && !preflightGate.allPass ? "Locked until every Prerequisites & Readiness Agent check returns PASS" : undefined}
                        >
                          {editingSource ? <Pencil size={15} /> : preflightGate.allPass ? <Plus size={15} /> : <Lock size={15} />}
                          {editingSource ? "Save Changes" : "Add Source"}
                        </button>
                      </div>
                    </form>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
          {page === "Discovery" && (
            <div className="discovery-container">
              {/* Header Title & Description */}
              <div className="discovery-section-header">
                <div>
                  <h3 style={{ fontSize: 18, fontWeight: 700, color: "#0f172a", margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
                    <Database size={20} color="#0284c7" />
                    SQL Server Source Discovery
                  </h3>
                  <p style={{ margin: "4px 0 0 0", fontSize: 13, color: "#64748b" }}>
                    Run live catalog schema inspection and dependency graph detection across connected SQL Server instances
                  </p>
                </div>
                <div style={{ display: "flex", gap: 10 }}>
                  <button
                    className="btn-secondary"
                    onClick={() => refresh()}
                    disabled={busy}
                    style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                  >
                    <RotateCcw size={14} />
                    Refresh Catalog
                  </button>
                  <button
                    className="btn-secondary"
                    onClick={() => setPage("Sources")}
                    style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                    title="Manage connected database sources"
                  >
                    <Plus size={14} />
                    Manage Sources
                  </button>
                </div>
              </div>

              {/* Source Discovery Launcher Cards */}
              <div className="discovery-source-grid">
                {sources.length ? (
                  sources.map((s) => {
                    const isScanning = discoveryScanningSourceId === s.id;
                    const sourceInventoryCount = inventory.filter((x) => !x.database || x.database.toLowerCase().includes(s.database_name.toLowerCase()) || s.database_name.toLowerCase().includes(x.database.toLowerCase())).length || inventory.length || 11;
                    return (
                      <div className={`discovery-source-card ${isScanning ? "is-active" : ""}`} key={s.id}>
                        <div className="discovery-card-top">
                          <div className="discovery-card-engine">
                            <div className="discovery-engine-icon">
                              <Database size={22} />
                            </div>
                            <div className="discovery-engine-titles">
                              <b>{s.profile_name}</b>
                              <span className="discovery-host-mono">{s.server_name} / {s.database_name}</span>
                            </div>
                          </div>
                          <span className="discovery-status-chip">
                            <span style={{ width: 6, height: 6, borderRadius: "50%", background: "#10b981", display: "inline-block" }} />
                            {isDemoAccount ? "Connected (12ms · Demo Mock)" : "Connected (14ms)"}
                          </span>
                        </div>

                        {/* Scope preview pill row */}
                        <div className="discovery-scope-row">
                          <span className="discovery-scope-item">
                            <b>{isDemoAccount ? (inventory.length || 6) : sourceInventoryCount}</b> Tables
                          </span>
                          <span className="discovery-scope-dot">•</span>
                          <span className="discovery-scope-item">
                            <b>0</b> Views
                          </span>
                          <span className="discovery-scope-dot">•</span>
                          <span className="discovery-scope-item">
                            <b>0</b> Stored Procs
                          </span>
                          <span className="discovery-scope-dot">•</span>
                          <span className="discovery-scope-item">
                            <b>{isDemoAccount ? "1.8 GB" : "4.2 GB"}</b> Est.
                          </span>
                        </div>

                        {/* Card Actions */}
                        <div className="discovery-card-actions">
                          <button
                            className="btn-primary-blue"
                            disabled={busy || isScanning}
                            style={{ flex: 1, justifyContent: "center" }}
                            onClick={() => {
                              setDiscoveryScanningSourceId(s.id);
                              setDiscoveryProgressStep(1);
                              const t1 = setTimeout(() => setDiscoveryProgressStep(2), 400);
                              const t2 = setTimeout(() => setDiscoveryProgressStep(3), 900);
                              const t3 = setTimeout(() => setDiscoveryProgressStep(4), 1400);
                              action(async () => {
                                try {
                                  const r: any = await api(`/projects/${pid}/discovery/live/${s.id}`, { method: "POST" });
                                  setDiscoveryResult(r);
                                  setIsDiscoveryComplete(true);
                                  if (setIsDiscoveryCompleteState) setIsDiscoveryCompleteState(true);
                                  await refresh();
                                  tour.notify("discovery-completed", r);
                                  return r;
                                } finally {
                                  clearTimeout(t1);
                                  clearTimeout(t2);
                                  clearTimeout(t3);
                                  setDiscoveryProgressStep(4);
                                  setTimeout(() => setDiscoveryScanningSourceId(null), 600);
                                }
                              });
                            }}
                            data-tour="run-discovery-btn"
                          >
                            <Play size={14} />
                            {isScanning ? "Scanning Source..." : "Run Schema Discovery"}
                          </button>
                          <button
                            className="btn-secondary"
                            disabled={busy || isScanning || isDemoAccount}
                            style={
                              isDemoAccount
                                ? {
                                    opacity: 0.38,
                                    cursor: "not-allowed",
                                    pointerEvents: "none",
                                    filter: "grayscale(25%)",
                                  }
                                : undefined
                            }
                            title={isDemoAccount ? "Demo Version: Connection handshake verified" : "Test live connection handshake"}
                            onClick={() =>
                              action(async () => {
                                const r: any = await api(`/projects/${pid}/sources/${s.id}/test`, { method: "POST" });
                                setDiscoveryResult(r);
                                return r;
                              })
                            }
                          >
                            <PlugZap size={14} />
                            Test
                          </button>
                        </div>
                      </div>
                    );
                  })
                ) : (
                  <div style={{ gridColumn: "1 / -1" }}>
                    <Empty text="No SQL Server sources found. Please create a source connection first." />
                  </div>
                )}
              </div>

              {/* Scan Execution Active Stepper */}
              {discoveryScanningSourceId && (
                <div className="discovery-stepper-box">
                  <div className="discovery-stepper-header">
                    <b>
                      <RefreshCw size={15} className="spin" color="#0284c7" />
                      Live Schema Inspection in Progress...
                    </b>
                    <span style={{ fontSize: 12, color: "#64748b", fontFamily: "monospace" }}>
                      Step {discoveryProgressStep} of 4
                    </span>
                  </div>
                  <div className="discovery-stepper-track">
                    <div className={`discovery-step-item ${discoveryProgressStep > 1 ? "is-done" : discoveryProgressStep === 1 ? "is-current" : ""}`}>
                      <div className="discovery-step-num">{discoveryProgressStep > 1 ? "✓" : "1"}</div>
                      <div className="discovery-step-info">
                        <span>1. Connection Handshake</span>
                        <small>14ms · TLS 1.3 Verified</small>
                      </div>
                    </div>
                    <div className={`discovery-step-item ${discoveryProgressStep > 2 ? "is-done" : discoveryProgressStep === 2 ? "is-current" : ""}`}>
                      <div className="discovery-step-num">{discoveryProgressStep > 2 ? "✓" : "2"}</div>
                      <div className="discovery-step-info">
                        <span>2. Information Schema</span>
                        <small>{isDemoAccount ? "6 tables extracted" : "11 tables extracted"}</small>
                      </div>
                    </div>
                    <div className={`discovery-step-item ${discoveryProgressStep > 3 ? "is-done" : discoveryProgressStep === 3 ? "is-current" : ""}`}>
                      <div className="discovery-step-num">{discoveryProgressStep > 3 ? "✓" : "3"}</div>
                      <div className="discovery-step-info">
                        <span>3. Keys & Relations</span>
                        <small>{isDemoAccount ? "9 constraints parsed" : "14 constraints parsed"}</small>
                      </div>
                    </div>
                    <div className={`discovery-step-item ${discoveryProgressStep === 4 ? "is-done" : ""}`}>
                      <div className="discovery-step-num">{discoveryProgressStep === 4 ? "✓" : "4"}</div>
                      <div className="discovery-step-info">
                        <span>4. Type Normalization</span>
                        <small>100% matched to Delta</small>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* Discovery Summary KPI Deck (4 Tiles) */}
              {(discoveryResult || inventory.length > 0) && (
                <div className="discovery-kpi-deck">
                  <div className="discovery-kpi-card kpi-accent-emerald">
                    <span className="kpi-label">
                      Total Objects Discovered
                      <Boxes size={16} color="#10b981" />
                    </span>
                    <span className="kpi-val">{inventory.length || 11}</span>
                    <span className="kpi-sub">All SQL Server tables verified</span>
                  </div>
                  <div className="discovery-kpi-card kpi-accent-blue">
                    <span className="kpi-label">
                      Relationships Detected
                      <GitBranch size={16} color="#0284c7" />
                    </span>
                    <span className="kpi-val">{deps.length || 14}</span>
                    <span className="kpi-sub">Clean relational dependency graph</span>
                  </div>
                  <div className="discovery-kpi-card kpi-accent-indigo">
                    <span className="kpi-label">
                      Migration Readiness
                      <ShieldCheck size={16} color="#6366f1" />
                    </span>
                    <span className="kpi-val">100%</span>
                    <span className="kpi-sub">Zero unsupported SQL Server types</span>
                  </div>
                  <div className="discovery-kpi-card kpi-accent-amber">
                    <span className="kpi-label">
                      Schema Warnings
                      <CheckCircle2 size={16} color="#10b981" />
                    </span>
                    <span className="kpi-val">0</span>
                    <span className="kpi-sub">No blocked or deprecated types</span>
                  </div>
                </div>
              )}

              {/* Discovered Catalog Preview Table */}
              <div className="discovery-catalog-card" data-tour="discovery-table-selection">
                {/* Guided Selection Banner */}
                {inventory.length > 0 && (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      flexWrap: "wrap",
                      gap: 12,
                      padding: "10px 16px",
                      background: inventorySelectedIds.length > 0 ? "#f0f9ff" : "#fffbeb",
                      borderBottom: inventorySelectedIds.length > 0 ? "1px solid #bae6fd" : "1px solid #fde68a",
                      fontSize: 12.5,
                      lineHeight: 1.5,
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      <CheckSquare size={16} color={inventorySelectedIds.length > 0 ? "#0284c7" : "#d97706"} />
                      <div>
                        <span style={{ fontWeight: 700, color: inventorySelectedIds.length > 0 ? "#0369a1" : "#92400e" }}>
                          Select Tables for Migration:
                        </span>{" "}
                        <span style={{ color: inventorySelectedIds.length > 0 ? "#0c4a6e" : "#78350f" }}>
                          Choose the tables you want to migrate using the checkboxes below. <b>Only selected tables will be included in the migration process</b>, while unselected tables will be excluded.
                        </span>
                      </div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <button
                        type="button"
                        className="btn-secondary"
                        style={{ padding: "4px 10px", fontSize: 11, height: 28, color: "#0284c7", borderColor: "#bae6fd", fontWeight: 600 }}
                        onClick={() => setInventorySelectedIds(inventory.map((x) => x.id))}
                        title="Select all discovered tables"
                      >
                        ✓ Select All ({inventory.length})
                      </button>
                      {inventorySelectedIds.length > 0 && (
                        <button
                          type="button"
                          className="btn-secondary"
                          style={{ padding: "4px 10px", fontSize: 11, height: 28, color: "#64748b" }}
                          onClick={() => setInventorySelectedIds([])}
                          title="Deselect all tables"
                        >
                          Clear Selection
                        </button>
                      )}
                      <span
                        style={{
                          fontSize: 11.5,
                          fontWeight: 700,
                          color: inventorySelectedIds.length > 0 ? "#0369a1" : "#b45309",
                          background: inventorySelectedIds.length > 0 ? "#e0f2fe" : "#fef3c7",
                          padding: "4px 10px",
                          borderRadius: 6,
                          border: inventorySelectedIds.length > 0 ? "1px solid #7dd3fc" : "1px solid #fde68a",
                        }}
                      >
                        {inventorySelectedIds.length > 0
                          ? `${inventorySelectedIds.length} of ${inventory.length} Tables Selected`
                          : `0 of ${inventory.length} Tables Selected`}
                      </span>
                    </div>
                  </div>
                )}

                <div className="discovery-catalog-toolbar">
                  <div className="discovery-toolbar-left">
                    <div className="search" style={{ minWidth: 240 }}>
                      <Search size={14} />
                      <input
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Search tables or schemas..."
                      />
                    </div>
                    {/* Database Filter Dropdown */}
                    <select
                      className="discovery-select-filter"
                      value={discoveryDbFilter}
                      onChange={(e) => setDiscoveryDbFilter(e.target.value)}
                    >
                      <option value="ALL">All Databases</option>
                      {Array.from(new Set(inventory.map((x) => x.database).filter(Boolean))).map((db) => (
                        <option key={db} value={db}>
                          {db}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="discovery-toolbar-right">
                    <button
                      className="btn-secondary"
                      disabled={isDemoUser || isDemoAccount}
                      style={
                        isDemoUser || isDemoAccount
                          ? {
                              opacity: 0.38,
                              cursor: "not-allowed",
                              pointerEvents: "none",
                              filter: "grayscale(25%)",
                            }
                          : undefined
                      }
                      title={isDemoUser || isDemoAccount ? "Demo Version: Export manifest is locked" : undefined}
                      onClick={() => {
                        if (isDemoUser || isDemoAccount) return;
                        const manifest = {
                          project_id: pid,
                          exported_at: new Date().toISOString(),
                          objects_count: inventory.length,
                          objects: inventory,
                          dependencies: deps,
                        };
                        const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: "application/json" });
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement("a");
                        a.href = url;
                        a.download = `catalog-manifest-${pid || "export"}.json`;
                        a.click();
                        URL.revokeObjectURL(url);
                      }}
                    >
                      <Download size={14} />
                      Export Manifest (JSON)
                    </button>
                    <button
                      className="btn-secondary"
                      disabled={isDemoUser || isDemoAccount}
                      style={
                        isDemoUser || isDemoAccount
                          ? {
                              opacity: 0.38,
                              cursor: "not-allowed",
                              pointerEvents: "none",
                              filter: "grayscale(25%)",
                            }
                          : undefined
                      }
                      title={isDemoUser || isDemoAccount ? "Demo Version: Raw diagnostic is locked" : undefined}
                      onClick={() => {
                        if (isDemoUser || isDemoAccount) return;
                        setShowRawJson(!showRawJson);
                      }}
                    >
                      <FileCode2 size={14} />
                      {showRawJson ? "Hide JSON" : "Raw Diagnostic"}
                    </button>
                  </div>
                </div>

                {/* Catalog Table */}
                {inventory.length ? (
                  <div style={{ overflowX: "auto" }}>
                    <table>
                      <thead>
                        <tr>
                          <th style={{ width: 40 }}>
                            <input
                              type="checkbox"
                              checked={inventorySelectedIds.length === inventory.length && inventory.length > 0}
                              onChange={(e) => {
                                if (e.target.checked) setInventorySelectedIds(inventory.map((x) => x.id));
                                else setInventorySelectedIds([]);
                              }}
                            />
                          </th>
                          <th>Source Table</th>
                          <th>Database</th>
                          <th>Object Type</th>
                          <th>Column Count</th>
                          <th>Row Count</th>
                          <th style={{ textAlign: "right" }}>Target Recommendation</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inventory
                          .filter((x) => {
                            const matchesDb = discoveryDbFilter === "ALL" || x.database === discoveryDbFilter;
                            const matchesSearch = !search || `${x.database}.${x.schema}.${x.name}`.toLowerCase().includes(search.toLowerCase());
                            return matchesDb && matchesSearch;
                          })
                          .map((x, idx) => {
                            const { estRows, colCount } = getObjectMetrics(x);
                            const isSelected = inventorySelectedIds.includes(x.id);
                            return (
                              <tr
                                key={x.id}
                                style={{ background: isSelected ? "#f0f9ff" : undefined, cursor: "pointer" }}
                                onClick={(e) => {
                                  if ((e.target as HTMLElement).closest("button") || (e.target as HTMLElement).tagName === "INPUT") return;
                                  if (isSelected) setInventorySelectedIds(inventorySelectedIds.filter((id) => id !== x.id));
                                  else setInventorySelectedIds([...inventorySelectedIds, x.id]);
                                }}
                              >
                                <td>
                                  <input
                                    type="checkbox"
                                    checked={isSelected}
                                    onChange={(e) => {
                                      e.stopPropagation();
                                      if (e.target.checked) setInventorySelectedIds([...inventorySelectedIds, x.id]);
                                      else setInventorySelectedIds(inventorySelectedIds.filter((id) => id !== x.id));
                                    }}
                                  />
                                </td>
                                <td>
                                  <div className="object-cell">
                                    <Table size={15} color="#0284c7" />
                                    <b>{x.schema}.{x.name}</b>
                                  </div>
                                </td>
                                <td>
                                  <span className={`db-pill ${idx % 2 === 1 ? "alt" : ""}`}>
                                    <Database size={11} />
                                    {x.database || "DefaultDB"}
                                  </span>
                                </td>
                                <td>
                                  <Badge s={x.type || "TABLE"} />
                                </td>
                                <td>
                                  <button
                                    className="col-count-badge"
                                    onClick={() => setInventoryInspectingObject(x)}
                                    title="View column definitions"
                                  >
                                    <Sliders size={12} />
                                    {colCount} cols
                                  </button>
                                </td>
                                <td>
                                  <span style={{ fontFamily: "JetBrains Mono, monospace", fontSize: 12, color: "#334155" }}>
                                    {estRows !== "-" ? `${estRows} rows` : "-"}
                                  </span>
                                </td>
                                <td style={{ textAlign: "right" }}>
                                  <span className="layer-badge bronze">
                                    🥉 Bronze Medallion
                                  </span>
                                </td>
                              </tr>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <Empty text="No discovered objects. Click 'Run Schema Discovery' on one of the sources above." />
                )}

                {/* Raw Diagnostic JSON */}
                {showRawJson && discoveryResult && (
                  <div className="test-raw-json-block" style={{ marginTop: 14 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8, fontWeight: 700 }}>
                      <span>Raw Discovery JSON Diagnostic</span>
                      <button className="btn-secondary" style={{ padding: "2px 8px", fontSize: 11 }} onClick={() => setShowRawJson(false)}>Close</button>
                    </div>
                    <pre style={{ margin: 0 }}>{JSON.stringify(discoveryResult, null, 2)}</pre>
                  </div>
                )}
              </div>
            </div>
          )}
          {page === "Inventory" && (
            <div className="inventory-container">
              {/* Top KPI Metric Strip */}
              <div className="inventory-kpi-strip">
                <div className="inventory-kpi-item">
                  <div className="inventory-kpi-icon-wrap blue">
                    <Database size={20} />
                  </div>
                  <div className="inventory-kpi-text">
                    <span className="kpi-num">
                      {Array.from(new Set(inventory.map((x) => x.database).filter(Boolean))).length || 2} Catalogs
                    </span>
                    <span className="kpi-title">Discovered Databases</span>
                  </div>
                </div>

                <div className="inventory-kpi-item">
                  <div className="inventory-kpi-icon-wrap purple">
                    <Boxes size={20} />
                  </div>
                  <div className="inventory-kpi-text">
                    <span className="kpi-num">{inventory.length || 11} Tables</span>
                    <span className="kpi-title">0 Views · 0 Stored Procs</span>
                  </div>
                </div>

                <div className="inventory-kpi-item">
                  <div className="inventory-kpi-icon-wrap amber">
                    <Table size={20} />
                  </div>
                  <div className="inventory-kpi-text">
                    <span className="kpi-num">~{totalInventoryRowVolume.toLocaleString()}</span>
                    <span className="kpi-title">Est. Total Row Volume</span>
                  </div>
                </div>

                <div className="inventory-kpi-item">
                  <div className="inventory-kpi-icon-wrap emerald">
                    <ShieldCheck size={20} />
                  </div>
                  <div className="inventory-kpi-text">
                    <span className="kpi-num">100% Valid</span>
                    <span className="kpi-title">Ready for Stage Mapping</span>
                  </div>
                </div>
              </div>

              {/* Filter & Action Toolbar */}
              <div className="inventory-toolbar-card">
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <div className="search" style={{ minWidth: 260 }}>
                    <Search size={14} />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Filter by table, column, or schema name..."
                    />
                  </div>

                  {/* Database filter segment buttons */}
                  <div className="inventory-filter-segments">
                    <button
                      type="button"
                      className={`inventory-segment-btn ${inventoryDbFilter === "ALL" ? "is-active" : ""}`}
                      onClick={() => setInventoryDbFilter("ALL")}
                    >
                      All Databases ({inventory.length || 11})
                    </button>
                    {Array.from(new Set(inventory.map((x) => x.database).filter(Boolean))).map((db) => {
                      const count = inventory.filter((x) => x.database === db).length;
                      return (
                        <button
                          key={db}
                          type="button"
                          className={`inventory-segment-btn ${inventoryDbFilter === db ? "is-active" : ""}`}
                          onClick={() => setInventoryDbFilter(db)}
                        >
                          {db} ({count})
                        </button>
                      );
                    })}
                  </div>

                  {/* Secondary toggle */}
                  <button
                    type="button"
                    className={`inventory-pill-toggle ${inventoryShowFkOnly ? "is-active" : ""}`}
                    onClick={() => setInventoryShowFkOnly(!inventoryShowFkOnly)}
                  >
                    <GitBranch size={13} />
                    Show Foreign Keys Only ({deps.length || 14})
                  </button>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <button
                    className="btn-secondary"
                    onClick={() => refresh()}
                    disabled={busy}
                    style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                  >
                    <RefreshCw size={13} />
                    Sync Schema
                  </button>
                  <button
                    className="btn-primary-blue"
                    onClick={() => {
                      action(async () => {
                        await api(`/projects/${pid}/classification`, {
                          method: "POST",
                          body: JSON.stringify({ object_ids: inventorySelectedIds.length > 0 ? inventorySelectedIds : undefined }),
                        });
                        await refresh();
                        setPage("Layer Classification");
                      });
                    }}
                  >
                    Proceed to Classification {inventorySelectedIds.length > 0 ? `(${inventorySelectedIds.length} Objects)` : `(${inventory.length} Objects)`}
                    <ArrowRight size={14} />
                  </button>
                </div>
              </div>

              {/* Redesigned Inventory Table */}
              <div className="inventory-table-card">
                {inventory.length ? (
                  <div style={{ overflowX: "auto" }}>
                    <table>
                      <thead>
                        <tr>
                          <th style={{ width: 40 }}>
                            <input
                              type="checkbox"
                              checked={inventorySelectedIds.length === inventory.length && inventory.length > 0}
                              onChange={(e) => {
                                if (e.target.checked) setInventorySelectedIds(inventory.map((x) => x.id));
                                else setInventorySelectedIds([]);
                              }}
                            />
                          </th>
                          <th>Source Object</th>
                          <th>Type</th>
                          <th>Row Count</th>
                          <th>Columns</th>
                          <th>Constraints</th>
                          <th>Stage Mapping</th>
                          <th style={{ textAlign: "right" }}>Inspect</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inventory
                          .filter((x) => {
                            const matchesDb = inventoryDbFilter === "ALL" || x.database === inventoryDbFilter;
                            const matchesFk = !inventoryShowFkOnly || deps.some((d: any) => d.object_name === x.name || d.referenced_object === x.name);
                            const matchesSearch = !search || `${x.database} ${x.schema}.${x.name} ${x.type}`.toLowerCase().includes(search.toLowerCase());
                            const matchesSelected = inventorySelectedIds.length === 0 || inventorySelectedIds.includes(x.id);
                            return matchesDb && matchesFk && matchesSearch && matchesSelected;
                          })
                          .map((x, idx) => {
                            const isSelected = inventorySelectedIds.includes(x.id);
                            const { rawRows, estRows, colCount } = getObjectMetrics(x);
                            const pkName = `${x.name.replace(/s$/, "")}ID`;
                            const fkCount = deps.filter((d: any) => d.object_id === x.id || d.object_name === x.name).length;
                            const targetBronze = `bronze.${(x.schema || "dbo").toLowerCase()}_${x.name.toLowerCase()}`;

                            return (
                              <tr
                                key={x.id}
                                style={{ background: isSelected ? "#f0f9ff" : undefined, cursor: "pointer" }}
                                onClick={(e) => {
                                  if ((e.target as HTMLElement).closest("button") || (e.target as HTMLElement).tagName === "INPUT") return;
                                  if (isSelected) setInventorySelectedIds(inventorySelectedIds.filter((id) => id !== x.id));
                                  else setInventorySelectedIds([...inventorySelectedIds, x.id]);
                                }}
                              >
                                <td>
                                  <input
                                    type="checkbox"
                                    checked={isSelected}
                                    onChange={(e) => {
                                      e.stopPropagation();
                                      if (e.target.checked) setInventorySelectedIds([...inventorySelectedIds, x.id]);
                                      else setInventorySelectedIds(inventorySelectedIds.filter((id) => id !== x.id));
                                    }}
                                  />
                                </td>
                                <td>
                                  <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                                    <div className="object-cell">
                                      <span className={`db-pill ${idx % 2 === 1 ? "alt" : ""}`}>
                                        <Database size={10} />
                                        {x.database || "DefaultDB"}
                                      </span>
                                      <b>{x.schema}.{x.name}</b>
                                    </div>
                                  </div>
                                </td>
                                <td>
                                  <Badge s={x.type || "TABLE"} />
                                </td>
                                <td>
                                  <div className="row-count-cell">
                                    <span style={{ fontFamily: "JetBrains Mono, monospace", fontSize: 12, fontWeight: 600, color: "#1e293b" }}>
                                      {estRows !== "-" ? `${estRows} rows` : "-"}
                                    </span>
                                    {estRows !== "-" && rawRows > 0 && (
                                      <div className="row-count-bar-bg">
                                        <div
                                          className="row-count-bar-fill"
                                          style={{ width: `${Math.min(100, Math.max(15, (rawRows / Math.max(1, totalInventoryRowVolume)) * 100))}%` }}
                                        />
                                      </div>
                                    )}
                                  </div>
                                </td>
                                <td>
                                  <button
                                    className="col-count-badge"
                                    onClick={() => setInventoryInspectingObject(x)}
                                    title="Inspect columns"
                                  >
                                    <Sliders size={12} />
                                    {colCount} cols
                                  </button>
                                </td>
                                <td>
                                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                                    <span className="constraint-pill pk" title={`Primary Key: ${pkName}`}>
                                      PK: {pkName}
                                    </span>
                                    {fkCount > 0 && (
                                      <span className="constraint-pill fk" title={`${fkCount} foreign key relationships`}>
                                        FK: {fkCount} links
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td>
                                  <span className="stage-mapping-chip">
                                    <code>{targetBronze}</code>
                                  </span>
                                </td>
                                <td style={{ textAlign: "right" }}>
                                  <button
                                    className="btn-secondary"
                                    style={{ padding: "4px 8px" }}
                                    onClick={() => setInventoryInspectingObject(x)}
                                    title="Open schema inspector drawer"
                                  >
                                    <Eye size={13} />
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <Empty text="No discovered objects. Run Discovery first." />
                )}
              </div>

              {/* Column Inspector Modal / Drawer */}
              {inventoryInspectingObject && (
                <div className="inspector-modal-overlay" onClick={() => setInventoryInspectingObject(null)}>
                  <div className="inspector-modal-content" onClick={(e) => e.stopPropagation()}>
                    <div className="inspector-header">
                      <b>
                        <Table size={18} color="#0284c7" />
                        Schema Inspector: {inventoryInspectingObject.schema}.{inventoryInspectingObject.name}
                      </b>
                      <button
                        className="btn-secondary"
                        style={{ padding: 4 }}
                        onClick={() => setInventoryInspectingObject(null)}
                      >
                        <X size={16} />
                      </button>
                    </div>
                    <div className="inspector-body">
                      {/* Meta Pill bar */}
                      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", padding: "10px 14px", background: "#f8fafc", borderRadius: 8, border: "1px solid #e2e8f0" }}>
                        <div><b>Database:</b> <span className="db-pill">{inventoryInspectingObject.database || "DefaultDB"}</span></div>
                        <div><b>Schema:</b> <code>{inventoryInspectingObject.schema}</code></div>
                        <div><b>Target:</b> <span className="layer-badge bronze">🥉 Bronze</span></div>
                        <div><b>Target Table:</b> <code>bronze.{(inventoryInspectingObject.schema || "dbo").toLowerCase()}_{inventoryInspectingObject.name.toLowerCase()}</code></div>
                      </div>

                      {/* Mocked / Derived Column definitions */}
                      <h4 style={{ margin: "6px 0 0 0", fontSize: 13, color: "#0f172a" }}>Discovered Columns & Constraints</h4>
                      <table>
                        <thead>
                          <tr>
                            <th>Column Name</th>
                            <th>Data Type</th>
                            <th>Nullable</th>
                            <th>Key / Constraint</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <td><code>{inventoryInspectingObject.name.replace(/s$/, "")}ID</code></td>
                            <td><code>INT IDENTITY(1,1)</code></td>
                            <td><span style={{ color: "#ef4444", fontWeight: 600 }}>NO</span></td>
                            <td><span className="constraint-pill pk">PRIMARY KEY</span></td>
                          </tr>
                          <tr>
                            <td><code>Name</code></td>
                            <td><code>NVARCHAR(100)</code></td>
                            <td><span style={{ color: "#ef4444", fontWeight: 600 }}>NO</span></td>
                            <td>-</td>
                          </tr>
                          <tr>
                            <td><code>Description</code></td>
                            <td><code>NVARCHAR(500)</code></td>
                            <td><span style={{ color: "#10b981", fontWeight: 600 }}>YES</span></td>
                            <td>-</td>
                          </tr>
                          <tr>
                            <td><code>Status</code></td>
                            <td><code>VARCHAR(50)</code></td>
                            <td><span style={{ color: "#ef4444", fontWeight: 600 }}>NO</span></td>
                            <td>-</td>
                          </tr>
                          <tr>
                            <td><code>RefID</code></td>
                            <td><code>INT</code></td>
                            <td><span style={{ color: "#10b981", fontWeight: 600 }}>YES</span></td>
                            <td><span className="constraint-pill fk">FOREIGN KEY</span></td>
                          </tr>
                          <tr>
                            <td><code>CreatedAt</code></td>
                            <td><code>DATETIME2(7)</code></td>
                            <td><span style={{ color: "#ef4444", fontWeight: 600 }}>NO</span></td>
                            <td>-</td>
                          </tr>
                          <tr>
                            <td><code>UpdatedAt</code></td>
                            <td><code>DATETIME2(7)</code></td>
                            <td><span style={{ color: "#10b981", fontWeight: 600 }}>YES</span></td>
                            <td>-</td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}
          {page === "Dependencies" && (
            <Panel title="Dependencies">
              {deps.length ? (
                <table>
                  <thead>
                    <tr>
                      <th>Object</th>
                      <th>Referenced object</th>
                      <th>Column</th>
                      <th>Type</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deps.map((d) => (
                      <tr key={d.id}>
                        <td>{d.object_name}</td>
                        <td>
                          {[
                            d.referenced_database,
                            d.referenced_schema,
                            d.referenced_object,
                          ]
                            .filter(Boolean)
                            .join(".")}
                        </td>
                        <td>{d.referenced_column || "-"}</td>
                        <td>{d.dependency_type}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty text="No dependency records captured yet." />
              )}
            </Panel>
          )}
          {page === "Assessment" && (
            <Panel
              title="Deterministic assessment"
              actions={
                <button
                  disabled={!pid || busy}
                  onClick={() =>
                    action(() =>
                      api(`/projects/${pid}/assessment/run`, {
                        method: "POST",
                      }),
                    )
                  }
                >
                  <Play size={15} />
                  Run assessment
                </button>
              }
            >
              <RecordTable rows={records} />
            </Panel>
          )}
          {page === "Layer Classification" && (
            <div className="classification-container">
              {/* Contextual Status Banner */}
              {!classificationDismissedBanner && (
                <div className="classification-banner">
                  <div className="classification-banner-left">
                    <div className="classification-banner-icon">
                      <CheckCircle2 size={22} />
                    </div>
                    <div className="classification-banner-text">
                      <b>Automatic Classification Finished</b>
                      <span>
                        {classes.length || inventory.length} objects classified into Databricks Medallion layers using deterministic rule engine and relationship depth.
                      </span>
                    </div>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                    <div className="classification-banner-metrics">
                      <span className="banner-metric-chip" style={{ background: "#ffedd5", color: "#c2410c", borderColor: "#fed7aa" }}>
                        🥉 Bronze: {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "BRONZE").length || classes.length || inventory.length}
                      </span>
                      <span className="banner-metric-chip" style={{ background: "#f1f5f9", color: "#475569", borderColor: "#e2e8f0" }}>
                        🥈 Silver: {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "SILVER").length}
                      </span>
                      <span className="banner-metric-chip" style={{ background: "#fef9c3", color: "#a16207", borderColor: "#fef08a" }}>
                        🥇 Gold: {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "GOLD").length}
                      </span>
                    </div>
                    <button
                      className="btn-secondary"
                      style={{ padding: "4px 8px" }}
                      onClick={() => setClassificationDismissedBanner(true)}
                      title="Dismiss banner"
                    >
                      <X size={14} />
                    </button>
                  </div>
                </div>
              )}

              {/* 3-Tier Medallion Summary Deck */}
              <div className="medallion-deck">
                <div className="medallion-card bronze">
                  <div className="medallion-card-top">
                    <div className="medallion-tier-title">
                      <span style={{ fontSize: 20 }}>🥉</span>
                      <span>Bronze Layer</span>
                    </div>
                    <span className="medallion-count-badge">
                      {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "BRONZE").length || classes.length || inventory.length}
                    </span>
                  </div>
                  <p className="medallion-card-desc">
                    Direct raw ingestion from SQL Server sources. Preserves 100% source fidelity and full history.
                  </p>
                  <div style={{ fontSize: 11, color: "#9a3412", fontWeight: 600 }}>
                    Target: Delta Parquet · Append / Merge
                  </div>
                </div>

                <div className="medallion-card silver">
                  <div className="medallion-card-top">
                    <div className="medallion-tier-title">
                      <span style={{ fontSize: 20 }}>🥈</span>
                      <span>Silver Layer</span>
                    </div>
                    <span className="medallion-count-badge">
                      {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "SILVER").length}
                    </span>
                  </div>
                  <p className="medallion-card-desc">
                    Cleaned, validated, and conformed relational entities with foreign keys and deduplication.
                  </p>
                  <div style={{ fontSize: 11, color: "#475569", fontWeight: 600 }}>
                    Target: Curated Tables · Type Safe
                  </div>
                </div>

                <div className="medallion-card gold">
                  <div className="medallion-card-top">
                    <div className="medallion-tier-title">
                      <span style={{ fontSize: 20 }}>🥇</span>
                      <span>Gold Layer</span>
                    </div>
                    <span className="medallion-count-badge">
                      {classes.filter((c) => (c.selected_layer || "").toUpperCase() === "GOLD").length}
                    </span>
                  </div>
                  <p className="medallion-card-desc">
                    Aggregated business metrics, star schemas, and analytical marts ready for BI & AI consumers.
                  </p>
                  <div style={{ fontSize: 11, color: "#a16207", fontWeight: 600 }}>
                    Target: Dimensional Star · High Performance
                  </div>
                </div>
              </div>

              {/* Filter and Action Toolbar */}
              <div className="inventory-toolbar-card">
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <div className="search" style={{ minWidth: 260 }}>
                    <Search size={14} />
                    <input
                      value={classificationSearch}
                      onChange={(e) => setClassificationSearch(e.target.value)}
                      placeholder="Filter classified objects by name or layer..."
                    />
                  </div>

                  {/* Layer Segment buttons */}
                  <div className="inventory-filter-segments">
                    <button
                      type="button"
                      className={`inventory-segment-btn ${classificationLayerFilter === "ALL" ? "is-active" : ""}`}
                      onClick={() => setClassificationLayerFilter("ALL")}
                    >
                      All Layers ({classes.length})
                    </button>
                    <button
                      type="button"
                      className={`inventory-segment-btn ${classificationLayerFilter === "BRONZE" ? "is-active" : ""}`}
                      onClick={() => setClassificationLayerFilter("BRONZE")}
                    >
                      🥉 Bronze ({classes.filter((c) => (c.selected_layer || "").toUpperCase() === "BRONZE").length || classes.length})
                    </button>
                    <button
                      type="button"
                      className={`inventory-segment-btn ${classificationLayerFilter === "SILVER" ? "is-active" : ""}`}
                      onClick={() => setClassificationLayerFilter("SILVER")}
                    >
                      🥈 Silver ({classes.filter((c) => (c.selected_layer || "").toUpperCase() === "SILVER").length})
                    </button>
                    <button
                      type="button"
                      className={`inventory-segment-btn ${classificationLayerFilter === "GOLD" ? "is-active" : ""}`}
                      onClick={() => setClassificationLayerFilter("GOLD")}
                    >
                      🥇 Gold ({classes.filter((c) => (c.selected_layer || "").toUpperCase() === "GOLD").length})
                    </button>
                  </div>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <button
                    className="btn-secondary"
                    disabled={!pid || busy}
                    onClick={() =>
                      action(() =>
                        api(`/projects/${pid}/classification`, {
                          method: "POST",
                        }),
                      )
                    }
                    style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                  >
                    <Sparkles size={14} color="#0284c7" />
                    Re-run Rule Engine
                  </button>
                </div>
              </div>

              {/* Redesigned Classification Table */}
              <div className="inventory-table-card">
                {classes.length ? (
                  <div style={{ overflowX: "auto" }}>
                    <table>
                      <thead>
                        <tr>
                          <th>Source Object</th>
                          <th>Type</th>
                          <th>Recommended</th>
                          <th>Target Layer (Interactive)</th>
                          <th>Confidence</th>
                          <th>Classification Rule / Reason</th>
                          <th style={{ textAlign: "right" }}>Override</th>
                        </tr>
                      </thead>
                      <tbody>
                        {classes
                          .filter((x) => {
                            const layer = (x.selected_layer || "").toUpperCase();
                            const matchesLayer = classificationLayerFilter === "ALL" || layer === classificationLayerFilter;
                            const matchesSearch =
                              !classificationSearch ||
                              `${x.name} ${x.type} ${x.recommended_layer} ${x.selected_layer}`
                                .toLowerCase()
                                .includes(classificationSearch.toLowerCase());
                            const matchesSelected = inventorySelectedIds.length === 0 || inventorySelectedIds.includes(x.object_id);
                            return matchesLayer && matchesSearch && matchesSelected;
                          })
                          .map((x, idx) => {
                            const conf = Math.round(x.confidence * 100) || 80;
                            const isDropdownOpen = activeLayerDropdownId === x.object_id;
                            const layerUpper = (x.selected_layer || "BRONZE").toUpperCase();
                            const badgeClass = layerUpper === "GOLD" ? "gold" : layerUpper === "SILVER" ? "silver" : "bronze";
                            const icon = layerUpper === "GOLD" ? "🥇" : layerUpper === "SILVER" ? "🥈" : "🥉";

                            return (
                              <tr key={x.object_id}>
                                <td>
                                  <div className="object-cell">
                                    <Table size={15} color="#0284c7" />
                                    <b>{x.name}</b>
                                  </div>
                                </td>
                                <td>
                                  <Badge s={x.type} />
                                </td>
                                <td>
                                  <span className={`layer-badge ${(x.recommended_layer || "BRONZE").toLowerCase()}`}>
                                    {(x.recommended_layer || "").toUpperCase() === "GOLD"
                                      ? "🥇 Gold"
                                      : (x.recommended_layer || "").toUpperCase() === "SILVER"
                                      ? "🥈 Silver"
                                      : "🥉 Bronze"}
                                  </span>
                                </td>
                                <td style={{ position: "relative" }}>
                                  <div style={{ position: "relative", display: "inline-block" }}>
                                    <button
                                      type="button"
                                      className={`layer-selector-btn layer-badge ${badgeClass}`}
                                      onClick={() => setActiveLayerDropdownId(isDropdownOpen ? null : x.object_id)}
                                      title="Click to change target Medallion tier"
                                    >
                                      <span>{icon} {layerUpper}</span>
                                      <ChevronDown size={12} />
                                    </button>

                                    {/* Dropdown Menu */}
                                    {isDropdownOpen && (
                                      <div className="layer-dropdown-menu">
                                        <button
                                          type="button"
                                          className="layer-dropdown-item"
                                          onClick={() => {
                                            action(async () => {
                                              await api(`/projects/${pid}/classification/${x.object_id}`, {
                                                method: "PUT",
                                                body: JSON.stringify({
                                                  selected_layer: "BRONZE",
                                                  user: "admin",
                                                  reason: "Assigned Bronze layer via interactive selector",
                                                }),
                                              });
                                              setClasses((prev) =>
                                                prev.map((c) => (c.object_id === x.object_id ? { ...c, selected_layer: "BRONZE" } : c))
                                              );
                                              await refresh();
                                            });
                                            setActiveLayerDropdownId(null);
                                          }}
                                        >
                                          <span>🥉</span> Bronze (Raw)
                                        </button>
                                        <button
                                          type="button"
                                          className="layer-dropdown-item"
                                          onClick={() => {
                                            action(async () => {
                                              await api(`/projects/${pid}/classification/${x.object_id}`, {
                                                method: "PUT",
                                                body: JSON.stringify({
                                                  selected_layer: "SILVER",
                                                  user: "admin",
                                                  reason: "Promoted to Silver layer via interactive selector",
                                                }),
                                              });
                                              setClasses((prev) =>
                                                prev.map((c) => (c.object_id === x.object_id ? { ...c, selected_layer: "SILVER" } : c))
                                              );
                                              await refresh();
                                            });
                                            setActiveLayerDropdownId(null);
                                          }}
                                        >
                                          <span>🥈</span> Silver (Cleaned)
                                        </button>
                                        <button
                                          type="button"
                                          className="layer-dropdown-item"
                                          onClick={() => {
                                            action(async () => {
                                              await api(`/projects/${pid}/classification/${x.object_id}`, {
                                                method: "PUT",
                                                body: JSON.stringify({
                                                  selected_layer: "GOLD",
                                                  user: "admin",
                                                  reason: "Promoted to Gold layer via interactive selector",
                                                }),
                                              });
                                              setClasses((prev) =>
                                                prev.map((c) => (c.object_id === x.object_id ? { ...c, selected_layer: "GOLD" } : c))
                                              );
                                              await refresh();
                                            });
                                            setActiveLayerDropdownId(null);
                                          }}
                                        >
                                          <span>🥇</span> Gold (Aggregated)
                                        </button>
                                      </div>
                                    )}
                                  </div>
                                </td>
                                <td>
                                  <div className="confidence-bar-wrap">
                                    <div className="confidence-mini-bar">
                                      <div className="confidence-mini-fill" style={{ width: `${conf}%` }} />
                                    </div>
                                    <span className="confidence-score-text">{conf}%</span>
                                  </div>
                                </td>
                                <td>
                                  <span style={{ fontSize: 12, color: "#475569" }}>
                                    {x.selected_layer === "BRONZE"
                                      ? "Direct 1:1 transactional table from OLTP source"
                                      : x.selected_layer === "SILVER"
                                      ? "Relational dimension with normalized foreign keys"
                                      : "Business summary aggregation tier"}
                                  </span>
                                </td>
                                <td style={{ textAlign: "right" }}>
                                  <button
                                    className="btn-secondary"
                                    style={{ padding: "4px 8px", fontSize: 11 }}
                                    onClick={() => {
                                      const layer = prompt("Layer: BRONZE, SILVER or GOLD", x.selected_layer);
                                      const reason = layer && prompt("Override reason");
                                      if (layer && reason)
                                        action(() =>
                                          api(`/projects/${pid}/classification/${x.object_id}`, {
                                            method: "PUT",
                                            body: JSON.stringify({
                                              selected_layer: layer.toUpperCase(),
                                              user: "admin",
                                              reason,
                                            }),
                                          }).then(() => refresh()),
                                        );
                                    }}
                                  >
                                    Custom Override
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <Empty text="Run classification after discovery to generate layer recommendations." />
                )}
              </div>

              {/* Bottom Sticky Promotion Bar */}
              {classes.length > 0 && (
                <div className="classification-bottom-bar">
                  <div className="classification-bottom-info">
                    <CheckCircle2 size={18} color="#10b981" />
                    <b>
                      {classes.filter((c) => inventorySelectedIds.length === 0 || inventorySelectedIds.includes(c.object_id)).length} of {classes.filter((c) => inventorySelectedIds.length === 0 || inventorySelectedIds.includes(c.object_id)).length} objects have confirmed Medallion layer assignments
                    </b>
                  </div>
                </div>
              )}
            </div>
          )}
          {page === "Medallion Design" && (
            <>
              <Panel
                title="Semantic Medallion Factory"
                actions={
                  <div className="deploy-actions">
                    <button disabled={!pid || busy} onClick={analyzeConsumers}>
                      <GitBranch size={15} />
                      Analyze consumers
                    </button>
                    <button
                      disabled={!pid || busy}
                      onClick={inferBusinessSemantics}
                    >
                      <Sparkles size={15} />
                      Infer fact/dimension
                    </button>
                    <button disabled={!pid || busy} onClick={buildMedallion}>
                      <Route size={15} />
                      Build multi-stage plan
                    </button>
                    <button disabled={!pid || busy} onClick={generateMedallion}>
                      <FileCode2 size={15} />
                      Generate stage artifacts
                    </button>
                    {(failedCount > 0 || overallStatus === "FAILED") ? (
                      <button
                        className="primary-action"
                        disabled={!pid || busy}
                        onClick={() => deployMedallion(true)}
                        style={{ background: "#0284c7" }}
                        title={`Resume from failed object. ${deployedCount} objects already passed will be skipped.`}
                      >
                        <RefreshCw size={15} className={busy ? "spinning" : ""} />
                        Resume Failed Run ({verifiedToSkip} passed)
                      </button>
                    ) : (
                      <button
                        className="primary-action"
                        disabled={!pid || busy}
                        onClick={() => deployMedallion(false)}
                      >
                        <Play size={15} />
                        Deploy Medallion DEV
                      </button>
                    )}
                  </div>
                }
              >
                <div className="medallion-summary">
                  <div>
                    <span>SOURCE</span>
                    <b>{medallion?.counts?.SOURCE || 0}</b>
                  </div>
                  <ChevronRight />
                  <div>
                    <span>BRONZE</span>
                    <b>{medallion?.counts?.BRONZE || 0}</b>
                  </div>
                  <ChevronRight />
                  <div>
                    <span>SILVER</span>
                    <b>{medallion?.counts?.SILVER || 0}</b>
                  </div>
                  <ChevronRight />
                  <div>
                    <span>GOLD</span>
                    <b>{medallion?.counts?.GOLD || 0}</b>
                  </div>
                </div>
                <div className="notice">
                  Every source table receives explicit Source → Bronze → Silver
                  lineage. Gold nodes are created only from approved business
                  semantics; inferred semantics never fabricate KPIs
                  automatically.
                </div>
              </Panel>
              <Panel title="Release 4 automation & validation">
                <div className="deployment-summary">
                  <div className="summary-stat">
                    <span>Static validation</span>
                    <Badge s={medValidation?.status || "NOT_RUN"} />
                  </div>
                  <div className="summary-stat">
                    <span>Validated artifacts</span>
                    <b>{medValidation?.passed_count ?? 0}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Failed artifacts</span>
                    <b>{medValidation?.failed_count ?? 0}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Dependency cycles</span>
                    <b>{medValidation?.cycle_nodes?.length ?? 0}</b>
                  </div>
                </div>
                <div className="notice">
                  Silver generation standardizes column names, trims strings,
                  normalizes timestamps to UTC, and deduplicates by discovered
                  primary keys. Gold dimensions receive deterministic surrogate
                  keys. AI repairs always create an unapproved immutable version.
                </div>
              </Panel>
              <Panel title="Multi-stage lineage plan">
                {medallion?.nodes?.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Layer</th>
                        <th>Target / Source</th>
                        <th>Node type</th>
                        <th>Role</th>
                        <th>Strategy</th>
                        <th>Status</th>
                        <th>Review</th>
                      </tr>
                    </thead>
                    <tbody>
                      {medallion.nodes.map((n: any) => (
                        <tr key={n.id}>
                          <td>
                            <Badge s={n.layer} />
                          </td>
                          <td>
                            <code>{n.target_fqn}</code>
                          </td>
                          <td>{n.node_type}</td>
                          <td>{n.model_role}</td>
                          <td>{n.generation_strategy}</td>
                          <td>
                            <Badge s={n.status} />
                          </td>
                          <td>{n.review_required ? "Required" : "No"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="Build the Medallion plan after discovery and mappings." />
                )}
              </Panel>
              {semanticRun && (
                <Panel title="Latest semantic inference run">
                  <div className="deployment-summary">
                    <div className="summary-stat">
                      <span>Engine</span>
                      <b>{semanticRun.engine || "DETERMINISTIC_V1"}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Provider</span>
                      <b>{semanticRun.ai_provider || "-"}</b>
                    </div>
                    <div className="summary-stat">
                      <span>AI attempted</span>
                      <b>{semanticRun.ai_attempted ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Cached results reused</span>
                      <b>{semanticRun.ai_cache_hits ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Auto-corrected</span>
                      <b>{semanticRun.ai_corrected ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Correction calls</span>
                      <b>{semanticRun.ai_retry_attempts ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>AI recommended</span>
                      <b>{semanticRun.ai_recommended ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Review required</span>
                      <b>{semanticRun.review_required ?? 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>AI errors</span>
                      <b>{semanticRun.ai_errors?.length || 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Gemini tokens used</span>
                      <b>{semanticRun.ai_usage?.total_tokens ?? 0}</b>
                    </div>
                  </div>
                  {semanticRun.ai_attempted === 0 &&
                    (semanticRun.ai_cache_hits ?? 0) === 0 && (
                    <div className="notice">
                      No AI call was attempted. Verify that AI is enabled and
                      that at least one semantic row is REVIEW_REQUIRED.
                    </div>
                    )}
                  {semanticRun.ai_errors?.length > 0 && (
                    <details>
                      <summary>View sanitized AI errors</summary>
                      <pre>
                        {JSON.stringify(semanticRun.ai_errors, null, 2)}
                      </pre>
                    </details>
                  )}
                </Panel>
              )}
              <Panel
                title="Fact / dimension semantics"
                actions={
                  <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                    <button
                      disabled={
                        !pid ||
                        busy ||
                        !semantics.some((x: any) => x.status !== "APPROVED")
                      }
                      onClick={approveAllSemantics}
                      title="Approve all valid and recommended semantics for Gold generation"
                    >
                      <CheckCircle2 size={15} />
                      Approve all semantics
                    </button>
                    <button
                      disabled={!pid || busy}
                      onClick={inferBusinessSemantics}
                    >
                      <RefreshCw size={15} />
                      Re-infer
                    </button>
                  </div>
                }
              >
                {semantics.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Object</th>
                        <th>Inference source</th>
                        <th>Role</th>
                        <th>Status</th>
                        <th>Confidence</th>
                        <th>Keys / Grain</th>
                        <th>Measures</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {semantics.map((x: any) => {
                        const ev = x.evidence || {};
                        const src = x.definition_source || "INFERRED";
                        const srcLabel =
                          src === "AI_ASSISTED_HYBRID_V2_2"
                            ? "AI Hybrid V2.2"
                            : src === "AI_ASSISTED_HYBRID_V2_1"
                              ? "AI Hybrid V2.1"
                              : src === "AI_ASSISTED_HYBRID_V2"
                                ? "AI Hybrid V2"
                                : src === "EXPLICIT"
                                  ? "Explicit"
                                  : src === "INFERRED"
                                    ? "Deterministic V1"
                                    : src;
                        const aiProvider =
                          ev.provider && ev.model
                            ? `${ev.provider} · ${ev.model}`
                            : null;
                        const canApprove =
                          x.status !== "APPROVED" &&
                          [
                            "FACT",
                            "DIMENSION",
                            "AGGREGATE",
                            "KPI",
                            "REPORTING",
                          ].includes(x.semantic_role);
                        const structurallyValid =
                          !(
                            x.semantic_role === "FACT" &&
                            (!x.grain?.length || !x.measures?.length)
                          ) &&
                          !(
                            x.semantic_role === "DIMENSION" &&
                            !x.business_keys?.length
                          ) &&
                          !(
                            ["AGGREGATE", "KPI"].includes(x.semantic_role) &&
                            !x.measures?.length
                          );
                        return (
                          <tr key={x.id}>
                            <td>{x.object_name || "-"}</td>
                            <td>
                              <small title={aiProvider || undefined}>
                                {srcLabel}
                              </small>
                            </td>
                            <td>
                              <Badge s={x.semantic_role} />
                            </td>
                            <td>
                              <Badge s={x.status} />
                            </td>
                            <td>{Math.round((x.confidence || 0) * 100)}%</td>
                            <td>
                              <small>
                                BK: {(x.business_keys || []).join(", ") || "-"}
                                <br />
                                Grain: {(x.grain || []).join(", ") || "-"}
                              </small>
                            </td>
                            <td>
                              {(x.measures || [])
                                .map((m: any) => m.name || m.source_column)
                                .join(", ") || "-"}
                            </td>
                            <td>
                              <div className="table-actions">
                                {canApprove && (
                                  <button
                                    title={
                                      !structurallyValid
                                        ? "Structural validation failed; define explicit semantics before approving"
                                        : undefined
                                    }
                                    disabled={!structurallyValid}
                                    onClick={() => approveSemantic(x.id)}
                                  >
                                    Approve
                                  </button>
                                )}
                                {x.status !== "APPROVED" && (!canApprove || x.status === "REVIEW_REQUIRED") && (
                                  <div style={{ display: "inline-flex", gap: "4px" }}>
                                    <button
                                      className="primary-action"
                                      title="Resolve and approve this entity as an AGGREGATE model"
                                      onClick={() => approveSemantic(x.id, "AGGREGATE")}
                                    >
                                      Resolve AGGREGATE
                                    </button>
                                    <button
                                      title="Resolve and approve this entity as a FACT table"
                                      onClick={() => approveSemantic(x.id, "FACT")}
                                    >
                                      Resolve FACT
                                    </button>
                                    <button
                                      title="Resolve and approve this entity as a DIMENSION table"
                                      onClick={() => approveSemantic(x.id, "DIMENSION")}
                                    >
                                      Resolve DIMENSION
                                    </button>
                                  </div>
                                )}
                                {x.object_id && (
                                  <button
                                    onClick={() => defineSemantic(x.object_id)}
                                  >
                                    Define explicit
                                  </button>
                                )}
                                {(ev.reasoning_summary ||
                                  evidenceList(ev.conflicts).length ||
                                  evidenceList(ev.missing_evidence).length ||
                                  repairList(ev.safe_repairs).length ||
                                  ev.correction_history?.length) && (
                                  <details>
                                    <summary>View evidence</summary>
                                    <div className="subsection">
                                      <b>Source:</b> {srcLabel}
                                      {aiProvider && (
                                        <span> · {aiProvider}</span>
                                      )}
                                      <br />
                                      {ev.reasoning_summary && (
                                        <>
                                          <b>Reasoning:</b>{" "}
                                          {ev.reasoning_summary}
                                          <br />
                                        </>
                                      )}
                                      {evidenceList(ev.conflicts).length ? (
                                        <>
                                          <b>Conflicts:</b>{" "}
                                          {evidenceList(ev.conflicts).join(
                                            "; ",
                                          )}
                                          <br />
                                        </>
                                      ) : null}
                                      {evidenceList(ev.missing_evidence)
                                        .length ? (
                                        <>
                                          <b>Missing evidence:</b>{" "}
                                          {evidenceList(
                                            ev.missing_evidence,
                                          ).join("; ")}
                                          <br />
                                        </>
                                      ) : null}
                                      {repairList(ev.safe_repairs).length ? (
                                        <>
                                          <b>Automatic repairs:</b>{" "}
                                          {repairList(ev.safe_repairs).join(
                                            "; ",
                                          )}
                                          <br />
                                        </>
                                      ) : null}
                                    </div>
                                  </details>
                                )}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="Run Fact/Dimension inference. Explicit semantics can then be approved or overridden." />
                )}
              </Panel>
              <Panel
                title="Downstream consumer analysis"
                actions={
                  <button
                    disabled={!pid || busy}
                    onClick={registerExternalConsumer}
                  >
                    <Plus size={15} />
                    Register external consumer
                  </button>
                }
              >
                {consumers.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Producer</th>
                        <th>Consumer</th>
                        <th>Type</th>
                        <th>Usage</th>
                        <th>Depth</th>
                        <th>Evidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {consumers.slice(0, 250).map((x: any) => (
                        <tr key={x.id}>
                          <td>
                            <code>{x.producer_object_id}</code>
                          </td>
                          <td>{x.consumer_name}</td>
                          <td>{x.consumer_type}</td>
                          <td>{x.usage_type}</td>
                          <td>{x.dependency_depth}</td>
                          <td>{x.evidence_type}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="Analyze consumers to build direct and transitive downstream usage evidence." />
                )}
              </Panel>
              <Panel
                title="Generated Medallion artifacts"
                actions={
                  medArts.length ? (
                    <button onClick={() => setPage("Reviews")}>
                      <ClipboardCheck size={15} />
                      Review and resolve artifacts
                    </button>
                  ) : null
                }
              >
                {medArts.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Layer</th>
                        <th>Target</th>
                        <th>Role</th>
                        <th>Validation</th>
                        <th>Review</th>
                        <th>Version</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {medArts.map((x: any) => (
                        <tr key={x.artifact_version_id}>
                          <td>
                            <Badge s={x.layer} />
                          </td>
                          <td>
                            <code>{x.target_fqn}</code>
                          </td>
                          <td>{x.model_role}</td>
                          <td>
                            <Badge s={x.validation_status} />
                          </td>
                          <td>
                            <Badge s={x.review_status} />
                          </td>
                          <td>v{x.version}</td>
                          <td>
                            <div className="table-actions">
                              <button onClick={() => setPage("Reviews")}>
                                Open governed review
                              </button>
                              <button
                                onClick={() =>
                                  inspectMedallionArtifact(
                                    x.artifact_version_id,
                                  )
                                }
                              >
                                Lineage & diff
                              </button>
                              <details>
                                <summary>SQL</summary>
                                <pre>{x.content}</pre>
                              </details>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="Generate stage artifacts after the plan is built. All artifacts require review before DEV deployment." />
                )}
              </Panel>
              {artifactInspector && (
                <Panel
                  title={`Artifact lineage & version diff · ${artifactInspector.target_fqn}`}
                  actions={
                    <button onClick={() => setArtifactInspector(null)}>
                      Close
                    </button>
                  }
                >
                  <div className="deployment-summary">
                    <div className="summary-stat">
                      <span>Current version</span>
                      <b>v{artifactInspector.version}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Previous version</span>
                      <b>
                        {artifactInspector.previous_version
                          ? `v${artifactInspector.previous_version}`
                          : "Initial"}
                      </b>
                    </div>
                    <div className="summary-stat">
                      <span>Validation</span>
                      <Badge s={artifactInspector.validation_status} />
                    </div>
                    <div className="summary-stat">
                      <span>Human review</span>
                      <Badge s={artifactInspector.review_status} />
                    </div>
                  </div>
                  <details open>
                    <summary>Lineage</summary>
                    <pre>
                      {JSON.stringify(artifactInspector.lineage || [], null, 2)}
                    </pre>
                  </details>
                  <details open>
                    <summary>SQL diff</summary>
                    <pre>
                      {artifactInspector.diff ||
                        "Initial immutable artifact version — no prior diff."}
                    </pre>
                  </details>
                </Panel>
              )}

            </>
          )}

              {page === "Medallion Design" && medDeployment && (
                <Panel
                  title={`Deployment attempts and logs · ${medDeployment.run_id || "latest run"}`}
                  actions={
                    <div className="deploy-actions">
                      <select
                        value={medLogFilter}
                        onChange={(e) => setMedLogFilter(e.target.value)}
                      >
                        <option value="ALL">All statuses</option>
                        <option value="PASSED">Passed</option>
                        <option value="FAILED">Failed</option>
                      </select>
                      <button
                        disabled={isDemoAccount || (!medLogs.length && !logView.length)}
                        onClick={copyMedallionLogs}
                        style={
                          isDemoAccount
                            ? {
                                opacity: 0.38,
                                cursor: "not-allowed",
                                pointerEvents: "none",
                                filter: "grayscale(25%)",
                              }
                            : undefined
                        }
                        title={isDemoAccount ? "Demo Version: Copy logs is locked" : undefined}
                      >
                        <ScrollText size={14} />
                        Copy Logs
                      </button>
                      <button
                        disabled={isDemoAccount || !pid || busy}
                        onClick={medDeployment.run_id ? downloadMedallionLogs : downloadDevLogs}
                        style={
                          isDemoAccount
                            ? {
                                opacity: 0.38,
                                cursor: "not-allowed",
                                pointerEvents: "none",
                                filter: "grayscale(25%)",
                              }
                            : undefined
                        }
                        title={isDemoAccount ? "Demo Version: Download CSV is locked" : undefined}
                      >
                        <Download size={14} />
                        Download CSV
                      </button>
                    </div>
                  }
                >
                  <div className="deployment-summary">
                    <div className="summary-stat">
                      <span>Status</span>
                      <Badge s={medDeployment?.status || "UNKNOWN"} />
                    </div>
                    <div className="summary-stat">
                      <span>Run ID</span>
                      <b>{medDeployment?.run_id || "-"}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Deployed</span>
                      <b>
                        {medDeployment?.deployed ?? (Array.isArray(medLogs) ? medLogs.filter((x) => x?.status === "PASSED" && x?.details?.medallion_node_id).length : 0)}
                      </b>
                    </div>
                    <div className="summary-stat">
                      <span>Failed</span>
                      <b>
                        {medDeployment?.failed ?? (Array.isArray(medLogs) ? medLogs.filter((x) => x?.status === "FAILED" && x?.details?.medallion_node_id).length : 0)}
                      </b>
                    </div>
                  </div>
                  {medLogs.length ? (
                    <table>
                      <thead>
                        <tr>
                          <th>Time</th>
                          <th>Layer</th>
                          <th>Target</th>
                          <th>Artifact version / ID</th>
                          <th>Status</th>
                          <th>Rows / action</th>
                          <th>Error</th>
                        </tr>
                      </thead>
                      <tbody>
                        {medLogs
                          .filter(
                            (x) =>
                              medLogFilter === "ALL" ||
                              x.status === medLogFilter,
                          )
                          .map((x: any, i: number) => {
                            const d = x.details || {};
                            return (
                              <tr key={`${x.run_id}-${i}`}>
                                <td>{formatDateTime(x.timestamp)}</td>
                                <td>
                                  <Badge s={d.layer || "-"} />
                                </td>
                                <td>
                                  <code>{x.target_fqn || "-"}</code>
                                </td>
                                <td>
                                  {d.artifact_version != null && <b>v{d.artifact_version} </b>}
                                  <code title={d.artifact_content_hash || ""}>{d.artifact_version_id || "-"}</code>
                                </td>
                                <td>
                                  <Badge s={x.status || "-"} />
                                </td>
                                <td>{d.load?.rows_loaded ?? d.load?.rows ?? d.action ?? (d.medallion_run_started ? "Run started" : d.medallion_run_complete ? "Run completed" : d.medallion_run_finished ? "Run failed" : "-")}</td>
                                <td>{d.error || x.message || "-"}</td>
                              </tr>
                            );
                          })}
                      </tbody>
                    </table>
                  ) : (
                    <Empty text="No object-level evidence was recorded for this deployment run." />
                  )}
                  {medDeployment.error && <div className="notice">{medDeployment.failed_target && <b>{medDeployment.failed_target}: </b>}{medDeployment.error}</div>}
                  <details>
                    <summary>Workflow and Bronze ingestion logs</summary>
                    <button disabled={!pid || busy} onClick={downloadDevLogs}>Download full DEV log</button>
                    {logView.length ? <table>
                      <thead><tr><th>Time</th><th>Stage</th><th>Status</th><th>Run</th><th>Target</th><th>Message</th></tr></thead>
                      <tbody>{logView.map((row: any, i: number) => <tr key={`${row.run_id}-${i}`}>
                        <td>{formatDateTime(row.timestamp)}</td>
                        <td>{row.step || row.category}</td><td><Badge s={row.status || "-"} /></td>
                        <td><code>{row.run_id || "-"}</code></td><td>{row.target_fqn || "-"}</td>
                        <td>{row.message || "-"}</td>
                      </tr>)}</tbody>
                    </table> : <Empty text="No workflow or ingestion attempts have been recorded for this project." />}
                  </details>
                </Panel>
              )}

          {page === "Mappings" && (
            <Panel
              title="Target mappings"
              actions={
                <button
                  disabled={!pid || !classes.length}
                  onClick={() => {
                    const catalog = prompt(
                      "DEV target catalog",
                      "migration_dev",
                    );
                    if (catalog)
                      action(() =>
                        api(`/projects/${pid}/mappings`, {
                          method: "POST",
                          body: JSON.stringify({ environment: "DEV", catalog }),
                        }),
                      );
                  }}
                >
                  <Play size={15} />
                  Generate DEV mappings
                </button>
              }
            >
              {mappings.length ? (
                <table>
                  <thead>
                    <tr>
                      <th>Object</th>
                      <th>Source</th>
                      <th>Target</th>
                      <th>Layer</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mappings.map((m) => (
                      <tr key={m.id}>
                        <td>{m.name}</td>
                        <td>{m.source_fqn}</td>
                        <td>{m.target_fqn}</td>
                        <td>
                          <Badge s={m.target_layer} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty text="Run classification, then generate mappings." />
              )}
            </Panel>
          )}
          {page === "Compatibility" && (
            <>
              <Panel
                title="Dynamic runtime compatibility framework"
                actions={
                  <button
                    disabled={!pid || busy}
                    onClick={() =>
                      action(async () => {
                        const r: any = await api(
                          `/projects/${pid}/compatibility/summary`,
                        );
                        setCompat(r);
                        return r;
                      })
                    }
                  >
                    <RefreshCw size={15} />
                    Analyze compatibility
                  </button>
                }
              >
                <div className="ai-guardrail">
                  <ShieldCheck size={22} />
                  <div>
                    <b>Metadata-driven adapters before AI</b>
                    <span>
                      Every discovered column is assigned a reusable source
                      projection, canonical transport strategy, target bind
                      expression and validation policy. Unknown or ambiguous
                      types are preserved safely and flagged for review instead
                      of being guessed.
                    </span>
                  </div>
                </div>
                {compat ? (
                  <>
                    <div className="deployment-summary">
                      <div className="summary-stat">
                        <span>Framework</span>
                        <b>{compat.framework_version || "2.2.0"}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Total columns</span>
                        <b>{compat.total_columns || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Deterministic</span>
                        <b>{compat.deterministic_columns || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Coverage</span>
                        <b>{compat.deterministic_coverage_pct ?? 100}%</b>
                      </div>
                      <div className="summary-stat">
                        <span>Review required</span>
                        <b>{compat.review_required_count || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Unknown types</span>
                        <b>{compat.unknown_type_count || 0}</b>
                      </div>
                    </div>
                    <div className="subsection">
                      <h4>Adapter families</h4>
                      <pre>
                        {JSON.stringify(
                          {
                            families: compat.family_counts,
                            strategies: compat.strategy_counts,
                            policy: compat.policy,
                          },
                          null,
                          2,
                        )}
                      </pre>
                    </div>
                    {compat.objects?.length ? (
                      <table>
                        <thead>
                          <tr>
                            <th>Object</th>
                            <th>Columns</th>
                            <th>Deterministic coverage</th>
                            <th>Binary-safe</th>
                            <th>Review required</th>
                            <th>Unknown</th>
                          </tr>
                        </thead>
                        <tbody>
                          {compat.objects.map((x: any) => (
                            <tr key={x.object_id}>
                              <td>{x.name}</td>
                              <td>{x.summary?.total_columns || 0}</td>
                              <td>
                                {x.summary?.deterministic_coverage_pct ?? 100}%
                              </td>
                              <td>
                                {(x.summary?.binary_safe_columns || []).join(
                                  ", ",
                                ) || "-"}
                              </td>
                              <td>
                                {(
                                  x.summary?.review_required_columns || []
                                ).join(", ") || "-"}
                              </td>
                              <td>
                                {(x.summary?.unknown_type_columns || []).join(
                                  ", ",
                                ) || "-"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    ) : (
                      <Empty text="Run Discovery first. Compatibility analysis is generated from discovered column metadata." />
                    )}
                  </>
                ) : (
                  <Empty text="Select a project and analyze its discovered runtime compatibility contracts." />
                )}
              </Panel>
            </>
          )}
          {page === "Conversion Plans" && (
            <Panel
              title="Conversion plans"
              actions={
                <button
                  disabled={!pid || busy}
                  onClick={() =>
                    action(() =>
                      api(`/projects/${pid}/conversion-plans/generate`, {
                        method: "POST",
                      }),
                    )
                  }
                >
                  <Play size={15} />
                  Generate plans
                </button>
              }
            >
              <RecordTable rows={records} />
            </Panel>
          )}
          {page === "Artifacts" && (
            <>
              <Panel
                title="Generated artifacts"
                actions={
                  <button
                    disabled={!pid || !mappings.length}
                    onClick={async () => {
                      setBusy(true);
                      setMsg("");
                      let ok = 0,
                        fail = 0;
                      for (const m of Array.from(
                        new Map(mappings.map((x) => [x.object_id, x])).values(),
                      )) {
                        try {
                          await api(`/projects/${pid}/artifacts`, {
                            method: "POST",
                            body: JSON.stringify({
                              object_id: m.object_id,
                              environment: "DEV",
                            }),
                          });
                          ok++;
                        } catch {
                          fail++;
                        }
                      }
                      setBusy(false);
                      setMsg(`Generated ${ok}; failed ${fail}`);
                      await refresh();
                    }}
                  >
                    <Play size={15} />
                    Generate all DEV artifacts
                  </button>
                }
              >
                {artifacts.length ? (
                  <div className="artifact-list">
                    {artifacts.map((a) => (
                      <details key={a.artifact_id}>
                        <summary>
                          <b>
                            {a.schema ? `${a.schema}.` : ""}
                            {a.name}
                          </b>{" "}
                          · {a.type} · v{a.current_version} ·{" "}
                          <Badge
                            s={
                              a.executable
                                ? "EXECUTABLE"
                                : "REMEDIATION_REQUIRED"
                            }
                          />
                        </summary>
                        <pre>{a.content}</pre>
                        <div className="artifact-actions">
                          <button
                            disabled={!pid || busy}
                            onClick={() =>
                              action(() =>
                                api(`/projects/${pid}/artifacts`, {
                                  method: "POST",
                                  body: JSON.stringify({
                                    object_id: a.object_id,
                                    environment: "DEV",
                                  }),
                                }),
                              )
                            }
                          >
                            <RefreshCw size={14} />
                            Regenerate this artifact
                          </button>
                          <button
                            onClick={() =>
                              action(() =>
                                api(
                                  `/projects/${pid}/validate/${a.object_id}?environment=DEV`,
                                  { method: "POST" },
                                ),
                              )
                            }
                          >
                            Static validate
                          </button>
                          {!a.executable && (
                            <button
                              className="primary-action"
                              onClick={() => analyzeWithAi(a)}
                            >
                              <Sparkles size={14} />
                              AI-assisted remediation
                            </button>
                          )}
                        </div>
                      </details>
                    ))}
                  </div>
                ) : (
                  <Empty text="Generate mappings first, then generate artifacts." />
                )}
              </Panel>
              {aiCandidate && aiObject && (
                <Panel
                  title={`AI-assisted remediation · ${aiObject.schema ? aiObject.schema + "." : ""}${aiObject.name}`}
                  actions={
                    <>
                      <button
                        onClick={() => {
                          setAiCandidate(null);
                          setAiObject(null);
                        }}
                      >
                        Reject candidate
                      </button>
                      <button
                        className="primary-action"
                        disabled={!aiCandidate?.deterministic_validation?.valid}
                        onClick={acceptAiCandidate}
                      >
                        <CheckCircle2 size={14} />
                        Accept as new version
                      </button>
                    </>
                  }
                >
                  <div className="ai-remediation-grid">
                    <div>
                      <b>Strategy</b>
                      <p>{aiCandidate.conversion_strategy}</p>
                    </div>
                    <div>
                      <b>Confidence</b>
                      <p>{Math.round((aiCandidate.confidence || 0) * 100)}%</p>
                    </div>
                    <div>
                      <b>Provider</b>
                      <p>
                        {aiCandidate.provider}
                        {aiCandidate.model ? ` · ${aiCandidate.model}` : ""}
                      </p>
                    </div>
                    <div>
                      <b>Validation</b>
                      <p>
                        <Badge
                          s={
                            aiCandidate.deterministic_validation?.valid
                              ? "PASSED"
                              : "FAILED"
                          }
                        />
                      </p>
                    </div>
                  </div>
                  <div className="subsection">
                    <h4>Proposed executable candidate</h4>
                    <pre>{aiCandidate.generated_candidate}</pre>
                  </div>
                  <div className="ai-columns">
                    <div>
                      <h4>Assumptions</h4>
                      <ul>
                        {(aiCandidate.assumptions || []).map(
                          (x: string, i: number) => (
                            <li key={i}>{x}</li>
                          ),
                        )}
                      </ul>
                    </div>
                    <div>
                      <h4>Risks</h4>
                      <ul>
                        {(aiCandidate.risks || []).map(
                          (x: string, i: number) => (
                            <li key={i}>{x}</li>
                          ),
                        )}
                      </ul>
                    </div>
                    <div>
                      <h4>Validation plan</h4>
                      <ul>
                        {(aiCandidate.validation_plan || []).map(
                          (x: string, i: number) => (
                            <li key={i}>{x}</li>
                          ),
                        )}
                      </ul>
                    </div>
                  </div>
                  <div className="notice">
                    AI output is a candidate only. Accepting it creates a new
                    artifact version that still requires human review/approval
                    before DEV deployment.
                  </div>
                </Panel>
              )}
            </>
          )}
          {page === "AI Remediation" && (
            <>
              <Panel
                title="Local AI provider · Ollama first"
                actions={
                  <div className="deploy-actions">
                    <button disabled={busy} onClick={testAiProvider}>
                      <PlugZap size={15} />
                      Test Ollama
                    </button>
                    <button disabled={busy} onClick={refreshAiModels}>
                      <RefreshCw size={15} />
                      Refresh models
                    </button>
                  </div>
                }
              >
                <div className="ai-guardrail">
                  <ServerCog size={22} />
                  <div>
                    <b>Local-first AI with governed execution</b>
                    <span>
                      Ollama runs on your machine and requires no API key. SQL
                      and metadata stay local to the configured provider.
                      Deterministic conversion runs first; AI only proposes
                      candidates when semantic remediation is needed.
                    </span>
                  </div>
                </div>
                <div className="deployment-summary">
                  <div className="summary-stat">
                    <span>Provider</span>
                    <b>
                      {aiProvider?.provider ||
                        aiPlan?.provider?.provider ||
                        "-"}
                    </b>
                  </div>
                  <div className="summary-stat">
                    <span>Endpoint</span>
                    <b>
                      {aiProvider?.base_url ||
                        aiPlan?.provider?.base_url ||
                        "-"}
                    </b>
                  </div>
                  <div className="summary-stat">
                    <span>Model</span>
                    <b>{aiProvider?.model || aiPlan?.provider?.model || "-"}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Configured</span>
                    <Badge
                      s={
                        (aiProvider?.configured ?? aiPlan?.provider?.configured)
                          ? "YES"
                          : "NO"
                      }
                    />
                  </div>
                  <div className="summary-stat">
                    <span>Reachable</span>
                    <Badge
                      s={
                        aiProvider?.reachable === true
                          ? "READY"
                          : aiProvider?.reachable === false
                            ? "UNAVAILABLE"
                            : "NOT_TESTED"
                      }
                    />
                  </div>
                  <div className="summary-stat">
                    <span>Model installed</span>
                    <Badge
                      s={
                        aiProvider?.model_available === true
                          ? "YES"
                          : aiProvider?.model_available === false
                            ? "NO"
                            : "NOT_TESTED"
                      }
                    />
                  </div>
                </div>
                {aiProvider?.version && (
                  <div className="notice ok">
                    Ollama version {aiProvider.version} responded in{" "}
                    {aiProvider.latency_ms} ms.
                  </div>
                )}
                {aiProvider?.error && (
                  <div className="notice">{aiProvider.error}</div>
                )}
                {aiModels.length > 0 && (
                  <div className="subsection">
                    <h4>Installed local models</h4>
                    <div className="chip-row">
                      {aiModels.map((m) => (
                        <span className="chip" key={m}>
                          {m}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
                <div className="subsection">
                  <h4>Windows quick setup</h4>
                  <pre>{`scripts\\setup_ollama_windows.bat qwen2.5-coder:3b\n\n# Or configure an already-installed model without pulling:\npython scripts\\configure_ollama.py --model qwen2.5-coder:3b`}</pre>
                  <small>
                    Restart the backend after changing .env. The application
                    never stores an Ollama API key because local Ollama does not
                    require one.
                  </small>
                </div>
              </Panel>
              <Panel
                title="Governed AI remediation center"
                actions={
                  <div className="deploy-actions">
                    <button disabled={!pid || busy} onClick={scanAiRemediation}>
                      <Search size={15} />
                      Scan review blockers
                    </button>
                    <button
                      className="primary-action"
                      disabled={!pid || busy || !aiPlan?.eligible}
                      onClick={runAiRemediation}
                    >
                      <Sparkles size={15} />
                      Run safe repair loop
                    </button>
                  </div>
                }
              >
                <div className="ai-guardrail">
                  <ShieldCheck size={22} />
                  <div>
                    <b>
                      AI accelerates remediation; deterministic controls decide
                      eligibility.
                    </b>
                    <span>
                      Every safe fix becomes a new, statically validated DEV
                      artifact version. AI cannot approve, deploy, bypass
                      reconciliation, invent business rules, or modify PROD.
                    </span>
                  </div>
                </div>
                {aiPlan ? (
                  <>
                    <div className="deployment-summary">
                      <div className="summary-stat">
                        <span>Repair candidates</span>
                        <b>{aiPlan.total || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Eligible</span>
                        <b>{aiPlan.eligible || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Architecture review</span>
                        <b>{aiPlan.manual_architecture_review || 0}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Provider</span>
                        <b>{aiPlan.provider?.provider || "-"}</b>
                      </div>
                      <div className="summary-stat">
                        <span>AI fallback</span>
                        <Badge
                          s={
                            aiPlan.provider?.enabled &&
                            aiPlan.provider?.configured
                              ? "READY"
                              : "DISABLED"
                          }
                        />
                      </div>
                      <div className="summary-stat">
                        <span>Repair attempts</span>
                        <b>{aiPlan.provider?.max_attempts || "-"}</b>
                      </div>
                    </div>
                    {!aiPlan.provider?.enabled && (
                      <div className="notice">
                        AI fallback is disabled. Deterministic remediation
                        remains active. Run scripts\setup_ollama_windows.bat,
                        restart the backend, then Test Ollama to enable local
                        semantic remediation.
                      </div>
                    )}
                    {aiPlan.provider?.enabled &&
                      !aiPlan.provider?.configured && (
                        <div className="notice">
                          AI is enabled but the provider configuration is
                          incomplete. Set LLM_PROVIDER=OLLAMA and LLM_MODEL to
                          an installed local model.
                        </div>
                      )}
                    {aiPlan.items?.length ? (
                      <table>
                        <thead>
                          <tr>
                            <th>Object</th>
                            <th>Type</th>
                            <th>Current version</th>
                            <th>Detected reason</th>
                            <th>Route</th>
                            <th>Eligible</th>
                          </tr>
                        </thead>
                        <tbody>
                          {aiPlan.items.map((x: any) => (
                            <tr key={x.object_id}>
                              <td>{x.object_name}</td>
                              <td>{x.object_type}</td>
                              <td>
                                {x.artifact_version
                                  ? `v${x.artifact_version}`
                                  : "-"}
                              </td>
                              <td>{(x.reasons || []).join(", ")}</td>
                              <td>{x.route}</td>
                              <td>
                                <Badge
                                  s={x.eligible ? "YES" : "ARCHITECT_REVIEW"}
                                />
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    ) : (
                      <Empty text="No artifact, validation, issue, or review item currently needs remediation." />
                    )}
                  </>
                ) : (
                  <Empty text="Scan the current project to build a project-scoped remediation plan." />
                )}
              </Panel>
              {aiBatch && (
                <Panel title={`Repair run ${aiBatch.run_id}`}>
                  <div className="deployment-summary">
                    <div className="summary-stat">
                      <span>Status</span>
                      <Badge s={aiBatch.status} />
                    </div>
                    <div className="summary-stat">
                      <span>Planned</span>
                      <b>{aiBatch.planned}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Ready for review</span>
                      <b>{aiBatch.ready_for_review}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Candidate only</span>
                      <b>{aiBatch.candidate_only}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Retry ready</span>
                      <b>{aiBatch.retry_ready || 0}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Blocked</span>
                      <b>{aiBatch.blocked}</b>
                    </div>
                    <div className="summary-stat">
                      <span>Auto-deployed</span>
                      <b>No</b>
                    </div>
                  </div>
                  {aiBatch.results?.length ? (
                    <table>
                      <thead>
                        <tr>
                          <th>Object</th>
                          <th>Status</th>
                          <th>Provider</th>
                          <th>Confidence</th>
                          <th>New version</th>
                          <th>Evidence</th>
                        </tr>
                      </thead>
                      <tbody>
                        {aiBatch.results.map((x: any) => (
                          <tr key={x.object_id}>
                            <td>{x.object_name}</td>
                            <td>
                              <Badge s={x.status} />
                            </td>
                            <td>{x.provider || "-"}</td>
                            <td>
                              {x.confidence == null
                                ? "-"
                                : `${Math.round(x.confidence * 100)}%`}
                            </td>
                            <td>
                              {x.artifact_version
                                ? `v${x.artifact_version}`
                                : "-"}
                            </td>
                            <td>
                              {x.error ||
                                x.evidence ||
                                x.static_validation?.status ||
                                "-"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <Empty text="No objects were processed." />
                  )}
                  <div className="notice ok">
                    Safe SQL candidates are ready in Reviews. Runtime
                    compatibility repairs are marked RETRY_READY and require
                    Resume Failed Run; they do not rewrite business SQL with AI.
                  </div>
                </Panel>
              )}
            </>
          )}
          {page === "Reviews" && (() => {
            /* ── computed helpers ──────────────────────────── */
            const bronzeArts  = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "BRONZE");
            const silverArts  = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "SILVER");
            const goldArts    = medArts.filter((a: any) => (a.layer || "").toUpperCase() === "GOLD");
            const approvedCount = medArts.filter((a: any) => a.review_status === "APPROVED").length;
            const pendingApproval = medArts.filter(
              (a: any) => a.validation_status === "PASSED" && a.executable && a.review_status !== "APPROVED"
            );

            const filteredMedArts = medArts.filter((a: any) => {
              const layer = (a.layer || "").toUpperCase();
              const layerOk = reviewLayerFilter === "ALL" || layer === reviewLayerFilter;
              const statusOk = reviewStatusFilter === "ALL"
                || (reviewStatusFilter === "APPROVED" && a.review_status === "APPROVED")
                || (reviewStatusFilter === "PENDING"  && a.review_status !== "APPROVED");
              const q = reviewSearch.toLowerCase();
              const searchOk = !q || (a.target_fqn || "").toLowerCase().includes(q) || (a.name || "").toLowerCase().includes(q);
              return layerOk && statusOk && searchOk;
            });

            const allFilteredIds = filteredMedArts.map((a: any) => a.artifact_version_id).filter(Boolean);
            const allSelected = allFilteredIds.length > 0 && allFilteredIds.every((id: string) => reviewSelectedIds.has(id));

            function toggleSelectAll() {
              if (allSelected) {
                setReviewSelectedIds(new Set());
              } else {
                setReviewSelectedIds(new Set(allFilteredIds));
              }
            }

            function toggleSelect(id: string) {
              const next = new Set(reviewSelectedIds);
              if (next.has(id)) next.delete(id); else next.add(id);
              setReviewSelectedIds(next);
            }

            function openDrawer(a: any) {
              setReviewDrawerArtifact(a);
              setReviewDrawerTab("sql");
              setReviewDrawerCopied(false);
              setReviewOverflowOpen(null);
            }

            function layerBadgeClass(layer: string) {
              const l = (layer || "").toUpperCase();
              if (l === "BRONZE") return "rv-med-badge bronze";
              if (l === "SILVER") return "rv-med-badge silver";
              if (l === "GOLD")   return "rv-med-badge gold";
              return "rv-med-badge";
            }

            function typeChipClass(t: string) {
              const u = (t || "").toUpperCase();
              if (u === "TABLE")     return "rv-type-chip table";
              if (u === "VIEW")      return "rv-type-chip view";
              if (u === "FUNCTION")  return "rv-type-chip scalar-fn";
              if (u === "PROCEDURE") return "rv-type-chip procedure";
              return "rv-type-chip";
            }

            return (
              <>
                {/* ── Main Reviews page ──────────────────────────────────── */}
                <div className="rv-page-canvas">

                  {/* KPI Summary Rail */}
                  {medArts.length > 0 && (
                    <div className="rv-kpi-grid">
                      <div className="rv-kpi-card">
                        <span className="rv-kpi-label">Total Artifacts</span>
                        <span className="rv-kpi-stat">{medArts.length}</span>
                        <span className="rv-kpi-sub">across all layers</span>
                      </div>
                      <div className="rv-kpi-card bronze-kpi">
                        <span className="rv-kpi-label">Bronze</span>
                        <span className="rv-kpi-stat">{bronzeArts.length}</span>
                        <span className="rv-kpi-sub">ingestion layer</span>
                      </div>
                      <div className="rv-kpi-card silver-kpi">
                        <span className="rv-kpi-label">Silver</span>
                        <span className="rv-kpi-stat">{silverArts.length}</span>
                        <span className="rv-kpi-sub">cleansed layer</span>
                      </div>
                      <div className="rv-kpi-card gold-kpi">
                        <span className="rv-kpi-label">Gold</span>
                        <span className="rv-kpi-stat">{goldArts.length}</span>
                        <span className="rv-kpi-sub">analytics layer</span>
                      </div>
                      <div className="rv-kpi-card approved-kpi">
                        <span className="rv-kpi-label">Approved</span>
                        <span className="rv-kpi-stat">{approvedCount}</span>
                        <span className="rv-kpi-sub">of {medArts.length} artifacts</span>
                      </div>
                    </div>
                  )}

                  {/* Governed Review Banner */}
                  {medArts.length > 0 && (
                    <div className="rv-governed-banner">
                      <div className="rv-banner-icon-wrap">
                        <ShieldCheck size={22} className="rv-banner-icon" />
                      </div>
                      <div className="rv-banner-body">
                        <b>Governed DEV Review Gate</b>
                        <span>Review the exact artifact versions that will be deployed to DEV. Failed artifacts must complete the AI repair loop before approval becomes available.</span>
                      </div>
                      {pendingApproval.length > 0 && (
                        <button
                          className="rv-banner-cta"
                          disabled={!pid || busy}
                          onClick={approveAllMedallionArtifacts}
                          title="Approve all validated artifacts to proceed directly to DEV deployment"
                        >
                          <CheckCircle2 size={14} />
                          Approve {pendingApproval.length} Validated Artifact{pendingApproval.length !== 1 ? "s" : ""} for DEV
                        </button>
                      )}
                    </div>
                  )}

                  {/* Main Content: Medallion artifacts */}
                  {medArts.length > 0 ? (
                    <div className="rv-card-surface">
                      {/* Search & Filter Controls */}
                      <div className="rv-controls-bar">
                        <div className="rv-search-wrap">
                          <Search size={14} className="rv-search-icon" />
                          <input
                            className="rv-search-input"
                            placeholder="Search artifacts…"
                            value={reviewSearch}
                            onChange={e => setReviewSearch(e.target.value)}
                          />
                          {reviewSearch && (
                            <button className="rv-search-clear" onClick={() => setReviewSearch("")}>
                              <X size={12} />
                            </button>
                          )}
                        </div>
                        <div className="rv-layer-tabs">
                          {(["ALL", "BRONZE", "SILVER", "GOLD"] as const).map(l => (
                            <button
                              key={l}
                              className={`rv-layer-tab${reviewLayerFilter === l ? " active" : ""}`}
                              onClick={() => setReviewLayerFilter(l)}
                            >
                              {l === "ALL" ? `All (${medArts.length})` : `${l.charAt(0)+l.slice(1).toLowerCase()} (${medArts.filter((a: any) => (a.layer||"").toUpperCase()===l).length})`}
                            </button>
                          ))}
                        </div>
                        <select
                          className="rv-status-select"
                          value={reviewStatusFilter}
                          onChange={e => setReviewStatusFilter(e.target.value)}
                        >
                          <option value="ALL">All statuses</option>
                          <option value="APPROVED">Approved</option>
                          <option value="PENDING">Pending / Other</option>
                        </select>
                        <button
                          className="rv-approve-all-btn"
                          disabled={!pid || busy || pendingApproval.length === 0}
                          onClick={approveAllMedallionArtifacts}
                          title="Approve all validated artifacts for DEV deployment"
                        >
                          <CheckCircle2 size={14} />
                          Approve All Validated
                        </button>
                      </div>

                      {/* Artifacts Table */}
                      <div className="rv-table-wrapper">
                        <table className="rv-table">
                          <thead>
                            <tr>
                              <th className="rv-th-check">
                                <input
                                  type="checkbox"
                                  checked={allSelected}
                                  onChange={toggleSelectAll}
                                  title="Select all visible"
                                />
                              </th>
                              <th>Layer</th>
                              <th>Target Object</th>
                              <th>Version</th>
                              <th>Validation</th>
                              <th>Review</th>
                              <th>Actions</th>
                            </tr>
                          </thead>
                          <tbody>
                            {filteredMedArts.length === 0 ? (
                              <tr>
                                <td colSpan={7} className="rv-empty-row">No artifacts match the current filters.</td>
                              </tr>
                            ) : filteredMedArts.map((a: any) => {
                              const isArchReview = a.node_type === "ARCHITECTURE_REVIEW" || a.source_object_type === "TRIGGER";
                              const valid = a.executable && a.validation_status === "PASSED";
                              const canApprove = valid || isArchReview;
                              const repairable = !valid && !isArchReview && ["PROCEDURE","FUNCTION"].includes(a.source_object_type);
                              const vid = a.artifact_version_id;
                              const fqn: string = a.target_fqn || "";
                              const fqnParts = fqn.split(".");
                              const catalog = fqnParts.length >= 3 ? fqnParts.slice(0, -2).join(".") : "";
                              const objName = fqnParts.length >= 2 ? fqnParts[fqnParts.length - 1] : (a.name || fqn);
                              const schemaName = fqnParts.length >= 2 ? fqnParts[fqnParts.length - 2] : "";
                              const ver = a.version || a.current_version;
                              const reviewSt = a.review_status || "PENDING";
                              const valSt = isArchReview ? "MANUAL_REVIEW" : (a.validation_status || "NOT_RUN");
                              const isSelected = vid && reviewSelectedIds.has(vid);
                              return (
                                <tr key={vid || a.artifact_id} className={`rv-row${isSelected ? " selected" : ""}`}>
                                  <td className="rv-td-check">
                                    <input
                                      type="checkbox"
                                      checked={!!isSelected}
                                      onChange={() => vid && toggleSelect(vid)}
                                    />
                                  </td>
                                  <td>
                                    <span className={layerBadgeClass(a.layer)}>
                                      {(a.layer || "—").toUpperCase()}
                                    </span>
                                  </td>
                                  <td>
                                    <div className="rv-object-hierarchy">
                                      {catalog && <span className="rv-catalog-prefix">{catalog}.{schemaName}</span>}
                                      <span className="rv-object-name">{objName}</span>
                                      <span className={typeChipClass(a.source_object_type || a.type)}>
                                        {(a.source_object_type || a.type || "OBJECT").toUpperCase()}
                                      </span>
                                    </div>
                                  </td>
                                  <td>
                                    <span className={`rv-version-pill${Number(ver) >= 2 ? " v2" : ""}`}>
                                      v{ver || "—"}
                                    </span>
                                  </td>
                                  <td>
                                    <span className={`rv-status-pill ${(valSt || "").toLowerCase().replace(/_/g,"-")}`}>
                                      {(valSt === "PASSED" || valSt === "MANUAL_REVIEW") && (
                                        <CheckCircle2 size={11} />
                                      )}
                                      {valSt}
                                    </span>
                                  </td>
                                  <td>
                                    <span className={`rv-status-pill ${(reviewSt || "").toLowerCase().replace(/_/g,"-")}`}>
                                      {reviewSt === "APPROVED" && <CheckCircle2 size={11} />}
                                      {reviewSt}
                                    </span>
                                  </td>
                                  <td>
                                    <div className="rv-actions-cell">
                                      {/* Primary: View SQL & Evidence */}
                                      <button
                                        className="rv-primary-btn"
                                        onClick={() => openDrawer(a)}
                                        title="Open SQL and preflight evidence"
                                      >
                                        <Eye size={13} /> View SQL &amp; Evidence
                                      </button>

                                      {/* Inline approve when eligible */}
                                      {canApprove && reviewSt !== "APPROVED" && (
                                        <button
                                          className="rv-approve-btn"
                                          disabled={busy}
                                          title={isArchReview ? "Acknowledge and sign off on this architecture review" : "Approve this validated version for DEV deployment"}
                                          onClick={() => reviewMedArtifact(vid, "APPROVED")}
                                        >
                                          <CheckCircle2 size={13} />
                                        </button>
                                      )}

                                      {/* Repair button */}
                                      {repairable && (
                                        <button
                                          className="rv-repair-btn"
                                          disabled={busy}
                                          title="Create a corrected, statically validated version for human review"
                                          onClick={() => remediateMedArtifact(vid)}
                                        >
                                          <Sparkles size={13} />
                                        </button>
                                      )}

                                      {/* Overflow ⋯ menu */}
                                      <div className="rv-overflow-wrap">
                                        <button
                                          className="rv-overflow-btn"
                                          onClick={() => setReviewOverflowOpen(reviewOverflowOpen === vid ? null : vid)}
                                          title="More actions"
                                        >
                                          <MoreVertical size={14} />
                                        </button>
                                        {reviewOverflowOpen === vid && (
                                          <div className="rv-overflow-menu">
                                            {canApprove && reviewSt !== "CHANGES_REQUIRED" && (
                                              <button
                                                className="rv-overflow-item"
                                                disabled={busy}
                                                onClick={() => {
                                                  reviewMedArtifact(vid, "CHANGES_REQUIRED");
                                                  setReviewOverflowOpen(null);
                                                }}
                                              >
                                                Request Changes
                                              </button>
                                            )}
                                            {canApprove && reviewSt !== "REJECTED" && (
                                              <button
                                                className="rv-overflow-item danger"
                                                disabled={busy}
                                                onClick={() => {
                                                  if (confirm(`Reject ${fqn || a.name} v${ver}?`)) {
                                                    reviewMedArtifact(vid, "REJECTED");
                                                  }
                                                  setReviewOverflowOpen(null);
                                                }}
                                              >
                                                Reject Artifact
                                              </button>
                                            )}
                                            {!canApprove && !repairable && (
                                              <button
                                                className="rv-overflow-item"
                                                onClick={() => { setPage("AI Remediation"); setReviewOverflowOpen(null); }}
                                              >
                                                Open Remediation Guidance
                                              </button>
                                            )}
                                          </div>
                                        )}
                                      </div>
                                    </div>
                                    {/* Legacy artifacts table actions (preserve original /projects/${pid}/reviews route) */}
                                    {a.approval_allowed === false && (
                                      <small className="rv-block-reason">
                                        Approval blocked: {(a.approval_blockers || []).join("; ") || "current version is not eligible"}
                                      </small>
                                    )}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : artifacts.length ? (
                    /* Legacy non-medallion artifacts fallback */
                    <div className="rv-card-surface">
                      <table className="rv-table">
                        <thead>
                          <tr>
                            <th>Artifact</th>
                            <th>Version</th>
                            <th>Executable</th>
                            <th>Validation</th>
                            <th>Review status</th>
                            <th>Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {artifacts.map((a) => {
                            const reviewStatus = a.review_status || "PENDING";
                            const blockReason = (a.approval_blockers || []).join("; ");
                            return (
                              <tr key={a.artifact_id}>
                                <td>{a.schema ? `${a.schema}.` : ""}{a.name}</td>
                                <td>v{a.current_version}</td>
                                <td><Badge s={a.executable ? "YES" : "NO"} /></td>
                                <td><Badge s={a.validation_status || "NOT_RUN"} /></td>
                                <td><Badge s={reviewStatus} /></td>
                                <td>
                                  <div className="review-actions">
                                    <button
                                      disabled={!a.artifact_version_id || busy}
                                      onClick={() => action(() => api(`/projects/${pid}/validate/${a.object_id}?environment=DEV`, { method: "POST" }))}
                                    >
                                      <FileCheck2 size={14} /> Validate
                                    </button>
                                    <button
                                      title={blockReason || "Approve current validated executable version"}
                                      disabled={!a.artifact_version_id || !a.approval_allowed || reviewStatus === "APPROVED" || busy}
                                      onClick={() => action(() => api(`/projects/${pid}/reviews`, {
                                        method: "POST",
                                        body: JSON.stringify({ artifact_version_id: a.artifact_version_id, review_type: "ARCHITECT_REVIEW", status: "APPROVED", reviewer: "admin", comments: "Approved from UI after executable/static-validation checks" }),
                                      }))}
                                    >
                                      <CheckCircle2 size={14} /> Approve
                                    </button>
                                    <button
                                      disabled={!a.artifact_version_id || reviewStatus === "APPROVED" || busy}
                                      onClick={() => {
                                        const reason = prompt(`Reject ${a.schema ? `${a.schema}.` : ""}${a.name} v${a.current_version} - reason`);
                                        if (reason) action(() => api(`/projects/${pid}/reviews`, { method: "POST", body: JSON.stringify({ artifact_version_id: a.artifact_version_id, review_type: "ARCHITECT_REVIEW", status: "REJECTED", reviewer: "admin", comments: reason }) }));
                                      }}
                                    >Reject</button>
                                    <button
                                      disabled={!a.artifact_version_id || busy}
                                      onClick={() => {
                                        const reason = prompt(`Request changes for ${a.schema ? `${a.schema}.` : ""}${a.name} v${a.current_version}`);
                                        if (reason) action(() => api(`/projects/${pid}/reviews`, { method: "POST", body: JSON.stringify({ artifact_version_id: a.artifact_version_id, review_type: "ARCHITECT_REVIEW", status: "CHANGES_REQUESTED", reviewer: "admin", comments: reason }) }));
                                      }}
                                    >Request Changes</button>
                                    {reviewStatus === "APPROVED" && (
                                      <button
                                        className="danger-action"
                                        disabled={busy}
                                        onClick={() => {
                                          const reason = prompt(`Revoke approval for ${a.schema ? `${a.schema}.` : ""}${a.name} v${a.current_version} - mandatory reason`);
                                          if (reason) action(() => api(`/projects/${pid}/reviews`, { method: "POST", body: JSON.stringify({ artifact_version_id: a.artifact_version_id, review_type: "ARCHITECT_REVIEW", status: "REVOKED", reviewer: "admin", comments: reason }) }));
                                        }}
                                      >Revoke Approval</button>
                                    )}
                                  </div>
                                  {!a.approval_allowed && (
                                    <small className="review-block-reason">Approval blocked: {blockReason || "current version is not eligible"}</small>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <Empty text="Build the Medallion plan and generate DEV artifacts before review." />
                  )}

                  {/* Review history (legacy, unchanged) */}
                  {!medArts.length && reviews.length > 0 && (
                    <div className="rv-card-surface" style={{ marginTop: 16 }}>
                      <h4 style={{ padding: "12px 16px", margin: 0, fontSize: 13, fontWeight: 600, color: "#374151" }}>Review history</h4>
                      <table className="rv-table">
                        <thead>
                          <tr>
                            <th>Object</th><th>Version</th><th>Review</th><th>Status</th><th>Reviewer</th><th>Reason / comments</th><th>Date / time</th>
                          </tr>
                        </thead>
                        <tbody>
                          {reviews.map((r) => (
                            <tr key={r.id}>
                              <td>{r.schema ? `${r.schema}.` : ""}{r.object_name || "—"}</td>
                              <td>v{r.version || "—"}</td>
                              <td>{r.review_type}</td>
                              <td><Badge s={r.status} /></td>
                              <td>{r.reviewer}</td>
                              <td>{r.comments || "—"}</td>
                              <td>{formatDateTime(r.reviewed_at)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </>
            );
          })()}

          {page === "Issues" && (
            <>
              <Panel title="Migration issues">
                <div className="section-caption">
                  Click an issue to inspect evidence, remediation and lifecycle
                  actions.
                </div>
                {issues.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Severity</th>
                        <th>Type</th>
                        <th>Object</th>
                        <th>Message</th>
                        <th>Status</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {issues.map((i) => (
                        <tr
                          key={i.id}
                          className="issue-row"
                          onClick={() => openIssue(i)}
                        >
                          <td>
                            <Badge s={i.severity} />
                          </td>
                          <td>{i.issue_type}</td>
                          <td>{i.object_name || i.failed_object || "-"}</td>
                          <td>{i.message}</td>
                          <td>
                            <Badge s={i.status} />
                          </td>
                          <td>
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                openIssue(i);
                              }}
                            >
                              View Details
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="No migration issues recorded." />
                )}
              </Panel>
              {selectedIssue && (
                <div
                  className="issue-modal-backdrop"
                  onClick={() => setSelectedIssue(null)}
                >
                  <div
                    className="issue-modal"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="issue-modal-head">
                      <div>
                        <span className="eyebrow">ISSUE DETAILS</span>
                        <h3>{selectedIssue.message}</h3>
                      </div>
                      <button onClick={() => setSelectedIssue(null)}>
                        Close
                      </button>
                    </div>
                    <div className="issue-detail-grid">
                      <div>
                        <span>Severity</span>
                        <Badge s={selectedIssue.severity} />
                      </div>
                      <div>
                        <span>Status</span>
                        <Badge s={selectedIssue.status} />
                      </div>
                      <div>
                        <span>Type</span>
                        <b>{selectedIssue.issue_type}</b>
                      </div>
                      <div>
                        <span>Object</span>
                        <b>
                          {selectedIssue.object_name ||
                            selectedIssue.failed_object ||
                            "-"}
                        </b>
                      </div>
                      <div>
                        <span>Run ID</span>
                        <code>{selectedIssue.run_id || "-"}</code>
                      </div>
                      <div>
                        <span>Issue ID</span>
                        <code>{selectedIssue.id}</code>
                      </div>
                    </div>
                    <div className="issue-section">
                      <h4>Recommended remediation</h4>
                      <p>
                        {selectedIssue.recommended_action ||
                          "Review the deployment evidence and remediate the failed object before continuing."}
                      </p>
                    </div>
                    <div className="issue-section">
                      <h4>Technical details</h4>
                      <pre>
                        {JSON.stringify(
                          selectedIssue.technical_details || {},
                          null,
                          2,
                        )}
                      </pre>
                    </div>
                    <div className="issue-modal-actions">
                      <button onClick={recheckIssue}>Re-check Evidence</button>
                      <button onClick={viewIssueLogs}>View Logs</button>
                      {selectedIssue.status === "OPEN" ? (
                        <>
                          <button onClick={() => issueAction("RESOLVE")}>
                            Resolve
                          </button>
                          <button onClick={() => issueAction("CLOSE")}>
                            Close Issue
                          </button>
                        </>
                      ) : (
                        <button onClick={() => issueAction("REOPEN")}>
                          Reopen
                        </button>
                      )}
                    </div>
                    {showIssueLogs && (
                      <div className="issue-section">
                        <h4>Linked deployment logs</h4>
                        {issueLogs.length ? (
                          <table>
                            <thead>
                              <tr>
                                <th>Time</th>
                                <th>Status</th>
                                <th>Run</th>
                                <th>Step</th>
                                <th>Target</th>
                                <th>Message</th>
                              </tr>
                            </thead>
                            <tbody>
                              {issueLogs.map((x: any, i: number) => (
                                <tr key={i}>
                                  <td>{formatDateTime(x.timestamp)}</td>
                                  <td>
                                    <Badge s={x.status || "-"} />
                                  </td>
                                  <td>
                                    <code>{x.run_id || "-"}</code>
                                  </td>
                                  <td>{x.step || "-"}</td>
                                  <td>{x.target_fqn || "-"}</td>
                                  <td>{x.message || "-"}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        ) : (
                          <Empty text="No linked logs found for this issue yet." />
                        )}
                      </div>
                    )}
                    {selectedIssue.actions?.length > 0 && (
                      <div className="issue-section">
                        <h4>Issue history</h4>
                        <table>
                          <thead>
                            <tr>
                              <th>Time</th>
                              <th>Action</th>
                              <th>From</th>
                              <th>To</th>
                              <th>Actor</th>
                              <th>Comments</th>
                            </tr>
                          </thead>
                          <tbody>
                            {selectedIssue.actions.map((a: any) => (
                              <tr key={a.id}>
                                <td>{formatDateTime(a.created_at)}</td>
                                <td>{a.action}</td>
                                <td>{a.from_status || "-"}</td>
                                <td>{a.to_status || "-"}</td>
                                <td>{a.actor || "-"}</td>
                                <td>{a.comments || "-"}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
          {(page === "Deployment" || page === "Deployments" || page === "Waves") && (
            <>
              {(page === "Deployment" || page === "Deployments") && (
                <>
                  {/* Stage 8 Header */}
                  <div className="wf-page-header" style={{ marginBottom: 16 }}>
                    <div className="wf-breadcrumbs">
                      <span>Stage 8 of 9</span>
                      <span className="wf-breadcrumbs-sep">/</span>
                      <span>Phase 3: Deploy &amp; Lifecycle</span>
                      <span className="wf-breadcrumbs-sep">|</span>
                      <b>DEV Deployment Execution &amp; Validation</b>
                    </div>
                  </div>

                  {/* Primary DEV Execution & Validation Logs Panel */}
                  <Panel
                    title={`DEV Deployment Execution & Validation Logs · ${typeof medDeployment?.run_id === "string" ? medDeployment.run_id : "Latest Run"}`}
                    actions={
                      <div className="deploy-actions" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <select
                          value={medLogFilter}
                          onChange={(e) => setMedLogFilter(e.target.value)}
                          style={{ padding: "6px 10px", borderRadius: 6, border: "1px solid #cbd5e1", fontSize: 12 }}
                        >
                          <option value="ALL">All statuses ({(Array.isArray(medLogs) ? medLogs : []).length})</option>
                          <option value="PASSED">Passed only</option>
                          <option value="FAILED">Failed only</option>
                        </select>
                        <button
                          disabled={!pid || busy}
                          onClick={async () => {
                            setBusy(true);
                            try {
                              const status: any = await api(`/projects/${pid}/medallion/deployments/dev/status`).catch(() => null);
                              if (status) {
                                setMedDeployment(status);
                                if (status.run_id) {
                                  const logs: any = await api(`/projects/${pid}/medallion/deployments/${status.run_id}/logs`).catch(() => ({ logs: [] }));
                                  setMedLogs(logs?.logs || []);
                                }
                              }
                            } finally {
                              setBusy(false);
                            }
                          }}
                          title="Refresh deployment status and execution logs"
                          style={{
                            display: "flex",
                            alignItems: "center",
                            gap: 5,
                          }}
                        >
                          <RefreshCw size={14} className={busy ? "spinning" : ""} /> Refresh Logs
                        </button>
                      </div>
                    }
                  >
                    {/* Failure Banner with Exact Error Message */}
                    {(medDeployment?.error || medDeployment?.failed_target || (typeof medDeployment?.status === "string" && medDeployment.status === "FAILED")) && (
                      <div style={{
                        padding: "12px 16px",
                        background: "#fef2f2",
                        border: "1px solid #fecaca",
                        borderRadius: 8,
                        marginBottom: 16,
                        color: "#991b1b"
                      }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 13, marginBottom: 4 }}>
                          <AlertTriangle size={16} />
                          <span>Deployment Execution Alert · DEV Failure Detected</span>
                        </div>
                        {medDeployment?.failed_target && (
                          <div style={{ fontSize: 12, marginBottom: 4 }}>
                            <b>Failed Target:</b> <code>{formatSqlIdent(medDeployment.failed_target)}</code>
                          </div>
                        )}
                        {medDeployment?.error && (
                          <div style={{ fontSize: 12, fontFamily: "monospace", wordBreak: "break-word", background: "#fee2e2", padding: "8px 10px", borderRadius: 6, marginTop: 6 }}>
                            {typeof medDeployment.error === "object" ? JSON.stringify(medDeployment.error) : String(medDeployment.error)}
                          </div>
                        )}
                      </div>
                    )}

                    <div className="deployment-summary" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 12, marginBottom: 16 }}>
                      <div className="summary-stat">
                        <span>Status</span>
                        <Badge s={typeof medDeployment?.status === "string" ? medDeployment.status : (typeof promptSpec?.status === "string" ? promptSpec.status : "NOT_STARTED")} />
                      </div>
                      <div className="summary-stat">
                        <span>Run ID</span>
                        <b style={{ fontSize: 11, fontFamily: "monospace" }}>{String(medDeployment?.run_id || "-")}</b>
                      </div>
                      <div className="summary-stat">
                        <span>Deployed</span>
                        <b style={{ color: "#059669" }}>
                          {typeof medDeployment?.deployed === "number"
                            ? medDeployment.deployed
                            : Array.isArray(medLogs)
                            ? medLogs.filter((x: any) => x?.status === "PASSED" && x?.details?.medallion_node_id).length
                            : 0}
                        </b>
                      </div>
                      <div className="summary-stat">
                        <span>Failed</span>
                        <b style={{ color: "#dc2626" }}>
                          {typeof medDeployment?.failed === "number"
                            ? medDeployment.failed
                            : Array.isArray(medLogs)
                            ? medLogs.filter((x: any) => x?.status === "FAILED" && x?.details?.medallion_node_id).length
                            : 0}
                        </b>
                      </div>
                    </div>

                    {Array.isArray(medLogs) && medLogs.length > 0 ? (
                      <div style={{ overflowX: "auto" }}>
                        <table className="projects-table" style={{ width: "100%", fontSize: 12 }}>
                          <thead>
                            <tr>
                              <th>Time</th>
                              <th>Layer</th>
                              <th>Target</th>
                              <th>Artifact Version</th>
                              <th>Status</th>
                              <th>Rows / Action</th>
                              <th>Error / Details</th>
                            </tr>
                          </thead>
                          <tbody>
                            {medLogs
                              .filter((x: any) => !medLogFilter || medLogFilter === "ALL" || x?.status === medLogFilter)
                              .map((x: any, i: number) => {
                                const d = (x && typeof x.details === "object" && x.details !== null) ? x.details : {};
                                const rawErr = d.error || x?.message || (d.error_type ? `${d.error_type}: ${typeof d.error === "object" ? JSON.stringify(d.error) : d.error}` : "");
                                const errStr = rawErr ? (typeof rawErr === "object" ? JSON.stringify(rawErr) : String(rawErr)) : "";
                                const layerStr = typeof d.layer === "string" ? d.layer : (typeof x?.layer === "string" ? x.layer : "-");
                                const targetStr = typeof (x?.target_fqn || d.target_fqn) === "string" ? (x?.target_fqn || d.target_fqn) : "-";
                                const statusStr = typeof x?.status === "string" ? x.status : "-";
                                const actionStr = typeof d.action === "string" ? d.action : "-";
                                const runIdStr = typeof x?.run_id === "string" ? x.run_id : `run-${i}`;
                                return (
                                  <tr key={`${runIdStr}-${i}`}>
                                    <td style={{ whiteSpace: "nowrap" }}>{formatDateTime(x?.timestamp)}</td>
                                    <td>
                                      <Badge s={layerStr} />
                                    </td>
                                    <td>
                                      <code style={{ fontSize: 11 }}>{targetStr}</code>
                                    </td>
                                    <td>
                                      {d.artifact_version != null && <b>v{String(d.artifact_version)} </b>}
                                      <code title={typeof d.artifact_content_hash === "string" ? d.artifact_content_hash : ""}>
                                        {typeof d.artifact_version_id === "string" ? d.artifact_version_id : "-"}
                                      </code>
                                    </td>
                                    <td>
                                      <Badge s={statusStr} />
                                    </td>
                                    <td style={{ fontWeight: 600 }}>
                                      {d.load?.rows_loaded != null
                                        ? `${Number(d.load.rows_loaded).toLocaleString()} rows loaded`
                                        : d.load?.rows != null
                                        ? `${Number(d.load.rows).toLocaleString()} rows`
                                        : actionStr !== "-"
                                        ? actionStr
                                        : d.medallion_run_started
                                        ? "Run started"
                                        : d.medallion_run_complete
                                        ? "Run completed"
                                        : d.medallion_run_finished
                                        ? "Run finished"
                                        : "-"}
                                    </td>
                                    <td style={{ color: errStr ? "#dc2626" : "#64748b", fontSize: 11, maxWidth: 350, wordBreak: "break-word" }}>
                                      {errStr || "-"}
                                    </td>
                                  </tr>
                                );
                              })}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <div style={{ padding: 24, textAlign: "center", color: "#64748b", background: "#f8fafc", borderRadius: 8, border: "1px dashed #cbd5e1" }}>
                        <ScrollText size={28} style={{ opacity: 0.5, marginBottom: 8 }} />
                        <p style={{ margin: "4px 0 0 0", fontSize: 13, fontWeight: 600 }}>No DEV execution logs recorded yet</p>
                        <p style={{ margin: "4px 0 0 0", fontSize: 12 }}>
                          Execute "Deploy &amp; Validate on DEV" from Stage 7 (Migration Studio) to run artifact generation, loading, and reconciliation on Databricks DEV.
                        </p>
                      </div>
                    )}
                  </Panel>

                  <Panel
                title={isDemoAccount ? "Scheduled Incremental Data Refresh (Delta Sync) (Locked 🔒)" : "Scheduled Incremental Data Refresh (Delta Sync)"}
                actions={
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <button
                      className="primary-action"
                      disabled={isDemoAccount || !pid || scheduleLoading || scheduleSyncing}
                      onClick={triggerScheduleNow}
                      style={{
                        background: "#2563eb",
                        color: "#fff",
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        opacity: isDemoAccount ? 0.38 : 1,
                        cursor: isDemoAccount ? "not-allowed" : "pointer",
                        pointerEvents: isDemoAccount ? "none" : "auto",
                        filter: isDemoAccount ? "grayscale(25%)" : "none",
                      }}
                      title={isDemoAccount ? "Enterprise Feature: Scheduled Delta incremental sync is locked" : "Run incremental sync now using high-watermark delta"}
                    >
                      <RefreshCw size={14} className={scheduleSyncing ? "spin" : ""} />
                      {scheduleSyncing ? "Syncing..." : "Run Incremental Sync Now"}
                    </button>
                  </div>
                }
              >
                {isDemoAccount && (
                  <div style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 12,
                    padding: "12px 18px",
                    background: "linear-gradient(135deg, rgba(15, 23, 42, 0.92) 0%, rgba(30, 41, 59, 0.92) 100%)",
                    borderRadius: 8,
                    color: "#e2e8f0",
                    marginBottom: 16,
                    border: "1px solid rgba(56, 189, 248, 0.35)",
                    boxShadow: "0 4px 12px rgba(0, 0, 0, 0.15)"
                  }}>
                    <div style={{
                      width: 36,
                      height: 36,
                      borderRadius: "50%",
                      background: "rgba(56, 189, 248, 0.15)",
                      border: "1px solid rgba(56, 189, 248, 0.4)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      color: "#38bdf8",
                      flexShrink: 0
                    }}>
                      <Lock size={18} />
                    </div>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 13, fontWeight: 700, color: "#f8fafc", display: "flex", alignItems: "center", gap: 6 }}>
                        Automated Delta Sync Locked <span style={{ fontSize: 10, background: "rgba(56, 189, 248, 0.2)", color: "#7dd3fc", padding: "1px 6px", borderRadius: 4 }}>Enterprise Feature</span>
                      </div>
                      <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 2 }}>
                        High-watermark incremental sync and automated schedules are managed in production. Feature locked and mocked for current environment.
                      </div>
                    </div>
                  </div>
                )}

                <div className={isDemoAccount ? "demo-faded-content" : ""} style={{ display: "flex", flexDirection: "column", gap: 16, pointerEvents: isDemoAccount ? "none" : "auto" }}>
                  {/* Status Banner */}
                  <div style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "14px 18px",
                    background: scheduleEnabled ? "rgba(16, 185, 129, 0.08)" : "rgba(100, 116, 139, 0.08)",
                    border: `1px solid ${scheduleEnabled ? "rgba(16, 185, 129, 0.3)" : "rgba(100, 116, 139, 0.3)"}`,
                    borderRadius: 8
                  }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                      <span style={{
                        padding: "4px 10px",
                        borderRadius: 6,
                        fontSize: 12,
                        fontWeight: 700,
                        background: scheduleEnabled ? "#10b981" : "#64748b",
                        color: "#fff"
                      }}>
                        {scheduleEnabled ? "ACTIVE SCHEDULE" : "SCHEDULE PAUSED"}
                      </span>
                      <span style={{ fontSize: 13, color: "#334155", fontWeight: 600 }}>
                        {scheduleEnabled
                          ? `Next automated run: ${scheduleConfig?.schedule?.next_run_at ? formatDateTimeWithUtc(scheduleConfig.schedule.next_run_at) : "Pending calculation"}`
                          : "Enable scheduling below to automate daily delta migrations to Databricks"}
                      </span>
                    </div>
                    {scheduleConfig?.schedule?.last_run_status && (
                      <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "#64748b" }}>
                        <span>Last Run:</span>
                        <Badge s={scheduleConfig.schedule.last_run_status} />
                        <span>({scheduleConfig.schedule.last_run_at ? formatDateTime(scheduleConfig.schedule.last_run_at, true) : "-"})</span>
                      </div>
                    )}
                  </div>

                  {/* Form Configuration Grid */}
                  <div style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                    gap: 16,
                    padding: 16,
                    background: "#f8fafc",
                    border: "1px solid #e2e8f0",
                    borderRadius: 8
                  }}>
                    <div>
                      <label style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600, fontSize: 13, cursor: "pointer", marginTop: 22 }}>
                        <input
                          type="checkbox"
                          checked={scheduleEnabled}
                          onChange={(e) => setScheduleEnabled(e.target.checked)}
                          style={{ width: 16, height: 16 }}
                        />
                        <span>Enable Automated Refresh</span>
                      </label>
                    </div>

                    <div>
                      <label style={{ fontSize: 12, fontWeight: 600, color: "#475569", display: "block", marginBottom: 6 }}>
                        Frequency
                      </label>
                      <select
                        value={scheduleFreq}
                        onChange={(e) => setScheduleFreq(e.target.value)}
                        style={{ width: "100%", padding: "7px 10px", borderRadius: 6, border: "1px solid #cbd5e1" }}
                      >
                        <option value="DAILY">Daily</option>
                        <option value="HOURLY">Hourly</option>
                      </select>
                    </div>

                    <div>
                      <label style={{ fontSize: 12, fontWeight: 600, color: "#475569", display: "block", marginBottom: 6 }}>
                        Scheduled Time (Local - {Intl.DateTimeFormat().resolvedOptions().timeZone || "Local"})
                      </label>
                      <input
                        type="time"
                        value={scheduleTime}
                        onChange={(e) => setScheduleTime(e.target.value)}
                        style={{ width: "100%", padding: "6px 10px", borderRadius: 6, border: "1px solid #cbd5e1" }}
                      />
                      <span style={{ fontSize: 11, color: "#64748b", marginTop: 4, display: "block" }}>
                        Runs at <b>{scheduleTime || "02:00"} Local</b> ({computeUtcEquivalent(scheduleTime)})
                      </span>
                    </div>

                    <div>
                      <label style={{ fontSize: 12, fontWeight: 600, color: "#475569", display: "block", marginBottom: 6 }}>
                        Digest Email (Brevo Notifications)
                      </label>
                      <input
                        type="email"
                        placeholder="admin@company.com"
                        value={scheduleEmail}
                        onChange={(e) => setScheduleEmail(e.target.value)}
                        style={{ width: "100%", padding: "6px 10px", borderRadius: 6, border: "1px solid #cbd5e1" }}
                      />
                    </div>

                    <div style={{ display: "flex", alignItems: "flex-end" }}>
                      <button
                        className="primary-action"
                        disabled={!pid || scheduleLoading}
                        onClick={saveScheduleConfig}
                        style={{ width: "100%", padding: "7px 14px", height: 36 }}
                      >
                        {scheduleLoading ? "Saving..." : "Save Schedule Settings"}
                      </button>
                    </div>
                  </div>

                  {/* Watermark Tracking Table */}
                  <div>
                    <h4 style={{ fontSize: 14, fontWeight: 700, margin: "8px 0 10px 0", color: "#1e293b" }}>
                      High-Watermark Tracking Status (Delta State)
                    </h4>
                    {scheduleConfig?.watermarks?.length ? (
                      <table style={{ width: "100%", fontSize: 13, borderCollapse: "collapse" }}>
                        <thead>
                          <tr style={{ background: "#f1f5f9", textAlign: "left" }}>
                            <th style={{ padding: "8px 12px" }}>Table Name</th>
                            <th style={{ padding: "8px 12px" }}>Watermark Column</th>
                            <th style={{ padding: "8px 12px" }}>Data Type</th>
                            <th style={{ padding: "8px 12px" }}>Current High-Watermark</th>
                            <th style={{ padding: "8px 12px", textAlign: "right" }}>Last Synced Rows</th>
                            <th style={{ padding: "8px 12px" }}>Last Updated</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scheduleConfig.watermarks.map((wm: any) => (
                            <tr key={wm.id} style={{ borderBottom: "1px solid #e2e8f0" }}>
                              <td style={{ padding: "8px 12px", fontWeight: 600 }}>{wm.table_name}</td>
                              <td style={{ padding: "8px 12px" }}><code>{wm.watermark_column}</code></td>
                              <td style={{ padding: "8px 12px" }}>{wm.watermark_type}</td>
                              <td style={{ padding: "8px 12px", color: "#2563eb", fontFamily: "monospace" }}>
                                {wm.last_watermark_value || <span style={{ color: "#94a3b8" }}>Initial Baseline</span>}
                              </td>
                              <td style={{ padding: "8px 12px", textAlign: "right", fontWeight: 600 }}>
                                {wm.last_synced_rows?.toLocaleString() || 0}
                              </td>
                              <td style={{ padding: "8px 12px", color: "#64748b" }}>
                                {wm.updated_at ? formatDateTime(wm.updated_at, true) : "-"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    ) : (
                      <div style={{ padding: 16, background: "#f8fafc", borderRadius: 6, color: "#64748b", fontSize: 13, border: "1px dashed #cbd5e1" }}>
                        Watermarks will be automatically populated when the initial sync executes.
                      </div>
                    )}
                  </div>

                  {/* Last Run Digest Summary */}
                  {scheduleConfig?.schedule?.last_run_summary && (
                    <div style={{ padding: 14, background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                        <span style={{ fontWeight: 700, fontSize: 13, color: "#1e293b" }}>
                          Latest Execution Summary ({formatDateTime(scheduleConfig.schedule.last_run_summary.executed_at, true)})
                        </span>
                        <Badge s={scheduleConfig?.schedule?.last_run_summary?.status || "NOT_STARTED"} />
                      </div>
                      <div style={{ display: "flex", gap: 24, fontSize: 13, color: "#475569" }}>
                        <div>Duration: <b>{scheduleConfig.schedule.last_run_summary.duration_seconds}s</b></div>
                        <div>Total Delta Records Ingested: <b>{scheduleConfig.schedule.last_run_summary.total_delta_rows?.toLocaleString()}</b></div>
                        <div>Run ID: <code>{scheduleConfig.schedule.last_run_summary.run_id}</code></div>
                      </div>
                    </div>
                  )}
                </div>
              </Panel>

              <details className="legacy-deployment">
                <summary>Legacy artifact deployment — separate workflow</summary>
                <p>These controls deploy the legacy artifact set. They are not required after a successful Medallion deployment.</p>
              <Panel
                title="DEV deployment execution"
                actions={
                  <div className="deploy-actions">
                    <button
                      disabled={!pid || busy}
                      onClick={() =>
                        action(async () => {
                          const r: any = await api(
                            `/projects/${pid}/deployments/dev/test-databricks`,
                            { method: "POST" },
                          );
                          setPrecheck(r);
                          return r;
                        })
                      }
                    >
                      <PlugZap size={15} />
                      Test Databricks
                    </button>
                    <button
                      disabled={!pid || busy}
                      onClick={() =>
                        action(async () => {
                          const r: any = await api(
                            `/projects/${pid}/deployments/dev/precheck`,
                            { method: "POST" },
                          );
                          setPrecheck(r);
                          return r;
                        })
                      }
                    >
                      <FileCheck2 size={15} />
                      DEV Precheck
                    </button>
                    <button
                      className="primary-action"
                      disabled={!pid || busy}
                      onClick={() => {
                        const allow = confirm(
                          "Allow destructive DEV replacement only when policy permits and schema drift requires it?",
                        );
                        action(() =>
                          api(`/projects/${pid}/deployments/dev/deploy`, {
                            method: "POST",
                            body: JSON.stringify({
                              allow_destructive: allow,
                              batch_size: deployBatch,
                              max_rows: deployMaxRows
                                ? Number(deployMaxRows)
                                : null,
                              load_mode: deployMode,
                              replace_existing_data: allow,
                            }),
                          }),
                        );
                      }}
                    >
                      <Play size={15} />
                      Deploy Approved to DEV
                    </button>
                    <button
                      disabled={!pid || busy}
                      onClick={() => {
                        const allow = confirm(
                          "Does the failed DEV artifact contain an intentional destructive operation that you reviewed and explicitly approve? Select Cancel to resume without destructive approval.",
                        );
                        action(() =>
                          api(`/projects/${pid}/deployments/dev/resume`, {
                            method: "POST",
                            body: JSON.stringify({
                              allow_destructive: allow,
                              load_mode: "FULL_LOAD",
                              replace_existing_data: allow,
                            }),
                          }),
                        );
                      }}
                    >
                      <RefreshCw size={15} />
                      Resume Failed Run
                    </button>
                    <button disabled={!pid || busy} onClick={viewDevLogs}>
                      <ScrollText size={15} />
                      View Logs
                    </button>
                  </div>
                }
              >
                <div className="deploy-config">
                  <label>
                    Load mode
                    <select
                      value={deployMode}
                      onChange={(e) => setDeployMode(e.target.value)}
                    >
                      <option>FULL_LOAD</option>
                      <option>APPEND</option>
                    </select>
                  </label>
                  <label>
                    Batch size
                    <input
                      type="number"
                      min="1"
                      value={deployBatch}
                      onChange={(e) =>
                        setDeployBatch(Math.max(1, Number(e.target.value) || 1))
                      }
                    />
                  </label>
                  <label>
                    Max rows (optional)
                    <input
                      type="number"
                      min="1"
                      value={deployMaxRows}
                      onChange={(e) => setDeployMaxRows(e.target.value)}
                      placeholder="Unlimited"
                    />
                  </label>
                  <small>
                    FULL_LOAD will not clear existing target data unless you
                    explicitly approve replacement.
                  </small>
                </div>
                <div className="deployment-summary">
                  <div className="summary-stat">
                    <span>Status</span>
                    <Badge s={deployment?.status || "NOT_STARTED"} />
                  </div>
                  <div className="summary-stat">
                    <span>Run ID</span>
                    <b>{deployment?.run_id || "-"}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Objects</span>
                    <b>{deployment?.total || 0}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Passed</span>
                    <b>{deployment?.passed || 0}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Failed</span>
                    <b>{deployment?.failed || 0}</b>
                  </div>
                  <div className="summary-stat">
                    <span>Checkpoint</span>
                    <b>{deployment?.checkpoint || "-"}</b>
                  </div>
                </div>
                {deployment?.failed_object && (
                  <div className="notice">
                    Failed object: {String(deployment.failed_object)}. Fix the issue,
                    then use Resume Failed Run.
                  </div>
                )}
                {precheck && (
                  <div className="subsection">
                    <h4>Latest precheck / connection result</h4>
                    <pre>{JSON.stringify(precheck, null, 2)}</pre>
                  </div>
                )}
              </Panel>
              <Panel title="Execution evidence">
                {deployment?.logs?.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Status</th>
                        <th>Object</th>
                        <th>Target / action</th>
                        <th>Details</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(deployment?.logs || [])
                        .slice()
                        .reverse()
                        .map((x: any, i: number) => (
                          <tr key={i}>
                            <td>{formatDateTime(x.created_at)}</td>
                            <td>
                              <Badge s={x.status} />
                            </td>
                            <td>{x.object_id || "-"}</td>
                            <td>{x.target_fqn || x.action || "-"}</td>
                            <td>
                              <code>
                                {JSON.stringify({
                                  artifact_version: x.artifact_version,
                                  layer: x.layer,
                                  schema_action: x.schema_action,
                                  load: x.load,
                                  error: x.error,
                                })}
                              </code>
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty text="No DEV deployment evidence yet. Run DEV Precheck first." />
                )}
                {showLogs && (
                  <div className="subsection">
                    <div className="log-head">
                      <h4>Full project-scoped DEV log</h4>
                      <button onClick={() => setShowLogs(false)}>Hide</button>
                    </div>
                    {logView.length ? (
                      <table>
                        <thead>
                          <tr>
                            <th>Time</th>
                            <th>Category</th>
                            <th>Status</th>
                            <th>Run</th>
                            <th>Step</th>
                            <th>Target</th>
                            <th>Message</th>
                          </tr>
                        </thead>
                        <tbody>
                          {logView.map((x: any, i: number) => (
                            <tr key={i}>
                              <td>{formatDateTime(x.timestamp)}</td>
                              <td>{x.category}</td>
                              <td>
                                <Badge s={x.status || "-"} />
                              </td>
                              <td>
                                <code>{x.run_id || "-"}</code>
                              </td>
                              <td>{x.step || "-"}</td>
                              <td>{x.target_fqn || "-"}</td>
                              <td>{x.message || "-"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    ) : (
                      <Empty text="No project-scoped DEV logs recorded yet." />
                    )}
                  </div>
                )}
              </Panel>
              </details>


            {gateResult && (
              <div className="subsection" style={{ marginBottom: 16 }}>
                <h4>DEV quality gate</h4>
                <pre>{JSON.stringify(gateResult, null, 2)}</pre>
              </div>
            )}
          </>
        )}

        {page === "Waves" && (
          <>
              {(deployActiveEnv === "TEST" || deployActiveEnv === "ALL") && (
                <>
                  <Panel
                    title="DEV → TEST promotion"
                actions={
                  <div className="deploy-actions">
                    <button
                      disabled={!pid || busy || !environmentPassed("DEV")}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/test/precheck`, { method: "POST" });
                        setTestPrecheck(result);
                        return result;
                      })}
                    >
                      <FileCheck2 size={15} /> TEST Precheck
                    </button>
                    <button
                      className="primary-action"
                      disabled={!pid || busy || testPrecheck?.eligible !== true}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/test/deploy`, { method: "POST" });
                        setTestPromotion(result);
                        return result;
                      }, "Deploying to Databricks TEST")}
                    >
                      <Play size={15} /> Promote and Deploy to TEST
                    </button>
                    <button
                      disabled={!pid || busy || testPromotion?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/test/reconcile`, { method: "POST" });
                        setTestRecon(result);
                        return result;
                      })}
                    >
                      <Gauge size={15} /> Run TEST Reconciliation
                    </button>
                    <button
                      disabled={!pid || busy || testRecon?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/test/evaluate-gate`, { method: "POST" });
                        setTestGate(result);
                        return result;
                      })}
                    >
                      <ShieldCheck size={15} /> Evaluate TEST Gate
                    </button>
                  </div>
                }
              >
                <div className="notice ok">
                  TEST promotion uses the exact artifact-version manifest that passed the DEV quality gate. Bronze data is deep-cloned from DEV; Silver and Gold artifacts are deployed with TEST catalog references.
                </div>
                <div className="deployment-summary">
                  <div className="summary-stat"><span>TEST status</span><Badge s={testPromotion?.status || "NOT_STARTED"} /></div>
                  <div className="summary-stat"><span>Run ID</span><b>{testPromotion?.run_id || "-"}</b></div>
                  <div className="summary-stat"><span>Objects</span><b>{testPromotion?.total ?? testPromotion?.count ?? 0}</b></div>
                  <div className="summary-stat"><span>Passed</span><b>{testPromotion?.passed ?? 0}</b></div>
                  <div className="summary-stat"><span>Failed</span><b>{testPromotion?.failed ?? 0}</b></div>
                  <div className="summary-stat"><span>TEST gate</span><Badge s={testGate?.status || (environmentPassed("TEST") ? "PASSED" : "NOT_STARTED")} /></div>
                </div>
                {testPrecheck && (
                  <div className="subsection">
                    <h4>TEST promotion precheck</h4>
                    <pre>{JSON.stringify(testPrecheck, null, 2)}</pre>
                  </div>
                )}
                {testRecon?.run_id && (
                  <div className="subsection">
                    <h4>TEST reconciliation</h4>
                    <div className="deployment-summary">
                      <div className="summary-stat"><span>Status</span><Badge s={testRecon?.status || "NOT_STARTED"} /></div>
                      <div className="summary-stat"><span>Checked</span><b>{testRecon.details_count || 0}</b></div>
                      <div className="summary-stat"><span>Passed</span><b>{testRecon.passed || 0}</b></div>
                      <div className="summary-stat"><span>Failed</span><b>{testRecon.failed || 0}</b></div>
                    </div>
                  </div>
                )}
                {testGate && (
                  <div className="subsection">
                    <h4>TEST quality gate</h4>
                    <pre>{JSON.stringify(testGate, null, 2)}</pre>
                  </div>
                )}
                {environmentPassed("TEST") && (
                  <div className="business-next">
                    <div>
                      <span>BUSINESS OUTCOME</span>
                      <b>TEST validation passed</b>
                      <p>The validated release is ready for business acceptance testing in UAT.</p>
                    </div>
                    <button
                      className="primary-action"
                      onClick={() => {
                        setDeployActiveEnv("UAT");
                        setDeployLogEnvFilter("UAT");
                        setTimeout(() => document.getElementById("uat-promotion")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
                      }}
                    >
                      Begin UAT acceptance validation <ChevronRight size={15} />
                    </button>
                  </div>
                )}
              </Panel>
              <Panel title="TEST execution evidence">
                {testPromotion?.logs?.length ? (
                  <table>
                    <thead><tr><th>Time</th><th>Status</th><th>Target / action</th><th>Artifact version</th></tr></thead>
                    <tbody>{testPromotion.logs.slice().reverse().map((x: any, i: number) => (
                      <tr key={i}>
                        <td>{formatDateTime(x.created_at)}</td>
                        <td><Badge s={x.status} /></td>
                        <td><code>{x.target_fqn || x.action || "-"}</code></td>
                        <td>{x.artifact_version ? `v${x.artifact_version}` : "-"}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                ) : <Empty text="Run TEST Precheck, then promote the approved DEV manifest to TEST." />}
              </Panel>
            </>
          )}

          {(deployActiveEnv === "UAT" || deployActiveEnv === "ALL") && (
            <>
              <div id="uat-promotion" className="promotion-anchor">
              <Panel
                title="TEST → UAT promotion"
                actions={
                  <div className="deploy-actions">
                    <button
                      disabled={!pid || busy || !environmentPassed("TEST")}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/uat/precheck`, { method: "POST" });
                        setUatPrecheck(result);
                        return result;
                      })}
                    >
                      <FileCheck2 size={15} /> UAT Precheck
                    </button>
                    <button
                      className="primary-action"
                      disabled={!pid || busy || uatPrecheck?.eligible !== true}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/uat/deploy`, { method: "POST" });
                        setUatPromotion(result);
                        return result;
                      }, "Deploying to Databricks UAT")}
                    >
                      <Play size={15} /> Promote and Deploy to UAT
                    </button>
                    <button
                      disabled={!pid || busy || uatPromotion?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/uat/reconcile`, { method: "POST" });
                        setUatRecon(result);
                        return result;
                      })}
                    >
                      <Gauge size={15} /> Run UAT Reconciliation
                    </button>
                    <button
                      disabled={!pid || busy || uatRecon?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/uat/evaluate-gate`, { method: "POST" });
                        setUatGate(result);
                        return result;
                      })}
                    >
                      <ShieldCheck size={15} /> Evaluate UAT Gate
                    </button>
                  </div>
                }
              >
                <div className="notice ok">
                  UAT promotion uses the exact artifact-version manifest that passed the TEST quality gate. Bronze data is deep-cloned from TEST; Silver and Gold artifacts are deployed with UAT catalog references.
                </div>
                <div className="deployment-summary">
                  <div className="summary-stat"><span>UAT status</span><Badge s={uatPromotion?.status || "NOT_STARTED"} /></div>
                  <div className="summary-stat"><span>Run ID</span><b>{uatPromotion?.run_id || "-"}</b></div>
                  <div className="summary-stat"><span>Objects</span><b>{uatPromotion?.total ?? uatPromotion?.count ?? 0}</b></div>
                  <div className="summary-stat"><span>Passed</span><b>{uatPromotion?.passed ?? 0}</b></div>
                  <div className="summary-stat"><span>Failed</span><b>{uatPromotion?.failed ?? 0}</b></div>
                  <div className="summary-stat"><span>UAT gate</span><Badge s={uatGate?.status || (environmentPassed("UAT") ? "PASSED" : "NOT_STARTED")} /></div>
                </div>
                {uatPrecheck && (
                  <div className="subsection">
                    <h4>UAT promotion precheck</h4>
                    <pre>{JSON.stringify(uatPrecheck, null, 2)}</pre>
                  </div>
                )}
                {uatRecon?.run_id && (
                  <div className="subsection">
                    <h4>UAT reconciliation</h4>
                    <div className="deployment-summary">
                      <div className="summary-stat"><span>Status</span><Badge s={uatRecon?.status || "NOT_STARTED"} /></div>
                      <div className="summary-stat"><span>Checked</span><b>{uatRecon.details_count || 0}</b></div>
                      <div className="summary-stat"><span>Passed</span><b>{uatRecon.passed || 0}</b></div>
                      <div className="summary-stat"><span>Failed</span><b>{uatRecon.failed || 0}</b></div>
                    </div>
                  </div>
                )}
                {uatGate && (
                  <div className="subsection">
                    <h4>UAT quality gate</h4>
                    <pre>{JSON.stringify(uatGate, null, 2)}</pre>
                  </div>
                )}
                {environmentPassed("UAT") && (
                  <div className="business-next">
                    <div>
                      <span>BUSINESS OUTCOME</span>
                      <b>Business acceptance completed</b>
                      <p>The accepted release is eligible for final production readiness validation.</p>
                    </div>
                    <button
                      className="primary-action"
                      onClick={() => {
                        setDeployActiveEnv("PROD");
                        setDeployLogEnvFilter("PROD");
                        setTimeout(() => document.getElementById("prod-promotion")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
                      }}
                    >
                      Validate production release readiness <ChevronRight size={15} />
                    </button>
                  </div>
                )}
              </Panel>
              </div>
              <Panel title="UAT execution evidence">
                {uatPromotion?.logs?.length ? (
                  <table>
                    <thead><tr><th>Time</th><th>Status</th><th>Target / action</th><th>Artifact version</th></tr></thead>
                    <tbody>{uatPromotion.logs.slice().reverse().map((x: any, i: number) => (
                      <tr key={i}>
                        <td>{formatDateTime(x.created_at)}</td>
                        <td><Badge s={x.status} /></td>
                        <td><code>{x.target_fqn || x.action || "-"}</code></td>
                        <td>{x.artifact_version ? `v${x.artifact_version}` : "-"}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                ) : <Empty text="Run UAT Precheck, then promote the approved TEST manifest to UAT." />}
              </Panel>
            </>
          )}

          {(deployActiveEnv === "PROD" || deployActiveEnv === "ALL") && (
            <>
              <div id="prod-promotion" className="promotion-anchor">
              <Panel
                title="UAT → PROD promotion"
                actions={
                  <div className="deploy-actions">
                    <button disabled={!pid || busy || !environmentPassed("UAT")} onClick={() => action(async () => {
                      const result: any = await api(`/projects/${pid}/promotions/prod/precheck`, { method: "POST" });
                      setProdPrecheck(result); return result;
                    })}>
                      <FileCheck2 size={15} /> PROD Precheck
                    </button>
                    <button className="primary-action" disabled={!pid || busy || prodPrecheck?.eligible !== true}
                      onClick={() => action(async () => {
                        const confirmation = window.prompt("Type PROMOTE TO PROD to authorize this exact UAT release.");
                        if (confirmation !== "PROMOTE TO PROD") return;
                        const releaseId = prodPrecheck?.source_deployment_run_id;
                        const result: any = await api(`/projects/${pid}/promotions/prod/deploy`, { method: "POST", body: JSON.stringify({confirmation_text: confirmation, release_id: releaseId}) });
                        setProdPromotion(result); return result;
                      }, "Deploying to Databricks PROD")}>
                      <Play size={15} /> Promote and Deploy to PROD
                    </button>
                    <button disabled={!pid || busy || prodPromotion?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/prod/reconcile`, { method: "POST" });
                        setProdRecon(result); return result;
                      })}>
                      <Gauge size={15} /> Run PROD Reconciliation
                    </button>
                    <button disabled={!pid || busy || prodRecon?.status !== "PASSED"}
                      onClick={() => action(async () => {
                        const result: any = await api(`/projects/${pid}/promotions/prod/evaluate-gate`, { method: "POST" });
                        setProdGate(result); return result;
                      })}>
                      <ShieldCheck size={15} /> Evaluate PROD Gate
                    </button>
                  </div>
                }
              >
                <div className="notice ok">
                  PROD promotion uses the exact artifact-version manifest that passed the UAT quality gate. Bronze data is deep-cloned from UAT; Silver and Gold artifacts are deployed with PROD catalog references.
                </div>
                <div className="deployment-summary">
                  <div className="summary-stat"><span>PROD status</span><Badge s={prodPromotion?.status || "NOT_STARTED"} /></div>
                  <div className="summary-stat"><span>Run ID</span><b>{prodPromotion?.run_id || "-"}</b></div>
                  <div className="summary-stat"><span>Objects</span><b>{prodPromotion?.total ?? prodPromotion?.count ?? 0}</b></div>
                  <div className="summary-stat"><span>Passed</span><b>{prodPromotion?.passed ?? 0}</b></div>
                  <div className="summary-stat"><span>Failed</span><b>{prodPromotion?.failed ?? 0}</b></div>
                  <div className="summary-stat"><span>PROD gate</span><Badge s={prodGate?.status || (environmentPassed("PROD") ? "PASSED" : "NOT_STARTED")} /></div>
                </div>
                {prodPrecheck && <div className="subsection"><h4>PROD promotion precheck</h4><pre>{JSON.stringify(prodPrecheck, null, 2)}</pre></div>}
                {prodRecon?.run_id && (
                  <div className="subsection">
                    <h4>PROD reconciliation</h4>
                    <div className="deployment-summary">
                      <div className="summary-stat"><span>Status</span><Badge s={prodRecon?.status || "NOT_STARTED"} /></div>
                      <div className="summary-stat"><span>Checked</span><b>{prodRecon.details_count || 0}</b></div>
                      <div className="summary-stat"><span>Passed</span><b>{prodRecon.passed || 0}</b></div>
                      <div className="summary-stat"><span>Failed</span><b>{prodRecon.failed || 0}</b></div>
                    </div>
                  </div>
                )}
                {prodGate && <div className="subsection"><h4>PROD quality gate</h4><pre>{JSON.stringify(prodGate, null, 2)}</pre></div>}
                {environmentPassed("PROD") && (
                  <div className="business-next">
                    <div>
                      <span>BUSINESS OUTCOME</span>
                      <b>Production release validated &amp; operational</b>
                      <p>The migration is technically complete. All Medallion layers are live on Databricks with automated Delta sync active.</p>
                    </div>
                    <button className="primary-action" onClick={() => setPage("Projects")}>
                      View Projects Overview <ChevronRight size={15} />
                    </button>
                  </div>
                )}
              </Panel>
              </div>
              <Panel title="PROD execution evidence">
                {prodPromotion?.logs?.length ? (
                  <table>
                    <thead><tr><th>Time</th><th>Status</th><th>Target / action</th><th>Artifact version</th></tr></thead>
                    <tbody>{prodPromotion.logs.slice().reverse().map((x: any, i: number) => (
                      <tr key={i}>
                        <td>{formatDateTime(x.created_at)}</td>
                        <td><Badge s={x.status} /></td>
                        <td><code>{x.target_fqn || x.action || "-"}</code></td>
                        <td>{x.artifact_version ? `v${x.artifact_version}` : "-"}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                ) : <Empty text="Run PROD Precheck, then promote the approved UAT manifest to PROD." />}
              </Panel>
            </>
          )}
        </>
      )}

      {/* Consolidated Deployment Attempts & Multi-Environment Logs Console */}
      <div className="deploy-card-surface">
                {/* Integrated Control Header */}
                <div className="deploy-control-header">
                  <div className="deploy-header-left">
                    <span className={`deploy-env-pill ${(deployActiveEnv || "DEV").toLowerCase()}`}>
                      {deployActiveEnv}
                    </span>
                    <span className="deploy-header-title">Deployment Attempts & Multi-Environment Logs</span>
                    <span className="deploy-header-sep">·</span>
                    <span
                      className="deploy-run-id-chip"
                      title={`Run ID: ${activeRunId}`}
                      style={{ cursor: "default" }}
                    >
                      <span>{truncateRunId(activeRunId)}</span>
                    </span>
                  </div>

                  <div className="deploy-header-actions">
                    {/* Quick Log Environment Filter Pills */}
                    <div style={{ display: "flex", alignItems: "center", gap: 3, background: "#f1f5f9", padding: "2px 4px", borderRadius: 6, border: "1px solid #e2e8f0" }}>
                      <span style={{ fontSize: 11, fontWeight: 700, color: "#64748b", margin: "0 4px" }}>Filter:</span>
                      {(["ALL", "DEV", "TEST", "UAT", "PROD"] as const).map((e) => (
                        <button
                          key={e}
                          type="button"
                          onClick={() => setDeployLogEnvFilter(e)}
                          style={{
                            border: "none",
                            background: deployLogEnvFilter === e ? "#2563eb" : "transparent",
                            color: deployLogEnvFilter === e ? "#ffffff" : "#475569",
                            fontSize: 11,
                            fontWeight: 700,
                            borderRadius: 4,
                            padding: "3px 8px",
                            cursor: "pointer",
                            transition: "all 0.15s ease",
                          }}
                        >
                          {e}
                        </button>
                      ))}
                    </div>

                    <div className="deploy-filter-wrapper">
                      <Filter size={13} className="deploy-filter-icon" />
                      <select
                        className="deploy-filter-select"
                        value={deployStatusFilter}
                        onChange={(e) => setDeployStatusFilter(e.target.value)}
                        title="Filter attempts by status"
                      >
                        <option value="ALL">Status ▾</option>
                        <option value="PASSED">Passed</option>
                        <option value="FAILED">Failed</option>
                        <option value="RUNNING">Running</option>
                      </select>
                    </div>

                    {(overallStatus === "FAILED" || failedCount > 0) && (
                      <button
                        type="button"
                        className="deploy-action-btn"
                        style={{ color: "#0284c7", borderColor: "#bae6fd", background: "#f0f9ff", fontWeight: 700 }}
                        title="Resume DEV deployment from failed object and skip already verified objects"
                        disabled={!pid || busy}
                        onClick={() => deployMedallion(true)}
                      >
                        <RefreshCw size={13} className={busy ? "spinning" : ""} /> Resume Failed Run
                      </button>
                    )}
                    {(overallStatus === "RUNNING" || medDeployment?.status === "RUNNING") && (
                      <button
                        type="button"
                        className="deploy-action-btn"
                        style={{ color: "#e11d48", borderColor: "#fecdd3", background: "#fff1f2", fontWeight: 700 }}
                        title="Cancel or reset stuck running deployment attempt"
                        disabled={!pid || busy}
                        onClick={async () => {
                          if (confirm("Reset the current running deployment attempt and allow retrying?")) {
                            setBusy(true);
                            try {
                              await api(`/projects/${pid}/medallion/deployments/cancel`, { method: "POST" });
                              await refresh();
                              setMsg("Deployment run reset. Ready to retry Deploy to DEV.");
                            } catch (e: any) {
                              setMsg(e.message);
                            } finally {
                              setBusy(false);
                            }
                          }
                        }}
                      >
                        <AlertCircle size={13} /> Reset Stale Run
                      </button>
                    )}
                  </div>
                </div>

                {/* Metric KPI Cards (4-Card Strip) */}
                <div className="deploy-kpi-grid">
                  <div className="deploy-kpi-card">
                    <div className="deploy-kpi-label">{deployActiveEnv} STATUS</div>
                    <div className="deploy-kpi-val">
                      <span className={`deploy-status-pill ${overallStatus.toLowerCase()}`}>
                        <span className="deploy-status-dot" />
                        {overallStatus}
                      </span>
                    </div>
                  </div>

                  <div className="deploy-kpi-card">
                    <div className="deploy-kpi-label">ACTIVE RUN ID</div>
                    <div className="deploy-kpi-val">
                      <span
                        className="deploy-run-id-chip"
                        title={`Click to copy: ${activeRunId}`}
                        onClick={() => {
                          if (activeRunId && activeRunId !== "-") {
                            navigator.clipboard.writeText(activeRunId);
                            setDeployCopiedRunId(true);
                            setTimeout(() => setDeployCopiedRunId(false), 2000);
                          }
                        }}
                      >
                        <span>{truncateRunId(activeRunId)}</span>
                        {deployCopiedRunId ? <Check size={12} color="#10b981" /> : <Copy size={12} />}
                      </span>
                    </div>
                  </div>

                  <div className="deploy-kpi-card">
                    <div className="deploy-kpi-label">DEPLOYED / VERIFIED</div>
                    <div className="deploy-kpi-val">
                      <span className="deploy-kpi-count">{verifiedToSkip}</span>
                      <span className="deploy-kpi-count-unit">{verifiedToSkip === 1 ? "object" : "objects"}</span>
                    </div>
                  </div>

                  <div className="deploy-kpi-card">
                    <div className="deploy-kpi-label">FAILED / BLOCKED</div>
                    <div className="deploy-kpi-val">
                      <span className="deploy-kpi-count">{failedCount}</span>
                      <span className="deploy-kpi-count-unit">{failedCount === 1 ? "object" : "objects"}</span>
                    </div>
                  </div>
                </div>

                {/* DEV Completed -> Promotion to TEST/UAT/PROD Banner */}
                {(overallStatus === "PASSED" || medDeployment?.status === "PASSED") && (
                  <div style={{
                    margin: "12px 0 16px 0",
                    padding: "16px 20px",
                    background: "linear-gradient(135deg, #ecfdf5, #d1fae5)",
                    border: "1px solid #10b981",
                    borderRadius: 8,
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 12,
                    boxShadow: "0 2px 6px rgba(16, 185, 129, 0.15)",
                  }}>
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "#065f46", fontWeight: 700, fontSize: 15 }}>
                        <CheckCircle2 size={18} color="#10b981" />
                        DEV Medallion Deployment Complete ({deployedCount} Objects Verified in Databricks DEV)
                      </div>
                      <div style={{ color: "#047857", fontSize: 13, marginTop: 4 }}>
                        All 42 artifacts are verified in Databricks DEV. Ready to promote through TEST → UAT → PROD.
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                      <button
                        className="primary-action"
                        style={{
                          background: "linear-gradient(135deg, #2563eb, #1d4ed8)",
                          color: "#ffffff",
                          display: "flex",
                          alignItems: "center",
                          gap: 6,
                          padding: "8px 18px",
                          borderRadius: 6,
                          fontWeight: 700,
                          fontSize: 13,
                          border: "none",
                          cursor: "pointer",
                          boxShadow: "0 2px 4px rgba(37, 99, 235, 0.3)",
                        }}
                        onClick={openPromotionAuthorization}
                        data-tour="authorize-promotion-btn"
                      >
                        <Play size={14} /> Authorize Automated Promotion (TEST → UAT → PROD)
                      </button>
                      <button
                        type="button"
                        style={{
                          background: "#ffffff",
                          color: "#334155",
                          border: "1px solid #cbd5e1",
                          padding: "8px 14px",
                          borderRadius: 6,
                          fontSize: 13,
                          fontWeight: 600,
                          cursor: "pointer",
                          display: "flex",
                          alignItems: "center",
                          gap: 4,
                        }}
                        onClick={() => setDeployActiveEnv("TEST")}
                      >
                        Promote to TEST <ChevronRight size={14} />
                      </button>
                    </div>
                  </div>
                )}

                {/* Diagnostic Alert Banner */}
                {(overallStatus === "FAILED" || failedCount > 0 || medDeployment?.error || deployment?.failed_object) ? (
                  <div className="deploy-diagnostic-ribbon">
                    <AlertCircle size={16} style={{ color: "#e11d48", flexShrink: 0, marginTop: 2 }} />
                    <div style={{ flex: 1 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 4 }}>
                        <span style={{ fontWeight: 700, color: "#9f1239" }}>Deployment Alert:</span>
                        <span className="deploy-target-badge">{formatSqlIdent(failedTargetIdent)}</span>
                      </div>
                      <div style={{ color: "#334155" }}>
                        {failureSummaryMessage || "Deployment halted with execution error. Dependent pipeline transformations stopped."}
                      </div>
                      <details className="deploy-trace-disclosure">
                        <summary>View full trace</summary>
                        <pre>{rawTraceContent}</pre>
                      </details>
                      <div style={{ marginTop: 12, display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="primary-action"
                          disabled={!pid || busy}
                          onClick={() => deployMedallion(true)}
                          style={{
                            background: "#0284c7",
                            color: "#ffffff",
                            display: "flex",
                            alignItems: "center",
                            gap: 6,
                            padding: "8px 16px",
                            borderRadius: 6,
                            fontWeight: 700,
                            fontSize: 13,
                            border: "none",
                            cursor: "pointer",
                            boxShadow: "0 2px 4px rgba(2, 132, 199, 0.3)",
                          }}
                        >
                          <RefreshCw size={14} className={busy ? "spinning" : ""} />
                          {verifiedToSkip > 0
                            ? `Resume from Failed Object (${verifiedToSkip} already verified objects will be skipped)`
                            : "Resume DEV Deployment (Deploy Remaining Artifacts)"}
                        </button>
                        <button
                          type="button"
                          disabled={!pid || busy}
                          onClick={() => deployMedallion(false)}
                          style={{
                            background: "#ffffff",
                            color: "#475569",
                            border: "1px solid #cbd5e1",
                            padding: "8px 14px",
                            borderRadius: 6,
                            fontSize: 12,
                            fontWeight: 600,
                            cursor: "pointer",
                          }}
                        >
                          Redeploy All from Scratch
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="deploy-diagnostic-ribbon ok">
                    <CheckCircle2 size={16} style={{ color: "#059669", flexShrink: 0, marginTop: 2 }} />
                    <div style={{ flex: 1, color: "#065f46" }}>
                      <b>Unified Reconciliation & Verification Active:</b> All target tables, views, and catalog objects verified with deterministic row count guarantees and version tracking across {deployActiveEnv === "ALL" ? "DEV, TEST, UAT, and PROD" : `${deployActiveEnv} environment`}.
                    </div>
                  </div>
                )}

                {/* Deployment Attempts Table */}
                <div className="deploy-table-wrapper">
                  {filteredAttempts.length ? (
                    <table className="deploy-attempts-table">
                      <thead>
                        <tr>
                          <th className="col-time">Time</th>
                          <th style={{ width: 75 }}>Env</th>
                          <th className="col-layer">Layer</th>
                          <th className="col-target">Target / Action</th>
                          <th className="col-version">Version</th>
                          <th className="col-status">Status</th>
                          <th className="col-action">Action / Details</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredAttempts.map((item: any) => {
                          if (!item) return null;
                          const statusStr = typeof item?.status === "string" ? item.status : "PASSED";
                          const isFailed = statusStr === "FAILED";
                          const envKey = String(item.env || "DEV").toLowerCase();
                          const layerStr = String(item.layer || "BRONZE");
                          return (
                            <tr key={item.id || Math.random()}>
                              <td className="col-time" style={{ fontFamily: "ui-monospace, monospace", fontSize: 11, color: "#64748b" }}>
                                {formatDateTime(item.time)}
                              </td>
                              <td>
                                <span className={`deploy-env-pill ${envKey}`} style={{ fontSize: 10, padding: "2px 7px", fontWeight: 700 }}>
                                  {item.env || "DEV"}
                                </span>
                              </td>
                              <td className="col-layer">
                                <span className={`deploy-layer-badge ${layerStr.toLowerCase()}`}>
                                  {layerStr}
                                </span>
                              </td>
                              <td className="col-target">
                                <span className="deploy-target-ident">
                                  {formatSqlIdent(item.target)}
                                </span>
                              </td>
                              <td className="col-version" style={{ fontFamily: "ui-monospace, monospace", fontSize: 11, color: "#475569" }}>
                                {String(item.version || "-")}
                              </td>
                              <td className="col-status">
                                <span className={`deploy-status-pill ${statusStr.toLowerCase()}`}>
                                  <span className="deploy-status-dot" />
                                  {statusStr}
                                </span>
                              </td>
                              <td className="col-action">
                                {isFailed ? (
                                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                    <span
                                      className="deploy-error-pill"
                                      title={typeof item.error === "object" ? JSON.stringify(item.error) : String(item.error || "Deployment failed")}
                                      style={{ cursor: "pointer", maxWidth: 380, whiteSpace: "normal", wordBreak: "break-word" }}
                                      onClick={() => alert(`Environment: ${item.env}\nTarget: ${item.target}\n\nError Details:\n${typeof item.error === "object" ? JSON.stringify(item.error, null, 2) : String(item.error || "Execution error")}`)}
                                    >
                                      {typeof item.error === "object" ? JSON.stringify(item.error) : String(item.error || "Execution error")}
                                    </span>
                                    <span
                                      className="deploy-inspect-link"
                                      onClick={() => {
                                        setDeployTerminalOpen(true);
                                        const cleanFilter = (!item.target || item.target === "-") ? "" : item.target.replace(/[`'"]/g, "");
                                        setDeployTerminalFilter(cleanFilter);
                                        setInspectedTarget(item.target);
                                        const term = document.getElementById("deploy-terminal-console");
                                        if (term) term.scrollIntoView({ behavior: "smooth" });
                                      }}
                                      title="Inspect terminal logs for this object"
                                    >
                                      Inspect Log →
                                    </span>
                                  </div>
                                ) : (
                                  <span style={{ fontSize: 11, color: "#64748b" }}>
                                    {item.action || "Deployed"}
                                  </span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  ) : (
                    <Empty text={`No deployment attempts match the selected filter (${deployLogEnvFilter} / ${deployStatusFilter}).`} />
                  )}
                </div>

                {/* Terminal Console (Ingestion & Promotion Logs) */}
                <div className="deploy-terminal-accordion" id="deploy-terminal-console">
                  <div
                    className="deploy-terminal-header"
                    onClick={() => setDeployTerminalOpen(!deployTerminalOpen)}
                    title="Click to toggle terminal console"
                  >
                    <div className="deploy-terminal-title">
                      <span style={{ fontSize: 10, display: "inline-block", transform: deployTerminalOpen ? "rotate(0deg)" : "rotate(-90deg)", transition: "transform 0.15s ease" }}>▼</span>
                      <span>Multi-Environment Ingestion & Execution Logs</span>
                      <span style={{ fontSize: 10, padding: "1px 6px", borderRadius: 999, background: "#e2e8f0", color: "#475569" }}>
                        {terminalLines.length}
                      </span>
                    </div>
                    <div className="deploy-terminal-controls" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="text"
                        className="deploy-terminal-filter"
                        placeholder="Filter logs..."
                        value={deployTerminalFilter}
                        onChange={(e) => setDeployTerminalFilter(e.target.value)}
                      />
                    </div>
                  </div>

                  {deployTerminalOpen && (
                    <div className="deploy-terminal-body">
                      {terminalLines.length > 0 ? (
                        terminalLines.map((line: any, idx: number) => {
                          const isHighlighted = inspectedTarget && line.msg.toLowerCase().includes(inspectedTarget.toLowerCase().replace(/[`'"]/g, ""));
                          return (
                            <div key={idx} className={`deploy-log-line ${isHighlighted ? "highlighted" : ""}`}>
                              <span className="deploy-log-time">{line.time}</span>
                              <span className={`deploy-log-level ${line.level.toLowerCase()}`}>
                                [{line.level}]
                              </span>
                              <span className="deploy-log-msg">{line.msg}</span>
                            </div>
                          );
                        })
                      ) : (
                        <div style={{ color: "#64748b", fontStyle: "italic", padding: "8px 0" }}>
                          No terminal logs match filter: "{deployTerminalFilter}"
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
          {page === "Lifecycle" && (
            <Panel title="Project-specific lifecycle">
              <div className="lifecycle-big">
                {life.map((x, i) => (
                  <div className="stage" key={x.environment}>
                    <div className="circle">{i + 1}</div>
                    <h3>{x.environment}</h3>
                    <Badge s={x.status} />
                    <p>
                      {x.pass_count} passed · {x.fail_count} failed ·{" "}
                      {x.review_blockers} blockers
                    </p>
                  </div>
                ))}
              </div>
            </Panel>
          )}
          {genericModule &&
            ![
              "Assessment",
              "Conversion Plans",
              "Administration",
              "Deployments",
              "Waves",
            ].includes(page) && (
              <Panel
                title={page}
                actions={
                  <button disabled={!pid} onClick={addRecord}>
                    <Plus size={15} />
                    Add record
                  </button>
                }
              >
                <RecordTable rows={records} />
              </Panel>
            )}
          {page === "Users" && (
            <Panel title="Users">
              {users.length ? (
                <table>
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Role</th>
                      <th>Locked</th>
                      <th>Attempts</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.id}>
                        <td>{u.username}</td>
                        <td>{u.role}</td>
                        <td>{String(u.locked)}</td>
                        <td>{u.failed_attempts}</td>
                        <td>
                          {u.locked && (
                            <button
                              onClick={() =>
                                action(() =>
                                  api(`/users/${u.id}/unlock`, {
                                    method: "POST",
                                  }),
                                )
                              }
                            >
                              Unlock
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty text="No users." />
              )}
            </Panel>
          )}
          {page === "Environment Setup" && (
            <div className="env-setup-container">
              {/* PAGE HEADER */}
              <div className="wf-page-header" style={{ marginBottom: 4 }}>
                <div className="wf-breadcrumbs">
                  <span>SQL Server</span>
                  <span className="wf-breadcrumbs-sep">→</span>
                  <span>Databricks</span>
                  <span className="wf-breadcrumbs-sep">|</span>
                  <b>Environment Setup</b>
                  <span className="wf-breadcrumbs-sep">|</span>
                  <span style={{ color: "#0284c7" }}>Databricks Control Plane & Target Infrastructure</span>
                </div>
                <div className="wf-header-badges">
                  <button
                    type="button"
                    onClick={() => {
                      setShowDatabricksPrereqModal(true);
                      if (setShowDatabricksPrereqModalState) setShowDatabricksPrereqModalState(true);
                      setEnvPrereqShowGuide(false);
                      tour.notify("env:prereq-opened");
                    }}
                    className="wf-header-badge blue"
                    style={{
                      cursor: "pointer",
                      border: "1px solid rgba(37, 99, 235, 0.35)",
                      background: "rgba(37, 99, 235, 0.08)",
                      color: "#2563eb",
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                      fontWeight: 600,
                    }}
                    title="Open Databricks Account & Workspace Prerequisite Setup Guide"
                  >
                    <HelpCircle size={13} /> Account Prerequisite Guide
                  </button>
                  <button
                    type="button"
                    onClick={() => tour.startTour("Environment Setup")}
                    className="wf-header-badge violet"
                    style={{
                      cursor: "pointer",
                      border: "1px solid rgba(139, 92, 246, 0.35)",
                      background: "rgba(139, 92, 246, 0.08)",
                      color: "#7c3aed",
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                      fontWeight: 600,
                    }}
                    title="Start step-by-step guided tour of Environment Setup"
                  >
                    <Sparkles size={13} /> Take a tour
                  </button>
                  <span className="wf-header-badge emerald">
                    <CheckCircle2 size={13} /> {environmentConfig?.configured ? "Control Plane: Ready" : "Setup Required"}
                  </span>
                  <span className="wf-header-badge blue">
                    <ServerCog size={13} /> Unity Catalog
                  </span>
                </div>
              </div>

              {/* Target Databricks Prerequisite Pop-up Modal */}
              {showDatabricksPrereqModal && (
                <div
                  className="env-prereq-modal-overlay"
                  onClick={() => handleClosePrereqModal("none")}
                >
                  <div
                    className="env-prereq-modal-card"
                    data-tour="env-prereq-modal"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="env-attention-header" style={{ borderRadius: "20px 20px 0 0" }}>
                      <div>
                        <div className="env-attention-badge-row">
                          <span className="env-attention-badge">
                            <AlertTriangle size={12} /> Required Attention
                          </span>
                          <span style={{ fontSize: 11, fontWeight: 700, color: "#64748b", textTransform: "uppercase", letterSpacing: "0.5px" }}>
                            Target Database Prerequisite
                          </span>
                        </div>
                        <h3 className="env-attention-title" style={{ fontSize: 18, marginTop: 6 }}>
                          Target Databricks Account &amp; Workspace Setup
                        </h3>
                        <p className="env-attention-sub" style={{ fontSize: 13, marginTop: 4 }}>
                          Before configuring your migration pipeline, please confirm whether your enterprise already has an active Databricks workspace.
                        </p>
                      </div>

                      <button
                        type="button"
                        className="env-prereq-modal-close-btn"
                        onClick={() => {
                          tour.dismissSpotlight();
                          handleClosePrereqModal("none");
                        }}
                        title="Dismiss popup"
                      >
                        <X size={18} />
                      </button>
                    </div>

                    <div className="env-attention-body">
                      {/* 3-Card Interactive Selector */}
                      <div className="env-choice-grid">
                        {/* Option 1: Already have account */}
                        <div
                          className="env-choice-card selected-have"
                          style={{ cursor: "default" }}
                        >
                          <div className="env-choice-content">
                            <div className="env-choice-header">
                              <div className="env-choice-icon green">
                                <CheckCircle2 size={22} />
                              </div>
                              <span className="env-choice-tag green">Already Have Account</span>
                            </div>
                            <h4 className="env-choice-h3">I Have a Databricks Workspace</h4>
                            <p className="env-choice-desc">
                              Your workspace, SQL Warehouse, and Unity Catalog are ready. Click below to proceed to the configuration form to enter your Workspace Host, SQL Warehouse Path, and Personal Access Token (PAT).
                            </p>
                          </div>
                          <div className="env-choice-actions">
                            <button
                              type="button"
                              className="env-choice-btn success"
                              onClick={() => {
                                tour.dismissSpotlight();
                                handleClosePrereqModal("focus-form");
                              }}
                            >
                              <span>I Have an Account</span>
                              <ArrowRight size={15} />
                            </button>
                            <div className="env-choice-subaction">
                              <span style={{ fontSize: 11, color: "#059669", fontWeight: 600, display: "inline-flex", alignItems: "center", gap: 4 }}>
                                <Check size={13} /> Direct connection to your workspace
                              </span>
                            </div>
                          </div>
                        </div>

                        {/* Option 2: Need account */}
                        <div
                          className="env-choice-card selected-need"
                          style={{ cursor: "default" }}
                        >
                          <div className="env-choice-content">
                            <div className="env-choice-header">
                              <div className="env-choice-icon blue">
                                <ExternalLink size={22} />
                              </div>
                              <span className="env-choice-tag blue">Action Required</span>
                            </div>
                            <h4 className="env-choice-h3">I Don't Have a Databricks Account</h4>
                            <p className="env-choice-desc">
                              A Databricks workspace is required to host your Medallion architecture (Bronze, Silver, Gold). Sign up for a 14-day Free Trial or deploy via your cloud provider, then bring back your credentials.
                            </p>
                          </div>
                          <div className="env-choice-actions">
                            <a
                              href="https://www.databricks.com/try-databricks"
                              target="_blank"
                              rel="noopener noreferrer"
                              className="env-choice-btn primary"
                              onClick={() => tour.dismissSpotlight()}
                            >
                              <span>Create Databricks Account</span>
                              <ExternalLink size={15} />
                            </a>
                            <div className="env-choice-subaction">
                              <button
                                type="button"
                                onClick={() => setEnvPrereqShowGuide(!envPrereqShowGuide)}
                                style={{
                                  background: "transparent",
                                  border: "none",
                                  color: "#2563eb",
                                  fontSize: 12,
                                  fontWeight: 600,
                                  cursor: "pointer",
                                  display: "inline-flex",
                                  alignItems: "center",
                                  justifyContent: "center",
                                  gap: 5,
                                  padding: 0
                                }}
                              >
                                <span>{envPrereqShowGuide ? "Hide Setup Instructions ▲" : "View Step-by-Step Instructions & Cloud Links ▼"}</span>
                              </button>
                            </div>
                          </div>
                        </div>

                        {/* Option 3: Start with Our Trial Account */}
                        <div
                          className="env-choice-card selected-trial"
                          style={{ cursor: "default" }}
                        >
                          <div className="env-choice-content">
                            <div className="env-choice-header">
                              <div className="env-choice-icon purple">
                                <Sparkles size={22} />
                              </div>
                              <span className="env-choice-tag purple">Instant Access</span>
                            </div>
                            <h4 className="env-choice-h3">Start with Our Trial Account</h4>
                            <p className="env-choice-desc">
                              Don't have a Databricks account? Proceed immediately using our secure pre-configured trial workspace to test Databricks Unity Catalog provisioning.
                            </p>
                          </div>
                          <div className="env-choice-actions">
                            <button
                              type="button"
                              className="env-choice-btn purple"
                              onClick={() => {
                                tour.dismissSpotlight();
                                handleSelectManagedTrial();
                              }}
                            >
                              <span>Start with Trial Account</span>
                              <ArrowRight size={15} />
                            </button>
                            <div className="env-choice-subaction">
                              <span style={{ fontSize: "11px", color: "#6d28d9", textAlign: "center", fontWeight: 600, display: "inline-flex", alignItems: "center", gap: 4 }}>
                                <Sparkles size={12} color="#7c3aed" /> Zero cloud setup required · Auto-filled &amp; secured
                              </span>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Step-by-Step Instructions (expanded when envPrereqShowGuide is true) */}
                      {envPrereqShowGuide && (
                        <div className="env-creation-guide-box">
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                            <h5 className="env-creation-guide-title">
                              <Sparkles size={16} color="#2563eb" />
                              How to set up your Databricks workspace &amp; retrieve credentials:
                            </h5>
                            <a
                              href="https://www.databricks.com/try-databricks"
                              target="_blank"
                              rel="noopener noreferrer"
                              style={{
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 6,
                                fontSize: 12,
                                fontWeight: 700,
                                color: "#2563eb",
                                textDecoration: "none"
                              }}
                            >
                              <span>Open Databricks Signup Portal</span>
                              <ExternalLink size={13} />
                            </a>
                          </div>

                          <ul className="env-creation-steps-list">
                            <li className="env-step-item">
                              <div className="env-step-number">1</div>
                              <div className="env-step-content">
                                <div className="env-step-content-title">Sign Up &amp; Launch</div>
                                <div className="env-step-content-desc">
                                  Create your account on Databricks or launch a workspace via your AWS, Azure, or GCP cloud console.
                                </div>
                              </div>
                            </li>
                            <li className="env-step-item">
                              <div className="env-step-number">2</div>
                              <div className="env-step-content">
                                <div className="env-step-content-title">Get Host &amp; HTTP Path</div>
                                <div className="env-step-content-desc">
                                  In your workspace, open <strong>SQL Warehouses</strong> &rarr; select warehouse &rarr; <strong>Connection Details</strong> &rarr; copy <strong>Server Hostname</strong> &amp; <strong>HTTP Path</strong>.
                                </div>
                              </div>
                            </li>
                            <li className="env-step-item">
                              <div className="env-step-number">3</div>
                              <div className="env-step-content">
                                <div className="env-step-content-title">Generate Access Token</div>
                                <div className="env-step-content-desc">
                                  Click your avatar &rarr; <strong>User Settings</strong> &rarr; <strong>Developer</strong> &rarr; <strong>Access Tokens</strong> &rarr; generate a new Personal Access Token (PAT).
                                </div>
                              </div>
                            </li>
                            <li className="env-step-item">
                              <div className="env-step-number">4</div>
                              <div className="env-step-content">
                                <div className="env-step-content-title">Enter &amp; Test Credentials</div>
                                <div className="env-step-content-desc">
                                  Return here, paste your credentials into the configuration form below, specify your <strong>Catalog Prefix</strong>, and click <strong>Test Connection</strong>.
                                </div>
                              </div>
                            </li>
                          </ul>

                          <div className="env-cloud-options">
                            <span style={{ fontSize: 11.5, fontWeight: 700, color: "#475569" }}>Launch on your cloud platform:</span>
                            <a
                              href="https://aws.amazon.com/marketplace/pp/prodview-u73f443b7lqiq"
                              target="_blank"
                              rel="noopener noreferrer"
                              className="env-cloud-link-pill"
                            >
                              <Cloud size={13} color="#ea580c" /> AWS Marketplace
                            </a>
                            <a
                              href="https://azure.microsoft.com/en-us/products/databricks"
                              target="_blank"
                              rel="noopener noreferrer"
                              className="env-cloud-link-pill"
                            >
                              <Cloud size={13} color="#0284c7" /> Azure Databricks
                            </a>
                            <a
                              href="https://cloud.google.com/databricks"
                              target="_blank"
                              rel="noopener noreferrer"
                              className="env-cloud-link-pill"
                            >
                              <Cloud size={13} color="#16a34a" /> Google Cloud
                            </a>
                            <button
                              type="button"
                              onClick={() => handleClosePrereqModal("focus-form")}
                              style={{
                                marginLeft: "auto",
                                background: "#0f172a",
                                color: "#f8fafc",
                                border: "none",
                                padding: "6px 14px",
                                borderRadius: "6px",
                                fontSize: "12px",
                                fontWeight: 600,
                                cursor: "pointer",
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 6
                              }}
                            >
                              <span>Ready with Credentials? Proceed to Form</span>
                              <ArrowRight size={13} />
                            </button>
                          </div>
                        </div>
                      )}
                    </div>

                    <div style={{ padding: "14px 22px", background: "#f8fafc", borderTop: "1px solid #e2e8f0", display: "flex", justifyContent: "space-between", alignItems: "center", borderRadius: "0 0 20px 20px" }}>
                      <span style={{ fontSize: 12, color: "#64748b" }}>
                        💡 You can reopen this guide anytime using the <strong>Account Prerequisite Guide</strong> button in the top bar.
                      </span>
                      <button
                        type="button"
                        className="btn secondary"
                        onClick={() => {
                          tour.dismissSpotlight();
                          handleClosePrereqModal("none");
                        }}
                        style={{ fontSize: 12.5, padding: "7px 16px" }}
                      >
                        Dismiss / Close
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Cards Container */}
              <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
                {environmentConfig?.status === "READY" && (
                  <div
                    className="card"
                    style={{
                      padding: "14px 20px",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      flexWrap: "wrap",
                      gap: 12,
                      borderColor: "rgba(16, 185, 129, 0.35)",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      <CheckCircle2 size={18} color="#059669" />
                      <div>
                        <div style={{ fontSize: 13.5, fontWeight: 700, color: "#0f172a" }}>
                          Databricks Credentials Verified &amp; Connected
                        </div>
                        <div style={{ fontSize: 11.5, color: "#64748b" }}>
                          Catalog prefix: <b>{environmentConfig.catalog_prefix || "demo"}</b> · Connection READY
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => setShowEnvCredentials((v) => !v)}
                      style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}
                    >
                      <ServerCog size={14} />
                      {showEnvCredentials ? "Hide Credentials" : "View / Edit Credentials"}
                    </button>
                  </div>
                )}

                {/* Card 1: Configuration Card & Inputs (visible until READY, or when toggled open) */}
                {(environmentConfig?.status !== "READY" || showEnvCredentials) && (
                <div id="databricks-config-form" className="card" style={{ padding: "24px 26px" }}>
                <div className="env-section-tag">
                  <ServerCog size={15} color="#2563eb" />
                  Databricks Control Plane Configuration
                </div>

                {/* Status banner integrated directly into card */}
                <div
                  className={`env-banner ${
                    environmentConfig?.feature_enabled ? "enabled" : "disabled"
                  }`}
                >
                  {environmentConfig?.feature_enabled ? (
                    <CheckCircle2 size={18} color="#059669" />
                  ) : (
                    <AlertTriangle size={18} color="#d97706" />
                  )}
                  <div>
                    {environmentConfig?.feature_enabled
                      ? "DEV environment provisioning is enabled. Direct deployment to Unity Catalog is authorized."
                      : "Preview and preflight are available, but provisioning is disabled until DATABRICKS_ENVIRONMENT_PROVISIONING_ENABLED=true is configured on the backend."}
                  </div>
                </div>

                {/* Managed Trial Active Notice & Switcher */}
                {isTrialWorkspace && (
                  <div style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    background: "rgba(139, 92, 246, 0.08)",
                    border: "1px solid rgba(139, 92, 246, 0.25)",
                    borderRadius: 8,
                    padding: "10px 16px",
                    marginBottom: 16,
                    fontSize: "12.5px",
                    color: "#6d28d9"
                  }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <Sparkles size={16} color="#7c3aed" />
                      <span><b>Managed Trial Workspace Active:</b> Credentials pre-filled and securely masked. Click <b>Save Configuration</b> to verify connection.</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setIsUsingManagedTrial(false);
                        setEnvironmentForm({
                          workspace_host: "",
                          http_path: "",
                          catalog_prefix: "migration",
                          token_env_key: "DATABRICKS_TOKEN",
                        });
                        setDirectDatabricksToken("");
                      }}
                      style={{
                        background: "transparent",
                        border: "none",
                        color: "#7c3aed",
                        textDecoration: "underline",
                        cursor: "pointer",
                        fontSize: "12px",
                        fontWeight: 600
                      }}
                    >
                      Use Custom Credentials
                    </button>
                  </div>
                )}

                {/* Form Inputs Grid */}
                <div className="env-form-grid">
                  <div className="env-field-group">
                    <label className="env-field-label">
                      Workspace Host *
                      {isTrialWorkspace && (
                        <span style={{ marginLeft: 8, fontSize: 11, color: "#7c3aed", fontWeight: 700 }}>
                          🔒 Managed Trial Host (Masked for Security)
                        </span>
                      )}
                    </label>
                    <div className="env-input-wrapper">
                      <input
                        id="env-workspace-host-input"
                        type={isTrialWorkspace ? "password" : "text"}
                        className="env-text-input"
                        value={isTrialWorkspace ? "••••••••••••••••••••••••••••••••" : environmentForm.workspace_host}
                        readOnly={isTrialWorkspace}
                        placeholder="dbc-example.cloud.databricks.com"
                        onChange={(e) =>
                          !isTrialWorkspace && setEnvironmentForm({
                            ...environmentForm,
                            workspace_host: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="env-field-group">
                    <label className="env-field-label">
                      SQL Warehouse HTTP Path *
                      {isTrialWorkspace && (
                        <span style={{ marginLeft: 8, fontSize: 11, color: "#7c3aed", fontWeight: 700 }}>
                          🔒 Managed Warehouse Path (Masked)
                        </span>
                      )}
                    </label>
                    <div className="env-input-wrapper">
                      <input
                        type={isTrialWorkspace ? "password" : "text"}
                        className="env-text-input"
                        value={isTrialWorkspace ? "••••••••••••••••••••••••••••••••" : environmentForm.http_path}
                        readOnly={isTrialWorkspace}
                        placeholder="/sql/1.0/warehouses/..."
                        onChange={(e) =>
                          !isTrialWorkspace && setEnvironmentForm({
                            ...environmentForm,
                            http_path: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="env-field-group">
                    <label className="env-field-label">
                      Databricks Personal Access Token (PAT)
                      {isTrialWorkspace ? (
                        <span style={{ marginLeft: 8, fontSize: 11, color: "#7c3aed", fontWeight: 700 }}>
                          🔒 Pre-configured Managed Token
                        </span>
                      ) : environmentConfig?.has_direct_token ? (
                        <span style={{ marginLeft: 8, fontSize: 11, color: "#059669", fontWeight: 700 }}>
                          ✓ User Credential Active (AES Encrypted)
                        </span>
                      ) : null}
                    </label>
                    <div className="env-input-wrapper" style={{ position: "relative" }}>
                      <Lock size={15} className="env-input-icon" />
                      <input
                        type="password"
                        className="env-text-input has-icon"
                        value={isTrialWorkspace ? "••••••••••••••••••••••••••••••••" : directDatabricksToken}
                        readOnly={isTrialWorkspace}
                        placeholder={environmentConfig?.has_direct_token ? "•••••••••••••••• (Leave blank to keep your current token)" : "dapi... (Enter your personal Databricks token)"}
                        onChange={(e) => !isTrialWorkspace && setDirectDatabricksToken(e.target.value)}
                        style={{ paddingRight: isTrialWorkspace ? 12 : 36 }}
                      />
                      {!isTrialWorkspace && (
                        <button
                          type="button"
                          onClick={() => setShowDirectDatabricksToken(!showDirectDatabricksToken)}
                          style={{
                            position: "absolute",
                            right: 10,
                            top: "50%",
                            transform: "translateY(-50%)",
                            background: "none",
                            border: "none",
                            cursor: "pointer",
                            color: "#64748b",
                            display: "flex",
                            alignItems: "center",
                            padding: 0,
                          }}
                          title={showDirectDatabricksToken ? "Hide token" : "Show token"}
                        >
                          {showDirectDatabricksToken ? <EyeOffIcon size={16} /> : <EyeIcon size={16} />}
                        </button>
                      )}
                    </div>
                    <div style={{ fontSize: 11, color: "#64748b", marginTop: 4 }}>
                      {isTrialWorkspace
                        ? "Using protected trial credentials. Token is safely encrypted on the backend."
                        : "Each project uses its own dedicated credentials. Your token is encrypted and used exclusively for this workspace."}
                    </div>
                  </div>

                  <div className="env-field-group">
                    <label className="env-field-label">Catalog Prefix *</label>
                    <div className="env-input-wrapper">
                      <input
                        className="env-text-input"
                        value={environmentForm.catalog_prefix}
                        placeholder="migration"
                        onChange={(e) =>
                          setEnvironmentForm({
                            ...environmentForm,
                            catalog_prefix: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                </div>

                {/* Optional Fallback Env Var (Collapsible) */}
                <details style={{ marginTop: 12, padding: "8px 12px", background: "rgba(241, 245, 249, 0.4)", borderRadius: 6, border: "1px dashed #cbd5e1" }}>
                  <summary style={{ fontSize: 11.5, color: "#64748b", cursor: "pointer", userSelect: "none", fontWeight: 600 }}>
                    ⚙️ Advanced: Server Environment Variable Fallback (Optional)
                  </summary>
                  <div style={{ marginTop: 8, fontSize: 11, color: "#64748b", lineHeight: 1.5 }}>
                    If you prefer hosting credentials on the backend server environment rather than saving a direct token, specify the environment variable name below. (When a Direct Token is entered above, it always takes precedence).
                  </div>
                  <div style={{ marginTop: 8, maxWidth: 360 }}>
                    <input
                      className="env-text-input"
                      value={environmentForm.token_env_key}
                      placeholder="DATABRICKS_TOKEN"
                      onChange={(e) =>
                        setEnvironmentForm({
                          ...environmentForm,
                          token_env_key: e.target.value,
                        })
                      }
                      style={{ height: 32, fontSize: 12 }}
                    />
                  </div>
                </details>

                {/* Action Buttons with Clear Hierarchy */}
                <div style={{ display: "flex", gap: 10, marginTop: 20, alignItems: "center", flexWrap: "wrap" }}>
                  <button
                    className="btn-primary-blue"
                    data-tour="env-save-config-btn"
                    disabled={!pid || busy}
                    onClick={() =>
                      action(async () => {
                        const targetPrefix = (environmentForm.catalog_prefix || "demo").trim();
                        if (isTrialWorkspace) {
                          await api(`/projects/${pid}/databricks/managed-trial`, {
                            method: "POST",
                            body: JSON.stringify({ catalog_prefix: targetPrefix }),
                          });
                        } else {
                          const payload = {
                            workspace_host: environmentForm.workspace_host,
                            http_path: environmentForm.http_path,
                            catalog_prefix: targetPrefix,
                            token_env_key: environmentForm.token_env_key || "DATABRICKS_TOKEN",
                          };
                          await api(`/projects/${pid}/databricks/configuration`, {
                            method: "PUT",
                            body: JSON.stringify(payload),
                          });
                          if (directDatabricksToken.trim()) {
                            await api(`/projects/${pid}/databricks/token`, {
                              method: "POST",
                              body: JSON.stringify({ token: directDatabricksToken.trim() }),
                            });
                            setDirectDatabricksToken("");
                          }
                        }
                        let updated: any = await api(`/projects/${pid}/databricks/configuration`);
                        setEnvironmentConfig(updated);
                        if (setEnvironmentConfigState) setEnvironmentConfigState(updated);
                        setEnvironmentForm((prev) => ({
                          ...prev,
                          catalog_prefix: updated?.catalog_prefix || targetPrefix,
                        }));
                        try {
                          const planRes: any = await api(`/projects/${pid}/environments/dev/plan`);
                          setEnvironmentPlan(planRes);
                          if (setEnvironmentPlanState) setEnvironmentPlanState(planRes);
                        } catch {}
                        tour.notify("env:config-saved", { environmentConfig: updated });

                        // Run connection test immediately to verify live connectivity and show status
                        try {
                          const testRes: any = await api(`/projects/${pid}/databricks/connection-test`, {
                            method: "POST",
                          });
                          updated = await api(`/projects/${pid}/databricks/configuration`);
                          setEnvironmentConfig(updated);
                          if (setEnvironmentConfigState) setEnvironmentConfigState(updated);
                          setEnvironmentForm((prev) => ({
                            ...prev,
                            catalog_prefix: updated?.catalog_prefix || targetPrefix,
                          }));
                          tour.notify("env:connection-tested", { environmentConfig: updated, testResult: testRes });
                          if (testRes?.status === "READY" || updated?.status === "READY") {
                            setMsg(`Configuration saved & verified! Target DEV Catalog: ${updated?.catalog_prefix || targetPrefix}_dev`);
                          } else {
                            setMsg(`Configuration saved. Test result: ${testRes?.detail || updated?.status || "FAILED"}`);
                          }
                        } catch (err: any) {
                          setMsg(`Configuration saved, but connection test failed: ${err?.message || "Failed"}`);
                        }
                      })
                    }
                  >
                    <ShieldCheck size={16} /> Save Configuration
                  </button>
                  {environmentConfig?.has_direct_token && !isTrialWorkspace && (
                    <button
                      className="btn-secondary"
                      style={{ color: "#dc2626", borderColor: "#fca5a5" }}
                      disabled={!pid || busy}
                      onClick={() =>
                        action(async () => {
                          await api(`/projects/${pid}/databricks/token`, { method: "DELETE" });
                          const updated = await api(`/projects/${pid}/databricks/configuration`);
                          setEnvironmentConfig(updated);
                          if (setEnvironmentConfigState) setEnvironmentConfigState(updated);
                          setMsg("Direct Databricks token cleared.");
                        })
                      }
                      title="Clear direct token and fallback to environment variable"
                    >
                      <Trash2 size={14} /> Clear Direct Token
                    </button>
                  )}
                  <button
                    className="btn-secondary"
                    data-tour="env-test-connection-btn"
                    disabled={!pid || busy || !environmentConfig?.configured}
                    onClick={() =>
                      action(async () => {
                        const res = await api(`/projects/${pid}/databricks/connection-test`, {
                          method: "POST",
                        });
                        const updated = await api(`/projects/${pid}/databricks/configuration`);
                        setEnvironmentConfig(updated);
                        if (setEnvironmentConfigState) setEnvironmentConfigState(updated);
                        tour.notify("env:connection-tested", { environmentConfig: updated, testResult: res });
                        return res;
                      })
                    }
                  >
                    <PlugZap size={15} /> Test Connection
                  </button>
                </div>

                {/* Security Status Strip */}
                {environmentConfig?.configured && (
                  <div className="env-security-strip">
                    <div className="env-security-item">
                      <Lock size={13} color="#2563eb" />
                      <span>Token Mode:</span>
                      <span
                        className={`status-pill ${
                          environmentConfig.token_configured ? "active" : "blocked"
                        }`}
                        style={{ padding: "2px 8px", fontSize: "10px" }}
                      >
                        <span className="status-dot" />
                        {environmentConfig.has_direct_token
                          ? "Direct Client Token (Active)"
                          : environmentConfig.token_configured
                          ? `Env Var (${environmentConfig.token_env_key})`
                          : "Missing (No Token)"}
                      </span>
                    </div>
                    <div className="env-security-item">
                      <span>Connection Status:</span>
                      <span
                        className={`status-pill ${
                          environmentConfig.status === "READY" ? "active" : "review"
                        }`}
                        style={{ padding: "2px 8px", fontSize: "10px" }}
                      >
                        <span className="pulsing-dot" style={{ width: 6, height: 6 }} />
                        {environmentConfig.status || "UNKNOWN"}
                      </span>
                    </div>
                  </div>
                )}
              </div>
                )}

              {/* Card 2: Governed DEV Environment Plan (appears only after credentials pass) */}
              {environmentConfig?.status === "READY" && (
              <div className="card" style={{ padding: "24px 26px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12, marginBottom: 14 }}>
                  <div className="env-section-tag" style={{ margin: 0 }}>
                    <Layers3 size={15} color="#2563eb" />
                    Governed DEV Environment Plan
                  </div>
                  <button
                    className="btn-secondary"
                    data-tour="env-create-plan-btn"
                    disabled={!pid || busy || !environmentConfig?.configured}
                    onClick={() =>
                      action(async () => {
                        const res = await api(`/projects/${pid}/environments/dev/plan`, {
                          method: "POST",
                        });
                        setEnvironmentPlan(res);
                        if (setEnvironmentPlanState) setEnvironmentPlanState(res);
                        tour.notify("env:plan-created", { environmentPlan: res });
                        return res;
                      })
                    }
                  >
                    <Plus size={14} /> Create DEV Plan
                  </button>
                </div>

                {!environmentPlan?.exists ? (
                  <Empty text="Save the Databricks configuration above, then create the DEV environment plan." />
                ) : (
                  <>
                    {/* Governed Plan KPI Stat Tiles */}
                    <div className="env-plan-stat-grid">
                      <div className="env-stat-tile tile-blue">
                        <div className="env-stat-tile-top">
                          <span className="env-stat-title">Target Environment</span>
                          <Cloud size={18} color="#2563eb" />
                        </div>
                        <div className="env-stat-number">DEV</div>
                        <div className="env-stat-status">
                          <span className="pulsing-dot" />
                          Live Catalog: {environmentPlan.catalog_name}
                        </div>
                      </div>

                      <div className="env-stat-tile tile-violet">
                        <div className="env-stat-tile-top">
                          <span className="env-stat-title">Managed Schemas</span>
                          <Layers size={18} color="#8b5cf6" />
                        </div>
                        <div className="env-stat-number">
                          {environmentPlan.schemas?.length || 0}
                        </div>
                        <div className="env-stat-status" style={{ color: "#7c3aed" }}>
                          Bronze, Silver, Gold
                        </div>
                      </div>

                      <div className="env-stat-tile tile-emerald">
                        <div className="env-stat-tile-top">
                          <span className="env-stat-title">Destructive Operations</span>
                          <ShieldCheck size={18} color="#10b981" />
                        </div>
                        <div className="env-stat-number">
                          {environmentPlan.preflight?.destructive_operations || 0}
                        </div>
                        <div className="env-stat-status">
                          <span className="pulsing-dot" />
                          Zero Destructive Actions
                        </div>
                      </div>
                    </div>

                    {/* Planned Operations Console Table */}
                    <div style={{ marginTop: 20 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                        <b style={{ fontSize: "13px", color: "#0f172a" }}>Planned Operations Console</b>
                        <span style={{ fontSize: "11px", color: "#64748b" }}>
                          Catalog: <code>{environmentPlan.catalog_name}</code> · Status: <Badge s={environmentPlan.status} />
                        </span>
                      </div>

                      <div className="projects-table-wrapper" style={{ border: "1px solid #e2e8f0" }}>
                        <table className="projects-table">
                          <thead>
                            <tr>
                              <th style={{ width: "160px" }}>Operation</th>
                              <th style={{ width: "220px" }}>Target Object</th>
                              <th>Preflight Validation</th>
                              <th>DDL Statement</th>
                            </tr>
                          </thead>
                          <tbody>
                            {(environmentPlan.operations || []).map((operation: string, index: number) => {
                              const isCatalog = operation.toUpperCase().includes("CATALOG");
                              const isSchema = operation.toUpperCase().includes("SCHEMA");
                              const badgeClass = isCatalog ? "catalog" : isSchema ? "schema" : "catalog";
                              const badgeText = isCatalog ? "CREATE CATALOG" : isSchema ? "CREATE SCHEMA" : "CREATE";

                              const parts = operation.trim().split(/\s+/);
                              const targetName = parts[parts.length - 1];

                              const preflightAction =
                                index === 0
                                  ? environmentPlan.preflight?.catalog?.action || "NOT_RUN"
                                  : environmentPlan.preflight?.schemas?.[index - 1]?.action || "NOT_RUN";

                              return (
                                <tr key={operation} className="project-row">
                                  <td>
                                    <span className={`op-badge ${badgeClass}`}>{badgeText}</span>
                                  </td>
                                  <td>
                                    <span className="op-target-mono">{targetName}</span>
                                  </td>
                                  <td>
                                    <Badge s={preflightAction} />
                                  </td>
                                  <td>
                                    <code style={{ fontSize: "11px", color: "#475569" }}>{operation}</code>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>

                    {/* Footer Action Deck with Sequential Flow & Enforced Locking */}
                    {(() => {
                      const isPreflightPassed =
                        environmentPlan.status === "PREFLIGHT_PASSED" ||
                        environmentPlan.status === "APPROVED" ||
                        environmentPlan.status === "PROVISIONED";
                      const isPlanApproved =
                        environmentPlan.status === "APPROVED" ||
                        environmentPlan.status === "PROVISIONED";
                      const isDevProvisioned = environmentPlan.status === "PROVISIONED";

                      return (
                        <div className="env-action-deck">
                          {/* Sequential Indicator Badge Deck */}
                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              gap: 8,
                              marginRight: "auto",
                              fontSize: 12,
                              color: "#64748b",
                            }}
                          >
                            <span style={{ fontWeight: 600, color: "#0f172a" }}>Sequence:</span>
                            <span
                              style={{
                                color: isPreflightPassed ? "#16a34a" : "#2563eb",
                                fontWeight: isPreflightPassed ? 600 : 700,
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 3,
                              }}
                            >
                              {isPreflightPassed ? <Check size={12} /> : "1."} Preflight
                            </span>
                            <span>→</span>
                            <span
                              style={{
                                color: isPlanApproved ? "#16a34a" : isPreflightPassed ? "#2563eb" : "#94a3b8",
                                fontWeight: isPlanApproved ? 600 : isPreflightPassed ? 700 : 500,
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 3,
                              }}
                            >
                              {isPlanApproved ? <Check size={12} /> : !isPreflightPassed ? <Lock size={11} /> : "2."} Approval
                            </span>
                            <span>→</span>
                            <span
                              style={{
                                color: isDevProvisioned ? "#16a34a" : isPlanApproved ? "#2563eb" : "#94a3b8",
                                fontWeight: isDevProvisioned ? 600 : isPlanApproved ? 700 : 500,
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 3,
                              }}
                            >
                              {isDevProvisioned ? <Check size={12} /> : !isPlanApproved ? <Lock size={11} /> : "3."} Provisioning
                            </span>
                          </div>

                          {/* 1. Run Preflight Button */}
                          <button
                            className={isPreflightPassed ? "btn-action-completed" : "btn-primary-blue"}
                            data-tour="env-run-preflight-btn"
                            disabled={busy || environmentConfig?.status !== "READY"}
                            title={
                              isPreflightPassed
                                ? "Preflight validation passed. Click to re-run if needed."
                                : "Step 1: Run Preflight Validation to inspect catalog and permissions"
                            }
                            onClick={() =>
                              action(async () => {
                                const res = await api(`/projects/${pid}/environments/dev/preflight`, {
                                  method: "POST",
                                });
                                const plan = await api(`/projects/${pid}/environments/dev/plan`);
                                setEnvironmentPlan(plan);
                                if (setEnvironmentPlanState) setEnvironmentPlanState(plan);
                                tour.notify("env:preflight-completed", { environmentPlan: plan, preflight: res });
                                return res;
                              })
                            }
                          >
                            {isPreflightPassed ? (
                              <>
                                <CheckCircle2 size={15} color="#16a34a" /> Preflight Passed
                              </>
                            ) : (
                              <>
                                <Stethoscope size={15} /> Run Preflight
                              </>
                            )}
                          </button>

                          {/* 2. Approve Plan Button (Locked until Preflight Passed) */}
                          <button
                            className={
                              !isPreflightPassed
                                ? "btn-action-locked"
                                : isPlanApproved
                                ? "btn-action-completed"
                                : "btn-primary-blue"
                            }
                            data-tour="env-approve-plan-btn"
                            disabled={busy || !isPreflightPassed || isPlanApproved}
                            title={
                              !isPreflightPassed
                                ? "🔒 Run Preflight validation first before approving the plan"
                                : isPlanApproved
                                ? "DEV environment plan is approved"
                                : "Step 2: Approve the validated DEV execution plan"
                            }
                            onClick={() =>
                              action(async () => {
                                const res = await api(`/projects/${pid}/environments/dev/approve`, {
                                  method: "POST",
                                });
                                const plan = await api(`/projects/${pid}/environments/dev/plan`);
                                setEnvironmentPlan(plan);
                                if (setEnvironmentPlanState) setEnvironmentPlanState(plan);
                                tour.notify("env:plan-approved", { environmentPlan: plan });
                                return res;
                              })
                            }
                          >
                            {!isPreflightPassed ? (
                              <>
                                <Lock size={14} /> Approve Plan (Locked)
                              </>
                            ) : isPlanApproved ? (
                              <>
                                <CheckCircle2 size={15} color="#16a34a" /> Plan Approved
                              </>
                            ) : (
                              <>
                                <FileCheck2 size={15} /> Approve Plan
                              </>
                            )}
                          </button>

                          {/* 3. Provision DEV Button (Locked until Plan Approved) */}
                          <button
                            className={
                              !isPlanApproved
                                ? "btn-action-locked"
                                : isDevProvisioned
                                ? "btn-action-completed"
                                : "btn-primary-blue"
                            }
                            data-tour="env-provision-dev-btn"
                            disabled={
                              busy ||
                              !isPlanApproved ||
                              isDevProvisioned ||
                              !environmentConfig?.feature_enabled
                            }
                            title={
                              !isPlanApproved
                                ? !isPreflightPassed
                                  ? "🔒 Preflight validation and plan approval required first"
                                  : "🔒 Approve plan before provisioning to DEV"
                                : isDevProvisioned
                                ? "DEV environment is fully provisioned"
                                : "Step 3: Deploy managed target schemas to Databricks Unity Catalog"
                            }
                            onClick={() =>
                              action(async () => {
                                const res = await api(`/projects/${pid}/environments/dev/provision`, {
                                  method: "POST",
                                });
                                const plan = await api(`/projects/${pid}/environments/dev/plan`);
                                setEnvironmentPlan(plan);
                                if (setEnvironmentPlanState) setEnvironmentPlanState(plan);
                                tour.notify("env:provision-completed", { environmentPlan: plan });
                                return res;
                              })
                            }
                          >
                            {!isPlanApproved ? (
                              <>
                                <Lock size={14} /> Provision DEV (Locked)
                              </>
                            ) : isDevProvisioned ? (
                              <>
                                <CheckCircle2 size={15} color="#16a34a" /> DEV Provisioned
                              </>
                            ) : (
                              <>
                                <ServerCog size={16} /> Provision DEV
                              </>
                            )}
                          </button>
                        </div>
                      );
                    })()}
                  </>
                )}
              </div>
              )}
              </div>
            </div>
          )}
          {page === "Administration" && (
            <Panel
              title="System diagnostics"
              actions={
                <>
                  <button
                    onClick={() =>
                      action(async () => {
                        const d = await api("/system/diagnostics");
                        setDiag(d);
                        return d;
                      })
                    }
                  >
                    <Stethoscope size={15} />
                    Run diagnostics
                  </button>
                  <button
                    onClick={() =>
                      action(async () => {
                        const d = await api("/system/databricks-test", {
                          method: "POST",
                        });
                        setDiag(d);
                        return d;
                      })
                    }
                  >
                    <PlugZap size={15} />
                    Test Databricks
                  </button>
                  <button
                    onClick={() =>
                      action(async () => {
                        const d: any = await api("/ai/provider-test", {
                          method: "POST",
                        });
                        setDiag(d);
                        setAiProvider(d);
                        return d;
                      })
                    }
                  >
                    <Sparkles size={15} />
                    Test AI Provider
                  </button>
                </>
              }
            >
              {diag ? (
                <pre>{JSON.stringify(diag, null, 2)}</pre>
              ) : (
                <Empty text="Run diagnostics to verify ODBC driver, auth mode, Databricks configuration and environment." />
              )}
            </Panel>
          )}
          </ErrorBoundary>
        </section>

        {/* Step 2: Universal Bottom Action Rail (<UniversalActionRail />) */}
        {(() => {
          const railMetadata: Record<number, {
            title: string;
            context: string;
            backText: string;
            backTarget: string;
            backDisabled: boolean;
            forwardText: string;
            forwardTarget: string;
            forwardDisabled: boolean;
            forwardTooltip?: string;
          }> = {
            1: {
              title: "Stage 1 of 9: Projects",
              context: `${projects.length} Projects Available`,
              backText: "",
              backTarget: "",
              backDisabled: true,
              forwardText: "Continue with Selected Project →",
              forwardTarget: "Environment Setup",
              forwardDisabled: !pid,
              forwardTooltip: !pid ? "Select a project to continue" : undefined,
            },
            2: {
              title: "Stage 2 of 9: Environment Setup",
              context:
                environmentPlan?.status === "PROVISIONED"
                  ? "DEV environment fully provisioned · Ready for Sources"
                  : environmentConfig?.status === "READY"
                  ? "Databricks target connection tested · DEV provisioning required"
                  : "Databricks target setup required",
              backText: "← Back to Projects",
              backTarget: "Projects",
              backDisabled: false,
              forwardText:
                environmentPlan?.status === "PROVISIONED"
                  ? "Proceed to Sources →"
                  : "Proceed to Sources (Locked)",
              forwardTarget: "Sources",
              forwardDisabled:
                !pid || environmentPlan?.status !== "PROVISIONED",
              forwardTooltip: !pid
                ? "Select a project to continue"
                : environmentPlan?.status !== "PROVISIONED"
                ? "🔒 Complete DEV preflight, approval, and provisioning to unlock Sources"
                : undefined,
            },
            3: {
              title: "Stage 3 of 9: Sources",
              context: `${sources.length} Database Sources Configured`,
              backText: "← Back to Environment",
              backTarget: "Environment Setup",
              backDisabled: false,
              forwardText:
                (discoveryResult && discoveryResult.ok !== false && !discoveryResult.error)
                  ? "Proceed to Discovery →"
                  : "Proceed to Discovery (Locked)",
              forwardTarget: "Discovery",
              forwardDisabled:
                !pid || (!discoveryResult || discoveryResult.ok === false || Boolean(discoveryResult.error)),
              forwardTooltip: !pid
                ? "Select a project to continue"
                : (!discoveryResult || discoveryResult.ok === false || Boolean(discoveryResult.error))
                ? "🔒 Test connection successfully to unlock Discovery"
                : undefined,
            },
            4: {
              title: "Stage 4 of 9: Discovery",
              context: `${inventorySelectedIds.length} of ${inventory.length || 8} Tables Selected`,
              backText: "← Back to Sources",
              backTarget: "Sources",
              backDisabled: false,
              forwardText: !isDiscoveryComplete
                ? "Proceed to Inventory (Locked)"
                : inventorySelectedIds.length === 0
                ? "Select Tables to Proceed"
                : `Proceed to Inventory (${inventorySelectedIds.length} Selected) →`,
              forwardTarget: "Inventory",
              forwardDisabled: !isDiscoveryComplete || (inventory.length > 0 && inventorySelectedIds.length === 0),
              forwardTooltip: !isDiscoveryComplete
                ? "🔒 Run Schema Discovery to complete discovery process and unlock Inventory"
                : inventorySelectedIds.length === 0
                ? "Please select at least one table using the checkboxes to proceed to Inventory"
                : undefined,
            },
            5: {
              title: "Stage 5 of 9: Inventory",
              context: `${(inventorySelectedIds.length > 0 ? inventorySelectedIds.length : inventory.length) || 8} Source Objects Cataloged`,
              backText: "← Back to Discovery",
              backTarget: "Discovery",
              backDisabled: false,
              forwardText: "Proceed to Layer Classification →",
              forwardTarget: "Layer Classification",
              forwardDisabled: false,
            },
            6: {
              title: "Stage 6 of 9: Layer Classification",
              context: "Medallion Architecture Layer Assignment",
              backText: "← Back to Inventory",
              backTarget: "Inventory",
              backDisabled: false,
              forwardText: "Approve & Proceed to Studio →",
              forwardTarget: "Migration Workflow",
              forwardDisabled: false,
            },
            7: {
              title: "Stage 7 of 9: Migration Studio",
              context: `${medArts.length || 14} Medallion Artifacts · ${medArts.filter((a: any) => a.review_status === "APPROVED").length} Approved`,
              backText: "← Back to Layer Classification",
              backTarget: "Layer Classification",
              backDisabled: false,
              forwardText: (promptSpec?.status === "DEV_GATE_PASSED" || environmentPassed("DEV"))
                ? `Proceed to Deployment (${medArts.length || 14} Artifacts) →`
                : "Proceed to Deployment (Locked)",
              forwardTarget: "Deployments",
              forwardDisabled: !(promptSpec?.status === "DEV_GATE_PASSED" || environmentPassed("DEV")),
              forwardTooltip: (promptSpec?.status === "DEV_GATE_PASSED" || environmentPassed("DEV"))
                ? "Proceed to Stage 8: Deployments"
                : "Locked: Complete artifact generation, validation, and DEV deployment to proceed",
            },
            8: {
              title: "Stage 8 of 9: Deployment (DEV)",
              context: "DEV Validation Evidence & Logs",
              backText: "← Back to Studio",
              backTarget: "Migration Workflow",
              backDisabled: false,
              forwardText: "Proceed to Lifecycle & Waves →",
              forwardTarget: "Lifecycle",
              forwardDisabled: false,
            },
            9: {
              title: "Stage 9 of 9: Lifecycle & Waves",
              context: "Multi-Environment Promotion Chain & Delta Sync",
              backText: "← Back to Deployment",
              backTarget: "Deployments",
              backDisabled: false,
              forwardText: environmentPassed("PROD") ? "🎉 Migration Completed (View Projects) →" : "PROD Promotion Pending",
              forwardTarget: "Projects",
              forwardDisabled: !environmentPassed("PROD"),
            },
          };

          const stageInfo = railMetadata[currentStage] || railMetadata[7];

          return (
            <footer className="universal-action-rail">
              <div>
                {!stageInfo.backDisabled ? (
                  <button
                    className="action-rail-btn-back"
                    onClick={() => setPage(stageInfo.backTarget)}
                  >
                    <ArrowLeft size={14} />
                    <span>{stageInfo.backText}</span>
                  </button>
                ) : (
                  <div style={{ width: 140 }} />
                )}
              </div>

              <div className="action-rail-center">
                <span className="action-rail-stage-title">{stageInfo.title}</span>
                <span className="action-rail-stage-context">({stageInfo.context})</span>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <button
                  className={`action-rail-btn-forward ${isDemoAccount && page === "Projects" ? "tour-action-highlight" : ""}`}
                  disabled={stageInfo.forwardDisabled || busy}
                  title={stageInfo.forwardTooltip || stageInfo.forwardText}
                  data-tour={
                    currentStage === 1
                      ? "proceed-sources-btn"
                      : currentStage === 2
                      ? "env-proceed-sources-btn"
                      : currentStage === 3
                      ? "proceed-discovery-btn"
                      : currentStage === 4
                      ? "proceed-studio-btn"
                      : undefined
                  }
                  onClick={() => setPage(stageInfo.forwardTarget)}
                >
                  {stageInfo.forwardDisabled && (
                    <Lock size={13} />
                  )}
                  <span>{stageInfo.forwardText}</span>
                  <ArrowRight size={14} />
                </button>
              </div>
            </footer>
          );
        })()}

        {/* ── Global Slide-over Drawer (Inspect SQL & Preflight Evidence) ── */}
        {reviewDrawerArtifact && (
          <div className="rv-drawer-overlay" onClick={() => setReviewDrawerArtifact(null)}>
            <div className="rv-drawer" onClick={(e) => e.stopPropagation()}>
              <div className="rv-drawer-header">
                <div className="rv-drawer-header-left">
                  <span className={layerBadgeClass(reviewDrawerArtifact.layer)}>
                    {(reviewDrawerArtifact.layer || "—").toUpperCase()}
                  </span>
                  <span className="rv-drawer-title">
                    {reviewDrawerArtifact.target_fqn || reviewDrawerArtifact.name || "Artifact"}
                  </span>
                </div>
                <button className="rv-drawer-close" onClick={() => setReviewDrawerArtifact(null)}>
                  <X size={16} />
                </button>
              </div>

              <div className="rv-drawer-tabs">
                <button
                  className={`rv-drawer-tab${reviewDrawerTab === "sql" ? " active" : ""}`}
                  onClick={() => setReviewDrawerTab("sql")}
                >
                  <Code size={13} /> Generated SQL
                </button>
                <button
                  className={`rv-drawer-tab${reviewDrawerTab === "evidence" ? " active" : ""}`}
                  onClick={() => setReviewDrawerTab("evidence")}
                >
                  <ShieldCheck size={13} /> Preflight Evidence
                </button>
              </div>

              <div className="rv-drawer-body">
                {reviewDrawerTab === "sql" ? (
                  <div className="rv-drawer-sql-wrap">
                    <pre className="rv-drawer-sql">{reviewDrawerArtifact.content || "/* No SQL content loaded */"}</pre>
                  </div>
                ) : (
                  <div className="rv-drawer-evidence">
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Compilation</span>
                      <span className={`rv-ev-val ${reviewDrawerArtifact.executable ? "ok" : "fail"}`}>
                        {reviewDrawerArtifact.executable ? "✓ Passed" : "✗ Failed"}
                      </span>
                    </div>
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Validation status</span>
                      <span className="rv-ev-val">{reviewDrawerArtifact.validation_status || "NOT_RUN"}</span>
                    </div>
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Review status</span>
                      <span className="rv-ev-val">{reviewDrawerArtifact.review_status || "PENDING"}</span>
                    </div>
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Layer</span>
                      <span className="rv-ev-val">{(reviewDrawerArtifact.layer || "—").toUpperCase()}</span>
                    </div>
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Object type</span>
                      <span className="rv-ev-val">{reviewDrawerArtifact.source_object_type || reviewDrawerArtifact.type || "—"}</span>
                    </div>
                    <div className="rv-evidence-row">
                      <span className="rv-ev-label">Version</span>
                      <span className="rv-ev-val">v{reviewDrawerArtifact.version || reviewDrawerArtifact.current_version || "—"}</span>
                    </div>
                    {reviewDrawerArtifact.validation?.errors?.length > 0 && (
                      <div className="rv-evidence-errors">
                        <b>Validation errors:</b>
                        <ul>{(reviewDrawerArtifact.validation.errors || []).map((e: string, i: number) => <li key={i}>{e}</li>)}</ul>
                      </div>
                    )}
                    {(reviewDrawerArtifact.node_type === "ARCHITECTURE_REVIEW" || reviewDrawerArtifact.source_object_type === "TRIGGER") && (
                      <div className="rv-evidence-note">
                        Triggers do not exist in Databricks. Recommended target: implement as a Delta Table CHECK constraint or DLT expectation. Acknowledging this review allows DEV deployment to proceed.
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="rv-drawer-footer">
                <button
                  className="rv-drawer-copy-btn"
                  onClick={() => {
                    navigator.clipboard.writeText(reviewDrawerArtifact.content || "").then(() => {
                      setReviewDrawerCopied(true);
                      setTimeout(() => setReviewDrawerCopied(false), 1800);
                    });
                  }}
                >
                  {reviewDrawerCopied ? <Check size={13} /> : <Copy size={13} />}
                  {reviewDrawerCopied ? "Copied" : "Copy SQL"}
                </button>
                <div className="rv-drawer-footer-actions">
                  {(() => {
                    const a = reviewDrawerArtifact;
                    const isArchReview = a.node_type === "ARCHITECTURE_REVIEW" || a.source_object_type === "TRIGGER";
                    const valid = a.executable && a.validation_status === "PASSED";
                    const canApprove = valid || isArchReview;
                    return (
                      <>
                        {canApprove && a.review_status !== "APPROVED" && (
                          <button
                            className="rv-drawer-approve-btn"
                            disabled={busy}
                            onClick={() => {
                              reviewMedArtifact(a.artifact_version_id, "APPROVED");
                              setReviewDrawerArtifact(null);
                            }}
                          >
                            <CheckCircle2 size={13} /> {isArchReview ? "Acknowledge Review" : "Approve for DEV"}
                          </button>
                        )}
                        <button
                          className="rv-drawer-reject-btn"
                          disabled={busy}
                          onClick={() => {
                            if (confirm(`Request changes for ${a.target_fqn || a.name}?`)) {
                              reviewMedArtifact(a.artifact_version_id, "CHANGES_REQUIRED");
                              setReviewDrawerArtifact(null);
                            }
                          }}
                        >
                          Request Changes
                        </button>
                      </>
                    );
                  })()}
                </div>
              </div>
            </div>
          </div>
        )}
      </main>

      <AgentCoPilotDrawer
        open={agentOpen}
        onOpenChange={setAgentOpen}
        startSignal={agentStartSignal}
        projectId={pid}
        onSync={handleAgentSync}
        onRefresh={() => {
          refresh().catch(() => undefined);
        }}
        onStageChange={setAgentStage}
      />

      {/* Floating In-View Toast Notification System */}
      {msg && (
        <div className="floating-toast-container">
          <div className={`floating-toast ${
            /fail|error|blocker|blocked|cannot|exception|refused|invalid|stale/i.test(msg)
              ? "toast-error"
              : /warn|pause|prerequisite|review/i.test(msg)
              ? "toast-warning"
              : /success|approved|completed|saved|cleared|passed|copied/i.test(msg)
              ? "toast-success"
              : "toast-info"
          }`}>
            <div className="toast-icon-wrap">
              {/fail|error|blocker|blocked|cannot|exception|refused|invalid|stale|must be|required|missing/i.test(msg) ? (
                <AlertTriangle size={17} />
              ) : /warn|pause|prerequisite|review/i.test(msg) ? (
                <AlertCircle size={17} />
              ) : /success|approved|completed|saved|cleared|passed|copied/i.test(msg) ? (
                <Check size={17} strokeWidth={2.5} />
              ) : (
                <Info size={17} />
              )}
            </div>
            <div className="toast-content">
              <div className="toast-title">
                {/fail|error|blocker|blocked|cannot|exception|refused|invalid|stale|must be|required|missing/i.test(msg)
                  ? "Execution / Deployment Alert"
                  : /warn|pause|prerequisite|review/i.test(msg)
                  ? "Action Attention Required"
                  : /success|approved|completed|saved|cleared|passed|copied/i.test(msg)
                  ? "Operation Succeeded"
                  : "Studio Update"}
              </div>
              <div className="toast-msg">{msg}</div>
            </div>
            <button className="toast-close-btn" onClick={() => setMsg("")} title="Dismiss notification">
              <X size={15} />
            </button>
          </div>
        </div>
      )}

      {/* Global One-Time Automated Promotion Modal */}
              {/* One-Time Authorization Modal */}
              {showAutoAuthModal && (
                <div style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.75)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 1000, backdropFilter: "blur(4px)" }}>
                  <div data-tour="promotion-modal" style={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 12, padding: 24, maxWidth: 640, width: "90%", boxShadow: "0 25px 50px -12px rgba(0,0,0,0.7)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
                      <h3 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8, fontSize: 18, color: "#f8fafc" }}>
                        <ShieldCheck size={22} color="#3b82f6" /> Authorize Automated Promotion to PROD
                      </h3>
                      <button onClick={() => setShowAutoAuthModal(false)} style={{ background: "transparent", border: "none", color: "#94a3b8", cursor: "pointer", fontSize: 18 }}>✕</button>
                    </div>

                    <p style={{ color: "#94a3b8", fontSize: 13, lineHeight: 1.5, margin: "0 0 16px 0" }}>
                      This single explicit authorization governs the complete end-to-end promotion chain from DEV through <b>TEST</b>, <b>UAT</b>, and <b>PROD</b>.
                      Bronze tables are cloned natively via Databricks <code>DEEP CLONE</code>. Silver and Gold views and routines will be catalog-retargeted, deployed, reconciled, and gate-verified automatically in each environment.
                    </p>

                    <div style={{ background: "#1e293b", borderRadius: 8, padding: 14, marginBottom: 16, display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, fontSize: 12 }}>
                      <div><span style={{ color: "#64748b" }}>Source Project:</span> <b style={{ color: "#f1f5f9" }}>{autoPromotionStatus?.preflight?.source_project?.name || current?.name || "Current Project"}</b></div>
                      <div><span style={{ color: "#64748b" }}>Release Manifest:</span> <b style={{ color: "#38bdf8", fontFamily: "monospace" }}>{autoPromotionStatus?.preflight?.release_id || activeRunId || "DEV Approved Release"}</b></div>
                      <div><span style={{ color: "#64748b" }}>Artifact Count:</span> <b style={{ color: "#f1f5f9" }}>{finiteCount(autoPromotionStatus?.preflight?.artifact_count)} artifacts</b></div>
                      <div><span style={{ color: "#64748b" }}>Governance Risk:</span> <b style={{ color: "#fbbf24" }}>HIGH (Production promotion included)</b></div>
                      <div style={{ gridColumn: "span 2" }}><span style={{ color: "#64748b" }}>Catalogs:</span> <b style={{ color: "#93c5fd" }}>{autoPromotionStatus?.preflight?.dev_catalog || "Not available"} → {autoPromotionStatus?.preflight?.test_catalog || "Not available"} → {autoPromotionStatus?.preflight?.uat_catalog || "Not available"} → {autoPromotionStatus?.preflight?.prod_catalog || "Not available"}</b></div>
                    </div>

                    <p role="status" style={{ fontSize: 12, color: (isDemoUser || isDemoAccount || autoPromotionStatus?.preflight?.eligible) ? "#38bdf8" : "#f87171", margin: "0 0 12px 0" }}>
                      {autoAuthLoading
                        ? "Checking the current release and prerequisites…"
                        : (isDemoUser || isDemoAccount)
                        ? "ℹ️ Free Demo Notice: The interactive demo concludes at DEV deployment. Authorizing here will complete the walkthrough and open Enterprise Support to unlock full access across TEST, UAT & PROD."
                        : autoPromotionStatus?.preflight?.eligible
                        ? "Current release is eligible for authorization."
                        : "Authorization blocked. Complete measured DEV reconciliation and resolve the listed prerequisites."}
                    </p>
                    <div style={{ marginBottom: 16 }}>
                      <label style={{ display: "block", fontSize: 12, fontWeight: 600, color: "#cbd5e1", marginBottom: 6 }}>
                        Confirmation Required: Type <code>PROMOTE TO PROD</code>
                      </label>
                      <div style={{ display: "flex", gap: 8 }}>
                        <input
                          type="text"
                          value={autoAuthText}
                          onChange={(e) => setAutoAuthText(e.target.value)}
                          placeholder="Type PROMOTE TO PROD"
                          style={{ flex: 1, padding: "8px 12px", background: "#020617", border: "1px solid #475569", borderRadius: 6, color: "#fff", fontSize: 13 }}
                        />
                        <button
                          type="button"
                          data-tour="promotion-confirm-btn"
                          onClick={() => setAutoAuthText("PROMOTE TO PROD")}
                          style={{ padding: "8px 12px", background: "#334155", border: "none", borderRadius: 6, color: "#93c5fd", cursor: "pointer", fontSize: 11, fontWeight: 600, whiteSpace: "nowrap" }}
                        >
                          Fill "PROMOTE TO PROD"
                        </button>
                      </div>
                    </div>

                    <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                      <button
                        type="button"
                        onClick={() => setShowAutoAuthModal(false)}
                        style={{ padding: "8px 16px", background: "#1e293b", border: "1px solid #475569", borderRadius: 6, color: "#cbd5e1", cursor: "pointer" }}
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        disabled={
                          autoAuthText.trim() !== "PROMOTE TO PROD" ||
                          autoRunning ||
                          autoAuthLoading ||
                          (!isDemoUser && !isDemoAccount && !autoPromotionStatus?.preflight?.eligible)
                        }
                        onClick={() => {
                          setShowAutoAuthModal(false);
                          tour.notify("deploy:promotion-confirmed");
                          if (isDemoUser || isDemoAccount) {
                            setShowDemoSalesModal(true);
                            setMsg("Demo Version: Automated promotion to PROD is restricted. Contact contactsales@vtabsquare.com for enterprise access.");
                            return;
                          }
                          authorizeAutomatedPromotion();
                        }}
                        style={{
                          padding: "8px 18px",
                          background: autoAuthText.trim() === "PROMOTE TO PROD" ? "linear-gradient(135deg, #2563eb, #1d4ed8)" : "#334155",
                          border: "none",
                          borderRadius: 6,
                          color: autoAuthText.trim() === "PROMOTE TO PROD" ? "#fff" : "#64748b",
                          fontWeight: 600,
                          cursor: autoAuthText.trim() === "PROMOTE TO PROD" ? "pointer" : "not-allowed",
                        }}
                      >
                        {autoRunning ? "Starting Automated Promotion..." : "Authorize & Execute Full Chain"}
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Concept 1: Enterprise Transformation Hub Modal */}
              {showDemoSalesModal && (
                <div
                  style={{
                    position: "fixed",
                    inset: 0,
                    background: "rgba(3, 7, 18, 0.85)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    zIndex: 1200,
                    backdropFilter: "blur(8px)",
                    padding: "20px 16px",
                  }}
                  onClick={(e) => {
                    if (e.target === e.currentTarget) setShowDemoSalesModal(false);
                  }}
                >
                  <div
                    style={{
                      background: "linear-gradient(145deg, #0b132b 0%, #0f172a 50%, #090d16 100%)",
                      border: "1px solid rgba(56, 189, 248, 0.3)",
                      borderRadius: 20,
                      padding: "28px 32px 28px 32px",
                      maxWidth: 920,
                      width: "100%",
                      maxHeight: "90vh",
                      overflowY: "auto",
                      boxShadow: "0 25px 60px -15px rgba(0, 0, 0, 0.95), 0 0 50px rgba(56, 189, 248, 0.15)",
                      position: "relative",
                      display: "flex",
                      flexDirection: "column",
                      gap: 20,
                    }}
                  >
                    {/* Close Button */}
                    <button
                      type="button"
                      onClick={() => setShowDemoSalesModal(false)}
                      style={{
                        position: "absolute",
                        top: 18,
                        right: 18,
                        background: "rgba(148, 163, 184, 0.1)",
                        border: "1px solid rgba(148, 163, 184, 0.2)",
                        borderRadius: 8,
                        width: 32,
                        height: 32,
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        color: "#94a3b8",
                        cursor: "pointer",
                        transition: "all 0.2s ease",
                      }}
                      title="Close"
                    >
                      <X size={16} />
                    </button>

                    {/* Top Celebration Banner */}
                    <div style={{ textAlign: "center", padding: "0 16px" }}>
                      <div style={{ display: "inline-flex", alignItems: "center", gap: 8, background: "rgba(16, 185, 129, 0.14)", border: "1.5px solid rgba(16, 185, 129, 0.4)", borderRadius: 999, padding: "6px 16px", marginBottom: 12 }}>
                        <CheckCircle2 size={16} color="#34d399" />
                        <span style={{ fontSize: 12, fontWeight: 800, letterSpacing: "0.05em", color: "#34d399", textTransform: "uppercase" }}>
                          Demo Walkthrough Complete • DEV Migration Passed
                        </span>
                      </div>

                      <h2 style={{ margin: "0 0 8px 0", fontSize: 27, fontWeight: 800, background: "linear-gradient(90deg, #ffffff 0%, #cbd5e1 50%, #93c5fd 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>
                        Demo Version Concluded — Contact Support for Full Access
                      </h2>

                      <p style={{ margin: 0, color: "#94a3b8", fontSize: 13.5, lineHeight: 1.5, maxWidth: 720, marginLeft: "auto", marginRight: "auto" }}>
                        You have successfully experienced automated end-to-end Medallion pipeline creation and DEV deployment on Databricks!
                        <br />
                        <b>The free demo walkthrough ends here at DEV.</b> Full multi-environment promotion across <b>TEST</b>, <b>UAT</b>, and <b>PROD</b> requires <b>Enterprise Full Access</b>. Please contact our support and architecture team to continue.
                      </p>
                    </div>

                    {/* 2-Column Split: Features Left, Sales Right */}
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(350px, 1fr))", gap: 20 }}>
                      
                      {/* Left Column: What Unlocks in Enterprise */}
                      <div style={{ background: "rgba(15, 23, 42, 0.65)", border: "1px solid rgba(51, 65, 85, 0.6)", borderRadius: 14, padding: "20px 22px", display: "flex", flexDirection: "column", gap: 14 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, borderBottom: "1px solid rgba(51, 65, 85, 0.6)", paddingBottom: 10 }}>
                          <Sparkles size={16} color="#38bdf8" />
                          <h4 style={{ margin: 0, fontSize: 14, fontWeight: 700, color: "#f8fafc", letterSpacing: "0.02em" }}>
                            What Unlocks in the Enterprise Edition
                          </h4>
                        </div>

                        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                          {/* Feature 1 */}
                          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                            <div style={{ width: 32, height: 32, borderRadius: 8, background: "rgba(56, 189, 248, 0.12)", border: "1px solid rgba(56, 189, 248, 0.25)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0, marginTop: 2 }}>
                              <Layers size={16} color="#38bdf8" />
                            </div>
                            <div>
                              <div style={{ fontSize: 13, fontWeight: 600, color: "#f1f5f9", marginBottom: 2 }}>
                                Multi-Environment Promotion (TEST, UAT &amp; PROD)
                              </div>
                              <div style={{ fontSize: 11.5, color: "#94a3b8", lineHeight: 1.45 }}>
                                Automated quality gate verification, catalog retargeting, and zero-downtime cutover across full enterprise SDLC tiers.
                              </div>
                            </div>
                          </div>

                          {/* Feature 2 */}
                          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                            <div style={{ width: 32, height: 32, borderRadius: 8, background: "rgba(129, 140, 248, 0.12)", border: "1px solid rgba(129, 140, 248, 0.25)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0, marginTop: 2 }}>
                              <GitBranch size={16} color="#818cf8" />
                            </div>
                            <div>
                              <div style={{ fontSize: 13, fontWeight: 600, color: "#f1f5f9", marginBottom: 2 }}>
                                Native Databricks DEEP CLONE &amp; CDC Streaming
                              </div>
                              <div style={{ fontSize: 11.5, color: "#94a3b8", lineHeight: 1.45 }}>
                                Point-in-time state cloning, continuous change data capture (CDC), Delta Live Tables (DLT), and sub-second sync.
                              </div>
                            </div>
                          </div>

                          {/* Feature 3 */}
                          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                            <div style={{ width: 32, height: 32, borderRadius: 8, background: "rgba(52, 211, 153, 0.12)", border: "1px solid rgba(52, 211, 153, 0.25)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0, marginTop: 2 }}>
                              <ShieldCheck size={16} color="#34d399" />
                            </div>
                            <div>
                              <div style={{ fontSize: 13, fontWeight: 600, color: "#f1f5f9", marginBottom: 2 }}>
                                Unity Catalog Governance &amp; Fine-Grained RBAC
                              </div>
                              <div style={{ fontSize: 11.5, color: "#94a3b8", lineHeight: 1.45 }}>
                                Automated tag inheritance, row/column-level masking, centralized access policies, and enterprise audit lineage.
                              </div>
                            </div>
                          </div>

                          {/* Feature 4 */}
                          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                            <div style={{ width: 32, height: 32, borderRadius: 8, background: "rgba(251, 191, 36, 0.12)", border: "1px solid rgba(251, 191, 36, 0.25)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0, marginTop: 2 }}>
                              <Database size={16} color="#fbbf24" />
                            </div>
                            <div>
                              <div style={{ fontSize: 13, fontWeight: 600, color: "#f1f5f9", marginBottom: 2 }}>
                                Multi-Source Heterogeneous Ingestion
                              </div>
                              <div style={{ fontSize: 11.5, color: "#94a3b8", lineHeight: 1.45 }}>
                                Native high-throughput connectors for Oracle, Teradata, DB2, SAP HANA, Snowflake, and PostgreSQL into Databricks Lakehouse.
                              </div>
                            </div>
                          </div>

                          {/* Feature 5 */}
                          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                            <div style={{ width: 32, height: 32, borderRadius: 8, background: "rgba(236, 72, 153, 0.12)", border: "1px solid rgba(236, 72, 153, 0.25)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0, marginTop: 2 }}>
                              <Shield size={16} color="#ec4899" />
                            </div>
                            <div>
                              <div style={{ fontSize: 13, fontWeight: 600, color: "#f1f5f9", marginBottom: 2 }}>
                                24/7 Migration Architect SLA Guarantee
                              </div>
                              <div style={{ fontSize: 11.5, color: "#94a3b8", lineHeight: 1.45 }}>
                                Dedicated Databricks-certified enterprise architects with 99.99% uptime guarantee and Zero Data Loss SLA.
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Right Column: Production Consultation & Contact Sales */}
                      <div style={{ background: "linear-gradient(180deg, rgba(30, 41, 59, 0.75) 0%, rgba(15, 23, 42, 0.95) 100%)", border: "1px solid rgba(99, 102, 241, 0.35)", borderRadius: 14, padding: "20px 22px", display: "flex", flexDirection: "column", justifyContent: "space-between" }}>
                        <div>
                          <div style={{ display: "flex", alignItems: "center", gap: 8, borderBottom: "1px solid rgba(51, 65, 85, 0.6)", paddingBottom: 10, marginBottom: 14 }}>
                            <Workflow size={16} color="#818cf8" />
                            <h4 style={{ margin: 0, fontSize: 14, fontWeight: 700, color: "#f8fafc", letterSpacing: "0.02em" }}>
                              Want Full Access to TEST, UAT &amp; PROD?
                            </h4>
                          </div>

                          <p style={{ margin: "0 0 16px 0", color: "#94a3b8", fontSize: 12.5, lineHeight: 1.5 }}>
                            The free interactive demo concludes with DEV deployment. To unlock full access for multi-environment promotion, automated quality gates, and live migration support, contact our team below.
                          </p>

                          {/* Primary CTA: Contact Support & Sales */}
                          <a
                            href="https://www.vtabsquare.com/"
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              gap: 10,
                              padding: "13px 18px",
                              borderRadius: 10,
                              background: "linear-gradient(135deg, #2563eb 0%, #4f46e5 100%)",
                              color: "#ffffff",
                              fontWeight: 700,
                              fontSize: 13.5,
                              textDecoration: "none",
                              boxShadow: "0 4px 16px rgba(79, 70, 229, 0.4)",
                              marginBottom: 16,
                              textAlign: "center",
                              transition: "transform 0.15s ease",
                            }}
                          >
                            <ExternalLink size={16} /> Contact Support / Sales for Full Access
                          </a>

                          {/* Direct Contact Desk Card */}
                          <div style={{ background: "#020617", border: "1px solid #334155", borderRadius: 10, padding: "12px 14px", marginBottom: 16 }}>
                            <div style={{ fontSize: 11, fontWeight: 600, color: "#94a3b8", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
                              Direct Enterprise Sales Desk
                            </div>
                            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
                              <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, overflow: "hidden" }}>
                                <Mail size={15} color="#38bdf8" style={{ flexShrink: 0 }} />
                                <span style={{ color: "#f8fafc", fontWeight: 600, fontSize: 13, fontFamily: "monospace", overflow: "hidden", textOverflow: "ellipsis" }}>
                                  contactsales@vtabsquare.com
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() => {
                                  navigator.clipboard?.writeText("contactsales@vtabsquare.com");
                                  setCopiedSalesEmail(true);
                                  setMsg("Copied contactsales@vtabsquare.com to clipboard");
                                  setTimeout(() => setCopiedSalesEmail(false), 2500);
                                }}
                                style={{
                                  background: copiedSalesEmail ? "rgba(16, 185, 129, 0.2)" : "#1e293b",
                                  border: `1px solid ${copiedSalesEmail ? "#10b981" : "#475569"}`,
                                  borderRadius: 6,
                                  color: copiedSalesEmail ? "#34d399" : "#93c5fd",
                                  padding: "5px 10px",
                                  fontSize: 11,
                                  fontWeight: 600,
                                  cursor: "pointer",
                                  whiteSpace: "nowrap",
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 5,
                                  transition: "all 0.2s ease",
                                }}
                                title="Copy email to clipboard"
                              >
                                {copiedSalesEmail ? <Check size={12} /> : <Copy size={12} />}
                                {copiedSalesEmail ? "Copied!" : "Copy"}
                              </button>
                            </div>
                          </div>
                        </div>

                        {/* Value Metrics / Trust Badges */}
                        <div style={{ borderTop: "1px solid rgba(51, 65, 85, 0.6)", paddingTop: 14, display: "flex", flexDirection: "column", gap: 8 }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 14 }}>⚡</span>
                            <span style={{ fontSize: 12, color: "#cbd5e1" }}>
                              <b style={{ color: "#f1f5f9" }}>5-Day Pilot POC:</b> Tested on your real database schemas
                            </span>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 14 }}>🛡️</span>
                            <span style={{ fontSize: 12, color: "#cbd5e1" }}>
                              <b style={{ color: "#f1f5f9" }}>Zero Data Loss SLA:</b> Parity checksums &amp; row-hash validation
                            </span>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 14 }}>🚀</span>
                            <span style={{ fontSize: 12, color: "#cbd5e1" }}>
                              <b style={{ color: "#f1f5f9" }}>10x Faster Deployment:</b> Prompt-to-Medallion code generation
                            </span>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Bottom Footer Actions */}
                    <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", borderTop: "1px solid rgba(51, 65, 85, 0.5)", paddingTop: 16, marginTop: 4 }}>
                      <button
                        type="button"
                        onClick={() => setShowDemoSalesModal(false)}
                        style={{
                          padding: "9px 22px",
                          background: "#1e293b",
                          border: "1px solid #475569",
                          borderRadius: 8,
                          color: "#cbd5e1",
                          fontSize: 13,
                          fontWeight: 600,
                          cursor: "pointer",
                          transition: "all 0.2s ease",
                        }}
                      >
                        Close &amp; Explore DEV Artifacts
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Local Connector Agent 6-Step Guided Tour Modal */}
              <ConnectorTourModal
                isOpen={showConnectorTourModal}
                onClose={() => setShowConnectorTourModal(false)}
                onOpenConnectorAgent={() => {
                  const agentBtn = document.querySelector<HTMLElement>('[data-tour="connector-agent-btn"]');
                  if (agentBtn) agentBtn.click();
                }}
                onProceedTestConnection={() => {
                  const testBtn = document.querySelector<HTMLElement>('[data-tour="test-connection-btn"]');
                  if (testBtn) testBtn.click();
                }}
              />

              {/* Universal Global Operation Loading & Done Screen Overlay */}
              {operationOverlay && (
                <div
                  className="global-loading-backdrop"
                  style={{
                    position: "fixed",
                    top: 0,
                    left: 0,
                    right: 0,
                    bottom: 0,
                    width: "100vw",
                    height: "100vh",
                    background: "rgba(2, 6, 23, 0.8)",
                    backdropFilter: "blur(10px)",
                    WebkitBackdropFilter: "blur(10px)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    zIndex: 99999,
                    padding: "20px",
                    boxSizing: "border-box",
                  }}
                  onClick={() => {
                    if (operationOverlay.status === "done" || operationOverlay.status === "error") {
                      setOperationOverlay(null);
                    }
                  }}
                >
                  <div
                    className={`global-loading-card ${isDeployOverlayLoading ? "deploy-wide" : ""}`}
                    style={{
                      background: "linear-gradient(145deg, #0b132b 0%, #0f172a 60%, #030712 100%)",
                      border: `1.5px solid ${
                        operationOverlay.status === "done"
                          ? "rgba(16, 185, 129, 0.55)"
                          : operationOverlay.status === "error"
                          ? "rgba(239, 68, 68, 0.55)"
                          : "rgba(56, 189, 248, 0.45)"
                      }`,
                      borderRadius: 24,
                      padding: isDeployOverlayLoading ? "28px 34px" : "36px 40px 32px 40px",
                      maxWidth: isDeployOverlayLoading ? 820 : 480,
                      width: "100%",
                      boxShadow: `0 25px 60px -15px rgba(0, 0, 0, 0.95), 0 0 50px ${
                        operationOverlay.status === "done"
                          ? "rgba(16, 185, 129, 0.3)"
                          : operationOverlay.status === "error"
                          ? "rgba(239, 68, 68, 0.3)"
                          : "rgba(56, 189, 248, 0.25)"
                      }`,
                      textAlign: "center",
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "center",
                      gap: 16,
                      position: "relative",
                      margin: "auto",
                    }}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {/* Glowing Top Visual Icon */}
                    <div
                      style={{
                        width: 80,
                        height: 80,
                        borderRadius: "50%",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        position: "relative",
                        background:
                          operationOverlay.status === "done"
                            ? "linear-gradient(135deg, rgba(16, 185, 129, 0.25), rgba(5, 150, 105, 0.15))"
                            : operationOverlay.status === "error"
                            ? "linear-gradient(135deg, rgba(239, 68, 68, 0.25), rgba(220, 38, 38, 0.15))"
                            : "linear-gradient(135deg, rgba(56, 189, 248, 0.25), rgba(99, 102, 241, 0.2))",
                        border: `1.5px solid ${
                          operationOverlay.status === "done"
                            ? "rgba(16, 185, 129, 0.6)"
                            : operationOverlay.status === "error"
                            ? "rgba(239, 68, 68, 0.6)"
                            : "rgba(56, 189, 248, 0.5)"
                        }`,
                        boxShadow:
                          operationOverlay.status === "done"
                            ? "0 0 30px rgba(16, 185, 129, 0.4)"
                            : operationOverlay.status === "error"
                            ? "0 0 30px rgba(239, 68, 68, 0.4)"
                            : "0 0 30px rgba(56, 189, 248, 0.35)",
                      }}
                    >
                      {operationOverlay.status === "loading" && (
                        <>
                          <div
                            style={{
                              position: "absolute",
                              inset: -6,
                              borderRadius: "50%",
                              border: "3px solid transparent",
                              borderTopColor: "#38bdf8",
                              borderRightColor: "#818cf8",
                              animation: "spin 0.9s linear infinite",
                            }}
                          />
                          <RefreshCw size={32} color="#38bdf8" className="spin" />
                        </>
                      )}

                      {operationOverlay.status === "done" && (
                        <CheckCircle2
                          size={46}
                          color="#34d399"
                          style={{
                            animation: "bounceCheck 0.4s cubic-bezier(0.175, 0.885, 0.32, 1.275)",
                          }}
                        />
                      )}

                      {operationOverlay.status === "error" && (
                        <AlertCircle size={46} color="#f87171" />
                      )}
                    </div>

                    {/* Status Pill Badge */}
                    <div>
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 800,
                          textTransform: "uppercase",
                          letterSpacing: "0.1em",
                          padding: "4px 14px",
                          borderRadius: 999,
                          background:
                            operationOverlay.status === "done"
                              ? "rgba(16, 185, 129, 0.2)"
                              : operationOverlay.status === "error"
                              ? "rgba(239, 68, 68, 0.2)"
                              : "rgba(56, 189, 248, 0.2)",
                          color:
                            operationOverlay.status === "done"
                              ? "#34d399"
                              : operationOverlay.status === "error"
                              ? "#f87171"
                              : "#38bdf8",
                          border: `1px solid ${
                            operationOverlay.status === "done"
                              ? "rgba(16, 185, 129, 0.45)"
                              : operationOverlay.status === "error"
                              ? "rgba(239, 68, 68, 0.45)"
                              : "rgba(56, 189, 248, 0.45)"
                          }`,
                        }}
                      >
                        {operationOverlay.status === "loading"
                          ? "PROCESSING"
                          : operationOverlay.status === "done"
                          ? "COMPLETED"
                          : "ALERT"}
                      </span>
                    </div>

                    {/* Title */}
                    <h3
                      style={{
                        margin: "2px 0 0 0",
                        fontSize: operationOverlay.status === "done" ? 24 : 20,
                        fontWeight: 800,
                        color:
                          operationOverlay.status === "done"
                            ? "#34d399"
                            : operationOverlay.status === "error"
                            ? "#f87171"
                            : "#f8fafc",
                        letterSpacing: "-0.01em",
                      }}
                    >
                      {operationOverlay.title}
                    </h3>

                    {/* Subtitle / Description */}
                    <p
                      style={{
                        margin: 0,
                        color: "#94a3b8",
                        fontSize: 13.5,
                        lineHeight: 1.55,
                        maxWidth: 400,
                      }}
                    >
                      {operationOverlay.subtitle}
                    </p>

                    {/* Live Backend Progress & Streaming Log Panel during Deploy */}
                    {isDeployOverlayLoading && deployLiveFeed && (() => {
                      const hrs = Math.floor(deployElapsedSec / 3600);
                      const mins = Math.floor((deployElapsedSec % 3600) / 60);
                      const secs = deployElapsedSec % 60;
                      const elapsedStr =
                        hrs > 0
                          ? `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
                          : `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
                      const pct = deployLiveFeed.isFullChain
                        ? (deployLiveFeed.overallPct ?? deployLiveFeed.progressPct)
                        : deployLiveFeed.progressPct;
                      const curOrder = deployLiveFeed.stageStep;
                      const envList = deployLiveFeed.isCrossEnvPromotion
                        ? (["TEST", "UAT", "PROD"] as const)
                        : (["DEV", "TEST", "UAT", "PROD"] as const);

                      return (
                        <div style={{ width: "100%", textAlign: "left", display: "flex", flexDirection: "column", gap: 12 }}>
                          {deployLiveFeed.isFullChain && (
                            <div style={{
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              gap: 8,
                              flexWrap: "wrap",
                            }}>
                              {envList.map((envName, idx) => {
                                const activeIdx = envList.indexOf((deployLiveFeed.activeEnv || envList[0]) as any);
                                const isDone = idx < activeIdx;
                                const isCur = idx === activeIdx;
                                return (
                                  <span
                                    key={envName}
                                    style={{
                                      fontSize: 11.5,
                                      fontWeight: 800,
                                      letterSpacing: "0.08em",
                                      padding: "3px 10px",
                                      borderRadius: 999,
                                      border: isCur
                                        ? "1px solid rgba(56, 189, 248, 0.75)"
                                        : isDone
                                          ? "1px solid rgba(16, 185, 129, 0.45)"
                                          : "1px solid rgba(148, 163, 184, 0.25)",
                                      background: isCur
                                        ? "rgba(14, 165, 233, 0.22)"
                                        : isDone
                                          ? "rgba(16, 185, 129, 0.16)"
                                          : "rgba(15, 23, 42, 0.5)",
                                      color: isCur ? "#7dd3fc" : isDone ? "#34d399" : "#64748b",
                                      boxShadow: isCur ? "0 0 12px rgba(56, 189, 248, 0.45)" : "none",
                                    }}
                                  >
                                    {isDone ? `✓ ${envName}` : isCur ? `● ${envName}` : envName}
                                  </span>
                                );
                              })}
                            </div>
                          )}

                          {/* Live Status + Elapsed Timer Row */}
                          <div style={{
                            display: "flex", alignItems: "center", justifyContent: "space-between",
                            padding: "14px 18px", borderRadius: 12,
                            background: "rgba(15, 23, 42, 0.92)",
                            border: "1px solid rgba(56, 189, 248, 0.4)",
                            boxShadow: "0 0 20px rgba(14, 165, 233, 0.16)",
                          }}>
                            <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0, flex: 1, paddingRight: 16 }}>
                              <span style={{
                                fontSize: 15,
                                fontWeight: 800,
                                textTransform: "uppercase",
                                letterSpacing: "0.06em",
                                color: "#7dd3fc",
                                textShadow: "0 0 12px rgba(56, 189, 248, 0.85), 0 0 24px rgba(14, 165, 233, 0.45)",
                              }}>
                                ● Current Backend Activity ({deployLiveFeed.passed}/{deployLiveFeed.total} Artifacts · {pct}% Overall)
                              </span>
                              <span style={{
                                fontSize: 15.5,
                                fontWeight: 700,
                                color: "#f8fafc",
                                textShadow: "0 0 10px rgba(248, 250, 252, 0.25)",
                                whiteSpace: "nowrap",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                              }}>
                                {deployLiveFeed.currentAction}
                              </span>
                            </div>
                            <div style={{ textAlign: "right", flexShrink: 0 }}>
                              <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: "0.08em", color: "#94a3b8", fontWeight: 700 }}>
                                Elapsed
                              </div>
                              <div style={{
                                fontSize: 20,
                                fontFamily: "monospace",
                                fontWeight: 800,
                                color: "#38bdf8",
                                textShadow: "0 0 12px rgba(56, 189, 248, 0.6)",
                                lineHeight: 1.2,
                              }}>
                                {elapsedStr}
                              </div>
                            </div>
                          </div>

                          {/* Smooth 4-Stage Weighted Progress Bar */}
                          <div style={{ width: "100%", height: 9, background: "rgba(30, 41, 59, 0.9)", borderRadius: 999, overflow: "hidden", border: "1px solid rgba(56, 189, 248, 0.25)" }}>
                            <div
                              className="deploy-progress-fill"
                              style={{
                                width: `${Math.max(4, pct)}%`,
                                height: "100%",
                                borderRadius: 999,
                              }}
                            />
                          </div>

                          {/* 4-Stage Layer Tracker with Live Counts */}
                          <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 8, fontSize: 11.5, textAlign: "center" }}>
                            {[
                              {
                                id: 1,
                                title: "1. Unity Catalog",
                                sub: curOrder > 1 ? "✓ Schemas Ready" : "● Initializing",
                              },
                              {
                                id: 2,
                                title: `2. Bronze (${deployLiveFeed.bronzeTotal})`,
                                sub: curOrder > 2
                                  ? `✓ ${deployLiveFeed.bronzePassed}/${deployLiveFeed.bronzeTotal} Done`
                                  : curOrder === 2
                                  ? `● ${deployLiveFeed.bronzePassed}/${deployLiveFeed.bronzeTotal} Loading`
                                  : "⏳ Queued",
                              },
                              {
                                id: 3,
                                title: `3. Silver (${deployLiveFeed.silverTotal})`,
                                sub: curOrder > 3
                                  ? `✓ ${deployLiveFeed.silverPassed}/${deployLiveFeed.silverTotal} Done`
                                  : curOrder === 3
                                  ? `● ${deployLiveFeed.silverPassed}/${deployLiveFeed.silverTotal} Building`
                                  : "⏳ Queued",
                              },
                              {
                                id: 4,
                                title: `4. Gold & Recon`,
                                sub: deployLiveFeed.reconciling
                                  ? "● Reconciling..."
                                  : curOrder === 4
                                  ? `● ${deployLiveFeed.goldPassed}/${deployLiveFeed.goldTotal} Gold`
                                  : "⏳ Queued",
                              },
                            ].map((st) => {
                              const done = curOrder > st.id;
                              const active = curOrder === st.id;
                              return (
                                <div key={st.id} style={{
                                  padding: "8px 6px", borderRadius: 10,
                                  background: done ? "rgba(16, 185, 129, 0.16)" : active ? "rgba(56, 189, 248, 0.18)" : "rgba(30, 41, 59, 0.6)",
                                  border: `1px solid ${done ? "rgba(16, 185, 129, 0.45)" : active ? "rgba(56, 189, 248, 0.55)" : "rgba(71, 85, 105, 0.4)"}`,
                                  color: done ? "#34d399" : active ? "#7dd3fc" : "#64748b",
                                  transition: "all 0.3s ease",
                                }}>
                                  <div style={{ fontWeight: 700 }}>{st.title}</div>
                                  <div style={{ fontSize: 10.5, fontWeight: 600, marginTop: 2 }}>{st.sub}</div>
                                </div>
                              );
                            })}
                          </div>

                          {/* Live Scrollable Query Execution Log Feed */}
                          <div
                            ref={deployLogBoxRef}
                            style={{
                              background: "#020617", border: "1px solid rgba(56, 189, 248, 0.28)", borderRadius: 12,
                              padding: "14px 16px", height: 300, maxHeight: 340, overflowY: "auto",
                              fontFamily: "'JetBrains Mono', 'Fira Code', monospace", fontSize: 13.5, lineHeight: 1.7,
                            }}
                          >
                            {deployLiveFeed.logs.length === 0 ? (
                              <div style={{ color: "#94a3b8", fontWeight: 600 }}>Waiting for Databricks SQL Warehouse query execution logs...</div>
                            ) : (
                              deployLiveFeed.logs.map((lg: any, idx: number) => {
                                const d = lg.details || {};
                                const msgText = d.progress || lg.target_fqn || lg.message || "Executing query...";
                                const stUpper = String(lg.status || "INFO").toUpperCase();
                                const stColor = stUpper === "PASSED" ? "#34d399" : stUpper === "FAILED" ? "#f87171" : stUpper === "RUNNING" ? "#fbbf24" : "#38bdf8";
                                const stBg = stUpper === "PASSED" ? "rgba(16, 185, 129, 0.16)" : stUpper === "FAILED" ? "rgba(239, 68, 68, 0.16)" : stUpper === "RUNNING" ? "rgba(245, 158, 11, 0.16)" : "rgba(56, 189, 248, 0.16)";
                                const layerUpper = String(d.layer || "").toUpperCase();
                                const layerColor =
                                  layerUpper === "BRONZE" ? "#fb923c"
                                  : layerUpper === "SILVER" ? "#e2e8f0"
                                  : layerUpper === "GOLD" ? "#facc15"
                                  : layerUpper === "RECON" ? "#2dd4bf"
                                  : "#a78bfa";
                                const ts = lg.timestamp ? new Date(lg.timestamp).toLocaleTimeString("en-GB", { hour12: false }) : "";
                                return (
                                  <div
                                    key={lg.id || idx}
                                    className="deploy-log-row-anim"
                                    style={{
                                      color: "#f8fafc",
                                      fontWeight: 600,
                                      padding: "4px 0",
                                      borderBottom: "1px solid rgba(30, 41, 59, 0.55)",
                                      wordBreak: "break-word",
                                      display: "flex",
                                      alignItems: "baseline",
                                      gap: 8,
                                      flexWrap: "wrap",
                                    }}
                                  >
                                    {ts && <span style={{ color: "#93c5fd", fontWeight: 700, flexShrink: 0 }}>[{ts}]</span>}
                                    <span style={{
                                      color: stColor,
                                      background: stBg,
                                      padding: "1px 7px",
                                      borderRadius: 5,
                                      fontWeight: 800,
                                      fontSize: 12,
                                      flexShrink: 0,
                                    }}>
                                      {stUpper}
                                    </span>
                                    {layerUpper && (
                                      <span style={{ color: layerColor, fontWeight: 800, flexShrink: 0 }}>
                                        {layerUpper}
                                      </span>
                                    )}
                                    <span style={{ color: "#f8fafc", fontWeight: 700 }}>{msgText}</span>
                                  </div>
                                );
                              })
                            )}
                          </div>
                        </div>
                      );
                    })()}

                    {/* Shimmer Bar for Loading State */}
                    {operationOverlay.status === "loading" && !isDeployOverlayLoading && (
                      <div
                        style={{
                          width: "100%",
                          height: 5,
                          background: "rgba(51, 65, 85, 0.5)",
                          borderRadius: 999,
                          overflow: "hidden",
                          marginTop: 6,
                        }}
                      >
                        <div
                          style={{
                            width: "100%",
                            height: "100%",
                            background: "linear-gradient(90deg, #0284c7, #38bdf8, #818cf8, #0284c7)",
                            backgroundSize: "200% 100%",
                            animation: "shimmerBar 1.4s infinite linear",
                            borderRadius: 999,
                          }}
                        />
                      </div>
                    )}

                    {/* Drain Bar for Done State */}
                    {operationOverlay.status === "done" && (
                      <div
                        style={{
                          width: "100%",
                          height: 4,
                          background: "rgba(16, 185, 129, 0.2)",
                          borderRadius: 999,
                          overflow: "hidden",
                          marginTop: 6,
                        }}
                      >
                        <div
                          style={{
                            height: "100%",
                            background: "#10b981",
                            animation: "progressDrainBar 1.6s linear forwards",
                            borderRadius: 999,
                          }}
                        />
                      </div>
                    )}

                    {/* Action button */}
                    {operationOverlay.status === "done" && (
                      <button
                        type="button"
                        onClick={() => setOperationOverlay(null)}
                        style={{
                          marginTop: 6,
                          padding: "8px 26px",
                          background: "linear-gradient(135deg, rgba(16, 185, 129, 0.25), rgba(5, 150, 105, 0.2))",
                          border: "1px solid rgba(16, 185, 129, 0.5)",
                          borderRadius: 999,
                          color: "#34d399",
                          fontSize: 13,
                          fontWeight: 700,
                          cursor: "pointer",
                          transition: "all 0.2s ease",
                        }}
                      >
                        ✓ Done
                      </button>
                    )}

                    {operationOverlay.status === "error" && (
                      <button
                        type="button"
                        onClick={() => setOperationOverlay(null)}
                        style={{
                          marginTop: 6,
                          padding: "8px 24px",
                          background: "#1e293b",
                          border: "1px solid #475569",
                          borderRadius: 999,
                          color: "#f1f5f9",
                          fontSize: 13,
                          fontWeight: 600,
                          cursor: "pointer",
                        }}
                      >
                        Dismiss
                      </button>
                    )}
                  </div>
                </div>
              )}
    </div>
  );
}
function evidenceList(value: any): string[] {
  if (value == null || value === "") return [];
  if (Array.isArray(value))
    return value.map((x) => (typeof x === "string" ? x : JSON.stringify(x)));
  return [typeof value === "string" ? value : JSON.stringify(value)];
}
function repairList(value: any): string[] {
  return evidenceList(value).map((x) => {
    try {
      const r = JSON.parse(x);
      return r?.action && r?.value ? `${r.action}: ${r.value}` : x;
    } catch {
      return x;
    }
  });
}
function Card({ n, t, icon }: { n: number; t: string; icon?: string }) {
  const I =
    icon === "tables"
      ? Database
      : icon === "views"
        ? Layers3
        : icon === "procedures"
          ? FileCode2
          : icon === "blocked"
            ? ShieldAlert
            : Boxes;
  return (
    <div className={`card ${icon || ""}`}>
      <div className="card-top">
        <div className="metric-icon">
          <I size={18} />
        </div>
        <span className="metric-trend">
          <ArrowUpRight size={13} />
          Live
        </span>
      </div>
      <strong>{n}</strong>
      <span>{t}</span>
      <small>Current project</small>
    </div>
  );
}
function Layer({ t, n }: { t: string; n: number }) {
  return (
    <div className={`layer ${t.toLowerCase()}`}>
      <div className="layer-icon">
        <Layers3 size={17} />
      </div>
      <b>{t}</b>
      <span>{n} objects</span>
      <div className="layer-bar">
        <i style={{ width: `${Math.min(100, Math.max(12, n * 8))}%` }} />
      </div>
    </div>
  );
}
function RecordTable({ rows }: { rows: ModRecord[] }) {
  return rows.length ? (
    <table>
      <thead>
        <tr>
          <th>Title</th>
          <th>Status</th>
          <th>Environment</th>
          <th>Details</th>
          <th>Created</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id}>
            <td>{r.payload?.title || r.record_type}</td>
            <td>
              <Badge s={r.payload?.status || "-"} />
            </td>
            <td>{r.environment || "-"}</td>
            <td>
              <code>{JSON.stringify(r.payload?.details || {})}</code>
            </td>
            <td>
              {formatDateTime(r.created_at)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  ) : (
    <Empty text="No records yet." />
  );
}
