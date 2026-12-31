import { describe, expect, it } from 'vitest';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionExplorerStatusSchema,
  sessionMapSchema,
  sessionMapTaskSchema,
} from './schema';
import { mapRequestIds } from './maps';
import { replayKeyAction } from './playback';
import { MAP_RADIUS, edgePath, edgePathMap } from './mapGeometry';
import {
  blindEditIndices,
  buildTree,
  layoutTree,
  reviewMetrics,
} from './sessionMapModel';
import { detailRows } from './sessionSignals';
import type { SessionMap } from './schema';

const key = { shiftKey: false, metaKey: false, ctrlKey: false, altKey: false };

describe('T22 pure core fixes', () => {
  it('gives in-scope retry rows a seek index and leaves missing targets non-interactive', () => {
    const m = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'local:claude-code:retry-t22', startedAt: '2026-09-10T00:00:00Z' },
      totals: {},
      events: [
        { seq: 10, t: 0, agent: 'main', kind: 'exec', tool: 'Bash', err: true },
        { seq: 20, t: 1000, agent: 'main', kind: 'exec', tool: 'Bash', err: false },
        { seq: 30, t: 2000, agent: 'main', kind: 'exec', tool: 'Bash', err: false, retryOf: 10, attempt: 3 },
        { seq: 40, t: 3000, agent: 'main', kind: 'exec', tool: 'Bash', err: false, retryOf: 999, attempt: 2 },
      ],
    });
    const cum = new Float64Array(m.events.length);
    const inScope = detailRows(m, 2, cum, new Map(), false).find((r) => r.k === 'retry')!;
    expect(inScope.seek).toBe(0);
    expect(inScope.tone).toBe('warn');
    expect('seekSeq' in inScope).toBe(false);

    const missing = detailRows(m, 3, cum, new Map(), false).find((r) => r.k === 'retry')!;
    expect(missing.seek).toBeUndefined();
  });

  it('requests an off-page deep-linked session id via the batch API', () => {
    expect(mapRequestIds(['a', 'b'], 'session-75')).toEqual(['session-75']);
  });

  it('maps compaction shortcut C/c to jump and ignores browser chords', () => {
    expect(replayKeyAction({ ...key, key: 'c' })).toEqual({ type: 'jump', kind: 'compaction' });
    expect(replayKeyAction({ ...key, key: 'C' })).toEqual({ type: 'jump', kind: 'compaction' });
    expect(replayKeyAction({ ...key, key: 'c', ctrlKey: true })).toBeNull();
    expect(replayKeyAction({ ...key, key: 'c', metaKey: true })).toBeNull();
  });

  it('computes edge path strings purely from layout coordinates', () => {
    const m = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'local:claude-code:edge-t22', startedAt: '2026-09-10T00:00:00Z' },
      totals: {},
      repos: [{ id: 'r0', name: 'backend' }],
      files: [{ id: 0, repo: 'r0', path: 'src/a.ts', reads: 1, edits: 1 }],
      events: [{ seq: 0, t: 0, agent: 'main', kind: 'edit', targets: [{ file: 0, touch: 'edit' }] }],
    });
    const tree = buildTree(m);
    const nodes = layoutTree(tree, MAP_RADIUS);
    const map = edgePathMap(nodes, tree.root);
    expect(map.size).toBe(nodes.filter((n) => n.parent).length);
    for (const n of nodes) {
      if (n.parent) expect(map.get(n.id)).toBe(edgePath(n, tree.root));
    }
  });

  it('lists blind edit indices consistently with reviewMetrics', () => {
    const m = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'local:claude-code:blind-t22', startedAt: '2026-09-10T00:00:00Z' },
      totals: {},
      repos: [{ id: 'r0', name: 'backend' }],
      files: [
        { id: 0, repo: 'r0', path: 'src/a.ts', reads: 1, edits: 1 },
        { id: 1, repo: 'r0', path: 'src/b.ts', reads: 0, edits: 1 },
      ],
      events: [
        { seq: 0, t: 0, agent: 'main', kind: 'read', tool: 'Read', targets: [{ file: 0, touch: 'read' }] },
        { seq: 1, t: 1, agent: 'main', kind: 'edit', tool: 'Edit', targets: [{ file: 0, touch: 'edit' }] },
        { seq: 2, t: 2, agent: 'main', kind: 'edit', tool: 'Edit', targets: [{ file: 1, touch: 'edit' }] },
        { seq: 3, t: 3, agent: 'main', kind: 'edit', tool: 'Edit', targets: [{ file: 2, touch: 'edit', scope: 'outside' }] },
      ],
    } as Partial<SessionMap>);
    expect(blindEditIndices(m)).toEqual([2]);
    expect(blindEditIndices(m)).toHaveLength(reviewMetrics(m).blindEdits);
  });

  it('parses optional additive build progress on /api/status', () => {
    const parsed = sessionExplorerStatusSchema.parse({
      success: true,
      available: true,
      mapCount: 3,
      build: { running: true, found: 4, built: 2, failed: 0, error: null },
    });
    expect(parsed.build?.running).toBe(true);
    expect(parsed.build?.error).toBeNull();
    expect(sessionExplorerStatusSchema.parse({ available: true }).build).toBeUndefined();
  });

  it('rejects non-finite (1e400 -> Infinity) numbers at hardened schema fields', () => {
    const base = {
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'local:claude-code:finite-t22', startedAt: '2026-09-10T00:00:00Z', durationMs: 10 },
      totals: { calls: 1, requests: 1, costUsd: 0.01 },
      repos: [{ id: 'r0', name: 'backend' }],
      files: [{ id: 0, repo: 'r0', path: 'a.ts', reads: 0, edits: 1 }],
      prs: [{ provider: 'github', repo: 'backend', number: 7, url: 'https://github.com/o/r/pull/7', seq: 0, state: 'open' }],
      tasks: [{ n: 1, startSeq: 0, endSeq: 0 }],
      agents: [{ id: 'main', parent: null, kind: 'main', cost: 0.01, calls: 1 }],
      events: [{ seq: 0, t: 0, agent: 'main', kind: 'edit', err: false, cost: 0.01 }],
    };
    expect(sessionMapSchema.safeParse(base).success).toBe(true);
    const inf = JSON.parse('1e400') as number;
    expect(inf).toBe(Infinity);
    const cases: Array<(o: typeof base) => void> = [
      (o) => { o.events[0].t = inf; },
      (o) => { o.events[0].t = -Infinity; },
      (o) => { o.events[0].cost = Infinity; },
      (o) => { o.totals.costUsd = Infinity; },
      (o) => { o.files[0].id = Infinity; },
      (o) => { o.prs[0].number = Infinity; },
      (o) => { o.prs[0].seq = Infinity; },
      (o) => { o.session.durationMs = Infinity; },
    ];
    for (const mutate of cases) {
      const copy = structuredClone(base);
      mutate(copy);
      expect(sessionMapSchema.safeParse(copy).success).toBe(false);
    }
    // `tasks` is intentionally `.catch(undefined)` so a malformed tasks block
    // never fails the whole map; assert Infinity never reaches parsed tasks and
    // that sessionMapTaskSchema itself rejects it via `.finite()`.
    for (const mutate of [
      (o: typeof base) => { o.tasks[0].n = Infinity; },
      (o: typeof base) => { o.tasks[0].startSeq = Infinity; },
    ]) {
      const copy = structuredClone(base);
      mutate(copy);
      const r = sessionMapSchema.safeParse(copy);
      expect(r.success).toBe(true);
      if (r.success) expect(r.data.tasks).toBeUndefined();
    }
    expect(() => sessionMapTaskSchema.parse({ n: Infinity })).toThrow();
  });
});
