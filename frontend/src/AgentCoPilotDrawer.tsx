import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  ArrowUp, Brain, Check, ChevronRight, CircleAlert, Cloud, Database, Download, ExternalLink, FileKey, Filter, Lock, Maximize2, Minimize2, Minus,
  Plug, Plus, Rocket, RotateCcw, Scale, Search, ShieldCheck, Sparkles, Square, Wrench, X, Zap,
} from "lucide-react";
import { api, downloadApi } from "./api";
import { isHostedDeployment } from "./SourcePreflightAgent";
import "./agent-copilot.css";

/* ------------------------------------------------------------------------------------------------
   Protocol (mirrors backend/app/services/agent_copilot.py)
   ------------------------------------------------------------------------------------------------ */
export type AgentStatus = "WAITING_USER_INPUT" | "WAITING_LOCAL_AGENT" | "RUNNING_STAGE" | "DIAGNOSING_ERROR" | "COMPLETED" | "FAILED";
type CardType = "choice" | "form" | "bundle_download" | "db_picker" | "progress" | "error_advisor" | "summary";
type Card = { id: string; type: CardType; payload: any; answered?: string };
type Tool = { id: string; label: string; icon: string; status: "running" | "done" | "failed" | "stopped"; seconds?: number; note?: string };
type Message = {
  id: string;
  role: "agent" | "user";
  text: string;
  card?: Card;
  tools?: Tool[];
  thought?: { seconds: number; summary: string; details: string[] };
};
type Field = {
  name: string;
  label: string;
  type: "text" | "password" | "number" | "select" | "file";
  required?: boolean;
  default?: string | number;
  placeholder?: string;
  help?: string;
  accept?: string;
  stored?: boolean;
  options?: { value: string; label: string }[];
  show_if?: Record<string, string[]>;
};
export type AgentView = {
  session_id: string;
  version: number;
  status: AgentStatus;
  status_label: string;
  stage: number;
  stages: string[];
  page: string;
  page_seq: number;
  pages: { seq: number; page: string; stage: number }[];
  project: { id: string; name: string } | null;
  catalog: string | null;
  messages: Message[];
  active_card: string | null;
  thinking: boolean;
  job: { name: string; label: string; started_at: string } | null;
  stopping: boolean;
  local_agent: { status: string } | null;
  quick_chips: string[];
  unchanged?: boolean;
};
export type AgentSync = { projectId: string | null; page: string; stage: number };

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Bumped by the Start AI Agent button. */
  startSignal: number;
  projectId: string;
  onSync: (sync: AgentSync) => void | Promise<void>;
  onRefresh: () => void;
  onStageChange: (stage: { stage: number; label: string; working: boolean } | null) => void;
};

const SESSION_KEY = "mf_agent_session";
const PAGE_STEP_MS = 1400;
const BACKTRACK = [
  { stage: "PROJECT", label: "1 · Projects", hint: "Choose another project" },
  { stage: "ENVIRONMENT", label: "2 · Environment Setup", hint: "Change the Databricks connection" },
  { stage: "SOURCE", label: "3 · Sources", hint: "Choose another source" },
  { stage: "DISCOVERY", label: "4 · Discovery", hint: "Read the source again and rebuild the plan" },
];
const ICONS: Record<string, typeof Zap> = {
  plug: Plug, search: Search, zap: Zap, shield: ShieldCheck, brain: Brain, rocket: Rocket, scale: Scale, filter: Filter,
  wrench: Wrench, download: Download,
};
const STATUS_TONE: Record<string, string> = {
  THINKING: "thinking", "EXECUTING TOOL": "executing", "WAITING FOR YOU": "waiting", DIAGNOSING: "diagnosing",
  COMPLETED: "completed", "NEEDS ATTENTION": "failed",
};

/* ------------------------------------------------------------------------------------------------
   Small pieces
   ------------------------------------------------------------------------------------------------ */

/** **bold** and line breaks only. Everything is rendered as text, never as HTML. */
function RichText({ text }: { text: string }) {
  return (
    <>
      {text.split("\n").map((line, i) => (
        <span key={i} className="acp-line">
          {line.split(/(\*\*[^*]+\*\*)/g).map((part, j) =>
            part.startsWith("**") && part.endsWith("**") ? <strong key={j}>{part.slice(2, -2)}</strong> : part,
          )}
        </span>
      ))}
    </>
  );
}

