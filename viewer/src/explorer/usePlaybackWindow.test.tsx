import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import { initialPlayhead } from '@/core/sessionMapModel';
import { usePlaybackWindow } from './usePlaybackWindow';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type RawEvent = Record<string, unknown> & { kind: string };

function makeMap(events: RawEvent[]): SessionMap {
  return sessionMapSchema.parse({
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
    files: [],
    agents: [{ id: 'main', parent: null, kind: 'main', cost: 0, calls: 0 }],
    events: events.map((e, i) => ({
      seq: i,
      t: i * 1000,
      agent: 'main',
      err: false,
      ...e,
    })),
  });
}

const MAP = makeMap([
  { kind: 'user', chars: 12 }, // 0
  { kind: 'edit', tool: 'Edit' }, // 1
  { kind: 'mcp', server: 'ctx', tool: 'lookup', err: true }, // 2 (mcp error)
  { kind: 'error', source: 'llm', err: true }, // 3
  { kind: 'edit', tool: 'Write' }, // 4
  { kind: 'delay', cause: 'rate_limit', ms: 1500 }, // 5
  { kind: 'llm', model: 'claude-opus-5', cost: 0.1 }, // 6
  { kind: 'verify', tool: 'Bash' }, // 7
]);

function Harness({ map }: { map: SessionMap }): ReactNode {
  const { pb, seek, jump, jumpSource, onKeyDown } = usePlaybackWindow(map);
  return (
    <div data-testid="region" tabIndex={0} onKeyDown={onKeyDown}>
      <output data-testid="p">{pb.p}</output>
      <output data-testid="playing">{String(pb.playing)}</output>
      <output data-testid="n">{pb.n}</output>
      <button data-testid="seek-2" onClick={() => seek(2)}>
        seek 2
      </button>
      <button data-testid="seek-0" onClick={() => seek(0)}>
        seek 0
      </button>
      <button data-testid="jump-err" onClick={() => jump('err')}>
        jump err
      </button>
      <button data-testid="jump-edit" onClick={() => jump('edit')}>
        jump edit
      </button>
      <button data-testid="jump-mcp" onClick={() => jumpSource('mcp')}>
        jump mcp
      </button>
      <input data-testid="field" defaultValue="typing" />
    </div>
  );
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

// Controlled rAF: the hook schedules one frame while playing; the tests run the
// frames themselves so playback is deterministic.
let frames: FrameRequestCallback[] = [];
const raf = vi.fn((cb: FrameRequestCallback) => {
  frames.push(cb);
  return frames.length;
});
const caf = vi.fn();

beforeEach(() => {
  frames = [];
  raf.mockClear();
  caf.mockClear();
  vi.stubGlobal('requestAnimationFrame', raf);
  vi.stubGlobal('cancelAnimationFrame', caf);
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
});

function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => root!.render(node));
  const q = <T extends Element>(sel: string) =>
    target.querySelector(sel) as T | null;
  return {
    host: target,
    q,
    p: () => Number(q<HTMLElement>('[data-testid="p"]')?.textContent),
    playing: () =>
      q<HTMLElement>('[data-testid="playing"]')?.textContent === 'true',
    n: () => Number(q<HTMLElement>('[data-testid="n"]')?.textContent),
    click: (testId: string) => {
      const el = q<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!el) throw new Error(`missing ${testId}`);
      act(() => {
        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      });
    },
    key: (
      target: Element,
      key: string,
      mods: KeyboardEventInit = {}
    ) => {
      act(() => {
        target.dispatchEvent(
          new KeyboardEvent('keydown', {
            key,
            bubbles: true,
            cancelable: true,
            ...mods,
          })
        );
      });
    },
  };
}

function runFrame(t: number) {
  const cb = frames.shift();
  if (!cb) throw new Error('no frame scheduled');
  act(() => cb(t));
}

