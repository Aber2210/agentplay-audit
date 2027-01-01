import { act, type ReactNode } from 'react';
import { actWaitFor } from '@/testUtils';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AccountState } from '@/data/account';
import { SessionMapSourceProvider } from '@/data/SourceContext';
import type { SessionMapSource } from '@/data/source';
import { AccountChip, WelcomeGate, useAccount } from './AccountGate';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import { PRIVACY_POLICY_URL } from '@/core/entelligence';
const BASE = 'http://127.0.0.1:8765';

const ACTIVE: AccountState = { status: 'none', email: null, enabled: true };

class FakeResizeObserver implements ResizeObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function makeSource(mapCount = 0): SessionMapSource {
  return {
    id: 'test-source',
    label: 'Test source',
    status: async () => ({
      success: true,
      available: mapCount > 0,
      mapCount,
      latestSessionDate: null,
    }),
    sessions: async () => ({ success: true, sessions: [], nextCursor: null, hasMore: false }),
    maps: async () => ({ success: true, expiresIn: 300, maps: [] }),
    fetchMap: async () => {
      throw new Error('unused');
    },
  };
}

const fetchMock = vi.fn();

interface Mounted {
  host: HTMLDivElement;
  client: QueryClient;
  root: Root;
}

const mounted: Mounted[] = [];

function render(node: ReactNode, source: SessionMapSource = makeSource()): Mounted {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } },
  });
  const host = document.createElement('div');
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() =>
    root.render(
      <QueryClientProvider client={client}>
        <SessionMapSourceProvider source={source}>{node}</SessionMapSourceProvider>
      </QueryClientProvider>
    )
  );
  const entry = { host, client, root };
  mounted.push(entry);
  return entry;
}

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  return actWaitFor(check, label, timeout);
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

function click(el: Element) {
  act(() => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
}

function buttonByText(root: ParentNode, text: string): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text
  ) as HTMLButtonElement | undefined;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  Element.prototype.scrollIntoView = () => undefined;
  document.body.innerHTML = '';
});

