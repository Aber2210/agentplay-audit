import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { sessionExplorerSessionSchema } from '@/core/schema';
import {
  costLabel,
  outputsLine,
  type ErrorGroup,
  type SubagentInfo,
  type TaskErrors,
  type TouchedGroup,
} from '@/core/sessionLayout';
import { taskNoun, type TaskSummary, type TaskWindow } from '@/core/sessionScope';
import { fmtTok } from '@/core/sessionMapModel';
import {
  CollapseButton,
  ScopeStrip,
  SessionListHeader,
  SessionSidebar,
  SidebarFrame,
  SidebarRail,
  SubagentFacts,
  SubagentInspector,
  SubagentSidebar,
  type SessionSidebarProps,
} from './SessionSidebar';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mounted: { el: HTMLDivElement; root: Root }[] = [];

afterEach(() => {
  for (const m of mounted.splice(0)) {
    act(() => m.root.unmount());
    m.el.remove();
  }
});

function mount(node: ReactNode) {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const r = createRoot(el);
  act(() => r.render(node));
  const entry = { el, root: r };
  mounted.push(entry);
  return {
    host: el,
    rerender: (next: ReactNode) => act(() => r.render(next)),
    unmount: () => {
      const i = mounted.indexOf(entry);
      if (i >= 0) mounted.splice(i, 1);
      act(() => r.unmount());
      el.remove();
    },
  };
}

