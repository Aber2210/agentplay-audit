import { act, type ReactNode } from 'react';
import { actWaitFor } from '@/testUtils';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  sessionExplorerSessionSchema,
  sessionMapSchema,
  type HookDetailResponse,
  type PromptImagesResponse,
  type SessionExplorerMapBatch,
  type SessionExplorerMapMeta,
  type SessionExplorerSessionsPage,
  type SessionExplorerStatus,
  type SessionMap,
} from '@/core/schema';
import {
  LARGE_MAP_GC_MS,
  NORMAL_MAP_GC_MS,
  hookDetailKey,
  promptImagesKey,
  sessionExplorerMapBatchKey,
  sessionExplorerMapDocKey,
  sessionExplorerStatusKey,
  useHookDetail,
  usePromptImages,
  useSessionExplorerMap,
  useSessionExplorerSessions,
  useSessionExplorerStatus,
} from './hooks';
import { SessionExplorerError } from './errors';
import { SessionMapSourceProvider } from './SourceContext';
import type { SessionMapSource, SessionsParams } from './source';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const STATUS: SessionExplorerStatus = {
  success: true,
  available: true,
  mapCount: 2,
  latestSessionDate: '2026-09-10',
};

const row = (id: string, startedAt = '2026-09-10T00:00:00Z') =>
  sessionExplorerSessionSchema.parse({ sessionId: id, startedAt });

const page = (
  ids: string[],
  extra: Partial<SessionExplorerSessionsPage> = {}
): SessionExplorerSessionsPage => ({
  success: true,
  sessions: ids.map((id) => row(id)),
  nextCursor: null,
  hasMore: false,
  ...extra,
});

const found = (id: string, hash = `h-${id}`, url = `/api/map/${id}`): SessionExplorerMapMeta => ({
  sessionId: id,
  url,
  schemaVersion: 1,
  contentHash: hash,
  bytesGz: null,
});

const missing = (id: string) => ({ sessionId: id, status: 'not_found' as const });

const batch = (maps: SessionExplorerMapBatch['maps']): SessionExplorerMapBatch => ({
  success: true,
  expiresIn: 300,
  maps,
});

const mapDoc = (id: string): SessionMap =>
  sessionMapSchema.parse({
    schema: 'agentplay/v1',
    session: { id, startedAt: '2026-09-10T00:00:00Z' },
    totals: {},
    events: [],
  });

interface SourceMocks {
  source: SessionMapSource;
  status: ReturnType<typeof vi.fn>;
  sessions: ReturnType<typeof vi.fn>;
  maps: ReturnType<typeof vi.fn>;
  fetchMap: ReturnType<typeof vi.fn>;
  promptImages?: ReturnType<typeof vi.fn>;
  hookDetail?: ReturnType<typeof vi.fn>;
}

function makeSource(
  options: {
    withPromptImages?: boolean;
    withHookDetail?: boolean;
    withPromptImageUrl?: boolean;
  } = {}
): SourceMocks {
  const status = vi.fn(async (): Promise<SessionExplorerStatus> => STATUS);
  const sessions = vi.fn(async (_params: SessionsParams) => page([]));
  const maps = vi.fn(async (ids: string[]) => batch(ids.map(missing)));
  const fetchMap = vi.fn(async (meta: SessionExplorerMapMeta) => mapDoc(meta.sessionId));
  const mocks: SourceMocks = {
    status,
    sessions,
    maps,
    fetchMap,
    source: {
      id: 'test-source',
      label: 'Test source',
      status,
      sessions,
      maps,
      fetchMap,
    },
  };
  if (options.withPromptImages) {
    const promptImages = vi.fn(
      async (_sessionId: string): Promise<PromptImagesResponse> => ({
        success: true,
        turns: [
          {
            turn: 1,
            images: [{ i: 0, pasteId: 1, mediaType: 'image/png', available: true }],
          },
        ],
      })
    );
    mocks.promptImages = promptImages;
    mocks.source.promptImages = promptImages;
  }
  if (options.withPromptImageUrl) {
    mocks.source.promptImageUrl = (_sessionId, turn, i) => `/img?turn=${turn}&i=${i}`;
  }
  if (options.withHookDetail) {
    const hookDetail = vi.fn(
      async (_sessionId: string, _uuid: string): Promise<HookDetailResponse> => ({
        success: true,
        message: 'blocked command',
        command: 'rm -rf build',
      })
    );
    mocks.hookDetail = hookDetail;
    mocks.source.hookDetail = hookDetail;
  }
  return mocks;
}

