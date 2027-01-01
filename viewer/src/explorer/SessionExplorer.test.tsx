import { act } from 'react';
import { actWaitFor } from '@/testUtils';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionExplorerSessionSchema,
  sessionMapSchema,
  type SessionMap,
} from '@/core/schema';
import { SessionExplorerError } from '@/data/errors';
import {
  useSessionExplorerMap,
  useSessionExplorerSessions,
  useSessionExplorerStatus,
} from '@/data/hooks';
import { SessionExplorer } from './SessionExplorer';

vi.mock('@/data/hooks', () => ({
  useSessionExplorerSessions: vi.fn(),
  useSessionExplorerMap: vi.fn(),
  useSessionExplorerStatus: vi.fn(),
}));
vi.mock('./PromptImages', () => ({
  PromptImages: () => <div data-testid="prompt-images" />,
}));

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class FakeResizeObserver implements ResizeObserver {
  constructor(private readonly cb: ResizeObserverCallback) {}
  observe(target: Element): void {
    this.cb(
      [{ target, contentRect: { width: 800, height: 300 } } as ResizeObserverEntry],
      this
    );
  }
  unobserve(): void {}
  disconnect(): void {}
}

const map: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:s1',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['claude-opus-5'],
    outcome: 'verified',
  },
  totals: { calls: 2, requests: 1, costUsd: 0.25 },
  repos: [{ id: 'r0', name: 'backend', remote: 'org/backend' }],
  files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 1, op: 'edit' }],
  agents: [
    { id: 'main', parent: null, kind: 'main', cost: 0.25, calls: 2 },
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
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 10 },
    {
      seq: 1,
      t: 1_000,
      agent: 'main',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 2,
      t: 2_000,
      agent: 'main',
      kind: 'error',
      err: true,
      source: 'llm',
      errClass: 'timeout',
    },
    { seq: 3, t: 3_000, agent: 'main', kind: 'user', chars: 12 },
    {
      seq: 4,
      t: 4_000,
      agent: 'sa-1',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    { seq: 5, t: 5_000, agent: 'main', kind: 'llm', err: false, model: 'claude-opus-5', cost: 0.25 },
  ],
});

const emptyMap: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:s1',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 0,
  },
  totals: { calls: 0, requests: 0 },
  repos: [],
  files: [],
  agents: [],
  events: [],
});

const row1 = sessionExplorerSessionSchema.parse({
  sessionId: 'local:claude-code:s1',
  startedAt: '2026-09-10T01:00:00Z',
  durationMs: 60_000,
  agentTool: 'claude-code',
  repos: ['backend'],
  calls: 2,
  userTurns: 2,
  costUsd: 0.25,
  sessionTitle: 'First task',
});

const row2 = sessionExplorerSessionSchema.parse({
  sessionId: 'local:claude-code:s2',
  startedAt: '2026-09-09T01:00:00Z',
  durationMs: 30_000,
  agentTool: 'codex',
  repos: ['cli'],
  calls: 1,
  userTurns: 1,
  costUsd: 0.05,
  sessionTitle: 'Second task',
});

function listState(over: Record<string, unknown> = {}) {
  return {
    data: { pages: [{ sessions: [row1, row2], hasMore: false, nextCursor: null }] },
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    hasNextPage: false,
    isFetchingNextPage: false,
    fetchNextPage: vi.fn(),
    ...over,
  };
}

function mapState(over: Record<string, unknown> = {}) {
  return {
    data: map,
    isLoading: false,
    isError: false,
    error: null,
    unavailable: new Set<string>(),
    retry: vi.fn(),
    ...over,
  };
}

let listReturn: ReturnType<typeof listState>;
let mapReturn: ReturnType<typeof mapState>;

let host: HTMLDivElement | null = null;
let root: Root | null = null;
let client: QueryClient;

