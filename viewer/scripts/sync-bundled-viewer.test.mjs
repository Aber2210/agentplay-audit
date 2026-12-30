import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {
  assertBundlesInSync,
  listRelativeFiles,
  syncBundledViewer,
} from './sync-bundled-viewer.mjs';

function makeTempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'agentplay-sync-test-'));
  t.after(() => {
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 });
  });
  return dir;
}

test('syncBundledViewer creates missing parent chain and produces byte-identical bundle', (t) => {
  const tmp = makeTempDir(t);
  const distDir = path.join(tmp, 'dist');
  fs.mkdirSync(path.join(distDir, 'assets'), { recursive: true });
  fs.writeFileSync(path.join(distDir, 'index.html'), '<html><script src="./assets/a.js"></script></html>');
  fs.writeFileSync(path.join(distDir, 'assets', 'a.js'), 'console.log(1);');
  fs.writeFileSync(path.join(distDir, 'THIRD_PARTY_LICENSES.txt'), 'licenses');

  const targetDir = path.join(tmp, 'pkg', 'agentplay', 'viewer'); // parent chain does not exist yet
  const res = syncBundledViewer({ distDir, targetDir });
  assert.equal(res.files, 3);
  assertBundlesInSync(distDir, targetDir);
  assert.equal(fs.readFileSync(path.join(targetDir, 'assets', 'a.js'), 'utf8'), 'console.log(1);');
  assert.deepEqual(listRelativeFiles(targetDir), ['THIRD_PARTY_LICENSES.txt', 'assets/a.js', 'index.html']);
});

test('assertBundlesInSync catches stale bytes and removed/added files; re-sync replaces cleanly', (t) => {
  const tmp = makeTempDir(t);
  const distDir = path.join(tmp, 'dist');
  fs.mkdirSync(path.join(distDir, 'assets'), { recursive: true });
  fs.writeFileSync(path.join(distDir, 'index.html'), 'index-v1');
  fs.writeFileSync(path.join(distDir, 'assets', 'old.js'), 'old');
  const targetDir = path.join(tmp, 'bundled');
  syncBundledViewer({ distDir, targetDir });

  // Stale bundle bytes in target must be caught.
  fs.writeFileSync(path.join(targetDir, 'assets', 'old.js'), 'tampered');
  assert.throws(() => assertBundlesInSync(distDir, targetDir), /assets\/old\.js/);

  // Change dist content and delete a dist file; target re-sync must not retain deleted files.
  fs.rmSync(path.join(distDir, 'assets', 'old.js'));
  fs.writeFileSync(path.join(distDir, 'assets', 'new.js'), 'new');
  assert.throws(() => assertBundlesInSync(distDir, targetDir), /file set differs|differs from/);

  syncBundledViewer({ distDir, targetDir });
  assertBundlesInSync(distDir, targetDir);
  assert.equal(fs.existsSync(path.join(targetDir, 'assets', 'old.js')), false);
});

test('preflight helpers fail clearly when dist or bundled index is missing', (t) => {
  const tmp = makeTempDir(t);
  const distDir = path.join(tmp, 'dist-empty');
  fs.mkdirSync(distDir, { recursive: true });
  assert.throws(() => syncBundledViewer({ distDir, targetDir: path.join(tmp, 't') }), /viewer\/dist is missing/);

  fs.writeFileSync(path.join(distDir, 'index.html'), 'ok');
  assert.throws(() => assertBundlesInSync(distDir, path.join(tmp, 'missing-bundle')), /index.html is missing/);
});
