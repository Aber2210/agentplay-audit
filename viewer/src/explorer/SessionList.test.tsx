import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { sessionExplorerSessionSchema } from '@/core/schema';
import {
  SessionList,
  agentToolLabel,
  isMainSession,
  sessionTitle,
} from './SessionList';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

type Session = ReturnType<typeof sessionExplorerSessionSchema.parse>;

const makeSession = (over: Record<string, unknown>): Session =>
  sessionExplorerSessionSchema.parse({
    sessionId: 's1',
    startedAt: '2026-09-10T10:00:00Z',
    durationMs: 65_000,
    agentTool: 'claude-code',
    repos: ['backend'],
    calls: 3,
    userTurns: 1,
    costUsd: 0.12,
    sessionTitle: 'Fix billing bug',
    ...over,
  });

const alpha = makeSession({
  sessionId: 's1',
  sessionTitle: 'Alpha task',
  userTurns: 2,
  subagents: 2,
  errors: 1,
  compactions: 1,
  prs: [{ state: 'merged', repo: 'backend', number: 7 }],
});
const beta = makeSession({
  sessionId: 's2',
  sessionTitle: null,
  agentTool: 'codex',
  repos: ['cli'],
  startedAt: '2026-09-09T10:00:00Z',
});
const hiddenSubagent = makeSession({
  sessionId: 's3',
  sessionTitle: 'Hidden subagent',
  role: 'subagent',
  parentSessionId: 's1',
});
const hiddenHelper = makeSession({
  sessionId: 's4',
  sessionTitle: 'Hidden helper',
  role: 'helper',
  parentSessionId: 's1',
});

interface ListProps {
  sessions?: Session[];
  selectedId?: string | null;
  search?: string;
  hasMore?: boolean;
  loadingMore?: boolean;
  unavailable?: ReadonlySet<string>;
  header?: ReactNode;
  toolbar?: ReactNode;
  onSelect?: (id: string) => void;
  onOpen?: (id: string) => void;
  onSearch?: (value: string) => void;
  onLoadMore?: () => void;
}

