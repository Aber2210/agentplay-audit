import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';
import { EmptyState } from './EmptyState';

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
  return { host, unmount: () => act(() => root.unmount()) };
}

describe('EmptyState (component smoke)', () => {
  it('renders the title, description, default icon and action', () => {
    const view = mount(
      <EmptyState
        title="No sessions"
        description="Try a longer window."
        action={<button type="button">Retry</button>}
        size="sm"
      />
    );
    const status = view.host.querySelector('[role="status"]');
    expect(status?.getAttribute('aria-label')).toBe('No sessions');
    expect(view.host.textContent).toContain('No sessions');
    expect(view.host.textContent).toContain('Try a longer window.');
    expect(view.host.querySelector('button')?.textContent).toBe('Retry');
    expect(view.host.querySelector('svg')).not.toBeNull();
    view.unmount();
  });
});
