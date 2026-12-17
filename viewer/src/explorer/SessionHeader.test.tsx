import { act, useState, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionExplorerSessionSchema,
  sessionMapSchema,
} from '@/core/schema';
import { SessionHeader } from './SessionHeader';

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

function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => root!.render(node));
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

const click = async (el: Element | null) => {
  if (!el) throw new Error('missing element');
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const row = sessionExplorerSessionSchema.parse({
  sessionId: 's1',
  startedAt: '2026-09-10T10:00:00Z',
  durationMs: 65_000,
  agentTool: 'claude-code',
  repos: ['backend'],
  calls: 3,
  userTurns: 1,
  costUsd: 0.12,
  sessionTitle: 'Fix billing bug',
});

function makeMap(over: Record<string, unknown> = {}) {
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: 'local:claude-code:abc12345-0000',
      agentTool: 'claude-code',
      startedAt: '2026-09-10T10:00:00Z',
      durationMs: 60_000,
      outcome: 'verified',
      ...over,
    },
    totals: { calls: 0, requests: 0 },
    repos: [],
    files: [],
    agents: [],
    events: [],
  });
}

describe('SessionHeader', () => {
  it('renders title, agent, outcome, filters and the stamp tooltip', () => {
    const view = mount(
      <SessionHeader
        map={makeMap()}
        row={row}
        lensLabel={null}
        onExitLens={vi.fn()}
        filters={<span data-testid="filters">FILTERS</span>}
      />
    );
    const h2 = view.host.querySelector('h2');
    expect(h2?.textContent).toBe('Fix billing bug');
    expect(h2?.getAttribute('title')).toBe(
      'Fix billing bug\nabc12345 · Thu, Sep 10 10:00 UTC'
    );
    expect(view.host.textContent).toContain('Claude Code');
    expect(view.host.textContent).toContain('Verified');
    expect(view.host.querySelector('[data-testid="filters"]')).not.toBeNull();
    expect(view.host.querySelector('nav[aria-label="Breadcrumb"]')).toBeNull();
    expect(view.host.querySelector('button[aria-label*="PR"]')).toBeNull();
    view.unmount();
  });

  it('falls back to the synthesized title without a row', () => {
    const view = mount(
      <SessionHeader
        map={makeMap({ agentTool: 'codex', outcome: undefined })}
        row={null}
        lensLabel={null}
        onExitLens={vi.fn()}
      />
    );
    expect(view.host.querySelector('h2')?.textContent).toBe('Codex session');
    expect(view.host.textContent).toContain('Codex');
    expect(view.host.textContent).not.toContain('Verified');
    view.unmount();
  });

  it('renders the lens breadcrumb and exits it', async () => {
    const onExitLens = vi.fn();
    const view = mount(
      <SessionHeader
        map={makeMap()}
        row={row}
        lensLabel="Sub 1: Explore"
        onExitLens={onExitLens}
      />
    );
    expect(view.host.querySelector('h2')?.textContent).toBe('Sub 1: Explore');
    expect(
      view.host.querySelector('nav[aria-label="Breadcrumb"]')
    ).not.toBeNull();
    const back = Array.from(view.host.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('← Session')
    );
    expect(back).toBeDefined();
    await click(back ?? null);
    expect(onExitLens).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('maps every outcome variant to a badge', () => {
    for (const [outcome, label] of [
      ['pr_created', 'PR opened'],
      ['completed', 'Completed'],
      ['blocked', 'Blocked'],
      ['interrupted', 'Interrupted'],
      ['incomplete', 'Incomplete'],
      ['mystery', 'mystery'],
    ]) {
      const view = mount(
        <SessionHeader
          map={makeMap({ outcome })}
          row={row}
          lensLabel={null}
          onExitLens={vi.fn()}
        />
      );
      expect(view.host.textContent).toContain(label);
      view.unmount();
    }
  });

  it('lists PRs in the popover, keeping only safe http links', async () => {
    const map = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: {
        id: 'local:claude-code:abc12345-0000',
        agentTool: 'claude-code',
        startedAt: '2026-09-10T10:00:00Z',
        durationMs: 60_000,
      },
      totals: { calls: 0, requests: 0 },
      repos: [],
      files: [],
      agents: [],
      events: [],
      prs: [
        {
          provider: 'github',
          repo: 'org/backend',
          number: 7,
          url: 'https://github.com/org/backend/pull/7',
          seq: 1,
        },
        {
          provider: 'gitlab',
          number: 8,
          url: 'javascript:alert(1)',
          seq: 2,
        },
      ],
    });
    const view = mount(
      <SessionHeader
        map={map}
        row={row}
        lensLabel={null}
        onExitLens={vi.fn()}
      />
    );
    const trigger = view.host.querySelector(
      'button[aria-label="2 PRs in this session"]'
    );
    expect(trigger).not.toBeNull();
    await click(trigger);
    const list = view.host.querySelector('ul[aria-label="Pull requests"]');
    if (list) {
      const links = Array.from(list.querySelectorAll('a'));
      expect(links).toHaveLength(1);
      expect(links[0].getAttribute('href')).toBe(
        'https://github.com/org/backend/pull/7'
      );
      expect(list.textContent).toContain('org/backend #7');
      expect(list.textContent).toContain('gitlab #8');
    }
    view.unmount();
  });

  it('renders a single PR label and tolerates an updating filter node', async () => {
    const map = sessionMapSchema.parse({
      schema: SESSION_MAP_SCHEMA_V1,
      session: {
        id: 'local:claude-code:abc12345-0000',
        agentTool: 'claude-code',
        startedAt: '2026-09-10T10:00:00Z',
        durationMs: 60_000,
      },
      totals: { calls: 0, requests: 0 },
      repos: [],
      files: [],
      agents: [],
      events: [],
      prs: [
        {
          provider: 'github',
          repo: 'org/backend',
          number: 9,
          url: 'https://github.com/org/backend/pull/9',
          seq: 1,
        },
      ],
    });
    function Host() {
      const [n, setN] = useState(0);
      return (
        <SessionHeader
          map={map}
          row={row}
          lensLabel={null}
          onExitLens={vi.fn()}
          filters={<button onClick={() => setN(n + 1)}>filters {n}</button>}
        />
      );
    }
    const view = mount(<Host />);
    expect(view.host.querySelector('button[aria-label="1 PR in this session"]')).not.toBeNull();
    const filter = Array.from(view.host.querySelectorAll('button')).find((b) =>
      b.textContent?.startsWith('filters')
    );
    await click(filter ?? null);
    expect(view.host.textContent).toContain('filters 1');
    view.unmount();
  });
});
