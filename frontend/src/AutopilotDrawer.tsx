import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactElement } from "react";
import { api } from "./api";
import {
  AlertTriangle,
  BarChart3,
  Box,
  Calendar,
  CheckCircle2,
  CircleDashed,
  Clock,
  Database,
  FileText,
  Hand,
  Layers3,
  Lock,
  PlayCircle,
  RefreshCw,
  Rocket,
  ShieldCheck,
  Sparkles,
  Table2,
  X,
  XCircle,
} from "lucide-react";

/* ------------------------------------------------------------------------------------------------
 * Autopilot Live Progress Drawer (AI Agent Dark Theme)
 *  Discover → Medallion AI → Auto-Approve DEV → Provision → Deploy → Row-Count Validation
 *  Polls GET /projects/{pid}/autopilot/{run_id}; shows self-healing events, NEEDS_HUMAN fix hints,
 *  and a Retry / Resume Autopilot action. DEV only — PROD always needs human sign-off.
 * ---------------------------------------------------------------------------------------------- */

export type AutopilotStatus = "PENDING" | "RUNNING" | "HEALING" | "COMPLETED" | "FAILED" | "NEEDS_HUMAN";

export type AutopilotStage = {
  key: string;
  label: string;
  description: string;
  status: AutopilotStatus;
  attempts: number;
  started_at?: string | null;
  ended_at?: string | null;
  summary?: Record<string, any> | null;
  logs: string[];
  error?: string | null;
  fix_hint?: string | null;
  heal_events?: number;
};

export type AutopilotEvent = { type: string; stage?: string | null; at: string; message: string; [k: string]: any };

export type AutopilotRun = {
  run_id: string;
  project_id: string;
  source_id: string;
  environment: string;
  status: AutopilotStatus;
  current_stage?: string | null;
  progress: { completed: number; total: number };
  resumable: boolean;
  needs_human?: { stage: string; code: string; fix_hint: string; message: string } | null;
  error?: string | null;
  stages: AutopilotStage[];
  events: AutopilotEvent[];
  self_healing_events: AutopilotEvent[];
  parity?: {
    status: string;
    gate_status: string;
    passed: number;
    failed: number;
    checked: number;
    tables: { object: string; target_fqn: string; layer: string; source_count: number | null; target_count: number | null; status: string }[];
  } | null;
};

export const AUTOPILOT_STAGE_LABELS = [
  "Discover",
  "Medallion AI",
  "Auto-Approve DEV",
  "Provision",
  "Deploy",
  "Row-Count Validation",
];

const placeholderStages: AutopilotStage[] = AUTOPILOT_STAGE_LABELS.map((label, i) => ({
  key: `placeholder-${i}`, label, description: "", status: "PENDING", attempts: 0, logs: [],
}));

const ACTIVE = new Set<AutopilotStatus>(["PENDING", "RUNNING", "HEALING"]);
const POLL_MS = 2000;

const PILL: Record<AutopilotStatus, { bg: string; fg: string; border: string; icon: ReactElement; label: string }> = {
  PENDING: { bg: "rgba(148,163,184,0.12)", fg: "#94a3b8", border: "rgba(148,163,184,0.28)", icon: <CircleDashed size={11} />, label: "PENDING" },
  RUNNING: { bg: "rgba(59,130,246,0.18)", fg: "#60a5fa", border: "rgba(96,165,250,0.45)", icon: <RefreshCw size={11} className="spin" />, label: "RUNNING" },
  HEALING: { bg: "rgba(168,85,247,0.22)", fg: "#c084fc", border: "rgba(192,132,252,0.50)", icon: <Sparkles size={11} />, label: "HEALING" },
  COMPLETED: { bg: "rgba(16,185,129,0.16)", fg: "#34d399", border: "rgba(52,211,153,0.42)", icon: <CheckCircle2 size={11} />, label: "COMPLETED" },
  FAILED: { bg: "rgba(239,68,68,0.18)", fg: "#f87171", border: "rgba(248,113,113,0.48)", icon: <XCircle size={11} />, label: "FAILED" },
  NEEDS_HUMAN: { bg: "rgba(245,158,11,0.20)", fg: "#fbbf24", border: "rgba(251,191,36,0.50)", icon: <Hand size={11} />, label: "NEEDS HUMAN" },
};

