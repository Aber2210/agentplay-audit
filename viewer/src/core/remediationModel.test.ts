import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionMapSchema,
  type SessionMap,
} from './schema';
import { parseMapJson } from '../data/parse';
import {
  ERROR_CLASS_LABEL,
  cumulativeCost,
  buildTree,
  classifyOutcomeEvents,
  deriveLensDoc,
  fileCoverage,
  layoutTree,
  nodeRefsFor,
  recomputeTotals,
  reviewMetrics,
  srcSeqOf,
  type RecomputedTotals,
  type SessionOutcome,
} from './sessionMapModel';
import {
  deriveScopeDoc,
  sessionTasks,
  type TaskWindow,
} from './sessionScope';
import { detailRows } from './sessionSignals';

function baseDoc(): Record<string, unknown> {
  return {
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: 'local:claude-code:s1',
      startedAt: '2026-01-01T00:00:00Z',
      agentTool: 'claude-code',
      durationMs: 100,
      models: ['m'],
      truncated: false,
    },
    totals: { calls: 1, requests: 1 },
    repos: [{ id: 'r0', name: 'repo' }],
    files: [{ id: 0, repo: 'r0', path: 'src/a.ts' }],
    prs: [{ provider: 'github', number: 1, url: 'https://example.com/1', seq: 0 }],
    agents: [{ id: 'main', parent: null, kind: 'main' }],
    tasks: [{ n: 1, source: 'turns', name: 't' }],
    events: [
      {
        seq: 0,
        t: 0,
        kind: 'user',
        agent: 'main',
        targets: [{ file: 0, touch: 'read', label: 'a.ts' }],
        vcs: { provider: 'git', action: 'status' },
      },
    ],
  };
}

function mapOf(events: Record<string, unknown>[], over: Record<string, unknown> = {}): SessionMap {
  return sessionMapSchema.parse({
    ...baseDoc(),
    events: events.map((e, i) => ({ seq: i, t: i * 100, agent: 'main', ...e })),
    ...over,
  });
}

// ---------------------------------------------------------------------------
// T2C-01 + T2C-11: JSON Schema <-> zod null parity and tightening
// ---------------------------------------------------------------------------
type JsonObj = Record<string, unknown>;

