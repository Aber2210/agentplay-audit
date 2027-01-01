/**
 * Shared event/tree signal vocabulary and formatting basics for the Session
 * Explorer model segments. Pure TypeScript with no dependency on sibling model
 * modules, keeping the split dependency graph acyclic.
 */
import type { FileOp, SessionMap, SessionMapEvent } from './schema';

// --- signal vocabulary ---------------------------------

export type ErrorSource = 'tool' | 'mcp' | 'llm' | 'hook' | 'orchestration';
export const ERROR_SOURCES: ErrorSource[] = [
  'tool',
  'mcp',
  'llm',
  'hook',
  'orchestration',
];
export const ERROR_SOURCE_LABEL: Record<ErrorSource, string> = {
  tool: 'Tool call',
  mcp: 'MCP',
  llm: 'LLM / API',
  hook: 'Hook',
  orchestration: 'Agent orchestration',
};
export const ERROR_CLASS_LABEL: Record<string, string> = {
  exit_code: 'non-zero exit',
  timeout: 'timeout',
  not_found: 'not found',
  validation: 'invalid input',
  permission_denied: 'permission denied',
  blocked: 'blocked',
  stale_file: 'stale file',
  model_unavailable: 'model unavailable',
  rate_limit: 'rate limited',
  api_error: 'API error',
  interrupted: 'interrupted by user',
  no_result: 'no result (killed)',
  truncated: 'result past cut (unknown)',
  spend_limit: 'spend limit hit',
  usage_limit: 'usage limit hit',
  server_error: 'server error',
  overloaded: 'overloaded',
  auth: 'auth failed',
  bad_request: 'bad request',
  refusal_fallback: 'refusal, model fallback',
  hook_blocking: 'hook blocked',
  hook_error: 'hook failed',
  subagent_failed: 'subagent failed',
  subagent_killed: 'subagent killed',
  other: 'other error',
};
export const DELAY_CAUSE_LABEL: Record<string, string> = {
  tool: 'slow tool call',
  subagent: 'slow subagent',
  llm: 'slow LLM response',
  stall: 'stall (no activity)',
};
/** Output kinds. Each is a confirmed annotation the CLI
 * emits next to the tool call that produced it, so none counts as a call. */
export const OUTPUT_KINDS = new Set([
  'commit',
  'pr_merge',
  'pr_close',
  'pr_comment',
  'ticket',
  'artifact',
  'skill_write',
]);

/** Kinds that are not tool calls (contract: `calls` excludes these). */
export const NON_CALL = new Set([
  'llm',
  'user',
  'compaction',
  'error',
  'delay',
  'model_switch',
  ...OUTPUT_KINDS,
]);

/** An output of the session: an output kind, or a confirmed PR
 * creation (recorded on the creating tool call's `vcs`). */
export const isOutputEvent = (e: SessionMapEvent): boolean =>
  OUTPUT_KINDS.has(e.kind) || e.vcs?.action === 'pr_create';

export type OutputBucket = 'github' | 'tickets' | 'artifacts' | 'skills';
export const OUTPUT_BUCKET_LABEL: Record<OutputBucket, string> = {
  github: 'GitHub',
  tickets: 'tickets',
  artifacts: 'artifacts',
  skills: 'skills written',
};

/** Where an output event sits on the map: bucket, stable node id and label.
 * Every event on the same PR (opened, commented, merged, closed) lands on
 * one `pr:` node so the PR reads as one thing that happened to it. */
export function outputNodeOf(
  e: SessionMapEvent,
  i: number
): { bucket: OutputBucket; id: string; name: string } | null {
  const prNum = e.number ?? e.vcs?.number;
  const prRepo = e.repo ?? e.vcs?.repo ?? '';
  if (
    e.kind === 'pr_merge' ||
    e.kind === 'pr_close' ||
    e.kind === 'pr_comment' ||
    e.vcs?.action === 'pr_create'
  ) {
    const key = prNum != null ? `${prRepo}#${prNum}` : `seq${i}`;
    return {
      bucket: 'github',
      id: `pr:${key}`,
      name: prNum != null ? `PR #${prNum}` : 'pull request',
    };
  }
  switch (e.kind) {
    case 'commit':
      return {
        bucket: 'github',
        id: `commit:${e.sha ?? `seq${i}`}`,
        name: e.sha ? `commit ${e.sha.slice(0, 7)}` : 'commit',
      };
    case 'ticket':
      return {
        bucket: 'tickets',
        id: `ticket:${e.id ?? `seq${i}`}`,
        name: e.id ?? `${e.tracker ?? 'ticket'} ${e.action ?? ''}`.trim(),
      };
    case 'artifact':
      return {
        bucket: 'artifacts',
        id: `artifact:${e.title ?? `seq${i}`}`,
        name: e.title ?? 'artifact',
      };
    case 'skill_write':
      return {
        bucket: 'skills',
        id: `skillw:${e.name ?? `seq${i}`}`,
        name: e.name ?? 'skill',
      };
    default:
      return null;
  }
}

export const isErrorSource = (v: unknown): v is ErrorSource =>
  typeof v === 'string' && (ERROR_SOURCES as string[]).includes(v);

