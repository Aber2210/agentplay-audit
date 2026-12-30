/**
 * Browser persistence stores for explorer chrome (sidebar collapsed state and
 * timeline dock height), backed by `localStorage` and `storage` events for
 * `useSyncExternalStore`. Lives in `lib/` so pure `core/` modules never touch
 * `window` or module-level mutable storage singletons.
 *
 * Built through `createPreferenceStore` so tests can create isolated instances
 * or reset the shared singletons (`resetPreferenceStoresForTests`) instead of
 * leaking cached first reads across tests.
 */
import { DOCK_MIN_HEIGHT } from '@/core/sessionLayout';

export const SIDEBAR_COLLAPSED_KEY = 'session-explorer:sidebar-collapsed';
export const DOCK_HEIGHT_KEY = 'session-explorer:timeline-height';

type MaybeStorage = Pick<Storage, 'getItem' | 'setItem'> | null | undefined;

const defaultStorage = (): MaybeStorage => {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
};

/** Persisted collapsed state; false whenever storage is missing or throws. */
export function readSidebarCollapsed(
  storage: MaybeStorage = defaultStorage()
): boolean {
  try {
    return storage?.getItem(SIDEBAR_COLLAPSED_KEY) === '1';
  } catch {
    return false;
  }
}

export function writeSidebarCollapsed(
  collapsed: boolean,
  storage: MaybeStorage = defaultStorage()
): void {
  try {
    storage?.setItem(SIDEBAR_COLLAPSED_KEY, collapsed ? '1' : '0');
  } catch {
    // private mode / blocked storage: the state just is not remembered
  }
}

/** The persisted dock height, or null (content height) when it is unset,
 * unparseable, or storage is missing or throws. */
export function readDockHeight(
  storage: MaybeStorage = defaultStorage()
): number | null {
  try {
    const v = Number(storage?.getItem(DOCK_HEIGHT_KEY) ?? '');
    return Number.isFinite(v) && v >= DOCK_MIN_HEIGHT ? Math.round(v) : null;
  } catch {
    return null;
  }
}

export function writeDockHeight(
  h: number | null,
  storage: MaybeStorage = defaultStorage()
): void {
  try {
    // '' (reset) reads back as null: content height
    storage?.setItem(DOCK_HEIGHT_KEY, h == null ? '' : String(Math.round(h)));
  } catch {
    // private mode / blocked storage: the height just is not remembered
  }
}

export interface PreferenceStoreOptions<T> {
  /** Read the initial/persisted value (used on first `get` and after `reset`). */
  read: () => T;
  /** Persist a value when `set(next, persist=true)` is called. */
  write: (value: T) => void;
  /** SSR snapshot for `getServerSnapshot`. */
  server: T;
  /** Whether a cross-tab `storage` event belongs to this store's key. */
  matchesEvent: (e: StorageEvent) => boolean;
  /** Snapshot value derived from a cross-tab `storage` event. */
  fromEvent: (e: StorageEvent) => T;
}

export interface PreferenceStore<T> {
  get: () => T;
  getServer: () => T;
  set: (next: T, persist?: boolean) => void;
  subscribe: (listener: () => void) => () => void;
  /** Drop the in-memory snapshot so the next `get` re-reads storage; notifies subscribers. */
  reset: () => void;
}

/**
 * Factory for a `useSyncExternalStore`-compatible preference store. Each
 * instance owns its own in-memory snapshot and listener set, so two instances
 * never share cached state or notify each other's subscribers. In-memory value
 * stays this tab's source of truth between writes (so writes still work with
 * blocked storage); storage seeds it and `storage` events keep tabs in step.
 */
export function createPreferenceStore<T>(options: PreferenceStoreOptions<T>): PreferenceStore<T> {
  let mem: T | undefined;
  let initialized = false;
  const listeners = new Set<() => void>();

  const notify = () => {
    for (const l of [...listeners]) l();
  };

  return {
    get: () => {
      if (!initialized) {
        mem = options.read();
        initialized = true;
      }
      return mem as T;
    },
    getServer: () => options.server,
    set: (next: T, persist = true) => {
      mem = next;
      initialized = true;
      if (persist) options.write(next);
      notify();
    },
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      const onStorage = (e: StorageEvent) => {
        if (!options.matchesEvent(e)) return;
        mem = options.fromEvent(e);
        initialized = true;
        listener();
      };
      if (typeof window !== 'undefined') window.addEventListener('storage', onStorage);
      return () => {
        listeners.delete(listener);
        if (typeof window !== 'undefined') window.removeEventListener('storage', onStorage);
      };
    },
    reset: () => {
      initialized = false;
      mem = undefined;
      notify();
    },
  };
}

const sidebarStore = createPreferenceStore<boolean>({
  read: () => readSidebarCollapsed(),
  write: (v) => writeSidebarCollapsed(v),
  server: false,
  matchesEvent: (e) => e.key === SIDEBAR_COLLAPSED_KEY,
  fromEvent: (e) => e.newValue === '1',
});

const dockStore = createPreferenceStore<number | null>({
  read: () => readDockHeight(),
  write: (v) => writeDockHeight(v),
  server: null,
  matchesEvent: (e) => e.key === DOCK_HEIGHT_KEY,
  fromEvent: () => readDockHeight(),
});

export function getSidebarCollapsed(): boolean {
  return sidebarStore.get();
}

/** SSR has no storage: render expanded, React swaps in the client value. */
export function getSidebarCollapsedServer(): boolean {
  return sidebarStore.getServer();
}

export function setSidebarCollapsed(next: boolean): void {
  sidebarStore.set(next);
}

export function subscribeSidebarCollapsed(listener: () => void): () => void {
  return sidebarStore.subscribe(listener);
}

export function getDockHeight(): number | null {
  return dockStore.get();
}

/** SSR has no storage: render at content height. */
export function getDockHeightServer(): number | null {
  return dockStore.getServer();
}

/** Set (and persist, unless `persist` is false: mid-drag) the height. */
export function setDockHeight(next: number | null, persist = true): void {
  dockStore.set(next, persist);
}

export function subscribeDockHeight(listener: () => void): () => void {
  return dockStore.subscribe(listener);
}

/**
 * Test isolation hook: clears the singleton in-memory caches so a test that
 * directly wrote `localStorage.setItem(...)` does not read a value cached by a
 * previous test, and notifies subscribers so mounted consumers re-read storage.
 */
export function resetPreferenceStoresForTests(): void {
  sidebarStore.reset();
  dockStore.reset();
}
