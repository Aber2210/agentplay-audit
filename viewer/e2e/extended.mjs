#!/usr/bin/env node
/**
 * Extended real-browser E2E checks (headless Chromium via playwright-core).
 *
 * Complements smoke.mjs by exercising:
 *  1. Off-page deep links (`?session=` beyond the first 50 list rows) resolving
 *     the exact map doc and never rewriting the URL; unknown ids showing
 *     `Map not available` without swapping sessions.
 *  2. `?at=` deep links staying in the URL and tracking playhead steps.
 *  3. Loading and playing a 20,000-event map while sampling requestAnimationFrame
 *     frame intervals for 4 seconds (main-thread responsiveness).
 *  4. Review blind-edit list expansion and seeking from a row click.
 *
 * Prerequisite: build and sync the viewer bundle first (`pnpm run build:bundled`).
 * Runs on Windows, macOS and Linux with Python from `python/.venv` (or AGENTPLAY_PYTHON)
 * and Chromium from `CHROMIUM_PATH` (or Playwright's installed Chromium).
 * Temporary data and processes are always cleaned up.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { stopChildProcess } from './smokeHelpers.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '../..');
const PYTHON =
  process.env.AGENTPLAY_PYTHON ??
  path.join(ROOT, 'python', process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const FIXTURE_SCRIPT = path.join(ROOT, 'scripts', 'build_browser_fixtures.py');
const TMP_ROOT = process.env.AGENTPLAY_E2E_TMP ?? os.tmpdir();
const WORK = fs.mkdtempSync(path.join(TMP_ROOT, 'agentplay-ext-'));
const SUBPROC_TMP = path.join(WORK, 'subproc-tmp');

function extractLoopbackUrl(text) {
  const marker = 'http://127.0.0.1:';
  const idx = text.indexOf(marker);
  if (idx < 0) return null;
  let end = idx + marker.length;
  while (end < text.length && text[end] >= '0' && text[end] <= '9') end++;
  return text[end] === '/' ? text.slice(idx, end + 1) : null;
}

async function main() {
  assert.ok(fs.existsSync(PYTHON), `python interpreter not found: ${PYTHON}`);
  fs.mkdirSync(SUBPROC_TMP, { recursive: true });

  const built = spawnSync(PYTHON, [FIXTURE_SCRIPT, '--out', WORK], {
    cwd: ROOT,
    encoding: 'utf8',
    stdin: 'ignore',
    timeout: 120_000,
    env: {
      ...process.env,
      PYTHONPATH: path.join(ROOT, 'python', 'src'),
      PYTHONDONTWRITEBYTECODE: '1',
      PYTHONIOENCODING: 'utf-8',
      AGENTPLAY_NO_NETWORK: '1',
    },
  });
  if (built.status !== 0) {
    throw new Error(`fixture builder failed rc=${built.status}:\n${built.stderr}\n${built.stdout}`);
  }
  const meta = JSON.parse(fs.readFileSync(path.join(WORK, 'meta.json'), 'utf8'));

  const child = spawn(PYTHON, ['-m', 'agentplay', 'view', '--no-build', '--no-open', '--port', '0'], {
    cwd: path.join(ROOT, 'python'),
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env,
      PYTHONPATH: path.join(ROOT, 'python', 'src'),
      PYTHONIOENCODING: 'utf-8',
      PYTHONUNBUFFERED: '1',
      PYTHONDONTWRITEBYTECODE: '1',
      AGENTPLAY_NO_NETWORK: '1',
      AGENTPLAY_HOME: meta.storeBase,
      AGENTPLAY_CLAUDE_HOMES: meta.claudeDir,
      TEMP: SUBPROC_TMP,
      TMP: SUBPROC_TMP,
    },
  });
  child.stdout.setEncoding('utf8');
  child.stderr.setEncoding('utf8');
  let errBuf = '';
  child.stderr.on('data', (d) => { errBuf += d; });

  const urlPromise = new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) { settled = true; reject(new Error(`timed out waiting for Viewer URL: ${errBuf}`)); }
    }, 30_000);
    child.stdout.on('data', (chunk) => {
      const found = extractLoopbackUrl(chunk);
      if (found && !settled) {
        settled = true;
        clearTimeout(timer);
        resolve(found);
      }
    });
    child.on('exit', (code) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error(`agentplay exited early rc=${code}: ${errBuf}`));
      }
    });
  });

  let browser = null;
  const errors = [];
  try {
    const baseUrl = await urlPromise;

    const page50Resp = await fetch(baseUrl + 'api/sessions?pageSize=50', { signal: AbortSignal.timeout(15_000) });
    const page50 = await page50Resp.json();
    const first50Ids = page50.sessions.map((s) => s.sessionId);
    assert.equal(first50Ids.length, 50);
    assert.ok(!first50Ids.includes(meta.targetSid), 'target session must not be on the first page of 50');

    browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH || undefined,
      headless: true,
      args: ['--disable-extensions'],
    });
    const context = await browser.newContext();
    const attachErrors = (page) => {
      page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
      page.on('console', (m) => {
        if (m.type() === 'error' && !m.text().includes('adguard')) errors.push('console.error: ' + m.text());
      });
    };

    // 1. Deep links beyond page 1 and unknown ids.
    const page1 = await context.newPage();
    attachErrors(page1);
    const mapDocIds = new Set();
    page1.on('response', (r) => {
      try {
        const u = new URL(r.url());
        if (u.pathname === '/api/map-doc' && r.status() === 200) mapDocIds.add(u.searchParams.get('id'));
      } catch {}
    });
    await page1.goto(baseUrl + '?session=' + encodeURIComponent(meta.targetSid), { waitUntil: 'domcontentloaded' });
    await page1.waitForSelector('svg[role="img"]', { timeout: 30_000 });
    await page1.waitForFunction(() => (document.body?.innerText || '').length > 50);
    assert.equal(new URL(page1.url()).searchParams.get('session'), meta.targetSid);
    assert.ok(mapDocIds.has(meta.targetSid), 'expected exact map-doc fetch for off-page target');

    const page2 = await context.newPage();
    attachErrors(page2);
    await page2.goto(baseUrl + '?session=nonexistent-deep-link-999', { waitUntil: 'domcontentloaded' });
    await page2.waitForFunction(
      () => (document.body?.innerText || '').includes('Map not available'),
      null,
      { timeout: 30_000 },
    );
    assert.equal(new URL(page2.url()).searchParams.get('session'), 'nonexistent-deep-link-999');

    // 2. `?at=` deep link persistence and playhead -> URL sync.
    const docResp = await fetch(baseUrl + 'api/map-doc?id=' + encodeURIComponent(meta.targetSid), {
      signal: AbortSignal.timeout(15_000),
    });
    const targetDoc = await docResp.json();
    assert.ok(targetDoc.events.length >= 5, 'target map needs at least 5 events');
    const atInitial = Number(targetDoc.events[2].seq);
    const expectedAfterStep = Number(targetDoc.events[3].seq);
    await page1.goto(baseUrl + '?session=' + encodeURIComponent(meta.targetSid) + '&at=' + atInitial, {
      waitUntil: 'domcontentloaded',
    });
    await page1.waitForSelector('svg[role="img"]', { timeout: 30_000 });
    await page1.waitForFunction(
      (expected) => new URL(window.location.href).searchParams.get('at') === String(expected),
      atInitial,
      { timeout: 15_000 },
    );
    await page1.locator('[role="region"][aria-label^="Session replay"]').focus();
    await page1.keyboard.press('ArrowRight');
    await page1.waitForFunction(
      (expected) => new URL(window.location.href).searchParams.get('at') === String(expected),
      expectedAfterStep,
      { timeout: 15_000 },
    );
    await page1.waitForTimeout(400);
    assert.equal(new URL(page1.url()).searchParams.get('at'), String(expectedAfterStep));

    // 3. 20k long-map load and playback frame sampling.
    const page3 = await context.newPage();
    attachErrors(page3);
    const tGoto = Date.now();
    await page3.goto(baseUrl + '?session=' + encodeURIComponent(meta.bigId), { waitUntil: 'domcontentloaded' });
    await page3.waitForSelector('svg[role="img"]', { timeout: 45_000 });
    const timeToMapSvgMs = Date.now() - tGoto;

    await page3.locator('[role="region"][aria-label^="Session replay"]').focus();
    await page3.keyboard.press('Space');
    const frameStats = await page3.evaluate(() => new Promise((resolve) => {
      const deltas = [];
      let last = null;
      const start = performance.now();
      function step(now) {
        if (last !== null) deltas.push(now - last);
        last = now;
        if (now - start < 4000) {
          requestAnimationFrame(step);
        } else {
          deltas.sort((a, b) => a - b);
          const sum = deltas.reduce((a, b) => a + b, 0);
          const pct = (q) => (deltas.length ? deltas[Math.min(deltas.length - 1, Math.floor(deltas.length * q))] : 0);
          resolve({
            frames: deltas.length,
            durationMs: Math.round(now - start),
            meanMs: deltas.length ? +(sum / deltas.length).toFixed(2) : 0,
            p50Ms: +pct(0.5).toFixed(2),
            p95Ms: +pct(0.95).toFixed(2),
            maxMs: deltas.length ? +deltas[deltas.length - 1].toFixed(2) : 0,
          });
        }
      }
      requestAnimationFrame(step);
    }));
    await page3.keyboard.press('Space');
    assert.ok(frameStats.frames >= 20, 'too few rAF frames during playback: ' + JSON.stringify(frameStats));
    assert.ok(frameStats.maxMs < 3000, 'main thread freeze >3s during 20k playback: ' + JSON.stringify(frameStats));

    // 4. Blind-edit list expansion and seek.
    await page3.goto(baseUrl + '?session=' + encodeURIComponent(meta.bigId) + '&stab=insights&at=0', {
      waitUntil: 'domcontentloaded',
    });
    await page3.waitForSelector('svg[role="img"]', { timeout: 45_000 });
    await page3.waitForSelector('button[aria-controls="review-blind-edits"]', { state: 'attached', timeout: 30_000 });
    await page3.evaluate(() => {
      const btn = document.querySelector('button[aria-controls="review-blind-edits"]');
      if (btn && btn.getAttribute('aria-expanded') !== 'true') btn.click();
    });
    await page3.waitForSelector('#review-blind-edits', { state: 'attached', timeout: 10_000 });
    const blindButtons = await page3.evaluate(() => {
      const el = document.getElementById('review-blind-edits');
      return el ? el.querySelectorAll('button').length : 0;
    });
    assert.ok(blindButtons > 0, 'blind-edit list must contain clickable rows');

    const beforeAt = new URL(page3.url()).searchParams.get('at');
    await page3.evaluate(() => {
      const el = document.getElementById('review-blind-edits');
      const buttons = el ? Array.from(el.querySelectorAll('button')) : [];
      const target = buttons.length > 1 ? buttons[1] : buttons[0];
      if (target) target.click();
    });
    await page3.waitForFunction((prev) => {
      const cur = new URL(window.location.href).searchParams.get('at');
      return cur !== null && cur !== prev;
    }, beforeAt, { timeout: 10_000 });
    const afterAt = new URL(page3.url()).searchParams.get('at');

    assert.deepEqual(errors, [], 'unexpected console/page errors: ' + JSON.stringify(errors));
    const report = {
      ok: true,
      offPageDeepLink: { targetOutsideFirst50: true, exactMapDocFetched: true, urlSessionUnchanged: true },
      unknownDeepLink: { showsMapNotAvailable: true, urlSessionUnchanged: true },
      atSync: { initialAt: String(atInitial), afterArrowRightAt: afterAtOnPage(page1), expectedAfterStep: String(expectedAfterStep) },
      longMap20k: { timeToMapSvgMs, playbackRaf4s: frameStats },
      blindList: { rowButtons: blindButtons, beforeAt, afterAt },
      nonExemptErrors: errors,
    };
    console.log(`[extended-e2e] PASS: off-page deep link, unknown Not found, at URL sync, 20k playback (${frameStats.frames} rAF frames), blind-edit list`);
    console.log('[extended-e2e] metrics: ' + JSON.stringify(report));
  } finally {
    if (browser) await browser.close().catch(() => {});
    await stopChildProcess(child, { timeoutMs: 5000 });
  }
}

function afterAtOnPage(page) {
  return new URL(page.url()).searchParams.get('at');
}

main()
  .catch((err) => {
    console.error('[extended-e2e] FAILED:', err && err.stack ? err.stack : String(err));
    process.exitCode = 1;
  })
  .finally(() => {
    try {
      fs.rmSync(WORK, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
    } catch {
      // best-effort cleanup of synthetic temp dir
    }
  });
