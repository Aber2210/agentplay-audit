import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema } from '@/core/schema';
import {
  clockAt,
  cumulativeCost,
  describeEvent,
  subagentOrdinal,
} from '@/core/sessionMapModel';
import { detailRows } from '@/core/sessionSignals';
import { TimelineTooltip } from './TimelineTooltip';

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

const map = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:abc12345-0000',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['claude-opus-5'],
  },
  totals: { calls: 0, requests: 0 },
  repos: [{ id: 'r0', name: 'backend', remote: 'org/backend' }],
  files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 1 }],
  agents: [{ id: 'main', parent: null, kind: 'main', cost: 0, calls: 0 }],
  events: [
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 12 },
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
      kind: 'llm',
      err: false,
      model: 'claude-opus-5',
      in: 10,
      out: 5,
      cost: 0.5,
    },
  ],
});

const cumCost = cumulativeCost(map.events);
const ordinals = subagentOrdinal(map);

function mountTip(i: number, left: number, top: number) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(
      <TimelineTooltip
        map={map}
        i={i}
        cumCost={cumCost}
        ordinals={ordinals}
        left={left}
        top={top}
      />
    );
  });
  return host.querySelector('[role="tooltip"]') as HTMLElement;
}

describe('TimelineTooltip', () => {
  it('positions the card and renders the event title, clock and detail rows', () => {
    const i = 1;
    const D = describeEvent(map, map.events[i], ordinals);
    const rows = detailRows(map, i, cumCost, ordinals, true);
    const tip = mountTip(i, 12, 34);
    expect(tip).not.toBeNull();
    expect(tip.style.left).toBe('12px');
    expect(tip.style.top).toBe('34px');
    expect(tip.textContent).toContain(D.title);
    expect(tip.textContent).toContain(
      `#${i} · ${clockAt(map.session.startedAt, map.events[i].t)}`
    );
    if (D.detail) {
      expect(tip.textContent).toContain(D.detail);
      expect(tip.querySelector('.break-all')).not.toBeNull();
    }
    const labels = Array.from(tip.querySelectorAll('dt')).map(
      (dt) => dt.textContent
    );
    expect(labels).toEqual(rows.map((r) => r.k));
    const values = Array.from(tip.querySelectorAll('dd')).map(
      (dd) => dd.textContent
    );
    expect(values).toEqual(rows.map((r) => r.v));
  });

  it('hides the free-text detail line for LLM events', () => {
    const i = 2;
    const D = describeEvent(map, map.events[i], ordinals);
    const rows = detailRows(map, i, cumCost, ordinals, true);
    const tip = mountTip(i, 4, 8);
    expect(tip.textContent).toContain(D.title);
    expect(tip.querySelector('.break-all')).toBeNull();
    expect(tip.querySelectorAll('dt')).toHaveLength(rows.length);
    if (rows.length === 0) {
      expect(tip.querySelector('dl')).toBeNull();
    }
  });
});
