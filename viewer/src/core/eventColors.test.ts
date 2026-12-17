import { describe, expect, it, vi } from 'vitest';
import { SERIES, SERIES_OTHER } from '@/components/dataviz';
import type { SessionMapEvent } from './schema';
import type { ErrorSource, NodeType } from './sessionMapModel';
import {
  CAT_COLOR,
  ERROR_SOURCE_COLOR,
  KIND_META,
  catColor,
  kindMeta,
  kindStyle,
  nodeColor,
  resolveCssColor,
} from './eventColors';

describe('event colour lookups', () => {
  it('falls back to the generic tool colour for unknown kinds', () => {
    expect(kindMeta('edit')).toBe(KIND_META.edit);
    expect(kindMeta('not-a-kind')).toBe(KIND_META.tool);
    expect(catColor('file')).toBe(CAT_COLOR.file);
    expect(catColor('mystery')).toBe(SERIES_OTHER);
  });

  it('resolves node colours by error source, output kind and node type', () => {
    expect(nodeColor({ type: 'errsrc', src: 'llm' })).toBe(ERROR_SOURCE_COLOR.llm);
    expect(nodeColor({ type: 'errclass', src: 'orchestration' })).toBe(
      ERROR_SOURCE_COLOR.orchestration
    );
    // An error node without a known source falls through to the generic ring.
    expect(nodeColor({ type: 'errsrc' })).toBe('var(--ds-border-subtler)');
    expect(nodeColor({ type: 'output', kind: 'pr_create' })).toBe(
      KIND_META.pr_create.color
    );
    expect(nodeColor({ type: 'output' })).toBe(SERIES[0]);
    expect(nodeColor({ type: 'repo' })).toBe('var(--ds-text-default)');
    expect(nodeColor({ type: 'mystery' as NodeType })).toBe(
      'var(--ds-border-subtler)'
    );
  });

  it('colours error events by their source and falls back to tool', () => {
    const err = (source?: string) =>
      kindStyle({ kind: 'error', source } as Partial<SessionMapEvent> as SessionMapEvent);
    expect(err('mcp')).toEqual({
      label: 'Error · MCP',
      color: ERROR_SOURCE_COLOR.mcp,
    });
    expect(err('llm')).toEqual({
      label: 'Error · LLM / API',
      color: ERROR_SOURCE_COLOR.llm,
    });
    expect(err(undefined)).toEqual({
      label: 'Error · Tool call',
      color: ERROR_SOURCE_COLOR.tool,
    });
    expect(err('made-up')).toEqual({
      label: 'Error · Tool call',
      color: ERROR_SOURCE_COLOR.tool,
    });
    for (const source of ['tool', 'mcp', 'llm', 'hook', 'orchestration'] as ErrorSource[]) {
      expect(err(source).color).toBe(ERROR_SOURCE_COLOR[source]);
    }

    const edit = kindStyle({ kind: 'edit' } as Partial<SessionMapEvent> as SessionMapEvent);
    expect(edit).toBe(KIND_META.edit);
    const unknown = kindStyle({
      kind: 'mystery',
    } as Partial<SessionMapEvent> as SessionMapEvent);
    expect(unknown).toBe(KIND_META.tool);
  });

  it('resolves CSS variables from the theme and falls back to literal or currentColor', () => {
    const el = document.createElement('div');
    const spy = vi.spyOn(window, 'getComputedStyle').mockReturnValue({
      getPropertyValue: (name: string) => (name === '--known' ? ' #123456 ' : ''),
    } as unknown as CSSStyleDeclaration);

    expect(resolveCssColor(el, 'var(--known)')).toBe('#123456');
    expect(resolveCssColor(el, '  var(--known, red)  ')).toBe('#123456');
    expect(resolveCssColor(el, '--known')).toBe('#123456');
    expect(resolveCssColor(el, 'var(--missing)')).toBe('currentColor');
    expect(resolveCssColor(el, '--missing')).toBe('currentColor');
    expect(resolveCssColor(el, '#abcdef')).toBe('#abcdef');
    expect(spy).toHaveBeenCalled();
    spy.mockRestore();
  });
});
