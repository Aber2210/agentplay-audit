/**
 * Pure model for the Session Explorer: tree building, radial layout, playhead
 * state, review metrics and event descriptions. No React, no DOM, so every
 * rule here is unit-tested in `sessionMapModel.test.ts`.
 *
 * Tree layout, lens totals and event description implementations live in their
 * dedicated sibling modules and are re-exported here so the public barrel API
 * of this module is unchanged.
 */
import type { SessionMap, SessionMapEvent } from './schema';
import {
  NON_CALL,
  ctxOf,
  errClassOf,
  errSource,
  isOutputEvent,
  mcpToolNodeId,
  outputNodeOf,
  type SessionOutcome,
} from './sessionEventBasics';
import { classifyOutcomeEvents, recomputeTotals } from './lensTotals';
import type { SessionTree, TreeNode } from './treeLayout';

export {
  INNER_MAX,
  INNER_MIN,
  buildTree,
  layoutTree,
} from './treeLayout';
export type { NodeType, SessionTree, TreeNode } from './treeLayout';

export { classifyOutcomeEvents, recomputeTotals } from './lensTotals';
export type { RecomputedTotals } from './lensTotals';

export { describeEvent } from './eventDescribe';
export type { EventDescription } from './eventDescribe';

export {
  DELAY_CAUSE_LABEL,
  ERROR_CLASS_LABEL,
  ERROR_SOURCES,
  ERROR_SOURCE_LABEL,
  NON_CALL,
  OP_GLYPH,
  OP_LABEL,
  OUTPUT_KINDS,
  agentLabel,
  ctxOf,
  errClassLabel,
  errClassOf,
  errSource,
  fmtBytes,
  fmtDur,
  fmtTok,
  fmtUsd,
  hookErrorTitle,
  isOutputEvent,
  outputNodeOf,
  subagentOrdinal,
  vcsActionLabel,
} from './sessionEventBasics';
export type { ErrorSource, SessionOutcome } from './sessionEventBasics';

/** 1 = seen (hit), 2 = read, 3 = edit. Non-file nodes carry no level. */
export type TouchLevel = 1 | 2 | 3;
export const TOUCH_LEVEL: Record<'hit' | 'read' | 'edit', TouchLevel> = {
  hit: 1,
  read: 2,
  edit: 3,
};

export interface NodeRef {
  id: string;
  lvl?: TouchLevel;
  /** the error-class node an errored event lights */
  errNode?: boolean;
  /** this event failed while touching this node */
  failed?: boolean;
  /** counted and coloured, but not part of the playback trail or the active
   * label set (model nodes: every request lights one) */
  passive?: boolean;
}

// --- PR creation, tool categories, file ops, outcome, agent lens
// ----------------------------------------------------------------------------

/** `events[].cat`: closed vocabulary for the tool-category breakdown.
 * `test` and `build` share the base `verify` kind and land in the same
 * label/colour bucket (contract). */
export type ToolCategory =
  | 'file'
  | 'shell'
  | 'vcs'
  | 'test'
  | 'build'
  | 'cloud'
  | 'http'
  | 'fs'
  | 'package'
  | 'mcp'
  | 'subagent'
  | 'skill'
  | 'web'
  | 'tool';

export const CAT_LABEL: Record<ToolCategory, string> = {
  file: 'File',
  shell: 'Shell',
  vcs: 'Git / VCS',
  test: 'Test / verify',
  build: 'Test / verify',
  cloud: 'Cloud / infra',
  http: 'HTTP',
  fs: 'Filesystem',
  package: 'Package manager',
  mcp: 'MCP (other)',
  subagent: 'Subagent',
  skill: 'Skill',
  web: 'Web',
  tool: 'Other tool',
};
const isToolCategory = (v: unknown): v is ToolCategory =>
  typeof v === 'string' && v in CAT_LABEL;
export const catLabel = (cat: string): string =>
  isToolCategory(cat) ? CAT_LABEL[cat] : cat;
