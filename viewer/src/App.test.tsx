import { act, type ReactNode } from 'react';
import { actWaitFor } from '@/testUtils';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { App } from './App';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const h = vi.hoisted(() => {
  const makeSource = (id: string, label: string) => ({
    id,
    label,
    status: vi.fn(async () => ({
      success: true,
      available: true,
      mapCount: 2,
      latestSessionDate: null,
    })),
    sessions: vi.fn(async () => ({
      success: true,
      sessions: [],
      nextCursor: null,
      hasMore: false,
    })),
    maps: vi.fn(async () => ({ success: true, expiresIn: 300, maps: [] })),
    fetchMap: vi.fn(async () => {
      throw new Error('unused');
    }),
  });
  return {
    makeSource,
    demo: makeSource('demo', 'Demo sessions'),
    server: makeSource('http:', 'Local sessions'),
    filesBase: makeSource('files:0', 'Opened files'),
    filesState: { id: 'files:0', size: 0 },
    addFiles: vi.fn(),
    probeServer: vi.fn(),
    useAccount: vi.fn(),
  };
});

const filesSource = {
  ...h.filesBase,
  get id() {
    return h.filesState.id;
  },
  get size() {
    return h.filesState.size;
  },
  addFiles: h.addFiles,
};

vi.mock('@/data/httpSource', () => ({
  probeServer: h.probeServer,
  httpSource: (base: string) => ({ ...h.server, id: `http:${base}` }),
}));
vi.mock('@/data/demoSource', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  demoSource: () => h.demo,
}));
vi.mock('@/data/fileSource', () => ({ fileSource: () => filesSource }));

vi.mock('@/app/AccountGate', () => ({
  useAccount: h.useAccount,
  AccountChip: ({ base }: { base: string; state?: unknown }) => (
    <div data-testid="account-chip" data-base={base} />
  ),
  WelcomeGate: ({ base, state }: { base: string; state?: unknown }) =>
    state ? <div data-testid="welcome-gate" data-base={base} /> : null,
}));

vi.mock('@/explorer/SessionExplorer', async () => {
  const { useSessionMapSource } = await import('@/data/SourceContext');
  return {
    SessionExplorer: (props: {
      windowKey: string;
      onWindowChange: (key: string) => void;
      emptyAction?: ReactNode;
    }) => {
      const source = useSessionMapSource();
      return (
        <div
          data-testid="explorer"
          data-source={source.id}
          data-window={props.windowKey}
        >
          <button data-testid="win-30d" onClick={() => props.onWindowChange('30d')}>
            30d
          </button>
          <button data-testid="win-all" onClick={() => props.onWindowChange('all')}>
            all
          </button>
          <div data-testid="empty-action">{props.emptyAction}</div>
        </div>
      );
    },
  };
});

vi.mock('@/explorer/SessionExplorerStates', () => ({
  SessionExplorerSkeleton: () => <div data-testid="skeleton" />,
}));

vi.mock('@/app/PlatformBanner', async () => {
  const { useSampleMode } = await import('@/app/sampleMode');
  return {
    PlatformBanner: () => {
      const sample = useSampleMode();
      return (
        <div
          data-testid="platform-banner"
          data-active={String(sample.active)}
          data-can-exit={String(sample.canExit)}
        >
          <button data-testid="banner-show" onClick={sample.show}>
            show
          </button>
          <button data-testid="banner-exit" onClick={sample.exit}>
            exit
          </button>
        </div>
      );
    },
  };
});

let host: HTMLDivElement | null = null;
let root: Root | null = null;

function renderApp() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } },
  });
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() =>
    root!.render(
      <QueryClientProvider client={client}>
        <NuqsAdapter>
          <App />
        </NuqsAdapter>
      </QueryClientProvider>
    )
  );
  const q = (sel: string) => target.querySelector(sel) as HTMLElement | null;
  const click = (el: Element) => {
    act(() => {
      el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
  };
  const button = (text: string) =>
    Array.from(target.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === text
    ) as HTMLButtonElement | undefined;
  return {
    host: target,
    q,
    click,
    button,
    text: () => target.textContent ?? '',
    explorer: () => q('[data-testid="explorer"]'),
    setFilesAndChange(files: File[]) {
      const input = target.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(input, 'files', { configurable: true, value: files });
      act(() => {
        input.dispatchEvent(new Event('change', { bubbles: true }));
      });
    },
  };
}

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  return actWaitFor(check, label, timeout);
}

