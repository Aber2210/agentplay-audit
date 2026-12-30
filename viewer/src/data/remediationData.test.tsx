import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { gzipSync } from 'node:zlib';
import {
  sessionMapSchema,
  type SessionExplorerMapBatch,
  type SessionExplorerMapMeta,
  type SessionMap,
} from '@/core/schema';
import {
  sessionExplorerMapBatchKey,
  sessionExplorerMapDocKey,
  useSessionExplorerMap,
  useSessionExplorerSessions,
} from './hooks';
import { httpSource, probeServer } from './httpSource';
import { demoBaseUrl } from './demoSource';
import { fileSource } from './fileSource';
import {
  MAX_IMPORT_DOC_BYTES,
  gunzip,
  readResponseBytes,
} from './parse';
import { SessionExplorerError } from './errors';
import { SessionMapSourceProvider } from './SourceContext';
import type { SessionMapSource, SourceCallOptions } from './source';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let client: QueryClient;
let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0, gcTime: Infinity } },
  });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  client.clear();
  vi.restoreAllMocks();
});

async function waitFor(check: () => boolean, label: string, timeout = 3000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
  }
}

const metaFor = (id: string, hash = `h-${id}`): SessionExplorerMapMeta => ({
  sessionId: id,
  url: `/api/map-doc?id=${encodeURIComponent(id)}`,
  schemaVersion: 1,
  contentHash: hash,
  bytesGz: null,
});

const mapDocFor = (id: string): SessionMap =>
  sessionMapSchema.parse({
    schema: 'agentplay/v1',
    session: { id, startedAt: '2026-01-01T00:00:00Z' },
    totals: {},
    events: [],
  });

function makeSource(over: Partial<SessionMapSource> = {}): SessionMapSource {
  return {
    id: 'rem-data',
    label: 'Rem data',
    status: async () => ({ success: true, available: true, mapCount: 2, latestSessionDate: null }),
    sessions: async () => ({ success: true, sessions: [], hasMore: false, nextCursor: null }),
    maps: async (ids) => ({ success: true, expiresIn: 300, maps: ids.map((id) => metaFor(id)) }),
    fetchMap: async (m) => mapDocFor(m.sessionId),
    ...over,
  };
}

function MapStateProbe({ sid }: { sid: string | null }) {
  const q = useSessionExplorerMap(sid, sid ? [sid] : []);
  return (
    <div>
      <output data-testid="st">{q.isError ? `err:${(q.error as SessionExplorerError)?.code}` : q.isLoading ? 'load' : 'ok'}</output>
      <output data-testid="doc">{q.data?.session.id ?? ''}</output>
    </div>
  );
}

async function mountWithSource(source: SessionMapSource, node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  const renderTree = (child: ReactNode) => (
    <QueryClientProvider client={client}>
      <SessionMapSourceProvider source={source}>{child}</SessionMapSourceProvider>
    </QueryClientProvider>
  );
  await act(async () => {
    root!.render(renderTree(node));
  });
  return {
    host: target,
    text: (id: string) => target.querySelector(`[data-testid="${id}"]`)?.textContent ?? '',
    rerender: async (child: ReactNode) => {
      await act(async () => {
        root!.render(renderTree(child));
      });
    },
  };
}

