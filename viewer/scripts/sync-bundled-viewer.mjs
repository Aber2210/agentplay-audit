#!/usr/bin/env node
/**
 * Cross-platform sync of `viewer/dist` into `python/src/agentplay/viewer`
 * (the viewer copy bundled into the Python package and served by `agentplay view`).
 *
 * Replaces the POSIX-only `rm -rf ... && cp -r ...` step in Makefile with Node's
 * `fs.rmSync`/`fs.cpSync` so `pnpm run build:bundled` and `pnpm run e2e` work on
 * Windows, macOS and Linux. Exports helpers used by `smoke.mjs` preflight (which
 * refuses to run a stale bundle that differs byte-for-byte from `dist`).
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const VIEWER_DIR = path.resolve(HERE, '..');
const REPO_ROOT = path.resolve(VIEWER_DIR, '..');
const DEFAULT_DIST = path.join(VIEWER_DIR, 'dist');
const DEFAULT_TARGET = path.join(REPO_ROOT, 'python', 'src', 'agentplay', 'viewer');

/** Sorted POSIX-style relative paths of every file under `dir` (empty if missing). */
export function listRelativeFiles(dir) {
  if (!fs.existsSync(dir)) return [];
  const out = [];
  const walk = (sub) => {
    for (const ent of fs.readdirSync(sub, { withFileTypes: true })) {
      const full = path.join(sub, ent.name);
      if (ent.isDirectory()) walk(full);
      else if (ent.isFile()) out.push(path.relative(dir, full).split(path.sep).join('/'));
    }
  };
  walk(dir);
  return out.sort();
}

/**
 * Assert that `targetDir` contains the exact same set of files and identical
 * bytes as `distDir` (no missing, extra or stale files). Throws a descriptive
 * error naming the first mismatching relative file.
 */
export function assertBundlesInSync(distDir = DEFAULT_DIST, targetDir = DEFAULT_TARGET) {
  assert.ok(
    fs.existsSync(path.join(distDir, 'index.html')),
    `viewer/dist/index.html is missing (${distDir}) — build the viewer first (e.g. \`pnpm run build:bundled\` in viewer/)`
  );
  assert.ok(
    fs.existsSync(path.join(targetDir, 'index.html')),
    `bundled viewer index.html is missing (${targetDir}) — run \`pnpm run build:bundled\` in viewer/ or \`node scripts/sync-bundled-viewer.mjs\``
  );
  const aFiles = listRelativeFiles(distDir);
  const bFiles = listRelativeFiles(targetDir);
  if (JSON.stringify(aFiles) !== JSON.stringify(bFiles)) {
    const onlyA = aFiles.filter((f) => !bFiles.includes(f));
    const onlyB = bFiles.filter((f) => !aFiles.includes(f));
    throw new Error(
      `bundled viewer file set differs from viewer/dist (only in dist: ${onlyA.join(', ') || 'none'}; only in bundled: ${onlyB.join(', ') || 'none'}) — run build:bundled`
    );
  }
  for (const rel of aFiles) {
    const a = fs.readFileSync(path.join(distDir, ...rel.split('/')));
    const b = fs.readFileSync(path.join(targetDir, ...rel.split('/')));
    if (!a.equals(b)) {
      throw new Error(`bundled viewer differs from viewer/dist at ${rel} — run \`pnpm run build:bundled\` (stale bundle)`);
    }
  }
  return aFiles.length;
}

/** Replace `targetDir` atomically-in-effect with a fresh copy of `distDir` and verify byte parity. */
export function syncBundledViewer({ distDir = DEFAULT_DIST, targetDir = DEFAULT_TARGET } = {}) {
  assert.ok(
    fs.existsSync(path.join(distDir, 'index.html')),
    `viewer/dist is missing (${distDir}) — run \`pnpm run build\` or \`pnpm run build:bundled\` first`
  );
  fs.rmSync(targetDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  fs.mkdirSync(path.dirname(targetDir), { recursive: true });
  fs.cpSync(distDir, targetDir, { recursive: true, force: true });
  const count = assertBundlesInSync(distDir, targetDir);
  return { files: count, targetDir };
}

const isMain =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  try {
    const r = syncBundledViewer();
    console.log(`Synced ${r.files} viewer files into ${path.relative(REPO_ROOT, r.targetDir)}`);
  } catch (err) {
    console.error(err?.message ?? String(err));
    process.exit(1);
  }
}
