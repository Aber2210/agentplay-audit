import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DetailRows } from './SidePanels';
import { InlineError } from './SessionExplorerStates';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;

afterEach(() => {
  host?.remove();
  host = null;
});

function mount(node: React.ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => {
    root.render(node);
  });
  return {
    host,
    unmount: () => act(() => root.unmount()),
  };
}

describe('InlineError (component smoke)', () => {
  it('renders title and description and invokes onRetry', () => {
    const onRetry = vi.fn();
    const view = mount(
      <InlineError
        title="Could not load sessions"
        description="Try again in a moment."
        onRetry={onRetry}
      />
    );
    expect(view.host.textContent).toContain('Could not load sessions');
    expect(view.host.textContent).toContain('Try again in a moment.');
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();
    const button = view.host.querySelector('button');
    expect(button).not.toBeNull();
    act(() => {
      button!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(onRetry).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('omits the retry button when no handler is given', () => {
    const view = mount(<InlineError title="Failed" description="No retry." />);
    expect(view.host.querySelector('button')).toBeNull();
    view.unmount();
  });
});

describe('DetailRows (shared component smoke)', () => {
  it('renders label/value pairs', () => {
    const view = mount(
      <DetailRows
        rows={[
          ['When', '09:00'],
          ['Calls', '3'],
        ]}
      />
    );
    expect(view.host.querySelectorAll('dt').length).toBe(2);
    expect(view.host.querySelector('dt')?.textContent).toBe('When');
    expect(view.host.querySelector('dd')?.textContent).toBe('09:00');
    view.unmount();
  });
});
