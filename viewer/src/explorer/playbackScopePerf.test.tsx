import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import { playbackReducer, type PlaybackState } from '@/core/playback';
import { usePlaybackWindow } from './usePlaybackWindow';
import { useExplorerScope, type ExplorerScope } from './useExplorerScope';
import type { Scope } from '@/core/sessionScope';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const MAP: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 's-pb',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['mA'],
  },
  totals: {},
  agents: [
    { id: 'main', kind: 'main' },
    { id: 'sa-1', parent: 'main', kind: 'subagent' },
  ],
  events: Array.from({ length: 100 }, (_, i) => ({
    seq: i,
    t: i * 1000,
    kind: i === 0 || i === 50 ? 'user' : 'edit',
    agent: i < 60 ? 'main' : 'sa-1',
    model: i % 2 === 0 ? 'mA' : 'mB',
    in: 5,
    out: 2,
  })),
});

describe('playbackReducer advance action', () => {
  const base: PlaybackState = { p: 2, n: 10, playing: true, speedIdx: 0, acc: 0 };

  it('advances integer steps without acc and stops at the end', () => {
    expect(playbackReducer(base, { type: 'advance', steps: 3 })).toEqual({
      ...base, p: 5, acc: 0, playing: true,
    });
    expect(playbackReducer({ ...base, p: 8 }, { type: 'advance', steps: 50 })).toEqual({
      ...base, p: 9, acc: 0, playing: false,
    });
    const paused = { ...base, playing: false };
    expect(playbackReducer(paused, { type: 'advance', steps: 3 })).toBe(paused);
    expect(playbackReducer(base, { type: 'advance', steps: 0 })).toBe(base);
  });
});

// --- controlled rAF --------------------------------------------------------
let frames: FrameRequestCallback[] = [];
const raf = vi.fn((cb: FrameRequestCallback) => {
  frames.push(cb);
  return frames.length;
});
const caf = vi.fn();

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  frames = [];
  raf.mockClear();
  caf.mockClear();
  vi.stubGlobal('requestAnimationFrame', raf);
  vi.stubGlobal('cancelAnimationFrame', caf);
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
});

function runFrame(t: number) {
  const cb = frames.shift();
  if (!cb) throw new Error('no frame scheduled');
  act(() => cb(t));
}

describe('usePlaybackWindow rAF integer-step dispatch (C1 / T2C-16)', () => {
  it('accumulates fractional ms in a ref and re-renders only on integer event steps', () => {
    let renders = 0;
    let current: ReturnType<typeof usePlaybackWindow> | null = null;
    function Host() {
      renders++;
      current = usePlaybackWindow(MAP);
      return <output data-testid="p">{current.pb.p}</output>;
    }
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => root!.render(<Host />));

    // Switch from default 4x (speedIdx 1) to 1x (speedIdx 0).
    act(() => {
      current!.dispatch({ type: 'cycleSpeed' }); // 1 -> 2 (16x)
      current!.dispatch({ type: 'cycleSpeed' }); // 2 -> 0 (1x)
    });
    act(() => {
      current!.dispatch({ type: 'play' });
    });
    const rendersAfterPlay = renders;
    const pBefore = current!.pb.p;

    // 10 frames x 16ms = 160ms wall at 1x => 160/220 = 0.727 events < 1 step:
    // ZERO reducer dispatches -> ZERO extra renders.
    for (let i = 1; i <= 10; i++) runFrame(i * 16);
    expect(current!.pb.p).toBe(pBefore);
    expect(renders - rendersAfterPlay).toBe(0);

    // Advance to 440ms wall at 1x => 2 integer steps total (440/220 = 2): at most 2 more p updates.
    for (let i = 11; i <= 28; i++) runFrame(i * 16); // last t = 448ms
    const pAfter = current!.pb.p;
    expect(pAfter).toBeGreaterThan(pBefore);
    expect(renders - rendersAfterPlay).toBeLessThanOrEqual(3);
  });
});

// --- useExplorerScope functional setScope (T2C-22 / C4) ---------------------

