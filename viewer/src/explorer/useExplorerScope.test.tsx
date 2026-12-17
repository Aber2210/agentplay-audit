import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionMapSchema,
  type SessionMap,
} from '@/core/schema';
import { useExplorerScope, type ExplorerScope } from './useExplorerScope';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const map: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 's1',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    models: ['claude-opus-5'],
  },
  totals: { calls: 3, requests: 1, costUsd: 0.1 },
  agents: [
    { id: 'main', parent: null, kind: 'main', cost: 0.1, calls: 2 },
    {
      id: 'sa-1',
      parent: 'main',
      kind: 'subagent',
      subagentType: 'Explore',
      cost: 0,
      calls: 1,
    },
  ],
  events: [
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 5 },
    {
      seq: 1,
      t: 1_000,
      agent: 'main',
      kind: 'edit',
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
    },
    { seq: 2, t: 2_000, agent: 'main', kind: 'error', err: true, source: 'llm' },
    { seq: 3, t: 3_000, agent: 'main', kind: 'user', chars: 5 },
    {
      seq: 4,
      t: 4_000,
      agent: 'sa-1',
      kind: 'edit',
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
    },
    {
      seq: 5,
      t: 5_000,
      agent: 'main',
      kind: 'llm',
      model: 'claude-opus-5',
      in: 10,
      out: 5,
      cost: 0.1,
    },
  ],
});

let current: ExplorerScope | null = null;
let host: HTMLDivElement | null = null;
let root: Root | null = null;

function Probe({ sessionId = 's1', m = map }: { sessionId?: string; m?: SessionMap }) {
  current = useExplorerScope(sessionId, m);
  return <output data-testid="key">{current.key}</output>;
}

