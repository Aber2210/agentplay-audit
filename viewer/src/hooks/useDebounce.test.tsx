import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useDebounce } from './useDebounce';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement | null = null;

afterEach(() => {
  host?.remove();
  host = null;
  vi.useRealTimers();
});

function Harness({ value }: { value: string }) {
  const debounced = useDebounce(value, 200);
  return <span>{debounced}</span>;
}

describe('useDebounce', () => {
  it('holds the previous value until the delay elapses', () => {
    vi.useFakeTimers();
    host = document.createElement('div');
    document.body.appendChild(host);
    const root = createRoot(host);
    act(() => {
      root.render(<Harness value="a" />);
    });
    expect(host.textContent).toBe('a');

    act(() => {
      root.render(<Harness value="b" />);
    });
    expect(host.textContent).toBe('a');

    act(() => {
      vi.advanceTimersByTime(199);
    });
    expect(host.textContent).toBe('a');

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(host.textContent).toBe('b');

    act(() => root.unmount());
  });
});