/** Canonical bucket key for `events[].cat`: `build` and `test` are one bucket. */
export const catBucket = (cat: string): string => (cat === 'build' ? 'test' : cat);

export interface OutcomeMeta {
  label: string;
  /** shadcn Badge variant. `success` is a genuine terminal status (PR
   * opened / verified), not a positive metric, so it is the documented
   * exception to the rule that positive metrics use the brand badge. */
  variant: 'success' | 'secondary' | 'error' | 'warning' | 'outline';
}
export const OUTCOME_META: Record<SessionOutcome, OutcomeMeta> = {
  pr_created: { label: 'PR opened', variant: 'success' },
  verified: { label: 'Verified', variant: 'success' },
  completed: { label: 'Completed', variant: 'secondary' },
  blocked: { label: 'Blocked', variant: 'error' },
  unresolved_errors: { label: 'Unresolved errors', variant: 'error' },
  interrupted: { label: 'Interrupted', variant: 'warning' },
  incomplete: { label: 'Incomplete', variant: 'outline' },
};
const isSessionOutcome = (v: unknown): v is SessionOutcome =>
  typeof v === 'string' && v in OUTCOME_META;
export const outcomeMeta = (outcome: string | undefined | null): OutcomeMeta =>
  isSessionOutcome(outcome)
    ? OUTCOME_META[outcome]
    : { label: outcome ?? 'Unknown', variant: 'outline' };

/** Canonical map nodes each event touches (files, places, MCP tool, skill,
 * web host, spawned subagent, and the error class when the event failed). */
export function nodeRefsFor(
  e: SessionMapEvent,
  tree: SessionTree,
  i = -1
): NodeRef[] {
  const out: NodeRef[] = [];
  const get = (id: string) => tree.byId.get(id)?.id ?? null;
  for (const t of e.targets ?? []) {
    const id =
      t.scope === 'outside'
        ? t.label
          ? get(`place:${t.label}`)
          : null
        : t.file != null
          ? get(`file:${t.file}`)
          : null;
    if (id) out.push({ id, lvl: TOUCH_LEVEL[t.touch] });
  }
  let extra: string | null = null;
  if (e.kind === 'mcp') extra = get(mcpToolNodeId(e.server, e.tool));
  else if (e.kind === 'skill') extra = get(`skill:${e.skill}`);
  else if (e.kind === 'web') extra = get(`web:${e.host}`);
  else if (e.kind === 'subagent' && e.child) extra = get(`agent:${e.child}`);
  if (extra) out.push({ id: extra });
  const modelId =
    e.kind === 'llm' && e.model
      ? get(`model:${e.model}`)
      : e.kind === 'model_switch' && e.to
        ? get(`model:${e.to}`)
        : null;
  if (modelId) out.push({ id: modelId, passive: e.kind === 'llm' });
  if (isOutputEvent(e)) {
    const o = outputNodeOf(e, i);
    const id = o ? get(o.id) : null;
    if (id) out.push({ id });
  }
  if (e.err) {
    for (const r of out) r.failed = true;
    const id = get(`errc:${errSource(e)}/${errClassOf(e)}`);
    if (id) out.push({ id, errNode: true });
  }
  return out;
}

export function eventNodeRefs(map: SessionMap, tree: SessionTree): NodeRef[][] {
  return map.events.map((e, i) => nodeRefsFor(e, tree, i));
}

export interface NodeState {
  /** highest touch level so far (2 when the node has no levels, e.g. MCP) */
  lvl: TouchLevel;
  cnt: number;
  first: number;
  last: number;
  /** events that failed at this node */
  err: number;
}

/** Per-node touch state for events [0..p]. */
export function stateAt(refs: NodeRef[][], p: number): Map<string, NodeState> {
  const st = new Map<string, NodeState>();
  for (let i = 0; i <= p && i < refs.length; i++) {
    for (const x of refs[i]) {
      let s = st.get(x.id);
      if (!s) {
        s = { lvl: 1, cnt: 0, first: i, last: i, err: 0 };
        st.set(x.id, s);
      }
      s.cnt++;
      s.last = i;
      if (x.failed) s.err++;
      const lvl = x.lvl ?? 2;
      if (lvl > s.lvl) s.lvl = lvl;
    }
  }
  return st;
}