function renderList(props: ListProps = {}) {
  const handlers = {
    onSelect: props.onSelect ?? vi.fn(),
    onOpen: props.onOpen ?? vi.fn(),
    onSearch: props.onSearch ?? vi.fn(),
    onLoadMore: props.onLoadMore ?? vi.fn(),
  };
  const node = (p: ListProps) => (
    <SessionList
      sessions={p.sessions ?? [alpha, beta, hiddenSubagent, hiddenHelper]}
      selectedId={p.selectedId ?? null}
      search={p.search ?? ''}
      hasMore={p.hasMore ?? false}
      loadingMore={p.loadingMore ?? false}
      unavailable={p.unavailable}
      header={p.header}
      toolbar={p.toolbar}
      {...handlers}
    />
  );
  if (!host) {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
  }
  const target = host;
  act(() => root!.render(node(props)));
  return {
    host: target,
    ...handlers,
    rerender: (next: ListProps) => act(() => root!.render(node(next))),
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

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    'value'
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

const buttonByText = (scope: HTMLElement, text: string) =>
  Array.from(scope.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text
  );

describe('SessionList helpers', () => {
  it('labels known agents and falls back to the raw tool id', () => {
    expect(agentToolLabel('claude-code')).toBe('Claude Code');
    expect(agentToolLabel('copilot-vscode')).toBe('Copilot in VS Code');
    expect(agentToolLabel('mystery-agent')).toBe('mystery-agent');
  });

  it('treats only subagent and helper roles as non-main sessions', () => {
    expect(isMainSession(makeSession({ role: undefined }))).toBe(true);
    expect(isMainSession(makeSession({ role: 'main' }))).toBe(true);
    expect(isMainSession(makeSession({ role: 'subagent' }))).toBe(false);
    expect(isMainSession(makeSession({ role: 'helper' }))).toBe(false);
  });

  it('prefers a trimmed session title and otherwise synthesizes one', () => {
    expect(sessionTitle(makeSession({ sessionTitle: '  Ship it  ' }))).toBe(
      'Ship it'
    );
    expect(
      sessionTitle(makeSession({ sessionTitle: '   ', repos: ['backend'] }))
    ).toBe('Claude Code session in backend');
    expect(sessionTitle(makeSession({ sessionTitle: null, repos: [] }))).toBe(
      'Claude Code session'
    );
  });
});

describe('SessionList rendering and selection', () => {
  it('lists main sessions, day groups, badges and the selected row', () => {
    const view = renderList({
      selectedId: 's1',
      unavailable: new Set(['s2']),
      header: <span>sidebar-header</span>,
      toolbar: <span>range-toolbar</span>,
    });

    expect(view.host.textContent).toContain('sidebar-header');
    expect(view.host.textContent).toContain('range-toolbar');
    expect(view.host.textContent).toContain('2 sessions with maps');
    expect(view.host.textContent).toContain('main sessions only');
    expect(view.host.textContent).toContain('Alpha task');
    expect(view.host.textContent).toContain('Codex session in cli');
    expect(view.host.textContent).not.toContain('Hidden subagent');
    expect(view.host.textContent).not.toContain('Hidden helper');

    // Badges for alpha: agent, repo, prompts, merged PR, subagents, errors, compactions.
    expect(view.host.textContent).toContain('Claude Code');
    expect(view.host.textContent).toContain('backend');
    expect(view.host.textContent).toContain('2 prompts');
    expect(view.host.textContent).toContain('PR merged');
    expect(view.host.textContent).toContain('2 subagents');
    expect(view.host.textContent).toContain('1 error');
    expect(view.host.textContent).toContain('1 compaction');
    // Beta has no map on the server.
    expect(view.host.textContent).toContain('map not available');

    const selected = view.host.querySelector('[aria-current="true"]');
    expect(selected?.textContent).toContain('Alpha task');
    expect(view.host.querySelectorAll('[aria-current="true"]')).toHaveLength(1);

    // Two day groups (Sep 10 and Sep 9 in UTC).
    expect(view.host.textContent).toContain('Sep 10');
    expect(view.host.textContent).toContain('Sep 9');
    view.unmount();
  });

  it('selects on click, opens on double click and via the Open button', () => {
    const view = renderList();
    const rows = Array.from(view.host.querySelectorAll('button[aria-current], button'));
    const betaRow = rows.find((b) => b.textContent?.includes('Codex session in cli'));
    expect(betaRow).toBeDefined();

    act(() => {
      betaRow!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.onSelect).toHaveBeenCalledWith('s2');

    act(() => {
      betaRow!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    });
    expect(view.onOpen).toHaveBeenCalledWith('s2');

    const openButtons = Array.from(
      view.host.querySelectorAll('button[aria-label^="Open "]')
    );
    const openBeta = openButtons.find((b) =>
      b.getAttribute('aria-label')?.includes('Codex session in cli')
    );
    act(() => {
      openBeta!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.onOpen).toHaveBeenCalledTimes(2);
    expect(view.onOpen).toHaveBeenLastCalledWith('s2');
    view.unmount();
  });

  it('reports search changes through onSearch', () => {
    const view = renderList();
    const input = view.host.querySelector(
      'input[aria-label="Filter sessions"]'
    ) as HTMLInputElement;
    expect(input).not.toBeNull();
    act(() => setInputValue(input, 'billing'));
    expect(view.onSearch).toHaveBeenCalledWith('billing');
    view.unmount();
  });
});

describe('SessionList tool filter and pagination', () => {
  it('filters by agent chip and keeps the selected chip when the list empties', () => {
    const view = renderList();
    const group = view.host.querySelector(
      '[role="group"][aria-label="Filter sessions by coding agent"]'
    );
    expect(group).not.toBeNull();
    const allChip = buttonByText(view.host, 'All');
    const codexChip = buttonByText(view.host, 'Codex');
    expect(allChip?.getAttribute('aria-pressed')).toBe('true');
    expect(codexChip?.getAttribute('aria-pressed')).toBe('false');
    expect(buttonByText(view.host, 'Claude Code')).toBeDefined();

    act(() => {
      codexChip!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.host.textContent).toContain('1 session with maps');
    expect(view.host.textContent).toContain('Codex session in cli');
    expect(view.host.textContent).not.toContain('Alpha task');
    expect(buttonByText(view.host, 'Codex')?.getAttribute('aria-pressed')).toBe(
      'true'
    );

    // A search that leaves no codex sessions: the chip stays so the filter is
    // visible and still applied.
    view.rerender({ sessions: [], search: 'nothing-matches' });
    expect(view.host.textContent).toContain('0 sessions with maps');
    expect(view.host.textContent).toContain('No sessions match this filter');
    expect(buttonByText(view.host, 'Codex')?.getAttribute('aria-pressed')).toBe(
      'true'
    );

    // The chips stay so the filter can be cleared again.
    const allChipAgain = buttonByText(view.host, 'All');
    expect(allChipAgain?.getAttribute('aria-pressed')).toBe('false');
    act(() => {
      allChipAgain!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    view.rerender({
      sessions: [alpha, beta, hiddenSubagent, hiddenHelper],
      search: '',
    });
    expect(view.host.textContent).toContain('2 sessions with maps');
    expect(view.host.textContent).toContain('Alpha task');
    view.unmount();
  });

  it('hides the agent chips when only one agent is present', () => {
    const view = renderList({ sessions: [alpha] });
    expect(
      view.host.querySelector(
        '[aria-label="Filter sessions by coding agent"]'
      )
    ).toBeNull();
    expect(view.host.textContent).toContain('1 session with maps');
    view.unmount();
  });

  it('loads more sessions and disables the button while loading', () => {
    const view = renderList({ hasMore: true });
    expect(view.host.textContent).toContain('2 sessions with maps loaded');
    const more = buttonByText(view.host, 'Load more sessions');
    expect(more).toBeDefined();
    expect((more as HTMLButtonElement).disabled).toBe(false);
    act(() => {
      more!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.onLoadMore).toHaveBeenCalledTimes(1);

    view.rerender({ hasMore: true, loadingMore: true });
    const loading = buttonByText(view.host, 'Loading…');
    expect(loading).toBeDefined();
    expect((loading as HTMLButtonElement).disabled).toBe(true);
    view.unmount();
  });
});

describe('SessionList scroll restoration', () => {
  it('restores the scroll offset only under the same search and tool tag', () => {
    const view = renderList({ search: 'restore-a' });
    const scroller = view.host.querySelector(
      '.overflow-y-auto'
    ) as HTMLDivElement;
    expect(scroller).not.toBeNull();
    scroller.scrollTop = 140;
    act(() => {
      scroller.dispatchEvent(new Event('scroll', { bubbles: true }));
    });
    view.unmount();

    // Remounting with the same tag restores the saved offset.
    const second = renderList({ search: 'restore-a' });
    const scroller2 = second.host.querySelector(
      '.overflow-y-auto'
    ) as HTMLDivElement;
    expect(scroller2.scrollTop).toBe(140);
    second.unmount();

    // A different filter tag starts at the top.
    const third = renderList({ search: 'restore-b' });
    const scroller3 = third.host.querySelector(
      '.overflow-y-auto'
    ) as HTMLDivElement;
    expect(scroller3.scrollTop).toBe(0);
    third.unmount();
  });
});
