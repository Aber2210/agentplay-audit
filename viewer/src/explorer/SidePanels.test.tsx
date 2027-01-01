import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import {
  cumulativeCost,
  reviewMetrics,
  subagentOrdinal,
  type ErrorSource,
} from '@/core/sessionMapModel';
import { sessionSignals } from '@/core/sessionSignals';
import { modelUsage, sessionTasks } from '@/core/sessionScope';
import { TaskWindow, taskNoun } from '@/core/sessionScope';
import { detailsTitle } from '@/core/sessionLayout';
import { InsightsPanel, SidePanels } from './SidePanels';

vi.mock('./PromptImages', () => ({
  PromptImages: () => <div data-testid="prompt-images" />,
}));

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const map: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:abc12345-0000',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['claude-opus-5', 'gpt-4.1'],
    outcome: 'verified',
  },
  totals: { calls: 4, requests: 2, prsCreated: 1 },
  repos: [{ id: 'r0', name: 'backend', remote: 'org/backend' }],
  files: [
    { id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 2, op: 'edit' },
    { id: 1, repo: 'r0', path: 'src/b.py', reads: 1, edits: 0, op: 'read' },
  ],
  agents: [
    { id: 'main', parent: null, kind: 'main', cost: 0.7, calls: 3 },
    {
      id: 'sa-1',
      parent: 'main',
      kind: 'subagent',
      subagentType: 'Explore',
      cost: 0,
      calls: 1,
    },
  ],
  prs: [
    {
      provider: 'github',
      repo: 'backend',
      number: 7,
      url: 'https://github.com/org/backend/pull/7',
      seq: 8,
      state: 'merged',
    },
  ],
  events: [
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 20 },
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
      kind: 'read',
      err: false,
      tool: 'Read',
      verb: 'Read',
      cat: 'file',
      targets: [{ file: 1, touch: 'read' }],
    },
    {
      seq: 3,
      t: 3_000,
      agent: 'main',
      kind: 'llm',
      err: false,
      model: 'claude-opus-5',
      in: 100,
      out: 25,
      cost: 0.5,
    },
    {
      seq: 4,
      t: 4_000,
      agent: 'main',
      kind: 'mcp',
      err: true,
      server: 'ctx',
      tool: 'lookup',
      errClass: 'timeout',
    },
    {
      seq: 5,
      t: 5_000,
      agent: 'main',
      kind: 'error',
      err: true,
      source: 'llm',
      errClass: 'timeout',
    },
    { seq: 6, t: 6_000, agent: 'main', kind: 'skill', err: false, skill: 'artifact-design' },
    {
      seq: 7,
      t: 7_000,
      agent: 'sa-1',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 8,
      t: 8_000,
      agent: 'main',
      kind: 'commit',
      err: false,
      vcs: { provider: 'github', action: 'commit' },
      repo: 'r0',
      sha: 'abc1234',
      files: 2,
      ins: 5,
      del: 1,
    },
    {
      seq: 9,
      t: 9_000,
      agent: 'main',
      kind: 'llm',
      err: false,
      model: 'gpt-4.1',
      in: 50,
      out: 10,
      cost: 0.2,
    },
    {
      seq: 10,
      t: 10_000,
      agent: 'main',
      kind: 'delay',
      err: false,
      cause: 'rate_limit',
      ms: 1_500,
    },
  ],
});

const ordinals = subagentOrdinal(map);
const cumCost = cumulativeCost(map.events);
const signals = sessionSignals(map);
const review = reviewMetrics(map);
const tasks: TaskWindow[] = sessionTasks(map).tasks;
const models = modelUsage(map);

let host: HTMLDivElement | null = null;
let root: Root | null = null;
let client: QueryClient;

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  window.history.replaceState(null, '', '/');
});

