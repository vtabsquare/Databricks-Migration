import { existsSync, readFileSync } from "node:fs";

const at = (p) => new URL(p, import.meta.url);
const read = (p) => readFileSync(at(p), "utf8").replace(/\r\n/g, "\n");
const app = read("../src/App.tsx");
const drawer = read("../src/AgentCoPilotDrawer.tsx");
const styles = read("../src/agent-copilot.css");
const globalStyles = read("../src/styles.css");
const preflight = read("../src/SourcePreflightAgent.tsx");
let checks = 0;
const check = (ok, message) => {
  checks += 1;
  if (!ok) throw new Error(`Co-Pilot UI contract: ${message}`);
};
const has = (source, needle) => check(source.includes(needle), `missing ${needle}`);

// Stage 1 entry point, mounted once for every page.
["Start AI Agent", 'data-testid="agent-copilot-start"', "<AgentCoPilotDrawer", "AI Agent is working on Stage", "handleAgentSync", "New Project"]
  .forEach((n) => has(app, n));
check(app.indexOf('data-testid="agent-copilot-start"') > app.indexOf('className="projects-header"'), "the start button belongs in the Projects header");

// The old batch Autopilot UI is gone.
check(!existsSync(at("../src/AutopilotDrawer.tsx")), "AutopilotDrawer.tsx must be removed");
["autopilot-start", "autopilot-reopen", "AutopilotDrawer", "runAutopilot", "/autopilot/start"].forEach((n) =>
  check(!app.includes(n) && !globalStyles.includes(n), `${n} must be removed`));

// Panel: session API, statuses, cards, controls.
["/agent/sessions/start", "/agent/latest", "?since=", '"respond"', '"backtrack"', 'data-testid="agent-copilot-toggle"', 'data-testid="agent-copilot-drawer"',
  'data-testid="agent-stop"', 'data-testid="agent-send"', 'data-testid="agent-backtrack"', "Migration Co-Pilot",
  "Tell the agent what to do (e.g., 'Only migrate customers and orders')...", "Thought for", "quick_chips", "BACKTRACK"].forEach((n) => has(drawer, n));
["THINKING", "EXECUTING TOOL", "WAITING FOR YOU", "DIAGNOSING", "COMPLETED"].forEach((n) => has(drawer, n));
["choice", "form", "bundle_download", "db_picker", "progress", "error_advisor", "summary"].forEach((n) => has(drawer, `card.type === "${n}"`));
check(/"PROJECT"[\s\S]*"ENVIRONMENT"[\s\S]*"SOURCE"[\s\S]*"DISCOVERY"/.test(drawer), "backtrack targets");
check(!/stage: "(PROD|UAT|TEST)"/.test(drawer), "no promotion control in the panel");

// Secrets: masked, never written to browser storage, never rendered as HTML.
has(drawer, 'type={f.type === "password" ? "password" : "text"}');
check(!/(local|session)Storage\.setItem\([^)]*(values|token|password)/i.test(drawer), "form values must not reach browser storage");
check(!drawer.includes("dangerouslySetInnerHTML") && !/console\.(log|info|debug)/.test(drawer), "no raw HTML or logging in the panel");
// Each download replaces the pairing key, so it may start by itself only once per card.
has(drawer, "sessionStorage.getItem(key)");

// Docked width and both themes.
const width = Number(styles.match(/--acp-width: (\d+)px/)?.[1]);
check(width >= 460 && width <= 500, "the panel is 460-500px wide");
[':root[data-theme="dark"]', "backdrop-filter", "prefers-reduced-motion"].forEach((n) => has(styles, n));

// Manual source setup keeps working without the agent.
["available_schemas", "available_warehouses", "available_prefixes"].forEach((n) => has(preflight, n));
has(app, "withRestAutoPort");

console.log(`agent co-pilot frontend contract passed (${checks} checks)`);
