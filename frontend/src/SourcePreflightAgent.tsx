import { useCallback, useEffect, useRef, useState } from "react";
import type { CSSProperties, ReactElement } from "react";
import { api, downloadApi } from "./api";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ClipboardCheck,
  Cloud,
  Copy,
  Database,
  Download,
  Info,
  KeyRound,
  PlugZap,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";

/* ------------------------------------------------------------------------------------------------
 * Automated Prerequisites & Readiness Agent
 *  - Phase A runs automatically when an engine is selected (no credentials needed).
 *  - Phase B ("Run Agent Check" / "Re-Check") verifies network, data, permissions and a dry-run sample.
 *  - Local / private sources on the hosted app are routed to the Universal Local Connector Agent.
 *  - "+ Add Source" unlocks only when every check is PASS for the current (non-stale) field values.
 * ---------------------------------------------------------------------------------------------- */

export type PrereqSpec = {
  summary: string;
  connectionMode: string;
  requiredApps: string[];
  dataRequirements: string[];
  permissions: string[];
  checklist: string[];
  quickTip?: string;
};

export type PreflightGate = {
  allPass: boolean;
  running: boolean;
  stale: boolean;
  draftSourceId: string | null;
};

type CheckStatus = "PASS" | "FAIL" | "PENDING" | "CHECKING" | "NEEDS_RECHECK";
type PreflightCheck = { id: string; phase: string; title: string; status: CheckStatus; detail: string; fix_hint?: string | null };
type Target = { name: string; table_count?: number | null; field?: string; project_id?: string };
type LocalConfig = { engine: string; source_file: string; kind: string; fields: Record<string, any>; credential_available?: boolean; message: string };
type AgentState = { paired: boolean; status: "ONLINE" | "OFFLINE" | "UNPAIRED" | "REVOKED"; last_seen?: string | null };
type PreflightResult = {
  mode?: string;
  phase?: string;
  overall_status?: string;
  executed_by?: string;
  checks: PreflightCheck[];
  detected_defaults?: {
    available_targets?: Target[];
    available_schemas?: Target[];
    available_warehouses?: (Target & { state?: string | null; size?: string | null })[];
    available_prefixes?: Target[];
    target_count?: number;
    auto_filled?: Record<string, any>;
    credential_imported?: boolean;
    discovery_error?: string;
  };
  local_config?: LocalConfig | null;
  agent?: AgentState;
};

const CHECK_ORDER = ["network", "data", "permissions", "sample"] as const;
const CHECK_TITLES: Record<string, string> = {
  network: "Apps & Network Reachability",
  data: "Data & Objects Present",
  permissions: "Auth & Read Permissions",
  sample: "Dry-Run Sample Read",
};
const PHASE_B = new Set(["data", "permissions", "sample"]);
const LOCAL_ENGINES = new Set(["SQLSERVER", "POSTGRESQL", "MYSQL", "ORACLE", "HIVE"]);
/** Editing any of these after a PASS invalidates Phase B (stale-state guard). */
const FINGERPRINT_FIELDS = [
  "engine", "server_name", "port", "database_name", "schema_name", "username", "password", "endpoints",
  "service_name", "sid", "auth_mode", "warehouse", "role", "location", "data_path", "api_key_header",
];
const AGENT_TIMEOUT_HINT = "Local Connector Agent did not respond. Ensure migration-agent is running and click Re-Check.";

export function isHostedDeployment(): boolean {
  return typeof window !== "undefined" && !["localhost", "127.0.0.1"].includes(window.location.hostname);
}

function fingerprint(cfg: Record<string, any>): string {
  return JSON.stringify(FINGERPRINT_FIELDS.map((k) => String(cfg[k] ?? "").trim()));
}