describe('zod and JSON Schema nullability parity (mechanical)', () => {
  it('accepts null on EVERY JSON-Schema nullable property path and normalizes key defaults', () => {
    const raw = JSON.parse(
      readFileSync(
        (() => {
          const a = path.resolve(process.cwd(), '../schema/agentplay-v1.schema.json');
          return existsSync(a) ? a : path.resolve(process.cwd(), 'schema/agentplay-v1.schema.json');
        })(),
        'utf-8'
      )
    ) as JsonObj;
    const defs = raw.$defs as Record<string, JsonObj>;
    const resolve = (node: JsonObj): JsonObj => {
      let cur = node;
      while (typeof cur.$ref === 'string') {
        const key = cur.$ref.split('/').pop()!;
        cur = defs[key];
      }
      return cur;
    };
    const nullablePaths: (string | number)[][] = [];
    const walk = (node: JsonObj, path: (string | number)[]) => {
      const n = resolve(node);
      const t = n.type;
      const types = Array.isArray(t) ? t : t ? [t] : [];
      if (types.includes('null') && path.length) nullablePaths.push(path);
      const props = n.properties as Record<string, JsonObj> | undefined;
      if (props) for (const [k, sub] of Object.entries(props)) walk(sub, [...path, k]);
      if (n.items) walk(n.items as JsonObj, [...path, 0]);
    };
    walk(raw, []);
    expect(nullablePaths.length).toBeGreaterThan(100);

    for (const segs of nullablePaths) {
      const doc = structuredClone(baseDoc());
      let cur: Record<string, unknown> | unknown[] = doc as unknown as Record<string, unknown>;
      for (let i = 0; i < segs.length - 1; i++) {
        const key = segs[i];
        cur = (Array.isArray(cur) ? cur[Number(key)] : (cur as JsonObj)[String(key)]) as typeof cur;
      }
      const last = segs[segs.length - 1];
      if (Array.isArray(cur)) (cur as unknown[])[Number(last)] = null;
      else (cur as JsonObj)[String(last)] = null;
      const res = sessionMapSchema.safeParse(doc);
      expect(res.success, `nullable path ${segs.join('.')} rejected`).toBe(true);
    }

    const nullFilled = structuredClone(baseDoc()) as JsonObj;
    const s = nullFilled.session as JsonObj;
    s.agentTool = null;
    s.durationMs = null;
    s.truncated = null;
    const t = nullFilled.totals as JsonObj;
    t.calls = null;
    (nullFilled.events as JsonObj[])[0].agent = null;
    (nullFilled.events as JsonObj[])[0].err = null;
    ((nullFilled.events as JsonObj[])[0].targets as JsonObj[])[0].file = null;
    ((nullFilled.events as JsonObj[])[0].targets as JsonObj[])[0].label = null;
    const parsed = parseMapJson(nullFilled);
    expect(parsed.session.agentTool).toBe('claude-code');
    expect(parsed.session.durationMs).toBe(0);
    expect(parsed.session.truncated).toBe(false);
    expect(parsed.totals.calls).toBe(0);
    expect(parsed.events[0].agent).toBe('main');
    expect(parsed.events[0].err).toBe(false);
    expect(parsed.events[0].targets?.[0].file).toBeUndefined();
    expect(parsed.events[0].targets?.[0].label).toBeUndefined();
  });

  it('rejects schema-forbidden values instead of rewriting touch/scope/seq/t/task/events', () => {
    const cases: ((d: JsonObj) => void)[] = [
      (d) => {
        delete (d as { events?: unknown }).events;
      },
      (d) => {
        (d.events as JsonObj[])[0].targets = [{ file: 0 }];
      },
      (d) => {
        (d.events as JsonObj[])[0].targets = [{ file: 0, touch: null }];
      },
      (d) => {
        (d.events as JsonObj[])[0].targets = [{ file: 0, touch: 'weird' }];
      },
      (d) => {
        (d.events as JsonObj[])[0].targets = [{ file: -1, touch: 'hit' }];
      },
      (d) => {
        (d.events as JsonObj[])[0].seq = -3;
      },
      (d) => {
        (d.events as JsonObj[])[0].seq = 0.5;
      },
      (d) => {
        (d.events as JsonObj[])[0].t = -50;
      },
      (d) => {
        (d.events as JsonObj[])[0].task = 1.5;
      },
      (d) => {
        (d.events as JsonObj[])[0].targets = [{ file: 0, touch: 'edit', scope: 'inside' }];
      },
    ];
    for (const mutate of cases) {
      const d = baseDoc();
      mutate(d);
      expect(sessionMapSchema.safeParse(d).success).toBe(false);
    }

    // Consumers only treat `scope === 'outside'` as out-of-file.
    const m = mapOf([
      { kind: 'edit', targets: [{ file: 0, touch: 'edit' }] },
      { kind: 'edit', targets: [{ file: 0, touch: 'edit', scope: 'outside', label: 'x' }] },
    ]);
    expect(fileCoverage(m).edited).toBe(1);
  });
});