const click = (el: Element | null) => {
  if (!el) throw new Error('missing element');
  act(() => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const byText = (scope: HTMLElement, text: string, sel = 'button') =>
  Array.from(scope.querySelectorAll(sel)).find(
    (el) => el.textContent?.trim() === text
  ) ?? null;

const row = sessionExplorerSessionSchema.parse({
  sessionId: 's1',
  startedAt: '2026-09-10T10:00:00Z',
  durationMs: 65_000,
  agentTool: 'claude-code',
  repos: ['backend'],
  calls: 3,
  userTurns: 2,
  costUsd: 0.12,
  sessionTitle: 'Fix billing',
});

const startedAt = '2026-09-10T10:00:00Z';
const tasks: TaskWindow[] = [
  { n: 1, name: 'Fix parser', named: true, source: 'turns', start: 0, end: 3, startT: 0, endT: 2_000 },
  { n: 2, name: 'Prompt 2', named: false, source: 'turns', start: 4, end: 7, startT: 3_000, endT: 5_000 },
];
const noun = taskNoun(tasks);

const outputs = {
  commits: 2,
  prsMerged: 1,
  prsClosed: 0,
  prComments: 0,
  ticketsCreated: 0,
  ticketsUpdated: 0,
  artifacts: 0,
  skillsCreated: 0,
  skillsUpdated: 0,
  modelSwitches: 0,
};

const sums = new Map<number, TaskSummary>([
  [
    1,
    {
      requests: 2,
      calls: 4,
      cost: 1.5,
      tokens: 1200,
      outputs,
      prsCreated: 1,
      promptChars: 10,
      promptImages: 2,
      promptUrls: 0,
      agents: ['main'],
      models: ['m'],
    },
  ],
]);

const subs: SubagentInfo[] = [
  {
    id: 'sub-1',
    index: 1,
    label: '1 · Explore',
    type: 'Explore',
    window: { start: 1, end: 3 },
    startT: 500,
    endT: 1_500,
    calls: 2,
    requests: 1,
    cost: 0.4,
    tokens: 900,
    parentTask: 1,
  },
  {
    id: 'sub-2',
    index: 2,
    label: '2 · Review',
    type: 'general-purpose',
    window: { start: 5, end: 6 },
    startT: 3_500,
    endT: 4_200,
    calls: 1,
    requests: 0,
    cost: 0,
    tokens: 0,
    parentTask: null,
  },
];

const errorGroups: ErrorGroup[] = [
  {
    errClass: 'exit_code',
    label: 'non-zero exit',
    provider: false,
    errors: [
      {
        index: 2,
        seq: 2,
        t: 1_000,
        label: 'pytest',
        errClass: 'exit_code',
        exitCode: 1,
        durMs: 42_000,
        target: 'backend/tests',
        task: 1,
        agent: 'main',
      },
      { index: 4, seq: 5, t: 3_000, label: 'npm test', errClass: 'exit_code', agent: 'main' },
    ],
    worstRun: 3,
    worstRunLabel: 'pytest',
  },
  {
    errClass: 'rate_limit',
    label: 'rate limit',
    provider: true,
    errors: [],
    worstRun: 1,
  },
];

const taskErrors = new Map<number, TaskErrors>([[1, { count: 2, firstSeq: 5 }]]);

function makeProps(over: Partial<SessionSidebarProps> = {}): SessionSidebarProps {
  return {
    row,
    title: 'Session title',
    startedAt,
    durationMs: 65_000,
    costUsd: 0.12,
    prCount: 1,
    errors: 2,
    tasks,
    taskSums: sums,
    task: null,
    onSelectTask: vi.fn(),
    subs,
    onOpenSub: vi.fn(),
    tabs: ['tasks', 'errors', 'subagents', 'insights'],
    tab: 'tasks',
    onTab: vi.fn(),
    insights: <div>INSIGHTS PANEL</div>,
    onShowList: vi.fn(),
    onCollapse: vi.fn(),
    onFocusCategory: vi.fn(),
    errorGroups,
    playheadSeq: 2,
    onSelectError: vi.fn(),
    taskErrors,
    onJumpToTaskErrors: vi.fn(),
    ...over,
  };
}

describe('SessionSidebar', () => {
  it('renders the session card, chips and tabs with working callbacks', () => {
    const props = makeProps();
    const view = mount(<SessionSidebar {...props} />);

    expect(view.host.textContent).toContain('Session title');
    expect(view.host.textContent).toContain('UTC');
    expect(view.host.textContent).toContain('1m 05s');

    click(byText(view.host, 'All sessions'));
    expect(props.onShowList).toHaveBeenCalledTimes(1);
    click(view.host.querySelector('button[aria-label="Collapse sidebar"]'));
    expect(props.onCollapse).toHaveBeenCalledTimes(1);

    // Chips: agent, task count, PRs, subagents, errors.
    expect(view.host.textContent).toContain('Claude Code');
    expect(view.host.textContent).toContain(`2 ${noun.many.toLowerCase()}`);
    click(view.host.querySelector('button[title="Show outputs on the timeline"]'));
    expect(props.onFocusCategory).toHaveBeenCalledWith('out');
    click(view.host.querySelector('button[title="Show the subagents"]'));
    expect(props.onTab).toHaveBeenCalledWith('subagents');
    click(view.host.querySelector('button[title="Show errors on the timeline"]'));
    expect(props.onFocusCategory).toHaveBeenCalledWith('error');
    expect(view.host.textContent).toContain('2 errors');
    expect(view.host.textContent).toContain('1 PR');
    expect(view.host.textContent).toContain('2 subagents');

    // Tabs: labels, counts, aria-selected, click.
    const tabs = Array.from(view.host.querySelectorAll('[role="tab"]'));
    expect(tabs).toHaveLength(4);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[0].textContent).toContain(noun.many);
    expect(tabs[0].textContent).toContain('2');
    expect(tabs[1].textContent).toContain('Errors');
    expect(tabs[1].textContent).toContain('2');
    expect(tabs[2].textContent).toContain('Subagents');
    expect(tabs[2].textContent).toContain('2');
    expect(tabs[3].textContent).toContain('Insights');
    click(tabs[1]);
    expect(props.onTab).toHaveBeenCalledWith('errors');
    view.unmount();
  });

  it('renders the tasks tab with selection, outputs, image counts and error tags', () => {
    const props = makeProps();
    const view = mount(<SessionSidebar {...props} />);

    const list = view.host.querySelector(
      `ul[aria-label="${noun.many} in this session"]`
    );
    expect(list).not.toBeNull();
    const allRow = list?.querySelector('li button[aria-pressed="true"]');
    expect(allRow?.textContent).toContain(`All ${noun.many.toLowerCase()}`);
    expect(view.host.textContent).toContain(outputsLine(outputs, 1));

    const task1 = view.host.querySelector(`button[aria-label^="${noun.one} 1: Fix parser"]`);
    expect(task1).not.toBeNull();
    expect(task1?.getAttribute('aria-label')).toContain('2 images');
    expect(view.host.textContent).not.toContain('1 image');
    expect(view.host.textContent).toContain('2 images');
    expect(task1?.getAttribute('aria-pressed')).toBe('false');
    click(task1);
    expect(props.onSelectTask).toHaveBeenCalledWith(1);

    // The error tag is a separate control that jumps to the task's first error.
    const errTag = view.host.querySelector(
      `button[aria-label="${noun.one} 1: 2 errors. Show them"]`
    );
    expect(errTag).not.toBeNull();
    click(errTag);
    expect(props.onJumpToTaskErrors).toHaveBeenCalledWith(1, 5);

    // Row for a task without a summary still renders with zero cost/calls.
    const task2 = view.host.querySelector(`button[aria-label^="${noun.one} 2:"]`);
    expect(task2).not.toBeNull();

    // Selected task: clicking it again clears the selection.
    const selected = makeProps({
      task: 1,
      onSelectTask: vi.fn(),
    });
    const selectedView = mount(<SessionSidebar {...selected} />);
    const selectedRow = selectedView.host.querySelector(
      `button[aria-label^="${noun.one} 1: Fix parser"]`
    );
    expect(selectedRow?.getAttribute('aria-pressed')).toBe('true');
    click(selectedRow);
    expect(selected.onSelectTask).toHaveBeenCalledWith(null);
    selectedView.unmount();

    // Without jump handlers the error tag button is disabled.
    const noJump = makeProps({ onJumpToTaskErrors: undefined });
    const noJumpView = mount(<SessionSidebar {...noJump} />);
    const disabledTag = noJumpView.host.querySelector(
      `button[aria-label="${noun.one} 1: 2 errors. Show them"]`
    );
    expect((disabledTag as HTMLButtonElement).disabled).toBe(true);
    noJumpView.unmount();
    view.unmount();
  });

  it('renders error groups with provider flags, run markers and selectable rows', () => {
    const props = makeProps({ tab: 'errors' });
    const view = mount(<SessionSidebar {...props} />);

    expect(view.host.querySelector('#se-sidebar-tab-errors')?.getAttribute('aria-selected')).toBe(
      'true'
    );
    expect(view.host.textContent).toContain('non-zero exit');
    expect(view.host.textContent).toContain('provider-side');
    expect(view.host.textContent).toContain('3× pytest in a row');

    const first = view.host.querySelector(
      'button[aria-label="non-zero exit: pytest at event 2"]'
    ) as HTMLButtonElement;
    expect(first).not.toBeNull();
    expect(first.title).toBe('pytest · non-zero exit · exit 1');
    expect(first.disabled).toBe(false);
    expect(first.textContent).toContain('exit 1');
    expect(first.textContent).toContain('backend/tests');
    click(first);
    expect(props.onSelectError).toHaveBeenCalledWith(errorGroups[0].errors[0]);

    const second = view.host.querySelector(
      'button[aria-label="non-zero exit: npm test at event 5"]'
    ) as HTMLButtonElement;
    expect(second.title).toBe('npm test · non-zero exit');
    click(second);
    expect(props.onSelectError).toHaveBeenCalledTimes(2);

    // Without a select handler every row is disabled.
    const noSelect = makeProps({ tab: 'errors', onSelectError: undefined });
    const noSelectView = mount(<SessionSidebar {...noSelect} />);
    const disabledRow = noSelectView.host.querySelector(
      'button[aria-label="non-zero exit: pytest at event 2"]'
    ) as HTMLButtonElement;
    expect(disabledRow.disabled).toBe(true);
    noSelectView.unmount();

    // Empty error list.
    const empty = makeProps({ tab: 'errors', errorGroups: [] });
    const emptyView = mount(<SessionSidebar {...empty} />);
    expect(emptyView.host.textContent).toContain('No errors in this session.');
    emptyView.unmount();

    // Nullable playheadSeq/taskErrors defaults.
    const defaults = makeProps({ tab: 'errors', playheadSeq: undefined });
    const defaultsView = mount(<SessionSidebar {...defaults} />);
    expect(defaultsView.host.textContent).toContain('non-zero exit');
    defaultsView.unmount();
    view.unmount();
  });

  it('renders the subagents tab and opens a subagent', () => {
    const props = makeProps({ tab: 'subagents' });
    const view = mount(<SessionSidebar {...props} />);

    expect(
      view.host.querySelector('ul[aria-label="Subagents in this session"]')
    ).not.toBeNull();
    const first = view.host.querySelector('button[aria-label="Open 1 · Explore"]');
    expect(first).not.toBeNull();
    expect(view.host.textContent).toContain('2 calls');
    expect(view.host.textContent).toContain(costLabel(0.4));
    expect(view.host.textContent).toContain(`in ${noun.one.toLowerCase()} 1 · Fix parser`);
    click(first);
    expect(props.onOpenSub).toHaveBeenCalledWith('sub-1');

    const second = view.host.querySelector('button[aria-label="Open 2 · Review"]');
    expect(second).not.toBeNull();
    expect(second?.textContent).toContain('cost n/a');
    click(second);
    expect(props.onOpenSub).toHaveBeenCalledWith('sub-2');
    view.unmount();
  });

  it('renders the insights panel, hides the subagent chip without the tab, and handles a null row', () => {
    const insights = makeProps({ tab: 'insights' });
    const view = mount(<SessionSidebar {...insights} />);
    expect(view.host.textContent).toContain('INSIGHTS PANEL');
    view.unmount();

    const noSubsTab = makeProps({
      tabs: ['tasks', 'errors', 'insights'],
      tab: 'tasks',
    });
    const noSubsView = mount(<SessionSidebar {...noSubsTab} />);
    expect(
      noSubsView.host.querySelector('button[title="Show the subagents"]')
    ).toBeNull();
    expect(noSubsView.host.textContent).toContain('2 subagents');
    noSubsView.unmount();

    const nullRow = makeProps({ row: null });
    const nullView = mount(<SessionSidebar {...nullRow} />);
    expect(nullView.host.textContent).not.toContain('Claude Code');
    nullView.unmount();
  });
});

describe('SessionSidebar small primitives', () => {
  it('renders header, collapse button, rail and frame with callbacks', () => {
    const onCollapse = vi.fn();
    const onExpand = vi.fn();
    const view = mount(
      <SidebarFrame>
        <SessionListHeader count={5} onCollapse={onCollapse} />
        <CollapseButton onCollapse={onCollapse} />
        <SidebarRail label="Sessions" onExpand={onExpand} />
      </SidebarFrame>
    );
    expect(view.host.textContent).toContain('Sessions');
    expect(view.host.textContent).toContain('5');
    const collapseButtons = view.host.querySelectorAll(
      'button[aria-label="Collapse sidebar"]'
    );
    expect(collapseButtons).toHaveLength(2);
    click(collapseButtons[0]);
    expect(onCollapse).toHaveBeenCalledTimes(1);
    click(collapseButtons[1]);
    expect(onCollapse).toHaveBeenCalledTimes(2);

    const rail = view.host.querySelector(
      'button[aria-label="Show sidebar (Sessions)"]'
    );
    expect(rail).not.toBeNull();
    expect(rail?.textContent).toContain('Sessions');
    click(rail);
    expect(onExpand).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('renders SubagentFacts and SubagentInspector', () => {
    const view = mount(
      <>
        <SubagentFacts sub={subs[0]} tasks={tasks} startedAt={startedAt} />
        <SubagentInspector sub={subs[1]} tasks={tasks} startedAt={startedAt} />
      </>
    );
    const labels = Array.from(view.host.querySelectorAll('dt')).map(
      (dt) => dt.textContent
    );
    expect(labels).toEqual([
      'When',
      'Steps',
      'Calls',
      'Cost',
      'Tokens',
      'Spawned in',
      'When',
      'Steps',
      'Calls',
      'Cost',
      'Tokens',
    ]);
    expect(view.host.textContent).toContain('2–4');
    expect(view.host.textContent).toContain('2 · 1 requests');
    expect(view.host.textContent).toContain(fmtTok(900));
    expect(view.host.textContent).toContain(
      `${noun.one.toLowerCase()} 1 · Fix parser`
    );
    expect(view.host.textContent).toContain('general-purpose');
    expect(view.host.textContent).toContain('2 · Review');
    expect(view.host.textContent).toContain('Map and timeline show only this helper');
    view.unmount();
  });

  it('renders SubagentSidebar navigation and touched groups', () => {
    const groups: TouchedGroup[] = [
      {
        id: 'g1',
        name: 'backend',
        items: [
          { id: 'i1', name: 'a.py', type: 'file', count: 2 },
          { id: 'i2', name: 'search', type: 'mcptool', count: 1 },
        ],
      },
    ];
    const onBack = vi.fn();
    const onStep = vi.fn();
    const onCollapse = vi.fn();
    const make = (over: Partial<Parameters<typeof SubagentSidebar>[0]> = {}) => (
      <SubagentSidebar
        sub={subs[0]}
        total={3}
        tasks={tasks}
        startedAt={startedAt}
        groups={groups}
        onBack={onBack}
        onStep={onStep}
        canPrev={false}
        canNext
        onCollapse={onCollapse}
        {...over}
      />
    );
    const view = mount(make());

    expect(view.host.textContent).toContain('Subagent 1 of 3 · Explore');
    expect(view.host.textContent).toContain('Touched by this helper · 2');
    expect(view.host.textContent).toContain('backend');
    expect(view.host.textContent).toContain('a.py');
    expect(view.host.textContent).toContain('search');

    click(byText(view.host, 'Main session'));
    expect(onBack).toHaveBeenCalledTimes(1);
    click(view.host.querySelector('button[aria-label="Collapse sidebar"]'));
    expect(onCollapse).toHaveBeenCalledTimes(1);

    const prev = view.host.querySelector(
      'button[aria-label="Previous subagent"]'
    ) as HTMLButtonElement;
    const next = view.host.querySelector(
      'button[aria-label="Next subagent"]'
    ) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    expect(next.disabled).toBe(false);
    click(next);
    expect(onStep).toHaveBeenCalledWith(1);

    view.rerender(make({ canPrev: true, canNext: false }));
    const prev2 = view.host.querySelector(
      'button[aria-label="Previous subagent"]'
    ) as HTMLButtonElement;
    const next2 = view.host.querySelector(
      'button[aria-label="Next subagent"]'
    ) as HTMLButtonElement;
    expect(prev2.disabled).toBe(false);
    expect(next2.disabled).toBe(true);
    click(prev2);
    expect(onStep).toHaveBeenCalledWith(-1);

    // No touched groups: explanatory empty state.
    view.rerender(make({ groups: [] }));
    expect(view.host.textContent).toContain(
      'This helper touched no files or tools in this scope.'
    );
    view.unmount();
  });

  it('renders ScopeStrip navigation, optional progress and optional clear', () => {
    const onPrev = vi.fn();
    const onNext = vi.fn();
    const onClear = vi.fn();
    const base = {
      lead: 'Prompt 2',
      name: 'Fix billing',
      meta: '2 calls · 1 error',
      prevLabel: 'Previous prompt',
      nextLabel: 'Next prompt',
      clearLabel: 'Clear scope',
      onPrev,
      onNext,
      onClear,
    };
    const view = mount(
      <ScopeStrip {...base} progress={0.42} canPrev={false} canNext />
    );
    expect(view.host.textContent).toContain('Prompt 2');
    expect(view.host.textContent).toContain('Fix billing');
    expect(view.host.textContent).toContain('2 calls · 1 error');
    const bar = view.host.querySelector('[role="progressbar"]');
    expect(bar?.getAttribute('aria-valuenow')).toBe('42');
    expect((bar?.firstElementChild as HTMLElement).style.width).toBe('42%');
    const prev = view.host.querySelector(
      'button[aria-label="Previous prompt"]'
    ) as HTMLButtonElement;
    const next = view.host.querySelector(
      'button[aria-label="Next prompt"]'
    ) as HTMLButtonElement;
    const clear = view.host.querySelector(
      'button[aria-label="Clear scope"]'
    ) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    expect(next.disabled).toBe(false);
    click(next);
    expect(onNext).toHaveBeenCalledTimes(1);
    click(clear);
    expect(onClear).toHaveBeenCalledTimes(1);

    // Without progress or clear handler the extras disappear.
    view.rerender(
      <ScopeStrip
        {...base}
        progress={null}
        onClear={null}
        canPrev
        canNext={false}
      />
    );
    expect(view.host.querySelector('[role="progressbar"]')).toBeNull();
    expect(
      view.host.querySelector('button[aria-label="Clear scope"]')
    ).toBeNull();
    const prev2 = view.host.querySelector(
      'button[aria-label="Previous prompt"]'
    ) as HTMLButtonElement;
    const next2 = view.host.querySelector(
      'button[aria-label="Next prompt"]'
    ) as HTMLButtonElement;
    expect(prev2.disabled).toBe(false);
    expect(next2.disabled).toBe(true);
    click(prev2);
    expect(onPrev).toHaveBeenCalledTimes(1);
    view.unmount();
  });
});