/** Apply one event's node refs onto ``st`` (the shared step of `stateAt`). */
function applyRefs(st: Map<string, NodeState>, refs: NodeRef[], i: number) {
  for (const x of refs) {
    let s = st.get(x.id);
    if (!s) {
      s = { lvl: 1, cnt: 0, first: i, last: i, err: 0 };
      st.set(x.id, s);
    }
    s.cnt++;
    s.last = i;
    if (x.failed) s.err++;
    const lvl = x.lvl ?? 2;
    if (lvl > s.lvl) s.lvl = lvl;
  }
}

/**
 * Incremental playhead state: forward playback applies each event once, so a
 * whole replay is O(n) instead of O(n^2). Seeking backwards resets and
 * replays from the start, which is bounded by the same single pass.
 * `at(p)` returns a fresh Map (a shallow view of the current nodes) so React
 * memo consumers still see a new identity per playhead change.
 */
export function createStateWalker(refs: NodeRef[][]) {
  let cursor = -1;
  let cur = new Map<string, NodeState>();
  return {
    at(p: number): Map<string, NodeState> {
      const upto = Math.min(p, refs.length - 1);
      if (upto < cursor) {
        cursor = -1;
        cur = new Map();
      }
      for (let i = cursor + 1; i <= upto; i++) applyRefs(cur, refs[i], i);
      cursor = Math.max(cursor, upto);
      return new Map(cur);
    },
  };
}

/** The ~`limit` most recently touched distinct nodes at the playhead. These
 * get full colour and labels; everything touched earlier renders gray. */
export function activeSet(
  refs: NodeRef[][],
  p: number,
  limit = 10
): Set<string> {
  const active = new Set<string>();
  for (
    let i = Math.min(p, refs.length - 1);
    i >= 0 && active.size < limit;
    i--
  ) {
    for (const x of refs[i]) {
      if (x.passive) continue;
      active.add(x.id);
      if (active.size >= limit) break;
    }
  }
  return active;
}

/** The latest event at or before `p` that touches a node (passive refs,
 * e.g. an LLM request's model, don't count): its index and node ids. The
 * map lights this one step, so across the LLM requests and prompts between
 * two touches it stays on the last real one instead of going blank. */
export function lastTouch(
  refs: NodeRef[][],
  p: number
): { i: number; ids: string[] } | null {
  for (let i = Math.min(p, refs.length - 1); i >= 0; i--) {
    const ids = refs[i].filter((x) => !x.passive).map((x) => x.id);
    if (ids.length) return { i, ids };
  }
  return null;
}

/** Nodes (and their ancestors) touched up to the playhead. */
export function litSet(
  tree: SessionTree,
  st: Map<string, NodeState>
): Set<string> {
  const lit = new Set<string>();
  for (const id of st.keys()) {
    let q: TreeNode | null | undefined = tree.byId.get(id);
    while (q && !lit.has(q.id)) {
      lit.add(q.id);
      q = q.parent;
    }
  }
  return lit;
}

export function ancestorsOf(
  tree: SessionTree,
  ids: Iterable<string>
): Set<string> {
  const out = new Set<string>();
  for (const id of ids) {
    let q: TreeNode | null | undefined = tree.byId.get(id);
    while (q) {
      out.add(q.id);
      q = q.parent;
    }
  }
  return out;
}

/** Up to `limit` recent events that touched a node, oldest first, for the
 * trail. Each item is the event index and its first node id. */
function isUnder(tree: SessionTree, id: string, ancestor: TreeNode): boolean {
  let q: TreeNode | null | undefined = tree.byId.get(id);
  while (q) {
    if (q === ancestor) return true;
    q = q.parent;
  }
  return false;
}

