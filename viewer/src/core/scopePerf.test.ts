import { describe, expect, it } from 'vitest';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from './schema';
import { NON_CALL, ctxOf, subagentOrdinal } from './sessionMapModel';
import {
  EMPTY_SCOPE,
  deriveScopeDoc,
  eventModels,
  matchesScopeAt,
  scopeHasAgentEvent,
  sessionTasks,
  type Scope,
} from './sessionScope';
import { agentOptions, agentOptionsInScope } from './sessionLayout';

function bigMap(nAgents = 4, nEvents = 2000): SessionMap {
  const agents = [
    { id: 'main', parent: null, kind: 'main' },
    ...Array.from({ length: nAgents - 1 }, (_, i) => ({
      id: `sub${i}`,
      parent: 'main',
      kind: 'subagent',
    })),
  ];
  const events = Array.from({ length: nEvents }, (_, i) => ({
    seq: i,
    t: i * 100,
    kind: i % 5 === 0 ? 'user' : i % 3 === 0 ? 'llm' : 'edit',
    agent: agents[i % nAgents].id,
    model: i % 2 === 0 ? 'mA' : 'mB',
    task: (i % 4) + 1,
    in: i % 10,
    out: 2,
    cost: i % 3 === 0 ? 0.01 : undefined,
  }));
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: { id: 's-perf', startedAt: '2026-01-01T00:00:00Z', models: ['mA', 'mB'] },
    totals: {},
    agents,
    events,
  });
}

describe('scopeHasAgentEvent / matchesScopeAt shared predicate (C4)', () => {
  it('matches deriveScopeDoc().events.some(agent) across a matrix of task/model scopes', () => {
    const m = bigMap(4, 800);
    const scopes: Scope[] = [
      EMPTY_SCOPE,
      { task: 1, model: null },
      { task: 2, model: 'mA' },
      { task: 3, model: 'mB' },
      { task: null, model: 'mB' },
      { task: 4, model: 'nonexistent-model' },
    ];
    for (const s of scopes) {
      for (const id of ['main', 'sub0', 'sub1', 'ghost']) {
        const expected = deriveScopeDoc(m, s).events.some((e) => e.agent === id);
        expect(scopeHasAgentEvent(m, s, id), `scope=${JSON.stringify(s)} agent=${id}`).toBe(expected);
      }
    }
  });

  it('short-circuits without materializing a scope map on large maps', () => {
    const n = 40_000;
    const m = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'big', startedAt: '2026-01-01T00:00:00Z' },
      totals: {},
      agents: [{ id: 'main', kind: 'main' }, { id: 'sub-x', kind: 'subagent' }],
      events: Array.from({ length: n }, (_, i) => ({
        seq: i, t: i, kind: 'user', agent: i === 0 ? 'sub-x' : 'main', task: 1,
      })),
    });
    const t0 = performance.now();
    expect(scopeHasAgentEvent(m, { task: 1, model: 'any-model' }, 'sub-x')).toBe(true);
    expect(performance.now() - t0).toBeLessThan(300);
  });

  it('matchesScopeAt keeps user events exempt from model filtering', () => {
    const m = bigMap(2, 40);
    const taskOf = sessionTasks(m).taskOf;
    const models = eventModels(m);
    for (let i = 0; i < m.events.length; i++) {
      const ok = matchesScopeAt(m.events[i], i, { task: null, model: 'nonexistent' }, taskOf, models);
      expect(ok).toBe(m.events[i].kind === 'user');
    }
  });
});

describe('deriveScopeDoc single-pass agent rollup (C3)', () => {
  it('preserves map.agents order, drops unlisted/empty agents and exact llm-only totals', () => {
    const m = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 's', startedAt: '2026-01-01T00:00:00Z', models: ['mA'] },
      totals: {},
      agents: [
        { id: 'main', kind: 'main' },
        { id: 'subA', parent: 'main', kind: 'subagent' },
        { id: 'subB', parent: 'main', kind: 'subagent' },
        { id: 'unused', parent: 'main', kind: 'subagent' },
      ],
      events: [
        { seq: 0, t: 0, kind: 'user', agent: 'subB', model: 'mA' },
        { seq: 1, t: 10, kind: 'llm', agent: 'main', in: 10, cw: 2, cr: 3, out: 5, cost: 0.25, model: 'mA' },
        { seq: 2, t: 20, kind: 'edit', agent: 'main', model: 'mA', tool: 'Edit' },
        { seq: 3, t: 30, kind: 'llm', agent: 'subB', in: 4, cw: 0, cr: 1, out: 2, cost: 0.05, model: 'mA' },
        { seq: 4, t: 40, kind: 'error', agent: 'subA', err: true, model: 'mA' },
        { seq: 5, t: 50, kind: 'llm', agent: 'ghost', in: 999, out: 999, model: 'mA' },
      ],
    });
    const scope: Scope = { task: null, model: 'mA' };
    const scoped = deriveScopeDoc(m, scope);
    // model scope keeps user + llm/edit/error on mA; all mA here.
    expect(scoped.agents.map((a) => a.id)).toEqual(['main', 'subA', 'subB']);
    const main = scoped.agents.find((a) => a.id === 'main')!;
    expect(main).toMatchObject({ start: 10, end: 20, calls: 1, requests: 1, tokens: 20, cost: 0.25 });
    const subB = scoped.agents.find((a) => a.id === 'subB')!;
    // user counts as userTurn but not calls (NON_CALL) and not tokens (not llm).
    const subBEvs = scoped.events.filter((e) => e.agent === 'subB');
    const expectedSubBTokens = subBEvs
      .filter((e) => e.kind === 'llm')
      .reduce((s, e) => s + ctxOf(e) + (e.out ?? 0), 0);
    expect(subB.tokens).toBe(expectedSubBTokens);
    expect(subB.calls).toBe(subBEvs.filter((e) => !NON_CALL.has(e.kind)).length);

    // Precomputed arrays produce identical result.
    const taskOf = sessionTasks(m).taskOf;
    const models = eventModels(m);
    expect(deriveScopeDoc(m, scope, { taskOf, models })).toEqual(scoped);

    // agentOptionsInScope Map lookup agrees on calls/cost/empty.
    const opts = agentOptions(m, subagentOrdinal(m));
    const inScope = agentOptionsInScope(opts, scoped);
    for (const row of inScope) {
      if (row.id === 'main') continue;
      const a = scoped.agents.find((x) => x.id === row.id);
      expect(row.calls).toBe(a?.calls ?? 0);
      expect(row.cost).toBe(a?.cost ?? 0);
    }
  });
});
