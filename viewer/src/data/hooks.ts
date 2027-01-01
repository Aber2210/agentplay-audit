import { useCallback, useEffect, useRef } from 'react';
import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import {
  isMapFound,
  type SessionExplorerMapBatch,
  type SessionExplorerMapMeta,
  type SessionMap,
} from '@/core/schema';
import { fetchMapWithRetry, mapRequestIds } from '@/core/maps';
import { SessionExplorerError } from './errors';
import { useSessionMapSource } from './SourceContext';

export const sessionExplorerStatusKey = (sourceId: string) =>
  ['sessionExplorerStatus', sourceId] as const;

/** Whether the injected source has any maps. Fails closed: any error reads
 * as "not available" in the caller. */
export function useSessionExplorerStatus() {
  const source = useSessionMapSource();
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: sessionExplorerStatusKey(source.id),
    queryFn: ({ signal }) => source.status({ signal }),
    staleTime: 3 * 60 * 1000,
    retry: false,
    // While `agentplay view` is scanning in the background, poll build progress.
    refetchInterval: (q) => (q.state.data?.build?.running ? 1500 : false),
  });
  const running = query.data?.build?.running ?? false;
  const wasRunning = useRef(running);
  useEffect(() => {
    if (wasRunning.current && !running) {
      // Scan just finished: refresh session lists and map batches without F5.
      void queryClient.invalidateQueries({ queryKey: ['sessionExplorerSessions'] });
      void queryClient.invalidateQueries({ queryKey: ['sessionExplorerMapBatch'] });
    }
    wasRunning.current = running;
  }, [running, queryClient]);
  return query;
}

const SESSION_EXPLORER_PAGE_SIZE = 50;

export function useSessionExplorerSessions(
  search: string,
  range: { from?: string; to?: string } = {},
  enabled = true
) {
  const source = useSessionMapSource();
  return useInfiniteQuery({
    queryKey: [
      'sessionExplorerSessions',
      source.id,
      search,
      range.from ?? null,
      range.to ?? null,
    ],
    queryFn: async ({ pageParam, signal }) => {
      const page = await source.sessions(
        {
          search: search || undefined,
          from: range.from,
          to: range.to,
          pageSize: SESSION_EXPLORER_PAGE_SIZE,
          cursor: pageParam,
        },
        { signal }
      );
      // Protocol guard in queryFn (never throw inside getNextPageParam, which
      // TanStack calls synchronously while building render results).
      if (page.hasMore && !page.nextCursor) {
        throw new SessionExplorerError(
          'sessions response declared hasMore without a nextCursor',
          'internal_error'
        );
      }
      return page;
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.hasMore ? last.nextCursor : null),
    enabled,
    staleTime: 60 * 1000,
    // Search is in the key: keep the old list up while a new term loads so
    // the filter input is never unmounted mid-typing.
    placeholderData: keepPreviousData,
  });
}

export const sessionExplorerMapBatchKey = (
  sourceId: string,
  ids: readonly string[]
) => ['sessionExplorerMapBatch', sourceId, [...ids]] as const;

export const sessionExplorerMapDocKey = (
  sourceId: string,
  sessionId: string | null,
  contentHash: string | null
) => ['sessionExplorerMap', sourceId, sessionId, contentHash] as const;

/** Map URLs come from the data source (relative server URLs, or demo/file
 * sources). Some sources may issue URLs that expire, so re-resolve often. */
const MAP_URL_STALE_MS = 60 * 1000;

export const LARGE_MAP_EVENT_COUNT = 10_000;
/** Keep small maps cached for 10 min, but release multi-megabyte large maps 1 min
 * after they leave the screen so replaying a big session does not pin its JSON. */
export const NORMAL_MAP_GC_MS = 10 * 60 * 1000;
export const LARGE_MAP_GC_MS = 60 * 1000;

