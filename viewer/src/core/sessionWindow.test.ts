import { describe, expect, it } from 'vitest';
import { sessionWindowRange } from './sessionWindow';

describe('sessionWindowRange UTC date contract (T2C-28)', () => {
  // Vitest runs with TZ=America/Los_Angeles (UTC-8 / UTC-7). In both cases below the
  // local calendar date/month differs from the UTC date: an implementation that
  // used local `getDate()` for `daysThisMonth` fails these assertions on this runner.
  it('MTD month start uses UTC getUTCDate() even when local date is still previous month', () => {
    // 2026-03-01 02:30 UTC -> local (America/Los_Angeles) is 2026-02-28 18:30 (day 28).
    expect(sessionWindowRange('mtd', new Date('2026-03-01T02:30:00Z'))).toEqual({
      from: '2026-03-01',
      to: '2026-03-01',
    });
    // 2026-04-01 00:30 UTC -> local is 2026-03-31 17:30 (day 31).
    expect(sessionWindowRange('mtd', new Date('2026-04-01T00:30:00Z'))).toEqual({
      from: '2026-04-01',
      to: '2026-04-01',
    });
  });

  it('MTD inclusive day count and fixed windows align from/to on UTC ISO dates', () => {
    expect(sessionWindowRange('mtd', new Date('2026-03-15T23:59:59Z'))).toEqual({
      from: '2026-03-01',
      to: '2026-03-15',
    });
    expect(sessionWindowRange('30d', new Date('2026-03-01T00:00:00Z'))).toEqual({
      from: '2026-01-31',
      to: '2026-03-01',
    });
    expect(sessionWindowRange('all', new Date('2026-03-01T00:00:00Z'))).toEqual({});
  });
});
