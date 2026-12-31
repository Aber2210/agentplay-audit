import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SESSION_MAP_SCHEMA_V1, sessionMapSchema, type SessionMap } from '@/core/schema';
import { MAP_RADIUS } from '@/core/mapGeometry';
import * as mapGeometryModule from '@/core/mapGeometry';
import {
  buildTree,
  eventNodeRefs,
  layoutTree,
  nextTouchOf,
} from '@/core/sessionMapModel';
import type { Category } from '@/core/sessionLayout';
import { SessionMapSvg } from './SessionMapSvg';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const map: SessionMap = sessionMapSchema.parse({
  schema: SESSION_MAP_SCHEMA_V1,
  session: {
    id: 'local:claude-code:abc12345-0000',
    agentTool: 'claude-code',
    startedAt: '2026-09-10T01:00:00Z',
    durationMs: 60_000,
    models: ['claude-opus-5'],
  },
  totals: { calls: 0, requests: 0 },
  repos: [{ id: 'r0', name: 'backend', remote: 'org/backend' }],
  files: [{ id: 0, repo: 'r0', path: 'src/a.py', reads: 1, edits: 2 }],
  agents: [
    { id: 'main', parent: null, kind: 'main', cost: 0.25, calls: 2 },
    {
      id: 'sa-1',
      parent: 'main',
      kind: 'subagent',
      subagentType: 'Explore',
      cost: 0,
      calls: 1,
    },
  ],
  events: [
    { seq: 0, t: 0, agent: 'main', kind: 'user', chars: 12 },
    {
      seq: 1,
      t: 1_000,
      agent: 'main',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
    {
      seq: 2,
      t: 2_000,
      agent: 'main',
      kind: 'read',
      err: false,
      tool: 'Read',
      verb: 'Read',
      cat: 'file',
      targets: [{ file: 0, touch: 'read' }],
    },
    {
      seq: 3,
      t: 3_000,
      agent: 'main',
      kind: 'llm',
      err: false,
      model: 'claude-opus-5',
      in: 100,
      out: 20,
      cost: 0.25,
    },
    {
      seq: 4,
      t: 4_000,
      agent: 'main',
      kind: 'mcp',
      err: true,
      server: 'ctx',
      tool: 'lookup',
    },
    {
      seq: 5,
      t: 5_000,
      agent: 'main',
      kind: 'subagent',
      err: false,
      tool: 'Agent',
      subagentType: 'Explore',
      child: 'sa-1',
    },
    {
      seq: 6,
      t: 6_000,
      agent: 'sa-1',
      kind: 'edit',
      err: false,
      tool: 'Edit',
      verb: 'Edit',
      cat: 'file',
      targets: [{ file: 0, touch: 'edit' }],
    },
  ],
});

const tree = buildTree(map);
const nodes = layoutTree(tree, MAP_RADIUS);
const refs = eventNodeRefs(map, tree);
const fileNode = nodes.find((n) => n.type === 'file')!;
const modelNode = nodes.find((n) => n.type === 'model')!;
const agentNode = nodes.find((n) => n.type === 'agent')!;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

function mountSvg(over: Partial<Parameters<typeof SessionMapSvg>[0]> = {}) {
  const onSeek = vi.fn();
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => {
    root!.render(
      <SessionMapSvg
        map={map}
        tree={tree}
        nodes={nodes}
        refs={refs}
        p={map.events.length - 1}
        onSeek={onSeek}
        playing={false}
        {...over}
      />
    );
  });
  const q = <T extends Element>(sel: string) =>
    target.querySelector(sel) as T | null;
  return {
    host: target,
    q,
    onSeek,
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

describe('SessionMapSvg', () => {
  it('renders the map svg with edges, nodes and visible labels', () => {
    const view = mountSvg();
    const svg = view.q<SVGSVGElement>('svg[role="img"]');
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute('aria-label')).toContain('Session map');
    const nonRoot = nodes.filter((n) => n.parent);
    expect(svg!.querySelectorAll('circle[data-id]')).toHaveLength(nonRoot.length);
    expect(svg!.querySelectorAll('path')).toHaveLength(nonRoot.length);
    expect(svg!.textContent).toContain('backend');
    expect(svg!.textContent).toContain('a.py');
    // The touched file's label carries its ×N count.
    expect(svg!.textContent).toMatch(/×3/);
    expect(view.host.querySelector('[role="tooltip"]')).toBeNull();
    view.unmount();
  });

  it('shows node details on hover and clears the tooltip on leave', () => {
    const view = mountSvg({ p: 0 });
    const svg = view.q<SVGSVGElement>('svg')!;
    const circle = view.q<SVGCircleElement>(`circle[data-id="${fileNode.id}"]`)!;
    expect(circle).not.toBeNull();

    act(() => {
      circle.dispatchEvent(
        new MouseEvent('mousemove', { bubbles: true, clientX: 40, clientY: 20 })
      );
    });
    const tip = view.host.querySelector('[role="tooltip"]') as HTMLElement;
    expect(tip).not.toBeNull();
    expect(tip.textContent).toContain(fileNode.path);
    expect(tip.textContent).toContain('file');
    expect(tip.textContent).toContain('session:');
    expect(tip.textContent).toMatch(/touched|not yet touched/);
    expect(tip.textContent).toContain('click to jump to next touch');
    expect(tip.style.left).toBe('52px');

    // Moving over the background clears it.
    act(() => {
      svg.dispatchEvent(new MouseEvent('mousemove', { bubbles: true }));
    });
    expect(view.host.querySelector('[role="tooltip"]')).toBeNull();

    // Leaving the svg also clears it.
    act(() => {
      circle.dispatchEvent(
        new MouseEvent('mousemove', { bubbles: true, clientX: 40, clientY: 20 })
      );
    });
    expect(view.host.querySelector('[role="tooltip"]')).not.toBeNull();
    act(() => {
      svg.dispatchEvent(new MouseEvent('mouseout', { bubbles: true }));
    });
    expect(view.host.querySelector('[role="tooltip"]')).toBeNull();
    view.unmount();
  });

  it('seeks to the next touch on click and keyboard, and lets onNodeAction win', () => {
    const expected = nextTouchOf(tree, refs, 0, fileNode.id);
    expect(expected).not.toBeNull();
    const view = mountSvg({ p: 0 });
    const circle = view.q<SVGCircleElement>(`circle[data-id="${fileNode.id}"]`)!;
    act(() => {
      circle.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.onSeek).toHaveBeenCalledWith(expected);

    view.onSeek.mockClear();
    act(() => {
      circle.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
      );
    });
    expect(view.onSeek).toHaveBeenCalledWith(expected);

    // A keypress that is not Enter does nothing.
    view.onSeek.mockClear();
    act(() => {
      circle.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    });
    expect(view.onSeek).not.toHaveBeenCalled();
    view.unmount();

    const onNodeAction = vi.fn(() => true);
    const actionView = mountSvg({ p: 0, onNodeAction });
    const modelCircle = actionView.q<SVGCircleElement>(
      `circle[data-id="${modelNode.id}"]`
    )!;
    act(() => {
      modelCircle.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(onNodeAction).toHaveBeenCalledWith(
      expect.objectContaining({ id: modelNode.id })
    );
    expect(actionView.onSeek).not.toHaveBeenCalled();

    // An agent node click is offered to onNodeAction too (open subagent map).
    act(() => {
      const agentCircle = actionView.q<SVGCircleElement>(
        `circle[data-id="${agentNode.id}"]`
      )!;
      agentCircle.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(onNodeAction).toHaveBeenCalledTimes(2);
    actionView.unmount();
  });

  it('toggles a leaf pin from its label and dims everything else', () => {
    const view = mountSvg();
    const labels = Array.from(view.q('svg')!.querySelectorAll('text[role="button"]'));
    const fileLabel = labels.find((t) => t.textContent?.includes('a.py'))!;
    expect(fileLabel).not.toBeNull();
    expect(fileLabel.getAttribute('aria-pressed')).toBe('false');
    act(() => {
      fileLabel.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    expect(view.onSeek).not.toHaveBeenCalled();
    const pinnedLabel = Array.from(
      view.q('svg')!.querySelectorAll('text[role="button"]')
    ).find((t) => t.textContent?.includes('a.py'));
    expect(pinnedLabel?.getAttribute('aria-pressed')).toBe('true');
    const dimmed = Array.from(
      view.q('svg')!.querySelectorAll('circle[data-id]')
    ).some((c) => Number(c.getAttribute('opacity')) < 0.5);
    expect(dimmed).toBe(true);

    // Keyboard Enter / Space on the label toggles it back off.
    act(() => {
      pinnedLabel!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
      );
    });
    expect(
      Array.from(view.q('svg')!.querySelectorAll('text[role="button"]')).find((t) =>
        t.textContent?.includes('a.py')
      )?.getAttribute('aria-pressed')
    ).toBe('false');
    act(() => {
      pinnedLabel!.dispatchEvent(
        new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })
      );
    });
    expect(
      Array.from(view.q('svg')!.querySelectorAll('text[role="button"]')).find((t) =>
        t.textContent?.includes('a.py')
      )?.getAttribute('aria-pressed')
    ).toBe('true');
    view.unmount();
  });

  it('applies category focus dimming and renders the playing state', () => {
    const view = mountSvg({
      focus: new Set([fileNode.id]),
      selected: new Set<Category>(['edit']),
      playing: true,
      p: refs.length - 1,
    });
    const fileCircle = view.q<SVGCircleElement>(
      `circle[data-id="${fileNode.id}"]`
    )!;
    const otherCircle = view.q<SVGCircleElement>(
      `circle[data-id="${modelNode.id}"]`
    )!;
    expect(Number(fileCircle.getAttribute('opacity'))).toBeGreaterThan(
      Number(otherCircle.getAttribute('opacity'))
    );
    expect(view.q('svg')).not.toBeNull();
    view.unmount();

    // Playing with a subagent event near the playhead also lights the agent path.
    const playingView = mountSvg({
      playing: true,
      p: 5,
      focus: null,
      selected: new Set<Category>(['tool', 'edit', 'prompt']),
    });
    expect(playingView.q('svg')).not.toBeNull();
    playingView.unmount();
  });
});
describe('T22 edge geometry memoization', () => {
  it('does not recompute edge geometry across playhead ticks', () => {
    const spy = vi.spyOn(mapGeometryModule, 'edgePathMap');
    try {
      host = document.createElement('div');
      document.body.appendChild(host);
      root = createRoot(host);
      const target = host;
      const renderAt = (p: number) => {
        act(() => {
          root!.render(
            <SessionMapSvg
              map={map}
              tree={tree}
              nodes={nodes}
              refs={refs}
              p={p}
              onSeek={() => undefined}
              playing={false}
            />
          );
        });
      };
      renderAt(1);
      const before = Array.from(target.querySelectorAll('path'))
        .map((el) => el.getAttribute('d'))
        .join('|');
      expect(spy).toHaveBeenCalledTimes(1);

      renderAt(2);
      renderAt(4);
      expect(spy).toHaveBeenCalledTimes(1);
      const after = Array.from(target.querySelectorAll('path'))
        .map((el) => el.getAttribute('d'))
        .join('|');
      expect(after).toBe(before);
    } finally {
      spy.mockRestore();
    }
  });
});