/**
 * Batch-resolve the selected session plus the next two in the list, load the
 * selected map now and prefetch the other two into the sessionId+contentHash-keyed
 * cache (documents are immutable per session+hash, so they never go stale). A map
 * whose URL expired or whose download failed on the network is re-resolved
 * once before the caller shows its inline error.
 */
export function useSessionExplorerMap(
  sessionId: string | null,
  listIds: readonly string[]
) {
  const source = useSessionMapSource();
  const queryClient = useQueryClient();
  const batchRoot = ['sessionExplorerMapBatch', source.id] as const;
  const unavailable = new Set<string>();
  for (const [, data] of queryClient.getQueriesData<SessionExplorerMapBatch>({
    queryKey: batchRoot,
  })) {
    for (const m of data?.maps ?? []) if (!isMapFound(m)) unavailable.add(m.sessionId);
  }
  const ids = sessionId ? mapRequestIds(listIds, sessionId, unavailable) : [];
  const batchKey = sessionExplorerMapBatchKey(source.id, ids);
  const batch = useQuery({
    queryKey: batchKey,
    queryFn: ({ signal }) => source.maps(ids, { signal }),
    enabled: ids.length > 0,
    staleTime: MAP_URL_STALE_MS,
    retry: 1,
    // Learning a neighbour has no map changes the id set; keep the answer
    // we have so the selected map does not flash back to a skeleton.
    placeholderData: keepPreviousData,
  });
  for (const m of batch.data?.maps ?? []) if (!isMapFound(m)) unavailable.add(m.sessionId);

  const items = batch.data?.maps ?? [];
  const selected = items.find((m) => m.sessionId === sessionId);
  const found = selected && isMapFound(selected) ? selected : null;

  const loadDoc = useCallback(
    (item: SessionExplorerMapMeta, signal?: AbortSignal) =>
      fetchMapWithRetry(
        item.url,
        async () => {
          const fresh = await source.maps([item.sessionId], signal ? { signal } : undefined);
          const m = fresh.maps.find((x) => x.sessionId === item.sessionId);
          if (!m || !isMapFound(m)) {
            throw new SessionExplorerError('Session map not found', 'not_found');
          }
          return m.url;
        },
        (url) => source.fetchMap({ ...item, url }, signal ? { signal } : undefined)
      ),
    [source]
  );

  const docKey = sessionExplorerMapDocKey(
    source.id,
    found?.sessionId ?? null,
    found?.contentHash ?? null
  );
  const loadedEventCount = queryClient.getQueryData<SessionMap>(docKey)?.events.length;
  const docGcTime =
    loadedEventCount != null && loadedEventCount > LARGE_MAP_EVENT_COUNT
      ? LARGE_MAP_GC_MS
      : NORMAL_MAP_GC_MS;
  const doc = useQuery({
    queryKey: docKey,
    queryFn: ({ signal, queryKey }) => {
      const [, , sid, hash] = queryKey;
      const meta = (batch.data?.maps ?? []).find(
        (m): m is SessionExplorerMapMeta =>
          m.sessionId === sid && isMapFound(m) && m.contentHash === hash
      );
      if (!meta) {
        throw new SessionExplorerError('Session map not found', 'not_found');
      }
      return loadDoc(meta, signal);
    },
    enabled: !!found,
    staleTime: Infinity,
    gcTime: docGcTime,
    retry: false,
  });
  const isLargeLoaded = (doc.data?.events.length ?? 0) > LARGE_MAP_EVENT_COUNT;
  useEffect(() => {
    if (!isLargeLoaded) return;
    // TanStack `Removable.updateGcTime` only raises (`Math.max`), so lower the
    // cache entry's gcTime explicitly once the selected map proves large.
    const entry = queryClient
      .getQueryCache()
      .find({ queryKey: docKey, exact: true });
    if (entry) entry.gcTime = LARGE_MAP_GC_MS;
  }, [isLargeLoaded, queryClient, docKey]);

  // Prefetch the neighbours without blocking the selected map; skip for large
  // maps (>10k events, each ~0.6s of main-thread zod parse) and wait until the
  // selected map itself has parsed so neighbour parses never compete with it.
  useEffect(() => {
    if (!doc.data || doc.data.events.length > LARGE_MAP_EVENT_COUNT) return;
    for (const m of batch.data?.maps ?? []) {
      if (m.sessionId === sessionId || !isMapFound(m)) continue;
      void queryClient.prefetchQuery({
        queryKey: sessionExplorerMapDocKey(source.id, m.sessionId, m.contentHash),
        queryFn: ({ signal }) => loadDoc(m, signal),
        staleTime: Infinity,
        gcTime: NORMAL_MAP_GC_MS,
      });
    }
  }, [batch.data, sessionId, queryClient, loadDoc, source.id, doc.data]);

  // Third response shape beyond explicit `not_found` and valid meta: batch succeeded
  // (not a placeholder from another session) but omitted `sessionId` entirely. Without
  // treating this as an error, `data` is null and `isError` false -> permanent skeleton.
  // Do NOT add to `unavailable` here: that would change `ids`/`batchKey` mid-render.
  const missingFromBatch =
    batch.isSuccess && !batch.isPlaceholderData && sessionId != null && !selected;
  const notFound = (!!selected && !found) || missingFromBatch;
  const retry = async () => {
    await queryClient.invalidateQueries({ queryKey: batchKey });
    if (found) await doc.refetch();
  };
  return {
    data: doc.data ?? null,
    isLoading: notFound
      ? false
      : batch.isLoading ||
        (batch.isFetching && (!batch.data || batch.isPlaceholderData)) ||
        (!!found && doc.isLoading),
    isError: batch.isError || doc.isError || notFound,
    error: notFound
      ? new SessionExplorerError(
          missingFromBatch ? 'sessionMap missing from batch response' : 'sessionMap not found',
          'not_found'
        )
      : (batch.error ?? doc.error ?? null),
    unavailable: unavailable as ReadonlySet<string>,
    retry,
  };
}

