import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
const app = read("../src/App.tsx");
const drawer = read("../src/AutopilotDrawer.tsx");
const preflight = read("../src/SourcePreflightAgent.tsx");

const checks = [
  // Part 1: 1-click action beside "+ Add Source", only once 4/4 PASS.
  [app, 'data-testid="autopilot-start"'],
  [app, "Save &amp; Run Full Autopilot (DEV)"],
  [app, "!editingSource && preflightGate.allPass && ("],
  [app, "/autopilot/start"],
  [app, 'environment: "DEV", auto_approve_dev: true'],
  [app, "<AutopilotDrawer"],
  // Live progress drawer: all six stages, status pills, healing feed, resume.
  ...["Discover", "Medallion AI", "Auto-Approve DEV", "Provision", "Deploy", "Row-Count Validation"].map((s) => [drawer, `"${s}"`]),
  ...["PENDING", "RUNNING", "HEALING", "COMPLETED", "FAILED", "NEEDS_HUMAN"].map((s) => [drawer, `${s}: {`]),
  [drawer, "/autopilot/${runId}/resume"],
  [drawer, 'data-testid="autopilot-resume"'],
  [drawer, "Resume Autopilot"],
  [drawer, 'data-testid="autopilot-healing"'],
  [drawer, 'data-testid="autopilot-parity"'],
  [drawer, "PROD is never auto-approved"],
  // Part 3: cloud auto-discovery chips.
  [preflight, "available_schemas"],
  [preflight, "available_warehouses"],
  [preflight, "available_prefixes"],
  [app, "withRestAutoPort"],
];
for (const [source, needle] of checks) {
  if (!source.includes(needle)) throw new Error(`Missing autopilot UI contract: ${needle}`);
}
console.log(`autopilot frontend contract passed (${checks.length} checks)`);