let client: QueryClient;
let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, retryDelay: 0, gcTime: Infinity },
      mutations: { retry: false },
    },
  });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  client.clear();
});

function mount(source: SessionMapSource, node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() =>
    root!.render(
      <QueryClientProvider client={client}>
        <SessionMapSourceProvider source={source}>{node}</SessionMapSourceProvider>
      </QueryClientProvider>
    )
  );
  const text = (testId: string) =>
    target.querySelector(`[data-testid="${testId}"]`)?.textContent ?? '';
  const click = (testId: string) => {
    const el = target.querySelector(`[data-testid="${testId}"]`);
    if (!el) throw new Error(`missing ${testId}`);
    act(() => {
      el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
  };
  return { host: target, text, click };
}

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  return actWaitFor(check, label, timeout);
}

describe('query key helpers', () => {
  it('scopes every key by source id and parameters', () => {
    expect(sessionExplorerStatusKey('src')).toEqual(['sessionExplorerStatus', 'src']);
    expect(sessionExplorerMapBatchKey('src', ['a', 'b'])).toEqual([
      'sessionExplorerMapBatch',
      'src',
      ['a', 'b'],
    ]);
    expect(sessionExplorerMapDocKey('src', 's1', 'hash')).toEqual([
      'sessionExplorerMap',
      'src',
      's1',
      'hash',
    ]);
    expect(sessionExplorerMapDocKey('src', null, null)).toEqual([
      'sessionExplorerMap',
      'src',
      null,
      null,
    ]);
    expect(promptImagesKey('src', 's1', 2)).toEqual(['promptImages', 'src', 's1', 2]);
    expect(hookDetailKey('src', 's1', 'u1')).toEqual(['hookDetail', 'src', 's1', 'u1']);
  });
});

function StatusProbe() {
  const q = useSessionExplorerStatus();
  const state = q.isSuccess
    ? `ok:${q.data.available}:${q.data.mapCount}:${q.data.latestSessionDate}`
    : q.isError
      ? `err:${(q.error as Error).message}`
      : 'pending';
  return <output data-testid="status">{state}</output>;
}

describe('useSessionExplorerStatus', () => {
  it('loads status through the injected source', async () => {
    const m = makeSource();
    const view = mount(m.source, <StatusProbe />);
    expect(view.text('status')).toBe('pending');
    await waitFor(() => view.text('status') === 'ok:true:2:2026-09-10', 'status success');
    expect(m.status).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(sessionExplorerStatusKey('test-source'))).toEqual(STATUS);
  });

  it('surfaces a status failure without retrying', async () => {
    const m = makeSource();
    m.status.mockRejectedValueOnce(new Error('offline'));
    const view = mount(m.source, <StatusProbe />);
    await waitFor(() => view.text('status') === 'err:offline', 'status error');
    expect(m.status).toHaveBeenCalledTimes(1);
  });
});

function SessionsProbe({
  search = '',
  range = {},
  enabled = true,
}: {
  search?: string;
  range?: { from?: string; to?: string };
  enabled?: boolean;
}) {
  const q = useSessionExplorerSessions(search, range, enabled);
  const ids = q.data?.pages.flatMap((p) => p.sessions.map((s) => s.sessionId)).join(',') ?? '';
  return (
    <div>
      <output data-testid="s-state">
        {q.isError ? 'error' : q.isSuccess ? 'success' : 'pending'}
      </output>
      <output data-testid="s-ids">{ids}</output>
      <output data-testid="s-more">{String(q.hasNextPage ?? false)}</output>
      <output data-testid="s-fetch">{q.fetchStatus}</output>
      <button data-testid="s-next" onClick={() => void q.fetchNextPage()}>
        next
      </button>
    </div>
  );
}