/** Next event after `p` (wrapping) that touches `nodeId` or anything under it. */
export function nextTouchOf(
  tree: SessionTree,
  refs: NodeRef[][],
  p: number,
  nodeId: string
): number | null {
  const node = tree.byId.get(nodeId);
  if (!node) return null;
  const hit = (i: number) => refs[i].some((x) => isUnder(tree, x.id, node));
  for (let i = p + 1; i < refs.length; i++) if (hit(i)) return i;
  for (let i = 0; i <= p && i < refs.length; i++) if (hit(i)) return i;
  return null;
}

export type JumpKind =
  | 'edit'
  | 'err'
  | 'user'
  | 'subagent'
  | 'delay'
  | 'retry'
  | 'compaction'
  | 'out';

const JUMP_TEST: Record<JumpKind, (e: SessionMapEvent) => boolean> = {
  edit: (e) => e.kind === 'edit',
  err: (e) => e.err,
  user: (e) => e.kind === 'user',
  subagent: (e) => e.kind === 'subagent',
  delay: (e) => e.kind === 'delay',
  retry: (e) => e.retryOf != null,
  compaction: (e) => e.kind === 'compaction',
  out: isOutputEvent,
};

/** Next event after `p` (wrapping) matching the jump kind, or null. */
export function findNext(
  events: SessionMapEvent[],
  p: number,
  kind: JumpKind
): number | null {
  return findNextWhere(events, p, JUMP_TEST[kind]);
}

/** Next event after `p` (wrapping) passing `test`, or null. */
export function findNextWhere(
  events: SessionMapEvent[],
  p: number,
  test: (e: SessionMapEvent) => boolean
): number | null {
  for (let i = p + 1; i < events.length; i++) if (test(events[i])) return i;
  for (let i = 0; i <= p && i < events.length; i++)
    if (test(events[i])) return i;
  return null;
}

/** A meaningful first frame: just past the first error (else the first
 * edit), else 40% in. */
export function initialPlayhead(events: SessionMapEvent[]): number {
  if (!events.length) return 0;
  const firstErr = events.findIndex((e) => e.err);
  const firstEdit = events.findIndex((e) => e.kind === 'edit');
  const anchor = firstErr > 0 ? firstErr : firstEdit;
  return anchor > 0
    ? Math.min(events.length - 1, anchor + 12)
    : Math.floor(events.length * 0.4);
}

// --- counters / costs ------------------------------------------------------

export const llmTokens = (e: SessionMapEvent): number =>
  (e.in ?? 0) + (e.cw ?? 0) + (e.cr ?? 0) + (e.out ?? 0);

/** Prefix sums of advisory LLM cost: cum[i] = cost of events [0..i]. */
export function cumulativeCost(events: SessionMapEvent[]): Float64Array {
  const cum = new Float64Array(events.length);
  let s = 0;
  events.forEach((e, i) => {
    s += e.cost ?? 0;
    cum[i] = s;
  });
  return cum;
}

export interface PlayheadCounters {
  calls: number;
  requests: number;
  tokens: number;
  cost: number;
  errors: number;
  mcp: number;
  skills: number;
  subagents: number;
  filesRead: number;
  filesEdited: number;
}

/** Prefix counters: entry i holds the playhead totals after events [0..i]. */
export interface CountersIndex {
  calls: Float64Array;
  requests: Float64Array;
  tokens: Float64Array;
  cost: Float64Array;
  errors: Float64Array;
  mcp: Float64Array;
  skills: Float64Array;
  subagents: Float64Array;
  filesRead: Float64Array;
  filesEdited: Float64Array;
}

/**
 * One pass over the events; `countersAtIndex` then reads any playhead in O(1).
 * Matches the reference per-playhead counter scan exactly, including the order of the cost sum.
 */
