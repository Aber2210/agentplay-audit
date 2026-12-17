import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useTheme } from './theme';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function Probe(): ReactNode {
  const { theme, toggle } = useTheme();
  return (
    <div>
      <output data-testid="theme">{theme}</output>
      <button data-testid="toggle" onClick={toggle}>
        toggle
      </button>
    </div>
  );
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

function mount() {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root!.render(<Probe />));
  return {
    theme: () => host!.querySelector('[data-testid="theme"]')?.textContent ?? '',
    click: () => {
      const el = host!.querySelector('[data-testid="toggle"]')!;
      act(() => {
        el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      });
    },
  };
}

beforeEach(() => {
  document.documentElement.className = '';
  localStorage.clear();
  window.history.replaceState(null, '', '/');
  delete window.__agentplayApplyTheme;
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.restoreAllMocks();
});

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe('useTheme', () => {
  it('starts from the document class and toggles to dark', async () => {
    const apply = vi.fn();
    window.__agentplayApplyTheme = apply;
    window.history.replaceState(null, '', '/?theme=light&keep=1');
    const view = mount();
    expect(view.theme()).toBe('light');

    view.click();
    await flush();
    expect(view.theme()).toBe('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(localStorage.getItem('agentplay.theme')).toBe('dark');
    expect(apply).toHaveBeenCalledTimes(1);
    expect(window.location.search).toBe('?keep=1');
  });

  it('toggles back to light from an initially dark page', async () => {
    document.documentElement.classList.add('dark');
    const view = mount();
    expect(view.theme()).toBe('dark');

    view.click();
    await flush();
    expect(view.theme()).toBe('light');
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(localStorage.getItem('agentplay.theme')).toBe('light');
    expect(window.location.search).toBe('');
  });

  it('still applies the theme when storage is blocked', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const view = mount();
    expect(() => view.click()).not.toThrow();
    await flush();
    expect(view.theme()).toBe('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });

  it('follows class changes made outside the hook', async () => {
    const view = mount();
    expect(view.theme()).toBe('light');
    document.documentElement.classList.add('dark');
    await flush();
    expect(view.theme()).toBe('dark');
    document.documentElement.classList.remove('dark');
    await flush();
    expect(view.theme()).toBe('light');
  });
});