describe('useSessionExplorerSessions', () => {
  it('pages forward with the server cursor and forwards filters', async () => {
    const m = makeSource();
    m.sessions.mockImplementation(async (params: SessionsParams) =>
      params.cursor
        ? page(['b'], { hasMore: false, nextCursor: null })
        : page(['a'], { hasMore: true, nextCursor: 'c1' })
    );
    const view = mount(
      m.source,
      <SessionsProbe search="fix" range={{ from: '2026-09-01', to: '2026-09-30' }} />
    );
    await waitFor(() => view.text('s-state') === 'success', 'first page');
    expect(view.text('s-ids')).toBe('a');
    expect(view.text('s-more')).toBe('true');
    expect(m.sessions).toHaveBeenCalledWith({
      search: 'fix',
      from: '2026-09-01',
      to: '2026-09-30',
      pageSize: 50,
      cursor: null,
    }, expect.objectContaining({ signal: expect.anything() }));

    view.click('s-next');
    await waitFor(() => view.text('s-ids') === 'a,b', 'second page');
    expect(view.text('s-more')).toBe('false');
    expect(m.sessions).toHaveBeenLastCalledWith({
      search: 'fix',
      from: '2026-09-01',
      to: '2026-09-30',
      pageSize: 50,
      cursor: 'c1',
    }, expect.objectContaining({ signal: expect.anything() }));
  });

  it('sends undefined for blank search and an empty range', async () => {
    const m = makeSource();
    m.sessions.mockResolvedValue(page(['a']));
    const view = mount(m.source, <SessionsProbe />);
    await waitFor(() => view.text('s-state') === 'success', 'empty search');
    expect(m.sessions).toHaveBeenCalledWith({
      search: undefined,
      from: undefined,
      to: undefined,
      pageSize: 50,
      cursor: null,
    }, expect.objectContaining({ signal: expect.anything() }));
  });

  it('stays idle when disabled', async () => {
    const m = makeSource();
    const view = mount(m.source, <SessionsProbe enabled={false} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(view.text('s-state')).toBe('pending');
    expect(view.text('s-fetch')).toBe('idle');
    expect(m.sessions).not.toHaveBeenCalled();
  });

  it('exposes the error state when loading fails', async () => {
    const m = makeSource();
    m.sessions.mockRejectedValue(new Error('list failed'));
    const view = mount(m.source, <SessionsProbe />);
    await waitFor(() => view.text('s-state') === 'error', 'sessions error');
    expect(m.sessions).toHaveBeenCalledTimes(1);
  });
});

function MapProbe({
  sessionId,
  listIds,
}: {
  sessionId: string | null;
  listIds: readonly string[];
}) {
  const q = useSessionExplorerMap(sessionId, listIds);
  const error = q.error as (Error & { code?: string }) | null;
  const state = q.isError
    ? `err:${error?.code ?? error?.message ?? 'unknown'}`
    : q.isLoading
      ? 'loading'
      : 'idle';
  return (
    <div>
      <output data-testid="m-state">{state}</output>
      <output data-testid="m-data">{q.data?.session.id ?? ''}</output>
      <output data-testid="m-unavailable">{[...q.unavailable].join(',')}</output>
      <button data-testid="m-retry" onClick={() => void q.retry()}>
        retry
      </button>
    </div>
  );
}

describe('useSessionExplorerMap', () => {
  it('loads the selected map and prefetches neighbours under content-hash keys', async () => {
    const m = makeSource();
    m.maps.mockImplementation(async (ids: string[]) =>
      batch(ids.map((id) => found(id, `h-${id}`)))
    );
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1', 's2', 's3', 's4']} />);
    expect(view.text('m-state')).toBe('loading');
    await waitFor(() => view.text('m-data') === 's1', 'selected map');
    expect(view.text('m-state')).toBe('idle');
    expect(view.text('m-unavailable')).toBe('');
    expect(m.maps).toHaveBeenCalledWith(['s1', 's2', 's3'], expect.objectContaining({ signal: expect.anything() }));
    expect(m.fetchMap).toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's1' }), expect.objectContaining({ signal: expect.anything() }));

    await waitFor(
      () =>
        Boolean(client.getQueryData(sessionExplorerMapDocKey('test-source', 's2', 'h-s2'))) &&
        Boolean(client.getQueryData(sessionExplorerMapDocKey('test-source', 's3', 'h-s3'))),
      'neighbour prefetch'
    );
    expect(m.fetchMap).toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's2' }), expect.objectContaining({ signal: expect.anything() }));
    expect(m.fetchMap).toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's3' }), expect.objectContaining({ signal: expect.anything() }));
    expect(m.fetchMap).not.toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's4' }));
  });

  it('stays idle when no session is selected', async () => {
    const m = makeSource();
    const view = mount(m.source, <MapProbe sessionId={null} listIds={['s1', 's2']} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(view.text('m-state')).toBe('idle');
    expect(view.text('m-data')).toBe('');
    expect(m.maps).not.toHaveBeenCalled();
  });

  it('reports a selected session without a map as not_found', async () => {
    const m = makeSource();
    m.maps.mockResolvedValue(batch([missing('s1')]));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-state') === 'err:not_found', 'not found');
    expect(view.text('m-data')).toBe('');
    expect(view.text('m-unavailable')).toBe('s1');
    expect(m.fetchMap).not.toHaveBeenCalled();
  });

  it('treats a batch without the selected id as a retryable error, never an endless skeleton', async () => {
    const m = makeSource();
    m.maps.mockResolvedValueOnce(batch([])).mockResolvedValue(batch([found('s1', 'h-1')]));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-state') === 'err:not_found', 'missing from batch is an error');
    expect(view.text('m-data')).toBe('');
    expect(m.fetchMap).not.toHaveBeenCalled();

    view.click('m-retry');
    await waitFor(() => view.text('m-data') === 's1', 'retry after missing batch recovers');
  });

  it('retries a failed batch once automatically and again on demand', async () => {
    const m = makeSource();
    m.maps.mockRejectedValue(new Error('maps down'));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-state') === 'err:maps down', 'batch failure');
    expect(m.maps).toHaveBeenCalledTimes(2);

    m.maps.mockResolvedValue(batch([found('s1', 'h-1')]));
    view.click('m-retry');
    await waitFor(() => view.text('m-data') === 's1', 'retry success');
    expect(m.maps).toHaveBeenCalledTimes(3);
    expect(m.fetchMap).toHaveBeenCalledWith(expect.objectContaining({ sessionId: 's1' }), expect.objectContaining({ signal: expect.anything() }));
  });

  it('re-resolves an expired map URL once before loading the document', async () => {
    const m = makeSource();
    m.maps
      .mockResolvedValueOnce(batch([found('s1', 'h-1', '/api/map/s1?old')]))
      .mockResolvedValueOnce(batch([found('s1', 'h-1', '/api/map/s1?fresh')]));
    m.fetchMap
      .mockRejectedValueOnce(new SessionExplorerError('Could not load the session map (HTTP 403)', 'expired'))
      .mockImplementation(async (meta: SessionExplorerMapMeta) => mapDoc(meta.sessionId));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-data') === 's1', 'retried map');
    expect(m.fetchMap).toHaveBeenCalledTimes(2);
    expect(m.fetchMap.mock.calls[0][0]).toMatchObject({ url: '/api/map/s1?old' });
    expect(m.fetchMap.mock.calls[1][0]).toMatchObject({ url: '/api/map/s1?fresh' });
    expect(m.maps).toHaveBeenCalledWith(['s1'], expect.objectContaining({ signal: expect.anything() }));
    expect(m.maps).toHaveBeenCalledTimes(2);
  });

  it('reports not_found when the refreshed map batch drops the session', async () => {
    const m = makeSource();
    m.maps
      .mockResolvedValueOnce(batch([found('s1', 'h-1', '/api/map/s1?old')]))
      .mockResolvedValueOnce(batch([missing('s1')]));
    m.fetchMap.mockRejectedValueOnce(new TypeError('network dropped'));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-state') === 'err:not_found', 'fresh lookup missing');
    expect(view.text('m-data')).toBe('');
    expect(m.maps).toHaveBeenCalledTimes(2);
  });

  it('does not retry an ordinary document failure, but a manual retry refetches it', async () => {
    const m = makeSource();
    m.maps.mockResolvedValue(batch([found('s1', 'h-1')]));
    m.fetchMap
      .mockRejectedValueOnce(new SessionExplorerError('doc broke', 'internal_error'))
      .mockImplementation(async (meta: SessionExplorerMapMeta) => mapDoc(meta.sessionId));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1']} />);
    await waitFor(() => view.text('m-state') === 'err:internal_error', 'doc failure');
    expect(m.fetchMap).toHaveBeenCalledTimes(1);

    view.click('m-retry');
    await waitFor(() => view.text('m-data') === 's1', 'manual retry');
    expect(m.fetchMap).toHaveBeenCalledTimes(2);
  });
});