function Avatar({ tone, size = 38 }: { tone: string; size?: number }) {
  return (
    <span className={`acp-avatar tone-${tone}`} style={{ width: size, height: size }} aria-hidden="true">
      <span className="acp-avatar-ring" />
      <svg viewBox="0 0 36 36" fill="none">
        <path d="M18 5v4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        <circle cx="18" cy="4.5" r="1.8" fill="#67e8f9" />
        <rect x="8" y="9.5" width="20" height="16" rx="7.5" fill="#f8fafc" />
        <rect x="11" y="13" width="14" height="8.6" rx="4.3" fill="#0f172a" />
        <circle className="acp-eye" cx="15" cy="17.3" r="1.9" fill="#67e8f9" />
        <circle className="acp-eye" cx="21" cy="17.3" r="1.9" fill="#67e8f9" />
        <path d="M14 28.5c1.6 1.4 6.4 1.4 8 0" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
    </span>
  );
}

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  return `${m}m ${s}s`;
}

function Thought({ thought }: { thought: NonNullable<Message["thought"]> }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="acp-thought">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <ChevronRight size={13} className={open ? "is-open" : ""} />
        <span>{thought.seconds >= 0.1 ? `Thought for ${formatDuration(thought.seconds)}` : "Thought briefly"} · {thought.summary}</span>
      </button>
      {open && <ul>{thought.details.map((d, i) => <li key={i}>{d}</li>)}</ul>}
    </div>
  );
}

function ToolExecutionPill({ tool }: { tool: Tool }) {
  const started = useRef(performance.now());
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (tool.status !== "running") return;
    const timer = window.setInterval(() => setElapsed((performance.now() - started.current) / 1000), 100);
    return () => window.clearInterval(timer);
  }, [tool.status]);
  const Icon = ICONS[tool.icon] || Zap;
  const seconds = tool.status === "running" ? elapsed : tool.seconds;
  return (
    <div className={`acp-tool is-${tool.status}`} title={tool.note}>
      <Icon size={14} />
      <span className="acp-tool-label">{tool.label}{tool.status === "running" ? "…" : ""}</span>
      {seconds !== undefined && seconds > 0 && <span className="acp-tool-time">{formatDuration(seconds)}</span>}
      {tool.status === "done" && <Check size={14} aria-label="done" />}
      {tool.status === "failed" && <X size={14} aria-label="failed" />}
      {tool.status === "stopped" && <Square size={11} aria-label="stopped" />}
    </div>
  );
}

/* ------------------------------------------------------------------------------------------------
   Generative cards
   ------------------------------------------------------------------------------------------------ */
type CardProps = { card: Card; busy: boolean; error: string; onAnswer: (answer: Record<string, unknown>) => void };

function ProjectInputs({ card, busy, onAnswer }: Omit<CardProps, "error">) {
  const options: any[] = card.payload.options;
  const existing = options.find((o) => o.id === "existing");
  const create = options.find((o) => o.id === "create");
  const [mode, setMode] = useState<"" | "create" | "existing">(existing ? "" : "create");
  const [name, setName] = useState("");
  const [filter, setFilter] = useState("");
  const choices: { id: string; label: string }[] = (existing?.choices || []).filter((c: any) =>
    c.label.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <>
      <div className="acp-options">
        {options.map((o) => (
          <button key={o.id} type="button" disabled={busy} aria-pressed={mode === o.id} className={`acp-option ${mode === o.id ? "is-picked" : ""}`}
            onClick={() => setMode(o.id)}>
            {o.id === "create" ? <Plus size={15} /> : <Database size={15} />}
            <span><b>{o.label}</b>{o.hint && o.hint !== o.label && <small>{o.hint}</small>}</span>
          </button>
        ))}
      </div>
      {mode === "create" && (
        <form className="acp-inline" onSubmit={(e) => { e.preventDefault(); if (name.trim()) onAnswer({ option_id: "create", name: name.trim() }); }}>
          <input autoFocus aria-label={create.input.label} placeholder={create.input.placeholder} maxLength={200} value={name}
            onChange={(e) => setName(e.target.value)} data-testid="agent-project-name" />
          <button type="submit" className="acp-primary" disabled={busy || !name.trim()}>Create</button>
        </form>
      )}
      {mode === "existing" && (
        <>
          {existing.choices.length > 8 && (
            <input className="acp-search" aria-label="Find a project" placeholder="Find a project" value={filter} onChange={(e) => setFilter(e.target.value)} />
          )}
          <div className="acp-chips acp-scroll">
            {choices.map((c) => (
              <button key={c.id} type="button" className="acp-chip" disabled={busy} onClick={() => onAnswer({ option_id: "existing", choice_id: c.id })}>
                {c.label}
              </button>
            ))}
            {!choices.length && <span className="acp-muted">No project matches.</span>}
          </div>
        </>
      )}
    </>
  );
}

