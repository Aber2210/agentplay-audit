/**
 * Browser persistence stores for explorer chrome (sidebar collapsed state and
 * timeline dock height), backed by `localStorage` and `storage` events for
 * `useSyncExternalStore`. Lives in `lib/` so pure `core/` modules never touch
 * `window` or module-level mutable storage singletons.
 */
import { DOCK_MIN_HEIGHT } from '@/core/sessionLayout';

export const SIDEBAR_COLLAPSED_KEY = 'session-explorer:sidebar-collapsed';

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

/*
 * `useSyncExternalStore` source for the collapsed state, so the first client
 * render reads it directly instead of flashing the expanded sidebar from a
 * mount-time effect. The in-memory value is this tab's source of truth (so
 * collapsing still works with storage blocked); storage seeds and persists
 * it, and `storage` events keep other tabs in step.
 */
let collapsedMem: boolean | null = null;
const collapsedListeners = new Set<() => void>();

export function getSidebarCollapsed(): boolean {
  if (collapsedMem === null) collapsedMem = readSidebarCollapsed();
  return collapsedMem;
}

/** SSR has no storage: render expanded, React swaps in the client value. */
export function getSidebarCollapsedServer(): boolean {
  return false;
}

export function setSidebarCollapsed(next: boolean): void {
  collapsedMem = next;
  writeSidebarCollapsed(next);
  collapsedListeners.forEach((l) => l());
}

export function subscribeSidebarCollapsed(listener: () => void): () => void {
  collapsedListeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key !== SIDEBAR_COLLAPSED_KEY) return;
    collapsedMem = e.newValue === '1';
    listener();
  };
  if (typeof window !== 'undefined')
    window.addEventListener('storage', onStorage);
  return () => {
    collapsedListeners.delete(listener);
    if (typeof window !== 'undefined')
      window.removeEventListener('storage', onStorage);
  };
}

export const DOCK_HEIGHT_KEY = 'session-explorer:timeline-height';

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

/* `useSyncExternalStore` source for the dock height, like the sidebar's
 * collapsed state: memory is this tab's truth, storage seeds and persists
 * it, and `storage` events keep other tabs in step. */
let dockMem: number | null | undefined;
const dockListeners = new Set<() => void>();

export function getDockHeight(): number | null {
  if (dockMem === undefined) dockMem = readDockHeight();
  return dockMem;
}

/** SSR has no storage: render at content height. */
export function getDockHeightServer(): number | null {
  return null;
}

/** Set (and persist, unless `persist` is false: mid-drag) the height. */
export function setDockHeight(next: number | null, persist = true): void {
  dockMem = next;
  if (persist) writeDockHeight(next);
  dockListeners.forEach((l) => l());
}

export function subscribeDockHeight(listener: () => void): () => void {
  dockListeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key !== DOCK_HEIGHT_KEY) return;
    dockMem = readDockHeight();
    listener();
  };
  if (typeof window !== 'undefined')
    window.addEventListener('storage', onStorage);
  return () => {
    dockListeners.delete(listener);
    if (typeof window !== 'undefined')
      window.removeEventListener('storage', onStorage);
  };
}