async function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  await act(async () => {
    root!.render(
      <QueryClientProvider client={client}>
        <NuqsAdapter>{node}</NuqsAdapter>
      </QueryClientProvider>
    );
  });
  return {
    host: target,
    rerender: async (next: ReactNode) => {
      await act(async () => {
        root!.render(
          <QueryClientProvider client={client}>
            <NuqsAdapter>{next}</NuqsAdapter>
          </QueryClientProvider>
        );
      });
    },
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

const tabByText = (scope: HTMLElement, text: string) =>
  Array.from(scope.querySelectorAll('[role="tab"]')).find(
    (t) => t.textContent?.trim() === text
  ) ?? null;

describe('InsightsPanel', () => {
  it('renders every insights card and lets a model be selected', async () => {
    const onJumpSource = vi.fn();
    const onSelectModel = vi.fn();
    const view = await mount(
      <InsightsPanel
        map={map}
        p={9}
        ordinals={ordinals}
        review={review}
        signals={signals}
        onJumpSource={onJumpSource}
        models={models}
        model={null}
        onSelectModel={onSelectModel}
      />
    );
    const text = view.host.textContent ?? '';
    expect(text).toContain('At playhead');
    expect(text).toContain('Signals');
    expect(text).toContain('Tool categories');
    expect(text).toContain('Agents');
    expect(text).toContain('Models');
    expect(text).toContain('Review');
    expect(text).toContain('tool calls');
    expect(text).toContain('LLM requests');
    expect(text).toContain('claude-opus-5');
    expect(text).toContain('gpt-4.1');
    expect(text).toContain('Sub 1: Explore');

    const modelButton = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('gpt-4.1')
    );
    expect(modelButton).toBeDefined();
    expect(modelButton?.getAttribute('aria-pressed')).toBe('false');
    await clickAsync(modelButton ?? null);
    expect(onSelectModel).toHaveBeenCalledWith('gpt-4.1');

    await view.rerender(
      <InsightsPanel
        map={map}
        p={9}
        ordinals={ordinals}
        review={review}
        signals={signals}
        onJumpSource={onJumpSource}
        models={models}
        model="gpt-4.1"
        onSelectModel={onSelectModel}
      />
    );
    const selectedModel = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('gpt-4.1')
    );
    expect(selectedModel?.getAttribute('aria-pressed')).toBe('true');

    // Error signals (if present) jump to the matching source.
    const jumpButtons = Array.from(view.host.querySelectorAll('button')).filter(
      (b) =>
        b.textContent?.toLowerCase().includes('mcp') ||
        b.textContent?.toLowerCase().includes('llm')
    );
    for (const b of jumpButtons) {
      await clickAsync(b);
    }
    for (const call of onJumpSource.mock.calls) {
      expect(['tool', 'mcp', 'llm', 'hook', 'orchestration']).toContain(
        call[0] as ErrorSource
      );
    }
    view.unmount();
  });

  it('renders without models or selectable handlers', async () => {
    const view = await mount(
      <InsightsPanel
        map={map}
        p={0}
        ordinals={ordinals}
        review={review}
        signals={signals}
        onJumpSource={vi.fn()}
      />
    );
    expect(view.host.textContent).toContain('At playhead');
    expect(view.host.textContent).not.toContain('Models');
    expect(view.host.textContent).toContain('Review');
    view.unmount();
  });
});

