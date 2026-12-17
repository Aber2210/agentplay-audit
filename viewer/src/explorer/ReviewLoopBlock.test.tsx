import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import {
  SESSION_MAP_SCHEMA_V1,
  sessionMapSchema,
  type SessionMap,
} from '@/core/schema';
import { SAMPLE_QUERY, SampleModeProvider, type SampleMode } from '@/app/sampleMode';
import { ReviewLoopBlock } from './ReviewLoopBlock';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SAMPLE_ID = SAMPLE_QUERY.session as string;

function makeMap(options: { id?: string; prs?: boolean; renumbered?: boolean } = {}): SessionMap {
  const events = options.renumbered
    ? [12, 21, 31, 40, 26].map((srcSeq, i) => ({
        seq: i,
        srcSeq,
        t: i * 1000,
        agent: 'main',
        kind: 'edit',
      }))
    : Array.from({ length: 45 }, (_, i) => ({
        seq: i,
        t: i * 1000,
        agent: 'main',
        kind: i === 0 ? 'user' : 'edit',
      }));
  return sessionMapSchema.parse({
    schema: SESSION_MAP_SCHEMA_V1,
    session: {
      id: options.id ?? 'local:claude-code:other',
      agentTool: 'claude-code',
      startedAt: '2026-09-10T01:00:00Z',
    },
    totals: {},
    prs: options.prs
      ? [
          {
            provider: 'github',
            repo: 'acme/api',
            number: 142,
            url: 'https://github.com/acme/api/pull/142',
            seq: 8,
            state: 'open',
          },
        ]
      : [],
    events,
  });
}

function makeMode(overrides: Partial<SampleMode> = {}): SampleMode {
  return {
    active: false,
    canExit: false,
    show: vi.fn(),
    exit: vi.fn(),
    ...overrides,
  };
}

