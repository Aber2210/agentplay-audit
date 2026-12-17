import { describe, expect, it } from 'vitest';
import type { SessionMapEvent } from './schema';
import { TL, buildLanes, drawAxis, drawContext, drawEvents, drawAgentRows, drawTasks, laneSnap, optionalLanesHeight } from './timelineDraw';
import type { DrawEnv, Lane, EventScales } from './timelineDraw';
import type { Category } from './sessionLayout';
import type { LaneKey, TaskWindow } from './sessionScope';

type Call = { op: string; args: unknown[] };

function makeCtx() {
  const calls: Call[] = [];
  const target: Record<string, unknown> = {};
  const proxy = new Proxy(target, {
    get(obj, prop: string) {
      if (prop === 'calls') return calls;
      if (prop in obj) return obj[prop];
      return (...args: unknown[]) => {
        calls.push({ op: prop, args });
      };
    },
    set(obj, prop: string, value) {
      obj[prop] = value;
      return true;
    },
  });
  return proxy as unknown as CanvasRenderingContext2D & { calls: Call[] };
}

function env(events: SessionMapEvent[], over: Partial<DrawEnv> = {}): DrawEnv {
  return {
    ctx: makeCtx(),
    col: (v: string) => v,
    x: (i: number) => TL.labelW + 20 + i * 10,
    cw: 10,
    width: 400,
    plotW: 250,
    bottom: 100,
    sans: 'sans',
    mono: 'mono',
    events,
    ...over,
  };
}

function calls(g: DrawEnv): Call[] {
  return (g.ctx as CanvasRenderingContext2D & { calls: Call[] }).calls;
}

function texts(g: DrawEnv): string[] {
  return calls(g)
    .filter((c) => c.op === 'fillText')
    .map((c) => String(c.args[0]));
}

const ev = (over: Partial<SessionMapEvent> & { kind: string }): SessionMapEvent =>
  ({ t: 0, agent: 'main', err: false, ...over }) as SessionMapEvent;

const lane = (key: LaneKey | 'sub', id: string = key): Lane => ({
  id,
  key,
  label: 'Lane',
  h: 30,
  y: 10,
});

const TASK = (over: Partial<TaskWindow> & { n: number }): TaskWindow => ({
  name: `Task ${over.n}`,
  named: true,
  source: 'turns',
  start: 0,
  end: 5,
  startT: 0,
  endT: 60_000,
  ...over,
});

describe('buildLanes and optionalLanesHeight', () => {
  it('lists visible lanes with custom task labels and expanded subagent rows', () => {
    const subs = [
      { id: 'sa-1', label: 'Sub 1' },
      { id: 'sa-2', label: 'Sub 2' },
    ];
    const visible = new Set<LaneKey>(['tasks', 'main', 'subs', 'ctx']);
    const { lanes, bottom } = buildLanes(visible, subs, true, 'Prompts');
    expect(lanes.map((l) => l.id)).toEqual([
      'tasks',
      'ctx',
      'main',
      'subs',
      'sa-1',
      'sa-2',
    ]);
    expect(lanes.find((l) => l.key === 'tasks')?.label).toBe('Prompts');
    expect(lanes.find((l) => l.key === 'subs')?.label).toBe('Subagents (2)');
    expect(lanes.filter((l) => l.key === 'sub')).toHaveLength(2);
    expect(bottom).toBeGreaterThan(TL.top);
  });

  it('collapses subagent rows unless expanded and reports the optional height', () => {
    const subs = [{ id: 'sa-1', label: 'Sub 1' }];
    const collapsed = buildLanes(new Set<LaneKey>(['tasks', 'subs']), subs, false);
    expect(collapsed.lanes.some((l) => l.key === 'sub')).toBe(false);
    const expanded = buildLanes(new Set<LaneKey>(['tasks', 'subs']), subs, true);
    expect(expanded.lanes.some((l) => l.key === 'sub')).toBe(true);

    const visible = new Set<LaneKey>(['tasks', 'main', 'ctx', 'subs']);
    expect(optionalLanesHeight(visible, subs, false)).toBeGreaterThan(0);
    expect(
      optionalLanesHeight(new Set<LaneKey>(['tasks', 'main']), null, false)
    ).toBe(0);
  });
});

