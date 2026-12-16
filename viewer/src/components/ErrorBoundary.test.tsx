import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ErrorBoundary } from './ErrorBoundary';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement | null = null;

afterEach(() => {
  host?.remove();
  host = null;
});

function Boom(): React.ReactNode {
  throw new Error('boom');
}

describe('ErrorBoundary (component smoke)', () => {
  it('swaps a throwing child for the fallback and logs the failure', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      host = document.createElement('div');
      document.body.appendChild(host);
      const root = createRoot(host);
      act(() => {
        root.render(
          <ErrorBoundary fallback={<p>fallback shown</p>}>
            <Boom />
          </ErrorBoundary>
        );
      });
      expect(host.textContent).toContain('fallback shown');
      expect(spy).toHaveBeenCalled();
      act(() => root.unmount());
    } finally {
      spy.mockRestore();
    }
  });
});
