import { act, useState, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionExplorerSessionSchema,
  sessionMapSchema,
  type SessionMap,
} from '@/core/schema';
import { MAP_RADIUS } from '@/core/mapGeometry';
import type { SidebarTab } from '@/core/sessionLayout';
import { taskNoun } from '@/core/sessionScope';
import {
  buildTree,
  cumulativeCost,
  eventNodeRefs,
  fileCoverage,
  layoutTree,
  reviewMetrics,
  subagentOrdinal,
} from '@/core/sessionMapModel';
import { sessionSignals } from '@/core/sessionSignals';
import type { MapModel } from './usePlaybackWindow';
import { ExplorerSidebar, MapPane, TimelineStrip, type SidebarCtl } from './MapPlayerParts';
import { useExplorerScope } from './useExplorerScope';
import { useMapModel } from './usePlaybackWindow';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const map: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:abc12345-0000',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['claude-opus-5'],
  },
  totals: { calls: 2, requests: 1, costUsd: 0.25 },
  repos: [{ id: 'r0', name: 'backend', remote: 'org/backend' }],
  files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 1, op: 'edit' }],
  agents: [
    { id: 'main', parent: null, kind: 'main', cost: 0.25, calls: 2 },
    {
      id: 'sa-1',
      parent: 'main',
      kind: 'subagent',
      subagentType: 'Explore',
      cost: 0,
      calls: 1,
    },
  ],
  events: [
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 10 },
    {
      seq: 1,
      t: 1_000,
      agent: 'main',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 2,
      t: 2_000,
      agent: 'main',
      kind: 'error',
      err: true,
      source: 'llm',
      errClass: 'timeout',
    },
    { seq: 3, t: 3_000, agent: 'main', kind: 'user', chars: 12 },
    {
      seq: 4,
      t: 4_000,
      agent: 'sa-1',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 5,
      t: 5_000,
      agent: 'main',
      kind: 'llm',
      err: false,
      model: 'claude-opus-5',
      in: 50,
      out: 10,
      cost: 0.25,
    },
  ],
});

const emptyMap: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:empty',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 0,
  },
  totals: { calls: 0, requests: 0 },
  repos: [],
  files: [],
  agents: [],
  events: [],
});

const row = sessionExplorerSessionSchema.parse({
  sessionId: 'local:claude-code:abc12345-0000',
  startedAt: '2026-09-10T01:00:00Z',
  durationMs: 60_000,
  agentTool: 'claude-code',
  repos: ['backend'],
  calls: 2,
  userTurns: 2,
  costUsd: 0.25,
  sessionTitle: 'Two prompts',
});

function makeModel(m: SessionMap): MapModel {
  const tree = buildTree(m);
  return {
    tree,
    nodes: layoutTree(tree, MAP_RADIUS),
    refs: eventNodeRefs(m, tree),
    cumCost: cumulativeCost(m.events),
    ordinals: subagentOrdinal(m),
    review: reviewMetrics(m),
    coverage: fileCoverage(m),
    signals: sessionSignals(m),
  };
}

const model = makeModel(map);
const emptyModel = makeModel(emptyMap);

