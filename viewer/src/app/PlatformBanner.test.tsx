import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NuqsAdapter } from 'nuqs/adapters/react';
import { SampleModeProvider, type SampleMode } from './sampleMode';
import { PlatformBanner } from './PlatformBanner';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

function mode(overrides: Partial<SampleMode> = {}): SampleMode {
  return {
    active: false,
    canExit: false,
    show: vi.fn(),
    exit: vi.fn(),
    ...overrides,
  };
}

function mount(sample: SampleMode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  act(() =>
    root!.render(
      <NuqsAdapter>
        <SampleModeProvider value={sample}>
          <PlatformBanner />
        </SampleModeProvider>
      </NuqsAdapter>
    )
  );
  const target = host;
  return {
    host: target,
    button: (label: string) =>
      Array.from(target.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === label
      ) as HTMLButtonElement | undefined,
    click: (el: Element) => {
      act(() => {
        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      });
    },
  };
}

async function waitFor(check: () => boolean, timeout = 2000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error('timed out');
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

describe('PlatformBanner', () => {
  it('renders the standing note and links', () => {
    const view = mount(mode());
    const note = view.host.querySelector('[role="note"]');
    expect(note?.getAttribute('aria-label')).toBe('About agentplay');
    expect(note?.textContent).toContain('agentplay is the first step');
    const links = Array.from(view.host.querySelectorAll('a'));
    expect(links.map((a) => a.textContent?.trim())).toEqual([
      'Read the whitepaper',
      'Entelligence for teams',
    ]);
    for (const a of links) {
      expect(a.getAttribute('target')).toBe('_blank');
      expect(a.getAttribute('rel')).toBe('noopener noreferrer');
      expect(a.getAttribute('href')).toMatch(/^https:\/\//);
    }
  });

  it('shows the sample and opens the review panel in one click', async () => {
    const sample = mode();
    const view = mount(sample);
    const demo = view.button('See it on a sample PR');
    expect(demo?.disabled).toBe(false);
    view.click(demo!);
    expect(sample.show).toHaveBeenCalledTimes(1);
    await waitFor(() => window.location.search.includes('panel=review'));
  });

  it('offers the way back when the sample is active and a server can exit', () => {
    const sample = mode({ active: true, canExit: true });
    const view = mount(sample);
    const back = view.button('Back to your sessions');
    expect(back).toBeDefined();
    expect(view.button('See it on a sample PR')).toBeUndefined();
    view.click(back!);
    expect(sample.exit).toHaveBeenCalledTimes(1);
    expect(sample.show).not.toHaveBeenCalled();
  });

  it('disables the sample button while active without a server to exit to', () => {
    const sample = mode({ active: true, canExit: false });
    const view = mount(sample);
    const demo = view.button('See it on a sample PR');
    expect(demo?.disabled).toBe(true);
    view.click(demo!);
    expect(sample.show).not.toHaveBeenCalled();
  });
});