function ChoiceCard(props: CardProps) {
  const { card, busy, onAnswer } = props;
  const options: any[] = card.payload.options;
  if (options.some((o) => o.input || o.choices)) return <ProjectInputs card={card} busy={busy} onAnswer={onAnswer} />;
  const groups = [...new Set(options.map((o) => o.group || ""))];
  if (groups.length > 1) {
    return (
      <>
        {groups.map((g) => (
          <div key={g} className="acp-group">
            <h4>{g === "Cloud" ? <Cloud size={13} /> : <Database size={13} />}{g}</h4>
            <div className="acp-chips">
              {options.filter((o) => o.group === g).map((o) => (
                <button key={o.id} type="button" className="acp-chip" disabled={busy} onClick={() => onAnswer({ option_id: o.id })}>{o.label}</button>
              ))}
            </div>
          </div>
        ))}
      </>
    );
  }
  return (
    <div className="acp-options">
      {options.map((o, i) => (
        <button key={o.id} type="button" className={`acp-option ${i === 0 ? "is-first" : ""}`} disabled={busy} onClick={() => onAnswer({ option_id: o.id })}>
          <ChevronRight size={15} />
          <span><b>{o.label}</b>{o.hint && o.hint !== o.label && <small>{o.hint}</small>}</span>
        </button>
      ))}
    </div>
  );
}

function FormCard({ card, busy, error, onAnswer }: CardProps) {
  const { fields, submit, links, title, hint } = card.payload as { fields: Field[]; submit: string; links?: any[]; title?: string; hint?: string };
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.name, f.default === undefined ? "" : String(f.default)])));
  const [fileName, setFileName] = useState("");
  const [fileError, setFileError] = useState("");
  const set = (name: string, value: string) => setValues((v) => ({ ...v, [name]: value }));
  const visible = fields.filter((f) => Object.entries(f.show_if || {}).every(([k, allowed]) => allowed.includes(values[k])));
  const missing = visible.some((f) => f.required && !f.stored && !values[f.name]?.trim());

  async function pickFile(field: Field, file: File | undefined) {
    setFileError("");
    if (!file) return;
    if (file.size > 64_000) return setFileError("That file is too large to be a key.");
    set(field.name, await file.text());
    setFileName(file.name);
  }
  function send(e: FormEvent) {
    e.preventDefault();
    if (!missing && !busy) onAnswer({ values });
  }
  const problem = error || fileError || card.payload.error;
  return (
    <form className="acp-form" onSubmit={send} autoComplete="off">
      {title && <h4>{title}</h4>}
      {problem && (
        <div className="acp-problem" role="alert">
          <CircleAlert size={15} />
          <span>{problem}{!error && !fileError && hint && <small>{hint}</small>}</span>
        </div>
      )}
      {visible.map((f) => (
        <label key={f.name} className={f.type === "number" ? "is-narrow" : ""}>
          <span>{f.label}{!f.required && f.type !== "select" && <i> (optional)</i>}</span>
          {f.type === "select" ? (
            <select value={values[f.name]} disabled={busy} onChange={(e) => set(f.name, e.target.value)}>
              {f.options!.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          ) : f.type === "file" ? (
            <span className="acp-file">
              <FileKey size={15} />
              <span>{fileName || (f.stored ? "A key is saved. Choose a file to replace it." : "Choose a .json file")}</span>
              <input type="file" accept={f.accept} disabled={busy} onChange={(e) => pickFile(f, e.target.files?.[0])} />
            </span>
          ) : (
            <input type={f.type === "password" ? "password" : "text"} inputMode={f.type === "number" ? "numeric" : undefined}
              name={`agent-${f.name}`} autoComplete={f.type === "password" ? "new-password" : "off"} spellCheck={false}
              placeholder={f.placeholder} value={values[f.name]} disabled={busy} onChange={(e) => set(f.name, e.target.value)} />
          )}
          {f.help && <small>{f.help}</small>}
        </label>
      ))}
      {links && (
        <div className="acp-links">
          {links.map((l) => <a key={l.url} href={l.url} target="_blank" rel="noreferrer">{l.label}<ExternalLink size={12} /></a>)}
        </div>
      )}
      <div className="acp-actions">
        <button type="submit" className="acp-primary" disabled={busy || missing}><Lock size={13} />{submit}</button>
        {card.payload.cancel && (
          <button type="button" className="acp-secondary" disabled={busy} onClick={() => onAnswer({ cancel: true })}>{card.payload.cancel}</button>
        )}
      </div>
      <p className="acp-muted"><Lock size={11} /> Encrypted on the server. Never shown to the AI model or saved in this chat.</p>
    </form>
  );
}