export function AutopilotStatusPill({ status }: { status: AutopilotStatus }) {
  const s = PILL[status] || PILL.PENDING;
  return (
    <span
      data-testid={`autopilot-pill-${status}`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 5,
        fontSize: 10,
        fontWeight: 700,
        padding: "3px 9px",
        borderRadius: 999,
        background: s.bg,
        color: s.fg,
        border: `1px solid ${s.border}`,
        flexShrink: 0,
        minWidth: 94,
        justifyContent: "center",
        letterSpacing: "0.02em",
      }}
    >
      {s.icon}
      {s.label}
    </span>
  );
}

function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "00m 00s";
  const totalSec = Math.round(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, "0")}m ${String(secs).padStart(2, "0")}s`;
}

function stageDuration(s: AutopilotStage): string | null {
  if (!s.started_at) return null;
  const start = Date.parse(s.started_at);
  if (Number.isNaN(start)) return null;
  const end = s.ended_at ? Date.parse(s.ended_at) : Date.now();
  if (Number.isNaN(end) || end < start) return null;
  return formatDurationMs(end - start);
}

function stageIcon(key: string, index: number) {
  if (key.includes("DISCOVER") || index === 0) return <Database size={15} color="#60a5fa" />;
  if (key.includes("MEDALLION") || index === 1) return <Layers3 size={15} color="#38bdf8" />;
  if (key.includes("APPROVE") || index === 2) return <ShieldCheck size={15} color="#818cf8" />;
  if (key.includes("PROVISION") || index === 3) return <Box size={15} color="#60a5fa" />;
  if (key.includes("DEPLOY") || index === 4) return <PlayCircle size={15} color="#a78bfa" />;
  return <BarChart3 size={15} color="#818cf8" />;
}

function layerBadgeStyle(layer: string): CSSProperties {
  const l = (layer || "").toUpperCase();
  if (l === "BRONZE") {
    return { background: "rgba(217,119,6,0.20)", color: "#fbbf24", border: "1px solid rgba(251,191,36,0.35)" };
  }
  if (l === "SILVER") {
    return { background: "rgba(14,165,233,0.20)", color: "#38bdf8", border: "1px solid rgba(56,189,248,0.35)" };
  }
  return { background: "rgba(168,85,247,0.22)", color: "#c084fc", border: "1px solid rgba(192,132,252,0.35)" };
}

type Props = {
  projectId: string;
  runId: string;
  initialRun?: AutopilotRun | null;
  onClose: () => void;
  onRunUpdate?: (run: AutopilotRun) => void;
  onFinished?: (run: AutopilotRun) => void;
};

export default function AutopilotDrawer({ projectId, runId, initialRun, onClose, onRunUpdate, onFinished }: Props) {
  const [run, setRun] = useState<AutopilotRun | null>(initialRun || null);
  const [error, setError] = useState("");
  const [resuming, setResuming] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [bottomTab, setBottomTab] = useState<"parity" | "logs">("parity");
  const [pollKey, setPollKey] = useState(0);
  const finishedRef = useRef(false);
  const onRunUpdateRef = useRef(onRunUpdate);
  onRunUpdateRef.current = onRunUpdate;
  const onFinishedRef = useRef(onFinished);
  onFinishedRef.current = onFinished;

  useEffect(() => {
    if (initialRun) onRunUpdateRef.current?.(initialRun);
  }, [initialRun]);

  const load = useCallback(async () => {
    try {
      const next = await api<AutopilotRun>(`/projects/${projectId}/autopilot/${runId}`);
      setRun(next);
      setError("");
      onRunUpdateRef.current?.(next);
      if (!ACTIVE.has(next.status) && !finishedRef.current) {
        finishedRef.current = true;
        onFinishedRef.current?.(next);
      }
      return next;
    } catch (e: any) {
      setError(e instanceof Error ? e.message : String(e));
      return null;
    }
  }, [projectId, runId]);

  useEffect(() => {
    finishedRef.current = false;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const next = await load();
      if (cancelled) return;
      if (!next || ACTIVE.has(next.status)) timer = setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [load, pollKey]);

  const resume = async () => {
    setResuming(true);
    setError("");
    try {
      const res: any = await api(`/projects/${projectId}/autopilot/${runId}/resume`, { method: "POST" });
      if (res?.run) {
        setRun(res.run);
        onRunUpdateRef.current?.(res.run);
      }
      setPollKey((k) => k + 1);
    } catch (e: any) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setResuming(false);
    }
  };

  const status: AutopilotStatus = run?.status || "PENDING";
  const stages = run?.stages || [];
  const displayStages = stages.length ? stages : placeholderStages;
  const completed = run?.progress?.completed ?? stages.filter((s) => s.status === "COMPLETED").length;
  const totalStages = stages.length || 6;
  const pct = Math.round((completed / Math.max(totalStages, 1)) * 100);
  const healEvents = (run?.self_healing_events || []).slice(-12).reverse();

  const { totalDurationText, runTimestampText } = useMemo(() => {
    const starts = displayStages.map((s) => (s.started_at ? Date.parse(s.started_at) : NaN)).filter((n) => !Number.isNaN(n));
    const ends = displayStages.map((s) => (s.ended_at ? Date.parse(s.ended_at) : NaN)).filter((n) => !Number.isNaN(n));
    const minStart = starts.length ? Math.min(...starts) : NaN;
    const maxEnd = ends.length && !ACTIVE.has(status) ? Math.max(...ends) : ACTIVE.has(status) && starts.length ? Date.now() : ends.length ? Math.max(...ends) : NaN;
    const dur = !Number.isNaN(minStart) && !Number.isNaN(maxEnd) && maxEnd >= minStart ? formatDurationMs(maxEnd - minStart) : "00m 00s";
    const ts = !Number.isNaN(minStart)
      ? new Date(minStart).toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })
      : new Date().toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
    return { totalDurationText: dur, runTimestampText: ts };
  }, [displayStages, status]);

  const consolidatedLogs = useMemo(() => {
    const lines: string[] = [];
    displayStages.forEach((s, idx) => {
      if (s.logs?.length) {
        lines.push(`=== ${idx + 1}. ${s.label} (${s.status}) ===`);
        lines.push(...s.logs);
      }
    });
    if (!lines.length && run?.events?.length) {
      run.events.forEach((e) => lines.push(`[${e.type}] ${e.stage ? `${e.stage}: ` : ""}${e.message}`));
    }
    return lines;
  }, [displayStages, run?.events]);

  const ringRadius = 26;
  const ringCirc = 2 * Math.PI * ringRadius;
  const ringOffset = ringCirc * (1 - pct / 100);
  const ringColor = status === "FAILED" ? "#f87171" : status === "NEEDS_HUMAN" ? "#fbbf24" : status === "HEALING" ? "#c084fc" : "#10b981";

  const overlay: CSSProperties = {
    position: "fixed",
    top: 0,
    right: 0,
    bottom: 0,
    width: "min(510px, 95vw)",
    zIndex: 1200,
    display: "flex",
    justifyContent: "flex-end",
    pointerEvents: "auto",
  };
  const panel: CSSProperties = {
    width: "100%",
    height: "100%",
    background: "linear-gradient(180deg, #090d1e 0%, #0d1328 100%)",
    color: "#e2e8f0",
    borderLeft: "1px solid rgba(99,102,241,0.35)",
    boxShadow: "-16px 0 40px rgba(2,6,23,0.65)",
    display: "flex",
    flexDirection: "column",
    overflow: "hidden",
  };
  const darkCard: CSSProperties = {
    background: "rgba(19, 26, 51, 0.85)",
    border: "1px solid rgba(99, 102, 241, 0.24)",
    borderRadius: 12,
    padding: "10px 12px",
  };

  return (
    <div style={overlay} role="dialog" aria-modal="false" aria-label="Autopilot live progress" data-testid="autopilot-drawer">
      <div style={panel}>
        {/* Top Glowing AI Banner */}
        <div
          style={{
            padding: "12px 16px",
            background: "linear-gradient(135deg, #1d2b64 0%, #4c1d95 55%, #1e3a8a 100%)",
            borderBottom: "1px solid rgba(139,92,246,0.35)",
            display: "flex",
            alignItems: "center",
            gap: 11,
          }}
        >
          {/* Robot Avatar */}
          <div
            style={{
              width: 42,
              height: 42,
              borderRadius: 12,
              background: "rgba(15,23,42,0.45)",
              border: "1px solid rgba(196,181,253,0.45)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              flexShrink: 0,
              boxShadow: "0 0 18px rgba(56,189,248,0.35)",
            }}
          >
            <svg width="30" height="30" viewBox="0 0 36 36" fill="none" aria-hidden="true">
              <line x1="18" y1="4" x2="18" y2="8.5" stroke="#c4b5fd" strokeWidth="2" strokeLinecap="round" />
              <circle cx="18" cy="3.5" r="2" fill="#38bdf8" />
              <rect x="8.5" y="9" width="19" height="16" rx="8" fill="#eef2ff" />
              <circle cx="7.5" cy="17" r="2" fill="#c7d2fe" />
              <circle cx="28.5" cy="17" r="2" fill="#c7d2fe" />
              <rect x="11.2" y="12.5" width="13.6" height="8.5" rx="4.2" fill="#0f172a" />
              <circle cx="15" cy="16.8" r="2" fill="#38bdf8" />
              <circle cx="21" cy="16.8" r="2" fill="#38bdf8" />
              <path d="M14 27c1.2 1.8 6.8 1.8 8 0" stroke="#a5b4fc" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 16, color: "#ffffff", letterSpacing: "-0.01em" }}>Autopilot Agent</div>
            <div style={{ fontSize: 11.5, color: "#c7d2fe" }}>Autonomous Migration Execution</div>
          </div>
          <AutopilotStatusPill status={status} />
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            style={{
              border: "none",
              background: "rgba(255,255,255,0.08)",
              borderRadius: 8,
              cursor: "pointer",
              color: "#e2e8f0",
              padding: 5,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <X size={16} />
          </button>
        </div>

        {/* Sub-header Run Info */}
        <div
          style={{
            padding: "9px 16px",
            background: "rgba(15,23,42,0.75)",
            borderBottom: "1px solid rgba(99,102,241,0.18)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 9, minWidth: 0 }}>
            <div style={{ width: 26, height: 26, borderRadius: 8, background: "rgba(59,130,246,0.20)", border: "1px solid rgba(96,165,250,0.35)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
              <Rocket size={13} color="#60a5fa" />
            </div>
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: "#f8fafc" }}>Full Autopilot · {run?.environment || "DEV"}</div>
              <div style={{ fontSize: 10.5, color: "#94a3b8", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                Run ID: {runId}
              </div>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 5, fontSize: 10.5, color: "#94a3b8", flexShrink: 0 }}>
            <Calendar size={12} color="#64748b" />
            <span>{runTimestampText}</span>
          </div>
        </div>

        {/* Scrollable Body */}
        <div style={{ flex: 1, overflowY: "auto", padding: "12px 14px", display: "grid", gap: 12, alignContent: "start" }}>
          {/* Progress Ring + Bar + Total Time */}
          <div
            style={{
              ...darkCard,
              background: "linear-gradient(135deg, rgba(23,31,61,0.92), rgba(17,24,47,0.95))",
              display: "flex",
              alignItems: "center",
              gap: 14,
              padding: "12px 14px",
            }}
          >
            {/* Circular Progress Ring */}
            <div style={{ position: "relative", width: 64, height: 64, flexShrink: 0 }}>
              <svg width="64" height="64" viewBox="0 0 64 64">
                <circle cx="32" cy="32" r={ringRadius} fill="none" stroke="rgba(148,163,184,0.16)" strokeWidth="5.5" />
                <circle
                  cx="32"
                  cy="32"
                  r={ringRadius}
                  fill="none"
                  stroke={ringColor}
                  strokeWidth="5.5"
                  strokeLinecap="round"
                  strokeDasharray={ringCirc}
                  strokeDashoffset={ringOffset}
                  transform="rotate(-90 32 32)"
                  style={{ transition: "stroke-dashoffset 0.4s ease" }}
                />
              </svg>
              <div
                style={{
                  position: "absolute",
                  inset: 0,
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  lineHeight: 1.05,
                }}
              >
                <span style={{ fontSize: 14, fontWeight: 800, color: "#f8fafc" }}>{pct}%</span>
                <span style={{ fontSize: 8.5, color: "#94a3b8", marginTop: 1 }}>Completed</span>
              </div>
            </div>

            {/* Center Progress Text & Bar */}
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, fontWeight: 700, color: "#f8fafc" }}>
                <CheckCircle2 size={14} color={ringColor} />
                <span>{completed} / {totalStages} Stages Complete</span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 5, fontSize: 10.5, color: "#94a3b8", marginTop: 2 }}>
                <Lock size={10} color="#64748b" />
                <span>PROD is never auto-approved</span>
              </div>
              <div style={{ marginTop: 8, height: 6, borderRadius: 999, background: "rgba(148,163,184,0.16)", overflow: "hidden" }}>
                <div
                  data-testid="autopilot-progress"
                  style={{
                    width: `${pct}%`,
                    height: "100%",
                    background: `linear-gradient(90deg, ${ringColor}, #38bdf8)`,
                    transition: "width 0.4s ease",
                  }}
                />
              </div>
            </div>

            {/* Total Time Box */}
            <div
              style={{
                background: "rgba(15,23,42,0.65)",
                border: "1px solid rgba(99,102,241,0.28)",
                borderRadius: 10,
                padding: "7px 10px",
                textAlign: "right",
                flexShrink: 0,
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 4, fontSize: 9.5, color: "#94a3b8" }}>
                <Clock size={11} color="#60a5fa" />
                <span>Total Time</span>
              </div>
              <div style={{ fontSize: 13, fontWeight: 700, color: "#f8fafc", marginTop: 2 }}>{totalDurationText}</div>
            </div>
          </div>

          {error && (
            <div style={{ ...darkCard, borderColor: "rgba(248,113,113,0.45)", background: "rgba(127,29,29,0.35)", fontSize: 11.5, color: "#fecaca" }}>
              {error}
            </div>
          )}

          {/* Human boundary / Failure Alert */}
          {run && (run.status === "NEEDS_HUMAN" || run.status === "FAILED") && (
            <div
              data-testid="autopilot-needs-human"
              style={{
                ...darkCard,
                borderColor: run.status === "NEEDS_HUMAN" ? "rgba(251,191,36,0.55)" : "rgba(248,113,113,0.55)",
                background: run.status === "NEEDS_HUMAN" ? "rgba(120,53,15,0.32)" : "rgba(127,29,29,0.32)",
              }}
            >
              <div style={{ display: "flex", gap: 9, alignItems: "flex-start" }}>
                <AlertTriangle size={16} color={run.status === "NEEDS_HUMAN" ? "#fbbf24" : "#f87171"} style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ flex: 1, fontSize: 11.5, color: "#e2e8f0" }}>
                  <div style={{ fontWeight: 700, color: "#ffffff" }}>
                    {run.status === "NEEDS_HUMAN" ? "Human action required" : "Autopilot stopped"}
                    {run.needs_human?.code ? ` · ${run.needs_human.code}` : ""}
                  </div>
                  <div style={{ marginTop: 4, color: "#cbd5e1" }}>
                    <b>How to fix:</b>{" "}
                    {run.needs_human?.fix_hint || stages.find((s) => s.status === "FAILED")?.fix_hint || "Review the failing step's log, correct it, then resume."}
                  </div>
                  {run.error && run.error !== run.needs_human?.fix_hint && (
                    <div style={{ marginTop: 4, fontSize: 10.5, color: "#94a3b8", wordBreak: "break-word" }}>{run.error.slice(0, 400)}</div>
                  )}
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                <button
                  type="button"
                  data-testid="autopilot-resume"
                  disabled={resuming}
                  onClick={resume}
                  style={{
                    fontSize: 11.5,
                    fontWeight: 700,
                    padding: "6px 13px",
                    borderRadius: 8,
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 6,
                    border: "1px solid rgba(96,165,250,0.55)",
                    background: "linear-gradient(135deg, #2563eb, #6d28d9)",
                    color: "#ffffff",
                    opacity: resuming ? 0.6 : 1,
                  }}
                >
                  {resuming ? <RefreshCw size={13} className="spin" /> : <PlayCircle size={13} />}
                  {run.status === "NEEDS_HUMAN" ? "Resume Autopilot" : "Retry from failed step"}
                </button>
              </div>
            </div>
          )}

          {/* Vertical Timeline + 6 Stages */}
          <div style={{ display: "grid", gap: 8 }} data-testid="autopilot-stages">
            {displayStages.map((s, i) => {
              const open = expanded === s.key;
              const dur = stageDuration(s);
              const isLast = i === displayStages.length - 1;
              const nodeColor =
                s.status === "COMPLETED"
                  ? "#10b981"
                  : s.status === "FAILED"
                  ? "#ef4444"
                  : s.status === "NEEDS_HUMAN"
                  ? "#f59e0b"
                  : s.status === "HEALING"
                  ? "#a855f7"
                  : s.status === "RUNNING"
                  ? "#3b82f6"
                  : "#475569";

              return (
                <div key={s.key} style={{ display: "flex", gap: 10, alignItems: "stretch" }}>
                  {/* Left Timeline Rail */}
                  <div style={{ width: 20, display: "flex", flexDirection: "column", alignItems: "center", paddingTop: 14 }}>
                    <div
                      style={{
                        width: 18,
                        height: 18,
                        borderRadius: 999,
                        background: `${nodeColor}25`,
                        border: `1.5px solid ${nodeColor}`,
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        flexShrink: 0,
                      }}
                    >
                      {s.status === "COMPLETED" ? (
                        <CheckCircle2 size={11} color={nodeColor} />
                      ) : s.status === "FAILED" ? (
                        <XCircle size={11} color={nodeColor} />
                      ) : s.status === "RUNNING" ? (
                        <RefreshCw size={10} color={nodeColor} className="spin" />
                      ) : s.status === "HEALING" ? (
                        <Sparkles size={10} color={nodeColor} />
                      ) : (
                        <span style={{ width: 6, height: 6, borderRadius: 999, background: nodeColor }} />
                      )}
                    </div>
                    {!isLast && (
                      <div
                        style={{
                          width: 2,
                          flex: 1,
                          marginTop: 4,
                          marginBottom: -10,
                          background: s.status === "COMPLETED" ? "rgba(16,185,129,0.55)" : "rgba(100,116,139,0.28)",
                        }}
                      />
                    )}
                  </div>

                  {/* Stage Card */}
                  <div
                    data-testid={`autopilot-stage-${s.key}`}
                    style={{
                      ...darkCard,
                      flex: 1,
                      padding: "9px 12px",
                      borderColor:
                        s.status === "RUNNING"
                          ? "rgba(59,130,246,0.55)"
                          : s.status === "FAILED"
                          ? "rgba(248,113,113,0.50)"
                          : s.status === "NEEDS_HUMAN"
                          ? "rgba(251,191,36,0.50)"
                          : s.status === "HEALING"
                          ? "rgba(192,132,252,0.55)"
                          : "rgba(99,102,241,0.22)",
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => setExpanded(open ? null : s.key)}
                      style={{
                        width: "100%",
                        display: "flex",
                        alignItems: "center",
                        gap: 10,
                        background: "transparent",
                        border: "none",
                        padding: 0,
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <div
                        style={{
                          width: 30,
                          height: 30,
                          borderRadius: 8,
                          background: "rgba(30,41,82,0.9)",
                          border: "1px solid rgba(99,102,241,0.35)",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          flexShrink: 0,
                        }}
                      >
                        {stageIcon(s.key, i)}
                      </div>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 700, fontSize: 12.5, color: "#f8fafc" }}>
                          {i + 1}. {s.label}
                          {(s.heal_events || 0) > 0 && (
                            <span style={{ marginLeft: 6, fontSize: 10, fontWeight: 700, color: "#c084fc" }}>
                              <Sparkles size={10} style={{ verticalAlign: -1 }} /> {s.heal_events} heal
                            </span>
                          )}
                        </div>
                        {s.description && <div style={{ fontSize: 10.5, color: "#94a3b8", marginTop: 1 }}>{s.description}</div>}
                      </div>
                      {dur && (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 3, fontSize: 10.5, color: "#94a3b8", flexShrink: 0 }}>
                          <Clock size={10} color="#64748b" />
                          {dur}
                        </span>
                      )}
                      <AutopilotStatusPill status={s.status} />
                    </button>

                    {open && (
                      <div style={{ marginTop: 9, fontSize: 11, color: "#cbd5e1", borderTop: "1px solid rgba(99,102,241,0.18)", paddingTop: 8 }}>
                        {s.summary && (
                          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 6 }}>
                            {Object.entries(s.summary)
                              .filter(([, v]) => v !== null && typeof v !== "object")
                              .map(([k, v]) => (
                                <span
                                  key={k}
                                  style={{
                                    padding: "2px 8px",
                                    borderRadius: 999,
                                    background: "rgba(59,130,246,0.15)",
                                    border: "1px solid rgba(96,165,250,0.25)",
                                    color: "#cbd5e1",
                                  }}
                                >
                                  {k.replace(/_/g, " ")}: <b style={{ color: "#f8fafc" }}>{String(v)}</b>
                                </span>
                              ))}
                          </div>
                        )}
                        {s.fix_hint && s.status !== "COMPLETED" && (
                          <div style={{ color: "#fbbf24", marginBottom: 5 }}>
                            <b>Fix:</b> {s.fix_hint}
                          </div>
                        )}
                        <pre
                          style={{
                            margin: 0,
                            maxHeight: 170,
                            overflow: "auto",
                            background: "#050814",
                            color: "#cbd5e1",
                            border: "1px solid rgba(99,102,241,0.2)",
                            borderRadius: 7,
                            padding: "7px 9px",
                            fontSize: 10.5,
                            whiteSpace: "pre-wrap",
                          }}
                        >
                          {(s.logs || []).join("\n") || "No log lines yet."}
                        </pre>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Self-healing feed */}
          {healEvents.length > 0 && (
            <div style={{ ...darkCard, borderColor: "rgba(192,132,252,0.35)" }} data-testid="autopilot-healing">
              <div style={{ fontWeight: 700, fontSize: 11, textTransform: "uppercase", letterSpacing: 0.4, color: "#c084fc", marginBottom: 6 }}>
                <Sparkles size={12} style={{ verticalAlign: -2, marginRight: 4 }} />
                Self-healing events
              </div>
              {healEvents.map((e, idx) => (
                <div key={`${e.at}-${idx}`} style={{ fontSize: 11, padding: "5px 0", borderTop: idx ? "1px dashed rgba(148,163,184,0.22)" : "none" }}>
                  <b style={{ color: e.type === "SELF_HEALED" ? "#34d399" : e.type === "HEAL_REJECTED" || e.type === "HEAL_FAILED" ? "#f87171" : "#c084fc" }}>{e.type}</b>
                  {e.stage ? <span style={{ color: "#94a3b8" }}> · {e.stage}</span> : null}
                  {e.target ? <span style={{ color: "#94a3b8" }}> · {e.target}</span> : null}
                  <div style={{ color: "#cbd5e1", wordBreak: "break-word", marginTop: 1 }}>{e.message}</div>
                </div>
              ))}
            </div>
          )}

          {/* Bottom Tabbed Parity & Execution Logs */}
          {(run?.parity || consolidatedLogs.length > 0) && (
            <div style={{ display: "grid", gap: 8 }}>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <button
                  type="button"
                  onClick={() => setBottomTab("parity")}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 9,
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 6,
                    fontSize: 11.5,
                    fontWeight: 700,
                    color: bottomTab === "parity" ? "#ffffff" : "#94a3b8",
                    background:
                      bottomTab === "parity"
                        ? "linear-gradient(135deg, #2563eb, #6d28d9)"
                        : "rgba(19,26,51,0.85)",
                    border:
                      bottomTab === "parity"
                        ? "1px solid rgba(167,139,250,0.65)"
                        : "1px solid rgba(99,102,241,0.24)",
                  }}
                >
                  <Table2 size={13} />
                  <span>
                    Row-Count Parity{" "}
                    {run?.parity ? `(${run.parity.passed}/${run.parity.checked} Passed)` : ""}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => setBottomTab("logs")}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 9,
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 6,
                    fontSize: 11.5,
                    fontWeight: 700,
                    color: bottomTab === "logs" ? "#ffffff" : "#94a3b8",
                    background:
                      bottomTab === "logs"
                        ? "linear-gradient(135deg, #2563eb, #6d28d9)"
                        : "rgba(19,26,51,0.85)",
                    border:
                      bottomTab === "logs"
                        ? "1px solid rgba(167,139,250,0.65)"
                        : "1px solid rgba(99,102,241,0.24)",
                  }}
                >
                  <FileText size={13} />
                  <span>Execution Logs</span>
                </button>
              </div>

              {run?.parity && (
                <div
                  style={{ ...darkCard, display: bottomTab === "parity" ? "block" : "none", padding: "8px 10px" }}
                  data-testid="autopilot-parity"
                >
                  <div style={{ maxHeight: 230, overflow: "auto" }}>
                    <table style={{ width: "100%", fontSize: 11, borderCollapse: "collapse" }}>
                      <thead>
                        <tr style={{ textAlign: "left", color: "#94a3b8", fontSize: 10, letterSpacing: "0.04em" }}>
                          <th style={{ padding: "5px 4px" }}>OBJECT</th>
                          <th style={{ padding: "5px 4px" }}>LAYER</th>
                          <th style={{ padding: "5px 4px", textAlign: "right" }}>SOURCE</th>
                          <th style={{ padding: "5px 4px", textAlign: "right" }}>TARGET</th>
                          <th style={{ padding: "5px 4px", textAlign: "right" }}>STATUS</th>
                        </tr>
                      </thead>
                      <tbody>
                        {run.parity.tables.map((t) => (
                          <tr key={`${t.target_fqn}-${t.layer}`} style={{ borderTop: "1px solid rgba(148,163,184,0.14)" }}>
                            <td style={{ padding: "5px 4px", wordBreak: "break-all", color: "#e2e8f0" }}>{t.object}</td>
                            <td style={{ padding: "5px 4px" }}>
                              <span
                                style={{
                                  ...layerBadgeStyle(t.layer),
                                  fontSize: 9.5,
                                  fontWeight: 700,
                                  padding: "1px 7px",
                                  borderRadius: 6,
                                  display: "inline-block",
                                }}
                              >
                                {(t.layer || "").toUpperCase()}
                              </span>
                            </td>
                            <td style={{ padding: "5px 4px", textAlign: "right", color: "#cbd5e1" }}>{t.source_count ?? "—"}</td>
                            <td style={{ padding: "5px 4px", textAlign: "right", color: "#cbd5e1" }}>{t.target_count ?? "—"}</td>
                            <td style={{ padding: "5px 4px", textAlign: "right" }}>
                              {t.status === "PASSED" ? (
                                <span style={{ display: "inline-flex", alignItems: "center", gap: 4, color: "#34d399", fontWeight: 600 }}>
                                  <CheckCircle2 size={11} /> Matched
                                </span>
                              ) : (
                                <span style={{ display: "inline-flex", alignItems: "center", gap: 4, color: "#f87171", fontWeight: 600 }}>
                                  <XCircle size={11} /> Mismatch
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {bottomTab === "logs" && (
                <div style={darkCard}>
                  <pre
                    style={{
                      margin: 0,
                      maxHeight: 230,
                      overflow: "auto",
                      background: "#050814",
                      color: "#cbd5e1",
                      borderRadius: 8,
                      padding: "8px 10px",
                      fontSize: 10.5,
                      whiteSpace: "pre-wrap",
                    }}
                  >
                    {consolidatedLogs.join("\n") || "No execution logs yet."}
                  </pre>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