// ---------------------------------------------------------------------------
// T2C-02: sessionTasks whole-block semantic validation & clean fallback
// ---------------------------------------------------------------------------
describe('sessionTasks semantic validation and fallback', () => {
  const events = [
    { kind: 'user' },
    { kind: 'exec' },
    { kind: 'user' },
    { kind: 'exec' },
  ];

  const malformedTasks: unknown[] = [
    // Partial startSeq:null in a range-bearing block (report case 1).
    [
      { n: 1, name: 'One', source: 'turns', startSeq: 0, endSeq: 1 },
      { n: 2, name: 'Two', source: 'turns', startSeq: null, endSeq: null },
    ],
    // Inverted range carrying a segment name that must NOT leak (report case 2).
    [{ n: 1, name: 'Leaked dropped segment', source: 'segments', startSeq: 50, endSeq: 10 }],
    // Negative startSeq.
    [{ n: 1, name: 'Neg', source: 'segments', startSeq: -1, endSeq: 2 }],
    // Fractional startSeq.
    [{ n: 1, name: 'Frac', source: 'segments', startSeq: 0.5, endSeq: 2 }],
    // Duplicate n.
    [
      { n: 1, name: 'A', source: 'segments', startSeq: 0, endSeq: 1 },
      { n: 1, name: 'B', source: 'segments', startSeq: 2, endSeq: 3 },
    ],
    // All-null ranges on segments: falls back to user turns without segment names.
    [
      { n: 1, name: 'SegOne', source: 'segments', startSeq: null, endSeq: null },
      { n: 2, name: 'SegTwo', source: 'segments', startSeq: null, endSeq: null },
    ],
  ];

  for (const [idx, tasks] of malformedTasks.entries()) {
    it(`malformed tasks case #${idx} falls back whole to per-user-turn windows`, () => {
      const m = sessionMapSchema.parse({ ...baseDoc(), events: events.map((e, i) => ({ seq: i, t: i, ...e })), tasks });
      const { taskOf, tasks: wins } = sessionTasks(m);
      expect(taskOf).toEqual([1, 1, 2, 2]);
      expect(wins.every((w: TaskWindow) => w.source === 'turns')).toBe(true);
      expect(wins.every((w: TaskWindow) => !w.named)).toBe(true);
      expect(wins.some((w: TaskWindow) => w.name.includes('Leaked') || w.name === 'One' || w.name === 'SegOne')).toBe(false);
      expect(new Set(wins.map((w) => w.n)).size).toBe(wins.length);
    });
  }

  it('non-contiguous event task stamp [1,2,1] falls back to turns with unique n', () => {
    const m = mapOf([
      { kind: 'user', task: 1 },
      { kind: 'exec', task: 2 },
      { kind: 'exec', task: 1 },
    ]);
    const { taskOf, tasks } = sessionTasks(m);
    expect(taskOf).toEqual([1, 1, 1]); // only one user prompt -> single user-turn window
    expect(tasks.every((t) => t.source === 'turns' && !t.named)).toBe(true);
    expect(new Set(tasks.map((t) => t.n)).size).toBe(tasks.length);
  });

  it('non-contiguous [1,2,1] stamps across two prompts still yield unique window n', () => {
    const m = mapOf([
      { kind: 'user', task: 1 },
      { kind: 'exec', task: 2 },
      { kind: 'user', task: 1 },
      { kind: 'exec', task: 2 },
    ]);
    const { taskOf, tasks } = sessionTasks(m);
    expect(taskOf).toEqual([1, 1, 2, 2]);
    expect(tasks.map((t) => t.n)).toEqual([1, 2]);
    expect(new Set(tasks.map((t) => t.n)).size).toBe(tasks.length);
  });
});

