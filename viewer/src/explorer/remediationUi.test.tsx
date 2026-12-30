import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import {
  cumulativeCost,
  reviewMetrics,
  subagentOrdinal,
} from '@/core/sessionMapModel';
import { sessionSignals } from '@/core/sessionSignals';
import { sessionTasks } from '@/core/sessionScope';
import { CATEGORIES } from '@/core/sessionLayout';
import { InsightsPanel, SidePanels, normalizeFeedFilter } from './SidePanels';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

const ALL_CATS: ReadonlySet<(typeof CATEGORIES)[number]> = new Set(CATEGORIES);

beforeEach(() => {
  window.history.replaceState(null, '', '/');
});

afterEach(async () => {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 90));
  });
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  window.history.replaceState(null, '', '/');
});

async function mount(node: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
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
    click: async (el: Element) => {
      await act(async () => {
        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
        await new Promise((r) => setTimeout(r, 90));
      });
    },
    text: () => target.textContent ?? '',
  };
}

function uiMap(events: Record<string, unknown>[], sessionExtra: Record<string, unknown> = {}): SessionMap {
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: 'local:claude-code:u1',
      agentTool: 'claude-code',
      startedAt: '2026-01-01T00:00:00Z',
      durationMs: 1000,
      ...sessionExtra,
    },
    totals: {},
    events: events.map((e, i) => ({ seq: i, t: i * 100, agent: 'main', kind: 'exec', ...e })),
  });
}

describe('CategoriesCard bucket merge and feed URL parser (T2C-12)', () => {
  it('normalizeFeedFilter accepts all / cat tokens and rejects legacy or malformed values', () => {
    expect(normalizeFeedFilter('all')).toBe('all');
    expect(normalizeFeedFilter('cat:test')).toBe('cat:test');
    expect(normalizeFeedFilter('cat:future-cat')).toBe('cat:future-cat');
    expect(normalizeFeedFilter('tools')).toBe('all');
    expect(normalizeFeedFilter('cat:')).toBe('all');
    expect(normalizeFeedFilter('cat:two words')).toBe('all');
    expect(normalizeFeedFilter(null)).toBe('all');
  });

  it('merges test/build into one Test / verify row and filters both after click; filters unknown cat after click', async () => {
    const m = uiMap([
      { tool: 'test-a', verb: 't1', cat: 'test' },
      { tool: 'test-b', verb: 't2', cat: 'test' },
      { tool: 'build-c', verb: 'b1', cat: 'build' },
      { tool: 'fut-1', verb: 'f1', cat: 'future-cat' },
      { tool: 'fut-2', verb: 'f2', cat: 'future-cat' },
    ]);
    const ord = subagentOrdinal(m);
    const cum = cumulativeCost(m.events);
    const view = await mount(
      <>
        <InsightsPanel
          map={m}
          p={m.events.length - 1}
          ordinals={ord}
          review={reviewMetrics(m)}
          signals={sessionSignals(m)}
          onJumpSource={() => {}}
        />
        <SidePanels
          map={m}
          p={m.events.length - 1}
          ordinals={ord}
          cumCost={cum}
          onSeek={() => {}}
          tasks={sessionTasks(m).tasks}
          selected={ALL_CATS}
        />
      </>
    );

    const catButtons = Array.from(view.host.querySelectorAll('button')).filter((b) =>
      b.textContent?.includes('Test / verify')
    );
    expect(catButtons).toHaveLength(1);
    expect(catButtons[0].textContent).toContain('3');

    await view.click(catButtons[0]);
    expect(catButtons[0].getAttribute('aria-pressed')).toBe('true');
    expect(new URLSearchParams(window.location.search).get('feed')).toBe('cat:test');

    // Switch to Activity tab on SidePanels and verify FeedCard shows all 3 test+build events.
    const activityTab = Array.from(view.host.querySelectorAll('[role="tab"]')).find(
      (b) => b.textContent === 'Activity'
    )!;
    await view.click(activityTab);

    const feedCardSection = Array.from(view.host.querySelectorAll('section')).find(
      (s) => s.textContent?.includes('Recent activity') && s.querySelector('ul')
    )!;
    expect(feedCardSection).toBeDefined();
    expect(feedCardSection.querySelectorAll('ul > li')).toHaveLength(3);

    // Now click unknown `future-cat` row: filter must apply and aria-pressed turn true.
    const futBtn = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.startsWith('future-cat')
    )!;
    expect(futBtn).toBeDefined();
    await view.click(futBtn);
    expect(futBtn.getAttribute('aria-pressed')).toBe('true');
    expect(new URLSearchParams(window.location.search).get('feed')).toBe('cat:future-cat');
    expect(feedCardSection.querySelectorAll('ul > li')).toHaveLength(2);
  });

  it('legacy feed=tools parameter falls back to all without any active category', async () => {
    window.history.replaceState(null, '', '/?feed=tools');
    const m = uiMap([
      { cat: 'file', tool: 'Read' },
      { cat: 'shell', tool: 'Bash' },
    ]);
    const view = await mount(
      <SidePanels
        map={m}
        p={m.events.length - 1}
        ordinals={subagentOrdinal(m)}
        cumCost={cumulativeCost(m.events)}
        onSeek={() => {}}
        selected={ALL_CATS}
      />
    );
    expect(window.location.search).toContain('feed=tools');
    expect(view.host.querySelector('[aria-pressed="true"]')).toBeNull();
  });
});

