/**
 * Testable helpers for `smoke.mjs` (E2E visibility, server startup timeout-kill,
 * bounded process shutdown, HTTP server close and temp-home removal).
 * Kept side-effect free on import so `node --test` can unit-test them directly.
 */
import fs from 'node:fs';

/**
 * True when `text` appears in at least one genuinely visible element on the page.
 *
 * Stricter than `document.body.innerText` / Playwright's bare `isVisible()`:
 * those treat `aria-hidden="true"`, low-opacity and CSS-blurred preview containers
 * (`LockedBlock` locked preview uses `opacity-40 blur-[4px]` + `aria-hidden`) as
 * present, letting blurred wallpaper satisfy assertions. This rejects elements
 * with non-empty client rects under any ancestor (or itself) with:
 * - `aria-hidden="true"`,
 * - `display: none`, `visibility: hidden|collapse`,
 * - computed `opacity < 0.5`,
 * - computed `filter` containing `blur(`.
 */
export async function hasVisibleText(page, text) {
  return page.evaluate((expected) => {
    // Element visibility memoized once per evaluation (O(N) total, no O(N^2) ancestor walks).
    // Collect ONLY text nodes whose own parent chain is visible — a visible <section> parent
    // must never "vouch" for text inside a blurred aria-hidden child.
    const memo = new Map();
    const isVis = (node) => {
      if (!(node instanceof Element)) return true;
      if (memo.has(node)) return memo.get(node);
      const tag = node.tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT') {
        memo.set(node, false);
        return false;
      }
      let ownOk = true;
      if (node.getAttribute('aria-hidden') === 'true') ownOk = false;
      if (ownOk) {
        const cs = window.getComputedStyle(node);
        if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') ownOk = false;
        const op = Number.parseFloat(cs.opacity || '1');
        if (Number.isFinite(op) && op < 0.5) ownOk = false;
        if (cs.filter && cs.filter !== 'none' && cs.filter.includes('blur(')) ownOk = false;
      }
      const res = ownOk && isVis(node.parentElement);
      memo.set(node, res);
      return res;
    };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const parts = [];
    let n = walker.nextNode();
    while (n) {
      if (n.nodeValue && n.parentElement && isVis(n.parentElement)) {
        parts.push(n.nodeValue);
      }
      n = walker.nextNode();
    }
    const visible = parts.join('').replace(/\s+/g, ' ').trim();
    const needle = expected.replace(/\s+/g, ' ').trim();
    return needle !== '' && visible.includes(needle);
  }, text);
}

export async function waitForVisibleText(page, text, timeoutMs = 20_000) {
  const start = Date.now();
  for (;;) {
    if (await hasVisibleText(page, text)) return;
    if (Date.now() - start > timeoutMs) {
      throw new Error(`timed out waiting for visible text ${JSON.stringify(text)} (url=${page.url()})`);
    }
    await new Promise((r) => setTimeout(r, 50));
  }
}

/** Pure URL predicate for the banner's sample-PR jump contract. */
export function matchesSampleReviewUrl(urlString, sampleSessionId) {
  const q = new URL(urlString).searchParams;
  return (
    q.get('demo') === '1' &&
    q.get('sample') === '1' &&
    q.get('session') === sampleSessionId &&
    q.get('panel') === 'review'
  );
}

async function waitExitBounded(child, ms) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  await new Promise((resolve) => {
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      child.removeListener('exit', onExit);
      resolve();
    };
    const onExit = () => done();
    const timer = setTimeout(done, ms);
    child.on('exit', onExit);
    // Re-check after attaching listener in case exit raced the initial check.
    if (child.exitCode !== null || child.signalCode !== null) done();
  });
}

/**
 * Wait for `child` to print a URL matching `pattern` on stdout/stderr.
 * - Resolves `{ url, output }` on match WITHOUT killing the child.
 * - On timeout kills the child (`SIGKILL`), awaits exit (bounded 3s) and rejects.
 * - On early `exit` rejects (process is already gone); on `error` kills and rejects.
 */
export function waitForServerUrl(
  child,
  { timeoutMs = 30_000, pattern = /http:\/\/127\.0\.0\.1:\d+\//, label = 'agentplay view' } = {}
) {
  return new Promise((resolve, reject) => {
    let settled = false;
    let output = '';
    let timer = null;

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      child.stdout?.removeListener('data', onData);
      child.stderr?.removeListener('data', onData);
      child.removeListener('error', onError);
      child.removeListener('exit', onExit);
    };
    const killHard = () => {
      try {
        child.kill('SIGKILL');
      } catch {
        // already dead
      }
    };
    const onData = (chunk) => {
      if (settled) return;
      output += chunk.toString();
      const match = pattern.exec(output);
      if (match) {
        settled = true;
        cleanup();
        resolve({ url: match[0], output: () => output });
      }
    };
    const onError = (err) => {
      if (settled) return;
      settled = true;
      cleanup();
      killHard();
      void waitExitBounded(child, 1_000).then(() =>
        reject(new Error(`${label} spawn error: ${err?.message ?? err}\n${output}`))
      );
    };
    const onExit = (code) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error(`${label} exited (${code}) before printing a URL:\n${output}`));
    };
    const onTimeout = () => {
      if (settled) return;
      settled = true;
      cleanup();
      killHard();
      void waitExitBounded(child, 3_000).then(() =>
        reject(new Error(`${label} did not print a URL within ${timeoutMs}ms (killed child):\n${output}`))
      );
    };

    timer = setTimeout(onTimeout, timeoutMs);
    child.stdout?.on('data', onData);
    child.stderr?.on('data', onData);
    child.on('error', onError);
    child.on('exit', onExit);
  });
}

/** Bounded, never-throwing shutdown: SIGTERM -> bounded wait -> SIGKILL -> bounded wait. */
export async function stopChildProcess(child, { timeoutMs = 5_000 } = {}) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  try {
    child.kill('SIGTERM');
  } catch {
    // already gone
  }
  await waitExitBounded(child, timeoutMs);
  if (child.exitCode === null && child.signalCode === null) {
    try {
      child.kill('SIGKILL');
    } catch {
      // ignore
    }
    await waitExitBounded(child, 2_000);
  }
}

/** Close an `http.Server` and await its callback without hanging on idle keep-alive sockets. */
export async function closeServer(server, { timeoutMs = 5_000 } = {}) {
  if (!server) return;
  await new Promise((resolve) => {
    const timer = setTimeout(resolve, timeoutMs);
    const done = () => {
      clearTimeout(timer);
      resolve();
    };
    try {
      server.close(done);
      server.closeAllConnections?.();
    } catch {
      done();
    }
  });
}

/** Remove a temporary E2E home directory with Windows-friendly retries. */
export function cleanupTempHome(home) {
  if (!home) return;
  fs.rmSync(home, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
}
