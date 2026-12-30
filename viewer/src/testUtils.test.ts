import { describe, expect, it } from 'vitest';
import { actWaitFor } from './testUtils';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('actWaitFor shared condition helper', () => {
  it('resolves immediately without sleeping when condition is already true', async () => {
    const t0 = performance.now();
    await actWaitFor(() => true, 'already-true', 100);
    expect(performance.now() - t0).toBeLessThan(30);
  });

  it('waits through async ticks until condition flips true', async () => {
    let ready = false;
    setTimeout(() => {
      ready = true;
    }, 25);
    await actWaitFor(() => ready, 'becomes-true', 2_000);
    expect(ready).toBe(true);
  });

  it('rejects on timeout with label and lazy detail context', async () => {
    let detailCalled = 0;
    await expect(
      actWaitFor(
        () => false,
        'never-true',
        30,
        () => {
          detailCalled += 1;
          return 'extra=42';
        },
      ),
    ).rejects.toThrow('timed out waiting for never-true (extra=42)');
    expect(detailCalled).toBe(1);
  });
});
