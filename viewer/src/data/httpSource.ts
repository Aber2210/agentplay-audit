import {
  hookDetailResponseSchema,
  promptImagesResponseSchema,
  sessionExplorerMapBatchSchema,
  sessionExplorerSessionsSchema,
  sessionExplorerStatusSchema,
  type SessionMap,
} from '@/core/schema';
import { SessionExplorerError } from './errors';
import { MAX_IMPORT_FILE_BYTES, parseMapBytes, readResponseBytes } from './parse';
import { SESSION_MAP_BATCH_MAX, type SessionMapSource } from './source';

export const API_TIMEOUT_MS = 15_000;
export const MAP_FETCH_TIMEOUT_MS = 45_000;

/**
 * `fetch` with a bounded wait: aborts via an internal `AbortController` when
 * `timeoutMs` elapses (unless the caller's own `signal` aborted first, in which
 * case the original `AbortError` is preserved). A timeout rejects with
 * `SessionExplorerError` code `'timeout'`, which `isUrlFailure` treats as a
 * non-URL failure (no pointless fresh-URL retry).
 */
export async function fetchWithTimeout(
  input: string,
  init: RequestInit & { timeoutMs?: number } = {}
): Promise<Response> {
  const { timeoutMs, signal: callerSignal, ...rest } = init;
  const limitMs = timeoutMs ?? API_TIMEOUT_MS;
  const controller = new AbortController();
  let timedOut = false;
  const onCallerAbort = () => {
    controller.abort(callerSignal?.reason);
  };
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort(callerSignal.reason);
    else callerSignal.addEventListener('abort', onCallerAbort, { once: true });
  }
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, limitMs);
  try {
    return await fetch(input, { ...rest, signal: controller.signal });
  } catch (err) {
    if (timedOut && !callerSignal?.aborted) {
      throw new SessionExplorerError(
        `Request timed out after ${limitMs}ms`,
        'timeout'
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
    callerSignal?.removeEventListener('abort', onCallerAbort);
  }
}

async function failure(r: Response, what: string): Promise<SessionExplorerError> {
  let code = r.status === 404 ? 'not_found' : 'internal_error';
  try {
    const body: unknown = await r.json();
    if (
      body &&
      typeof body === 'object' &&
      'code' in body &&
      typeof body.code === 'string'
    ) {
      code = body.code;
    }
  } catch {
    // non-JSON error body: keep the status-derived code
  }
  return new SessionExplorerError(`${what} failed: ${r.status}`, code);
}

/** Parse a JSON API answer, refusing an HTML fallback page (a static host
 * that answers every path with index.html is not an agentplay server). */
async function json(r: Response, what: string): Promise<unknown> {
  const type = r.headers.get('content-type') ?? '';
  if (!type.includes('json')) {
    throw new SessionExplorerError(`${what}: not a JSON answer`, 'no_server');
  }
  return r.json();
}

/**
 * The local `agentplay` CLI server: `GET {base}/api/status`,
 * `/api/sessions`, `/api/map`, then each map's own `url`. `baseUrl` is ''
 * for same-origin (the CLI serves this viewer), or e.g.
 * `http://127.0.0.1:8765` when the viewer runs from `vite dev`.
 */
export function httpSource(baseUrl: string): SessionMapSource {
  const base = baseUrl.replace(/\/+$/, '');
  const get = (path: string, options?: { signal?: AbortSignal; timeoutMs?: number }) =>
    fetchWithTimeout(`${base}${path}`, {
      headers: { Accept: 'application/json' },
      timeoutMs: options?.timeoutMs ?? API_TIMEOUT_MS,
      ...(options?.signal ? { signal: options.signal } : {}),
    });
  return {
    id: `http:${base}`,
    label: 'Local sessions',
    async status(options) {
      const r = await get('/api/status', options);
      if (!r.ok) throw await failure(r, 'status');
      return sessionExplorerStatusSchema.parse(await json(r, 'status'));
    },
    async sessions(params, options) {
      const qs = new URLSearchParams();
      if (params.from) qs.set('from', params.from);
      if (params.to) qs.set('to', params.to);
      if (params.search) qs.set('search', params.search);
      if (params.pageSize) qs.set('pageSize', String(params.pageSize));
      if (params.cursor) qs.set('cursor', params.cursor);
      const r = await get(`/api/sessions?${qs.toString()}`, options);
      if (!r.ok) throw await failure(r, 'sessions');
      return sessionExplorerSessionsSchema.parse(await json(r, 'sessions'));
    },
    async maps(ids, options) {
      const qs = new URLSearchParams();
      for (const id of ids.slice(0, SESSION_MAP_BATCH_MAX)) {
        qs.append('session_id', id);
      }
      const r = await get(`/api/map?${qs.toString()}`, options);
      if (!r.ok) throw await failure(r, 'map');
      return sessionExplorerMapBatchSchema.parse(await json(r, 'map'));
    },
    async fetchMap(meta, options): Promise<SessionMap> {
      // A relative url is the server's own map-doc route; an absolute one
      // is supplied by the source (not this server), so it must not carry credentials.
      const absolute = /^[a-z]+:\/\//i.test(meta.url);
      const signal = options?.signal;
      const r = await fetchWithTimeout(absolute ? meta.url : `${base}${meta.url}`, {
        credentials: absolute ? 'omit' : 'same-origin',
        timeoutMs: options?.timeoutMs ?? MAP_FETCH_TIMEOUT_MS,
        ...(signal ? { signal } : {}),
      });
      if (!r.ok) {
        throw new SessionExplorerError(
          `Could not load the session map (HTTP ${r.status})`,
          r.status === 403 ? 'expired' : r.status === 404 ? 'not_found' : 'internal_error'
        );
      }
      return parseMapBytes(await readResponseBytes(r, MAX_IMPORT_FILE_BYTES));
    },
    async promptImages(sessionId, options) {
      const qs = new URLSearchParams({ id: sessionId });
      const r = await get(`/api/prompt-images?${qs.toString()}`, options);
      if (!r.ok) throw await failure(r, 'promptImages');
      return promptImagesResponseSchema.parse(await json(r, 'promptImages'));
    },
    async hookDetail(sessionId, uuid, options) {
      const qs = new URLSearchParams({ id: sessionId, uuid });
      const r = await get(`/api/hook-detail?${qs.toString()}`, options);
      if (!r.ok) throw await failure(r, 'hookDetail');
      return hookDetailResponseSchema.parse(await json(r, 'hookDetail'));
    },
    promptImageUrl(sessionId, turn, i) {
      const qs = new URLSearchParams({
        id: sessionId,
        turn: String(turn),
        i: String(i),
      });
      return `${base}/api/prompt-image?${qs.toString()}`;
    },
  };
}

/** True when `{base}/api/status` answers like an agentplay server. */
export async function probeServer(
  baseUrl: string,
  options?: { signal?: AbortSignal }
): Promise<boolean> {
  try {
    const signal = options?.signal;
    const r = await fetchWithTimeout(`${baseUrl.replace(/\/+$/, '')}/api/status`, {
      headers: { Accept: 'application/json' },
      timeoutMs: API_TIMEOUT_MS,
      ...(signal ? { signal } : {}),
    });
    if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) {
      return false;
    }
    const body: unknown = await r.json();
    return !!body && typeof body === 'object' && 'available' in body;
  } catch {
    return false;
  }
}
