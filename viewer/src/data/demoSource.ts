import { z } from 'zod';
import { sessionExplorerSessionSchema } from '@/core/schema';
import { SessionExplorerError } from './errors';
import { listRows } from './memoryListing';
import { MAX_IMPORT_FILE_BYTES, parseMapBytes, readResponseBytes } from './parse';
import type { SessionMapSource } from './source';

const demoRowSchema = sessionExplorerSessionSchema.extend({
  file: z.string().optional(),
});
type DemoRow = z.infer<typeof demoRowSchema>;

/**
 * The bundled synthetic sessions: `demo/index.json` (`{sessions: [row +
 * file]}`) and one `demo/<file>` map document per row, as static files next
 * to the page. `root` is resolved against a trailing-slash directory base URL
 * of the page.
 */
/** Resolve `root` against a document URL normalized to end in `/` so both
 * `http://x/sub` and `http://x/sub/` resolve inside `sub/` (never parent root). */
export function demoBaseUrl(root: string, baseUri: string): URL {
  return new URL(dirRelativeUrl(root, baseUri));
}

/** Directory-relative URL on a document URL normalized to a trailing `/`
 * directory (`http://x/sub` and `http://x/sub/` both resolve inside `sub/`). */
export function dirRelativeUrl(rel: string, baseUri: string): string {
  const dir = new URL(baseUri);
  if (!dir.pathname.endsWith('/')) dir.pathname += '/';
  return new URL(rel, dir).href;
}

export function demoSource(root = 'demo/'): SessionMapSource {
  const base = demoBaseUrl(root, document.baseURI);
  let index: Promise<DemoRow[]> | null = null;
  const load = () =>
    (index ??= fetch(new URL('index.json', base))
      .then((r) => {
        if (!r.ok) throw new SessionExplorerError('demo index missing', 'not_found');
        return r.json() as Promise<{ sessions?: unknown[] }>;
      })
      .then((body) =>
        (body.sessions ?? []).map((raw) => demoRowSchema.parse(raw))
      )
      .catch((err) => {
        index = null;
        throw err;
      }));
  return {
    id: 'demo',
    label: 'Demo sessions',
    async status() {
      const rows = await load();
      const latest = rows.map((r) => r.sessionDate ?? '').sort().pop() || null;
      return { success: true, available: rows.length > 0, mapCount: rows.length, latestSessionDate: latest };
    },
    async sessions(params) {
      return listRows(await load(), params);
    },
    async maps(ids) {
      const rows = await load();
      return {
        success: true,
        expiresIn: 3600,
        maps: ids.map((id) => {
          const row = rows.find((r) => r.sessionId === id);
          return row?.file
            ? { sessionId: id, url: new URL(row.file, base).href, schemaVersion: 1, contentHash: row.contentHash ?? id, bytesGz: row.bytesGz }
            : { sessionId: id, status: 'not_found' as const };
        }),
      };
    },
    async fetchMap(meta, options) {
      options?.signal?.throwIfAborted();
      const signal = options?.signal;
      const r = await fetch(meta.url, signal ? { signal } : undefined);
      if (!r.ok) throw new SessionExplorerError(`demo map ${r.status}`, 'not_found');
      return parseMapBytes(await readResponseBytes(r, MAX_IMPORT_FILE_BYTES));
    },
  };
}
