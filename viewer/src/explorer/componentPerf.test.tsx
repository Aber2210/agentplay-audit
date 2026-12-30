import { act, Profiler, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import { MAP_RADIUS } from '@/core/mapGeometry';
import {
  buildTree,
  clockAt,
  describeEvent,
  eventNodeRefs,
  layoutTree,
  subagentOrdinal,
  touchesOfFile,
} from '@/core/sessionMapModel';
import { deriveScopeDoc } from '@/core/sessionScope';
import { CATEGORIES } from '@/core/sessionLayout';
import { EventsPanel } from './TimelineEvents';
import { SessionMapSvg } from './SessionMapSvg';
import { SidePanels } from './SidePanels';
import { SessionHeader } from './SessionHeader';
import { ExplorerToolbar } from './ExplorerToolbar';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

function mountNode(node: React.ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => root!.render(node));
  return target;
}

describe('EventsPanel windowing and O(1) label lookups (T2C-17)', () => {
  const N = 20_000;
  const F = 5_000;
  const bigMap: SessionMap = sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: { id: 'big-ev', startedAt: '2026-01-01T00:00:00Z', durationMs: 2_000_000 },
    totals: {},
    files: Array.from({ length: F }, (_, i) => ({ id: i, repo: 'r0', path: `src/file${i}.ts` })),
    repos: [{ id: 'r0', name: 'repo' }],
    events: Array.from({ length: N }, (_, i) => ({
      seq: i,
      t: i * 100,
      kind: 'read',
      tool: 'Read',
      targets: [{ file: i % F, touch: 'read' }],
    })),
  });

  it('renders far fewer than 200 role=option nodes for 20k rows and pins far rows into view', () => {
    const rows = bigMap.events.map((_, i) => i);
    const onPin = vi.fn();
    const onHover = vi.fn();
    const el = mountNode(
      <EventsPanel
        map={bigMap}
        rows={rows}
        selected={new Set(CATEGORIES)}
        ordinals={subagentOrdinal(bigMap)}
        pinned={null}
        onPin={onPin}
        onHover={onHover}
        onClose={() => {}}
      />
    );
    expect(el.textContent).toContain('20,000 events');
    expect(el.querySelectorAll('[role="option"]').length).toBeLessThan(200);
    expect(el.querySelectorAll('[role="option"]').length).toBeGreaterThan(0);

    // Pin a far-away row: it scrolls into the window and becomes selected.
    act(() => root!.render(
      <EventsPanel
        map={bigMap}
        rows={rows}
        selected={new Set(CATEGORIES)}
        ordinals={subagentOrdinal(bigMap)}
        pinned={19_990}
        onPin={onPin}
        onHover={onHover}
        onClose={() => {}}
      />
    ));
    const sel = el.querySelector('[role="option"][aria-selected="true"]');
    expect(sel).not.toBeNull();
    expect(el.querySelectorAll('[role="option"]').length).toBeLessThan(200);

    // Scrolling near the end keeps DOM windowed.
    const listbox = el.querySelector('[role="listbox"]') as HTMLDivElement;
    listbox.scrollTop = 15_000 * 25;
    act(() => listbox.dispatchEvent(new Event('scroll', { bubbles: true })));
    expect(el.querySelectorAll('[role="option"]').length).toBeLessThan(200);
  });

  it('describeEvent full pass and touchesOfFile repeated lookups are fast after caching', () => {
    const ord = subagentOrdinal(bigMap);
    const t0 = performance.now();
    for (let i = 0; i < bigMap.events.length; i++) describeEvent(bigMap, bigMap.events[i], ord);
    const firstPassMs = performance.now() - t0;
    const t1 = performance.now();
    for (let i = 0; i < bigMap.events.length; i++) describeEvent(bigMap, bigMap.events[i], ord);
    const cachedPassMs = performance.now() - t1;
    expect(firstPassMs).toBeLessThan(200);
    expect(cachedPassMs).toBeLessThan(120);

    const t2 = performance.now();
    for (let i = 0; i < 5_000; i++) touchesOfFile(bigMap, i % F);
    expect(performance.now() - t2).toBeLessThan(150);
    expect(touchesOfFile(bigMap, 0).read).toBe(4);
  });
});

describe('SessionMapSvg tooltip updates only on node id change (T2C-18)', () => {
  it('does not re-render SVG subtree on 30 mousemoves within the same node and updates DOM position', () => {
    const m: SessionMap = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 'svg-perf', startedAt: '2026-01-01T00:00:00Z' },
      totals: {},
      repos: [{ id: 'r0', name: 'repo' }],
      files: [{ id: 0, repo: 'r0', path: 'src/a.ts' }],
      events: [
        { seq: 0, t: 0, kind: 'read', targets: [{ file: 0, touch: 'read' }] },
      ],
    });
    const tree = buildTree(m);
    const nodes = layoutTree(tree, MAP_RADIUS);
    const refs = eventNodeRefs(m, tree);
    const fileNode = nodes.find((n) => n.type === 'file')!;
    let renders = 0;
    const el = mountNode(
      <Profiler id="svg" onRender={() => { renders++; }}>
        <SessionMapSvg
          map={m}
          tree={tree}
          nodes={nodes}
          refs={refs}
          p={0}
          onSeek={() => {}}
          playing={false}
        />
      </Profiler>
    );
    const circle = el.querySelector(`circle[data-id="${fileNode.id}"]`)!;
    act(() => {
      circle.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: 40, clientY: 20 }));
    });
    expect(el.querySelector('[role="tooltip"]')).not.toBeNull();
    const rendersAfterFirstHover = renders;

    for (let k = 1; k <= 30; k++) {
      act(() => {
        circle.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: 40 + k * 2, clientY: 20 + k }));
      });
    }
    expect(renders).toBe(rendersAfterFirstHover);
    const tip = el.querySelector('[role="tooltip"]') as HTMLElement;
    // Direct DOM position updates still moved the tooltip to the latest coordinates.
    expect(tip.style.left).toBe(`${Math.max(8, 40 + 30 * 2 + 12)}px`);
    expect(tip.style.top).toBe(`${20 + 30 + 12}px`);
  });
});

