import { act, useState, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from './select';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class FakeResizeObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  Element.prototype.scrollIntoView = () => undefined;
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.releasePointerCapture = () => undefined;
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}`);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
  }
}

async function click(el: Element) {
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
}

function Demo({ initial = 'a' }: { initial?: string }): ReactNode {
  const [value, setValue] = useState<string | null>(initial);
  return (
    <>
      <output data-testid="val">{value ?? ''}</output>
      <Select value={value} onValueChange={(next) => setValue(next as string | null)}>
        <SelectTrigger aria-label="Pick letter">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectLabel>Letters</SelectLabel>
            <SelectItem value="a">Alpha</SelectItem>
            <SelectItem value="b">Beta</SelectItem>
          </SelectGroup>
          <SelectSeparator />
        </SelectContent>
      </Select>
    </>
  );
}

describe('ui/select', () => {
  it('renders grouped options, a separator and the checked item indicator', async () => {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => root!.render(<Demo />));
    const trigger = host.querySelector('button[aria-label="Pick letter"]')!;
    expect(trigger).not.toBeNull();
    await click(trigger);

    await waitFor(() => document.body.querySelectorAll('[role="option"]').length >= 2, 'options');
    const popup = document.body.querySelector('[role="listbox"]')?.parentElement ?? document.body;
    expect(popup.textContent).toContain('Letters');
    expect(popup.textContent).toContain('Alpha');
    expect(popup.textContent).toContain('Beta');
    expect(document.body.querySelector('.h-px')).not.toBeNull();
    // The selected item carries the check indicator icon.
    const alpha = Array.from(document.body.querySelectorAll('[role="option"]')).find((el) =>
      el.textContent?.includes('Alpha')
    )!;
    expect(alpha.querySelector('svg')).not.toBeNull();
    const beta = Array.from(document.body.querySelectorAll('[role="option"]')).find((el) =>
      el.textContent?.includes('Beta')
    )!;
    expect(beta).toBeDefined();
  });
});