describe('laneSnap', () => {
  it('returns the right predicate for every lane kind', () => {
    expect(laneSnap(lane('events'))).toBeUndefined();
    const filtered = laneSnap(lane('events'), new Set<Category>(['edit']))!;
    expect(filtered(ev({ kind: 'edit' }))).toBe(true);
    expect(filtered(ev({ kind: 'user' }))).toBe(false);

    const ctx = laneSnap(lane('ctx'))!;
    expect(ctx(ev({ kind: 'llm' }))).toBe(true);
    expect(ctx(ev({ kind: 'compaction' }))).toBe(true);
    expect(ctx(ev({ kind: 'edit' }))).toBe(false);

    const main = laneSnap(lane('main'))!;
    expect(main(ev({ kind: 'edit', agent: 'main' }))).toBe(true);
    expect(main(ev({ kind: 'edit', agent: 'sa-1' }))).toBe(false);
    for (const kind of ['user', 'compaction', 'error', 'llm', 'delay']) {
      expect(main(ev({ kind }))).toBe(false);
    }

    const subs = laneSnap(lane('subs'))!;
    expect(subs(ev({ kind: 'edit', agent: 'sa-1' }))).toBe(true);
    expect(subs(ev({ kind: 'edit', agent: 'main' }))).toBe(false);

    const one = laneSnap(lane('sub', 'sa-1'))!;
    expect(one(ev({ kind: 'edit', agent: 'sa-1' }))).toBe(true);
    expect(one(ev({ kind: 'edit', agent: 'sa-2' }))).toBe(false);

    expect(laneSnap(lane('tasks'))).toBeUndefined();
  });
});

describe('drawTasks', () => {
  it('skips labels that do not fit and draws selected and unselected brackets', () => {
    const g = env([ev({ kind: 'edit' })]);
    drawTasks(
      g,
      lane('tasks'),
      [
        TASK({ n: 1, name: 'Tiny', start: 0, end: 0 }),
        TASK({ n: 2, name: 'Wide', start: 0, end: 6 }),
      ],
      2,
      '2026-09-10T01:00:00Z'
    );
    const t = texts(g);
    expect(t.some((s) => s.includes('2 · Wide'))).toBe(true);
    expect(t.some((s) => s.includes('Tiny'))).toBe(false);
    // A clock range is drawn under the selected bracket label.
    expect(t.some((s) => s.includes('–'))).toBe(true);
  });
});

describe('drawContext', () => {
  it('traces before-compaction values and marks compactions', () => {
    const g = env([
      ev({ kind: 'compaction', preTokens: 1000, postTokens: 400 }),
      ev({ kind: 'llm' }),
    ]);
    drawContext(g, lane('ctx'), {
      max: 2000,
      values: [500, 1500],
      before: new Map([[1, 900]]),
    });
    const t = texts(g);
    expect(t.some((s) => s.includes('→'))).toBe(true);
    expect(t.some((s) => s.includes('max'))).toBe(true);
    expect(calls(g).some((c) => c.op === 'closePath')).toBe(true);
  });

  it('falls back to zero tokens when a compaction carries none', () => {
    const g = env([ev({ kind: 'compaction' })]);
    drawContext(g, lane('ctx'), {
      max: 100,
      values: [10],
      before: new Map(),
    });
    expect(texts(g).some((s) => s.includes('→'))).toBe(true);
  });
});