describe('model-only scoped Span uses scoped startedAt (T2C-06)', () => {
  it('renders Span from rebased map.session.startedAt rather than full session start + scoped duration', () => {
    const fullMap: SessionMap = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: {
        id: 'span-scope',
        startedAt: '2026-09-10T10:00:00Z',
        durationMs: 1_200_000,
        models: ['mA', 'mB'],
      },
      totals: {},
      events: [
        { seq: 0, t: 0, kind: 'exec', tool: 'Bash', model: 'mA' },
        { seq: 1, t: 600_000, kind: 'llm', model: 'mB', in: 10, out: 5 },
        { seq: 2, t: 1_200_000, kind: 'exec', tool: 'Bash', model: 'mB' },
      ],
    });
    const scoped = deriveScopeDoc(fullMap, { task: null, model: 'mB' });
    expect(Date.parse(scoped.session.startedAt)).toBe(Date.parse(fullMap.session.startedAt) + 600_000);

    const el = mountNode(
      <NuqsAdapter>
        <SidePanels
          map={scoped}
          sessionStart={fullMap.session.startedAt}
          p={0}
          ordinals={subagentOrdinal(scoped)}
          cumCost={new Float64Array(scoped.events.length)}
          onSeek={() => {}}
          task={null}
          tasks={[]}
        />
      </NuqsAdapter>
    );
    const dts = Array.from(el.querySelectorAll('dt'));
    const spanDt = dts.find((dt) => dt.textContent === 'Span');
    expect(spanDt).toBeDefined();
    const spanDd = spanDt!.nextElementSibling as HTMLElement;
    const expected = `${clockAt(scoped.session.startedAt, 0).slice(0, 5)}–${clockAt(scoped.session.startedAt, scoped.session.durationMs).slice(0, 5)}`;
    expect(spanDd.textContent?.startsWith(expected)).toBe(true);
    const wrongOld = `${clockAt(fullMap.session.startedAt, 0).slice(0, 5)}–`;
    expect(spanDd.textContent?.startsWith(wrongOld)).toBe(false);
  });
});

describe('SessionHeader and ExplorerToolbar memo isolation (T2C-16 aux)', () => {
  it('memo(SessionHeader) skips re-render on parent updates when props are referentially stable', () => {
    const base = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: { id: 's-memo', agentTool: 'claude-code', startedAt: '2026-01-01T00:00:00Z', durationMs: 60_000 },
      totals: {},
      events: [],
    });
    let startedAtReads = 0;
    const session = {
      ...base.session,
      get startedAt() {
        startedAtReads += 1;
        return base.session.startedAt;
      },
    } as SessionMap['session'];
    const map = { ...base, session };
    const props = {
      map,
      row: null,
      lensLabel: null,
      onExitLens: () => undefined,
      filters: null,
    };
    function Host() {
      const [tick, setTick] = useState(0);
      return (
        <div>
          <button type="button" onClick={() => setTick((v) => v + 1)}>tick {tick}</button>
          <SessionHeader {...props} />
        </div>
      );
    }
    const el = mountNode(<Host />);
    const afterMount = startedAtReads;
    expect(afterMount).toBeGreaterThan(0);
    const btn = el.querySelector('button')!;
    act(() => {
      for (let i = 0; i < 10; i++) btn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(el.textContent).toContain('tick 10');
    expect(startedAtReads).toBe(afterMount);
  });

  it('memo(ExplorerToolbar) skips re-render on parent updates when props are referentially stable', () => {
    let sourceReads = 0;
    const tasks = [
      {
        n: 1,
        name: 'T1',
        get source() {
          sourceReads += 1;
          return 'turns';
        },
      },
      { n: 2, name: 'T2', source: 'turns' },
    ] as unknown as import('@/core/sessionScope').TaskWindow[];
    const props = {
      tasks,
      task: null,
      onTask: () => undefined,
      agents: [],
      lens: 'main',
      lensLabel: null,
      onLens: () => undefined,
      models: [],
      model: null,
      onModel: () => undefined,
      filtered: false,
      onClear: () => undefined,
    };
    function Host() {
      const [tick, setTick] = useState(0);
      return (
        <div>
          <button type="button" onClick={() => setTick((v) => v + 1)}>tick {tick}</button>
          <ExplorerToolbar {...props} />
        </div>
      );
    }
    const el = mountNode(<Host />);
    const afterMount = sourceReads;
    expect(afterMount).toBeGreaterThan(0);
    const btn = el.querySelector('button')!;
    act(() => {
      for (let i = 0; i < 10; i++) btn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(el.textContent).toContain('tick 10');
    expect(sourceReads).toBe(afterMount);
  });
});