/** Error source per contract: `error.source`; else `mcp` for MCP events,
 * `orchestration` for subagent events, `tool` otherwise. */
export function errSource(e: SessionMapEvent): ErrorSource {
  if (e.kind === 'error') return isErrorSource(e.source) ? e.source : 'tool';
  if (e.kind === 'mcp') return 'mcp';
  if (e.kind === 'subagent') return 'orchestration';
  return 'tool';
}

export const errClassOf = (e: SessionMapEvent): string => e.errClass || 'other';
export const errClassLabel = (cls: string): string =>
  ERROR_CLASS_LABEL[cls] ?? cls;

/** "PostToolUse:Bash hook error" or "Stop hook blocked" for a failed hook, so a
 * row names the hook instead of "error". Undefined for any other event. */
export const hookErrorTitle = (e: SessionMapEvent): string | undefined => {
  if (e.source !== 'hook') return undefined;
  const verdict = e.errClass === 'hook_blocking' ? 'blocked' : 'error';
  return `${e.hook ? `${e.hook} hook` : 'Hook'} ${verdict}`;
};

/** Context sent with one LLM request: fresh + cache write + cache read. */
export const ctxOf = (e: SessionMapEvent): number =>
  (e.in ?? 0) + (e.cw ?? 0) + (e.cr ?? 0);

/** `targets[].op` / `files[].op` glyph and past-tense label. */
export const OP_GLYPH: Record<FileOp, string> = {
  create: '+',
  modify: '~',
  delete: '−',
  'rename-from': '→',
  'rename-to': '→',
};
export const OP_LABEL: Record<FileOp, string> = {
  create: 'created',
  modify: 'modified',
  delete: 'deleted',
  'rename-from': 'renamed from',
  'rename-to': 'renamed to',
};

/** `session.outcome` / `agents[].outcome`: closed 7-way vocabulary. */
export type SessionOutcome =
  | 'pr_created'
  | 'verified'
  | 'completed'
  | 'blocked'
  | 'unresolved_errors'
  | 'interrupted'
  | 'incomplete';

/** `events[].vcs.action`: open vocabulary (git subcommand, or
 * `<noun>_<verb>` for gh/glab); the three PR-creation states are closed. */
const VCS_ACTION_LABEL: Record<string, string> = {
  pr_create: 'opened a pull request',
  pr_create_attempt: 'tried to open a pull request',
  pr_create_failed: 'failed to open a pull request',
  pr_merge: 'merged',
  pr_view: 'viewed',
  pr_checks: 'checked CI status',
  commit: 'committed',
  push: 'pushed',
  pull: 'pulled',
  fetch: 'fetched',
  checkout: 'checked out a branch',
  branch: 'branched',
  merge: 'merged',
  rebase: 'rebased',
  status: 'checked status',
  diff: 'diffed',
  log: 'read the log',
  add: 'staged files',
  reset: 'reset',
  tag: 'tagged',
  clone: 'cloned',
  worktree: 'used a worktree',
  api: 'called the API',
  api_graphql: 'called the GraphQL API',
};
export const vcsActionLabel = (action: string): string =>
  VCS_ACTION_LABEL[action] ?? action.replace(/_/g, ' ');

export function subagentOrdinal(map: SessionMap): Map<string, number> {
  const out = new Map<string, number>();
  let k = 0;
  for (const a of map.agents) if (a.id !== 'main') out.set(a.id, ++k);
  return out;
}

export function agentLabel(
  map: SessionMap,
  agentId: string,
  ordinals: Map<string, number> = subagentOrdinal(map)
): string {
  if (agentId === 'main') return 'Main agent';
  const a = map.agents.find((x) => x.id === agentId);
  const k = ordinals.get(agentId);
  const type = a?.subagentType || 'subagent';
  return k ? `Sub ${k}: ${type}` : type;
}

/** Unambiguous MCP tool node id (`/` inside server or tool percent-encoded). */
export const mcpToolNodeId = (server: string | null | undefined, tool: string | null | undefined): string =>
  `mcp:${encodeURIComponent(server ?? '')}/${encodeURIComponent(tool ?? '')}`;

// --- formatting -------------------------------------------------------------

export const fmtTok = (n: number): string =>
  n >= 1e9
    ? `${(n / 1e9).toFixed(1)}B`
    : n >= 1e6
      ? `${(n / 1e6).toFixed(1)}M`
      : n >= 1e3
        ? `${(n / 1e3).toFixed(1)}K`
        : String(Math.round(n));

export const fmtUsd = (n: number): string =>
  `$${n >= 100 ? n.toFixed(0) : n.toFixed(2)}`;

export const fmtBytes = (n: number): string =>
  n >= 1e6
    ? `${(n / 1e6).toFixed(1)} MB`
    : n >= 1e3
      ? `${(n / 1e3).toFixed(1)} KB`
      : `${Math.round(n)} B`;

export const fmtDur = (ms: number): string => {
  const s = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const x = s % 60;
  if (h) return `${h}h ${String(m).padStart(2, '0')}m`;
  if (m) return `${m}m ${String(x).padStart(2, '0')}s`;
  return `${(Math.max(0, ms) / 1000).toFixed(1)}s`;
};