// ---------------------------------------------------------------------------
// T2C-03 + T2C-05: lens outcome & seq reference remapping
// ---------------------------------------------------------------------------
describe('deriveLensDoc outcome and seq remap', () => {
  const allOutcomes: SessionOutcome[] = [
    'pr_created', 'verified', 'completed', 'blocked', 'unresolved_errors', 'interrupted', 'incomplete',
  ];

  for (const outcome of allOutcomes) {
    it(`unscoped lens preserves producer meta.outcome = ${outcome}`, () => {
      const m = mapOf(
        [
          { kind: 'exec', agent: 'sub1' },
          { kind: 'verify', agent: 'sub1', err: outcome !== 'verified' },
        ],
        {
          agents: [
            { id: 'main', parent: null, kind: 'main' },
            { id: 'sub1', parent: 'main', kind: 'subagent', outcome },
          ],
        }
      );
      const lens = deriveLensDoc(m, 'sub1');
      expect(lens.session.outcome).toBe(outcome);
      expect(lens.agents[0].outcome).toBe(outcome);
    });
  }

  it('classifyOutcomeEvents implements all seven isomorphic rules', () => {
    const mk = (evs: Record<string, unknown>[]) => mapOf(evs).events;
    expect(classifyOutcomeEvents(mk([{ kind: 'exec', vcs: { provider: 'gh', action: 'pr_create' } }]))).toBe('pr_created');
    expect(classifyOutcomeEvents(mk([{ kind: 'error', errClass: 'interrupted' }]))).toBe('interrupted');
    // Non-error kind with interrupted errClass is NOT rule 2 (matches Python).
    expect(classifyOutcomeEvents(mk([{ kind: 'exec', err: true, errClass: 'interrupted' }]))).not.toBe('interrupted');
    expect(classifyOutcomeEvents(mk([{ kind: 'exec', err: true, errClass: 'blocked' }]))).toBe('blocked');
    expect(classifyOutcomeEvents(mk([{ kind: 'verify', err: false }]))).toBe('verified');
    expect(classifyOutcomeEvents(mk([
      { kind: 'exec', err: true }, { kind: 'error' },
    ]))).toBe('unresolved_errors');
    expect(classifyOutcomeEvents(mk([
      { kind: 'edit' }, { kind: 'llm', toolCalls: 1 },
    ]))).toBe('incomplete');
    expect(classifyOutcomeEvents(mk([
      { kind: 'edit' }, { kind: 'llm', textChars: 12 },
    ]))).toBe('completed');
    expect(classifyOutcomeEvents([])).toBe('incomplete');
  });

  it('scope + lens recomputes verified/incomplete for the scoped subset', () => {
    // Task 1 is edit->verify pass; task 2 has later edit so full session differs.
    const base = mapOf([
      { kind: 'edit', agent: 'sub1', task: 1 },
      { kind: 'verify', agent: 'sub1', err: false, task: 1 },
      { kind: 'edit', agent: 'sub1', task: 2 },
    ], {
      agents: [
        { id: 'main', parent: null, kind: 'main' },
        { id: 'sub1', parent: 'main', kind: 'subagent', outcome: 'completed' },
      ],
    });
    const scoped = deriveScopeDoc(base, { task: 1, model: null });
    const lens = deriveLensDoc(scoped, 'sub1');
    expect(lens.session.outcome).toBe('verified');

    // Scope task 2 only: ends on bare edit with no text -> incomplete.
    const scoped2 = deriveScopeDoc(base, { task: 2, model: null });
    const lens2 = deriveLensDoc(scoped2, 'sub1');
    expect(lens2.session.outcome).toBe('incomplete');
  });

  it('remaps PR seq and retryOf/ref by original seq (not array index) in scope and lens', () => {
    const m = mapOf([
      { kind: 'exec', seq: 10, task: 1, agent: 'sub1' },
      { kind: 'exec', seq: 20, task: 1, agent: 'sub1' },
      { kind: 'exec', seq: 30, task: 1, agent: 'sub1', retryOf: 10, ref: 20 },
      { kind: 'exec', seq: 40, task: 2, agent: 'main' },
    ], {
      prs: [{ provider: 'github', number: 1, url: 'https://example.com/1', seq: 20, state: 'open' }],
      agents: [
        { id: 'main', parent: null, kind: 'main' },
        { id: 'sub1', parent: 'main', kind: 'subagent' },
      ],
    });
    const scoped = deriveScopeDoc(m, { task: 1, model: null });
    expect(scoped.events.map((e) => e.seq)).toEqual([0, 1, 2]);
    expect(scoped.prs).toHaveLength(1);
    expect(srcSeqOf(scoped.events[scoped.prs[0].seq])).toBe(20);
    const third = scoped.events[2];
    expect(third.retryOf).toBeDefined();
    expect(srcSeqOf(scoped.events[third.retryOf!])).toBe(10);
    expect(srcSeqOf(scoped.events[third.ref!])).toBe(20);

    const lens = deriveLensDoc(m, 'sub1');
    expect(lens.events.map((e) => e.seq)).toEqual([0, 1, 2]);
    expect(lens.prs).toHaveLength(1);
    expect(srcSeqOf(lens.events[lens.prs[0].seq])).toBe(20);
    expect(srcSeqOf(lens.events[lens.events[2].retryOf!])).toBe(10);
  });
});

