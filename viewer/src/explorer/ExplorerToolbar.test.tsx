import { act, useState, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentOption } from '@/core/sessionLayout';
import type { ModelUsage, TaskWindow } from '@/core/sessionScope';
import { ExplorerToolbar } from './ExplorerToolbar';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  class FakeResizeObserver {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
});

async function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  await act(async () => {
    root!.render(node);
  });
  return {
    host: target,
    rerender: async (next: ReactNode) => {
      await act(async () => {
        root!.render(next);
      });
    },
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

const clickAsync = async (el: Element | null) => {
  if (!el) throw new Error('missing element');
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const tasks: TaskWindow[] = [
  { n: 1, name: 'Fix parser', named: true, source: 'turns', start: 0, end: 2, startT: 0, endT: 1_000 },
  { n: 2, name: 'Ship it', named: true, source: 'turns', start: 3, end: 5, startT: 2_000, endT: 3_000 },
];
const agents: AgentOption[] = [
  { id: 'main', label: 'All agents', calls: 3, cost: 0.5 },
  { id: 'sa-1', label: 'Sub 1: Explore', calls: 1, cost: 0, empty: true },
];
const models: ModelUsage[] = [
  { model: 'claude-opus-5', requests: 2, cost: 0.5, tokens: 1000 },
  { model: 'gpt-4.1', requests: 0, cost: 0, tokens: 0 },
];

function baseProps(over: Partial<Parameters<typeof ExplorerToolbar>[0]> = {}) {
  return {
    tasks,
    task: null as number | null,
    onTask: vi.fn(),
    agents,
    lens: 'main',
    lensLabel: null as string | null,
    onLens: vi.fn(),
    models,
    model: null as string | null,
    onModel: vi.fn(),
    filtered: false,
    onClear: vi.fn(),
    ...over,
  };
}

const optionsIn = (scope: ParentNode) =>
  Array.from(scope.querySelectorAll('[role="option"], [cmdk-item]'));

describe('ExplorerToolbar', () => {
  it('renders the filter triggers and clear button', async () => {
    const props = baseProps({ filtered: true });
    const view = await mount(<ExplorerToolbar {...props} />);
    expect(
      view.host.querySelector(
        '[role="group"][aria-label="Filter the map, timeline and side panel"]'
      )
    ).not.toBeNull();
    expect(view.host.querySelector('button[aria-label="Prompt: All prompts"]')).not.toBeNull();
    expect(
      view.host.querySelector('button[aria-label="Agent: All agents (1 subagent)"]')
    ).not.toBeNull();
    expect(view.host.querySelector('button[aria-label="Model: All models"]')).not.toBeNull();
    const clear = Array.from(view.host.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Clear filters'
    );
    expect(clear).toBeDefined();
    await clickAsync(clear ?? null);
    expect(props.onClear).toHaveBeenCalledTimes(1);
    view.unmount();

    // Single task / no agents / single model: only what is available shows.
    const bare = await mount(
      <ExplorerToolbar
        {...props}
        tasks={[tasks[0]]}
        agents={[]}
        models={[models[0]]}
        filtered={false}
      />
    );
    expect(bare.host.querySelector('button[aria-label^="Prompt:"]')).toBeNull();
    expect(bare.host.querySelector('button[aria-label^="Agent:"]')).toBeNull();
    expect(bare.host.querySelector('button[aria-label^="Model:"]')).toBeNull();
    expect(bare.host.textContent).not.toContain('Clear filters');
    bare.unmount();
  });

  it('shows the active filter labels', async () => {
    const view = await mount(
      <ExplorerToolbar
        {...baseProps({
          task: 1,
          lens: 'sa-1',
          lensLabel: 'Sub 1: Explore',
          model: 'gpt-4.1',
          filtered: true,
        })}
      />
    );
    expect(view.host.querySelector('button[aria-label="Prompt: 1 · Fix parser"]')).not.toBeNull();
    expect(view.host.querySelector('button[aria-label="Agent: Sub 1: Explore"]')).not.toBeNull();
    expect(view.host.querySelector('button[aria-label="Model: gpt-4.1"]')).not.toBeNull();
    view.unmount();
  });

  it('picks a task from the popover and toggles the selected one', async () => {
    const onTask = vi.fn();
    function Host() {
      const [task, setTask] = useState<number | null>(null);
      return (
        <ExplorerToolbar
          {...baseProps({
            task,
            onTask: (n) => {
              onTask(n);
              setTask(n);
            },
          })}
        />
      );
    }
    const view = await mount(<Host />);
    await clickAsync(view.host.querySelector('button[aria-label="Prompt: All prompts"]'));
    const options = optionsIn(document.body).filter((el) =>
      el.textContent?.includes('Fix parser') || el.textContent?.includes('All prompts')
    );
    expect(options.length).toBeGreaterThanOrEqual(2);
    const shipIt = optionsIn(document.body).find((el) =>
      el.textContent?.includes('Ship it')
    );
    expect(shipIt).toBeDefined();
    await clickAsync(shipIt ?? null);
    expect(onTask).toHaveBeenCalledWith(2);
    expect(view.host.querySelector('button[aria-label="Prompt: 2 · Ship it"]')).not.toBeNull();

    // Selecting the same task again clears it.
    await clickAsync(view.host.querySelector('button[aria-label="Prompt: 2 · Ship it"]'));
    const shipAgain = optionsIn(document.body).find((el) =>
      el.textContent?.includes('Ship it')
    );
    await clickAsync(shipAgain ?? null);
    expect(onTask).toHaveBeenLastCalledWith(null);
    view.unmount();
  });

  it('picks an agent and a model from their popovers', async () => {
    const onLens = vi.fn();
    const onModel = vi.fn();
    const view = await mount(
      <ExplorerToolbar {...baseProps({ onLens, onModel })} />
    );

    await clickAsync(
      view.host.querySelector('button[aria-label="Agent: All agents (1 subagent)"]')
    );
    const sub = optionsIn(document.body).find((el) =>
      el.textContent?.includes('Sub 1: Explore')
    );
    expect(sub).toBeDefined();
    await clickAsync(sub ?? null);
    expect(onLens).toHaveBeenCalledWith('sa-1');

    await clickAsync(view.host.querySelector('button[aria-label="Model: All models"]'));
    const gpt = optionsIn(document.body).find((el) =>
      el.textContent?.trim().startsWith('gpt-4.1')
    );
    expect(gpt).toBeDefined();
    await clickAsync(gpt ?? null);
    expect(onModel).toHaveBeenCalledWith('gpt-4.1');

    await clickAsync(view.host.querySelector('button[aria-label="Model: All models"]'));
    const allModels = optionsIn(document.body).find((el) =>
      el.textContent?.includes('All models')
    );
    await clickAsync(allModels ?? null);
    expect(onModel).toHaveBeenLastCalledWith(null);
    view.unmount();
  });
});
