import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DetailRows, Rows } from './SidePrimitives';
import { DetailRows as ReExportedDetailRows } from '@/explorer/SidePanels';
import type { DetailRow } from '@/core/sessionSignals';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

function mount(node: React.ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => root!.render(node));
  return target;
}

describe('shared SidePrimitives (T2C-25)', () => {
  it('DetailRows renders tuple rows and SidePanels re-exports the same component', () => {
    const el = mount(<DetailRows rows={[['Span', '10:00–10:10'], ['Cost', '$0.50']]} />);
    expect(el.querySelectorAll('dl')).toHaveLength(1);
    const dds = el.querySelectorAll('dd');
    expect(dds).toHaveLength(2);
    expect(dds[0].textContent).toBe('10:00–10:10');
    expect(dds[0].className).toContain('font-mono');
    expect(ReExportedDetailRows).toBe(DetailRows);
  });

  it('Rows rich items support seek button onClick and truncate + tone classes', () => {
    const onSeek = vi.fn();
    const rows: DetailRow[] = [
      { k: 'error', v: 'failed detail', tone: 'bad' },
      { k: 'ref', v: '#42', seek: 42, tone: 'warn' },
    ];
    const el = mount(<Rows rows={rows} onSeek={onSeek} />);
    const dds = el.querySelectorAll('dd');
    expect(dds).toHaveLength(2);
    for (const dd of dds) expect(dd.className).toContain('truncate');
    expect(dds[0].className).toContain('text-ds-danger-default');
    expect(dds[1].className).toContain('text-ds-warning-default');
    const btn = dds[1].querySelector('button');
    expect(btn).not.toBeNull();
    act(() => btn!.dispatchEvent(new MouseEvent('click', { bubbles: true })));
    expect(onSeek).toHaveBeenCalledWith(42);
  });

  it('SessionSidebar no longer imports SidePanels (left sidebar free of right-panel tree)', () => {
    const srcDir = path.resolve(process.cwd(), 'src');
    const text = readFileSync(path.join(srcDir, 'explorer/SessionSidebar.tsx'), 'utf-8');
    expect(text).not.toContain("from './SidePanels'");
    expect(text).not.toContain("from '@/explorer/SidePanels'");
    expect(text).toContain('SidePrimitives');
  });
});