describe('ReviewCard scope label & failed verification tone (T2C-07 / T2C-08)', () => {
  it('labels whole session vs in this scope and shows failed verification with warn tone', async () => {
    const m = uiMap([
      { kind: 'edit', tool: 'Edit', targets: [] },
      { kind: 'verify', tool: 'Bash', err: true, errClass: 'exit_code' },
    ]);
    const signals = sessionSignals(m);
    const review = reviewMetrics(m);
    expect(review.verification).toBe('failed_after_final_edit');

    const renderInsights = (inScope: boolean) => (
      <InsightsPanel
        map={m}
        p={m.events.length - 1}
        ordinals={subagentOrdinal(m)}
        review={review}
        signals={signals}
        onJumpSource={() => {}}
        inScope={inScope}
      />
    );
    const view = await mount(renderInsights(false));
    const reviewDetails = Array.from(view.host.querySelectorAll('details')).find(
      (d) => d.textContent?.includes('Files edited 3+ times')
    )!;
    expect(reviewDetails.textContent).toContain('whole session');
    expect(reviewDetails.textContent).toContain('last verify failed');
    expect(reviewDetails.innerHTML).toContain('ds-warning');
  });
});

describe('skippedLines and truncated callout (T2C-14)', () => {
  it('shows skippedLines notice when >0 and omits it for 0; truncation text does not hardcode 20,000', async () => {
    const m = uiMap(
      [{ kind: 'exec', err: false, errClass: 'truncated' }],
      { skippedLines: 12, truncated: true }
    );
    const view = await mount(
      <SidePanels
        map={m}
        p={0}
        ordinals={subagentOrdinal(m)}
        cumCost={cumulativeCost(m.events)}
        onSeek={() => {}}
        tasks={sessionTasks(m).tasks}
      />
    );
    expect(view.text()).toContain('12 transcript lines could not be read');
    expect(view.text()).toContain('event cap');
    expect(view.text()).not.toContain('20,000');

    const m0 = uiMap([{ kind: 'exec' }], { skippedLines: 0 });
    act(() => root!.render(
      <QueryClientProvider client={new QueryClient()}>
        <NuqsAdapter>
          <SidePanels
            map={m0}
            p={0}
            ordinals={subagentOrdinal(m0)}
            cumCost={cumulativeCost(m0.events)}
            onSeek={() => {}}
            tasks={sessionTasks(m0).tasks}
          />
        </NuqsAdapter>
      </QueryClientProvider>
    ));
    expect(view.text()).not.toContain('could not be read');
  });
});