function BundleCard({ card, busy, onAnswer }: CardProps) {
  const { url, filename, auto, steps, direct } = card.payload;
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [problem, setProblem] = useState("");
  const download = useCallback(async () => {
    setState("busy");
    setProblem("");
    try {
      await downloadApi(url, filename);
      setState("done");
    } catch (e: any) {
      setProblem(e.message || "The download failed");
      setState("error");
    }
  }, [url, filename]);
  useEffect(() => {
    // Every download creates a new pairing key and cancels the last one, so a page reload must not download again.
    const key = `mf_agent_bundle_${card.id}`;
    if (!auto || sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, "1");
    void download();
  }, [auto, card.id, download]);
  return (
    <div className="acp-bundle" data-testid="agent-bundle-card">
      <div className="acp-bundle-file">
        <Download size={17} />
        <span><b>{filename}</b>
          <small>{state === "busy" ? "Downloading…" : state === "done" ? "Downloaded" : state === "error" ? problem : "Ready"}</small></span>
        <button type="button" className="acp-secondary" disabled={state === "busy"} onClick={download}>{state === "idle" ? "Download" : "Download again"}</button>
      </div>
      <ol>{steps.map((s: string) => <li key={s}>{s}</li>)}</ol>
      <div className="acp-listening" role="status"><span className="acp-pulse" />Waiting for the migration agent to come online…</div>
      <p className="acp-muted">If you download it again, use the newest ZIP. The earlier one stops working.</p>
      {direct && (
        <button type="button" className="acp-secondary" disabled={busy} onClick={() => onAnswer({ option_id: "direct" })}>
          Studio runs on this computer: connect without the agent
        </button>
      )}
    </div>
  );
}

function PickerCard({ card, busy, onAnswer }: CardProps) {
  const { targets, multiple, noun, error, edit } = card.payload as { targets: any[]; multiple: boolean; noun: string; error?: string; edit?: boolean };
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const shown = targets.filter((t) => t.label.toLowerCase().includes(filter.trim().toLowerCase()));
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <>
      {error && <div className="acp-problem" role="alert"><CircleAlert size={15} /><span>{error}</span></div>}
      {targets.length > 12 && <input className="acp-search" aria-label={`Find a ${noun}`} placeholder={`Find a ${noun}`} value={filter} onChange={(e) => setFilter(e.target.value)} />}
      <div className="acp-chips acp-scroll" data-testid="agent-db-picker">
        {shown.map((t) => (
          <button key={t.id} type="button" disabled={busy} aria-pressed={multiple ? picked.includes(t.id) : undefined}
            className={`acp-chip ${picked.includes(t.id) ? "is-picked" : ""}`}
            onClick={() => (multiple ? toggle(t.id) : onAnswer({ option_id: t.id }))}>
            {multiple && picked.includes(t.id) ? <Check size={13} /> : <Database size={13} />}
            {t.label}
            {typeof t.count === "number" && <em>{t.count} table{t.count === 1 ? "" : "s"}</em>}
          </button>
        ))}
        {!shown.length && <span className="acp-muted">No {noun} matches.</span>}
      </div>
      <div className="acp-actions">
        {multiple && <button type="button" className="acp-primary" disabled={busy || !picked.length} onClick={() => onAnswer({ option_ids: picked })}>Use {picked.length || ""} selected</button>}
        {edit && <button type="button" className="acp-secondary" disabled={busy} onClick={() => onAnswer({ option_id: "edit" })}>Edit the connection</button>}
      </div>
    </>
  );
}