function PromptImagesProbe({
  sessionId = 's1',
  throughTurn = 1,
  enabled = true,
}: {
  sessionId?: string;
  throughTurn?: number;
  enabled?: boolean;
}) {
  const q = usePromptImages(sessionId, throughTurn, enabled);
  const state = q.isError
    ? `err:${(q.error as Error).message}`
    : q.isSuccess
      ? `ok:${q.data.turns.length}`
      : q.fetchStatus === 'idle'
        ? 'idle'
        : 'loading';
  return <output data-testid="pi">{state}</output>;
}

describe('usePromptImages', () => {
  it('stays idle when the source cannot serve images', async () => {
    const m = makeSource();
    const view = mount(m.source, <PromptImagesProbe />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(view.text('pi')).toBe('idle');
  });

  it('stays idle when disabled even if the source supports images', async () => {
    const m = makeSource({ withPromptImages: true });
    const view = mount(m.source, <PromptImagesProbe enabled={false} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(view.text('pi')).toBe('idle');
    expect(m.promptImages).not.toHaveBeenCalled();
  });

  it('loads images keyed by the last needed turn', async () => {
    const m = makeSource({ withPromptImages: true });
    const view = mount(m.source, <PromptImagesProbe throughTurn={1} />);
    await waitFor(() => view.text('pi') === 'ok:1', 'prompt images');
    expect(m.promptImages).toHaveBeenCalledWith('s1', expect.objectContaining({ signal: expect.anything() }));
    expect(client.getQueryData(promptImagesKey('test-source', 's1', 1))).toMatchObject({
      turns: [{ turn: 1 }],
    });
  });

  it('surfaces a settled refusal without retrying', async () => {
    const m = makeSource({ withPromptImages: true });
    m.promptImages!.mockRejectedValue(new SessionExplorerError('no images', 'not_found'));
    const view = mount(m.source, <PromptImagesProbe />);
    await waitFor(() => view.text('pi') === 'err:no images', 'prompt images error');
    expect(m.promptImages).toHaveBeenCalledTimes(1);
  });
});

function HookDetailProbe({ sessionId = 's1', uuid }: { sessionId?: string; uuid?: string }) {
  const q = useHookDetail(sessionId, uuid);
  const state = q.isError
    ? `err:${(q.error as Error).message}`
    : q.isSuccess
      ? `ok:${q.data.message}`
      : q.fetchStatus === 'idle'
        ? 'idle'
        : 'loading';
  return <output data-testid="hd">{state}</output>;
}

describe('useHookDetail', () => {
  it('stays idle without a uuid or without a source capability', async () => {
    const withCapability = makeSource({ withHookDetail: true });
    const v1 = mount(withCapability.source, <HookDetailProbe uuid={undefined} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(v1.text('hd')).toBe('idle');
    expect(withCapability.hookDetail).not.toHaveBeenCalled();
    act(() => root?.unmount());
    root = null;
    host?.remove();
    host = null;

    const noCapability = makeSource();
    const v2 = mount(noCapability.source, <HookDetailProbe uuid="u1" />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(v2.text('hd')).toBe('idle');
  });

  it('loads the hook detail keyed by session and uuid', async () => {
    const m = makeSource({ withHookDetail: true });
    const view = mount(m.source, <HookDetailProbe uuid="u1" />);
    await waitFor(() => view.text('hd') === 'ok:blocked command', 'hook detail');
    expect(m.hookDetail).toHaveBeenCalledWith('s1', 'u1', expect.objectContaining({ signal: expect.anything() }));
    expect(client.getQueryData(hookDetailKey('test-source', 's1', 'u1'))).toMatchObject({
      message: 'blocked command',
      command: 'rm -rf build',
    });
  });

  it('surfaces a settled failure without retrying', async () => {
    const m = makeSource({ withHookDetail: true });
    m.hookDetail!.mockRejectedValue(new SessionExplorerError('gone', 'not_found'));
    const view = mount(m.source, <HookDetailProbe uuid="u1" />);
    await waitFor(() => view.text('hd') === 'err:gone', 'hook detail error');
    expect(m.hookDetail).toHaveBeenCalledTimes(1);
  });
});
describe('T22 status polling invalidation and large-map prefetch guard', () => {
  it('invalidates sessions and map batches when background scan transitions running true -> false', async () => {
    const m = makeSource();
    m.status
      .mockResolvedValueOnce({
        ...STATUS,
        build: { running: true, found: 3, built: 1, failed: 0, error: null },
      })
      .mockResolvedValue({
        ...STATUS,
        build: { running: false, found: 3, built: 2, failed: 0, error: null },
      });
    const sessKey = ['sessionExplorerSessions', 'test-source', '', null, null] as const;
    const batchKey = ['sessionExplorerMapBatch', 'test-source', ['s1']] as const;
    client.setQueryData(sessKey, { marker: 'sessions' });
    client.setQueryData(batchKey, { marker: 'batch' });

    const view = mount(m.source, <StatusProbe />);
    await waitFor(
      () => (m.status.mock.calls.length >= 1 && view.text('status') === 'ok:true:2:2026-09-10'),
      'initial status loaded'
    );
    expect(client.getQueryState(sessKey)?.isInvalidated ?? false).toBe(false);

    await act(async () => {
      await client.refetchQueries({ queryKey: sessionExplorerStatusKey('test-source') });
    });
    await waitFor(
      () =>
        (client.getQueryState(sessKey)?.isInvalidated ?? false) &&
        (client.getQueryState(batchKey)?.isInvalidated ?? false),
      'running -> false invalidated dependent queries'
    );
    expect(m.status.mock.calls.length).toBe(2);
  });

  it('skips neighbour prefetch for maps above 10,000 events', async () => {
    const m = makeSource();
    m.maps.mockImplementation(async (ids: string[]) => batch(ids.map((id) => found(id))));
    const bigEvents = Array.from({ length: 10_001 }, (_, i) => ({
      seq: i,
      t: i,
      agent: 'main',
      kind: 'read',
      err: false,
    }));
    m.fetchMap.mockImplementation(async (meta: SessionExplorerMapMeta) => ({
      ...mapDoc(meta.sessionId),
      events: meta.sessionId === 's1' ? bigEvents : [],
    }));
    const view = mount(m.source, <MapProbe sessionId="s1" listIds={['s1', 's2', 's3']} />);
    await waitFor(() => view.text('m-data') === 's1', 'large selected map loaded');
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });
    expect(m.fetchMap).not.toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: 's2' }),
      expect.anything()
    );
    expect(
      client.getQueryData(sessionExplorerMapDocKey('test-source', 's2', 'h-s2'))
    ).toBeUndefined();
  });
});