describe('SidePanels', () => {
  async function mountPanels(
    over: Partial<Parameters<typeof SidePanels>[0]> = {}
  ) {
    const onSeek = vi.fn();
    const onSelectTask = vi.fn();
    const view = await mount(
      <SidePanels
        map={map}
        fullMap={map}
        p={9}
        ordinals={ordinals}
        cumCost={cumCost}
        onSeek={onSeek}
        tasks={tasks}
        sessionStart={map.session.startedAt}
        task={null}
        onSelectTask={onSelectTask}
        selected={new Set(['model'])}
        picks={['model']}
        onReviewPath={vi.fn()}
        {...over}
      />
    );
    return { view, onSeek, onSelectTask };
  }

  it('shows the Details tab with summary, produced outputs and unique activity', async () => {
    const { view } = await mountPanels();
    const tabs = Array.from(view.host.querySelectorAll('[role="tab"]'));
    expect(tabs.map((t) => t.textContent)).toEqual([
      'Details',
      'Event',
      'Activity',
      'Review',
    ]);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    const noun = taskNoun(tasks);
    expect(view.host.textContent).toContain(
      detailsTitle({
        inspector: false,
        selected: undefined,
        taskCount: tasks.length,
        noun,
        scoped: false,
      })
    );
    const text = view.host.textContent ?? '';
    expect(text).toContain('Requests');
    expect(text).toContain('Files');
    expect(text).toContain('Outcome');
    expect(text).toContain('PR created');
    expect(text).toContain('abc1234');
    expect(text).toContain('Unique activity');
    expect(text).toContain('claude-opus-5');
    expect(text).toContain('gpt-4.1');

    view.unmount();
  });

  it('renders the selected task detail and its inspector override', async () => {
    const firstTask = tasks[0];
    const { view, onSelectTask } = await mountPanels({ task: firstTask.n });
    expect(view.host.textContent).toContain(firstTask.name);
    expect(view.host.textContent).toContain('Span');
    expect(view.host.textContent).toContain('Prompt');
    expect(view.host.textContent).toContain('Tool calls');
    expect(view.host.querySelector('[data-testid="prompt-images"]')).not.toBeNull();
    const showAll = Array.from(view.host.querySelectorAll('button')).find((b) =>
      b.textContent?.startsWith('Show all')
    );
    expect(showAll).toBeDefined();
    await clickAsync(showAll ?? null);
    expect(onSelectTask).toHaveBeenCalledWith(firstTask.n);
    view.unmount();

    const inspectorView = await mountPanels({
      inspector: <div>INSPECTOR CARD</div>,
      task: firstTask.n,
    });
    expect(inspectorView.view.host.textContent).toContain('INSPECTOR CARD');
    expect(inspectorView.view.host.textContent).not.toContain(
      'Show all prompts'
    );
    inspectorView.view.unmount();
  });

  it('switches to Event, Activity and Review tabs with working callbacks', async () => {
    const { view, onSeek } = await mountPanels();

    await clickAsync(tabByText(view.host, 'Event'));
    expect(tabByText(view.host, 'Event')?.getAttribute('aria-selected')).toBe(
      'true'
    );
    expect(view.host.textContent).toContain('Event #9');
    expect(view.host.textContent).toContain('LLM');
    const eventSeek = Array.from(view.host.querySelectorAll('dd button'));
    if (eventSeek.length) {
      await clickAsync(eventSeek[0]);
      expect(onSeek).toHaveBeenCalled();
    }

    onSeek.mockClear();
    await clickAsync(tabByText(view.host, 'Activity'));
    expect(tabByText(view.host, 'Activity')?.getAttribute('aria-selected')).toBe(
      'true'
    );
    expect(view.host.textContent).toContain('Recent activity');
    const feedButtons = Array.from(
      view.host.querySelectorAll('ul li button')
    ) as HTMLButtonElement[];
    expect(feedButtons.length).toBeGreaterThan(0);
    await clickAsync(feedButtons[0]);
    expect(onSeek).toHaveBeenCalled();

    await clickAsync(tabByText(view.host, 'Review'));
    expect(tabByText(view.host, 'Review')?.getAttribute('aria-selected')).toBe(
      'true'
    );
    expect(view.host.textContent).toContain('review comments on acme/api #142');
    view.unmount();
  });

  it('handles an out-of-range playhead in the Event tab', async () => {
    const { view } = await mountPanels({ p: -1 });
    await clickAsync(tabByText(view.host, 'Event'));
    expect(tabByText(view.host, 'Event')?.getAttribute('aria-selected')).toBe(
      'true'
    );
    expect(view.host.textContent).not.toContain('Event #');
    view.unmount();
  });
});
const jumpMap: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:jump-t22',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 5_000,
    models: [],
  },
  totals: { calls: 5, requests: 0 },
  repos: [{ id: 'r0', name: 'backend' }],
  files: [
    { id: 0, repo: 'r0', path: 'src/a.py', reads: 0, edits: 1 },
    { id: 1, repo: 'r0', path: 'src/b.py', reads: 0, edits: 1 },
  ],
  agents: [{ id: 'main', parent: null, kind: 'main', cost: 0, calls: 5 }],
  events: [
    { seq: 9, t: 0, agent: 'main', kind: 'exec', tool: 'Bash', err: true },
    { seq: 10, t: 1_000, agent: 'main', kind: 'edit', tool: 'Edit', err: false, targets: [{ file: 0, touch: 'edit' }] },
    { seq: 11, t: 2_000, agent: 'main', kind: 'compaction', err: false, trigger: 'auto' },
    { seq: 12, t: 3_000, agent: 'main', kind: 'edit', tool: 'Edit', err: false, targets: [{ file: 1, touch: 'edit' }] },
    { seq: 13, t: 4_000, agent: 'main', kind: 'edit', tool: 'Edit', err: false, retryOf: 9, attempt: 2 },
  ],
});