beforeEach(() => {
  vi.mocked(useSessionExplorerSessions).mockReset();
  vi.mocked(useSessionExplorerMap).mockReset();
  vi.mocked(useSessionExplorerStatus).mockReset();
  vi.mocked(useSessionExplorerStatus).mockReturnValue({ data: undefined } as never);
  listReturn = listState();
  mapReturn = mapState();
  vi.mocked(useSessionExplorerSessions).mockImplementation(
    () => listReturn as never
  );
  vi.mocked(useSessionExplorerMap).mockImplementation(
    () => mapReturn as never
  );
  const raf = vi.fn(() => 1);
  vi.stubGlobal('requestAnimationFrame', raf);
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  const fakeCtx = new Proxy(
    {},
    {
      get(target, prop) {
        if (typeof prop === 'symbol') return undefined;
        if (prop in target) return (target as Record<string, unknown>)[prop];
        return () => undefined;
      },
      set(target, prop, value) {
        (target as Record<string, unknown>)[String(prop)] = value;
        return true;
      },
    }
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
    fakeCtx as unknown as CanvasRenderingContext2D
  );
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
  Element.prototype.scrollIntoView = () => undefined;
  window.history.replaceState(null, '', '/');
  localStorage.clear();
  client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
  localStorage.clear();
});

async function mountExplorer(
  props: Partial<Parameters<typeof SessionExplorer>[0]> = {}
) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  await act(async () => {
    root!.render(
      <QueryClientProvider client={client}>
        <NuqsAdapter>
          <SessionExplorer windowKey="mtd" {...props} />
        </NuqsAdapter>
      </QueryClientProvider>
    );
  });
  return {
    host: target,
    unmount: () => {
      act(() => root!.unmount());
      target.remove();
      if (host === target) {
        host = null;
        root = null;
      }
    },
  };
}

const clickAsync = async (el: Element | null) => {
  if (!el) throw new Error('missing element');
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

// nuqs writes URL updates inside transitions, which can settle after the
// triggering act() resolves; wait for the query string rather than racing it.
async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  return actWaitFor(check, label, timeout);
}