describe('useSessionExplorerMap large-map gcTime', () => {
  it('uses the short gcTime for a loaded large map and normal gcTime for small maps and prefetches', async () => {
    const m = makeSource();
    m.maps.mockImplementation(async (ids: string[]) => batch(ids.map((id) => found(id))));
    const bigEvents = Array.from({ length: 10_001 }, (_, i) => ({
      seq: i,
      t: i,
      agent: 'main',
      kind: 'read',
      err: false,
    }));
    m.fetchMap.mockImplementation(async (meta: SessionExplorerMapMeta) => ({
      ...mapDoc(meta.sessionId),
      events: meta.sessionId === 'big' ? bigEvents : [],
    }));

    const view = mount(m.source, <MapProbe sessionId="small" listIds={['small', 'n1', 'n2']} />);
    await waitFor(() => view.text('m-data') === 'small', 'small map loaded');
    await waitFor(
      () =>
        client.getQueryData(sessionExplorerMapDocKey('test-source', 'n1', 'h-n1')) !== undefined,
      'small neighbour prefetched'
    );
    const smallQuery = client
      .getQueryCache()
      .find({ queryKey: sessionExplorerMapDocKey('test-source', 'small', 'h-small') });
    const neighbourQuery = client
      .getQueryCache()
      .find({ queryKey: sessionExplorerMapDocKey('test-source', 'n1', 'h-n1') });
    expect(smallQuery?.gcTime).toBe(NORMAL_MAP_GC_MS);
    expect(neighbourQuery?.gcTime).toBe(NORMAL_MAP_GC_MS);

    const bigView = mount(m.source, <MapProbe sessionId="big" listIds={['big', 'n1', 'n2']} />);
    await waitFor(() => bigView.text('m-data') === 'big', 'large map loaded');
    await waitFor(() => {
      const q = client
        .getQueryCache()
        .find({ queryKey: sessionExplorerMapDocKey('test-source', 'big', 'h-big') });
      return q?.gcTime === LARGE_MAP_GC_MS;
    }, 'large map gcTime shortened');
    const bigQuery = client
      .getQueryCache()
      .find({ queryKey: sessionExplorerMapDocKey('test-source', 'big', 'h-big') });
    expect(bigQuery?.options.gcTime).toBe(LARGE_MAP_GC_MS);
    expect(bigQuery?.gcTime).toBe(LARGE_MAP_GC_MS);
  });
});
