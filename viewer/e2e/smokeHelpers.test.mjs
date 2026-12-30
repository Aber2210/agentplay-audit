import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { chromium } from 'playwright-core';
import {
  cleanupTempHome,
  closeServer,
  hasVisibleText,
  matchesSampleReviewUrl,
  stopChildProcess,
  waitForServerUrl,
} from './smokeHelpers.mjs';

test('matchesSampleReviewUrl requires demo=1, sample=1, session and panel=review', () => {
  const sid = 'local:claude-code:sample-1';
  const good = `http://127.0.0.1:5000/?demo=1&sample=1&session=${encodeURIComponent(sid)}&panel=review`;
  assert.equal(matchesSampleReviewUrl(good, sid), true);
  for (const bad of [
    good.replace('demo=1', 'demo=0'),
    good.replace('sample=1', 'sample=0'),
    good.replace('panel=review', 'panel=task'),
    good.replace('&panel=review', ''),
    good.replace('session=', 'other='),
  ]) {
    assert.equal(matchesSampleReviewUrl(bad, sid), false, bad);
  }
});

test('hasVisibleText rejects aria-hidden/opacity/blur/display:none text and accepts visible text (real Chromium offline)', async (t) => {
  let browser;
  try {
    browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH || undefined,
      headless: true,
      args: ['--disable-extensions'],
    });
  } catch (err) {
    if (process.env.REQUIRE_E2E_BROWSER === '1') throw err;
    t.skip(`Chromium not available for helper browser test: ${err?.message ?? err}`);
    return;
  }
  t.after(async () => {
    await browser?.close().catch(() => {});
  });
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.setContent(`
    <html><body>
      <section>
        <p>visible section heading</p>
        <div aria-hidden="true" style="position:absolute;opacity:0.4;filter:blur(4px)">blurred aria-hidden secret</div>
      </section>
      <div style="opacity:0.4;filter:blur(4px)">blurred without aria-hidden secret</div>
      <div style="display:none">display none secret</div>
      <div style="opacity:0">zero opacity secret</div>
      <p>plainly visible paragraph text</p>
      <p><span>3</span> review comments on <b>acme</b>/api #142</p>
    </body></html>
  `);
  assert.equal(await hasVisibleText(page, 'blurred aria-hidden secret'), false);
  assert.equal(await hasVisibleText(page, 'blurred without aria-hidden secret'), false);
  assert.equal(await hasVisibleText(page, 'display none secret'), false);
  assert.equal(await hasVisibleText(page, 'zero opacity secret'), false);
  assert.equal(await hasVisibleText(page, 'visible section heading'), true);
  assert.equal(await hasVisibleText(page, 'plainly visible paragraph text'), true);
  // JSX-interpolation-like adjacent/split text nodes across inline elements still match:
  assert.equal(await hasVisibleText(page, '3 review comments on acme/api #142'), true);
});

test('waitForServerUrl kills child on injected timeout before rejecting (no orphan process)', async () => {
  const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], {
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const start = Date.now();
  await assert.rejects(
    waitForServerUrl(child, { timeoutMs: 300, label: 'test-no-url-server' }),
    /did not print a URL within 300ms/
  );
  const elapsed = Date.now() - start;
  assert.ok(elapsed < 5_000, `timeout cleanup took too long: ${elapsed}ms`);
  assert.ok(
    child.exitCode !== null || child.signalCode !== null,
    `child must already have exited when waitForServerUrl rejects (exitCode=${child.exitCode}, signal=${child.signalCode})`
  );
});

test('waitForServerUrl resolves on URL match without killing child; stopChildProcess terminates it cleanly', async () => {
  const child = spawn(
    process.execPath,
    ['-e', "setTimeout(() => { console.log('listening http://127.0.0.1:45999/'); setInterval(() => {}, 1000); }, 40)"],
    { stdio: ['ignore', 'pipe', 'pipe'] }
  );
  try {
    const info = await waitForServerUrl(child, { timeoutMs: 10_000, label: 'test-print-url' });
    assert.equal(info.url, 'http://127.0.0.1:45999/');
    assert.equal(child.exitCode, null, 'child must still be alive after successful startup');
    await stopChildProcess(child, { timeoutMs: 5_000 });
    assert.ok(child.exitCode !== null || child.signalCode !== null);
    // Idempotent on already-exited child:
    await stopChildProcess(child);
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      child.kill('SIGKILL');
      await once(child, 'exit');
    }
  }
});

test('cleanupTempHome removes nested tree completely', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentplay-cleanup-test-'));
  fs.mkdirSync(path.join(dir, 'maps'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'index.json'), '{"version":1}');
  fs.writeFileSync(path.join(dir, 'maps', 'a.json'), '{}');
  cleanupTempHome(dir);
  assert.equal(fs.existsSync(dir), false);
});

test('closeServer resolves even with open keep-alive connections', async () => {
  const http = await import('node:http');
  const server = http.createServer((req, res) => res.end('ok'));
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  await closeServer(server, { timeoutMs: 2_000 });
  assert.equal(server.listening, false);
});
