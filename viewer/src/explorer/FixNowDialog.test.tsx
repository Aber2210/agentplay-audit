import { act } from 'react';
import { actWaitFor } from '@/testUtils';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { SAMPLE_COMMENTS } from './reviewSample';
import { FixNowDialog } from './FixNowDialog';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement | null = null;
let root: Root | null = null;

async function waitFor(check: () => boolean, label = 'condition', timeout = 3000) {
  return actWaitFor(check, label, timeout);
}

function click(el: Element) {
  act(() => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
}

function button(text: string, within: ParentNode = document.body): HTMLButtonElement | undefined {
  return Array.from(within.querySelectorAll('button')).find(
    (b) => b.textContent?.trim().startsWith(text)
  ) as HTMLButtonElement | undefined;
}

beforeEach(() => {
  document.body.innerHTML = '';
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  document.body.innerHTML = '';
});

describe('FixNowDialog', () => {
  it('opens the rule and lets the suggested delivery be changed and closed', async () => {
    const comment = SAMPLE_COMMENTS[0];
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => root!.render(<FixNowDialog c={comment} />));

    const trigger = button('Fix now', host)!;
    expect(trigger).toBeDefined();
    click(trigger);
    await waitFor(() => button('Close', document.body) !== undefined, 'dialog open');

    const dialog = document.body.querySelector('[role="dialog"]')!;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain(`Fix ${comment.flagged.toLowerCase()}`);
    expect(dialog.textContent).toContain(
      `${comment.file} ${comment.line} · edit #${comment.editSeq} · ${comment.learning}`
    );
    expect(dialog.textContent).toContain(comment.fix.rule);
    expect(dialog.textContent).toContain(`Fires: ${comment.fix.trigger}`);

    const link = dialog.querySelector<HTMLAnchorElement>('a')!;
    expect(link.getAttribute('href')).toMatch(/^https:\/\//);
    expect(link.textContent?.trim()).toBe('Learn about Entelligence for teams');
    expect(link.getAttribute('rel')).toContain('noopener');
    expect(link.getAttribute('rel')).toContain('noreferrer');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('target')).toBe('_blank');

    const radios = Array.from(dialog.querySelectorAll<HTMLButtonElement>('[role="radio"]'));
    expect(radios).toHaveLength(4);
    const rules = radios.find((r) => r.textContent?.includes('Rules file'))!;
    const skill = radios.find((r) => r.textContent?.includes('Skill'))!;
    expect(rules.getAttribute('aria-checked')).toBe('true');
    expect(rules.textContent).toContain('suggested');
    expect(skill.getAttribute('aria-checked')).toBe('false');

    click(skill);
    await waitFor(() => skill.getAttribute('aria-checked') === 'true', 'radio switched');
    expect(rules.getAttribute('aria-checked')).toBe('false');
    expect(skill.textContent).not.toContain('suggested');

    click(button('Close', document.body)!);
    await waitFor(() => button('Close', document.body) === undefined, 'dialog closed');
  });
});
