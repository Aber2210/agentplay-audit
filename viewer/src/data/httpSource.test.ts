import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  API_TIMEOUT_MS,
  MAP_FETCH_TIMEOUT_MS,
  fetchWithTimeout,
  httpSource,
  probeServer,
} from './httpSource';
import { fetchMapWithRetry, isUrlFailure } from '@/core/maps';
import { SESSION_MAP_BATCH_MAX } from './source';
import { SessionExplorerError } from './errors';

const BASE = 'https://api.test';

function jsonResponse(
  body: unknown,
  init: { status?: number; contentType?: string | null } = {}
): Response {
  const headers = new Headers();
  const contentType = init.contentType === undefined ? 'application/json' : init.contentType;
  if (contentType !== null) headers.set('content-type', contentType);
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers,
  });
}

function textResponse(body: string, status: number, contentType: string | null): Response {
  const headers = new Headers();
  if (contentType !== null) headers.set('content-type', contentType);
  return new Response(body, { status, headers });
}

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('httpSource identity and status', () => {
  it('strips trailing slashes from the base and labels itself', () => {
    const src = httpSource('https://api.test///');
    expect(src.id).toBe('http:https://api.test');
    expect(src.label).toBe('Local sessions');
  });

  it('fetches and parses /api/status', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        success: true,
        available: true,
        mapCount: 2,
        latestSessionDate: '2026-09-10',
      })
    );
    const status = await httpSource(BASE).status();
    expect(status.available).toBe(true);
    expect(status.mapCount).toBe(2);
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/api/status`, {
      headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal),
    });
  });

  it('rejects a non-JSON answer (static-host index.html) as no_server', async () => {
    fetchMock.mockResolvedValue(
      textResponse('<!doctype html>', 200, 'text/html; charset=utf-8')
    );
    await expect(httpSource(BASE).status()).rejects.toMatchObject({
      name: 'SessionExplorerError',
      code: 'no_server',
    });
  });

  it('rejects a JSON answer without a content-type as no_server', async () => {
    fetchMock.mockResolvedValue(textResponse('{}', 200, null));
    await expect(httpSource(BASE).status()).rejects.toMatchObject({ code: 'no_server' });
  });

  it('uses the error body code when the server sends one', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ code: 'enabled_required' }, { status: 403 })
    );
    await expect(httpSource(BASE).status()).rejects.toMatchObject({
      code: 'enabled_required',
      message: 'status failed: 403',
    });
  });

  it('falls back to not_found for a 404 with a non-JSON body', async () => {
    fetchMock.mockResolvedValue(textResponse('missing', 404, 'text/plain'));
    await expect(httpSource(BASE).status()).rejects.toMatchObject({
      code: 'not_found',
      message: 'status failed: 404',
    });
  });

  it('falls back to internal_error for a non-404 JSON body without a code', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: 'boom' }, { status: 500 }));
    await expect(httpSource(BASE).status()).rejects.toMatchObject({
      code: 'internal_error',
    });
  });
});

describe('httpSource sessions', () => {
  it('forwards every list parameter and parses the page', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        success: true,
        sessions: [
          {
            sessionId: 's1',
            startedAt: '2026-09-10T00:00:00Z',
            sessionTitle: 'First task',
          },
        ],
        nextCursor: 'next-1',
        hasMore: true,
      })
    );
    const page = await httpSource(BASE).sessions({
      from: '2026-09-01',
      to: '2026-09-30',
      search: 'fix bug',
      pageSize: 50,
      cursor: 'cursor-1',
    });
    expect(page.sessions).toHaveLength(1);
    expect(page.nextCursor).toBe('next-1');
    expect(page.hasMore).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      `${BASE}/api/sessions?from=2026-09-01&to=2026-09-30&search=fix+bug&pageSize=50&cursor=cursor-1`,
      { headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal) }
    );
  });

  it('omits unset parameters and parses an empty page', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ success: true }));
    const page = await httpSource(BASE).sessions({ search: '', cursor: null });
    expect(page.sessions).toEqual([]);
    expect(page.hasMore).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/api/sessions?`, {
      headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal),
    });
  });

  it('reports failures with the endpoint name', async () => {
    fetchMock.mockResolvedValue(jsonResponse({}, { status: 500 }));
    await expect(httpSource(BASE).sessions({})).rejects.toMatchObject({
      message: 'sessions failed: 500',
      code: 'internal_error',
    });
  });
});

