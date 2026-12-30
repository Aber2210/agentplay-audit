import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import { CATEGORY_LABEL } from '@/core/sessionLayout';
import { setDockHeight } from '@/lib/storageStores';
import type { SubagentInfo } from '@/core/sessionLayout';
import { TimelineDock } from './TimelineDock';
import { useEventCategories } from './useEventCategories';
import { useExplorerScope } from './useExplorerScope';
import { useMapModel, usePlaybackWindow } from './usePlaybackWindow';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class FakeResizeObserver implements ResizeObserver {
  constructor(private readonly cb: ResizeObserverCallback) {}
  observe(target: Element): void {
    this.cb(
      [{ target, contentRect: { width: 800, height: 300 } } as ResizeObserverEntry],
      this
    );
  }
  unobserve(): void {}
  disconnect(): void {}
}

const map: SessionMap = sessionMapSchema.parse({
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
  files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 2 }],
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
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 15 },
    {
      seq: 1,
      t: 1_000,
      agent: 'main',
      kind: 'subagent',
      err: false,
      tool: 'Agent',
      subagentType: 'Explore',
      child: 'sa-1',
    },
    {
      seq: 2,
      t: 2_000,
      agent: 'sa-1',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 3,
      t: 3_000,
      agent: 'sa-1',
      kind: 'error',
      err: true,
      source: 'tool',
      tool: 'Bash',
      verb: 'pytest',
      errClass: 'exit_code',
      exitCode: 1,
    },
    {
      seq: 4,
      t: 4_000,
      agent: 'main',
      kind: 'llm',
      err: false,
      model: 'claude-opus-5',
      in: 100,
      out: 20,
      cost: 0.25,
    },
    {
      seq: 5,
      t: 5_000,
      agent: 'main',
      kind: 'mcp',
      err: true,
      server: 'ctx',
      tool: 'lookup',
    },
    {
      seq: 6,
      t: 6_000,
      agent: 'main',
      kind: 'delay',
      err: false,
      cause: 'rate_limit',
      ms: 1_500,
    },
    {
      seq: 7,
      t: 7_000,
      agent: 'main',
      kind: 'edit',
      err: false,
      tool: 'Write',
      verb: 'Write',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
  ],
});

function Harness({
  onOverflow,
}: {
  onOverflow?: (px: number) => void;
}) {
  const x = useExplorerScope(map.session.id, map);
  const model = useMapModel(map);
  const playback = usePlaybackWindow(map);
  const cats = useEventCategories();
  const [task, setTask] = useState<number | null>(null);
  const subInfo: SubagentInfo | null = x.sub
    ? (x.subs.find((s) => s.id === x.sub) ?? null)
    : null;
  return (
    <div>
      <div style={{ height: 600 }}>
        <div style={{ height: 500 }}>
          <TimelineDock
            x={x}
            playback={playback}
            model={model}
            cats={cats}
            onSelectTask={setTask}
            subInfo={subInfo}
            collapsed={false}
            onOverflow={onOverflow}
          />
        </div>
      </div>
      <output data-testid="lens">{x.lens}</output>
      <output data-testid="p">{playback.pb.p}</output>
      <output data-testid="task">{String(task)}</output>
      <output data-testid="cats">{[...cats.selected].join(',')}</output>
      <output data-testid="ctx">{String(cats.context)}</output>
    </div>
  );
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;
let raf: ReturnType<typeof vi.fn>;
let caf: ReturnType<typeof vi.fn>;

beforeEach(() => {
  raf = vi.fn(() => 1);
  caf = vi.fn();
  vi.stubGlobal('requestAnimationFrame', raf);
  vi.stubGlobal('cancelAnimationFrame', caf);
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  // A no-op 2D context: drawing runs for real (so timelineDraw is exercised)
  // without needing a canvas backend in jsdom.
  const fakeCtx = new Proxy(
    {},
    {
      get(target, prop) {
        if (typeof prop === 'symbol') return undefined;
        if (prop in target) return (target as Record<string, unknown>)[prop];
        return () => undefined;
      },
      set(target, prop, value) {
        (target as Record<string, unknown>)[String(prop)] = value;
        return true;
      },
    }
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
    fakeCtx as unknown as CanvasRenderingContext2D
  );
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
  window.history.replaceState(null, '', '/');
  localStorage.clear();
  setDockHeight(null);
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
  localStorage.clear();
  setDockHeight(null);
});

async function mountDock() {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root!.render(
      <NuqsAdapter>
        <Harness />
      </NuqsAdapter>
    );
  });
  return host;
}