const mapTwoSubs: SessionMap = sessionMapSchema.parse({
  ...map,
  agents: [
    ...map.agents,
    {
      id: 'sa-2',
      parent: 'main',
      kind: 'subagent',
      subagentType: 'Plan',
      cost: 0,
      calls: 1,
    },
  ],
  events: [
    ...map.events,
    {
      seq: 6,
      t: 6_000,
      agent: 'sa-2',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
  ],
});

function Harness({ m = map }: { m?: SessionMap }) {
  const x = useExplorerScope(m.session.id, m);
  const model = useMapModel(x.map);
  const [collapsed, setCollapsed] = useState(false);
  const [mode, setMode] = useState<'session' | 'list'>('session');
  const [tab, setTab] = useState<SidebarTab | null>(null);
  const [seeked, setSeeked] = useState<number | null>(null);
  const [jumped, setJumped] = useState<string>('none');
  const sidebar: SidebarCtl = {
    mode,
    collapsed,
    setCollapsed,
    showList: () => setMode('list'),
    showSession: () => setMode('session'),
    list: <div>LIST ELEMENT</div>,
  };
  const subInfo = x.sub ? (x.subs.find((s) => s.id === x.sub) ?? null) : null;
  return (
    <div>
      <div style={{ height: 500 }}>
        <ExplorerSidebar
          x={x}
          model={model}
          row={row}
          sidebar={sidebar}
          subInfo={subInfo}
          tabParam={tab}
          onTab={setTab}
          insights={<div>INSIGHTS BODY</div>}
          p={2}
          onSeek={setSeeked}
          onJumpToTaskErrors={(t, seq) => setJumped(`${t}:${seq}`)}
        />
      </div>
      <div style={{ height: 400 }}>
        <MapPane
          map={x.map}
          model={model}
          p={2}
          onSeek={setSeeked}
          onNodeAction={() => false}
          filtered={false}
          filteredCopy="Prompt 1"
          playing={false}
          selected={new Set(['prompt', 'error'])}
        />
      </div>
      <TimelineStrip x={x} subInfo={subInfo} playing={false} p={2} collapsed={collapsed} />
      <output data-testid="seeked">{String(seeked)}</output>
      <output data-testid="task">{String(x.scope.task)}</output>
      <output data-testid="lens">{x.lens}</output>
      <output data-testid="tab">{String(tab)}</output>
      <output data-testid="jumped">{jumped}</output>
      <button data-testid="lens-sub" onClick={() => x.setLens('sa-1')}>
        open sub
      </button>
      <button
        data-testid="scope-task-1"
        onClick={() => x.setScope((s0) => ({ ...s0, task: 1 }))}
      >
        task 1
      </button>
    </div>
  );
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  localStorage.clear();
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  window.history.replaceState(null, '', '/');
  vi.restoreAllMocks();
});

async function mount(ui: ReactNode = <Harness />) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  await act(async () => {
    root!.render(<NuqsAdapter>{ui}</NuqsAdapter>);
  });
  return {
    host: target,
    unmount: () => {
      act(() => root!.unmount());
      target.remove();
      if (host === target) {
        host = null;
        root = null;
      }
    },
  };
}