describe('query keys and batch/document cache identity (T2C-19 / T2C-20)', () => {
  it('doc keys include sessionId so two sessions with same contentHash never share cache', () => {
    expect(sessionExplorerMapDocKey('src', 's1', 'h')).not.toEqual(
      sessionExplorerMapDocKey('src', 's2', 'h')
    );
  });

  it('batch keys use structured arrays, never comma-joined strings', () => {
    expect(sessionExplorerMapBatchKey('src', ['a,b', 'c'])).not.toEqual(
      sessionExplorerMapBatchKey('src', ['a', 'b,c'])
    );
    expect(sessionExplorerMapBatchKey('src', ['b', 'a'])).not.toEqual(
      sessionExplorerMapBatchKey('src', ['a', 'b'])
    );
  });

  it('switching between two sessions that report identical contentHash still shows the right map', async () => {
    const source = makeSource({
      maps: async (ids) => ({
        success: true,
        expiresIn: 300,
        maps: ids.map((id) => metaFor(id, 'identical-hash')),
      }),
      fetchMap: async (m) => {
        const delay = m.sessionId === 'A' ? 60 : 5;
        await new Promise((r) => setTimeout(r, delay));
        return mapDocFor(m.sessionId);
      },
    });
    const view = await mountWithSource(source, <MapStateProbe sid="A" />);
    await waitFor(() => view.text('doc') === 'A', 'initial A loaded');
    await view.rerender(<MapStateProbe sid="B" />);
    await waitFor(() => view.text('doc') === 'B', 'B loaded despite identical hash');
    await act(async () => {
      await new Promise((r) => setTimeout(r, 100));
    });
    expect(view.text('doc')).toBe('B');
  });

  it('fileSource contentHash uses SHA-256 hex and real fileSource+hook never cross-load maps', async () => {
    const fsrc = fileSource();
    const docA = JSON.stringify({
      schema: 'agentplay/v1',
      session: { id: 'local:claude-code:collision-tzr3sei11p', startedAt: '2026-01-01T00:00:00Z' },
      totals: {},
      events: [],
    });
    const docB = JSON.stringify({
      schema: 'agentplay/v1',
      session: { id: 'local:claude-code:collision-1dxsnbikxn', startedAt: '2026-01-01T00:00:00Z' },
      totals: {},
      events: [],
    });
    const mkFile = (name: string, text: string): File => {
      const bytes = new TextEncoder().encode(text);
      return {
        name,
        size: bytes.byteLength,
        arrayBuffer: async () => bytes.slice().buffer,
      } as unknown as File;
    };
    const res = await fsrc.addFiles([mkFile('a.json', docA), mkFile('b.json', docB)]);
    expect(res.failed).toEqual([]);
    expect(res.added).toHaveLength(2);
    const batch = await fsrc.maps(res.added);
    const hashes = batch.maps
      .filter((m): m is SessionExplorerMapMeta => 'contentHash' in m)
      .map((m) => m.contentHash);
    expect(hashes).toHaveLength(2);
    expect(hashes[0]).not.toBe(hashes[1]);
    for (const h of hashes) expect(h).toMatch(/^[0-9a-f]{64}$/);

    const view = await mountWithSource(fsrc, <MapStateProbe sid={res.added[0]} />);
    await waitFor(() => view.text('doc') === res.added[0], 'file A loaded');
    await view.rerender(<MapStateProbe sid={res.added[1]} />);
    await waitFor(() => view.text('doc') === res.added[1], 'file B loaded');
  });
});

describe('batch missing selected & pagination protocol errors (T2C-21)', () => {
  it('errors when batch returns only neighbour meta and recovers on retry', async () => {
    let calls = 0;
    const source = makeSource({
      maps: async (ids): Promise<SessionExplorerMapBatch> => {
        calls++;
        if (calls === 1) {
          return { success: true, expiresIn: 300, maps: [metaFor(ids[1] ?? 'other')] };
        }
        return { success: true, expiresIn: 300, maps: ids.map((id) => metaFor(id)) };
      },
    });
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    const target = host;
    let retryFn: (() => Promise<void>) | null = null;
    function Probe() {
      const q = useSessionExplorerMap('sel', ['sel', 'nb']);
      retryFn = q.retry;
      return <output data-testid="st">{q.isError ? 'err' : q.isLoading ? 'load' : (q.data?.session.id ?? 'none')}</output>;
    }
    const wrap = (
      <QueryClientProvider client={client}>
        <SessionMapSourceProvider source={source}>{<Probe />}</SessionMapSourceProvider>
      </QueryClientProvider>
    );
    await act(async () => {
      root!.render(wrap);
    });
    await waitFor(
      () => target.querySelector('[data-testid="st"]')?.textContent === 'err',
      'neighbor-only batch error'
    );
    expect(retryFn).not.toBeNull();
    await act(async () => {
      await retryFn!();
    });
    await waitFor(
      () => target.querySelector('[data-testid="st"]')?.textContent === 'sel',
      'recovered after retry'
    );
  });

  it('surfaces hasMore without nextCursor as query error without render crash', async () => {
    const source = makeSource({
      sessions: async () => ({ success: true, sessions: [], hasMore: true, nextCursor: null }),
    });
    function SP() {
      const q = useSessionExplorerSessions('');
      return <output data-testid="s">{q.isError ? 'err' : q.isLoading ? 'load' : 'ok'}</output>;
    }
    const view = await mountWithSource(source, <SP />);
    await waitFor(() => view.text('s') === 'err', 'protocol error surfaced as query isError');
  });
});