function dragEvent(type: string, files: File[] = []): Event {
  const e = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(e, 'dataTransfer', {
    configurable: true,
    value: { types: ['Files'], files, dropEffect: '' },
  });
  return e;
}

function resetFiles() {
  h.filesState.id = 'files:0';
  h.filesState.size = 0;
}

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  document.documentElement.className = '';
  localStorage.clear();
  resetFiles();

  h.probeServer.mockReset();
  h.probeServer.mockResolvedValue(false);
  h.useAccount.mockReset();
  h.useAccount.mockImplementation(() => ({ data: undefined }));
  h.addFiles.mockReset();
  h.addFiles.mockResolvedValue({ added: [], failed: [] });

  for (const src of [h.demo, h.server, h.filesBase]) {
    src.status.mockClear();
    src.sessions.mockClear();
    src.maps.mockClear();
    src.fetchMap.mockClear();
  }
  h.demo.status.mockResolvedValue({
    success: true,
    available: true,
    mapCount: 2,
    latestSessionDate: null,
  });
  h.server.status.mockResolvedValue({
    success: true,
    available: true,
    mapCount: 2,
    latestSessionDate: null,
  });
});

afterEach(async () => {
  // Flush all pending nuqs throttled URL updates (default ~50ms, plus batch queues)
  // before unmounting so none can fire inside the next test and clobber its URL.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 180));
  });
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  window.history.replaceState(null, '', '/');
});

