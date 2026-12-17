import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PlaybackState } from '@/core/playback';
import { fmtDur } from '@/core/sessionMapModel';
import { PlaybackControls } from './PlaybackControls';

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

function mount(node: ReactNode) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  const target = host;
  act(() => root!.render(node));
  return {
    host: target,
    rerender: (next: ReactNode) => act(() => root!.render(next)),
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

const click = (el: Element | null) => {
  if (!el) throw new Error('missing element');
  act(() => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
};

const state = (over: Partial<PlaybackState> = {}): PlaybackState => ({
  p: 0,
  n: 0,
  playing: false,
  speedIdx: 1,
  acc: 0,
  ...over,
});

function controls(over: Partial<PlaybackState> = {}, clock = '09:00') {
  const onStart = vi.fn();
  const onToggle = vi.fn();
  const onCycleSpeed = vi.fn();
  const node = (
    <PlaybackControls
      state={state(over)}
      clock={clock}
      elapsedMs={1_500}
      durationMs={65_000}
      onStart={onStart}
      onToggle={onToggle}
      onCycleSpeed={onCycleSpeed}
    />
  );
  return { node, onStart, onToggle, onCycleSpeed };
}

describe('PlaybackControls', () => {
  it('disables start and play for empty sessions and shows the speed and 0/0 readout', () => {
    const c = controls();
    const view = mount(c.node);
    const start = view.host.querySelector(
      'button[aria-label="Jump to start"]'
    ) as HTMLButtonElement;
    const play = view.host.querySelector(
      'button[aria-label="Play (Space)"]'
    ) as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    expect(play.disabled).toBe(true);
    expect(view.host.textContent).toContain('0/0 · 09:00');
    expect(view.host.textContent).toContain('4×');
    click(view.host.querySelector('button[aria-label="Playback speed"]'));
    expect(c.onCycleSpeed).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('wires start, play/pause, speed and the readout for a populated session', () => {
    const c = controls({ p: 2, n: 5, playing: true, speedIdx: 2 }, '09:30');
    const view = mount(c.node);
    const start = view.host.querySelector(
      'button[aria-label="Jump to start"]'
    ) as HTMLButtonElement;
    const pause = view.host.querySelector(
      'button[aria-label="Pause (Space)"]'
    ) as HTMLButtonElement;
    expect(start.disabled).toBe(false);
    expect(pause.disabled).toBe(false);
    expect(pause.textContent).toContain('Pause');
    expect(view.host.textContent).toContain('16×');
    expect(view.host.textContent).toContain('3/5 · 09:30');
    const readout = view.host.querySelector(
      `span[title="${fmtDur(1_500)} of ${fmtDur(65_000)}"]`
    );
    expect(readout).not.toBeNull();
    click(start);
    expect(c.onStart).toHaveBeenCalledTimes(1);
    click(pause);
    expect(c.onToggle).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('keeps play disabled for a single-event session and enables it from two events', () => {
    const c = controls({ p: 0, n: 1, playing: false });
    const view = mount(c.node);
    expect(
      (view.host.querySelector('button[aria-label="Jump to start"]') as HTMLButtonElement)
        .disabled
    ).toBe(false);
    expect(
      (view.host.querySelector('button[aria-label="Play (Space)"]') as HTMLButtonElement)
        .disabled
    ).toBe(true);

    view.rerender(
      <PlaybackControls
        state={state({ p: 0, n: 2, playing: false })}
        clock="09:05"
        elapsedMs={500}
        durationMs={5_000}
        onStart={c.onStart}
        onToggle={c.onToggle}
        onCycleSpeed={c.onCycleSpeed}
      />
    );
    const play = view.host.querySelector(
      'button[aria-label="Play (Space)"]'
    ) as HTMLButtonElement;
    expect(play.disabled).toBe(false);
    expect(play.textContent).toContain('Play');
    click(play);
    expect(c.onToggle).toHaveBeenCalledTimes(1);
    view.unmount();
  });
});
