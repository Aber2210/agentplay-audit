import { useCallback, useEffect, useState } from 'react';

export type Theme = 'light' | 'dark';

declare global {
  interface Window {
    /** Optional pre-paint inline-script bridge in `index.html`. Module functions
     * below apply theme changes directly, so tests/pages without `index.html`'s
     * inline script do not need to mock this global. */
    __agentplayApplyTheme?: () => void;
  }
}

const KEY = 'agentplay.theme';

const current = (): Theme =>
  document.documentElement.classList.contains('dark') ? 'dark' : 'light';

/**
 * Module-level theme application on the document element: toggles `dark` class
 * and keeps `data-theme` in sync (matching `index.html`'s pre-paint script).
 * Deterministic on its own — never requires `window.__agentplayApplyTheme`.
 */
export function applyThemePreference(next: Theme, doc: Document = document): Theme {
  doc.documentElement.classList.toggle('dark', next === 'dark');
  doc.documentElement.dataset.theme = next;
  return next;
}

/** URL helper: returns `href` with `?theme=` removed (other params/hash kept). */
export function clearThemeParamFromUrl(href: string): string {
  const url = new URL(href);
  if (!url.searchParams.has('theme')) return href;
  url.searchParams.delete('theme');
  return url.href;
}

/** The resolved theme plus a toggle that pins the other one. The pin lives
 * in localStorage (a per-viewer convenience; every access is guarded). */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(current);
  useEffect(() => {
    const obs = new MutationObserver(() => setTheme(current()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => obs.disconnect();
  }, []);
  const toggle = useCallback(() => {
    const next: Theme = current() === 'dark' ? 'light' : 'dark';
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // storage blocked: the toggle still applies for this page view
    }
    const cleared = clearThemeParamFromUrl(window.location.href);
    if (cleared !== window.location.href) {
      window.history.replaceState(window.history.state, '', cleared);
    }
    // Authoritative module-level apply works with or without the inline-script
    // bridge; notify the bridge afterwards (optional) so its OS media listener
    // and state stay in step when index.html's script is loaded.
    applyThemePreference(next);
    window.__agentplayApplyTheme?.();
  }, []);
  return { theme, toggle };
}