describe('App', () => {
  it('probes, then shows the demo explorer, banner and demo source badge', async () => {
    const view = renderApp();
    expect(view.q('[data-testid="skeleton"]')).toBeTruthy();
    expect(view.q('[data-testid="platform-banner"]')).toBeNull();
    // The picker lives in the app bar even while probing.
    expect(view.button('Open map file')).toBeDefined();

    await waitFor(() => Boolean(view.explorer()), 'explorer');
    expect(view.q('[data-testid="skeleton"]')).toBeNull();
    expect(view.explorer()!.getAttribute('data-source')).toBe('demo');
    expect(view.explorer()!.getAttribute('data-window')).toBe('all');
    expect(view.q('[data-testid="platform-banner"]')).toBeTruthy();
    expect(view.text()).toContain('Demo sessions. Run');
    expect(view.text()).toContain('Demo sessions · 2 maps');
    expect(view.q('[data-testid="account-chip"]')).toBeNull();
    expect(view.q('[data-testid="welcome-gate"]')).toBeNull();
    expect(h.probeServer).toHaveBeenCalledWith('', expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(h.useAccount).toHaveBeenLastCalledWith('', false);
  });

  it('uses the probed local server, its account chip and the welcome gate', async () => {
    window.history.replaceState(null, '', '/?server=http://127.0.0.1:8765');
    h.probeServer.mockResolvedValue(true);
    h.useAccount.mockImplementation(() => ({
      data: { status: 'none', email: null, enabled: true },
    }));
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');
    expect(h.probeServer).toHaveBeenCalledWith('http://127.0.0.1:8765', expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(h.useAccount).toHaveBeenLastCalledWith('http://127.0.0.1:8765', true);
    expect(view.explorer()!.getAttribute('data-source')).toBe(
      'http:http://127.0.0.1:8765'
    );
    await waitFor(() => view.text().includes('Local sessions · 2 maps'), 'server badge');
    expect(view.text()).not.toContain('Demo sessions. Run');
    expect(view.q('[data-testid="account-chip"]')!.getAttribute('data-base')).toBe(
      'http://127.0.0.1:8765'
    );
    expect(view.q('[data-testid="welcome-gate"]')).toBeTruthy();
  });

  it('ignores a non-local server parameter and falls back to the demo', async () => {
    window.history.replaceState(null, '', '/?server=https://evil.example');
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');
    expect(h.probeServer).toHaveBeenCalledWith('', expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(h.useAccount).toHaveBeenLastCalledWith('', false);
    expect(view.explorer()!.getAttribute('data-source')).toBe('demo');
  });

  it('shows a dismissible warning when a non-local server parameter is ignored', async () => {
    window.history.replaceState(null, '', '/?server=http://192.0.2.10:7317');
    const view = renderApp();
    await waitFor(() => Boolean(view.q('[aria-label="Server parameter warning"]')), 'server warning');
    expect(view.text()).toContain('Ignored non-local');
    expect(h.probeServer).toHaveBeenCalledWith('', expect.objectContaining({ signal: expect.any(AbortSignal) }));
    view.click(view.q('[aria-label="Dismiss server parameter warning"]')!);
    await waitFor(
      () => !view.q('[aria-label="Server parameter warning"]'),
      'warning dismissed'
    );
  });

  it('updates ?server= base when the URL changes via history navigation', async () => {
    h.probeServer.mockResolvedValue(true);
    window.history.replaceState(null, '', '/?server=http://127.0.0.1:8765');
    const view = renderApp();
    await waitFor(
      () => view.explorer()?.getAttribute('data-source') === 'http:http://127.0.0.1:8765',
      'initial server base'
    );
    expect(h.probeServer).toHaveBeenCalledWith('http://127.0.0.1:8765', expect.objectContaining({ signal: expect.any(AbortSignal) }));

    await act(async () => {
      window.history.pushState(null, '', '/?server=http://127.0.0.1:9999');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await waitFor(
      () => view.explorer()?.getAttribute('data-source') === 'http:http://127.0.0.1:9999',
      'updated server base after URL change'
    );
    expect(h.probeServer).toHaveBeenCalledWith('http://127.0.0.1:9999', expect.objectContaining({ signal: expect.any(AbortSignal) }));

    await act(async () => {
      window.history.pushState(null, '', '/?server=https://evil.example');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await waitFor(
      () => Boolean(view.q('[aria-label="Server parameter warning"]')),
      'warning after navigating to non-local server param'
    );
    await waitFor(
      () => view.explorer()?.getAttribute('data-source') === 'http:',
      'fallback base after ignored server param'
    );
  });

  it('formats a single map count and syncs the window query parameter', async () => {
    window.history.replaceState(null, '', '/?win=30d');
    h.demo.status.mockResolvedValue({
      success: true,
      available: true,
      mapCount: 1,
      latestSessionDate: null,
    });
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');
    await waitFor(() => view.text().includes('Demo sessions · 1 map'), 'badge count');
    expect(view.text()).not.toContain('1 maps');
    expect(view.explorer()!.getAttribute('data-window')).toBe('30d');

    view.click(view.q('[data-testid="win-all"]')!);
    await waitFor(
      () =>
        view.explorer()!.getAttribute('data-window') === 'all' &&
        !window.location.search.includes('win=30d'),
      'window all'
    );

    view.click(view.q('[data-testid="win-30d"]')!);
    await waitFor(
      () =>
        view.explorer()!.getAttribute('data-window') === '30d' &&
        window.location.search.includes('win=30d'),
      'window 30d'
    );
  });

  it('opens files from the picker, then returns to the base source', async () => {
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');

    const file = new File(['{}'], 'session.json');
    h.addFiles.mockImplementationOnce(async () => {
      h.filesState.id = 'files:1';
      h.filesState.size = 1;
      return { added: ['sess-1'], failed: [] };
    });

    const clickSpy = vi
      .spyOn(HTMLInputElement.prototype, 'click')
      .mockImplementation(() => undefined);
    view.click(view.button('Open map file')!);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();

    view.setFilesAndChange([file]);
    await waitFor(
      () =>
        view.explorer()?.getAttribute('data-source') === 'files:1' &&
        window.location.search.includes('session=sess-1'),
      'file source'
    );
    expect(h.addFiles).toHaveBeenCalledWith([file]);
    await waitFor(() => view.text().includes('Opened files · 2 maps'), 'files badge');
    expect(view.q('[role="alert"]')).toBeNull();
    expect(view.host.querySelector<HTMLInputElement>('input[type="file"]')!.value).toBe('');

    const back = view.button('Back to demo sessions');
    expect(back).toBeDefined();
    view.click(back!);
    await waitFor(
      () => view.explorer()?.getAttribute('data-source') === 'demo',
      'back to demo'
    );
    expect(view.button('Back to demo sessions')).toBeUndefined();
    expect(view.text()).toContain('Demo sessions · 2 maps');
  });

  it('reports failed picks, plural failures, empty picks and dismisses the notice', async () => {
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');

    h.addFiles.mockResolvedValueOnce({
      added: [],
      failed: [{ name: 'bad.json', reason: 'not valid JSON' }],
    });
    view.setFilesAndChange([new File(['nope'], 'bad.json')]);
    await waitFor(
      () =>
        view.q('[role="alert"]')?.textContent?.includes(
          'One file could not be opened: bad.json (not valid JSON).'
        ) ?? false,
      'single failure'
    );
    expect(view.explorer()!.getAttribute('data-source')).toBe('demo');

    view.click(view.host.querySelector('[aria-label="Dismiss"]')!);
    expect(view.q('[role="alert"]')).toBeNull();

    h.addFiles.mockResolvedValueOnce({
      added: [],
      failed: [
        { name: 'a.json', reason: 'not valid JSON' },
        { name: 'b.json', reason: 'map is too large to open' },
      ],
    });
    view.setFilesAndChange([new File(['x'], 'a.json'), new File(['y'], 'b.json')]);
    await waitFor(
      () =>
        view.q('[role="alert"]')?.textContent?.includes(
          '2 files could not be opened: a.json (not valid JSON), b.json (map is too large to open).'
        ) ?? false,
      'plural failures'
    );

    h.addFiles.mockResolvedValueOnce({ added: [], failed: [] });
    view.setFilesAndChange([new File(['{}'], 'empty.json')]);
    await waitFor(
      () =>
        view.q('[role="alert"]')?.textContent?.includes(
          'No session maps found in those files.'
        ) ?? false,
      'no maps found'
    );
  });

  it('shows the drop overlay while dragging and opens dropped files', async () => {
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');

    act(() => {
      window.dispatchEvent(dragEvent('dragenter'));
    });
    expect(view.text()).toContain('Drop session maps to open them');

    const file = new File(['{}'], 'dropped.json');
    h.addFiles.mockImplementationOnce(async () => {
      h.filesState.id = 'files:1';
      h.filesState.size = 1;
      return { added: ['sess-2'], failed: [] };
    });
    act(() => {
      window.dispatchEvent(dragEvent('drop', [file]));
    });
    await waitFor(
      () => view.explorer()?.getAttribute('data-source') === 'files:1',
      'dropped file source'
    );
    expect(view.text()).not.toContain('Drop session maps to open them');
    expect(h.addFiles).toHaveBeenCalledWith([file]);
    await waitFor(() => window.location.search.includes('session=sess-2'), 'url includes param');
  });

  it('enters the sample from ?demo, exits to the server and returns via show', async () => {
    window.history.replaceState(null, '', '/?demo=1&sample=1&session=x&sq=foo');
    h.probeServer.mockResolvedValue(true);
    h.useAccount.mockImplementation(() => ({
      data: { status: 'none', email: null, enabled: true },
    }));
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');
    await waitFor(
      () => view.q('[data-testid="platform-banner"]')?.getAttribute('data-can-exit') === 'true',
      'probe finished'
    );
    expect(view.explorer()!.getAttribute('data-source')).toBe('demo');
    expect(view.q('[data-testid="platform-banner"]')!.getAttribute('data-active')).toBe('true');
    expect(view.text()).toContain('Demo sessions. Run');
    expect(view.q('[data-testid="account-chip"]')).toBeNull();
    expect(view.q('[data-testid="welcome-gate"]')).toBeNull();

    view.click(view.q('[data-testid="banner-exit"]')!);
    await waitFor(
      () =>
        view.explorer()?.getAttribute('data-source') === 'http:' &&
        !window.location.search.includes('demo=1'),
      'exit to server'
    );
    await waitFor(() => !window.location.search.includes('demo=1'), 'url excludes param');
    expect(view.text()).toContain('Local sessions · 2 maps');
    expect(view.q('[data-testid="account-chip"]')).toBeTruthy();
    expect(view.q('[data-testid="welcome-gate"]')).toBeTruthy();
    expect(view.q('[data-testid="platform-banner"]')!.getAttribute('data-active')).toBe('false');

    view.click(view.q('[data-testid="banner-show"]')!);
    await waitFor(
      () =>
        view.explorer()?.getAttribute('data-source') === 'demo' &&
        window.location.search.includes('demo=1') &&
        window.location.search.includes('sample=1'),
      'show sample'
    );
    expect(view.q('[data-testid="platform-banner"]')!.getAttribute('data-active')).toBe('true');
    expect(view.text()).not.toContain('Local sessions · 2 maps');
    expect(view.q('[data-testid="account-chip"]')).toBeNull();
    expect(view.text()).toContain('Demo sessions. Run');
  });

  it('clears the sample query when files are opened during the sample', async () => {
    window.history.replaceState(null, '', '/?demo=1&sample=1&sq=foo');
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');
    expect(view.explorer()!.getAttribute('data-source')).toBe('demo');

    h.addFiles.mockImplementationOnce(async () => {
      h.filesState.id = 'files:1';
      h.filesState.size = 1;
      return { added: ['sess-9'], failed: [] };
    });
    view.setFilesAndChange([new File(['{}'], 'session.json')]);
    await waitFor(
      () =>
        view.explorer()?.getAttribute('data-source') === 'files:1' &&
        window.location.search.includes('session=sess-9'),
      'file source after sample'
    );
    await waitFor(() => !window.location.search.includes('demo=1'), 'url excludes param');
    await waitFor(() => !window.location.search.includes('sample=1'), 'url excludes param');
    expect(view.q('[data-testid="platform-banner"]')!.getAttribute('data-active')).toBe('false');
    expect(view.text()).not.toContain('Demo sessions. Run');
  });

  it('marks opened files with ?src=files and clears it on Back', async () => {
    const view = renderApp();
    await waitFor(() => Boolean(view.explorer()), 'explorer');

    const file = new File(['{}'], 'session.json');
    h.addFiles.mockImplementationOnce(async () => {
      h.filesState.id = 'files:1';
      h.filesState.size = 1;
      return { added: ['sess-file-1'], failed: [] };
    });
    view.setFilesAndChange([file]);
    await waitFor(
      () =>
        window.location.search.includes('src=files') &&
        window.location.search.includes('session=sess-file-1') &&
        view.explorer()?.getAttribute('data-source') === 'files:1',
      'src=files synced after opening file'
    );
    expect(view.q('[aria-label="Reloaded file session notice"]')).toBeNull();

    view.click(view.button('Back to demo sessions')!);
    await waitFor(
      () =>
        view.explorer()?.getAttribute('data-source') === 'demo' &&
        !window.location.search.includes('src=files'),
      'src=files cleared on Back'
    );
    expect(view.q('[aria-label="Reloaded file session notice"]')).toBeNull();
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });
  });

  it('shows the reload prompt for a fresh ?src=files URL and reopens the file from it', async () => {
    window.history.replaceState(null, '', '/?src=files&session=sess-file-1');
    const reloaded = renderApp();
    await waitFor(
      () => Boolean(reloaded.q('[aria-label="Reloaded file session notice"]')),
      'reload prompt shown'
    );
    expect(reloaded.text()).toContain('Opened files live only in this browser tab');
    await waitFor(() => window.location.search.includes('session=sess-file-1'), 'url includes param');

    const clickSpy = vi
      .spyOn(HTMLInputElement.prototype, 'click')
      .mockImplementation(() => undefined);
    reloaded.click(reloaded.button('Choose map file')!);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();

    const file = new File(['{}'], 'session.json');
    h.addFiles.mockImplementationOnce(async () => {
      h.filesState.id = 'files:1';
      h.filesState.size = 1;
      return { added: ['sess-file-1'], failed: [] };
    });
    reloaded.setFilesAndChange([file]);
    await waitFor(
      () =>
        !reloaded.q('[aria-label="Reloaded file session notice"]') &&
        reloaded.explorer()?.getAttribute('data-source') === 'files:1',
      'file reopened from reload prompt'
    );
    await waitFor(() => window.location.search.includes('session=sess-file-1'), 'url includes param');
    await waitFor(() => window.location.search.includes('src=files'), 'url includes param');
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });
  });

  it('dismisses the file reload prompt and clears src=files from the URL', async () => {
    window.history.replaceState(null, '', '/?src=files&session=sess-gone');
    const view = renderApp();
    await waitFor(
      () => Boolean(view.q('[aria-label="Reloaded file session notice"]')),
      'reload prompt shown'
    );
    view.click(view.q('[aria-label="Dismiss file reload notice"]')!);
    await waitFor(
      () =>
        !view.q('[aria-label="Reloaded file session notice"]') &&
        !window.location.search.includes('src=files'),
      'reload prompt dismissed'
    );
    await waitFor(() => window.location.search.includes('session=sess-gone'), 'url includes param');
    await act(async () => { await new Promise((r) => setTimeout(r, 80)); });
  });

  it('ignores a probe that settles after unmount', async () => {
    let resolveProbe!: (value: boolean) => void;
    h.probeServer.mockReturnValueOnce(
      new Promise<boolean>((resolve) => {
        resolveProbe = resolve;
      })
    );
    const view = renderApp();
    expect(view.q('[data-testid="skeleton"]')).toBeTruthy();
    act(() => root!.unmount());
    root = null;
    view.host.remove();
    host = null;
    await act(async () => {
      resolveProbe(true);
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  });
});