const SCOPE_MAP: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: { id: 's1', agentTool: 'claude-code', startedAt: '2026-09-10T01:00:00Z', models: ['mA', 'mB'] },
  totals: {},
  agents: [
    { id: 'main', kind: 'main' },
    { id: 'sa-1', parent: 'main', kind: 'subagent' },
  ],
  events: [
    { seq: 0, t: 0, kind: 'user', agent: 'main' },
    { seq: 1, t: 100, kind: 'llm', agent: 'main', model: 'mA', in: 5, out: 2 },
    { seq: 2, t: 200, kind: 'edit', agent: 'main', model: 'mA', tool: 'Edit' },
    { seq: 3, t: 300, kind: 'user', agent: 'main' },
    { seq: 4, t: 400, kind: 'llm', agent: 'main', model: 'mB', in: 5, out: 2 },
    { seq: 5, t: 500, kind: 'edit', agent: 'main', model: 'mB', tool: 'Edit' },
    { seq: 6, t: 600, kind: 'edit', agent: 'sa-1', model: 'mB', tool: 'Edit' },
  ],
});

let scopeCurrent: ExplorerScope | null = null;

function ScopeProbe() {
  scopeCurrent = useExplorerScope('s1', SCOPE_MAP);
  return <output data-testid="sc">{JSON.stringify(scopeCurrent.scope)}</output>;
}

async function mountScope() {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root!.render(
      <NuqsAdapter>
        <ScopeProbe />
      </NuqsAdapter>
    );
  });
}

async function waitFor(check: () => boolean, label: string, timeout = 3000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}: scope=${JSON.stringify(scopeCurrent?.scope)} url=${window.location.search}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
  }
}

describe('useExplorerScope functional setScope queueing (T2C-22 / C4)', () => {
  it('keeps both task and model when two functional setScope calls run in one act', async () => {
    window.history.replaceState(null, '', '/');
    await mountScope();
    await act(async () => {
      scopeCurrent!.setScope((s) => ({ ...s, task: 2 }));
      scopeCurrent!.setScope((s) => ({ ...s, model: 'mB' }));
    });
    await waitFor(
      () => scopeCurrent!.scope.task === 2 && scopeCurrent!.scope.model === 'mB',
      'both task and model scope applied'
    );
    const qs = new URLSearchParams(window.location.search);
    expect(qs.get('task')).toBe('2');
    expect(qs.get('model')).toBe('mB');
  });

  it('toggling task twice from functional prev returns to unset without stale overwrite', async () => {
    window.history.replaceState(null, '', '/');
    await mountScope();
    const toggle: (s: Scope) => Scope = (s) => ({ ...s, task: s.task === 1 ? null : 1 });
    await act(async () => {
      scopeCurrent!.setScope(toggle);
      scopeCurrent!.setScope(toggle);
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80));
    });
    expect(scopeCurrent!.scope.task).toBeNull();
  });

  it('drops or keeps an open lens using short-circuit scopeHasAgentEvent', async () => {
    window.history.replaceState(null, '', '/');
    await mountScope();
    await act(async () => {
      scopeCurrent!.setLens('sa-1');
    });
    await waitFor(() => scopeCurrent!.sub === 'sa-1', 'lens sa-1 open');

    // Model mA only matches main events (and user prompts, which are agent=main here):
    // sa-1 has NO event in model mA -> lens closes.
    await act(async () => {
      scopeCurrent!.setScope((s) => ({ ...s, model: 'mA' }));
    });
    await waitFor(() => scopeCurrent!.sub === null, 'lens closed when agent absent in new scope');

    await act(async () => {
      scopeCurrent!.setLens('sa-1');
    });
    await waitFor(() => scopeCurrent!.sub === 'sa-1', 'lens re-opened');
    // Scope task 2 (second user prompt onward has sa-1 edit at seq 4) contains sa-1 -> kept.
    await act(async () => {
      scopeCurrent!.setScope((s) => ({ ...s, task: 2, model: null }));
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80));
    });
    expect(scopeCurrent!.sub).toBe('sa-1');

    // Explicit clearLens option always closes lens even when agent is in scope.
    await act(async () => {
      scopeCurrent!.setScope((s) => ({ ...s, task: 2 }), { clearLens: true });
    });
    await waitFor(() => scopeCurrent!.sub === null, 'clearLens option closes open lens');
  });
});