describe('SessionExplorer', () => {
  it('shows the skeleton while the session list is loading', async () => {
    listReturn = listState({ isLoading: true, data: undefined });
    const view = await mountExplorer();
    expect(view.host.querySelector('input[aria-label="Filter sessions"]')).toBeNull();
    expect(view.host.textContent).not.toContain('First task');
    view.unmount();
  });

  it('shows the list error state and retries', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const refetch = vi.fn();
    listReturn = listState({ isError: true, error: new Error('boom'), refetch, data: undefined });
    const view = await mountExplorer();
    expect(view.host.textContent).toContain('Could not load sessions');
    const retry = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Try again'
    );
    expect(retry).toBeDefined();
    await clickAsync(retry ?? null);
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(errorSpy).toHaveBeenCalled();
    view.unmount();
  });

  it('shows the empty state with the window select and optional action', async () => {
    listReturn = listState({ data: { pages: [{ sessions: [], hasMore: false, nextCursor: null }] } });
    const onWindowChange = vi.fn();
    const view = await mountExplorer({
      onWindowChange,
      emptyAction: <button>Open a map file</button>,
    });
    expect(view.host.textContent).toContain('No session maps yet');
    expect(view.host.querySelector('button[aria-label="Select time window"]')).not.toBeNull();
    expect(view.host.textContent).toContain('Open a map file');
    view.unmount();
  });

  it('renders the list, the selected session replay and switches sidebar modes', async () => {
    const view = await mountExplorer();
    expect(view.host.textContent).toContain('First task');
    expect(view.host.textContent).toContain('Second task');
    expect(view.host.querySelector('svg[role="img"]')).not.toBeNull();
    expect(view.host.querySelector('section[aria-label="Timeline"]')).not.toBeNull();
    expect(view.host.textContent).toContain('Verified');

    // Open the first session: the sidebar switches to the session card.
    const openFirst = Array.from(
      view.host.querySelectorAll('button[aria-label^="Open "]')
    ).find((b) => b.getAttribute('aria-label')?.includes('First task'));
    expect(openFirst).toBeDefined();
    await clickAsync(openFirst ?? null);
    expect(view.host.textContent).toContain('All sessions');
    const allSessions = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('All sessions')
    );
    expect(allSessions).toBeDefined();
    await clickAsync(allSessions ?? null);
    expect(view.host.querySelector('input[aria-label="Filter sessions"]')).not.toBeNull();

    // Collapse → rail; expand restores the sidebar.
    const collapse = view.host.querySelector(
      'button[aria-label="Collapse sidebar"]'
    );
    expect(collapse).not.toBeNull();
    await clickAsync(collapse);
    const rail = view.host.querySelector('button[aria-label^="Show sidebar"]');
    expect(rail).not.toBeNull();
    await clickAsync(rail);
    expect(view.host.querySelector('button[aria-label="Collapse sidebar"]')).not.toBeNull();
    view.unmount();
  });

  it('selects a session from the list and handles search input', async () => {
    const view = await mountExplorer();
    const rows = Array.from(
      view.host.querySelectorAll('nav[aria-label="Sessions with maps"] button[aria-current]')
    );
    expect(rows.length).toBeGreaterThan(0);
    const second = Array.from(
      view.host.querySelectorAll('button')
    ).find((b) => b.textContent?.includes('Second task'));
    expect(second).not.toBeNull();
    await clickAsync(second ?? null);
    await waitFor(() => window.location.search.includes('session='), 'session param');
    expect(window.location.search).toContain('session=');
    expect(vi.mocked(useSessionExplorerMap).mock.calls.length).toBeGreaterThan(0);

    const input = view.host.querySelector(
      'input[aria-label="Filter sessions"]'
    ) as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value'
    )?.set;
    await act(async () => {
      setter?.call(input, 'billing');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await waitFor(
      () => window.location.search.includes('sq=billing'),
      'search param'
    );
    expect(window.location.search).toContain('sq=billing');
    view.unmount();
  });

  it('shows the map error copy for every error kind and retries generic failures', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    const retry = vi.fn();
    mapReturn = mapState({ isError: true, error: new Error('boom'), retry });
    const generic = await mountExplorer();
    expect(generic.host.textContent).toContain('Could not load this session map');
    const retryButton = Array.from(generic.host.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Try again'
    );
    expect(retryButton).toBeDefined();
    await clickAsync(retryButton ?? null);
    expect(retry).toHaveBeenCalledTimes(1);
    generic.unmount();

    mapReturn = mapState({
      isError: true,
      error: new SessionExplorerError('missing', 'not_found'),
    });
    const missing = await mountExplorer();
    expect(missing.host.textContent).toContain('Map not available');
    expect(
      Array.from(missing.host.querySelectorAll('button')).some(
        (b) => b.textContent?.trim() === 'Try again'
      )
    ).toBe(false);
    missing.unmount();

    mapReturn = mapState({
      isError: true,
      error: new SessionExplorerError('old', 'unsupported_schema'),
    });
    const unsupported = await mountExplorer();
    expect(unsupported.host.textContent).toContain(
      'This session map needs a newer page'
    );
    unsupported.unmount();
    expect(errorSpy).toHaveBeenCalled();
  });

  it('shows the map skeleton while the map is loading', async () => {
    mapReturn = mapState({ isLoading: true, data: undefined });
    const view = await mountExplorer();
    expect(view.host.querySelector('svg[role="img"]')).toBeNull();
    expect(view.host.textContent).not.toContain('Verified');
    expect(view.host.textContent).toContain('First task');
    view.unmount();
  });

  it('renders an empty-events session without dock or side panels', async () => {
    mapReturn = mapState({ data: emptyMap });
    const view = await mountExplorer();
    expect(view.host.textContent).toContain('Nothing recorded in this session');
    expect(view.host.querySelector('section[aria-label="Timeline"]')).toBeNull();
    view.unmount();
  });

  it('keeps a deep-linked session outside the first page instead of opening sessions[0]', async () => {
    const deepId = 'local:claude-code:s75-outside-page';
    window.history.replaceState(null, '', `/?session=${encodeURIComponent(deepId)}`);
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    mapReturn = mapState({
      isError: true,
      data: undefined,
      error: new SessionExplorerError('missing', 'not_found'),
    });
    const view = await mountExplorer();
    expect(vi.mocked(useSessionExplorerMap).mock.lastCall?.[0]).toBe(deepId);
    expect(view.host.textContent).toContain('Map not available');
    expect(errorSpy.mock.calls.some((c) => c[0] === 'session explorer: map failed')).toBe(false);
    view.unmount();

    errorSpy.mockClear();
    mapReturn = mapState({ data: { ...map, session: { ...map.session, id: deepId } } });
    const ok = await mountExplorer();
    expect(vi.mocked(useSessionExplorerMap).mock.lastCall?.[0]).toBe(deepId);
    expect(ok.host.querySelector('svg[role="img"]')).not.toBeNull();
    expect(errorSpy.mock.calls.some((c) => c[0] === 'session explorer: map failed')).toBe(false);
    ok.unmount();
  });

  it('shows live scan progress and scan failure copy in the empty state', async () => {
    listReturn = listState({ data: { pages: [{ sessions: [], hasMore: false, nextCursor: null }] } });
    vi.mocked(useSessionExplorerStatus).mockReturnValue({
      data: { build: { running: true, found: 12, built: 5, failed: 1, error: null } },
    } as never);
    const running = await mountExplorer();
    expect(running.host.textContent).toContain('Scanning for session maps…');
    expect(running.host.textContent).toContain('found 12, built 5, failed 1');
    running.unmount();

    vi.mocked(useSessionExplorerStatus).mockReturnValue({
      data: { build: { running: false, found: 12, built: 5, failed: 1, error: 'RuntimeError' } },
    } as never);
    const failed = await mountExplorer();
    expect(failed.host.textContent).toContain('Background scan failed (RuntimeError)');
    expect(failed.host.textContent).not.toContain('Scanning for session maps…');
    failed.unmount();
  });

  it('keeps ?at= in the URL, syncs playhead to URL on steps, and never loops or pulls back', async () => {
    window.history.replaceState(
      null,
      '',
      `/?session=${encodeURIComponent(row1.sessionId)}&at=2`
    );
    const view = await mountExplorer();
    expect(view.host.querySelector('svg[role="img"]')).not.toBeNull();
    // Allow the initial deep-link seek to land on seq=2 (index 2).
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(new URLSearchParams(window.location.search).get('at')).toBe('2');
    expect(window.location.search).toContain('session=');

    const region = view.host.querySelector('[role="region"][aria-label^="Session replay"]')!;
    expect(region).not.toBeNull();
    // Initial playhead was index 5; deep link moved it to index 2 (seq 2), so
    // ArrowRight must land on seq 3 (proves the deep-link seek happened).
    act(() => {
      region.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    });
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '3', 'at updated to 3');
    expect(window.location.search).toContain('session=');

    // Stepping back updates at back to 2 rather than being pulled back to 3.
    act(() => {
      region.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    });
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '2', 'at updated back to 2');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 400));
    });
    expect(new URLSearchParams(window.location.search).get('at')).toBe('2');
    view.unmount();
  });

  it('canonicalises a missing ?at= target to the resolved event seq in URL', async () => {
    window.history.replaceState(
      null,
      '',
      `/?session=${encodeURIComponent(row1.sessionId)}&at=999`
    );
    const view = await mountExplorer();
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '5', 'clamped at written to URL');
    expect(window.location.search).toContain('session=');
    view.unmount();
  });

  it('leaves a plain session URL clean of at even after stepping', async () => {
    window.history.replaceState(null, '', `/?session=${encodeURIComponent(row1.sessionId)}`);
    const view = await mountExplorer();
    expect(view.host.querySelector('svg[role="img"]')).not.toBeNull();
    const region = view.host.querySelector('[role="region"][aria-label^="Session replay"]')!;
    act(() => {
      region.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 350));
    });
    expect(new URLSearchParams(window.location.search).has('at')).toBe(false);
    view.unmount();
  });

  it('clicking an Error row keeps button focus and pressing X/R on it jumps to error and retry', async () => {
    const errMap: SessionMap = sessionMapSchema.parse({
      ...map,
      events: [
        { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 5 },
        { seq: 1, t: 1_000, agent: 'main', kind: 'exec', tool: 'Bash', err: true, errClass: 'exit_code' },
        { seq: 2, t: 2_000, agent: 'main', kind: 'edit', tool: 'Edit', err: false },
        { seq: 3, t: 3_000, agent: 'main', kind: 'edit', tool: 'Edit', err: false, retryOf: 1, attempt: 2 },
        { seq: 4, t: 4_000, agent: 'main', kind: 'exec', tool: 'Bash', err: true, errClass: 'timeout' },
      ],
    });
    mapReturn = mapState({ data: errMap });
    window.history.replaceState(null, '', `/?session=${encodeURIComponent(row1.sessionId)}&at=0`);
    const view = await mountExplorer();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    const errTab = Array.from(view.host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (t) => t.textContent?.includes('Errors')
    );
    expect(errTab).toBeDefined();
    await clickAsync(errTab ?? null);
    await waitFor(
      () => view.host.querySelectorAll('aside button[aria-label*="at event"]').length === 2,
      'error rows rendered'
    );

    const rowBtn = Array.from(
      view.host.querySelectorAll<HTMLButtonElement>('aside button[aria-label*="at event"]')
    ).find((b) => b.getAttribute('aria-label')?.endsWith('at event 1'))!;
    expect(rowBtn).toBeDefined();
    act(() => {
      rowBtn.focus();
      rowBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '1', 'seeked to error seq 1');
    expect(document.activeElement).toBe(rowBtn);

    // X bubbles from the focused sidebar button to the sidebar keydown handler -> replay jump('err').
    act(() => {
      rowBtn.dispatchEvent(new KeyboardEvent('keydown', { key: 'x', bubbles: true, cancelable: true }));
    });
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '4', 'X jumped to next error seq 4');
    expect(document.activeElement).toBe(rowBtn);

    // R jumps to the retry event (retryOf set, seq 3).
    act(() => {
      rowBtn.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', bubbles: true, cancelable: true }));
    });
    await waitFor(() => new URLSearchParams(window.location.search).get('at') === '3', 'R jumped to retry seq 3');
    expect(document.activeElement).toBe(rowBtn);
    view.unmount();
  });

  it('handles a list with more pages and a search with no matches', async () => {
    const fetchNextPage = vi.fn();
    listReturn = listState({
      data: { pages: [{ sessions: [row1], hasMore: true, nextCursor: 'c1' }] },
      hasNextPage: true,
      fetchNextPage,
    });
    const view = await mountExplorer();
    const more = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Load more sessions'
    );
    expect(more).toBeDefined();
    await clickAsync(more ?? null);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
    view.unmount();

    window.history.replaceState(null, '', '/?sq=nomatch');
    listReturn = listState({
      data: { pages: [{ sessions: [], hasMore: false, nextCursor: null }] },
    });
    const empty = await mountExplorer();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 350));
    });
    expect(empty.host.textContent).toContain('No sessions match this filter');
    empty.unmount();
  });
});