export function buildCountersIndex(events: SessionMapEvent[]): CountersIndex {
  const n = events.length;
  const idx: CountersIndex = {
    calls: new Float64Array(n),
    requests: new Float64Array(n),
    tokens: new Float64Array(n),
    cost: new Float64Array(n),
    errors: new Float64Array(n),
    mcp: new Float64Array(n),
    skills: new Float64Array(n),
    subagents: new Float64Array(n),
    filesRead: new Float64Array(n),
    filesEdited: new Float64Array(n),
  };
  const reads = new Set<number>();
  const edits = new Set<number>();
  let calls = 0;
  let requests = 0;
  let tokens = 0;
  let cost = 0;
  let errors = 0;
  let mcp = 0;
  let skills = 0;
  let subagents = 0;
  for (let i = 0; i < n; i++) {
    const e = events[i];
    if (e.err) errors++;
    if (e.kind === 'llm') {
      requests++;
      tokens += llmTokens(e);
      cost += e.cost ?? 0;
    } else if (!NON_CALL.has(e.kind)) {
      calls++;
      if (e.kind === 'mcp') mcp++;
      if (e.kind === 'skill') skills++;
      if (e.kind === 'subagent') subagents++;
      for (const t of e.targets ?? []) {
        if (t.scope === 'outside' || t.file == null) continue;
        if (t.touch === 'edit') edits.add(t.file);
        else if (t.touch === 'read') reads.add(t.file);
      }
    }
    idx.calls[i] = calls;
    idx.requests[i] = requests;
    idx.tokens[i] = tokens;
    idx.cost[i] = cost;
    idx.errors[i] = errors;
    idx.mcp[i] = mcp;
    idx.skills[i] = skills;
    idx.subagents[i] = subagents;
    idx.filesRead[i] = reads.size;
    idx.filesEdited[i] = edits.size;
  }
  return idx;
}

/** O(1) playhead counters from a `buildCountersIndex` snapshot. */
export function countersAtIndex(
  idx: CountersIndex,
  p: number
): PlayheadCounters {
  const i = Math.min(p, idx.calls.length - 1);
  if (i < 0) {
    return {
      calls: 0,
      requests: 0,
      tokens: 0,
      cost: 0,
      errors: 0,
      mcp: 0,
      skills: 0,
      subagents: 0,
      filesRead: 0,
      filesEdited: 0,
    };
  }
  return {
    calls: idx.calls[i],
    requests: idx.requests[i],
    tokens: idx.tokens[i],
    cost: idx.cost[i],
    errors: idx.errors[i],
    mcp: idx.mcp[i],
    skills: idx.skills[i],
    subagents: idx.subagents[i],
    filesRead: idx.filesRead[i],
    filesEdited: idx.filesEdited[i],
  };
}

// --- review (whole session) -------------------------------------------------

export type VerificationState =
  | 'never'
  | 'after_final_edit'
  | 'failed_after_final_edit'
  | 'edits_after_verify';

export interface ReviewMetrics {
  errors: number;
  /** edits to a file that was never read first; a first Write that creates
   * the file is not blind */
  blindEdits: number;
  /** files edited 3+ times */
  churnFiles: number;
  /** % of reads that re-read a file unchanged since its last read */
  reReadPct: number;
  verification: VerificationState;
}

const CREATE_TOOLS = new Set(['Write', 'write', 'create_file', 'CreateFile']);