describe('httpSource maps batch', () => {
  it('caps the batch at SESSION_MAP_BATCH_MAX ids and parses found and missing entries', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        success: true,
        expiresIn: 600,
        maps: [
          {
            sessionId: 's1',
            url: '/api/map/s1',
            schemaVersion: 1,
            contentHash: 'hash-1',
            bytesGz: 42,
          },
          { sessionId: 'missing', status: 'not_found' },
        ],
      })
    );
    const ids = Array.from({ length: SESSION_MAP_BATCH_MAX + 3 }, (_, i) => `s${i + 1}`);
    const batch = await httpSource(BASE).maps(ids);
    expect(batch.maps).toHaveLength(2);
    expect(batch.maps[0]).toMatchObject({ sessionId: 's1', url: '/api/map/s1' });
    expect(batch.maps[1]).toEqual({ sessionId: 'missing', status: 'not_found' });

    const url = new URL(fetchMock.mock.calls[0][0] as string);
    expect(url.pathname).toBe('/api/map');
    expect(url.searchParams.getAll('session_id')).toHaveLength(SESSION_MAP_BATCH_MAX);
    expect(url.searchParams.getAll('session_id')[0]).toBe('s1');
  });

  it('reports failures with the map endpoint name', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ code: 'busy' }, { status: 429 }));
    await expect(httpSource(BASE).maps(['s1'])).rejects.toMatchObject({
      message: 'map failed: 429',
      code: 'busy',
    });
  });
});

describe('httpSource fetchMap', () => {
  const mapDoc = {
    schema: 'agentplay/v1',
    session: { id: 's1', startedAt: '2026-09-10T00:00:00Z' },
    totals: {},
    events: [],
  };
  const bytes = () => new TextEncoder().encode(JSON.stringify(mapDoc));
  const meta = (url: string) => ({
    sessionId: 's1',
    url,
    schemaVersion: 1,
    contentHash: 'hash-1',
    bytesGz: null,
  });

  it('loads a relative map URL with same-origin credentials and parses the bytes', async () => {
    fetchMock.mockResolvedValue(new Response(bytes(), { status: 200 }));
    const map = await httpSource(BASE).fetchMap(meta('/api/map/s1'));
    expect(map.session.id).toBe('s1');
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/api/map/s1`, {
      credentials: 'same-origin',
      signal: expect.any(AbortSignal),
    });
  });

  it('loads an absolute map URL without credentials', async () => {
    fetchMock.mockResolvedValue(new Response(bytes(), { status: 200 }));
    const map = await httpSource(BASE).fetchMap(meta('https://cdn.test/s1.map'));
    expect(map.session.id).toBe('s1');
    expect(fetchMock).toHaveBeenCalledWith('https://cdn.test/s1.map', {
      credentials: 'omit',
      signal: expect.any(AbortSignal),
    });
  });

  it.each([
    [403, 'expired'],
    [404, 'not_found'],
    [502, 'internal_error'],
  ])('maps HTTP %i to the %s error code', async (status, code) => {
    fetchMock.mockResolvedValue(new Response('', { status }));
    await expect(httpSource(BASE).fetchMap(meta('/api/map/s1'))).rejects.toMatchObject({
      code,
      message: `Could not load the session map (HTTP ${status})`,
    });
  });

  it('rejects an unparseable map document with a typed error', async () => {
    fetchMock.mockResolvedValue(new Response('{', { status: 200 }));
    await expect(httpSource(BASE).fetchMap(meta('/api/map/s1'))).rejects.toMatchObject({
      code: 'invalid_file',
    });
  });
});

describe('httpSource prompt images and hook detail', () => {
  it('parses prompt images filtered by session id', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        success: true,
        turns: [
          {
            turn: 1,
            images: [{ i: 0, pasteId: 7, mediaType: 'image/png', available: true }],
          },
        ],
      })
    );
    const res = await httpSource(BASE).promptImages!('s 1');
    expect(res.turns[0].images[0]).toMatchObject({ i: 0, available: true });
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/api/prompt-images?id=s+1`, {
      headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal),
    });
  });

  it('reports prompt-image failures', async () => {
    fetchMock.mockResolvedValue(jsonResponse({}, { status: 404 }));
    await expect(httpSource(BASE).promptImages!('s1')).rejects.toMatchObject({
      code: 'not_found',
      message: 'promptImages failed: 404',
    });
  });

  it('parses hook detail filtered by session and uuid', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ success: true, message: 'blocked', command: 'rm -rf /' })
    );
    const res = await httpSource(BASE).hookDetail!('s1', 'uuid-1');
    expect(res).toMatchObject({ message: 'blocked', command: 'rm -rf /' });
    expect(fetchMock).toHaveBeenCalledWith(
      `${BASE}/api/hook-detail?id=s1&uuid=uuid-1`,
      { headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal) }
    );
  });

  it('reports hook-detail failures', async () => {
    fetchMock.mockResolvedValue(jsonResponse({}, { status: 500 }));
    await expect(httpSource(BASE).hookDetail!('s1', 'uuid-1')).rejects.toMatchObject({
      code: 'internal_error',
      message: 'hookDetail failed: 500',
    });
  });

  it('builds encoded prompt image URLs against the stripped base', () => {
    const url = httpSource('https://api.test/').promptImageUrl!('s 1', 2, 3);
    expect(url).toBe(`${BASE}/api/prompt-image?id=s+1&turn=2&i=3`);
  });
});