const clickAsync = async (el: Element | null) => {
  if (!el) throw new Error('missing element');
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const byTitle = (scope: HTMLElement, title: string) =>
  scope.querySelector(`[title="${title}"]`);

describe('TimelineDock', () => {
  it('renders playback, category chips, lane toggles and updates category state', async () => {
    const el = await mountDock();

    expect(el.querySelector('section[aria-label="Timeline"]')).not.toBeNull();
    expect(
      el.querySelector('[role="group"][aria-label^="Event categories"]')
    ).not.toBeNull();
    expect(el.querySelector('button[aria-label="Jump to start"]')).not.toBeNull();
    expect(el.querySelector('button[aria-label="Playback speed"]')).not.toBeNull();

    // Defaults: Prompts and Errors selected, Edit off; counts show list sizes.
    const promptTitle = `Highlight ${CATEGORY_LABEL.prompt} on the timeline, map and activity`;
    const errorTitle = `Highlight ${CATEGORY_LABEL.error} on the timeline, map and activity`;
    const editTitle = `Highlight ${CATEGORY_LABEL.edit} on the timeline, map and activity`;
    const promptChip = byTitle(el, promptTitle);
    const errorChip = byTitle(el, errorTitle);
    const editChip = byTitle(el, editTitle);
    expect(promptChip?.getAttribute('aria-pressed')).toBe('true');
    expect(errorChip?.getAttribute('aria-pressed')).toBe('true');
    expect(editChip?.getAttribute('aria-pressed')).toBe('false');
    expect(promptChip?.textContent).toContain('1');
    expect(errorChip?.textContent).toContain('2');
    expect(editChip?.textContent).toContain('2');
    expect(el.querySelector('output[data-testid="cats"]')?.textContent).toBe(
      'prompt,error'
    );

    // Toggle Edit on: the chip flips and the URL state includes it.
    await clickAsync(editChip);
    expect(
      byTitle(el, editTitle)?.getAttribute('aria-pressed')
    ).toBe('true');
    expect(el.querySelector('output[data-testid="cats"]')?.textContent).toBe(
      'prompt,error,edit'
    );
    // Non-default selection offers Reset, which restores the defaults.
    const reset = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Reset'
    );
    expect(reset).toBeDefined();
    await clickAsync(reset ?? null);
    expect(el.querySelector('output[data-testid="cats"]')?.textContent).toBe(
      'prompt,error'
    );
    expect(
      Array.from(el.querySelectorAll('button')).some(
        (b) => b.textContent?.trim() === 'Reset'
      )
    ).toBe(false);

    // Context lane toggle is independent of the category chips.
    const ctxToggle = el.querySelector('button[title="Show or hide the Context lane"]');
    expect(ctxToggle?.getAttribute('aria-pressed')).toBe('false');
    await clickAsync(ctxToggle);
    expect(
      el
        .querySelector('button[title="Show or hide the Context lane"]')
        ?.getAttribute('aria-pressed')
    ).toBe('true');
    expect(el.querySelector('output[data-testid="ctx"]')?.textContent).toBe(
      'true'
    );
  });

  it('steps to the next error, opens the events list, pins a row and closes on Escape', async () => {
    const el = await mountDock();
    const p = () => Number(el.querySelector('output[data-testid="p"]')?.textContent);
    expect(p()).toBe(7);

    // "Next error" steps from the current playhead and pins the first error.
    const nextError = el.querySelector('button[aria-label="Next error"]');
    expect(nextError).not.toBeNull();
    await clickAsync(nextError);
    expect(p()).toBe(3);

    const listBtn = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.startsWith('List')
    );
    expect(listBtn).toBeDefined();
    await clickAsync(listBtn ?? null);
    const panel = el.querySelector('[role="listbox"][aria-label="Session events"]');
    expect(panel).not.toBeNull();
    expect(el.textContent).toContain('3 events');
    const options = Array.from(panel!.querySelectorAll('[role="option"]'));
    expect(options).toHaveLength(3);
    expect(options[0].textContent).toContain('Prompt · 15 chars');
    expect(options[0].getAttribute('aria-selected')).toBe('false');
    expect(options[1].getAttribute('aria-selected')).toBe('true'); // pinned error
    expect(options[1].textContent).toContain('Sub 1');
    expect(options[2].textContent).toContain('main');
    expect(options[2].textContent).toContain('Failed mcp · ctx · lookup');

    // Clicking another row pins it (seek + aria-selected).
    await clickAsync(options[0]);
    expect(p()).toBe(0);
    const after = Array.from(
      el
        .querySelector('[role="listbox"][aria-label="Session events"]')!
        .querySelectorAll('[role="option"]')
    );
    expect(after[0].getAttribute('aria-selected')).toBe('true');

    // Close button hides the list.
    const closeBtn = el.querySelector(
      'button[aria-label="Close the events list (Escape)"]'
    );
    expect(closeBtn).not.toBeNull();
    await clickAsync(closeBtn);
    expect(
      el.querySelector('[role="listbox"][aria-label="Session events"]')
    ).toBeNull();

    // Reopen and close with Escape on window.
    const listBtn2 = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.startsWith('List')
    );
    await clickAsync(listBtn2 ?? null);
    expect(
      el.querySelector('[role="listbox"][aria-label="Session events"]')
    ).not.toBeNull();
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    });
    expect(
      el.querySelector('[role="listbox"][aria-label="Session events"]')
    ).toBeNull();
  });

  it('toggles the Subagents lane, expands rows and opens a subagent lens', async () => {
    const el = await mountDock();
    const lens = () => el.querySelector('output[data-testid="lens"]')?.textContent;
    expect(lens()).toBe('main');

    const subsToggle = el.querySelector(
      'button[title="Show or hide the Subagents lane"]'
    );
    expect(subsToggle?.textContent).toContain('1');
    await clickAsync(subsToggle);
    expect(
      el
        .querySelector('button[title="Show or hide the Subagents lane"]')
        ?.getAttribute('aria-pressed')
    ).toBe('true');

    // The lane label expands the one combined row into per-subagent rows.
    const expand = el.querySelector(
      'button[title="Expand: one row per subagent"]'
    );
    expect(expand).not.toBeNull();
    await clickAsync(expand);
    const collapse = el.querySelector(
      'button[title="Collapse to one combined row"]'
    );
    expect(collapse).not.toBeNull();
    const openSub = el.querySelector('button[title="Open subagent 1 · Explore"]');
    expect(openSub).not.toBeNull();
    expect((openSub as HTMLButtonElement).disabled).toBe(false);
    await clickAsync(openSub);
    expect(lens()).toBe('sa-1');

    // The strip appears while playing (or collapsed) and offers stepping / clearing.
    await clickAsync(el.querySelector('button[aria-label="Play (Space)"]'));
    const strip = el.querySelector('[role="status"]');
    expect(strip).not.toBeNull();
    expect(strip?.textContent).toContain('Playing 1/1');
    expect(strip?.textContent).toContain('Sub 1: Explore');
    expect(strip?.querySelector('[role="progressbar"]')).not.toBeNull();
    const clear = el.querySelector(
      'button[aria-label="Back to the main session"]'
    );
    expect(clear).not.toBeNull();
    await clickAsync(clear);
    expect(lens()).toBe('main');
  });

  it('scrubs the timeline canvas on pointer down and move', async () => {
    const el = await mountDock();
    const p = () => Number(el.querySelector('output[data-testid="p"]')?.textContent);
    expect(p()).toBe(7);
    const canvas = el.querySelector('canvas') as HTMLCanvasElement;
    expect(canvas).not.toBeNull();
    // Far below the task lane so this is a scrub, not a task-bracket click.
    await act(async () => {
      canvas.dispatchEvent(
        new MouseEvent('pointerdown', { bubbles: true, clientX: 0, clientY: 1000 })
      );
    });
    expect(p()).toBe(0);
    await act(async () => {
      canvas.dispatchEvent(
        new MouseEvent('pointermove', { bubbles: true, clientX: 795, clientY: 1000 })
      );
    });
    expect(p()).toBe(7);
    await act(async () => {
      canvas.dispatchEvent(
        new MouseEvent('pointerup', { bubbles: true, clientX: 795, clientY: 1000 })
      );
    });
    // A move after pointer-up no longer scrubs.
    await act(async () => {
      canvas.dispatchEvent(
        new MouseEvent('pointermove', { bubbles: true, clientX: 0, clientY: 1000 })
      );
    });
    expect(p()).toBe(7);
  });

  it('drives playback buttons and resizes the dock from the keyboard grip', async () => {
    const el = await mountDock();
    const p = () => Number(el.querySelector('output[data-testid="p"]')?.textContent);
    expect(p()).toBe(7);

    await clickAsync(el.querySelector('button[aria-label="Jump to start"]'));
    expect(p()).toBe(0);

    const play = el.querySelector('button[aria-label="Play (Space)"]');
    expect(play).not.toBeNull();
    await clickAsync(play);
    expect(el.querySelector('button[aria-label="Pause (Space)"]')).not.toBeNull();
    expect(raf).toHaveBeenCalled();

    const speedBefore = el.querySelector('button[aria-label="Playback speed"]')
      ?.textContent;
    await clickAsync(el.querySelector('button[aria-label="Playback speed"]'));
    const speedAfter = el.querySelector('button[aria-label="Playback speed"]')
      ?.textContent;
    expect(speedAfter).not.toBe(speedBefore);

    // The grip resizes with ArrowUp/Down and resets on double-click.
    const grip = el.querySelector('[role="separator"]');
    expect(grip).not.toBeNull();
    expect(grip?.getAttribute('aria-valuenow')).toBeNull();
    await act(async () => {
      grip!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true })
      );
    });
    expect(grip!.getAttribute('aria-valuenow')).toBe('140');
    await act(async () => {
      grip!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })
      );
    });
    expect(grip!.getAttribute('aria-valuenow')).toBe('140');
    await act(async () => {
      grip!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    });
    expect(grip!.getAttribute('aria-valuenow')).toBeNull();
  });
});