export function reviewMetrics(map: SessionMap): ReviewMetrics {
  const readSoFar = new Set<number>();
  const lastEditAt = new Map<number, number>();
  const lastReadAt = new Map<number, number>();
  let blind = 0;
  let reReads = 0;
  let readsN = 0;
  let errors = 0;
  let lastVerifyRun = -1;
  let lastPassingVerify = -1;
  let lastEdit = -1;
  const editsByFile = new Map<number, number>();
  map.events.forEach((e, i) => {
    if (e.err) errors++;
    if (e.kind === 'verify') {
      lastVerifyRun = i;
      if (!e.err) lastPassingVerify = i;
    }
    if (e.kind === 'edit') lastEdit = i;
    for (const t of e.targets ?? []) {
      if (t.scope === 'outside' || t.file == null) continue;
      const f = t.file;
      if (t.touch === 'read') {
        readsN++;
        const lr = lastReadAt.get(f);
        const le = lastEditAt.get(f);
        if (lr != null && !(le != null && le > lr)) reReads++;
        lastReadAt.set(f, i);
        readSoFar.add(f);
      } else if (t.touch === 'edit') {
        editsByFile.set(f, (editsByFile.get(f) ?? 0) + 1);
        const creates =
          CREATE_TOOLS.has(e.tool ?? '') &&
          !lastEditAt.has(f) &&
          !readSoFar.has(f);
        if (!readSoFar.has(f) && !creates) blind++;
        readSoFar.add(f);
        lastEditAt.set(f, i);
      }
    }
  });
  let churnFiles = 0;
  for (const n of editsByFile.values()) if (n >= 3) churnFiles++;
  return {
    errors,
    blindEdits: blind,
    churnFiles,
    reReadPct: readsN ? Math.round((100 * reReads) / readsN) : 0,
    verification:
      lastVerifyRun < 0
        ? 'never'
        : lastVerifyRun > lastEdit
          ? lastVerifyRun === lastPassingVerify
            ? 'after_final_edit'
            : 'failed_after_final_edit'
          : 'edits_after_verify',
  };
}


/** Event indices of blind edits (one entry per blind file touch, so its length
 * always equals `reviewMetrics(map).blindEdits`). */
export function blindEditIndices(map: SessionMap): number[] {
  const readSoFar = new Set<number>();
  const lastEditAt = new Map<number, number>();
  const out: number[] = [];
  map.events.forEach((e, i) => {
    for (const t of e.targets ?? []) {
      if (t.scope === 'outside' || t.file == null) continue;
      const f = t.file;
      if (t.touch === 'read') {
        readSoFar.add(f);
      } else if (t.touch === 'edit') {
        const creates =
          CREATE_TOOLS.has(e.tool ?? '') &&
          !lastEditAt.has(f) &&
          !readSoFar.has(f);
        if (!readSoFar.has(f) && !creates) out.push(i);
        readSoFar.add(f);
        lastEditAt.set(f, i);
      }
    }
  });
  return out;
}

export interface FileCoverage {
  edited: number;
  read: number;
  seen: number;
}

/**
 * Derived from `map.events`, not `map.files[].reads/edits/hits`: those are
 * a document-level aggregate across every agent, so once an agent lens
 * (`deriveLensDoc`) scopes `events` to one lane while leaving the shared
 * `files` array untouched, reading the file records would leak the OTHER
 * agents' touches into this lens's coverage.
 * `seen` counts a file touched only as a dependency (`hit`), never read or
 * edited; a file never touched at all is not counted here at all.
 */
export function fileCoverage(map: SessionMap): FileCoverage {
  const touch = new Map<number, { read: number; edit: number; hit: number }>();
  for (const e of map.events) {
    for (const t of e.targets ?? []) {
      if (t.scope === 'outside' || t.file == null) continue;
      const c = touch.get(t.file) ?? { read: 0, edit: 0, hit: 0 };
      c[t.touch]++;
      touch.set(t.file, c);
    }
  }
  let edited = 0;
  let read = 0;
  for (const c of touch.values()) {
    if (c.edit > 0) edited++;
    else if (c.read > 0) read++;
  }
  return { edited, read, seen: touch.size - edited - read };
}

const touchesIndexCache = new WeakMap<
  SessionMap,
  {
    events: SessionMap['events'];
    byFile: Map<number, { read: number; edit: number; hit: number }>;
  }
>();

/** Per-file touch counts computed once per `map.events` array and cached in O(1) lookup. */
export function touchesOfFile(
  map: SessionMap,
  fileId: number
): { read: number; edit: number; hit: number } {
  let entry = touchesIndexCache.get(map);
  if (!entry || entry.events !== map.events) {
    const byFile = new Map<number, { read: number; edit: number; hit: number }>();
    for (const e of map.events) {
      for (const t of e.targets ?? []) {
        if (t.scope === 'outside' || t.file == null) continue;
        const c = byFile.get(t.file) ?? { read: 0, edit: 0, hit: 0 };
        c[t.touch]++;
        byFile.set(t.file, c);
      }
    }
    entry = { events: map.events, byFile };
    touchesIndexCache.set(map, entry);
  }
  const c = entry.byFile.get(fileId);
  // Return a fresh object each call so callers cannot mutate the cached counts.
  return c ? { ...c } : { read: 0, edit: 0, hit: 0 };
}

