import { describe, expect, it } from 'vitest';
import {
  CHROME,
  DIVERGING,
  INTENSITY,
  PRIMARY,
  PRIMARY_ACCENT,
  SEQUENTIAL,
  SERIES,
  SERIES_OTHER,
  STATUS,
  seriesColor,
} from './index';

describe('dataviz palette', () => {
  it('assigns series colours in fixed slot order and folds the tail into other', () => {
    expect(SERIES).toHaveLength(8);
    SERIES.forEach((token, i) => expect(seriesColor(i)).toBe(token));
    expect(seriesColor(SERIES.length)).toBe(SERIES_OTHER);
    expect(seriesColor(SERIES.length + 10)).toBe(SERIES_OTHER);
    expect(seriesColor(-1)).toBe(SERIES_OTHER);
    expect(seriesColor(0)).not.toBe(SERIES_OTHER);
  });

  it('keeps every palette value a CSS variable', () => {
    const values = [
      ...SERIES,
      SERIES_OTHER,
      PRIMARY,
      PRIMARY_ACCENT,
      ...SEQUENTIAL,
      ...INTENSITY,
      ...Object.values(DIVERGING),
      ...Object.values(STATUS),
      ...Object.values(CHROME),
    ];
    expect(values.length).toBeGreaterThan(20);
    for (const value of values) expect(value).toMatch(/^var\(--[a-z0-9-]+\)$/);
  });
});
