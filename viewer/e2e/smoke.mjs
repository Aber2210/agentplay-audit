#!/usr/bin/env node
/**
 * Real-browser end-to-end smoke for the bundled viewer.
 *
 * Three scenarios, all in headless Chromium via playwright-core:
 *
 *  1. Server mode — imports the synthetic demo maps into a throwaway
 *     AGENTPLAY_HOME and runs the real `agentplay view --no-build` server from
 *     the built viewer bundled into `python/src/agentplay/viewer`. Exercises
 *     the session list, map + timeline, keyboard replay, error seeking, detail
 *     tabs, theme toggle, file picker, and the sample/review round trip.
 *  2. Static hosting — serves `viewer/dist` without an API, so the viewer
 *     falls back to the bundled demo sessions; switches sessions and filters
 *     the list through the URL.
 *  3. Cross-origin `?server=` mode — the static viewer on one localhost origin
 *     talks to the real Python server on another (allowed via
 *     AGENTPLAY_DEV_ORIGINS), exercising CORS GET plus an OPTIONS-preflighted
 *     JSON POST.
 *
 * Fails on any console error/warning, page error, failed request or HTTP >= 400
 * (favicon excepted). Run after building the viewer:
 *
 *   pnpm run build && pnpm run e2e
 *
 * Needs Python with agentplay installed in `python/.venv` (override with
 * AGENTPLAY_PYTHON). The browser comes from CHROMIUM_PATH when set, otherwise
 * from Playwright's installed Chromium (`pnpm exec playwright-core install chromium`).
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '../..');
const DIST = path.join(ROOT, 'viewer/dist');
const DEMO_DIR = path.join(ROOT, 'viewer/public/demo');
const PYTHON =
  process.env.AGENTPLAY_PYTHON ??
  path.join(
    ROOT,
    'python',
    process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
  );
const SAMPLE_ID = 'local:claude-code:5f2c9a1e-7b44-4d0e-9c1a-demo00000001';
const SECOND_ID = 'local:codex:0199a3b2-demo-4f0c-8e55-000000000002';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
  '.txt': 'text/plain; charset=utf-8',
};

function preflight() {
  assert.ok(fs.existsSync(path.join(DIST, 'index.html')), 'viewer/dist is missing — run `pnpm run build` first');
  assert.ok(fs.existsSync(path.join(ROOT, 'python/src/agentplay/viewer/index.html')), 'bundled viewer is missing — copy viewer/dist into python/src/agentplay/viewer first');
  assert.ok(fs.existsSync(PYTHON), `python interpreter not found: ${PYTHON} (set AGENTPLAY_PYTHON)`);
}

function importDemoMaps(home) {
  const index = JSON.parse(fs.readFileSync(path.join(DEMO_DIR, 'index.json'), 'utf8'));
  for (const row of index.sessions) {
    const args = ['-m', 'agentplay', 'import', path.join(DEMO_DIR, row.file), '--title', row.sessionTitle];
    const res = spawnSync(PYTHON, args, {
      cwd: ROOT,
      env: { ...process.env, AGENTPLAY_HOME: home, NO_COLOR: '1', AGENTPLAY_NO_NETWORK: '1' },
      encoding: 'utf8',
    });
    assert.equal(res.status, 0, `import ${row.file} failed:\n${res.stderr || res.stdout}`);
  }
}

function startAgentplayView(home, extraEnv = {}) {
  const child = spawn(PYTHON, ['-m', 'agentplay', 'view', '--no-open', '--no-build', '--port', '0'], {
    cwd: ROOT,
    env: { ...process.env, AGENTPLAY_HOME: home, NO_COLOR: '1', AGENTPLAY_NO_NETWORK: '1', ...extraEnv },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '';
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fn(value);
    };
    const timer = setTimeout(
      () => finish(reject, new Error(`agentplay view did not print a URL within 30s:\n${output}`)),
      30_000
    );
    const onData = (chunk) => {
      output += chunk.toString();
      const match = /http:\/\/127\.0\.0\.1:\d+\//.exec(output);
      if (match) finish(resolve, { child, url: match[0], output: () => output });
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', onData);
    child.on('error', (err) => finish(reject, err));
    child.on('exit', (code) => finish(reject, new Error(`agentplay view exited (${code}):\n${output}`)));
  });
}

function startStaticServer() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url, 'http://x');
      // No API on a plain static host: the viewer's probe sees a non-JSON 200
      // and falls back to the bundled demo sessions on its own.
      if (url.pathname === '/api/status') {
        res.writeHead(200, { 'content-type': 'text/plain' }).end('static');
        return;
      }
      let pathname;
      try {
        pathname = decodeURIComponent(url.pathname);
      } catch {
        res.writeHead(400).end('bad url');
        return;
      }
      const root = path.resolve(DIST);
      let file = path.resolve(root, '.' + pathname);
      const inside = (p) => p === root || p.startsWith(root + path.sep);
      if (!inside(file)) {
        res.writeHead(404).end('not found');
        return;
      }
      if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
      if (!inside(file) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
        res.writeHead(404).end('not found');
        return;
      }
      res.writeHead(200, { 'content-type': MIME[path.extname(file)] ?? 'application/octet-stream' });
      fs.createReadStream(file).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => {
      resolve({ server, url: `http://127.0.0.1:${server.address().port}/` });
    });
  });
}

async function waitFor(check, label, timeout = 20_000) {
  const start = Date.now();
  for (;;) {
    if (await check()) return;
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${label}`);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function newCheckedPage(browser) {
  return browser
    .newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light', reducedMotion: 'reduce' })
    .then(async (context) => {
    const page = await context.newPage();
    const problems = [];
    page.on('console', (m) => {
      // A local network filter can inject its own script into the page; the
      // app's CSP blocks it and the resulting console error is not ours.
      if (m.type() === 'error' || m.type() === 'warning') {
        if (!m.text().includes('local.adguard.org')) problems.push(`console.${m.type()}: ${m.text()}`);
      }
    });
    page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
    page.on('requestfailed', (r) => problems.push(`requestfailed: ${r.url()} ${r.failure()?.errorText ?? ''}`));
    page.on('response', (r) => {
      if (r.status() >= 400 && !r.url().endsWith('/favicon.ico')) problems.push(`HTTP ${r.status()} ${r.url()}`);
    });
    return { context, page, problems };
  });
}

const headerText = (page) => page.locator('header').first().innerText();
const headingText = (page) => page.locator('h2').first().innerText();
const readoutText = (page) => page.locator('section[aria-label="Timeline"] span.tabular-nums').first().innerText();
const search = (page) => new URL(page.url()).search;

async function waitHeading(page, text) {
  try {
    await page.waitForFunction(
      (expected) => [...document.querySelectorAll('h2')].some((h) => h.textContent?.trim() === expected),
      text,
      { timeout: 20_000 }
    );
  } catch {
    const got = await page.locator('h2').allInnerTexts();
    throw new Error(`heading ${JSON.stringify(text)} not found; headings=${JSON.stringify(got)} url=${page.url()}`);
  }
}

async function waitBodyText(page, text) {
  await page.waitForFunction(
    (expected) => document.body.innerText.includes(expected),
    text,
    { timeout: 20_000 }
  );
}

async function waitHeader(page, text) {
  await waitFor(async () => (await headerText(page)).includes(text), `header to contain ${JSON.stringify(text)}`);
}

async function serverScenario(browser, url) {
  const { context, page, problems } = await newCheckedPage(browser);
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('nav[aria-label="Sessions with maps"]', { timeout: 20_000 });
    await waitHeader(page, 'Local sessions · 3 maps');
    await waitHeading(page, 'Demo: Add rate limiting to the orders API');
    const listText = await page.locator('nav[aria-label="Sessions with maps"]').innerText();
    assert.ok(listText.includes('Demo: Fix a flaky timezone test'), 'session list shows the second session');
    assert.ok(listText.includes('Demo: Update empty-cart copy'), 'session list shows the third session');

    // Open the first session: the sidebar switches from the list to the session card.
    await page.locator('button[aria-label^="Open Demo: Add rate limiting to the orders API"]').click();
    await page.waitForSelector('[role="tablist"][aria-label="Session sidebar"]', { timeout: 10_000 });
    await page.waitForSelector('#se-sidebar-panel button', { timeout: 10_000 });

    // Map, timeline dock and details panel all render for the selected session.
    await page.waitForSelector('svg[role="img"]', { timeout: 20_000 });
    await page.waitForSelector('section[aria-label="Timeline"] canvas', { timeout: 20_000 });
    await page.waitForSelector('[role="tablist"][aria-label="Session details"]', { timeout: 20_000 });
    await waitBodyText(page, 'Unique activity');

    // Keyboard replay: jump to the next error with `x`, then Space toggles play.
    const readout = page.locator('section[aria-label="Timeline"] span.tabular-nums').first();
    const before = await readoutText(page);
    assert.match(before, /\d+\/\d+ · \d{2}:\d{2}/);
    await page.locator('[role="region"][aria-label^="Session replay"]').focus();
    await page.keyboard.press('x');
    await waitFor(async () => (await readoutText(page)) !== before, 'next-error jump to move the playhead');
    await page.keyboard.press(' ');
    await page.waitForSelector('button[aria-label="Pause (Space)"]', { timeout: 10_000 });
    await page.keyboard.press(' ');
    await page.waitForSelector('button[aria-label="Play (Space)"]', { timeout: 10_000 });

    // Errors tab: jump back to the start, then a whole-session error row seeks.
    await page.locator('button[aria-label="Jump to start"]').click();
    await page.waitForFunction(() => {
      const el = document.querySelector('section[aria-label="Timeline"] span.tabular-nums');
      return !!el && /^1\/\d+/.test(el.textContent ?? '');
    });
    const atStart = await readoutText(page);
    await page.locator('[role="tablist"][aria-label="Session sidebar"] [role="tab"]', { hasText: 'Errors' }).click();
    const errorRow = page.locator('aside button[aria-label*="at event"]').first();
    await errorRow.waitFor({ timeout: 10_000 });
    await errorRow.click();
    await waitFor(async () => (await readoutText(page)) !== atStart, 'error row to seek');

    // Details tabs: Activity shows recent activity; Review shows the locked block.
    const details = page.locator('aside', { has: page.locator('[role="tablist"][aria-label="Session details"]') });
    await details.locator('[role="tab"]', { hasText: 'Activity' }).click();
    await waitFor(async () => (await details.innerText()).includes('Recent activity'), 'Activity tab');
    await details.locator('[role="tab"]', { hasText: 'Review' }).click();
    await waitFor(async () => (await details.innerText()).includes('Review comments'), 'Review tab');
    await details.locator('[role="tab"]', { hasText: 'Details' }).click();
    await waitFor(async () => (await details.innerText()).includes('Unique activity'), 'Details tab');

    // Theme toggle flips the document class and persists the choice.
    assert.ok(!(await page.evaluate(() => document.documentElement.classList.contains('dark'))));
    await page.locator('button[aria-label="Switch to dark theme"]').click();
    await page.waitForSelector('html.dark');
    assert.equal(await page.evaluate(() => localStorage.getItem('agentplay.theme')), 'dark');
    await page.locator('button[aria-label="Switch to light theme"]').click();
    await page.waitForFunction(() => !document.documentElement.classList.contains('dark'));

    // Open one map file from the picker, then go back to the server source.
    await page.locator('input[type="file"]').first().setInputFiles(path.join(DEMO_DIR, 'cursor-copy-tweak.json'));
    await waitHeader(page, 'Opened files · 1 map');
    await waitFor(
      () => new URLSearchParams(search(page)).get('session')?.startsWith('local:cursor') ?? false,
      'file session in the URL'
    );
    await page.waitForSelector('svg[role="img"]', { timeout: 20_000 });
    await page.locator('button', { hasText: 'Back to local sessions' }).click();
    await waitHeader(page, 'Local sessions · 3 maps');
    // The opened file has the cursor demo's session id, which is also in the
    // server list, so the view returns to that same session's row.
    await waitHeading(page, 'Demo: Update empty-cart copy');

    // Sample round trip: banner opens the demo sample on the Review tab, Hide
    // sample re-locks it, and the banner exits back to the local server.
    await page.locator('button', { hasText: 'See it on a sample PR' }).click();
    await waitFor(() => {
      const q = new URLSearchParams(search(page));
      return q.get('demo') === '1' && q.get('sample') === '1' && q.get('session') === SAMPLE_ID;
    }, 'sample query');
    await waitHeader(page, 'Demo sessions · 3 maps');
    await waitBodyText(page, 'Demo sessions. Run');
    await page.waitForSelector('button:has-text("Hide sample")', { timeout: 20_000 });
    await waitBodyText(page, '3 review comments on acme/api #142');
    await page.locator('button', { hasText: 'Hide sample' }).click();
    await page.waitForSelector('button:has-text("See sample")', { timeout: 10_000 });
    await waitFor(() => !new URLSearchParams(search(page)).has('sample'), 'sample param cleared');
    await page
      .getByRole('note', { name: 'About agentplay' })
      .getByRole('button', { name: 'Back to your sessions' })
      .click();
    await waitFor(() => !new URLSearchParams(search(page)).has('demo'), 'demo param cleared');
    await waitHeader(page, 'Local sessions · 3 maps');
    await waitHeading(page, 'Demo: Add rate limiting to the orders API');

    assert.deepEqual(problems, [], `server scenario console/network problems:\n${problems.join('\n')}`);
  } finally {
    await context.close();
  }
}

async function staticScenario(browser, url) {
  const { context, page, problems } = await newCheckedPage(browser);
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('nav[aria-label="Sessions with maps"]', { timeout: 20_000 });
    await waitHeader(page, 'Demo sessions · 3 maps');
    await waitHeading(page, 'Demo: Add rate limiting to the orders API');
    await waitBodyText(page, 'Demo sessions. Run');
    await page.waitForSelector('svg[role="img"]', { timeout: 20_000 });

    // Selecting another session updates the URL and the replayed map.
    const row = page
      .locator('nav[aria-label="Sessions with maps"] button')
      .filter({ hasText: 'Demo: Fix a flaky timezone test' })
      .first();
    await row.click();
    await waitFor(() => search(page).includes(SECOND_ID), 'second session in the URL');
    await waitHeading(page, 'Demo: Fix a flaky timezone test');
    await page.waitForSelector('svg[role="img"]', { timeout: 20_000 });

    // The search box filters the list and lands in the URL.
    await page.locator('input[aria-label="Filter sessions"]').fill('rate limiting');
    await waitFor(() => search(page).includes('sq=rate+limiting'), 'search param');
    await waitFor(
      async () => (await page.locator('nav[aria-label="Sessions with maps"] button').filter({ hasText: 'Demo: Fix a flaky timezone test' }).count()) === 0,
      'filtered list to hide the unrelated session'
    );

    assert.deepEqual(problems, [], `static scenario console/network problems:\n${problems.join('\n')}`);
  } finally {
    await context.close();
  }
}

async function crossOriginScenario(browser, staticUrl, serverOrigin) {
  const { context, page, problems } = await newCheckedPage(browser);
  try {
    await page.goto(`${staticUrl}?server=${encodeURIComponent(serverOrigin)}`, {
      waitUntil: 'domcontentloaded',
    });
    await page.waitForSelector('nav[aria-label="Sessions with maps"]', { timeout: 20_000 });
    await waitHeader(page, 'Local sessions · 3 maps');
    await waitHeading(page, 'Demo: Add rate limiting to the orders API');

    // The session map is fetched from the other localhost port; its response
    // must carry Access-Control-Allow-Origin for the browser to render it.
    await page.locator('button[aria-label^="Open Demo: Add rate limiting to the orders API"]').click();
    await page.waitForSelector('svg[role="img"]', { timeout: 20_000 });
    await waitFor(() => search(page).includes(SAMPLE_ID), 'cross-origin session in the URL');

    // A JSON POST is not a simple request: the browser sends OPTIONS first and
    // only proceeds when the server answers 204 with the CORS preflight headers.
    const post = await page.evaluate(async (base) => {
      const r = await fetch(`${base}/api/account`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ action: 'skip' }),
      });
      return { status: r.status, body: await r.json() };
    }, serverOrigin);
    assert.equal(post.status, 200);
    assert.equal(post.body.success, true);

    assert.deepEqual(problems, [], `cross-origin scenario console/network problems:\n${problems.join('\n')}`);
  } finally {
    await context.close();
  }
}

async function main() {
  preflight();
  const tmpRoot = process.env.AGENTPLAY_E2E_TMP ?? os.tmpdir();
  fs.mkdirSync(tmpRoot, { recursive: true });
  const home = fs.mkdtempSync(path.join(tmpRoot, 'agentplay-e2e-'));
  let server;
  let staticHost;
  let browser;
  try {
    importDemoMaps(home);
    staticHost = await startStaticServer();
    const staticOrigin = new URL(staticHost.url).origin;
    server = await startAgentplayView(home, { AGENTPLAY_DEV_ORIGINS: staticOrigin });
    const serverOrigin = new URL(server.url).origin;
    browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH || undefined,
      headless: true,
      args: ['--disable-extensions'],
    });

    console.log(`E2E server mode: ${server.url}`);
    await serverScenario(browser, server.url);

    console.log(`E2E static mode: ${staticHost.url}`);
    await staticScenario(browser, staticHost.url);

    console.log(`E2E cross-origin mode: viewer ${staticOrigin} -> server ${serverOrigin}`);
    await crossOriginScenario(browser, staticHost.url, serverOrigin);

    console.log('E2E smoke passed (server + static + cross-origin, zero console/page/network errors)');
  } finally {
    await browser?.close().catch(() => {});
    staticHost?.server.close();
    server?.child.kill();
    fs.rmSync(home, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error?.stack ?? String(error));
  process.exit(1);
});