describe('usePlaybackWindow', () => {
  it('loads the map at its initial playhead and supports seek and jumps', () => {
    const view = mount(<Harness map={MAP} />);
    expect(view.n()).toBe(MAP.events.length);
    expect(view.p()).toBe(initialPlayhead(MAP.events));
    expect(view.playing()).toBe(false);

    view.click('seek-2');
    expect(view.p()).toBe(2);

    view.click('jump-err');
    expect(view.p()).toBe(3);

    view.click('jump-mcp');
    expect(view.p()).toBe(2);

    view.click('seek-0');
    view.click('jump-edit');
    expect(view.p()).toBe(1);
  });

  it('handles keyboard stepping and jumps, skipping inputs and browser chords', () => {
    const view = mount(<Harness map={MAP} />);
    const region = view.q<HTMLElement>('[data-testid="region"]')!;
    const field = view.q<HTMLInputElement>('[data-testid="field"]')!;

    view.click('seek-2');
    view.key(region, 'ArrowRight');
    expect(view.p()).toBe(3);
    view.key(region, 'ArrowLeft');
    expect(view.p()).toBe(2);
    view.key(region, 'ArrowRight', { shiftKey: true });
    expect(view.p()).toBe(MAP.events.length - 1);
    view.key(region, 'ArrowLeft', { shiftKey: true });
    expect(view.p()).toBe(0);

    view.key(region, 'e');
    expect(view.p()).toBe(1);
    view.key(region, 'x');
    expect(view.p()).toBe(2);
    view.key(region, 'd');
    expect(view.p()).toBe(5);
    // Letter jumps are case-insensitive; X wraps around to the next error.
    view.key(region, 'X');
    expect(view.p()).toBe(2);

    // Browser shortcuts and unknown keys leave the playhead untouched.
    view.key(region, 'ArrowRight', { ctrlKey: true });
    expect(view.p()).toBe(2);
    view.key(region, 'ArrowRight', { metaKey: true });
    expect(view.p()).toBe(2);
    view.key(region, 'ArrowRight', { altKey: true });
    expect(view.p()).toBe(2);
    view.key(region, 'q');
    expect(view.p()).toBe(2);

    // Keys typed into a field belong to the field, not to the replay region.
    view.key(field, 'ArrowRight');
    view.key(field, ' ');
    expect(view.p()).toBe(2);
    expect(view.playing()).toBe(false);

    // Focused buttons keep Space/Arrows for activation/navigation.
    view.click('seek-0');
    const button = view.q<HTMLButtonElement>('[data-testid="seek-2"]')!;
    view.key(button, ' ');
    view.key(button, 'ArrowRight');
    expect(view.p()).toBe(0);
    expect(view.playing()).toBe(false);
  });

  it('syncs the window when a refreshed map shortens', () => {
    const view = mount(<Harness map={MAP} />);
    view.click('seek-2');
    const short = makeMap([
      { kind: 'user', chars: 12 },
      { kind: 'edit', tool: 'Edit' },
    ]);
    act(() => root!.render(<Harness map={short} />));
    expect(view.n()).toBe(2);
    expect(view.p()).toBeLessThan(2);
  });

  it('plays through rAF ticks, pauses on seek and stops scheduling on unmount', () => {
    const view = mount(<Harness map={MAP} />);
    const region = view.q<HTMLElement>('[data-testid="region"]')!;
    const field = view.q<HTMLInputElement>('[data-testid="field"]')!;

    // At the last event, play restarts from the top.
    expect(view.p()).toBe(MAP.events.length - 1);
    view.key(region, ' ');
    expect(view.playing()).toBe(true);
    expect(view.p()).toBe(0);
    expect(raf).toHaveBeenCalledTimes(1);
    expect(frames).toHaveLength(1);

    // First frame only primes the clock; the second one advances the playhead.
    runFrame(1_000);
    expect(view.p()).toBe(0);
    runFrame(1_220); // 220 ms at 4x = 4 events
    expect(view.p()).toBe(4);
    expect(view.playing()).toBe(true);

    // Space inside a field must not pause the replay.
    view.key(field, ' ');
    expect(view.playing()).toBe(true);

    // Seeking pauses playback and cancels the scheduled frame.
    view.click('seek-2');
    expect(view.p()).toBe(2);
    expect(view.playing()).toBe(false);
    expect(caf).toHaveBeenCalled();

    // Space resumes from the current playhead.
    view.key(region, ' ');
    expect(view.playing()).toBe(true);
    expect(view.p()).toBe(2);
    const rafCalls = raf.mock.calls.length;
    expect(rafCalls).toBeGreaterThanOrEqual(2);

    act(() => root!.unmount());
    root = null;
    expect(caf.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});
function FocusHarness({ map }: { map: SessionMap }): ReactNode {
  const { pb, onKeyDown } = usePlaybackWindow(map);
  return (
    <div data-testid="region" tabIndex={0} onKeyDown={onKeyDown}>
      <output data-testid="p">{pb.p}</output>
      <output data-testid="playing">{String(pb.playing)}</output>
      <button data-testid="btn">action</button>
      <div contentEditable suppressContentEditableWarning data-testid="ce" />
    </div>
  );
}

describe('T22 keyboard focus and compaction jump', () => {
  it('allows letter jumps on focused buttons while keeping Space/Arrows and editable fields', () => {
    const m = makeMap([
      { kind: 'user', chars: 5 }, // 0
      { kind: 'edit', tool: 'Edit' }, // 1
      { kind: 'mcp', server: 'ctx', err: true }, // 2
      { kind: 'edit', tool: 'Edit', err: true, retryOf: 1 }, // 3 (retry)
      { kind: 'compaction' }, // 4
    ]);
    const view = mount(<FocusHarness map={m} />);
    const btn = view.q<HTMLButtonElement>('[data-testid="btn"]')!;
    act(() => btn.focus());

    view.key(btn, 'x');
    expect(view.p()).toBe(2);
    view.key(btn, 'r');
    expect(view.p()).toBe(3);
    view.key(btn, 'c');
    expect(view.p()).toBe(4);

    view.key(btn, ' ');
    view.key(btn, 'ArrowRight');
    expect(view.p()).toBe(4);
    expect(view.playing()).toBe(false);

    const ce = view.q<HTMLElement>('[data-testid="ce"]')!;
    view.key(ce, 'x');
    view.key(ce, 'c');
    expect(view.p()).toBe(4);
  });
});