const clickAsync = async (el: Element | null) => {
  if (!el) throw new Error('missing element');
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const buttonByText = (scope: HTMLElement, text: string) =>
  Array.from(scope.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text
  ) ?? null;

describe('ExplorerSidebar', () => {
  it('renders session mode, list mode, collapsed rail and subagent mode', async () => {
    const view = await mount();
    // Session mode: SessionSidebar with tabs and the whole-session error.
    expect(view.host.textContent).toContain('Two prompts');
    expect(view.host.textContent).toContain('1 error');

    // Open the Errors tab: the whole-session error row seeks the playhead.
    const errorsTab = Array.from(view.host.querySelectorAll('[role="tab"]')).find(
      (t) => t.textContent?.includes('Errors')
    );
    expect(errorsTab).toBeDefined();
    await clickAsync(errorsTab ?? null);
    const errRow = view.host.querySelector(
      'button[aria-label*="at event 2"]'
    ) as HTMLButtonElement | null;
    expect(errRow).not.toBeNull();
    await clickAsync(errRow);
    expect(view.host.querySelector('[data-testid="seeked"]')?.textContent).toBe(
      '2'
    );

    // Tabs and insights body flow through.
    const insightsTab = Array.from(
      view.host.querySelectorAll('[role="tab"]')
    ).find((t) => t.textContent?.includes('Insights'));
    await clickAsync(insightsTab ?? null);
    expect(view.host.querySelector('[data-testid="tab"]')?.textContent).toBe(
      'insights'
    );
    expect(view.host.textContent).toContain('INSIGHTS BODY');

    // Subagent mode: open the lens, see the helper sidebar and go back.
    await clickAsync(view.host.querySelector('[data-testid="lens-sub"]'));
    expect(view.host.textContent).toContain('Subagent 1 of 1 · Explore');
    expect(view.host.textContent).toContain('Touched by this helper');
    expect(
      view.host.querySelector('button[aria-label="Previous subagent"]')
    ).not.toBeNull();
    const back = buttonByText(view.host, 'Main session');
    expect(back).not.toBeNull();
    await clickAsync(back);
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe(
      'main'
    );

    // Collapse → rail; expanding restores.
    const collapse = view.host.querySelector(
      'button[aria-label="Collapse sidebar"]'
    );
    expect(collapse).not.toBeNull();
    await clickAsync(collapse);
    const rail = view.host.querySelector(
      'button[aria-label^="Show sidebar"]'
    );
    expect(rail).not.toBeNull();
    await clickAsync(rail);
    expect(view.host.querySelector('button[aria-label="Collapse sidebar"]')).not.toBeNull();
    view.unmount();
  });

  it('renders the caller-provided list node in list mode', async () => {
    let setSidebarMode: ((m: 'list' | 'session') => void) | null = null;
    function ListHarness() {
      const x = useExplorerScope(map.session.id, map);
      const model = useMapModel(x.map);
      const [mode, setMode] = useState<'session' | 'list'>('list');
      setSidebarMode = setMode;
      const sidebar: SidebarCtl = {
        mode,
        collapsed: false,
        setCollapsed: () => undefined,
        showList: () => setMode('list'),
        showSession: () => setMode('session'),
        list: <div>LIST ELEMENT</div>,
      };
      return (
        <ExplorerSidebar
          x={x}
          model={model}
          row={row}
          sidebar={sidebar}
          subInfo={null}
          tabParam={null}
          onTab={() => undefined}
          insights={null}
          p={0}
          onSeek={() => undefined}
        />
      );
    }
    const view = await mount(<ListHarness />);
    expect(view.host.textContent).toBe('LIST ELEMENT');
    expect(setSidebarMode).not.toBeNull();
    view.unmount();
  });

  it('selects tasks from the sidebar and jumps to errors hidden by the scope', async () => {
    const view = await mount();
    const tasks = (await import('@/core/sessionScope')).sessionTasks(map).tasks;
    const noun = taskNoun(tasks);
    const taskRow = view.host.querySelector(`button[aria-label^="${noun.one} 2:"]`);
    expect(taskRow).not.toBeNull();
    await clickAsync(taskRow);
    expect(view.host.querySelector('[data-testid="task"]')?.textContent).toBe('2');

    const errorsTab = Array.from(view.host.querySelectorAll('[role="tab"]')).find(
      (t) => t.textContent?.includes('Errors')
    );
    await clickAsync(errorsTab ?? null);
    const errRow = view.host.querySelector('button[aria-label*="at event 2"]');
    expect(errRow).not.toBeNull();
    await clickAsync(errRow);
    expect(view.host.querySelector('[data-testid="jumped"]')?.textContent).toMatch(/:2$/);
    view.unmount();
  });

  it('steps between subagents from the sidebar and the collapsed strip', async () => {
    const view = await mount(<Harness m={mapTwoSubs} />);
    await clickAsync(view.host.querySelector('[data-testid="lens-sub"]'));
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe('sa-1');
    const next = view.host.querySelector('button[aria-label="Next subagent"]');
    expect(next).not.toBeNull();
    await clickAsync(next);
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe('sa-2');
    const prev = view.host.querySelector('button[aria-label="Previous subagent"]');
    expect(prev).not.toBeNull();
    await clickAsync(prev);
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe('sa-1');

    // Collapse the sidebar while a subagent is open: the strip steps too.
    await clickAsync(view.host.querySelector('button[aria-label="Collapse sidebar"]'));
    const stripNext = view.host.querySelector('button[aria-label="Next subagent"]');
    expect(stripNext).not.toBeNull();
    await clickAsync(stripNext);
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe('sa-2');
    const stripPrev = view.host.querySelector('button[aria-label="Previous subagent"]');
    expect(stripPrev).not.toBeNull();
    await clickAsync(stripPrev);
    expect(view.host.querySelector('[data-testid="lens"]')?.textContent).toBe('sa-1');
    view.unmount();
  });
});

describe('MapPane', () => {
  it('renders the svg map when events exist and an empty state otherwise', async () => {
    const view = await mount(
      <MapPane
        map={map}
        model={model}
        p={0}
        onSeek={() => undefined}
        onNodeAction={() => false}
        filtered={false}
        filteredCopy=""
        playing={false}
        selected={new Set(['prompt'])}
      />
    );
    expect(view.host.querySelector('svg')).not.toBeNull();
    view.unmount();

    const emptyView = await mount(
      <MapPane
        map={emptyMap}
        model={emptyModel}
        p={0}
        onSeek={() => undefined}
        onNodeAction={() => false}
        filtered
        filteredCopy="Prompt 1 · Model: gpt"
        playing={false}
        selected={new Set(['prompt'])}
      />
    );
    expect(emptyView.host.textContent).toContain('Nothing in this scope');
    expect(emptyView.host.textContent).toContain('Prompt 1 · Model: gpt');
    emptyView.unmount();

    const unfilteredEmpty = await mount(
      <MapPane
        map={emptyMap}
        model={emptyModel}
        p={0}
        onSeek={() => undefined}
        onNodeAction={() => false}
        filtered={false}
        filteredCopy=""
        playing={false}
        selected={new Set(['prompt'])}
      />
    );
    expect(unfilteredEmpty.host.textContent).toContain(
      'The map has no events to replay.'
    );
    unfilteredEmpty.unmount();
  });
});

describe('TimelineStrip task scope', () => {
  it('shows the task strip when a task is scoped and steps to the next one', async () => {
    const view = await mount();
    expect(view.host.querySelector('[role="status"]')).toBeNull();
    // The strip shows a scoped task when the sidebar is collapsed (or playing).
    await clickAsync(view.host.querySelector('button[aria-label="Collapse sidebar"]'));
    await clickAsync(view.host.querySelector('[data-testid="scope-task-1"]'));
    const strip = view.host.querySelector('[role="status"]');
    expect(strip).not.toBeNull();
    expect(strip?.textContent).toMatch(/1\/\d/);

    const tasks = (await import('@/core/sessionScope')).sessionTasks(map).tasks;
    const noun = taskNoun(tasks);
    expect(tasks.length).toBeGreaterThan(1);
    const nextLabel = `Next ${noun.one.toLowerCase()}`;
    const prevLabel = `Previous ${noun.one.toLowerCase()}`;
    const next = view.host.querySelector(`button[aria-label="${nextLabel}"]`);
    const prev = view.host.querySelector(`button[aria-label="${prevLabel}"]`);
    expect(next).not.toBeNull();
    expect(prev).not.toBeNull();
    await clickAsync(next);
    expect(view.host.querySelector('[data-testid="task"]')?.textContent).toBe('2');
    await clickAsync(prev);
    expect(view.host.querySelector('[data-testid="task"]')?.textContent).toBe('1');

    const clearLabel = `Clear the ${noun.one.toLowerCase()} filter`;
    const clear = view.host.querySelector(`button[aria-label="${clearLabel}"]`);
    expect(clear).not.toBeNull();
    await clickAsync(clear);
    expect(view.host.querySelector('[data-testid="task"]')?.textContent).toBe(
      'null'
    );
    view.unmount();
  });
});