function ProgressCard({ card }: { card: Card }) {
  return (
    <ul className="acp-checks">
      {card.payload.checks.map((c: any) => (
        <li key={c.title} className={c.status === "PASS" ? "is-pass" : c.status === "FAIL" ? "is-fail" : ""}>
          {c.status === "PASS" ? <Check size={14} /> : c.status === "FAIL" ? <X size={14} /> : <Minus size={14} />}
          <span><b>{c.title}</b>{c.detail && <small>{c.detail}</small>}</span>
        </li>
      ))}
    </ul>
  );
}

function ErrorAdvisorCard({ card, busy, onAnswer }: CardProps) {
  const p = card.payload;
  const answered = Boolean(card.answered);
  return (
    <div className="acp-error" data-testid="agent-error-card">
      <h4><CircleAlert size={15} />{p.title}</h4>
      {!answered && (
        <>
          <p>{p.what_happened}</p>
          {p.failed_target && <p className="acp-muted">Failed object: <code>{p.failed_target}</code></p>}
          <h5>How to fix it</h5>
          <ol>{p.steps.map((s: string, i: number) => <li key={i}>{s}</li>)}</ol>
        </>
      )}
      {(p.technical || p.sql) && (
        <details>
          <summary>Technical details</summary>
          {p.technical && <pre>{p.technical}</pre>}
          {p.sql && <pre>{p.sql}</pre>}
        </details>
      )}
      {!answered && (
        <div className="acp-actions">
          {p.actions.map((a: any) => (
            <button key={a.id} type="button" className={a.primary ? "acp-primary" : "acp-secondary"} disabled={busy} onClick={() => onAnswer({ option_id: a.id })}>{a.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

function SummaryCard({ card, busy, onAnswer }: CardProps) {
  const p = card.payload;
  const facts: [string, ReactNode][] = [
    ["Target catalog", <code key="c">{p.catalog}</code>],
    ["Tables migrated", p.tables ?? "–"],
    ["Rows loaded", typeof p.rows === "number" ? p.rows.toLocaleString() : "–"],
    ["Objects deployed", p.objects ?? "–"],
    ["Row-count parity", <span key="p" className="acp-ok"><Check size={13} />{p.parity.passed}/{p.parity.checked} passed</span>],
  ];
  return (
    <div className="acp-summary" data-testid="agent-summary-card">
      <dl>{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {p.not_selected > 0 && <p className="acp-muted">{p.not_selected} object(s) were outside your selection.</p>}
      {p.left_out.length > 0 && (
        <details>
          <summary>{p.left_out.length} object(s) left out because they couldn't be traced to the source</summary>
          <ul>{p.left_out.map((x: string) => <li key={x}><code>{x}</code></li>)}</ul>
        </details>
      )}
      {!card.answered && (
        <div className="acp-actions">
          {p.actions.map((a: any) => (
            <button key={a.id} type="button" className={a.primary ? "acp-primary" : "acp-secondary"} disabled={busy} onClick={() => onAnswer({ option_id: a.id })}>{a.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

function AgentCard(props: CardProps & { active: boolean }) {
  const { card, active, error } = props;
  // An answered question folds away: the user's reply right below it says what was chosen.
  if (!active && !["progress", "summary", "error_advisor"].includes(card.type)) {
    return card.type === "bundle_download" && card.answered === "online"
      ? <div className="acp-card"><div className="acp-listening is-online"><span className="acp-pulse" />Migration agent online</div></div>
      : null;
  }
  const readOnly = !active && !card.answered ? { ...card, answered: "closed" } : card;
  return (
    <div className={`acp-card type-${card.type} ${active ? "is-active" : ""}`} data-testid={`agent-card-${card.type}`}>
      {card.type === "choice" && <ChoiceCard {...props} />}
      {card.type === "form" && <FormCard {...props} />}
      {card.type === "bundle_download" && <BundleCard {...props} />}
      {card.type === "db_picker" && <PickerCard {...props} />}
      {card.type === "progress" && <ProgressCard card={card} />}
      {card.type === "error_advisor" && <ErrorAdvisorCard {...props} card={readOnly} />}
      {card.type === "summary" && <SummaryCard {...props} card={readOnly} />}
      {error && card.type !== "form" && <div className="acp-problem" role="alert"><CircleAlert size={15} /><span>{error}</span></div>}
    </div>
  );
}

/* ------------------------------------------------------------------------------------------------
   Drawer
   ------------------------------------------------------------------------------------------------ */
export default function AgentCoPilotDrawer({ open, onOpenChange, startSignal, projectId, onSync, onRefresh, onStageChange }: Props) {
  const [view, setView] = useState<AgentView | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState("");
  const [cardError, setCardError] = useState("");
  const [sending, setSending] = useState(false);
  const [draft, setDraft] = useState("");
  const [menu, setMenu] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const viewRef = useRef<AgentView | null>(null);
  const shownPage = useRef(0);
  const panelRef = useRef<HTMLElement>(null);
  const streamRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const atBottom = useRef(true);
  const callbacks = useRef({ onSync, onRefresh, onStageChange });
  callbacks.current = { onSync, onRefresh, onStageChange };

  const accept = useCallback((next: AgentView) => {
    const current = viewRef.current;
    if (next.unchanged) {
      // Only the clock-driven fields can differ when the conversation has not changed.
      if (current?.session_id !== next.session_id) return;
      next = { ...current, status_label: next.status_label, thinking: next.thinking, local_agent: next.local_agent };
    } else if (current?.session_id === next.session_id && next.version < current.version) {
      return; // an older response that arrived late
    }
    if (current?.session_id !== next.session_id) shownPage.current = next.page_seq - 1;
    viewRef.current = next;
    setView(next);
    setFailure("");
    localStorage.setItem(SESSION_KEY, next.session_id);
  }, []);

  const forget = useCallback(() => {
    localStorage.removeItem(SESSION_KEY);
    viewRef.current = null;
    setView(null);
  }, []);

  const start = useCallback(async (fresh: boolean) => {
    setLoading(true);
    setFailure("");
    setCardError("");
    try {
      const next = await api<AgentView>("/agent/sessions/start", {
        method: "POST", body: JSON.stringify({ fresh, client_hosted: isHostedDeployment() }),
      });
      accept(next);
      // Resuming: go straight to the page the conversation is on.
      shownPage.current = next.page_seq;
      void callbacks.current.onSync({ projectId: next.project?.id ?? null, page: next.page, stage: next.stage });
    } catch (e: any) {
      setFailure(e.message || "I couldn't start");
    } finally {
      setLoading(false);
    }
  }, [accept]);

  useEffect(() => {
    if (startSignal > 0) void start(false);
  }, [startSignal, start]);

  // After a browser refresh: reattach to the running conversation without moving the user's page.
  useEffect(() => {
    if (viewRef.current) return;
    let cancelled = false;
    (async () => {
      const stored = localStorage.getItem(SESSION_KEY);
      try {
        const found = stored
          ? await api<AgentView>(`/agent/sessions/${stored}`, { quiet: true })
          : projectId ? (await api<{ session: AgentView | null }>(`/projects/${projectId}/agent/latest`, { quiet: true })).session : null;
        if (found && !cancelled && !viewRef.current) {
          accept(found);
          shownPage.current = found.page_seq;
        }
      } catch {
        if (stored) localStorage.removeItem(SESSION_KEY);
      }
    })();
    return () => { cancelled = true; };
  }, [projectId, accept]);

  // Live updates. Polls quickly only while something is happening.
  const sessionId = view?.session_id;
  const active = Boolean(view?.job || view?.thinking);
  const delay = active ? 900 : view?.status === "WAITING_LOCAL_AGENT" ? 2500 : 8000;
  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;
    let timer = 0;
    let misses = 0;
    const poll = async () => {
      try {
        const current = viewRef.current;
        const next = await api<AgentView>(`/agent/sessions/${sessionId}?since=${current?.version ?? -1}`, { quiet: true });
        if (cancelled) return;
        misses = 0;
        accept(next);
      } catch (e: any) {
        if (cancelled) return;
        if (/session not found/i.test(e.message || "")) return forget();
        if (++misses >= 3) setFailure("I can't reach the Studio server. I'll keep trying.");
      }
      if (!cancelled) timer = window.setTimeout(poll, misses ? 4000 : delay);
    };
    timer = window.setTimeout(poll, delay);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [sessionId, delay, accept, forget]);

  // Background page sync: walk through every page the agent passed, so short stages stay visible too.
  const pageSeq = view?.page_seq;
  useEffect(() => {
    let timer = 0;
    const walk = () => {
      const current = viewRef.current;
      const next = current?.pages.find((p) => p.seq > shownPage.current);
      if (!current || !next) return;
      shownPage.current = next.seq;
      void callbacks.current.onSync({ projectId: current.project?.id ?? null, page: next.page, stage: next.stage });
      timer = window.setTimeout(walk, PAGE_STEP_MS);
    };
    walk();
    return () => window.clearTimeout(timer);
  }, [pageSeq, sessionId]);

  const finishedTools = useMemo(() => (view?.messages || []).flatMap((m) => m.tools || []).filter((t) => t.status === "done").length, [view]);
  useEffect(() => {
    if (finishedTools) callbacks.current.onRefresh();
  }, [finishedTools, view?.status]);

  const stage = view?.stage;
  const working = Boolean(view?.job);
  useEffect(() => {
    callbacks.current.onStageChange(stage && view ? { stage, label: view.stages[stage - 1], working } : null);
  }, [stage, working, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Follow the conversation unless the user scrolled up to read.
  useLayoutEffect(() => {
    const box = streamRef.current;
    if (box && open && atBottom.current) box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
  }, [view, open, loading]);
  useEffect(() => {
    if (open) inputRef.current?.focus({ preventScroll: true });
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (panelRef.current?.contains(target)) return;
      if (target.closest('[data-testid="agent-copilot-start"], [data-testid="agent-copilot-toggle"]')) return;
      onOpenChange(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, onOpenChange]);
  useLayoutEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 140)}px`;
  }, [draft, open]);

  async function post(path: string, body: unknown, onError: (message: string) => void) {
    if (!sessionId) return false;
    setSending(true);
    atBottom.current = true;
    try {
      accept(await api<AgentView>(`/agent/sessions/${sessionId}/${path}`, { method: "POST", body: JSON.stringify(body) }));
      return true;
    } catch (e: any) {
      onError(e.message || "That didn't work. Try again.");
      return false;
    } finally {
      setSending(false);
    }
  }
  function answer(card: Card, value: Record<string, unknown>) {
    setCardError("");
    void post("respond", { card_id: card.id, answer: value }, setCardError);
  }
  async function send(text: string) {
    const message = text.trim();
    if (!message || sending) return;
    setCardError("");
    if (await post("respond", { message }, setFailure)) setDraft("");
  }

  const tone = STATUS_TONE[view?.status_label || ""] || "waiting";
  const showsWork = loading || Boolean(view?.thinking || (view?.job && !view.messages.some((m) => m.tools?.some((t) => t.status === "running"))));

  if (!open) {
    if (!view) return null;
    return (
      <button type="button" className={`acp-pill tone-${tone}`} data-testid="agent-copilot-toggle" onClick={() => onOpenChange(true)}
        aria-label={`Open Migration Co-Pilot. Status: ${view.status_label.toLowerCase()}`}>
        <Avatar tone={tone} size={34} />
        <span><b>Migration Co-Pilot</b><small>{view.status_label.toLowerCase()}</small></span>
      </button>
    );
  }

  return (
    <>
      {expanded && <div className="acp-backdrop" aria-hidden="true" onClick={() => setExpanded(false)} />}
      <aside ref={panelRef} className={`acp-panel${expanded ? " is-expanded" : ""}`} data-testid="agent-copilot-drawer" aria-label="Migration Co-Pilot">
        <div className="acp-head">
          <Avatar tone={tone} />
          <div className="acp-title">
            <h3>Migration Co-Pilot</h3>
            <span className={`acp-status tone-${tone}`} data-testid="agent-status" role="status">{view?.stopping ? "PAUSING" : view?.status_label || "STARTING"}</span>
          </div>
          <button
            type="button"
            className="acp-icon acp-close-btn"
            title={expanded ? "Dock to side panel" : "Expand to center"}
            aria-label={expanded ? "Dock to side panel" : "Expand to center"}
            onClick={() => setExpanded((e) => !e)}
          >
            {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
          </button>
          <button type="button" className="acp-icon acp-close-btn" title="Minimize Co-Pilot" aria-label="Minimize" onClick={() => { setExpanded(false); onOpenChange(false); }}><X size={16} /></button>
        </div>

      {view && (
        <div className="acp-context">
          <span title={view.project?.name}>Project: <b>{view.project?.name || "not chosen"}</b></span>
          <span title={view.catalog || undefined}>Catalog: <b>{view.catalog || "not set"}</b></span>
          <div className="acp-back" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setMenu(false); }}>
            <button type="button" aria-expanded={menu} data-testid="agent-backtrack" onClick={() => setMenu((m) => !m)}>Backtrack <RotateCcw size={12} /></button>
            {menu && (
              <div className="acp-menu">
                {BACKTRACK.map((b, i) => (
                  <button key={b.stage} type="button" disabled={sending || (i > 0 && !view.project)} onClick={() => {
                    setMenu(false);
                    void post("backtrack", { stage: b.stage }, setFailure);
                  }}><b>{b.label}</b><small>{b.hint}</small></button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {view && (
        <ol className="acp-steps" aria-label={`Stage ${view.stage} of 9: ${view.stages[view.stage - 1]}`}>
          {view.stages.map((label, i) => {
            const done = i + 1 < view.stage || view.status === "COMPLETED";
            return <li key={label} title={`${i + 1}. ${label}`} className={done ? "is-done" : i + 1 === view.stage ? "is-now" : ""}>{done ? <Check size={11} /> : i + 1}</li>;
          })}
          <li className="acp-steps-label">{view.stages[view.stage - 1]}</li>
        </ol>
      )}

      <div className="acp-stream" ref={streamRef} role="log" aria-live="polite"
        onScroll={(e) => { const b = e.currentTarget; atBottom.current = b.scrollHeight - b.scrollTop - b.clientHeight < 80; }}>
        {view?.messages.map((m) => (
          <div key={m.id} className={`acp-msg from-${m.role}`}>
            {m.thought && <Thought thought={m.thought} />}
            {m.text && <div className="acp-bubble"><RichText text={m.text} /></div>}
            {m.tools?.map((t) => <ToolExecutionPill key={t.id} tool={t} />)}
            {m.card && (
              <AgentCard card={m.card} active={m.card.id === view.active_card} busy={sending} onAnswer={(v) => answer(m.card!, v)}
                error={m.card.id === view.active_card ? cardError : ""} />
            )}
          </div>
        ))}
        {showsWork && (
          <div className="acp-thinking" aria-label="Working">
            <span /><span /><span />
            <em>{view?.job?.label ? `${view.job.label}…` : "Thinking…"}</em>
          </div>
        )}
        {failure && (
          <div className="acp-problem" role="alert">
            <CircleAlert size={15} /><span>{failure}</span>
            {!view && <button type="button" className="acp-secondary" onClick={() => void start(false)}>Try again</button>}
          </div>
        )}
      </div>

      <div className="acp-composer">
        {view && (
          <div className="acp-quick">
            <button type="button" className="acp-new-conv" title="Start a new conversation" aria-label="Start a new conversation"
              disabled={loading || Boolean(view?.job)} onClick={() => void start(true)}><Plus size={12} />Start New Conversation</button>
            {view.quick_chips.map((c) => <button key={c} type="button" disabled={sending || view.thinking} onClick={() => void send(c)}><Sparkles size={11} />{c}</button>)}
          </div>
        )}
        <form onSubmit={(e) => { e.preventDefault(); void send(draft); }}>
          <textarea ref={inputRef} rows={1} maxLength={2000} value={draft} disabled={!view} aria-label="Message the agent"
            placeholder="Tell the agent what to do (e.g., 'Only migrate customers and orders')..."
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(draft); } }} />
          {view?.job && !draft.trim() ? (
            <button type="button" className="acp-send is-stop" data-testid="agent-stop" aria-label="Pause the agent" title="Pause the agent"
              disabled={sending || view.stopping} onClick={() => void post("respond", { stop: true }, setFailure)}><Square size={14} /></button>
          ) : (
            <button type="submit" className="acp-send" data-testid="agent-send" aria-label="Send" disabled={sending || !draft.trim()}><ArrowUp size={17} /></button>
          )}
        </form>
      </div>
    </aside>
    </>
  );
}