interface Props {
  map: SessionMap;
  path?: readonly number[] | null;
  onPath?: (seqs: readonly number[] | null) => void;
  onSeek?: (index: number) => void;
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

function renderBlock(props: Props, mode: SampleMode = makeMode()) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const tree = (p: Props) => (
    <NuqsAdapter>
      <SampleModeProvider value={mode}>
        <ReviewLoopBlock {...p} />
      </SampleModeProvider>
    </NuqsAdapter>
  );
  act(() => root!.render(tree(props)));
  const target = host;
  const q = <T extends Element>(sel: string) => target.querySelector(sel) as T | null;
  return {
    host: target,
    q,
    text: () => target.textContent ?? '',
    button: (text: string) =>
      Array.from(target.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === text
      ) as HTMLButtonElement | undefined,
    rerender: (next: Props) => act(() => root!.render(tree(next))),
    click: (el: Element) => {
      act(() => {
        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      });
    },
  };
}

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}`);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
  }
}

beforeEach(() => {
  window.history.replaceState(null, '', '/');
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe('ReviewLoopBlock', () => {
  it('renders the locked preview without a PR and toggles into the sample', () => {
    const mode = makeMode();
    const view = renderBlock({ map: makeMap() }, mode);
    expect(view.text()).toContain('Review comments, traced to the edit behind them');
    expect(view.text()).toContain('3 review comments on acme/api #142');
    expect(view.text()).not.toContain('pick one to light its path on the map');

    const card = view.q('section')!;
    const preview = card.children[0];
    expect(preview.getAttribute('aria-hidden')).toBe('true');
    expect(card.textContent).toContain('src/middleware/rateLimit.ts L64');
    expect(card.textContent).toContain('@sample-reviewer-1');
    expect(card.textContent).toContain('Ghost: CONVENTIONS.md states the shared-store rule');
    expect(card.textContent).toContain('Clustered into L-14 with 4 other sessions');
    expect(card.textContent).toContain('with 1 other session');

    // No path callback: comments are plain cards without pick buttons.
    expect(card.querySelectorAll('button[aria-label^="Light the path"]')).toHaveLength(0);
    expect(Array.from(card.querySelectorAll('button')).filter((b) => b.textContent?.trim() === 'Fix now')).toHaveLength(3);

    const link = card.querySelector<HTMLAnchorElement>('a')!;
    expect(link.getAttribute('href')).toMatch(/^https:\/\//);
    expect(link.textContent?.trim()).toBe('Connect your PRs');

    view.click(view.button('See sample')!);
    expect(mode.show).toHaveBeenCalledTimes(1);
    expect(mode.exit).not.toHaveBeenCalled();
  });

  it('names the session PR in the copy when the map opened one', () => {
    const view = renderBlock({ map: makeMap({ prs: true }) });
    expect(view.text()).toContain('Review comments on this PR');
    expect(view.text()).toContain(
      'This session opened acme/api #142 at step 8'
    );
  });

  it('reveals only on the sample session and hides by clearing the sample param', async () => {
    window.history.replaceState(null, '', '/?sample=1');
    const mode = makeMode({ active: true, canExit: true });
    const view = renderBlock({ map: makeMap({ id: SAMPLE_ID }) }, mode);

    const card = view.q('section')!;
    expect(card.children[0].getAttribute('aria-hidden')).toBeNull();
    expect(view.button('Hide sample')).toBeDefined();
    expect(view.button('See sample')).toBeUndefined();

    const exit = view.button('Back to your sessions')!;
    expect(exit).toBeDefined();
    view.click(exit);
    expect(mode.exit).toHaveBeenCalledTimes(1);

    view.click(view.button('Hide sample')!);
    await waitFor(() => !window.location.search.includes('sample=1'), 'sample cleared');
    expect(view.button('See sample')).toBeDefined();
    expect(mode.show).not.toHaveBeenCalled();
  });

  it('keeps the preview locked for another session and when the sample cannot exit', () => {
    window.history.replaceState(null, '', '/?sample=1');
    const other = renderBlock({ map: makeMap() }, makeMode({ active: true, canExit: true }));
    expect(other.q('section')!.children[0].getAttribute('aria-hidden')).toBe('true');
    expect(other.button('See sample')).toBeDefined();
    expect(other.button('Hide sample')).toBeUndefined();
    expect(other.button('Back to your sessions')).toBeDefined();

    act(() => root!.unmount());
    host?.remove();
    root = null;
    host = null;

    const hidden = renderBlock(
      { map: makeMap({ id: SAMPLE_ID }) },
      makeMode({ active: true, canExit: false })
    );
    expect(hidden.q('section')!.children[0].getAttribute('aria-hidden')).toBeNull();
    expect(hidden.button('Hide sample')).toBeDefined();
    expect(hidden.text()).not.toContain('Back to your sessions');
  });

  it('lights a picked comment path, seeks to its edit and clears on second pick', () => {
    window.history.replaceState(null, '', '/?sample=1');
    const map = makeMap({ id: SAMPLE_ID, renumbered: true });
    const mode = makeMode({ active: true, canExit: true });
    const onPath = vi.fn();
    const onSeek = vi.fn();
    const view = renderBlock({ map, path: null, onPath, onSeek }, mode);
    expect(view.text()).toContain('pick one to light its path on the map');

    const picks = () =>
      Array.from(view.host.querySelectorAll<HTMLButtonElement>('button[aria-label^="Light the path"]'));
    expect(picks()).toHaveLength(3);
    expect(picks().every((b) => b.getAttribute('aria-pressed') === 'false')).toBe(true);

    view.click(picks()[0]);
    expect(onPath).toHaveBeenCalledWith([12, 21, 31]);
    // The map is a renumbered copy: srcSeq 31 lives at index 2.
    expect(onSeek).toHaveBeenCalledWith(2);
    expect(onPath).toHaveBeenCalledTimes(1);

    view.rerender({ map, path: [12, 21, 31], onPath, onSeek });
    expect(picks()[0].getAttribute('aria-pressed')).toBe('true');
    expect(picks()[1].getAttribute('aria-pressed')).toBe('false');

    view.click(picks()[0]);
    expect(onPath).toHaveBeenLastCalledWith(null);
    expect(onSeek).toHaveBeenCalledTimes(1);

    view.rerender({ map, path: [12, 21], onPath, onSeek });
    expect(picks()[0].getAttribute('aria-pressed')).toBe('false');
  });

  it('keeps comments unpickable when only onSeek is given', () => {
    window.history.replaceState(null, '', '/?sample=1');
    const view = renderBlock(
      { map: makeMap({ id: SAMPLE_ID }), onSeek: vi.fn() },
      makeMode({ active: true, canExit: true })
    );
    expect(view.host.querySelectorAll('button[aria-label^="Light the path"]')).toHaveLength(0);
    expect(view.text()).not.toContain('pick one to light its path on the map');
  });
});