// ---------------------------------------------------------------------------
// T2C-04, T2C-07, T2C-08: recomputeTotals, churnFiles, verification
// ---------------------------------------------------------------------------
describe('recomputeTotals and reviewMetrics parity', () => {
  it('maxContext uses main agent only, last-op file counters, exact actions and prompt/tasks keys', () => {
    const m = mapOf([
      { kind: 'llm', agent: 'main', in: 100, out: 10 },
      { kind: 'llm', agent: 'sub1', in: 50000, out: 10 },
      { kind: 'edit', agent: 'main', targets: [{ file: 0, touch: 'edit', op: 'create' }] },
      { kind: 'edit', agent: 'main', targets: [{ file: 0, touch: 'edit', op: 'delete' }] },
      { kind: 'ticket', agent: 'main', action: null },
      { kind: 'ticket', agent: 'main', action: 'create' },
      { kind: 'skill_write', agent: 'main', action: 'unknown' },
      { kind: 'user', agent: 'main', chars: 20, images: 2, urls: 1, task: 1 },
      { kind: 'user', agent: 'sub1', chars: 999, task: 2 },
    ]);
    const t: RecomputedTotals = recomputeTotals(m.events);
    expect(t.maxContext).toBe(100);
    expect(t.filesCreated).toBe(0);
    expect(t.filesDeleted).toBe(1);
    expect(t.ticketsCreated).toBe(1);
    expect(t.ticketsUpdated).toBe(0);
    expect(t.skillsCreated).toBe(0);
    expect(t.skillsUpdated).toBe(0);
    expect(t.promptChars).toBe(20);
    expect(t.promptImages).toBe(2);
    expect(t.promptUrls).toBe(1);
    expect(t.tasks).toBe(2);
  });

  it('churnFiles counts edit touches in map.events so a subagent lens never leaks main churn', () => {
    const evs = Array.from({ length: 5 }, (_, i) => ({
      kind: 'edit', agent: 'main', t: i * 10,
      targets: [{ file: 0, touch: 'edit' }],
    }));
    evs.push({ kind: 'read', agent: 'sub1', t: 99, targets: [{ file: 1, touch: 'read' }] } as never);
    const m = mapOf(evs, {
      files: [
        { id: 0, repo: 'r0', path: 'a.ts', edits: 5 },
        { id: 1, repo: 'r0', path: 'b.ts', edits: 0 },
      ],
      agents: [
        { id: 'main', parent: null, kind: 'main' },
        { id: 'sub1', parent: 'main', kind: 'subagent' },
      ],
    });
    expect(reviewMetrics(m).churnFiles).toBe(1);
    const lens = deriveLensDoc(m, 'sub1');
    expect(reviewMetrics(lens).churnFiles).toBe(0);
  });

  it('verification requires passing last verify and flags failed verify after final edit', () => {
    const v = (evs: Record<string, unknown>[]) => reviewMetrics(mapOf(evs)).verification;
    expect(v([{ kind: 'edit' }, { kind: 'verify', err: true, errClass: 'exit_code' }])).toBe('failed_after_final_edit');
    expect(v([
      { kind: 'edit' }, { kind: 'verify', err: true }, { kind: 'verify', err: false },
    ])).toBe('after_final_edit');
    expect(v([
      { kind: 'verify', err: false }, { kind: 'edit' }, { kind: 'verify', err: true },
    ])).toBe('failed_after_final_edit');
    expect(v([{ kind: 'edit' }, { kind: 'verify', err: false }, { kind: 'edit' }])).toBe('edits_after_verify');
    expect(v([{ kind: 'edit' }])).toBe('never');
  });
});