describe('main session list consistency (T2C-13)', () => {
  it('filters subagent/helper rows at the shared sessions source so selectedId, listIds and header agree', async () => {
    const subRow = { ...row1, sessionId: 'local:claude-code:sub-x', role: 'subagent', calls: 5 };
    const helpRow = { ...row1, sessionId: 'local:claude-code:help-x', role: 'helper', calls: 4 };
    const rootRow = { ...row2, sessionId: 'local:claude-code:root-y', role: 'root', calls: 3 };
    listReturn = listState({
      data: { pages: [{ sessions: [subRow, helpRow, rootRow], hasMore: false, nextCursor: null }] },
    });
    const view = await mountExplorer();
    const mockedMap = vi.mocked(useSessionExplorerMap);
    await waitFor(
      () => mockedMap.mock.lastCall?.[0] === 'local:claude-code:root-y',
      'selectedId falls back to main session'
    );
    const lastArgs = mockedMap.mock.lastCall!;
    expect(lastArgs[1]).toEqual(['local:claude-code:root-y']);
    view.unmount();

    window.history.replaceState(null, '', '/?session=local:claude-code:sub-x');
    const view2 = await mountExplorer();
    await waitFor(
      () => vi.mocked(useSessionExplorerMap).mock.lastCall?.[0] === 'local:claude-code:root-y',
      'URL session pointing at subagent also falls back to visible main session'
    );
    expect(vi.mocked(useSessionExplorerMap).mock.lastCall?.[1]).toEqual(['local:claude-code:root-y']);
    view2.unmount();
  });
});