export const promptImagesKey = (sourceId: string, sessionId: string, throughTurn: number) =>
  ['promptImages', sourceId, sessionId, throughTurn] as const;

/**
 * Which images were pasted into each turn of a session. Idle unless the
 * source can serve them and the caller has images to show. No retry: a
 * refusal (other machine, imported, transcript gone) is a settled answer.
 *
 * Keyed by the last image turn the caller needs: a live session only appends
 * turns, so an answer that covers `throughTurn` never goes stale, and a newly
 * pasted image (a higher turn) asks again instead of reading as unavailable.
 */
export function usePromptImages(sessionId: string, throughTurn: number, enabled: boolean) {
  const source = useSessionMapSource();
  const promptImages = source.promptImages?.bind(source);
  return useQuery({
    queryKey: promptImagesKey(source.id, sessionId, throughTurn),
    queryFn: ({ signal }) => promptImages!(sessionId, { signal }),
    enabled: enabled && !!promptImages,
    retry: false,
    staleTime: Infinity,
  });
}

export const hookDetailKey = (sourceId: string, sessionId: string, uuid: string) =>
  ['hookDetail', sourceId, sessionId, uuid] as const;

/**
 * What one failed hook said and ran. Idle unless the source can serve it and
 * the event carries a `srcUuid`. No retry: a refusal (other machine, imported,
 * transcript gone) is a settled answer, and a transcript record never changes.
 */
export function useHookDetail(sessionId: string, uuid: string | undefined) {
  const source = useSessionMapSource();
  const hookDetail = source.hookDetail?.bind(source);
  return useQuery({
    queryKey: hookDetailKey(source.id, sessionId, uuid ?? ''),
    queryFn: ({ signal }) => hookDetail!(sessionId, uuid!, { signal }),
    enabled: !!uuid && !!hookDetail,
    retry: false,
    staleTime: Infinity,
  });
}
