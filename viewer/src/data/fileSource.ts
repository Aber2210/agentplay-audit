import type {
  SessionExplorerSession,
  SessionMap,
} from '@/core/schema';
import { SessionExplorerError } from './errors';
import { listRows } from './memoryListing';
import {
  MAX_IMPORT_FILE_BYTES,
  parseMapBytes,
  rowFromMap,
  sha256Hex,
} from './parse';
import type { SessionMapSource } from './source';

export interface OpenResult {
  added: string[];
  failed: { name: string; reason: string }[];
}

export interface FileSource extends SessionMapSource {
  /** parse and hold `.json` / `.json.gz` map files; re-opening a session
   * replaces its earlier copy */
  addFiles(files: Iterable<File>): Promise<OpenResult>;
  readonly size: number;
}

const REASON: Record<string, string> = {
  unsupported_schema: 'not an agentplay v1 document',
  invalid_file: 'not valid JSON',
  unsupported_file: 'gzip is not supported by this browser',
  too_large: 'map is too large to open',
};

/**
 * Maps the user opened (drag-and-drop or file picker), held in memory only.
 * Nothing is uploaded anywhere: parsing happens in this tab.
 */
export function fileSource(): FileSource {
  const docs = new Map<string, { map: SessionMap; row: SessionExplorerSession }>();
  let generation = 0;
  const src: FileSource = {
    get id() {
      return `files:${generation}`;
    },
    label: 'Opened files',
    get size() {
      return docs.size;
    },
    async addFiles(files) {
      const out: OpenResult = { added: [], failed: [] };
      for (const f of files) {
        try {
          if (f.size > MAX_IMPORT_FILE_BYTES) {
            throw new SessionExplorerError('map is too large to open', 'too_large');
          }
          const bytes = new Uint8Array(await f.arrayBuffer());
          const map = await parseMapBytes(bytes);
          const row = rowFromMap(map, {
            contentHash: await sha256Hex(bytes),
            bytesGz: f.name.endsWith('.gz') ? bytes.length : null,
          });
          docs.set(row.sessionId, { map, row });
          out.added.push(row.sessionId);
        } catch (err) {
          const code = err instanceof SessionExplorerError ? err.code : '';
          out.failed.push({ name: f.name, reason: REASON[code] ?? 'could not be read' });
        }
      }
      if (out.added.length) generation++;
      return out;
    },
    async status() {
      const rows = [...docs.values()].map((d) => d.row);
      const latest = rows.map((r) => r.sessionDate ?? '').sort().pop() || null;
      return { success: true, available: rows.length > 0, mapCount: rows.length, latestSessionDate: latest };
    },
    async sessions(params) {
      return listRows([...docs.values()].map((d) => d.row), params);
    },
    async maps(ids) {
      return {
        success: true,
        expiresIn: 3600,
        maps: ids.map((id) => {
          const d = docs.get(id);
          return d
            ? { sessionId: id, url: `memory:${encodeURIComponent(id)}`, schemaVersion: 1, contentHash: d.row.contentHash ?? id, bytesGz: d.row.bytesGz }
            : { sessionId: id, status: 'not_found' as const };
        }),
      };
    },
    async fetchMap(meta, options) {
      options?.signal?.throwIfAborted();
      const d = docs.get(meta.sessionId);
      if (!d) throw new SessionExplorerError('map not open', 'not_found');
      return d.map;
    },
  };
  return src;
}