describe('drawEvents', () => {
  it('draws output diamonds, including an emphasised stroke', () => {
    const g = env([
      ev({ kind: 'commit' }),
      ev({ kind: 'pr', vcs: { provider: 'github', action: 'pr_create' } }),
      ev({ kind: 'user', chars: 20 }),
    ]);
    const selected = new Set<Category>(['out']);
    const scales: EventScales = { maxChars: 100, maxDelayMs: 1000, maxCost: 1, maxTok: 100 };
    drawEvents(g, lane('events'), selected, scales, new Set([1]));
    const ops = calls(g).map((c) => c.op);
    expect(ops.filter((o) => o === 'fill').length).toBeGreaterThanOrEqual(2);
    expect(ops).toContain('stroke');
    // The dimmed user prompt is still drawn as a short tick.
    expect(ops).toContain('fillRect');
  });

  it('sizes selected LLM marks by cost or tokens and prompts and delays by magnitude', () => {
    const scales: EventScales = { maxChars: 200, maxDelayMs: 0, maxCost: 0, maxTok: 0 };
    const events = [
      ev({ kind: 'llm', cost: 0.4, in: 100, cw: 50, out: 25 }),
      ev({ kind: 'user', chars: 200 }),
      ev({ kind: 'delay', ms: 0 }),
      ev({ kind: 'delay', ms: 2000 }),
      ev({ kind: 'edit' }),
    ];
    for (const selected of [
      new Set<Category>(['cost']),
      new Set<Category>(['tokens']),
      new Set<Category>(['prompt', 'delay', 'edit']),
    ]) {
      const g = env(events);
      drawEvents(g, lane('events'), selected, scales, new Set([0, 2]));
      expect(calls(g).filter((c) => c.op === 'fillRect').length).toBeGreaterThan(0);
    }
  });

  it('handles a delay scale when maxDelayMs is set', () => {
    const g = env([ev({ kind: 'delay', ms: 1500 })]);
    drawEvents(
      g,
      lane('events'),
      new Set<Category>(['delay']),
      { maxChars: 100, maxDelayMs: 5000, maxCost: 0, maxTok: 0 },
      new Set()
    );
    expect(calls(g).some((c) => c.op === 'fillRect')).toBe(true);
  });
});

describe('drawAgentRows', () => {
  it('returns early when no agent lane is visible', () => {
    const g = env([ev({ kind: 'edit' })]);
    drawAgentRows(g, [lane('tasks'), lane('ctx')]);
    expect(calls(g)).toHaveLength(0);
  });

  it('draws main, combined subagent and per-subagent rows', () => {
    const g = env([
      ev({ kind: 'edit', agent: 'main' }),
      ev({ kind: 'edit', agent: 'sa-1' }),
      ev({ kind: 'edit', agent: 'sa-2' }),
      ev({ kind: 'user', agent: 'main' }),
    ]);
    drawAgentRows(g, [lane('main'), lane('subs'), lane('sub', 'sa-1')]);
    const rects = calls(g).filter((c) => c.op === 'fillRect');
    // main: 1, sa-1: subs + own row: 2, sa-2: subs only: 1, user: skipped
    expect(rects).toHaveLength(4);
  });
});

describe('drawAxis', () => {
  it('draws five ticks and falls back to the last event when no position matches', () => {
    const g = env([
      ev({ kind: 'edit', t: 0 }),
      ev({ kind: 'edit', t: 60_000 }),
    ]);
    drawAxis(g, new Float64Array([0, 0.25, 0.5, 0.75, 1]), '2026-09-10T01:00:00Z', 160);
    expect(texts(g)).toHaveLength(5);
    expect(calls(g).filter((c) => c.op === 'fillText').map((c) => c.args[2])).toEqual([
      154, 154, 154, 154, 154,
    ]);

    const noMatch = env([]);
    drawAxis(noMatch, new Float64Array(0), '2026-09-10T01:00:00Z', 160);
    const tickTexts = texts(noMatch);
    expect(tickTexts).toHaveLength(5);
    expect(new Set(tickTexts).size).toBe(1);
  });
});