function mount() {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  act(() =>
    root!.render(
      <NuqsAdapter>
        <Probe />
      </NuqsAdapter>
    )
  );
}

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}`);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
  }
}

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  current = null;
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  window.history.replaceState(null, '', '/');
});

describe('useExplorerScope', () => {
  it('defaults to the main lens and the whole session', () => {
    mount();
    const x = current!;
    expect(x.lens).toBe('main');
    expect(x.sub).toBeNull();
    expect(x.scope).toEqual({ task: null, model: null });
    expect(x.key).toBe('main||');
    expect(x.lensLabel).toBeNull();
    expect(x.tasks.length).toBeGreaterThanOrEqual(2);
    expect(x.subs.map((s) => s.id)).toContain('sa-1');
    expect(x.models.map((m) => m.model)).toContain('claude-opus-5');
    expect(x.map.session.id).toBe('s1');
    expect(x.scopedMap.events).toHaveLength(6);
    expect(x.fullMap.events).toHaveLength(6);
    expect(x.taskSums.size).toBeGreaterThan(0);
  });

  it('applies a session-owned task and subagent lens from the URL', () => {
    window.history.replaceState(null, '', '/?task=2&sub=sa-1&ss=s1');
    mount();
    const x = current!;
    expect(x.scope).toEqual({ task: 2, model: null });
    expect(x.lens).toBe('sa-1');
    expect(x.sub).toBe('sa-1');
    expect(x.key).toBe('sa-1|2|');
    expect(x.lensLabel).toContain('Explore');
    expect(x.scopedMap.events.length).toBeGreaterThan(0);
    expect(x.map.session.id).toBe('s1:sa-1');
    expect(x.map.events.length).toBeGreaterThan(0);
    expect(x.map.events.length).toBeLessThanOrEqual(x.scopedMap.events.length);
  });

  it('shows an empty replay when the lensed agent has no events in scope', () => {
    window.history.replaceState(null, '', '/?task=1&sub=sa-1&ss=s1');
    mount();
    const x = current!;
    expect(x.lens).toBe('sa-1');
    expect(x.sub).toBe('sa-1');
    expect(x.scopedMap.events.length).toBeGreaterThan(0);
    expect(x.map.events).toEqual([]);
    expect(x.map.agents).toEqual([]);
    expect(x.map.prs).toEqual([]);
    expect(x.lensLabel).toContain('Explore');
  });

  it('falls back to the main lens for a main or unknown sub param', async () => {
    window.history.replaceState(null, '', '/?sub=unknown-agent');
    mount();
    expect(current!.lens).toBe('main');
    expect(current!.sub).toBeNull();
    // An unowned param is stamped with this session.
    await waitFor(() => window.location.search.includes('ss=s1'), 'owner stamped');
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(current!.lens).toBe('main');

    act(() => root!.unmount());
    host?.remove();
    window.history.replaceState(null, '', '/?sub=main');
    mount();
    expect(current!.lens).toBe('main');
    expect(current!.sub).toBeNull();
    await waitFor(() => window.location.search.includes('ss=s1'), 'main sub owner stamped');
  });

  it('clears a scope owned by another session', async () => {
    window.history.replaceState(null, '', '/?task=1&model=claude-opus-5&ss=other');
    mount();
    await waitFor(
      () =>
        !window.location.search.includes('task=') &&
        !window.location.search.includes('ss=') &&
        !window.location.search.includes('model='),
      'stale scope cleared'
    );
    expect(current!.scope).toEqual({ task: null, model: null });
    expect(current!.lens).toBe('main');
  });

  it('stamps an unowned scope with the current session', async () => {
    window.history.replaceState(null, '', '/?task=1');
    mount();
    expect(current!.scope).toEqual({ task: 1, model: null });
    await waitFor(() => window.location.search.includes('ss=s1'), 'owner stamped');
    expect(current!.scope).toEqual({ task: 1, model: null });
  });

  it('drops unknown task and model params from the URL', async () => {
    window.history.replaceState(null, '', '/?task=99&model=claude-opus-5&ss=s1');
    mount();
    expect(current!.scope).toEqual({ task: null, model: 'claude-opus-5' });
    await waitFor(
      () =>
        !window.location.search.includes('task=99') &&
        window.location.search.includes('model=claude-opus-5') &&
        window.location.search.includes('ss=s1'),
      'unknown task dropped'
    );
    act(() => root!.unmount());
    host?.remove();

    window.history.replaceState(null, '', '/?model=nope&ss=s1');
    mount();
    expect(current!.scope).toEqual({ task: null, model: null });
    await waitFor(
      () => !window.location.search.includes('model=') && !window.location.search.includes('ss='),
      'unknown model dropped'
    );
  });

  it('updates the URL from setScope, setLens and clearAll, dropping empty lenses', async () => {
    window.history.replaceState(null, '', '/?task=2&sub=sa-1&ss=s1');
    mount();
    expect(current!.lens).toBe('sa-1');

    // The same task still has events for the open subagent: keep its lens.
    await act(async () => {
      current!.setScope({ task: 2, model: null });
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(current!.lens).toBe('sa-1');
    expect(window.location.search).toContain('sub=sa-1');

    // Moving to a task with no events for the subagent closes the lens.
    await act(async () => {
      current!.setScope((prev) => ({ ...prev, task: 1 }));
    });
    await waitFor(
      () => current!.lens === 'main' && !window.location.search.includes('sub='),
      'empty lens dropped'
    );
    expect(current!.scope.task).toBe(1);
    expect(window.location.search).toContain('task=1');

    // A functional update sets a model and keeps the session owner.
    await act(async () => {
      current!.setScope((prev) => ({ ...prev, model: 'claude-opus-5' }));
    });
    await waitFor(
      () => current!.scope.model === 'claude-opus-5' && window.location.search.includes('model=claude-opus-5'),
      'model set'
    );

    // clearLens closes an open lens while keeping the new scope.
    await act(async () => {
      current!.setLens('sa-1');
    });
    await waitFor(() => current!.lens === 'sa-1' && window.location.search.includes('sub=sa-1'), 'lens set');
    await act(async () => {
      current!.setScope({ task: 2, model: 'claude-opus-5' }, { clearLens: true });
    });
    await waitFor(() => current!.lens === 'main' && !window.location.search.includes('sub='), 'lens cleared');

    // Returning to main clears the lens, and clearAll resets everything.
    await act(async () => {
      current!.setLens('sa-1');
    });
    await waitFor(() => current!.lens === 'sa-1', 'lens set again');
    await act(async () => {
      current!.setLens('main');
    });
    await waitFor(() => current!.lens === 'main' && !window.location.search.includes('sub='), 'back to main');

    await act(async () => {
      current!.clearAll();
    });
    await waitFor(
      () => {
        const s = window.location.search;
        return !s.includes('task=') && !s.includes('model=') && !s.includes('sub=') && !s.includes('ss=');
      },
      'Scope cleared'
    );
    expect(current!.scope).toEqual({ task: null, model: null });
  });

  it('keeps the session owner when clearing an empty scope with no lens', async () => {
    window.history.replaceState(null, '', '/?task=2&sub=sa-1&ss=s1');
    mount();
    await act(async () => {
      current!.setLens('main');
    });
    await waitFor(() => current!.lens === 'main', 'main lens');
    // Scope task 2 is still set, so the owner stays stamped.
    expect(window.location.search).toContain('ss=s1');

    await act(async () => {
      current!.setScope({ task: null, model: null });
    });
    await waitFor(() => !window.location.search.includes('ss='), 'empty scope clears owner');
  });
});