describe('probeServer', () => {
  it('accepts an agentplay status answer', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ success: true, available: false, mapCount: 0 })
    );
    await expect(probeServer('https://api.test//')).resolves.toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/api/status`, {
      headers: { Accept: 'application/json' }, signal: expect.any(AbortSignal),
    });
  });

  it('rejects non-ok answers and non-JSON pages', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ available: true }, { status: 500 }));
    await expect(probeServer(BASE)).resolves.toBe(false);

    fetchMock.mockResolvedValue(textResponse('<html></html>', 200, 'text/html'));
    await expect(probeServer(BASE)).resolves.toBe(false);
  });

  it('rejects JSON bodies that do not carry an available flag', async () => {
    fetchMock.mockResolvedValue(jsonResponse(['available']));
    await expect(probeServer(BASE)).resolves.toBe(false);

    fetchMock.mockResolvedValue(jsonResponse(null));
    await expect(probeServer(BASE)).resolves.toBe(false);

    fetchMock.mockResolvedValue(jsonResponse({ success: true }));
    await expect(probeServer(BASE)).resolves.toBe(false);
  });

  it('rejects a 200 with no content-type', async () => {
    fetchMock.mockResolvedValue(textResponse('{"available":true}', 200, null));
    await expect(probeServer(BASE)).resolves.toBe(false);
  });

  it('treats a network failure as not an agentplay server', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(probeServer(BASE)).resolves.toBe(false);
  });
});

describe('httpSource request timeouts and caller aborts', () => {
  const hangingFetch = (_url: unknown, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      const signal = init?.signal;
      const rejectAbort = () =>
        reject(new DOMException('The operation was aborted.', 'AbortError'));
      if (signal?.aborted) rejectAbort();
      else signal?.addEventListener('abort', rejectAbort, { once: true });
    });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('rejects a hanging status request with SessionExplorerError code timeout at default 15s', async () => {
    vi.useFakeTimers();
    fetchMock.mockImplementation(hangingFetch);
    const p = httpSource(BASE).status();
    const assertion = expect(p).rejects.toMatchObject({
      name: 'SessionExplorerError',
      code: 'timeout',
    });
    await vi.advanceTimersByTimeAsync(API_TIMEOUT_MS - 1);
    await vi.advanceTimersByTimeAsync(1);
    await assertion;
    expect(isUrlFailure(new SessionExplorerError('x', 'timeout'))).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('applies a 45s default timeout to map downloads and custom timeoutMs override', async () => {
    vi.useFakeTimers();
    fetchMock.mockImplementation(hangingFetch);
    const meta = {
      sessionId: 's1',
      url: '/api/map/s1',
      schemaVersion: 1,
      contentHash: 'hash-1',
      bytesGz: null,
    };
    const p = httpSource(BASE).fetchMap(meta);
    const assertion = expect(p).rejects.toMatchObject({ code: 'timeout' });
    await vi.advanceTimersByTimeAsync(MAP_FETCH_TIMEOUT_MS);
    await assertion;

    const short = fetchWithTimeout(`${BASE}/api/status`, { timeoutMs: 50 });
    const shortAssertion = expect(short).rejects.toMatchObject({ code: 'timeout' });
    await vi.advanceTimersByTimeAsync(50);
    await shortAssertion;
    expect(vi.getTimerCount()).toBe(0);
  });

  it('preserves caller AbortError on abort before timeout and never retries a fresh URL', async () => {
    vi.useFakeTimers();
    fetchMock.mockImplementation(hangingFetch);
    const ac = new AbortController();
    const src = httpSource(BASE);
    const freshUrl = vi.fn().mockResolvedValue(`${BASE}/api/map/fresh`);
    const fetchDoc = () =>
      src.fetchMap(
        { sessionId: 's1', url: '/api/map/s1', schemaVersion: 1, contentHash: 'hash-1', bytesGz: null },
        { signal: ac.signal, timeoutMs: 10_000 }
      );
    const p = fetchMapWithRetry(`${BASE}/api/map/s1`, freshUrl, fetchDoc);
    const assertion = expect(p).rejects.toMatchObject({ name: 'AbortError' });
    setTimeout(() => ac.abort(), 100);
    await vi.advanceTimersByTimeAsync(100);
    await assertion;
    expect(freshUrl).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((fetchMock.mock.calls[0]?.[1] as RequestInit).signal).not.toBe(ac.signal);
    expect(vi.getTimerCount()).toBe(0);

    // Already-aborted caller signal rejects without waiting for the timer.
    const pre = new AbortController();
    pre.abort();
    const p2 = fetchWithTimeout(`${BASE}/api/status`, { signal: pre.signal, timeoutMs: 5_000 });
    const p2Assertion = expect(p2).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(0);
    await p2Assertion;
    expect(vi.getTimerCount()).toBe(0);
  });

  it('clears the timeout timer on fast success so no later timer fires', async () => {
    vi.useFakeTimers();
    fetchMock.mockImplementation(async () => {
      expect(vi.getTimerCount()).toBeGreaterThan(0);
      return jsonResponse({ success: true, available: true, mapCount: 1, latestSessionDate: null });
    });
    const st = await httpSource(BASE).status({ timeoutMs: 1_000 });
    expect(st.available).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });
});