// --- derived documents ------------------------------------------------------

/**
 * `startedAt` moved forward by `offsetMs`, as ISO. The schema only requires a
 * string, so an unparseable stamp (an imported map can carry anything) is
 * returned as-is: `new Date(NaN).toISOString()` throws a RangeError mid-render.
 */
export function shiftStartedAt(startedAt: string, offsetMs: number): string {
  const ms = Date.parse(startedAt);
  return Number.isNaN(ms) ? startedAt : new Date(ms + offsetMs).toISOString();
}

/**
 * The event's sequence number in the document it was derived from, which is
 * the one every reference taken outside the viewer is in terms of.
 *
 * `deriveScopeDoc` and `deriveLensDoc` keep a subset of the events and
 * renumber `seq` so that `seq === index` still holds in the copy. That is
 * what keeps every other index in the copy (`ref`, `retryOf`, `prs[].seq`)
 * consistent, but it also means a reference taken against the full document
 * -- a review comment's causal path, say -- no longer resolves against
 * `seq`: it finds whatever event now sits at that position, or none.
 * Those derivations stamp the original number on `srcSeq` instead.
 *
 * `srcSeq` rides the event schema's `passthrough` rather than being a field
 * of it, because it is the viewer's own and never on the wire; a document
 * that happens to carry one is not trusted to have put a number there. An
 * underived event has none, and its own `seq` is already the answer.
 */
export function srcSeqOf(e: SessionMapEvent): number | null | undefined {
  const src = e.srcSeq;
  return typeof src === 'number' ? src : e.seq;
}

/**
 * Map original `seq` values (and array positions for events with no numeric
 * `seq`, when not shadowing an explicit `seq`) to new dense positions in a
 * derived subset, for remapping `retryOf`/`ref`/`prs[].seq` seq references.
 */
export function buildSeqRemap(
  keptOldIndices: readonly number[],
  originalEvents: readonly SessionMapEvent[]
): Map<number, number> {
  const out = new Map<number, number>();
  keptOldIndices.forEach((oldIndex, i) => {
    const s = originalEvents[oldIndex]?.seq;
    if (typeof s === 'number' && Number.isInteger(s) && !out.has(s)) {
      out.set(s, i);
    }
  });
  keptOldIndices.forEach((oldIndex, i) => {
    const s = originalEvents[oldIndex]?.seq;
    if ((typeof s !== 'number' || !Number.isInteger(s)) && !out.has(oldIndex)) {
      out.set(oldIndex, i);
    }
  });
  return out;
}

export interface OutputTotals {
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
}

/** Output counts over an event subset (a task, a model, a lens). */
export function outputTotals(events: SessionMapEvent[]): OutputTotals {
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
  for (const e of events) {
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
        else ticketsUpdated += 1;
        break;
      case 'artifact':
        artifacts += 1;
        break;
      case 'skill_write':
        if (e.action === 'create') skillsCreated += 1;
        else skillsUpdated += 1;
        break;
      case 'model_switch':
        modelSwitches += 1;
        break;
    }
  }
  return {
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
  };
}

/**
 * Agent lens (viewer-only, no change to the map): scope the whole explorer to one
 * agent's own events, as if it were the primary session — same map/timeline
 * code, a filtered + reindexed event list. `retryOf`/`ref` are remapped to
 * the new local sequence numbers (both always resolve within one agent's
 * own lane by construction). A subagent has no further nesting in this data
 * model, so a lens's own `agents` list is always just itself.
 *
 * `'main'` (or an agent id with no events of its own) returns `full`
 * unchanged, so callers can pass the lens id straight through without a
 * branch.
 */