function skeleton(status: CheckStatus, detail: string): PreflightCheck[] {
  return CHECK_ORDER.map((id) => ({ id, phase: id === "network" ? "A" : "B", title: CHECK_TITLES[id], status, detail, fix_hint: null }));
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type Props = {
  projectId: string;
  engine: string;
  engineLabel: string;
  engineColor: string;
  spec: PrereqSpec;
  editingSourceId: string | null;
  form: Record<string, any>;
  buildDraftConfig: () => Record<string, any>;
  expanded: boolean;
  onToggle: () => void;
  onPatch: (patch: Record<string, any>) => void;
  onGateChange: (gate: PreflightGate) => void;
  runSignal: number;
};

export default function SourcePreflightAgent(props: Props) {
  const { projectId, engine, engineLabel, engineColor, spec, editingSourceId, form, expanded, onToggle } = props;
  const latest = useRef(props);
  latest.current = props;

  const [result, setResult] = useState<PreflightResult | null>(null);
  const [running, setRunning] = useState<"env" | "full" | null>(null);
  const [fullFingerprint, setFullFingerprint] = useState<string | null>(null);
  const [draftSourceId, setDraftSourceId] = useState<string | null>(null);
  const [consent, setConsent] = useState<"allow" | "deny" | null>(null);
  const [agentState, setAgentState] = useState<AgentState | null>(null);
  const [pairing, setPairing] = useState<{ token: string } | null>(null);
  const [pairError, setPairError] = useState("");
  const [copied, setCopied] = useState(false);
  const seq = useRef(0);
  const draftRef = useRef<string | null>(null);
  const prevAgentStatus = useRef<string | null>(null);
  const hosted = isHostedDeployment();

  const setDraft = (id: string | null) => {
    draftRef.current = id;
    setDraftSourceId(id);
  };

  const run = useCallback(
    async (
      phase: "env" | "full",
      opts: { checkIds?: string[]; useLocalConfig?: boolean; configPatch?: Record<string, any> } = {},
    ) => {
      const p = latest.current;
      const mySeq = ++seq.current;
      const draftConfig = { ...p.buildDraftConfig(), ...(opts.configPatch || {}) };
      const fp = fingerprint(draftConfig);
      setRunning(phase);
      setResult((prev) => {
        const base = prev?.checks?.length ? prev.checks : skeleton("PENDING", "Waiting to run.");
        return {
          ...(prev || {}),
          checks: base.map((c) => {
            const targeted = phase === "env" ? c.id === "network" : !opts.checkIds || opts.checkIds.includes(c.id) || c.id === "network";
            return targeted ? { ...c, status: "CHECKING" as CheckStatus, detail: "Agent is checking…", fix_hint: null } : c;
          }),
        };
      });
      try {
        let res: any = await api(`/projects/${p.projectId}/sources/preflight`, {
          method: "POST",
          body: JSON.stringify({
            phase,
            check_ids: opts.checkIds,
            source_id: p.editingSourceId || undefined,
            draft_source_id: draftRef.current || undefined,
            draft_config: draftConfig,
            client_hosted: isHostedDeployment(),
            use_local_config: !!opts.useLocalConfig,
            route: LOCAL_ENGINES.has(p.engine) ? "agent" : undefined,
          }),
        });
        if (mySeq !== seq.current) return;
        if (res.draft_source_id) setDraft(res.draft_source_id);
        if (res.agent) setAgentState(res.agent);
        if (res.mode === "AGENT_DISPATCHED") {
          const deadline = Date.now() + ((res.timeout_seconds || 30) + 3) * 1000;
          const dispatched = res;
          let finished: any = null;
          while (Date.now() < deadline) {
            await sleep(1000);
            if (mySeq !== seq.current) return;
            const st: any = await api(`/projects/${p.projectId}/sources/${dispatched.source_id}/preflight/${dispatched.task_id}`);
            if (st.agent) setAgentState(st.agent);
            if (st.status === "COMPLETED" || st.status === "FAILED") {
              finished = st;
              break;
            }
          }
          res = finished || {
            mode: "AGENT_TIMEOUT",
            phase,
            checks: [
              { id: "network", phase: "A", title: CHECK_TITLES.network, status: "FAIL", detail: "No response from the Local Connector Agent within 30s.", fix_hint: AGENT_TIMEOUT_HINT },
              ...CHECK_ORDER.filter((c) => c !== "network").map((id) => ({ id, phase: "B", title: CHECK_TITLES[id], status: "PENDING" as CheckStatus, detail: "Waiting for Apps & Network Reachability to pass.", fix_hint: null })),
            ],
          };
        }
        if (mySeq !== seq.current) return;
        setResult((prev) => {
          const incoming: PreflightCheck[] = res.checks || [];
          let checks = incoming;
          if (opts.checkIds && prev?.checks?.length) {
            const byId = new Map(incoming.map((c) => [c.id, c]));
            checks = prev.checks.map((c) => byId.get(c.id) || c);
          }
          const filled = CHECK_ORDER.map(
            (id) => checks.find((c) => c.id === id) || { id, phase: id === "network" ? "A" : "B", title: CHECK_TITLES[id], status: "PENDING" as CheckStatus, detail: "Not run yet.", fix_hint: null },
          );
          const keepTargets = !res.detected_defaults?.available_targets?.length && prev?.detected_defaults?.available_targets?.length;
          return {
            ...res,
            phase: opts.checkIds && prev?.phase === "full" ? "full" : res.phase || phase,
            checks: filled,
            detected_defaults: {
              ...(res.detected_defaults || {}),
              ...(keepTargets ? { available_targets: prev!.detected_defaults!.available_targets, target_count: prev!.detected_defaults!.target_count } : {}),
              ...(!res.detected_defaults?.available_warehouses?.length && prev?.detected_defaults?.available_warehouses?.length
                ? { available_warehouses: prev.detected_defaults.available_warehouses }
                : {}),
            },
            local_config: res.local_config === undefined ? prev?.local_config : res.local_config,
          };
        });
        if (phase === "full") setFullFingerprint(fp);
        const auto = res.detected_defaults?.auto_filled;
        if (auto && Object.keys(auto).length) {
          const patch: Record<string, any> = { ...auto };
          if (patch.service_name && !latest.current.form.database_name) patch.database_name = patch.service_name;
          latest.current.onPatch(patch);
        }
        if (res.detected_defaults?.credential_imported) {
          // Key imported (encrypted) from the user's machine -> verify data / permissions / sample right away.
          setTimeout(() => run("full"), 50);
        }
      } catch (e: any) {
        if (mySeq !== seq.current) return;
        const message = e instanceof Error ? e.message : String(e);
        setResult((prev) => ({
          ...(prev || {}),
          checks: (prev?.checks?.length ? prev.checks : skeleton("PENDING", "")).map((c) =>
            c.status === "CHECKING" ? { ...c, status: "FAIL" as CheckStatus, detail: `Agent check could not run: ${message}`, fix_hint: "Check that the Studio backend is reachable, then click Re-Check." } : c,
          ),
        }));
      } finally {
        if (mySeq === seq.current) setRunning(null);
      }
    },
    [],
  );

  // Phase A: run automatically whenever a data source engine is selected.
  useEffect(() => {
    setResult(null);
    setFullFingerprint(null);
    setConsent(null);
    setPairing(null);
    setPairError("");
    const timer = setTimeout(() => run("env"), 250);
    return () => clearTimeout(timer);
  }, [engine, projectId, run]);

  // Footer "Run Agent Check" button.
  useEffect(() => {
    if (props.runSignal > 0) run("full");
  }, [props.runSignal, run]);

  // Cancel / close: drop the unused DRAFT (a promoted draft is ACTIVE and is ignored by the endpoint).
  useEffect(() => {
    return () => {
      seq.current += 1;
      const id = draftRef.current;
      if (id) {
        api(`/projects/${latest.current.projectId}/sources/drafts/${id}`, { method: "DELETE" }).catch(() => undefined);
      }
    };
  }, []);

  const needsAgentBlock =
    LOCAL_ENGINES.has(engine) || result?.mode === "AGENT_REQUIRED" || (hosted && engine === "BIGQUERY");

  // Universal Agent heartbeat while the agent block is visible.
  useEffect(() => {
    if (!needsAgentBlock || !projectId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const st: AgentState = await api(`/projects/${projectId}/agent`);
        if (cancelled) return;
        const previous = prevAgentStatus.current;
        prevAgentStatus.current = st.status;
        setAgentState(st);
        if (previous && previous !== "ONLINE" && st.status === "ONLINE") {
          run("env"); // agent just came online -> re-run Phase A automatically
        }
      } catch {
        /* ignore */
      }
    };
    tick();
    const timer = setInterval(tick, 8000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsAgentBlock, projectId, engine]);

  const targetSelected = Boolean(
    String(engine === "BIGQUERY" ? props.form.schema_name : props.form.database_name || "").trim(),
  );
  const discoveredTargets = result?.detected_defaults?.available_targets || [];
  const stale = fullFingerprint !== null && fingerprint(props.buildDraftConfig()) !== fullFingerprint;
  const checks: PreflightCheck[] = (result?.checks?.length ? result.checks : skeleton("CHECKING", "Starting automatic environment check…")).map((c) => {
    if (stale && PHASE_B.has(c.id) && (c.status === "PASS" || c.status === "FAIL")) {
      return { ...c, status: "NEEDS_RECHECK", fix_hint: null, detail: "Connection fields changed after this check — click Re-Check." };
    }
    if (!targetSelected && discoveredTargets.length > 0 && c.id === "data" && c.status === "FAIL") {
      return {
        ...c,
        status: "PENDING",
        fix_hint: null,
        detail: `Select one of the ${discoveredTargets.length} discovered target(s) below to verify tables.`,
      };
    }
    return c;
  });
  const allPass = !running && !stale && result?.phase === "full" && CHECK_ORDER.every((id) => checks.find((c) => c.id === id)?.status === "PASS");
  const passCount = checks.filter((c) => c.status === "PASS").length;
  const failed = checks.filter((c) => c.status === "FAIL" || c.status === "NEEDS_RECHECK").map((c) => c.id);

  useEffect(() => {
    latest.current.onGateChange({ allPass, running: !!running, stale, draftSourceId });
  }, [allPass, running, stale, draftSourceId]);

  const recheckFailed = () => {
    const ids = new Set(failed);
    if (ids.has("data")) ids.add("sample");
    run("full", { checkIds: Array.from(ids) });
  };

  const applyTarget = (t: Target) => {
    const field = t.field || "database_name";
    const patch: Record<string, any> = {};
    if (field === "endpoints") {
      const current = String(latest.current.form.endpoints || "").split(",").map((s) => s.trim()).filter(Boolean);
      patch.endpoints = current.includes(t.name) ? current.join(", ") : [...current, t.name].join(", ");
    } else {
      patch[field] = t.name;
    }
    if (engine === "BIGQUERY" && t.project_id && !latest.current.form.database_name) patch.database_name = t.project_id;
    latest.current.onPatch(patch);
    run("full", { configPatch: patch });
  };

  const allowLocalConfig = () => {
    const local = result?.local_config;
    setConsent("allow");
    const patch: Record<string, any> = { ...(local?.fields || {}) };
    if (patch.service_name && !latest.current.form.database_name) patch.database_name = patch.service_name;
    latest.current.onPatch(patch);
    if (engine === "BIGQUERY" && hosted) {
      run("env", { useLocalConfig: true, configPatch: patch }); // agent imports the key, then Phase B runs automatically
    } else {
      run("full", { useLocalConfig: true, configPatch: patch });
    }
  };

  const pairAgent = async () => {
    setPairError("");
    try {
      const res: any = await api(`/projects/${projectId}/agent`, { method: "POST" });
      setPairing({ token: res.token });
      setAgentState({ paired: true, status: "OFFLINE", last_seen: null });
    } catch (e: any) {
      setPairError(e instanceof Error ? e.message : String(e));
    }
  };

  const configuredApi = (import.meta as any).env?.VITE_API_URL || "/api";
  const appUrl = typeof window !== "undefined" ? new URL(configuredApi, window.location.origin).origin : "";
  const targets = result?.detected_defaults?.available_targets || [];
  const local = result?.local_config;
  const agent = agentState || result?.agent || null;
  const detected = result?.detected_defaults || {};
  const extraChipGroups: { key: string; title: string; field: string; items: Target[] }[] = [
    { key: "schemas", title: `Schemas${form.database_name ? ` in ${form.database_name}` : ""} — click to select:`, field: "schema_name", items: detected.available_schemas || [] },
    { key: "warehouses", title: "Warehouses — click to select:", field: "warehouse", items: detected.available_warehouses || [] },
    { key: "prefixes", title: `Folders in ${form.database_name || "bucket"} — click to use as prefix:`, field: "schema_name", items: detected.available_prefixes || [] },
  ].filter((g) => g.items.length > 0);
  const isCloud = spec.connectionMode.includes("No Local Connector");
  const targetNoun = engine === "BIGQUERY" ? "dataset" : engine === "AWS_S3" ? "bucket" : engine === "ORACLE" ? "schema" : engine === "REST_API" ? "endpoint" : "database";

  const badge = (status: CheckStatus) => {
    const map: Record<CheckStatus, { bg: string; fg: string; border: string; label: string; icon: ReactElement }> = {
      PASS: { bg: "rgba(16,185,129,0.12)", fg: "#047857", border: "rgba(16,185,129,0.45)", label: "PASS", icon: <CheckCircle2 size={11} /> },
      FAIL: { bg: "rgba(239,68,68,0.10)", fg: "#b91c1c", border: "rgba(239,68,68,0.45)", label: "FAIL", icon: <XCircle size={11} /> },
      CHECKING: { bg: "rgba(37,99,235,0.10)", fg: "#1d4ed8", border: "rgba(37,99,235,0.40)", label: "CHECKING", icon: <RefreshCw size={11} className="spin" /> },
      PENDING: { bg: "rgba(100,116,139,0.10)", fg: "#475569", border: "rgba(100,116,139,0.30)", label: "PENDING", icon: <Info size={11} /> },
      NEEDS_RECHECK: { bg: "rgba(245,158,11,0.12)", fg: "#b45309", border: "rgba(245,158,11,0.5)", label: "RE-CHECK", icon: <RefreshCw size={11} /> },
    };
    const s = map[status] || map.PENDING;
    return (
      <span
        data-testid={`preflight-status-${status}`}
        style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 10, fontWeight: 700, padding: "2px 8px", borderRadius: 999, background: s.bg, color: s.fg, border: `1px solid ${s.border}`, flexShrink: 0, minWidth: 74, justifyContent: "center" }}
      >
        {s.icon}
        {s.label}
      </span>
    );
  };

  const smallBtn: CSSProperties = {
    fontSize: 11.5, fontWeight: 600, padding: "4px 10px", borderRadius: 6, cursor: "pointer",
    border: "1px solid rgba(37,99,235,0.4)", background: "#ffffff", color: "#1d4ed8", display: "inline-flex", alignItems: "center", gap: 5,
  };
  const sectionTitle: CSSProperties = { fontWeight: 700, fontSize: 11, textTransform: "uppercase", letterSpacing: 0.3, color: "#475569", marginBottom: 4 };
  const card: CSSProperties = { background: "rgba(255,255,255,0.8)", border: "1px solid rgba(148,163,184,0.35)", borderRadius: 8, padding: "8px 10px" };

  const headerStatus = running
    ? { label: running === "env" ? "Auto-checking environment…" : "Agent checking…", color: "#1d4ed8", bg: "rgba(37,99,235,0.12)" }
    : allPass
    ? { label: "All checks PASS — ready", color: "#047857", bg: "rgba(16,185,129,0.14)" }
    : stale
    ? { label: "Fields changed — Re-Check", color: "#b45309", bg: "rgba(245,158,11,0.14)" }
    : { label: `${passCount}/4 PASS`, color: failed.length ? "#b91c1c" : "#475569", bg: failed.length ? "rgba(239,68,68,0.10)" : "rgba(100,116,139,0.12)" };

  return (
    <div
      className="source-prereq-panel"
      data-testid="source-prereq-panel"
      style={{ marginTop: 12, borderRadius: 10, border: `1px solid ${engineColor}66`, background: `linear-gradient(135deg, ${engineColor}14, rgba(255,255,255,0.6))`, overflow: "hidden" }}
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        style={{ width: "100%", display: "flex", alignItems: "center", gap: 10, padding: "10px 14px", background: "transparent", border: "none", cursor: "pointer", textAlign: "left" }}
      >
        <div style={{ width: 28, height: 28, borderRadius: 8, background: engineColor, color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
          <ClipboardCheck size={15} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 12.5, color: "#0f172a" }}>{engineLabel} Prerequisites &amp; Readiness Agent</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 3, alignItems: "center" }}>
            <span style={{ fontSize: 10.5, fontWeight: 600, padding: "1px 8px", borderRadius: 999, background: isCloud ? "rgba(16,185,129,0.14)" : "rgba(37,99,235,0.12)", color: isCloud ? "#047857" : "#1d4ed8", border: `1px solid ${isCloud ? "rgba(16,185,129,0.45)" : "rgba(37,99,235,0.35)"}` }}>
              {isCloud ? <Cloud size={10} style={{ verticalAlign: -1, marginRight: 3 }} /> : <PlugZap size={10} style={{ verticalAlign: -1, marginRight: 3 }} />}
              {spec.connectionMode}
            </span>
            <span data-testid="preflight-summary" style={{ fontSize: 10.5, fontWeight: 600, padding: "1px 8px", borderRadius: 999, background: headerStatus.bg, color: headerStatus.color, display: "inline-flex", alignItems: "center", gap: 4 }}>
              {running && <RefreshCw size={10} className="spin" />}
              {headerStatus.label}
            </span>
          </div>
        </div>
        <ChevronDown size={16} color="#475569" style={{ transform: expanded ? "rotate(180deg)" : "none", transition: "transform 0.15s ease", flexShrink: 0 }} />
      </button>

      {expanded && (
        <div style={{ padding: "0 14px 12px", fontSize: 12, lineHeight: 1.45, color: "#334155" }}>
          {/* Requirements reference */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 8 }}>
            {[
              { title: "Required Apps / Network", items: spec.requiredApps },
              { title: "Data Requirements", items: spec.dataRequirements },
              { title: "Permissions / Roles", items: spec.permissions },
            ].map((block) => (
              <div key={block.title} style={card}>
                <div style={sectionTitle}>{block.title}</div>
                <ul style={{ margin: 0, paddingLeft: 16 }}>
                  {block.items.map((item) => (
                    <li key={item} style={{ marginBottom: 2 }}>{item}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>

          {/* Consent-first local configuration discovery */}
          {local && consent === null && (
            <div data-testid="preflight-local-config" style={{ marginTop: 10, padding: "10px 12px", borderRadius: 8, background: "rgba(37,99,235,0.07)", border: "1px solid rgba(37,99,235,0.35)", display: "flex", gap: 10, alignItems: "flex-start" }}>
              <KeyRound size={16} color="#1d4ed8" style={{ flexShrink: 0, marginTop: 1 }} />
              <div style={{ flex: 1 }}>
                <div style={{ color: "#1e3a8a" }}>{local.message}</div>
                <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>
                  Found: {local.kind} ({local.source_file}). Secrets never leave {hosted ? "your machine unencrypted" : "this machine"} and are never shown in the browser.
                </div>
                <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                  <button type="button" onClick={allowLocalConfig} style={{ ...smallBtn, background: "#1d4ed8", color: "#fff" }}>Allow</button>
                  <button type="button" onClick={() => setConsent("deny")} style={smallBtn}>Deny</button>
                </div>
              </div>
            </div>
          )}

          {/* Universal Local Connector Agent status & one-time pairing */}
          {needsAgentBlock && (
            <div data-testid="preflight-agent-block" style={{ marginTop: 10, ...card, borderColor: agent?.status === "ONLINE" ? "rgba(16,185,129,0.5)" : "rgba(245,158,11,0.5)" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <PlugZap size={14} color={agent?.status === "ONLINE" ? "#059669" : "#b45309"} />
                <b style={{ fontSize: 12.5, color: "#0f172a" }}>Migration Agent (migration-agent.exe)</b>
                <span style={{ fontSize: 10.5, fontWeight: 700, padding: "1px 8px", borderRadius: 999, background: agent?.status === "ONLINE" ? "rgba(16,185,129,0.14)" : "rgba(245,158,11,0.14)", color: agent?.status === "ONLINE" ? "#047857" : "#b45309" }}>
                  {agent?.status || "CHECKING"}
                </span>
              </div>
              {agent?.status === "ONLINE" ? (
                <div style={{ marginTop: 4, color: "#334155", fontWeight: 500 }}>
                  Online — single agent handling {engine === "BIGQUERY" ? "local gcloud ADC" : "readiness checks, database discovery, and Databricks migration"} on your machine.
                </div>
              ) : (
                <div style={{ marginTop: 4 }}>
                  <div style={{ color: "#334155", fontWeight: 500 }}>
                    {engine === "BIGQUERY"
                      ? "Run migration-agent.exe once to auto-detect local gcloud ADC, or upload your .json key manually."
                      : "One single agent (migration-agent.exe) runs readiness checks, discovers databases, and migrates data to Databricks. Pair once for this project."}
                  </div>
                  {!pairing && agent?.status !== "OFFLINE" && (
                    <button type="button" onClick={pairAgent} style={{ ...smallBtn, marginTop: 6 }}>
                      <PlugZap size={12} /> {engine === "BIGQUERY" ? "Pair Migration Agent (Auto-Detect ADC)" : "Pair Migration Agent (one-time)"}
                    </button>
                  )}
                  {agent?.status === "OFFLINE" && !pairing && (
                    <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                      <span style={{ color: "#b45309", fontWeight: 600 }}>Paired, waiting for heartbeat — run migration-agent.exe.</span>
                      <button type="button" onClick={pairAgent} style={smallBtn}>Re-pair (new token)</button>
                    </div>
                  )}
                  {pairing && (
                    <div style={{ marginTop: 6, display: "grid", gap: 6 }}>
                      <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                        <code style={{ flex: 1, fontSize: 10.5, padding: "4px 6px", background: "#0f172a", color: "#e2e8f0", borderRadius: 6, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{pairing.token}</code>
                        <button
                          type="button"
                          style={smallBtn}
                          onClick={() => {
                            navigator.clipboard?.writeText(pairing.token).then(() => {
                              setCopied(true);
                              setTimeout(() => setCopied(false), 1500);
                            });
                          }}
                        >
                          <Copy size={12} /> {copied ? "Copied" : "Copy"}
                        </button>
                      </div>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <button type="button" style={smallBtn} onClick={() => downloadApi(`/projects/${projectId}/agent/config?token=${encodeURIComponent(pairing.token)}`, "agent.env")}>
                          <Download size={12} /> 1. Download agent.env (Project Config)
                        </button>
                        <a href={`${appUrl}/api/connector/download?package_type=exe`} style={{ ...smallBtn, textDecoration: "none" }}>
                          <Download size={12} /> 2. Download migration-agent.exe
                        </a>
                      </div>
                      <div style={{ fontSize: 11, color: "#64748b" }}>3. Put both files in one folder and run migration-agent.exe. This panel re-checks automatically when the agent comes online.</div>
                    </div>
                  )}
                  {pairError && <div style={{ color: "#b91c1c", marginTop: 4 }}>{pairError}</div>}
                </div>
              )}
            </div>
          )}

          {/* Automated readiness checks */}
          <div style={{ marginTop: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
              <div style={{ ...sectionTitle, marginBottom: 0, flex: 1 }}>
                <ShieldCheck size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                Automated Readiness Checks · {passCount}/4 PASS
                {result?.executed_by === "local-agent" && <span style={{ textTransform: "none", fontWeight: 500, color: "#64748b" }}> · run on your machine</span>}
              </div>
              {failed.length > 0 && !running && (
                <button type="button" data-testid="preflight-recheck-failed" onClick={recheckFailed} style={smallBtn}>
                  <RefreshCw size={12} /> Re-Check failed
                </button>
              )}
              <button type="button" data-testid="preflight-run" disabled={!!running} onClick={() => run("full")} style={{ ...smallBtn, background: "#1d4ed8", color: "#fff", opacity: running ? 0.6 : 1 }}>
                {running ? <RefreshCw size={12} className="spin" /> : <ShieldCheck size={12} />}
                {result?.phase === "full" ? "Re-Check" : "Run Agent Check"}
              </button>
            </div>
            {checks.map((c) => (
              <div key={c.id} data-testid={`preflight-check-${c.id}`} style={{ ...card, marginBottom: 6, borderColor: c.status === "FAIL" ? "rgba(239,68,68,0.4)" : c.status === "PASS" ? "rgba(16,185,129,0.35)" : "rgba(148,163,184,0.35)" }}>
                <div style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
                  {badge(c.status)}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, color: "#0f172a" }}>
                      {c.title} <span style={{ fontWeight: 500, fontSize: 10.5, color: "#94a3b8" }}>Phase {c.phase}</span>
                    </div>
                    <div style={{ color: "#475569", wordBreak: "break-word" }}>{c.detail}</div>
                  </div>
                </div>
                {c.status === "FAIL" && c.fix_hint && (
                  <div data-testid={`preflight-fix-${c.id}`} style={{ marginTop: 6, display: "flex", gap: 6, padding: "6px 8px", borderRadius: 6, background: "rgba(245,158,11,0.12)", border: "1px solid rgba(245,158,11,0.45)", color: "#92400e" }}>
                    <AlertTriangle size={13} style={{ flexShrink: 0, marginTop: 2 }} />
                    <span><b>How to fix:</b> {c.fix_hint}</span>
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* Zero-typing target discovery */}
          {targets.length > 0 && (
            <div data-testid="preflight-targets" style={{ marginTop: 8 }}>
              <div style={sectionTitle}>
                <Database size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                Found {targets.length} {targetNoun}{targets.length === 1 ? "" : "s"} — select one to migrate:
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {targets.slice(0, 60).map((t) => {
                  const field = t.field || "database_name";
                  const selected = field === "endpoints"
                    ? String(form.endpoints || "").split(",").map((s: string) => s.trim()).includes(t.name)
                    : String(form[field] || "") === t.name;
                  return (
                    <button
                      key={`${field}:${t.name}`}
                      type="button"
                      onClick={() => applyTarget(t)}
                      disabled={!!running}
                      style={{ ...smallBtn, borderColor: selected ? engineColor : "rgba(148,163,184,0.5)", background: selected ? `${engineColor}1f` : "#fff", color: "#0f172a" }}
                    >
                      <Database size={11} /> {t.name}
                      {typeof t.table_count === "number" && <span style={{ color: "#64748b", fontWeight: 500 }}>· {t.table_count} {engine === "AWS_S3" ? "files" : "tables"}</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Engine-specific 1-click chips: Snowflake schemas & warehouses, S3 folder prefixes */}
          {extraChipGroups.map((group) => (
            <div key={group.key} data-testid={`preflight-${group.key}`} style={{ marginTop: 8 }}>
              <div style={sectionTitle}>
                <Database size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                {group.title}
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {group.items.slice(0, 60).map((t) => {
                  const field = t.field || group.field;
                  const selected = String(form[field] || "").toLowerCase() === t.name.toLowerCase();
                  return (
                    <button
                      key={`${group.key}:${t.name}`}
                      type="button"
                      onClick={() => applyTarget({ ...t, field })}
                      disabled={!!running}
                      style={{ ...smallBtn, borderColor: selected ? engineColor : "rgba(148,163,184,0.5)", background: selected ? `${engineColor}1f` : "#fff", color: "#0f172a" }}
                    >
                      {t.name}
                      {"state" in t && (t as any).state && <span style={{ color: "#64748b", fontWeight: 500 }}>· {String((t as any).state).toLowerCase()}</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}

          {spec.quickTip && (
            <div style={{ marginTop: 8, display: "flex", gap: 8, alignItems: "flex-start", padding: "8px 10px", borderRadius: 8, background: "rgba(234,179,8,0.12)", border: "1px solid rgba(234,179,8,0.45)", color: "#854d0e" }}>
              <Info size={14} style={{ flexShrink: 0, marginTop: 1 }} />
              <span><b>Quick Tip:</b> {spec.quickTip}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