// ---------------------------------------------------------------------------
// T2C-09, T2C-10: unambiguous tree IDs and iterative deep-tree handling
// ---------------------------------------------------------------------------
describe('tree node IDs and deep path robustness', () => {
  it('separates MCP names containing "/" and percent escapes and attaches to right parents', () => {
    const m = mapOf([
      { kind: 'mcp', server: 'a/b', tool: 'c' },
      { kind: 'mcp', server: 'a', tool: 'b/c' },
      { kind: 'mcp', server: 'a%2Fb', tool: 'c' },
    ]);
    const tree = buildTree(m);
    const ids = m.events.map((e) => {
      const refs = nodeRefsFor(e, tree).filter((r) => r.id.startsWith('mcp:'));
      expect(refs).toHaveLength(1);
      return refs[0].id;
    });
    expect(new Set(ids).size).toBe(3);
    for (let i = 0; i < m.events.length; i++) {
      const node = tree.byId.get(ids[i])!;
      expect(node).toBeDefined();
      expect(node.type).toBe('mcptool');
      expect(node.parent?.id).toBe(`srv:${m.events[i].server}`);
      expect(node.parent?.children.filter((c) => c.id === node.id)).toHaveLength(1);
    }
  });

  it('keeps unique parent pointers for dir IDs with "/" and duplicate file IDs', () => {
    const m = mapOf([], {
      repos: [{ id: 'a/b', name: 'r1' }, { id: 'a', name: 'r2' }],
      files: [
        { id: 0, repo: 'a/b', path: 'c/d.ts' },
        { id: 1, repo: 'a', path: 'b/c/d.ts' },
        { id: 0, repo: 'a', path: 'other/dup.ts' },
      ],
    });
    const tree = buildTree(m);
    let seen = 0;
    const stack = [tree.root];
    const objs = new Set<object>();
    while (stack.length) {
      const n = stack.pop()!;
      seen++;
      expect(objs.has(n)).toBe(false);
      objs.add(n);
      for (const c of n.children) {
        expect(c.parent).toBe(n);
        stack.push(c);
      }
    }
    expect(tree.byId.size).toBeGreaterThanOrEqual(seen - 1);
  });

  for (const segs of [5000, 50000]) {
    it(`handles a ${segs}-segment file path without stack overflow and finite layout coords`, () => {
      const path = Array.from({ length: segs }, (_, i) => `d${i}`).join('/') + '/f.ts';
      const m = sessionMapSchema.parse({
        ...baseDoc(),
        files: [{ id: 0, repo: 'r0', path }],
        events: [{ seq: 0, t: 0, kind: 'read', targets: [{ file: 0, touch: 'read' }] }],
      });
      const t0 = performance.now();
      const tree = buildTree(m);
      const laidOut = layoutTree(tree, 800);
      const elapsed = performance.now() - t0;
      expect(laidOut.length).toBeGreaterThan(1);
      expect(elapsed).toBeLessThan(3000);
      for (const n of laidOut) {
        expect(Number.isFinite(n.x) && Number.isFinite(n.y)).toBe(true);
        expect(Number.isFinite(n.a) && Number.isFinite(n.r)).toBe(true);
      }
      expect(tree.byId.get('file:0')).toBeDefined();
    });
  }

  it('collapses a 3-level single dir chain with correct folded aliases and child parent', () => {
    const m = mapOf([], {
      files: [{ id: 0, repo: 'r0', path: 'src/a/b/c.ts' }],
      events: [{ seq: 0, t: 0, kind: 'read', targets: [{ file: 0, touch: 'read' }] }],
    });
    const tree = buildTree(m);
    const surviving = tree.byId.get('dir:r0/src');
    expect(surviving?.name).toBe('src/a/b');
    expect(tree.byId.get('dir:r0/src/a/b')).toBe(surviving);
    expect(tree.byId.get('file:0')?.parent).toBe(surviving);
  });
});

// ---------------------------------------------------------------------------
// T2C-14: skippedLines schema & truncated errClass detail
// ---------------------------------------------------------------------------
describe('skippedLines and errClass=truncated model surface', () => {
  it('parses skippedLines (number/null, non-negative int only) and labels truncated', () => {
    expect(sessionMapSchema.parse({ ...baseDoc(), session: { ...(baseDoc().session as JsonObj), skippedLines: 12 } }).session.skippedLines).toBe(12);
    expect(sessionMapSchema.parse({ ...baseDoc(), session: { ...(baseDoc().session as JsonObj), skippedLines: null } }).session.skippedLines).toBeNull();
    expect(sessionMapSchema.safeParse({ ...baseDoc(), session: { ...(baseDoc().session as JsonObj), skippedLines: -1 } }).success).toBe(false);

    expect(ERROR_CLASS_LABEL.truncated).toBeTruthy();
    const m = mapOf([{ kind: 'exec', err: false, errClass: 'truncated' }]);
    const rows = detailRows(m, 0, cumulativeCost(m.events), new Map(), false);
    const hit = rows.find((r) => r.v === ERROR_CLASS_LABEL.truncated);
    expect(hit).toBeDefined();
    expect(hit?.tone).toBe('warn');
  });
});
