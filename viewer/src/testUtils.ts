import { act } from 'react';

/**
 * Shared condition poller for tests: checks immediately (zero timer ticks when
 * already true), then ticks 5ms inside React `act` so nuqs/React updates flush.
 * Uses monotonic `performance.now()` (immune to wall-clock adjustments) instead
 * of the 11 duplicated `Date.now()` loops that used to live in test files.
 */
export async function actWaitFor(
  check: () => boolean,
  label = 'condition',
  timeout = 3_000,
  detail?: () => string,
): Promise<void> {
  const start = performance.now();
  while (!check()) {
    if (performance.now() - start > timeout) {
      throw new Error(`timed out waiting for ${label}${detail ? ` (${detail()})` : ''}`);
    }
    await act(async () => {
      await new Promise<void>((resolve) => setTimeout(resolve, 5));
    });
  }
}
