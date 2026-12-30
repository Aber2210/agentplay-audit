import { useCallback, useEffect, useMemo, useRef } from 'react';
import { useQueryStates } from 'nuqs';
import type { SessionMap } from '@/core/schema';
import { agentLabel, deriveLensDoc, subagentOrdinal } from '@/core/sessionMapModel';
import { sessionTasks as sessionTasksFn } from '@/core/sessionScope';
import { orderedSubagents, taskSummaries } from '@/core/sessionLayout';
import { CLEAR_SCOPE_PARAMS, SCOPE_PARAMS } from './urlParams';
import {
  deriveScopeDoc,
  eventModels,
  modelUsage,
  scopeHasAgentEvent,
  normalizeScope,
  scopeForSession,
  sessionTasks,
  stampTasks,
  withoutSrcSeq,
  type Scope,
} from '@/core/sessionScope';

export type SetScope = (
  next: Scope | ((prev: Scope) => Scope),
  /** also close the agent lens (an error jump may target another agent) */
  opts?: { clearLens?: boolean }
) => void;

const isEmptyScope = (s: Scope, sub: string | null) =>
  s.task == null && s.model == null && sub == null;

/** The agent lens (`?sub=<agentId>`): an id this session does not have reads
 * as the main agent. */
function resolveLens(map: SessionMap, subParam: string | null): string {
  if (!subParam || subParam === 'main') return 'main';
  return map.agents.some((a) => a.id === subParam) ? subParam : 'main';
}

/**
 * The agent lens and the scope (task window,
 * model), all in the URL: the full map is task-stamped, scoped
 * via `deriveScopeDoc`, then lensed via `deriveLensDoc`. `key` changes with
 * any of them so the replay body remounts (its lazy playback init must
 * re-run against the new event count).
 */
