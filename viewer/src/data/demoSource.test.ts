import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { isMapFound } from '@/core/schema';
import { demoSource } from './demoSource';

const ROOT = 'https://example.test/demo/';

const ROW = {
  sessionId: 's1',
  startedAt: '2026-09-10T00:00:00Z',
  sessionDate: '2026-09-10',
  sessionTitle: 'First task',
  agentTool: 'claude-code',
  file: 's1.map.json',
  contentHash: 'hash-1',
  bytesGz: 12,
};

const MAP_DOC = {
  schema: 'agentplay/v1',
  session: { id: 's1', startedAt: '2026-09-10T00:00:00Z' },
  totals: {},
  events: [],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('demoSource index loading', () => {
  it('resolves the default root against document.baseURI', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ sessions: [] }));
    const status = await demoSource().status();
    const url = new URL(fetchMock.mock.calls[0][0] as string);
    expect(url.pathname).toBe('/demo/index.json');
    expect(status).toEqual({
      success: true,
      available: false,
      mapCount: 0,
      latestSessionDate: null,
    });
  });

  it('loads the index once and reuses it across calls', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ sessions: [ROW] }));
    const src = demoSource(ROOT);
    await src.status();
    await src.sessions({});
    await src.maps(['s1']);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toBe(`${ROOT}index.json`);
  });

  it('reports the latest dated session and counts rows', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        sessions: [
          { ...ROW, sessionId: 'a', sessionDate: null },
          { ...ROW, sessionId: 'b', sessionDate: '2026-09-02' },
          { ...ROW, sessionId: 'c', sessionDate: '2026-09-11' },
        ],
      })
    );
    const status = await demoSource(ROOT).status();
    expect(status).toMatchObject({
      available: true,
      mapCount: 3,
      latestSessionDate: '2026-09-11',
    });
  });

  it('treats an index without rows as empty', async () => {
    fetchMock.mockResolvedValue(jsonResponse({}));
    const status = await demoSource(ROOT).status();
    expect(status.available).toBe(false);
    expect(status.latestSessionDate).toBeNull();
  });

  it('rejects a missing index with not_found', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 404 }));
    await expect(demoSource(ROOT).status()).rejects.toMatchObject({
      code: 'not_found',
      message: 'demo index missing',
    });
  });

  it('rejects a malformed row and forgets the failed load so a retry can succeed', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ sessions: [{ nope: true }] }));
    const src = demoSource(ROOT);
    await expect(src.status()).rejects.toBeTruthy();

    fetchMock.mockResolvedValueOnce(jsonResponse({ sessions: [] }));
    await expect(src.status()).resolves.toMatchObject({ available: false });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('rejects a network failure and retries on the next call', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    const src = demoSource(ROOT);
    await expect(src.status()).rejects.toThrow('offline');

    fetchMock.mockResolvedValueOnce(jsonResponse({ sessions: [] }));
    await expect(src.status()).resolves.toMatchObject({ mapCount: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('demoSource sessions', () => {
  const rows = [
    { ...ROW, sessionId: 'a', startedAt: '2026-09-01T00:00:00Z', sessionDate: '2026-09-01', sessionTitle: 'alpha' },
    { ...ROW, sessionId: 'b', startedAt: '2026-09-02T00:00:00Z', sessionDate: '2026-09-02', sessionTitle: 'beta' },
    { ...ROW, sessionId: 'c', startedAt: '2026-09-03T00:00:00Z', sessionDate: '2026-09-03', sessionTitle: 'gamma' },
  ];

  it('pages newest first and follows the returned cursor', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ sessions: rows }));
    const src = demoSource(ROOT);
    const p1 = await src.sessions({ pageSize: 2 });
    expect(p1.sessions.map((s) => s.sessionId)).toEqual(['c', 'b']);
    expect(p1.hasMore).toBe(true);

    const p2 = await src.sessions({ pageSize: 2, cursor: p1.nextCursor });
    expect(p2.sessions.map((s) => s.sessionId)).toEqual(['a']);
    expect(p2.hasMore).toBe(false);
    expect(p2.nextCursor).toBeNull();
  });

  it('filters by search and date window', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ sessions: rows }));
    const src = demoSource(ROOT);
    const found = await src.sessions({ search: 'BET' });
    expect(found.sessions.map((s) => s.sessionId)).toEqual(['b']);

    const windowed = await src.sessions({ from: '2026-09-02', to: '2026-09-03' });
    expect(windowed.sessions.map((s) => s.sessionId)).toEqual(['c', 'b']);
  });
});

describe('demoSource maps', () => {
  it('resolves found rows and marks unknown or file-less rows not_found', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        sessions: [
          ROW,
          { ...ROW, sessionId: 'no-file', file: undefined },
          { ...ROW, sessionId: 'no-hash', contentHash: null, bytesGz: null },
        ],
      })
    );
    const batch = await demoSource(ROOT).maps(['s1', 'no-file', 'no-hash', 'missing']);
    expect(batch.success).toBe(true);
    expect(batch.maps[0]).toEqual({
      sessionId: 's1',
      url: `${ROOT}s1.map.json`,
      schemaVersion: 1,
      contentHash: 'hash-1',
      bytesGz: 12,
    });
    expect(batch.maps[1]).toEqual({ sessionId: 'no-file', status: 'not_found' });
    expect(batch.maps[2]).toMatchObject({
      sessionId: 'no-hash',
      contentHash: 'no-hash',
      bytesGz: null,
    });
    expect(batch.maps[3]).toEqual({ sessionId: 'missing', status: 'not_found' });
  });

  it('fetches and parses a demo map document', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ sessions: [ROW] }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MAP_DOC), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      );
    const src = demoSource(ROOT);
    const batch = await src.maps(['s1']);
    const meta = batch.maps[0];
    if (!isMapFound(meta)) throw new Error('expected a found map');
    const map = await src.fetchMap(meta);
    expect(map.session.id).toBe('s1');
    expect(fetchMock.mock.calls[1][0]).toBe(meta.url);
  });

  it('rejects a missing demo map document with not_found', async () => {
    fetchMock.mockResolvedValueOnce(new Response('', { status: 404 }));
    const src = demoSource(ROOT);
    const meta = {
      sessionId: 's1',
      url: `${ROOT}s1.map.json`,
      schemaVersion: 1,
      contentHash: 'hash-1',
      bytesGz: 12,
    };
    await expect(src.fetchMap(meta)).rejects.toMatchObject({
      code: 'not_found',
      message: 'demo map 404',
    });
  });
});
