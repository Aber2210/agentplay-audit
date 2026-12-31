import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useHookDetail } from '@/data/hooks';
import { SessionExplorerError } from '@/data/errors';
import { HookDetail } from './HookDetail';

vi.mock('@/data/hooks', () => ({ useHookDetail: vi.fn() }));

// React 19 requires this flag so `act` drives the jsdom render synchronously.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

beforeEach(() => {
  vi.mocked(useHookDetail).mockReset();
});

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
  act(() => root!.render(node));
  return {
    host,
    unmount: () => {
      act(() => root!.unmount());
      host?.remove();
      host = null;
      root = null;
    },
  };
}

describe('HookDetail', () => {
  it('shows skeletons while fetching', () => {
    vi.mocked(useHookDetail).mockReturnValue({
      isPending: true,
      fetchStatus: 'fetching',
      data: undefined,
    } as never);
    const view = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(view.host.querySelector('[aria-hidden]')).not.toBeNull();
    expect(vi.mocked(useHookDetail)).toHaveBeenCalledWith('s1', 'u1');
    view.unmount();
  });

  it('shows the fallback when pending is idle or the answer is empty', () => {
    vi.mocked(useHookDetail).mockReturnValue({
      isPending: true,
      fetchStatus: 'idle',
      data: undefined,
    } as never);
    const idle = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(idle.host.textContent).toContain(
      'Details stay on the machine that recorded the session.'
    );
    idle.unmount();

    vi.mocked(useHookDetail).mockReturnValue({
      isPending: false,
      fetchStatus: 'idle',
      data: {},
    } as never);
    const empty = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(empty.host.textContent).toContain(
      'Details stay on the machine that recorded the session.'
    );
    empty.unmount();
  });

  it('renders message and command when present, and only the present field', () => {
    vi.mocked(useHookDetail).mockReturnValue({
      isPending: false,
      fetchStatus: 'idle',
      data: { message: 'blocked by policy', command: 'rm -rf /' },
    } as never);
    const both = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(both.host.textContent).toContain('message');
    expect(both.host.textContent).toContain('blocked by policy');
    expect(both.host.textContent).toContain('command');
    expect(both.host.querySelector('code')?.textContent).toBe('rm -rf /');
    both.unmount();

    vi.mocked(useHookDetail).mockReturnValue({
      isPending: false,
      fetchStatus: 'idle',
      data: { message: 'only message' },
    } as never);
    const messageOnly = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(messageOnly.host.textContent).toContain('only message');
    expect(messageOnly.host.querySelector('code')).toBeNull();
    messageOnly.unmount();

    vi.mocked(useHookDetail).mockReturnValue({
      isPending: false,
      fetchStatus: 'idle',
      data: { command: 'ls' },
    } as never);
    const commandOnly = mount(<HookDetail sessionId="s1" uuid="u1" />);
    expect(commandOnly.host.querySelector('code')?.textContent).toBe('ls');
    expect(commandOnly.host.textContent).not.toContain('message');
    commandOnly.unmount();
  });
});
describe('T22 HookDetail missing-reason recovery copy', () => {
  const show = (over: Record<string, unknown>) => {
    vi.mocked(useHookDetail).mockReturnValue({
      isPending: false,
      fetchStatus: 'idle',
      isError: false,
      data: undefined,
      ...over,
    } as never);
    return mount(<HookDetail sessionId="s1" uuid="u1" />);
  };

  it('distinguishes deleted transcript, unshared/not-found and server failure with distinct actions', () => {
    const gone = show({
      isError: true,
      error: new SessionExplorerError('gone failed: 410', 'gone'),
    });
    const goneText = gone.host.textContent ?? '';
    gone.unmount();

    const nf = show({
      isError: true,
      error: new SessionExplorerError('not found', 'not_found'),
    });
    const nfText = nf.host.textContent ?? '';
    nf.unmount();

    const err = show({
      isError: true,
      error: new SessionExplorerError('boom', 'internal_error'),
    });
    const errText = err.host.textContent ?? '';
    err.unmount();

    expect(goneText).toContain('transcript was deleted from this machine');
    expect(goneText).toContain('Restore the transcript file');
    expect(goneText).not.toContain('AGENTPLAY_CLAUDE_HOMES');

    expect(nfText).toContain('Details stay on the machine that recorded the session.');
    expect(nfText).toContain('AGENTPLAY_CLAUDE_HOMES');
    expect(nfText).not.toContain('transcript was deleted');

    expect(errText).toContain('agentplay view is still running');
    expect(errText).not.toContain('transcript was deleted');
    expect(errText).not.toContain('AGENTPLAY_CLAUDE_HOMES');
    expect(new Set([goneText, nfText, errText]).size).toBe(3);
  });
});
