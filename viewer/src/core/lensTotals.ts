/**
 * Lens totals recomputation and seven-rule outcome classification.
 * Split out of sessionMapModel.ts (pure move, behaviour unchanged).
 */
import type { SessionMap, SessionMapEvent } from './schema';
import {
  NON_CALL,
  ctxOf,
  errClassOf,
  errSource,
  type SessionOutcome,
} from './sessionEventBasics';

// --- agent lens -------------------------------------

/**
 * Recompute `totals` from an event subset. Used by `deriveLensDoc` so a
 * lens's totals reflect only its own events, never the full document's
 * cross-agent aggregate (the same hazard `fileCoverage` guards against).
 */
export type RecomputedTotals = SessionMap['totals'] & {
  calls: number;
  requests: number;
  userTurns: number;
  subagents: number;
  errors: number;
  tokens: number;
  costUsd: number;
  filesTouched: number;
  errorsBySource: Record<string, number>;
  errorsByClass: Record<string, number>;
  retries: number;
  delays: number;
  delayMs: number;
  maxContext: number;
  compactions: number;
  llmLatencyP50: number;
  llmLatencyP95: number;
  outputTokens: number;
  prsCreated: number;
  filesCreated: number;
  filesDeleted: number;
  tasks: number;
  commits: number;
  prsMerged: number;
  prsClosed: number;
  prComments: number;
  ticketsCreated: number;
  ticketsUpdated: number;
  artifacts: number;
  skillsCreated: number;
  skillsUpdated: number;
  modelSwitches: number;
  promptChars: number;
  promptImages: number;
  promptUrls: number;
};

/**
 * Recompute `totals` from an event subset, aligned with Python `aggregate_totals`:
 * `maxContext` counts main-agent `llm` context only; `filesCreated`/`filesDeleted`
 * count files by their LAST `op` in the subset; `ticket`/`skill_write` count only
 * explicit `'create'`/`'update'` actions; prompt metrics count main `user` events.
 */
export function recomputeTotals(events: SessionMapEvent[]): RecomputedTotals {
  const errorsBySource: Record<string, number> = {};
  const errorsByClass: Record<string, number> = {};
  const files = new Set<number>();
  const lastOpByFile = new Map<number, string>();
  const taskNumbers = new Set<number>();
  const latencies: number[] = [];
  let calls = 0;
  let requests = 0;
  let userTurns = 0;
  let errors = 0;
  let tokens = 0;
  let costSum = 0;
  let outputTokens = 0;
  let maxContext = 0;
  let retries = 0;
  let delays = 0;
  let delayMs = 0;
  let compactions = 0;
  let prsCreated = 0;
  let commits = 0;
  let prsMerged = 0;
  let prsClosed = 0;
  let prComments = 0;
  let ticketsCreated = 0;
  let ticketsUpdated = 0;
  let artifacts = 0;
  let skillsCreated = 0;
  let skillsUpdated = 0;
  let modelSwitches = 0;
  let promptChars = 0;
  let promptImages = 0;
  let promptUrls = 0;

  for (const e of events) {
    if (!NON_CALL.has(e.kind)) calls += 1;
    if (typeof e.task === 'number' && Number.isInteger(e.task) && e.task > 0) {
      taskNumbers.add(e.task);
    }
    if (e.kind === 'llm') {
      requests += 1;
      const ctx = ctxOf(e);
      tokens += ctx + (e.out ?? 0);
      costSum += e.cost ?? 0;
      outputTokens += e.out ?? 0;
      if (e.agent === 'main' && ctx > maxContext) maxContext = ctx;
      if (e.latency != null) latencies.push(e.latency);
    }
    if (e.kind === 'user') {
      userTurns += 1;
      if (e.agent === 'main') {
        promptChars += e.chars ?? 0;
        promptImages += e.images ?? 0;
        promptUrls += e.urls ?? 0;
      }
    }
    if (e.kind === 'compaction') compactions += 1;
    if (e.kind === 'delay') {
      delays += 1;
      delayMs += e.ms ?? 0;
    }
    if (e.retryOf != null) retries += 1;
    if (e.vcs?.action === 'pr_create') prsCreated += 1;
    if (e.err) {
      errors += 1;
      const src = errSource(e);
      errorsBySource[src] = (errorsBySource[src] ?? 0) + 1;
      const cls = errClassOf(e);
      errorsByClass[cls] = (errorsByClass[cls] ?? 0) + 1;
    }
    for (const t of e.targets ?? []) {
      if (t.scope === 'outside' || t.file == null) continue;
      files.add(t.file);
      if (t.op) lastOpByFile.set(t.file, t.op);
    }
    switch (e.kind) {
      case 'commit':
        commits += 1;
        break;
      case 'pr_merge':
        prsMerged += 1;
        break;
      case 'pr_close':
        prsClosed += 1;
        break;
      case 'pr_comment':
        prComments += 1;
        break;
      case 'ticket':
        if (e.action === 'create') ticketsCreated += 1;
        else if (e.action === 'update') ticketsUpdated += 1;
        break;
      case 'artifact':
        artifacts += 1;
        break;
      case 'skill_write':
        if (e.action === 'create') skillsCreated += 1;
        else if (e.action === 'update') skillsUpdated += 1;
        break;
      case 'model_switch':
        modelSwitches += 1;
        break;
    }
  }
  latencies.sort((a, b) => a - b);
  let filesCreated = 0;
  let filesDeleted = 0;
  for (const op of lastOpByFile.values()) {
    if (op === 'create') filesCreated++;
    else if (op === 'delete') filesDeleted++;
  }
  return {
    calls,
    requests,
    userTurns,
    // a lens has no further nesting (contract); callers with subagents override.
    subagents: 0,
    errors,
    tokens,
    costUsd: Math.round(costSum * 10000) / 10000,
    filesTouched: files.size,
    errorsBySource,
    errorsByClass,
    retries,
    delays,
    delayMs,
    maxContext,
    compactions,
    llmLatencyP50: latencies.length
      ? latencies[Math.floor(latencies.length / 2)]
      : 0,
    llmLatencyP95: latencies.length
      ? latencies[
          Math.min(latencies.length - 1, Math.floor(latencies.length * 0.95))
        ]
      : 0,
    outputTokens,
    prsCreated,
    filesCreated,
    filesDeleted,
    tasks: taskNumbers.size,
    commits,
    prsMerged,
    prsClosed,
    prComments,
    ticketsCreated,
    ticketsUpdated,
    artifacts,
    skillsCreated,
    skillsUpdated,
    modelSwitches,
    promptChars,
    promptImages,
    promptUrls,
  };
}