afterEach(() => {
  for (const m of mounted.splice(0)) {
    act(() => m.root.unmount());
    m.host.remove();
  }
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

function AccountProbe({ base, enabled }: { base: string; enabled: boolean }) {
  const q = useAccount(base, enabled);
  const state = q.isSuccess
    ? `${q.data.status}:${q.data.enabled}:${q.data.email ?? ''}`
    : q.fetchStatus === 'idle'
      ? 'idle'
      : 'loading';
  return <output data-testid="acc">{state}</output>;
}

describe('useAccount', () => {
  it('stays idle when disabled or when the base is not local', async () => {
    const a = render(<AccountProbe base={BASE} enabled={false} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(a.host.querySelector('[data-testid="acc"]')?.textContent).toBe('idle');

    const b = render(<AccountProbe base="https://example.com" enabled />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(b.host.querySelector('[data-testid="acc"]')?.textContent).toBe('idle');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('loads the account state from a local server', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ status: 'none', email: 'a@b.c', enabled: true })
    );
    const view = render(<AccountProbe base="http://localhost:9999/" enabled />);
    await waitFor(
      () => view.host.querySelector('[data-testid="acc"]')?.textContent === 'none:true:a@b.c',
      'account state'
    );
    expect(fetchMock).toHaveBeenCalledWith('http://localhost:9999/api/account', {
      headers: { Accept: 'application/json' },
    });
  });

  it('reads an error answer as the disabled no-signup state', async () => {
    fetchMock.mockResolvedValue(new Response('nope', { status: 500 }));
    const view = render(<AccountProbe base={BASE} enabled />);
    await waitFor(
      () => view.host.querySelector('[data-testid="acc"]')?.textContent === 'none:false:',
      'fallback state'
    );
  });
});

describe('WelcomeGate', () => {
  it('renders nothing unless signup is enabled and still unanswered', () => {
    const states: (AccountState | undefined)[] = [
      undefined,
      { status: 'none', email: null, enabled: false },
      { status: 'signed_up', email: 'a@b.c', enabled: true },
      { status: 'skipped', email: null, enabled: true },
    ];
    for (const state of states) {
      const view = render(<WelcomeGate base={BASE} state={state} />);
      expect(view.host.querySelector('[role="dialog"]')).toBeNull();
    }
  });

  it('shows the privacy policy link only while signup card is enabled', async () => {
    const view = render(<WelcomeGate base={BASE} state={ACTIVE} />, makeSource(1));
    await waitFor(() => view.host.querySelector('h1') !== null, 'card mounted');
    const link = Array.from(view.host.querySelectorAll('a')).find(
      (a) => a.textContent?.trim() === 'Privacy policy'
    );
    expect(link).toBeDefined();
    expect(link?.getAttribute('href')).toBe(PRIVACY_POLICY_URL);
    expect(link?.getAttribute('target')).toBe('_blank');
    expect(link?.getAttribute('rel')).toContain('noopener');
    expect(link?.getAttribute('rel')).toContain('noreferrer');
    expect(view.host.querySelector('[role="dialog"]')).not.toBeNull();

    const disabled = render(
      <WelcomeGate base={BASE} state={{ status: 'none', email: null, enabled: false }} />,
      makeSource(1)
    );
    expect(disabled.host.querySelector('[role="dialog"]')).toBeNull();
    expect(
      Array.from(disabled.host.querySelectorAll('a')).some(
        (a) => a.textContent?.trim() === 'Privacy policy'
      )
    ).toBe(false);
  });

  it('titles the card with the number of sessions ready', async () => {
    const none = render(<WelcomeGate base={BASE} state={ACTIVE} />, makeSource(0));
    await waitFor(() => none.host.textContent?.includes('Welcome to agentplay') ?? false, 'zero title');

    const one = render(<WelcomeGate base={BASE} state={ACTIVE} />, makeSource(1));
    await waitFor(
      () => one.host.querySelector('h1')?.textContent === 'Your 1 session is ready',
      'singular title'
    );

    const many = render(<WelcomeGate base={BASE} state={ACTIVE} />, makeSource(3));
    await waitFor(
      () => many.host.querySelector('h1')?.textContent === 'Your 3 sessions are ready',
      'plural title'
    );
  });

  it('signs up with the trimmed email, shows progress and caches the answer', async () => {
    const pending = deferred<Response>();
    fetchMock.mockReturnValueOnce(pending.promise);
    const view = render(<WelcomeGate base={BASE} state={ACTIVE} />);
    const dialog = view.host.querySelector('[role="dialog"]')!;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain('Read how');

    const input = view.host.querySelector<HTMLInputElement>('#welcome-email')!;
    const submit = view.host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    expect(submit.disabled).toBe(true);

    setInputValue(input, '  me@example.com  ');
    expect(submit.disabled).toBe(false);

    const form = view.host.querySelector('form')!;
    act(() => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });

    await waitFor(() => fetchMock.mock.calls.length === 1, 'signup request');
    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/api/account`);
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ action: 'signup', email: 'me@example.com' }),
    });
    expect(submit.textContent).toBe('Saving…');
    expect(input.disabled).toBe(true);
    expect(buttonByText(view.host, 'Continue without email')?.disabled).toBe(true);

    const answer: AccountState = { status: 'signed_up', email: 'me@example.com', enabled: true };
    await act(async () => {
      pending.resolve(jsonResponse(answer));
      await pending.promise;
    });
    await waitFor(
      () =>
        JSON.stringify(view.client.getQueryData(['account', BASE])) === JSON.stringify(answer),
      'cached account'
    );
    await waitFor(() => submit.textContent === 'Get updates', 'mutation settled');
    expect(input.disabled).toBe(false);
  });

  it('shows the server error message and keeps the form usable', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ error: 'Enter a valid email.', code: 'invalid_email' }, 422)
    );
    const view = render(<WelcomeGate base={BASE} state={ACTIVE} />);
    const input = view.host.querySelector<HTMLInputElement>('#welcome-email')!;
    setInputValue(input, 'bad');
    act(() => {
      view.host
        .querySelector('form')!
        .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });

    await waitFor(
      () => view.host.querySelector('[role="alert"]')?.textContent === 'Enter a valid email.',
      'error alert'
    );
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(input.getAttribute('aria-describedby')).toBe('welcome-error');
    expect(input.disabled).toBe(false);
    expect(view.host.querySelector('button[type="submit"]')?.textContent).toBe('Get updates');
  });

  it('skips without an email and caches the skipped state', async () => {
    const skipped: AccountState = { status: 'skipped', email: null, enabled: true };
    fetchMock.mockResolvedValueOnce(jsonResponse(skipped));
    const view = render(<WelcomeGate base={BASE} state={ACTIVE} />);
    const skip = buttonByText(view.host, 'Continue without email')!;
    click(skip);

    await waitFor(
      () =>
        JSON.stringify(view.client.getQueryData(['account', BASE])) === JSON.stringify(skipped),
      'skipped cache'
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({ action: 'skip' });
  });
});

describe('AccountChip', () => {
  it('offers to reopen signup after a skip and flips the cached state', () => {
    const skipped: AccountState = { status: 'skipped', email: null, enabled: true };
    const view = render(<AccountChip base={BASE} state={skipped} />);
    const button = buttonByText(view.host, 'Get updates')!;
    expect(button).toBeDefined();
    click(button);
    expect(view.client.getQueryData(['account', BASE])).toEqual({ ...skipped, status: 'none' });
  });

  it('renders nothing for skipped-disabled, missing email or no state', () => {
    for (const state of [
      undefined,
      { status: 'skipped', email: null, enabled: false } as AccountState,
      { status: 'signed_up', email: null, enabled: true } as AccountState,
    ]) {
      const view = render(<AccountChip base={BASE} state={state} />);
      expect(view.host.textContent).toBe('');
    }
  });

  it('shows the signed-up email and disconnects from the popover', async () => {
    const signedUp: AccountState = { status: 'signed_up', email: 'me@example.com', enabled: true };
    const view = render(<AccountChip base={BASE} state={signedUp} />);
    const trigger = buttonByText(view.host, 'me@example.com')!;
    expect(trigger).toBeDefined();

    click(trigger);
    await waitFor(() => document.body.textContent?.includes('Signed up as') ?? false, 'popover');
    const disconnect = buttonByText(document.body, 'Disconnect')!;
    expect(disconnect).toBeDefined();

    const pending = deferred<Response>();
    fetchMock.mockReturnValueOnce(pending.promise);
    click(disconnect);
    await waitFor(() => fetchMock.mock.calls.length === 1, 'disconnect request');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      action: 'disconnect',
    });
    expect(buttonByText(document.body, 'Disconnecting…')).toBeDefined();

    const answer: AccountState = { status: 'none', email: null, enabled: true };
    await act(async () => {
      pending.resolve(jsonResponse(answer));
      await pending.promise;
    });
    await waitFor(
      () =>
        JSON.stringify(view.client.getQueryData(['account', BASE])) === JSON.stringify(answer),
      'disconnected cache'
    );
  });
});
