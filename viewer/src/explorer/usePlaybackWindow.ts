import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  type KeyboardEvent,
} from 'react';
import type { SessionMap, SessionMapEvent } from '@/core/schema';
import {
  MS_PER_EVENT,
  SPEEDS,
  initialPlayback,
  playbackReducer,
  replayKeyAction,
} from '@/core/playback';
import { MAP_RADIUS } from '@/core/mapGeometry';
import {
  buildTree,
  cumulativeCost,
  errSource,
  eventNodeRefs,
  fileCoverage,
  findNext,
  findNextWhere,
  initialPlayhead,
  layoutTree,
  reviewMetrics,
  subagentOrdinal,
  type ErrorSource,
  type JumpKind,
} from '@/core/sessionMapModel';
import { sessionSignals } from '@/core/sessionSignals';

/** Everything the map, timeline and panels derive from the replayed map. */
export function useMapModel(map: SessionMap) {
  return useMemo(() => {
    const tree = buildTree(map);
    const nodes = layoutTree(tree, MAP_RADIUS);
    return {
      tree,
      nodes,
      refs: eventNodeRefs(map, tree),
      cumCost: cumulativeCost(map.events),
      ordinals: subagentOrdinal(map),
      review: reviewMetrics(map),
      coverage: fileCoverage(map),
      signals: sessionSignals(map),
    };
  }, [map]);
}

export type MapModel = ReturnType<typeof useMapModel>;

/**
 * The replay's playback window: the reducer (lazily loaded once per mount
 * against `map`'s event count), the rAF loop while playing, seeking/jumping,
 * and the replay region's keyboard shortcuts.
 */
export function usePlaybackWindow(map: SessionMap) {
  const [pb, dispatch] = useReducer(playbackReducer, map, (m) =>
    playbackReducer(initialPlayback, {
      type: 'load',
      n: m.events.length,
      start: initialPlayhead(m.events),
    })
  );

  // A refreshed map can arrive with a different event count while this
  // component stays mounted (same session, new contentHash). Keep n/p valid.
  useEffect(() => {
    dispatch({ type: 'sync', n: map.events.length });
  }, [map.events.length]);

  // rAF loop while playing: accumulate fractional events in a ref (NOT in React
  // state) and dispatch `advance` ONLY when >= 1 whole event has accrued, so
  // 60/120Hz frames that do not move `p` never re-render the React tree.
  const carryEventsRef = useRef(0);
  useEffect(() => {
    if (!pb.playing) return;
    carryEventsRef.current = 0;
    let raf = 0;
    let last: number | null = null;
    const frame = (t: number) => {
      const dt = last === null ? 0 : Math.max(0, t - last);
      last = t;
      if (dt > 0) {
        const speed = SPEEDS[pb.speedIdx] ?? 1;
        carryEventsRef.current += (dt * speed) / MS_PER_EVENT;
        const steps = Math.floor(carryEventsRef.current);
        if (steps >= 1) {
          carryEventsRef.current -= steps;
          dispatch({ type: 'advance', steps });
        }
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [pb.playing, pb.speedIdx]);

  const seek = useCallback(
    (index: number) => dispatch({ type: 'seek', index }),
    []
  );
  const jumpWhere = useCallback(
    (test: (e: SessionMapEvent) => boolean) => {
      const i = findNextWhere(map.events, pb.p, test);
      if (i != null) dispatch({ type: 'seek', index: i });
    },
    [map.events, pb.p]
  );
  const jump = useCallback(
    (kind: JumpKind) => {
      const i = findNext(map.events, pb.p, kind);
      if (i != null) dispatch({ type: 'seek', index: i });
    },
    [map.events, pb.p]
  );
  const jumpSource = useCallback(
    (src: ErrorSource) => jumpWhere((e) => e.err && errSource(e) === src),
    [jumpWhere]
  );

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const t = e.target as HTMLElement;
    if (t.closest('input, textarea, select, [contenteditable]')) return;
    // Focused buttons/tabs keep Space/Enter/arrows for their own activation and
    // roving navigation, but letter jumps (E/X/D/O/R) still work after clicking.
    if (
      t.closest('button, a[href], summary, [role="button"], [role="tab"], [role="option"]') &&
      (e.key === ' ' || e.key === 'Enter' || e.key.startsWith('Arrow') || e.key === 'Home' || e.key === 'End')
    )
      return;
    const action = replayKeyAction(e);
    if (!action) return;
    if (action.type === 'jump') {
      jump(action.kind);
      return;
    }
    e.preventDefault();
    dispatch(action);
  };

  return { pb, dispatch, seek, jump, jumpSource, onKeyDown };
}

export type PlaybackWindow = ReturnType<typeof usePlaybackWindow>;
