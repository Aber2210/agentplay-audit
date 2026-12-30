import { afterEach, describe, expect, it, vi } from 'vitest';
import { DOCK_MIN_HEIGHT } from '@/core/sessionLayout';
import {
  DOCK_HEIGHT_KEY,
  SIDEBAR_COLLAPSED_KEY,
  createPreferenceStore,
  getDockHeight,
  getSidebarCollapsed,
  readDockHeight,
  readSidebarCollapsed,
  resetPreferenceStoresForTests,
  setDockHeight,
  setSidebarCollapsed,
  subscribeDockHeight,
  subscribeSidebarCollapsed,
  writeDockHeight,
  writeSidebarCollapsed,
} from './storageStores';

afterEach(() => {
  localStorage.clear();
  resetPreferenceStoresForTests();
});

function simulateIndependentTestPass(): void {
  setSidebarCollapsed(true);
  // Simulate a test that pre-seeds localStorage directly (bypassing module setter):
  localStorage.setItem(SIDEBAR_COLLAPSED_KEY, '1');
  // Before reset, cached in-memory value is returned by design:
  expect(getSidebarCollapsed()).toBe(true);
  localStorage.setItem(SIDEBAR_COLLAPSED_KEY, '0');
  expect(getSidebarCollapsed()).toBe(true); // cached '1' still warm
  resetPreferenceStoresForTests();
  expect(getSidebarCollapsed()).toBe(false); // re-reads storage ('0')
}

describe('preference stores (T2C-34)', () => {
  it('resetPreferenceStoresForTests makes direct localStorage pre-seeding deterministic across consecutive runs', () => {
    simulateIndependentTestPass();

    setSidebarCollapsed(true);
    localStorage.clear();
    resetPreferenceStoresForTests();
    expect(getSidebarCollapsed()).toBe(false);

    setDockHeight(400, true);
    localStorage.setItem(DOCK_HEIGHT_KEY, '350');
    resetPreferenceStoresForTests();
    expect(getDockHeight()).toBe(350);

    localStorage.removeItem(DOCK_HEIGHT_KEY);
    resetPreferenceStoresForTests();
    expect(getDockHeight()).toBeNull();
  });

  it('createPreferenceStore instances keep independent in-memory snapshots and listeners', () => {
    localStorage.setItem('pref-x', 'seed');
    const make = () =>
      createPreferenceStore<string>({
        read: () => localStorage.getItem('pref-x') ?? '',
        write: (v) => localStorage.setItem('pref-x', v),
        server: '',
        matchesEvent: (e) => e.key === 'pref-x',
        fromEvent: (e) => e.newValue ?? '',
      });
    const a = make();
    const b = make();
    expect(a.get()).toBe('seed');
    expect(b.get()).toBe('seed');

    const onB = vi.fn();
    const unsubB = b.subscribe(onB);
    a.set('from-A');
    expect(a.get()).toBe('from-A');
    expect(b.get()).toBe('seed'); // B's own snapshot is not mutated by A
    expect(onB).not.toHaveBeenCalled(); // and B's listeners are not notified by A

    // After reset B re-reads persisted storage ('from-A') and notifies its own listener.
    b.reset();
    expect(onB).toHaveBeenCalledTimes(1);
    expect(b.get()).toBe('from-A');
    expect(a.get()).toBe('from-A');
    unsubB();
  });

  it('dock persist=false skips storage write; cross-tab storage events update snapshots and notify listeners', () => {
    const onDock = vi.fn();
    const onSide = vi.fn();
    const u1 = subscribeDockHeight(onDock);
    const u2 = subscribeSidebarCollapsed(onSide);

    setDockHeight(400, true);
    expect(localStorage.getItem(DOCK_HEIGHT_KEY)).toBe('400');
    setDockHeight(430, false);
    expect(getDockHeight()).toBe(430);
    expect(localStorage.getItem(DOCK_HEIGHT_KEY)).toBe('400');
    onDock.mockClear();

    localStorage.setItem(DOCK_HEIGHT_KEY, '410');
    const ev = new Event('storage') as StorageEvent;
    Object.defineProperty(ev, 'key', { value: DOCK_HEIGHT_KEY });
    window.dispatchEvent(ev);
    expect(getDockHeight()).toBe(410);
    expect(onDock).toHaveBeenCalledTimes(1);

    const sev = new Event('storage') as StorageEvent;
    Object.defineProperty(sev, 'key', { value: SIDEBAR_COLLAPSED_KEY });
    Object.defineProperty(sev, 'newValue', { value: '1' });
    window.dispatchEvent(sev);
    expect(getSidebarCollapsed()).toBe(true);
    expect(onSide).toHaveBeenCalledTimes(1);

    // Unrelated key ignored.
    const other = new Event('storage') as StorageEvent;
    Object.defineProperty(other, 'key', { value: 'unrelated-key' });
    window.dispatchEvent(other);
    expect(onDock).toHaveBeenCalledTimes(1);

    u1();
    u2();
  });

  it('pure read/write helpers handle throwing storage safely', () => {
    const badStorage = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    };
    expect(readSidebarCollapsed(badStorage)).toBe(false);
    expect(readDockHeight(badStorage)).toBeNull();
    expect(() => writeSidebarCollapsed(true, badStorage)).not.toThrow();
    expect(() => writeDockHeight(300, badStorage)).not.toThrow();

    const values = new Map<string, string>();
    const memStorage = {
      getItem: (k: string) => values.get(k) ?? null,
      setItem: (k: string, v: string) => values.set(k, v),
    };
    writeSidebarCollapsed(true, memStorage);
    expect(readSidebarCollapsed(memStorage)).toBe(true);
    writeDockHeight(null, memStorage);
    expect(readDockHeight(memStorage)).toBeNull();
    writeDockHeight(DOCK_MIN_HEIGHT + 12.4, memStorage);
    expect(readDockHeight(memStorage)).toBe(Math.round(DOCK_MIN_HEIGHT + 12.4));
  });
});
