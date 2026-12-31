import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { usePromptImages } from '@/data/hooks';
import { useSessionMapSource } from '@/data/SourceContext';
import { SessionExplorerError } from '@/data/errors';
import { PromptImages } from './PromptImages';

vi.mock('@/data/hooks', () => ({ usePromptImages: vi.fn() }));
vi.mock('@/data/SourceContext', () => ({ useSessionMapSource: vi.fn() }));

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class FakeResizeObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  vi.mocked(usePromptImages).mockReset();
  vi.mocked(useSessionMapSource).mockReset();
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  vi.mocked(useSessionMapSource).mockReturnValue({
    id: 'test-source',
    promptImages: vi.fn(),
    promptImageUrl: (sessionId: string, turn: number, i: number) =>
      `/api/prompt-image?session=${sessionId}&turn=${turn}&i=${i}`,
  } as never);
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  await act(async () => {
    root!.render(node);
  });
  return {
    host: target,
    async rerender(next: ReactNode) {
      await act(async () => {
        root!.render(next);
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

const queryResult = (over: Record<string, unknown> = {}) => ({
  isPending: false,
  isError: false,
  data: { turns: [] },
  ...over,
});

describe('PromptImages', () => {
  it('renders nothing when there are no images', async () => {
    vi.mocked(usePromptImages).mockReturnValue(queryResult() as never);
    const view = await mount(
      <PromptImages sessionId="s1" turns={[]} />
    );
    expect(view.host.textContent).toBe('');
    expect(view.host.querySelector('ul')).toBeNull();
    view.unmount();
  });

  it('shows the unavailable note when the source cannot serve images', async () => {
    vi.mocked(useSessionMapSource).mockReturnValue({ id: 'no-images' } as never);
    vi.mocked(usePromptImages).mockReturnValue(queryResult() as never);
    const view = await mount(
      <PromptImages sessionId="s1" turns={[{ turn: 1, count: 1 }]} />
    );
    expect(view.host.textContent).toContain(
      '1 image attached. Images stay on the machine that recorded the session.'
    );
    expect(vi.mocked(usePromptImages)).toHaveBeenCalledWith('s1', 1, false);
    view.unmount();

    const two = await mount(
      <PromptImages
        sessionId="s1"
        turns={[
          { turn: 1, count: 1 },
          { turn: 3, count: 2 },
        ]}
      />
    );
    expect(two.host.textContent).toContain('3 images attached');
    two.unmount();
  });

  it('shows the unavailable note when the image query failed', async () => {
    vi.mocked(usePromptImages).mockReturnValue(
      queryResult({ isError: true, data: undefined }) as never
    );
    const view = await mount(
      <PromptImages sessionId="s1" turns={[{ turn: 1, count: 2 }]} />
    );
    expect(view.host.textContent).toContain('2 images attached');
    view.unmount();
  });

  it('shows loading skeletons while the query is pending', async () => {
    vi.mocked(usePromptImages).mockReturnValue(
      queryResult({ isPending: true, data: undefined }) as never
    );
    const view = await mount(
      <PromptImages sessionId="s1" turns={[{ turn: 1, count: 2 }]} />
    );
    const status = view.host.querySelector('[role="status"][aria-label="Loading images"]');
    expect(status).not.toBeNull();
    expect(vi.mocked(usePromptImages)).toHaveBeenCalledWith('s1', 1, true);
    view.unmount();
  });

  it('renders available and unavailable slots, opens the lightbox and steps through', async () => {
    vi.mocked(usePromptImages).mockReturnValue(
      queryResult({
        data: {
          turns: [
            {
              turn: 1,
              images: [
                { i: 0, pasteId: 4, mediaType: 'image/png', available: true },
                { i: 1, pasteId: 5, mediaType: 'image/jpeg', available: false },
              ],
            },
            {
              turn: 2,
              images: [{ i: 0, pasteId: null, mediaType: '', available: true }],
            },
          ],
        },
      }) as never
    );
    const view = await mount(
      <PromptImages
        sessionId="s1"
        turns={[
          { turn: 1, count: 2 },
          { turn: 2, count: 1 },
        ]}
      />
    );
    const list = view.host.querySelector('ul[aria-label="Pasted images"]');
    expect(list).not.toBeNull();
    expect(list!.querySelectorAll('li')).toHaveLength(3);
    expect(view.host.textContent).toContain('#4 · PNG');
    expect(view.host.textContent).toContain('Unavailable');
    const buttons = Array.from(list!.querySelectorAll('button'));
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Open image 1 of 3',
      'Open image 3 of 3',
    ]);
    expect(buttons[0].querySelector('img')?.getAttribute('src')).toBe(
      '/api/prompt-image?session=s1&turn=1&i=0'
    );
    // The server answer pads missing/unavailable entries rather than hiding them.
    expect(view.host.textContent).toContain('#3');

    // Open the first image: lightbox shows title, image and disabled Previous.
    await clickAsync(buttons[0]);
    const dialog = document.body.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog!.textContent).toContain('Image 1 of 3 · #4');
    const lightboxImg = dialog!.querySelector(
      'img[alt="Pasted 1 of 3"]'
    ) as HTMLImageElement;
    expect(lightboxImg).not.toBeNull();
    Object.defineProperty(lightboxImg, 'naturalWidth', { value: 640, configurable: true });
    Object.defineProperty(lightboxImg, 'naturalHeight', { value: 480, configurable: true });
    await act(async () => {
      lightboxImg.dispatchEvent(new Event('load'));
    });
    expect(dialog!.textContent).toContain('640×480');
    const prev = dialog!.querySelector(
      'button[aria-label="Previous image"]'
    ) as HTMLButtonElement;
    const next = dialog!.querySelector(
      'button[aria-label="Next image"]'
    ) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    expect(next.disabled).toBe(false);

    // Next skips the unavailable slot and lands on the third image.
    await clickAsync(next);
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain(
      'Image 3 of 3 · #3'
    );
    const prev2 = document.body.querySelector(
      'button[aria-label="Previous image"]'
    ) as HTMLButtonElement;
    const next2 = document.body.querySelector(
      'button[aria-label="Next image"]'
    ) as HTMLButtonElement;
    expect(prev2.disabled).toBe(false);
    expect(next2.disabled).toBe(true);

    // Arrow keys step in the lightbox.
    const dialogContent = document.body.querySelector('[role="dialog"]')!;
    await act(async () => {
      dialogContent.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })
      );
    });
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain(
      'Image 1 of 3 · #4'
    );

    // Close button hides the dialog.
    const close = document.body.querySelector('button[aria-label="Close"]');
    expect(close).not.toBeNull();
    await clickAsync(close);
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    view.unmount();
  });

  it('drops images that fail to load from the grid and the lightbox', async () => {
    vi.mocked(usePromptImages).mockReturnValue(
      queryResult({
        data: {
          turns: [
            {
              turn: 1,
              images: [
                { i: 0, pasteId: 1, mediaType: 'image/png', available: true },
                { i: 1, pasteId: 2, mediaType: 'image/png', available: true },
              ],
            },
          ],
        },
      }) as never
    );
    const view = await mount(
      <PromptImages sessionId="s1" turns={[{ turn: 1, count: 2 }]} />
    );
    const firstImg = view.host.querySelector(
      'button[aria-label="Open image 1 of 2"] img'
    )!;
    await act(async () => {
      firstImg.dispatchEvent(new Event('error'));
    });
    expect(view.host.querySelector('button[aria-label="Open image 1 of 2"]')).toBeNull();
    expect(view.host.textContent).toContain('Unavailable');
    const remaining = view.host.querySelector(
      'button[aria-label="Open image 2 of 2"]'
    );
    expect(remaining).not.toBeNull();

    // A lightbox image error marks it failed and closes the lightbox.
    await clickAsync(remaining);
    const dialog = document.body.querySelector('[role="dialog"]')!;
    const img = dialog.querySelector('img[alt="Pasted 2 of 2"]')!;
    await act(async () => {
      img.dispatchEvent(new Event('error'));
    });
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(view.host.textContent).toContain('Unavailable');
    view.unmount();
  });

  it('does not open an image when no slot is open and ignores arrows without a neighbour', async () => {
    vi.mocked(usePromptImages).mockReturnValue(
      queryResult({
        data: {
          turns: [
            {
              turn: 1,
              images: [{ i: 0, pasteId: null, mediaType: 'image/gif', available: true }],
            },
          ],
        },
      }) as never
    );
    const view = await mount(
      <PromptImages sessionId="s1" turns={[{ turn: 1, count: 1 }]} />
    );
    expect(view.host.textContent).toContain('#1 · GIF');
    const open = view.host.querySelector('button[aria-label="Open image 1 of 1"]');
    await clickAsync(open);
    const dialog = document.body.querySelector('[role="dialog"]')!;
    expect(dialog.textContent).toContain('Image 1 of 1 · #1');
    // No neighbours: both arrows and both buttons are inert.
    const prev = dialog.querySelector(
      'button[aria-label="Previous image"]'
    ) as HTMLButtonElement;
    const next = dialog.querySelector(
      'button[aria-label="Next image"]'
    ) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    expect(next.disabled).toBe(true);
    await act(async () => {
      dialog.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })
      );
    });
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain(
      'Image 1 of 1 · #1'
    );
    // An unrelated key does nothing.
    await act(async () => {
      dialog.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'a', bubbles: true })
      );
    });
    expect(document.body.querySelector('[role="dialog"]')).not.toBeNull();
    view.unmount();
  });
});
describe('T22 PromptImages missing-reason recovery copy', () => {
  it('renders three distinct recovery messages for gone, not_found and server error', async () => {
    const texts: string[] = [];
    for (const code of ['gone', 'not_found', 'internal_error']) {
      vi.mocked(usePromptImages).mockReturnValue(
        queryResult({
          isError: true,
          data: undefined,
          error: new SessionExplorerError(`failed: ${code}`, code),
        }) as never
      );
      const view = await mount(
        <PromptImages sessionId="s1" turns={[{ turn: 1, count: 2 }]} />
      );
      expect(view.host.textContent?.startsWith('2 images attached.')).toBe(true);
      texts.push(view.host.textContent ?? '');
      view.unmount();
    }
    expect(texts[0]).toContain('transcript on this machine was deleted');
    expect(texts[0]).toContain('Restore the transcript file');
    expect(texts[1]).toContain('Images stay on the machine that recorded the session.');
    expect(texts[1]).toContain('AGENTPLAY_CLAUDE_HOMES');
    expect(texts[2]).toContain('agentplay view is still running');
    expect(new Set(texts).size).toBe(3);
  });
});