export function useExplorerScope(sessionId: string, rawMap: SessionMap) {
  // `srcSeq` is the viewer's own; one carried in by the document is dropped
  // here, before any derivation could pass it on (`withoutSrcSeq`).
  const fullMap = useMemo(() => stampTasks(withoutSrcSeq(rawMap)), [rawMap]);
  // Scope lives in the URL so reload, share and Back keep it.
  const [params, setParams] = useQueryStates(SCOPE_PARAMS);
  // Scope is bound to the session it was set on, so a search or window
  // change that swaps the effective session does not carry the old scope
  // over; a stale scope reads empty here and is cleared from the URL.
  const {
    scope: urlScope,
    sub: subParam,
    stale,
    unowned,
  } = useMemo(() => scopeForSession(params, sessionId), [params, sessionId]);
  const ordinals = useMemo(() => subagentOrdinal(fullMap), [fullMap]);
  const taskWindows = useMemo(() => sessionTasks(fullMap), [fullMap]);
  const tasks = taskWindows.tasks;
  const fullEventModels = useMemo(() => eventModels(fullMap), [fullMap]);
  const models = useMemo(() => modelUsage(fullMap), [fullMap]);
  // A task or model this session does not have reads as unset (like `?sub=`).
  const scope = useMemo(
    () => normalizeScope(urlScope, tasks, models),
    [urlScope, tasks, models]
  );
  const lens = resolveLens(fullMap, subParam);
  const sub = lens === 'main' ? null : lens;
  useEffect(() => {
    if (stale) void setParams(CLEAR_SCOPE_PARAMS);
    // an unowned deep link belongs to the first session it is shown with
    else if (unowned) void setParams({ ss: sessionId });
    // a stale task / model is dropped from the URL (replace, no history entry)
    else if (scope !== urlScope)
      void setParams({
        task: scope.task,
        model: scope.model,
        ss: isEmptyScope(scope, sub) ? null : sessionId,
      });
  }, [stale, unowned, scope, urlScope, sub, sessionId, setParams]);

  // nuqs evaluates a functional updater against `stateRef.current`, which React
  // only mutates inside the deferred state updater (after batching). Two
  // synchronous `setScope` calls in one act would therefore read the same stale
  // snapshot. Keep a local pending merge queue keyed by the queued params and
  // clear it once committed `params` arrive, while nuqs still merges plain keys.
  const paramsRef = useRef(params);
  paramsRef.current = params;
  type QueuedScopeParams = {
    task: number | null;
    model: string | null;
    sub: string | null;
    ss: string | null;
  };
  const pendingParamsRef = useRef<QueuedScopeParams | null>(null);
  const flushScheduledRef = useRef(false);
  useEffect(() => {
    pendingParamsRef.current = null;
  }, [params]);
  // Coalesce all setScope/setLens calls within the same tick into ONE setParams
  // call so nuqs performs a single URL write carrying every merged key.
  const scheduleScopeFlush = useCallback(() => {
    if (flushScheduledRef.current) return;
    flushScheduledRef.current = true;
    queueMicrotask(() => {
      flushScheduledRef.current = false;
      const merged = pendingParamsRef.current;
      if (merged) void setParams(merged);
    });
  }, [setParams]);

  const setScope = useCallback<SetScope>(
    (next, opts) => {
      const base: QueuedScopeParams = pendingParamsRef.current ?? paramsRef.current;
      const prevScope = normalizeScope(
        scopeForSession(base, sessionId).scope,
        tasks,
        models
      );
      const s1 = typeof next === 'function' ? next(prevScope) : next;
      const prevLens = resolveLens(fullMap, base.sub);
      const activeLens = prevLens === 'main' ? null : prevLens;
      // Close the lens only via a short-circuit predicate (never materialize a map).
      const dropLens =
        activeLens != null &&
        (opts?.clearLens || !scopeHasAgentEvent(fullMap, s1, activeLens));
      const effectiveSub = dropLens ? null : activeLens;
      const nextParams: QueuedScopeParams = {
        task: s1.task,
        model: s1.model,
        sub: effectiveSub,
        ss: isEmptyScope(s1, effectiveSub) ? null : sessionId,
      };
      pendingParamsRef.current = nextParams;
      scheduleScopeFlush();
    },
    [scheduleScopeFlush, sessionId, tasks, models, fullMap]
  );

  const setLens = useCallback(
    (id: string) => {
      const nextSub = id === 'main' ? null : id;
      const base = pendingParamsRef.current ?? paramsRef.current;
      const prevScope = scopeForSession(base, sessionId).scope;
      const nextParams: QueuedScopeParams = {
        task: base.task,
        model: base.model,
        sub: nextSub,
        ss: isEmptyScope(prevScope, nextSub) ? null : sessionId,
      };
      pendingParamsRef.current = nextParams;
      scheduleScopeFlush();
    },
    [scheduleScopeFlush, sessionId]
  );

  const clearAll = useCallback(
    () => {
      pendingParamsRef.current = null;
      void setParams(CLEAR_SCOPE_PARAMS);
    },
    [setParams]
  );

  const subs = useMemo(
    () => orderedSubagents(fullMap, ordinals),
    [fullMap, ordinals]
  );
  const taskSums = useMemo(() => taskSummaries(fullMap), [fullMap]);
  const scoped = useMemo(
    () =>
      deriveScopeDoc(fullMap, scope, {
        taskOf: taskWindows.taskOf,
        models: fullEventModels,
      }),
    [fullMap, scope, taskWindows, fullEventModels]
  );
  const map = useMemo(() => {
    // A lens on an agent with nothing in this scope shows an empty replay,
    // not the whole scope (deriveLensDoc falls back to its input).
    if (lens !== 'main' && !scoped.events.some((e) => e.agent === lens))
      return { ...scoped, events: [], agents: [], prs: [] };
    return deriveLensDoc(scoped, lens);
  }, [scoped, lens]);
  const lensLabel =
    lens === 'main' ? null : agentLabel(fullMap, lens, ordinals);
  const key = `${lens}|${scope.task ?? ''}|${scope.model ?? ''}`;
  return {
    key,
    fullMap,
    scopedMap: scoped,
    map,
    scope,
    setScope,
    lens,
    sub,
    setLens,
    clearAll,
    lensLabel,
    ordinals,
    tasks,
    models,
    subs,
    taskSums,
  };
}

export type ExplorerScope = ReturnType<typeof useExplorerScope>;
