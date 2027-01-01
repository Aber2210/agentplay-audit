import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionMapSchema,
  type SessionMap,
} from '@/core/schema';
import { modelUsage } from '@/core/sessionScope';
import { describeEvent, reviewMetrics, subagentOrdinal } from '@/core/sessionMapModel';
import { detailRows, sessionSignals } from '@/core/sessionSignals';
import { cumulativeCost } from '@/core/sessionMapModel';
import {
  eventHasRecordedTokenFields,
  eventsHaveRecordedCost,
  eventsHaveRecordedTokens,
  hasRecordedCost,
  hasRecordedTokens,
} from '@/core/telemetry';
import type { SubagentInfo } from '@/core/sessionLayout';
import { SubagentFacts } from './SessionSidebar';
import { InsightsPanel, SidePanels } from './SidePanels';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeMap(agentTool: string, events: unknown[]): SessionMap {
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: 'local:test:tg',
      agentTool,
      startedAt: '2026-09-10T01:00:00Z',
      durationMs: 5_000,
      models: ['m-a', 'm-b'],
    },
    totals: {},
    repos: [{ id: 'r0', name: 'repo', remote: null }],
    files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 0, edits: 1 }],
    agents: [{ id: 'main', parent: null, kind: 'main', cost: 0.05, calls: 4 }],
    events,
  });
}

const mixedMap = makeMap('claude-code', [
  { seq: 0, t: 0, agent: 'main', kind: 'llm', model: 'm-a', in: 100, out: 20, cost: 0.02 },
  { seq: 1, t: 1000, agent: 'main', kind: 'llm', model: 'm-b' },
  { seq: 2, t: 2000, agent: 'main', kind: 'edit', tool: 'Edit', targets: [{ file: 0, touch: 'edit' }] },
]);

const cursorMap = makeMap('cursor', [
  { seq: 0, t: 0, agent: 'main', kind: 'llm', model: 'm-a', in: 100, out: 20, cost: 0.02 },
  { seq: 1, t: 1000, agent: 'main', kind: 'llm', model: 'm-b' },
]);

let host: HTMLDivElement | null = null;
let root: Root | null = null;
let client: QueryClient;

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  client.clear();
});

async function mountNode(node: React.ReactNode) {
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
  return target;
}

function renderInsights(m: SessionMap) {
  return mountNode(
    <InsightsPanel
      map={m}
      p={0}
      ordinals={subagentOrdinal(m)}
      review={reviewMetrics(m)}
      signals={sessionSignals(m)}
      onJumpSource={() => undefined}
      onSeek={() => undefined}
      models={modelUsage(m)}
      onSelectModel={() => undefined}
    />
  );
}

describe('telemetry n/a separation helpers', () => {
  it('distinguishes recorded token/cost fields from absent fields and unrecorded agent tools', () => {
    expect(hasRecordedTokens('cursor')).toBe(false);
    expect(hasRecordedCost('zed')).toBe(false);
    expect(hasRecordedTokens('claude-code')).toBe(true);
    const ev = mixedMap.events[0];
    expect(eventHasRecordedTokenFields(ev)).toBe(true);
    expect(eventHasRecordedTokenFields({ ...ev, in: null, out: undefined })).toBe(false);
    expect(eventsHaveRecordedTokens([ev], 'claude-code')).toBe(true);
    expect(eventsHaveRecordedTokens([ev], 'cursor')).toBe(false);
    expect(eventsHaveRecordedCost([ev], 'claude-code')).toBe(true);
    expect(eventsHaveRecordedCost([mixedMap.events[1]], 'claude-code')).toBe(false);
    expect(eventsHaveRecordedCost([ev], 'cursor')).toBe(false);
  });
});

describe('secondary cost/token aggregates show n/a instead of unrecorded $0.00 or 0', () => {
  it('ModelsCard shows n/a only for models without recorded tokens/cost in a mixed session', async () => {
    const el = await renderInsights(mixedMap);
    const buttons = Array.from(el.querySelectorAll('button'));
    const rowA = buttons.find((b) => b.textContent?.startsWith('m-a'))!;
    const rowB = buttons.find((b) => b.textContent?.startsWith('m-b'))!;
    expect(rowA.textContent).toContain('$');
    expect(rowA.textContent).not.toContain('n/a');
    expect(rowB.textContent).toContain('n/a');
  });

  it('ModelsCard and AgentsCard show n/a for every group when agentTool records no tokens', async () => {
    const el = await renderInsights(cursorMap);
    const modelBtns = Array.from(el.querySelectorAll('button')).filter((b) =>
      (b.textContent ?? '').match(/^m-[ab]/)
    );
    expect(modelBtns).toHaveLength(2);
    for (const b of modelBtns) expect(b.textContent).toContain('n/a');
    expect(el.textContent).not.toContain('$0.02');
    expect(el.textContent).not.toContain('$0.05');
  });

  it('detailRows and describeEvent report n/a for unrecorded-telemetry llm events', () => {
    const rows = detailRows(cursorMap, 0, cumulativeCost(cursorMap.events), new Map(), false);
    const byKey = new Map(rows.map((r) => [r.k, r.v]));
    for (const k of ['context in', 'fresh input', 'output', 'cost', 'session so far']) {
      expect(byKey.get(k)).toBe('n/a');
    }
    const d = describeEvent(cursorMap, cursorMap.events[0]);
    expect(d.title).toContain('n/a');
    expect(d.title).not.toContain('$0.00');
    expect(d.detail).toContain('tokens n/a');

    const kept = detailRows(mixedMap, 0, cumulativeCost(mixedMap.events), new Map(), false);
    expect(new Map(kept.map((r) => [r.k, r.v])).get('cost')).toBe('$0.02');
  });

  it('SessionSummary and SubagentFacts show n/a tokens/cost for unrecorded-telemetry maps', async () => {
    window.history.replaceState(null, '', '/?panel=task');
    const el = await mountNode(
      <SidePanels
        map={cursorMap}
        p={0}
        ordinals={subagentOrdinal(cursorMap)}
        cumCost={new Float64Array(cursorMap.events.length)}
        onSeek={() => undefined}
      />
    );
    const dts = Array.from(el.querySelectorAll('dt'));
    const tokDt = dts.find((d) => d.textContent === 'Tokens');
    expect(tokDt?.nextElementSibling?.textContent).toBe('n/a');

    const sub: SubagentInfo = {
      id: 'sa-1',
      index: 1,
      label: 'Explore',
      type: 'Explore',
      window: { start: 0, end: 1 },
      startT: 0,
      endT: 1000,
      calls: 2,
      requests: 1,
      cost: 0,
      tokens: 0,
      parentTask: null,
    };
    const subHost = document.createElement('div');
    const subRoot = createRoot(subHost);
    await act(async () => {
      subRoot.render(<SubagentFacts sub={sub} tasks={[]} startedAt={cursorMap.session.startedAt} agentTool="cursor" />);
    });
    const subDts = Array.from(subHost.querySelectorAll('dt'));
    expect(subDts.find((d) => d.textContent === 'Tokens')?.nextElementSibling?.textContent).toBe('n/a');
    expect(subDts.find((d) => d.textContent === 'Cost')?.nextElementSibling?.textContent).toBe('n/a');
    await act(async () => subRoot.unmount());
  });
});