describe('streaming size caps and decompression budget (T2C-15)', () => {
  it('readResponseBytes cancels stream early past cap even when Content-Length lies small', async () => {
    let pullCount = 0;
    const cancelSpy = vi.fn();
    const stream = new ReadableStream<Uint8Array>(
      {
        pull(controller) {
          pullCount++;
          controller.enqueue(new Uint8Array(1024).fill(65));
        },
        cancel: cancelSpy,
      },
      { highWaterMark: 0 }
    );
    const r = new Response(stream, {
      status: 200,
      headers: { 'Content-Length': '10' },
    });
    await expect(readResponseBytes(r, 4096)).rejects.toMatchObject({ code: 'too_large' });
    expect(cancelSpy).toHaveBeenCalled();
    expect(pullCount).toBeLessThan(15);
  });

  it('readResponseBytes rejects oversized Content-Length before reading any body chunk', async () => {
    let pullCount = 0;
    const cancelSpy = vi.fn();
    const stream = new ReadableStream<Uint8Array>(
      {
        pull(controller) {
          pullCount++;
          controller.enqueue(new Uint8Array(128));
        },
        cancel: cancelSpy,
      },
      { highWaterMark: 0 }
    );
    const r = new Response(stream, {
      status: 200,
      headers: { 'Content-Length': String(10 * 1024 * 1024) },
    });
    await expect(readResponseBytes(r, 4096)).rejects.toMatchObject({ code: 'too_large' });
    expect(cancelSpy).toHaveBeenCalled();
    expect(pullCount).toBe(0);
  });

  it('gunzip budget is bounded for browser tabs and cancels bomb past maxBytes', async () => {
    expect(MAX_IMPORT_DOC_BYTES).toBeLessThanOrEqual(96 * 1024 * 1024);
    const gz = gzipSync(Buffer.alloc(200_000, 97));
    await expect(gunzip(new Uint8Array(gz), 1024)).rejects.toMatchObject({ code: 'too_large' });
  });
});

describe('AbortSignal plumbing (T2C-23)', () => {
  it('httpSource forwards AbortSignal to fetch for status, maps and fetchMap', async () => {
    const calls: (RequestInit | undefined)[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
      calls.push(init as RequestInit | undefined);
      const body = _url.toString().includes('map-doc')
        ? JSON.stringify({ schema: 'agentplay/v1', session: { id: 's', startedAt: '2026-01-01T00:00:00Z' }, totals: {}, events: [] })
        : JSON.stringify({ available: true, maps: [] });
      return new Response(body, { status: 200, headers: { 'content-type': 'application/json' } });
    });
    const ac = new AbortController();
    const src = httpSource('http://127.0.0.1:7317');
    await src.status({ signal: ac.signal });
    await src.maps(['s'], { signal: ac.signal });
    await src.fetchMap(metaFor('s', 'h'), { signal: ac.signal });
    await probeServer('http://127.0.0.1:7317', { signal: ac.signal });
    for (const init of calls) {
      expect(init?.signal).toBe(ac.signal);
    }
  });

  it('switching sessionId in hook aborts the superseded query signal', async () => {
    const signalsByIds = new Map<string, AbortSignal | undefined>();
    const source = makeSource({
      maps: async (ids: string[], options?: SourceCallOptions) => {
        signalsByIds.set(ids.join(','), options?.signal);
        await new Promise((r) => setTimeout(r, 150));
        return { success: true, expiresIn: 300, maps: ids.map((id) => metaFor(id)) };
      },
    });
    const view = await mountWithSource(source, <MapStateProbe sid="A" />);
    await waitFor(() => signalsByIds.has('A'), 'A batch started');
    await view.rerender(<MapStateProbe sid="B" />);
    await waitFor(() => signalsByIds.get('A')?.aborted === true, 'A signal aborted on switch');
  });

  it('older custom source without options parameter still works (backward compatibility)', async () => {
    const legacy = {
      id: 'legacy',
      label: 'Legacy',
      status: async () => ({ success: true, available: true, mapCount: 1, latestSessionDate: null }),
      sessions: async () => ({ success: true, sessions: [], hasMore: false, nextCursor: null }),
      maps: async (ids: string[]) => ({ success: true, expiresIn: 300, maps: ids.map((id) => metaFor(id)) }),
      fetchMap: async (m: SessionExplorerMapMeta) => mapDocFor(m.sessionId),
    } satisfies SessionMapSource;
    const view = await mountWithSource(legacy, <MapStateProbe sid="only" />);
    await waitFor(() => view.text('doc') === 'only', 'legacy source loaded');
  });
});

describe('demo base URL normalization (T2C-31)', () => {
  it('resolves demo/index.json identically for baseURI with and without trailing slash', () => {
    for (const docBase of ['http://x.test/sub', 'http://x.test/sub/']) {
      const base = demoBaseUrl('demo/', docBase);
      expect(base.href).toBe('http://x.test/sub/demo/');
      expect(new URL('index.json', base).href).toBe('http://x.test/sub/demo/index.json');
    }
  });
});