/**
 * Seven outcome rules isomorphic to Python `classify_outcome` (format.md):
 * `last_text` is proxied conservatively by whether any `llm` event carries
 * `textChars > 0` (map events never carry prompt/reply text by contract).
 */
export function classifyOutcomeEvents(events: SessionMapEvent[]): SessionOutcome {
  if (!events.length) return 'incomplete';
  if (events.some((e) => e.vcs?.action === 'pr_create')) return 'pr_created';
  const tail = events.slice(-12);
  if (tail.some((e) => e.kind === 'error' && e.errClass === 'interrupted')) {
    return 'interrupted';
  }
  if (
    tail.some(
      (e) => e.err && (e.errClass === 'blocked' || e.errClass === 'permission_denied')
    )
  ) {
    return 'blocked';
  }
  let lastVerifyIdx = -1;
  for (let i = 0; i < events.length; i++) {
    if (events[i].kind === 'verify') lastVerifyIdx = i;
  }
  if (lastVerifyIdx >= 0 && !events[lastVerifyIdx].err) {
    const lv = events[lastVerifyIdx];
    const lastSeq = lv.seq ?? lastVerifyIdx;
    const editAfter = events.some(
      (e, i) => e.kind === 'edit' && (e.seq ?? i) > lastSeq
    );
    if (!editAfter) return 'verified';
  }
  const trailingErrors = tail.filter((e) => e.err || e.kind === 'error').length;
  if (trailingErrors >= 2) return 'unresolved_errors';
  let lastWorkIdx = -1;
  for (let i = events.length - 1; i >= 0; i--) {
    if (events[i].kind === 'edit' || events[i].kind === 'exec') {
      lastWorkIdx = i;
      break;
    }
  }
  if (lastWorkIdx >= 0) {
    const after = events.slice(lastWorkIdx + 1);
    const textAfter = after.some(
      (e) => e.kind === 'llm' && (e.textChars ?? 0) > 0
    );
    const hasLastText = events.some(
      (e) => e.kind === 'llm' && (e.textChars ?? 0) > 0
    );
    if (
      after.every((e) => e.kind === 'llm') &&
      !textAfter &&
      (!hasLastText || after.length > 0)
    ) {
      return 'incomplete';
    }
  }
  return 'completed';
}
