import { describe, expect, it } from 'vitest';
import { MAP_RADIUS } from './mapGeometry';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionMapSchema,
  type SessionMap,
  type SessionMapEvent,
} from './schema';
import {
  buildTree,
  cumulativeCost,
  deriveLensDoc,
  eventNodeRefs,
  fileCoverage,
  layoutTree,
  reviewMetrics,
  subagentOrdinal,
} from './sessionMapModel';
import { sessionSignals } from './sessionSignals';
import { deriveScopeDoc, modelUsage, sessionTasks, taskNoun } from './sessionScope';

const EVENTS = 3000;
const FILES = 200;
const SUBAGENTS = 8;
const MODELS = ['claude-sonnet-4-5', 'gpt-5-codex', 'claude-opus-4-5'];

/** Deterministic synthetic session with realistic shape: turns, model calls,
 * tool edits, errors, subagents and a wide touched-file graph. */
function makeLargeMap(events = EVENTS, files = FILES, subagents = SUBAGENTS): SessionMap {
  const rows: SessionMapEvent[] = [];
  for (let i = 0; i < events; i++) {
    const agent = i % 13 === 0 && subagents > 0 ? `sa-${(i % subagents) + 1}` : 'main';
    const model = MODELS[Math.floor(i / 9) % MODELS.length];
    if (i % 24 === 0) {
      rows.push({ seq: i, t: i * 500, agent, kind: 'user', chars: 120 } as SessionMapEvent);
    } else if (i % 9 === 0) {
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: 'llm',
        model,
        in: 4000 + (i % 7) * 100,
        out: 300,
        cw: 100,
        cr: 2000,
        cost: 0.02,
      } as SessionMapEvent);
    } else if (i % 31 === 0) {
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: 'error',
        err: true,
        source: i % 2 === 0 ? 'llm' : 'tool',
        errClass: 'timeout',
      } as SessionMapEvent);
    } else if (i % 37 === 0) {
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: 'delay',
        cause: 'rate_limit',
        ms: 1500 + (i % 5) * 200,
      } as SessionMapEvent);
    } else if (i % 17 === 0) {
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: 'mcp',
        server: 'ctx',
        tool: 'lookup',
        err: i % 3 === 0,
      } as SessionMapEvent);
    } else if (i % 41 === 0) {
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: 'commit',
        vcs: { provider: 'github', action: 'commit' },
        outBytes: 128,
      } as SessionMapEvent);
    } else {
      const file = i % files;
      const edit = i % 3 === 0;
      rows.push({
        seq: i,
        t: i * 500,
        agent,
        kind: edit ? 'edit' : 'read',
        tool: edit ? 'Edit' : 'Read',
        verb: edit ? 'Edit' : 'Read',
        cat: 'file',
        targets: [{ file, touch: edit ? 'edit' : 'read' }],
      } as SessionMapEvent);
    }
  }
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: 'local:claude-code:bench-large-session',
      agentTool: 'claude-code',
      startedAt: '2026-09-01T10:00:00Z',
      durationMs: events * 500,
      models: MODELS,
    },
    totals: { calls: events, requests: Math.floor(events / 3), costUsd: events * 0.01 },
    repos: Array.from({ length: 4 }, (_, i) => ({ id: `r${i}`, name: `repo-${i}`, remote: `acme/repo-${i}` })),
    files: Array.from({ length: files }, (_, i) => ({
      id: i,
      repo: `r${i % 4}`,
      path: `src/pkg${i % 20}/file${i}.ts`,
      reads: i % 5,
      edits: (i % 4) + 1,
      op: 'modify',
    })),
    agents: [
      { id: 'main', parent: null, kind: 'main', cost: 30, calls: events - subagents },
      ...Array.from({ length: subagents }, (_, i) => ({
        id: `sa-${i + 1}`,
        parent: 'main',
        kind: 'subagent',
        subagentType: i % 2 === 0 ? 'Explore' : 'Plan',
        cost: 1,
        calls: Math.ceil(events / 13 / subagents),
      })),
    ],
    events: rows,
  });
}