describe('T22 review jumps and retry scope clearing', () => {
  it('toggles the Review blind-edit list and seeks a chosen blind-edit row', async () => {
    const onSeek = vi.fn();
    const onJumpCompaction = vi.fn();
    const panel = (pos: number) => (
      <InsightsPanel
        map={jumpMap}
        p={pos}
        ordinals={subagentOrdinal(jumpMap)}
        review={reviewMetrics(jumpMap)}
        signals={sessionSignals(jumpMap)}
        onJumpSource={vi.fn()}
        onSeek={onSeek}
        onJumpCompaction={onJumpCompaction}
      />
    );
    const view = await mount(panel(0));
    const compBtn = view.host.querySelector<HTMLButtonElement>(
      'button[title="Jump to the next compaction (C)"]'
    )!;
    const blindBtn = view.host.querySelector<HTMLButtonElement>(
      'button[title="Show or hide edits to files never read first"]'
    )!;
    expect(compBtn).not.toBeNull();
    expect(blindBtn).not.toBeNull();
    expect(blindBtn.getAttribute('aria-expanded')).toBe('false');
    expect(view.host.querySelector('#review-blind-edits')).toBeNull();

    await clickAsync(compBtn);
    expect(onJumpCompaction).toHaveBeenCalledTimes(1);

    await clickAsync(blindBtn);
    expect(blindBtn.getAttribute('aria-expanded')).toBe('true');
    const list = view.host.querySelector('#review-blind-edits')!;
    expect(list).not.toBeNull();
    const rows = Array.from(list.querySelectorAll('button'));
    expect(rows).toHaveLength(reviewMetrics(jumpMap).blindEdits);
    expect(rows[0].textContent).toContain('src/a.py');
    expect(rows[0].textContent).toContain('#10');

    await clickAsync(rows[1]);
    expect(onSeek).toHaveBeenCalledWith(3);

    await view.rerender(panel(3));
    const after = view.host.querySelectorAll<HTMLButtonElement>('#review-blind-edits button');
    expect(after[1].getAttribute('aria-current')).toBe('true');
    expect(after[0].getAttribute('aria-current')).toBeNull();

    const again = view.host.querySelector<HTMLButtonElement>(
      'button[title="Show or hide edits to files never read first"]'
    )!;
    await clickAsync(again);
    expect(again.getAttribute('aria-expanded')).toBe('false');
    expect(view.host.querySelector('#review-blind-edits')).toBeNull();
    view.unmount();
  });

  it('does not offer blind-edit expansion when blind edits are zero', async () => {
    const cleanMap: SessionMap = sessionMapSchema.parse({
      ...jumpMap,
      events: [
        { seq: 0, t: 0, agent: 'main', kind: 'read', tool: 'Read', targets: [{ file: 0, touch: 'read' }] },
        { seq: 1, t: 100, agent: 'main', kind: 'edit', tool: 'Edit', targets: [{ file: 0, touch: 'edit' }] },
      ],
    });
    expect(reviewMetrics(cleanMap).blindEdits).toBe(0);
    const view = await mount(
      <InsightsPanel
        map={cleanMap}
        p={0}
        ordinals={subagentOrdinal(cleanMap)}
        review={reviewMetrics(cleanMap)}
        signals={sessionSignals(cleanMap)}
        onJumpSource={vi.fn()}
        onSeek={vi.fn()}
      />
    );
    expect(view.host.querySelector('button[title="Show or hide edits to files never read first"]')).toBeNull();
    view.unmount();
  });

  it('renders plain values when Review jump handlers are omitted even with non-zero counts', async () => {
    const view = await mount(
      <InsightsPanel
        map={jumpMap}
        p={0}
        ordinals={subagentOrdinal(jumpMap)}
        review={reviewMetrics(jumpMap)}
        signals={sessionSignals(jumpMap)}
        onJumpSource={vi.fn()}
      />
    );
    expect(view.host.querySelector('button[title="Jump to the next compaction (C)"]')).toBeNull();
    expect(view.host.querySelector('button[title="Show or hide edits to files never read first"]')).toBeNull();
    view.unmount();
  });

  it('seeks an in-scope retry row to the first failure index via Rows', async () => {
    window.history.replaceState(null, '', '/?panel=event');
    const onSeek = vi.fn();
    const onJumpToSeq = vi.fn();
    const view = await mount(
      <SidePanels
        map={jumpMap}
        fullMap={jumpMap}
        p={4}
        ordinals={subagentOrdinal(jumpMap)}
        cumCost={cumulativeCost(jumpMap.events)}
        onSeek={onSeek}
        onJumpToSeq={onJumpToSeq}
      />
    );
    expect(view.host.textContent).toContain('after #9');
    const retryBtn = Array.from(view.host.querySelectorAll('dd button')).find(
      (b) => b.textContent?.includes('attempt 2 · after #9')
    );
    expect(retryBtn).toBeDefined();
    await clickAsync(retryBtn ?? null);
    expect(onSeek).toHaveBeenCalledWith(0);
    expect(onJumpToSeq).not.toHaveBeenCalled();
    expect(view.host.textContent).not.toContain('(clear scope)');
    view.unmount();
  });

  it('offers a clear-scope jump for a retry whose original failure fell out of scope', async () => {
    window.history.replaceState(null, '', '/?panel=event');
    const origRetry = jumpMap.events[4];
    const scoped: SessionMap = {
      ...jumpMap,
      events: [{ ...origRetry, seq: 0, srcSeq: 13, retryOf: undefined }],
    };
    const onSeek = vi.fn();
    const onJumpToSeq = vi.fn();
    const view = await mount(
      <SidePanels
        map={scoped}
        fullMap={jumpMap}
        p={0}
        ordinals={new Map()}
        cumCost={new Float64Array(1)}
        onSeek={onSeek}
        onJumpToSeq={onJumpToSeq}
      />
    );
    expect(view.host.textContent).toContain('Jump to first failure #9 (clear scope)');
    const btn = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent === 'Jump to first failure #9 (clear scope)'
    );
    await clickAsync(btn ?? null);
    expect(onJumpToSeq).toHaveBeenCalledWith(9);
    expect(onSeek).not.toHaveBeenCalled();
    view.unmount();
  });
});