export function deriveLensDoc(full: SessionMap, agentId: string): SessionMap {
  if (agentId === 'main') return full;
  const src: { e: SessionMapEvent; oldIndex: number }[] = [];
  full.events.forEach((e, oldIndex) => {
    if (e.agent === agentId) src.push({ e, oldIndex });
  });
  if (!src.length) return full;

  // `retryOf`/`ref`/`pr.seq` reference the original `seq` numbers (schema does
  // not guarantee seq === array index); map original seq -> new position.
  const oldToNew = buildSeqRemap(
    src.map(({ oldIndex }) => oldIndex),
    full.events
  );
  const t0 = src[0].e.t;
  const events = src.map(({ e, oldIndex }, i) => {
    const ev: SessionMapEvent = {
      ...e,
      seq: i,
      // Set once, by the first derivation: a lens over an already-scoped
      // document must still name the full document's sequence number.
      srcSeq: typeof e.srcSeq === 'number' ? e.srcSeq : (e.seq ?? oldIndex),
      t: e.t - t0,
      agent: 'main',
      // Preserve the lane's original agent id alongside the rewritten `main` lane id.
      srcAgent: typeof e.srcAgent === 'string' ? e.srcAgent : e.agent,
    };
    if (ev.retryOf != null) ev.retryOf = oldToNew.get(ev.retryOf);
    if (ev.ref != null) ev.ref = oldToNew.get(ev.ref);
    return ev;
  });
  const lastEvent = events[events.length - 1];
  const durationMs = lastEvent ? lastEvent.t : 0;
  const meta = full.agents.find((a) => a.id === agentId);
  const prs = full.prs
    .filter((pr) => oldToNew.has(pr.seq))
    .map((pr) => ({ ...pr, seq: oldToNew.get(pr.seq) ?? pr.seq }));

  // Prefer producer's per-agent outcome (or the scope's recomputed `agents[].outcome`
  // when `deriveScopeDoc` already scoped this map); fall back to the full
  // isomorphic seven-rule classifier when the producer omitted it.
  const outcome: SessionOutcome = isSessionOutcome(meta?.outcome)
    ? meta.outcome
    : classifyOutcomeEvents(events);

  return {
    ...full,
    session: {
      ...full.session,
      id: `${full.session.id}:${agentId}`,
      startedAt: shiftStartedAt(full.session.startedAt, t0),
      durationMs,
      outcome,
    },
    totals: recomputeTotals(events),
    prs,
    agents: [
      {
        id: 'main',
        parent: null,
        kind: meta?.kind ?? 'subagent',
        subagentType: meta?.subagentType,
        launchSeq: meta?.launchSeq,
        start: 0,
        end: durationMs,
        calls: events.filter((e) => !NON_CALL.has(e.kind)).length,
        requests: events.filter((e) => e.kind === 'llm').length,
        tokens: events.reduce(
          (s, e) => (e.kind === 'llm' ? s + ctxOf(e) + (e.out ?? 0) : s),
          0
        ),
        cost: meta?.cost ?? 0,
        outcome,
      },
    ],
    events,
  };
}

export function leafCount(n: TreeNode): number {
  const counts = new Map<TreeNode, number>();
  const pre: TreeNode[] = [];
  const stack: TreeNode[] = [n];
  while (stack.length) {
    const cur = stack.pop()!;
    pre.push(cur);
    for (const c of cur.children) stack.push(c);
  }
  for (let i = pre.length - 1; i >= 0; i--) {
    const cur = pre[i];
    let sum = 0;
    for (const c of cur.children) sum += counts.get(c) ?? 0;
    counts.set(cur, cur.children.length ? sum : 1);
  }
  return counts.get(n) ?? 1;
}

/** HH:MM:SS UTC at `ms` after `iso`. */
export const clockAt = (iso: string, ms: number): string => {
  const base = Date.parse(iso);
  if (Number.isNaN(base)) return '--:--:--';
  return new Date(base + ms).toISOString().slice(11, 19);
};

export const dayLabel = (iso: string): string => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    weekday: 'short',
    timeZone: 'UTC',
  });
};