describe('large-session performance baseline', () => {
  it(`models, scopes and lays out a ${EVENTS}-event session within budget`, () => {
    const map = makeLargeMap();
    let t = performance.now();
    const tree = buildTree(map);
    const treeMs = performance.now() - t;

    t = performance.now();
    const nodes = layoutTree(tree, MAP_RADIUS);
    const layoutMs = performance.now() - t;

    t = performance.now();
    const refs = eventNodeRefs(map, tree);
    const refsMs = performance.now() - t;

    t = performance.now();
    const ordinals = subagentOrdinal(map);
    const costs = cumulativeCost(map.events);
    const review = reviewMetrics(map);
    const coverage = fileCoverage(map);
    const signals = sessionSignals(map);
    const extrasMs = performance.now() - t;

    t = performance.now();
    const tasks = sessionTasks(map).tasks;
    const models = modelUsage(map);
    const scope = deriveScopeDoc(map, { task: null, model: null });
    const lens = deriveLensDoc(scope, 'sa-1');
    const scopeMs = performance.now() - t;

    const totalMs = treeMs + layoutMs + refsMs + extrasMs + scopeMs;
    console.info(
      `[perf] large-session events=${map.events.length} files=${map.files?.length ?? 0} ` +
        `nodes=${nodes.length} refs=${refs.flat().length} tasks=${tasks.length} ` +
        `tree=${treeMs.toFixed(1)}ms layout=${layoutMs.toFixed(1)}ms refs=${refsMs.toFixed(1)}ms ` +
        `extras=${extrasMs.toFixed(1)}ms scope=${scopeMs.toFixed(1)}ms total=${totalMs.toFixed(1)}ms`
    );

    expect(nodes.length).toBeGreaterThan(100);
    expect(refs.length).toBe(map.events.length);
    expect(refs.flat().length).toBeGreaterThan(100);
    expect(tasks.length).toBeGreaterThan(50);
    expect(models.length).toBeGreaterThanOrEqual(3);
    expect(lens.events.length).toBeGreaterThan(0);
    expect(ordinals.size).toBeGreaterThanOrEqual(SUBAGENTS);
    expect(costs.length).toBe(map.events.length);
    expect(review).toBeDefined();
    expect(coverage).toBeDefined();
    expect(signals).toBeDefined();
    expect(taskNoun(tasks).many).toBeTruthy();
    expect(map.files.every((f) => f.op === 'modify')).toBe(true);
    // Very generous cap: catches order-of-magnitude regressions without
    // failing on slow shared CI runners (laptop baseline is well under 500 ms).
    expect(totalMs).toBeLessThan(2000);
  });

  it('models, scopes and lays out a 20,000-event session at the producer cap within budget', () => {
    const map = makeLargeMap(20_000, 1_333, 12);
    // Zod parse timed separately from model/scope derivation (subagent measured ~0.6s).
    const plainJson = JSON.parse(JSON.stringify(map)) as unknown;
    const tParse = performance.now();
    const parsed = sessionMapSchema.parse(plainJson);
    const parseMs = performance.now() - tParse;
    console.info(`[perf] 20k zod parse=${parseMs.toFixed(1)}ms`);
    expect(parsed.events).toHaveLength(20_000);
    expect(parseMs).toBeLessThan(3000);
    expect(map.files.every((f) => f.op === 'modify')).toBe(true);
    let t = performance.now();
    const tree = buildTree(map);
    const nodes = layoutTree(tree, MAP_RADIUS);
    const refs = eventNodeRefs(map, tree);
    const extrasMs = (() => {
      const t0 = performance.now();
      cumulativeCost(map.events);
      reviewMetrics(map);
      fileCoverage(map);
      sessionSignals(map);
      return performance.now() - t0;
    })();
    const tasks = sessionTasks(map).tasks;
    const scope = deriveScopeDoc(map, { task: null, model: null });
    deriveLensDoc(scope, 'sa-1');
    const totalMs = performance.now() - t;

    expect(nodes.length).toBeGreaterThan(100);
    expect(refs.length).toBe(map.events.length);
    expect(tasks.length).toBeGreaterThan(50);
    expect(extrasMs).toBeGreaterThanOrEqual(0);
    expect(totalMs).toBeLessThan(2000);
  });
});
