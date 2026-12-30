import { describe, expect, it } from 'vitest';
import { PRIMARY, PRIMARY_ACCENT, SERIES, SERIES_OTHER, STATUS } from './palette';

describe('core palette tokens', () => {
  it('keeps eight fixed categorical series slots and a distinct other token', () => {
    expect(SERIES).toHaveLength(8);
    expect(new Set(SERIES).size).toBe(SERIES.length);
    expect(SERIES).not.toContain(SERIES_OTHER);
  });

  it('keeps every used palette value a CSS variable', () => {
    const values = [
      ...SERIES,
      SERIES_OTHER,
      PRIMARY,
      PRIMARY_ACCENT,
      ...Object.values(STATUS),
    ];
    expect(values.length).toBe(15);
    for (const value of values) expect(value).toMatch(/^var\(--[a-z0-9-]+\)$/);
  });

  it('keeps status colours distinct from identity series tokens', () => {
    for (const token of Object.values(STATUS)) {
      expect(SERIES as readonly string[]).not.toContain(token);
    }
    expect(PRIMARY_ACCENT).not.toBe(PRIMARY);
  });
});
