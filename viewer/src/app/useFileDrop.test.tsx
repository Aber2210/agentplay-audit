import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useFileDrop } from './useFileDrop';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function Probe({ onFiles }: { onFiles: (files: File[]) => void }): ReactNode {
  const dragging = useFileDrop(onFiles);
  return <output data-testid="dragging">{String(dragging)}</output>;
}

let host: HTMLDivElement | null = null;
let root: Root | null = null;

function mount(onFiles: (files: File[]) => void) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root!.render(<Probe onFiles={onFiles} />));
  return {
    dragging: () => host!.querySelector('[data-testid="dragging"]')?.textContent === 'true',
  };
}

function dragEvent(
  type: string,
  data: { types?: string[]; files?: File[]; dropEffect?: string } | null = {}
): Event {
  const e = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(e, 'dataTransfer', {
    configurable: true,
    value:
      data === null
        ? undefined
        : {
            types: data.types ?? ['Files'],
            files: data.files ?? [],
            dropEffect: data.dropEffect ?? '',
          },
  });
  return e;
}

function fire(e: Event): boolean {
  let notPrevented = false;
  act(() => {
    notPrevented = window.dispatchEvent(e);
  });
  return !notPrevented && e.defaultPrevented;
}

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe('useFileDrop', () => {
  it('ignores drags that do not carry files', () => {
    const onFiles = vi.fn();
    const view = mount(onFiles);
    const e = dragEvent('dragenter', { types: ['text/plain'] });
    expect(fire(e)).toBe(false);
    expect(view.dragging()).toBe(false);

    const over = dragEvent('dragover', { types: ['text/plain'] });
    expect(fire(over)).toBe(false);

    const leave = dragEvent('dragleave', { types: ['text/plain'] });
    fire(leave);
    expect(view.dragging()).toBe(false);

    const drop = dragEvent('drop', {
      types: ['text/plain'],
      files: [new File(['x'], 'a.json')],
    });
    fire(drop);
    expect(onFiles).not.toHaveBeenCalled();
  });

  it('tracks nested enter/leave depth and calls back on drop', () => {
    const onFiles = vi.fn();
    const view = mount(onFiles);

    expect(fire(dragEvent('dragenter'))).toBe(true);
    expect(view.dragging()).toBe(true);
    expect(fire(dragEvent('dragenter'))).toBe(true);

    const over = dragEvent('dragover');
    expect(fire(over)).toBe(true);
    expect((over as Event & { dataTransfer: { dropEffect: string } }).dataTransfer.dropEffect).toBe(
      'copy'
    );

    fire(dragEvent('dragleave'));
    expect(view.dragging()).toBe(true);
    fire(dragEvent('dragleave'));
    expect(view.dragging()).toBe(false);

    // A leave without a matching enter never drives the depth negative.
    fire(dragEvent('dragleave'));
    expect(view.dragging()).toBe(false);

    const file = new File(['{}'], 'map.json');
    expect(fire(dragEvent('dragenter'))).toBe(true);
    expect(view.dragging()).toBe(true);
    const drop = dragEvent('drop', { files: [file] });
    expect(fire(drop)).toBe(true);
    expect(view.dragging()).toBe(false);
    expect(onFiles).toHaveBeenCalledWith([file]);
  });

  it('ignores a drop with no files and a drag without dataTransfer', () => {
    const onFiles = vi.fn();
    const view = mount(onFiles);

    fire(dragEvent('drop', { files: [] }));
    expect(onFiles).not.toHaveBeenCalled();

    expect(fire(dragEvent('dragenter', null))).toBe(false);
    expect(fire(dragEvent('dragover', null))).toBe(false);
    fire(dragEvent('dragleave', null));
    fire(dragEvent('drop', null));
    expect(onFiles).not.toHaveBeenCalled();
    expect(view.dragging()).toBe(false);
  });

  it('uses the latest callback without re-subscribing', () => {
    const first = vi.fn();
    const second = vi.fn();
    mount(first);
    act(() => root!.render(<Probe onFiles={second} />));
    const file = new File(['x'], 'x.json');
    fire(dragEvent('drop', { files: [file] }));
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledWith([file]);
  });

  it('removes its window listeners on unmount', () => {
    const onFiles = vi.fn();
    mount(onFiles);
    act(() => root!.unmount());
    root = null;
    expect(() => {
      window.dispatchEvent(dragEvent('dragenter'));
      window.dispatchEvent(dragEvent('drop', { files: [new File(['x'], 'x.json')] }));
    }).not.toThrow();
    expect(onFiles).not.toHaveBeenCalled();
  });
});
