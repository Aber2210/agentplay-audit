import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { sessionMapSchema } from './schema';

/**
 * zod half of the shared zod ↔ JSON Schema differential contract (T12-f).
 * Python `tests/test_schema_differential.py` validates the same cases with
 * `jsonschema` against `schema/agentplay-v1.schema.json` and asserts the
 * recorded `jsonSchemaValid` flags. Here we assert live `sessionMapSchema`
 * accepts/rejects every case per `expectZod` and enforce the parity policy.
 */

interface DiffCase {
  name: string;
  group: string;
  op: 'replace' | 'remove' | 'add';
  path: string;
  value?: unknown;
  jsonSchemaValid: boolean;
  expectZod: boolean;
  note?: string;
}

interface DiffFile {
  base: Record<string, unknown>;
  cases: DiffCase[];
}

const DATA: DiffFile = JSON.parse(
  readFileSync(path.resolve(process.cwd(), '../schema/differential-cases.json'), 'utf-8')
) as DiffFile;

function tokens(pointer: string): string[] {
  if (!pointer) return [];
  if (!pointer.startsWith('/')) throw new Error(`bad pointer ${pointer}`);
  return pointer
    .slice(1)
    .split('/')
    .map((t) => t.replace(/~1/g, '/').replace(/~0/g, '~'));
}

function applyOp(base: Record<string, unknown>, c: DiffCase): Record<string, unknown> {
  const out = structuredClone(base);
  const toks = tokens(c.path);
  if (!toks.length) throw new Error('cases never target document root');
  let cur: unknown = out;
  for (const t of toks.slice(0, -1)) {
    cur = Array.isArray(cur) ? cur[Number(t)] : (cur as Record<string, unknown>)[t];
  }
  const last = toks[toks.length - 1];
  if (Array.isArray(cur)) {
    const idx = Number(last);
    if (c.op === 'remove') cur.splice(idx, 1);
    else if (c.op === 'add' && idx === cur.length) cur.push(c.value);
    else cur[idx] = c.value;
  } else {
    const obj = cur as Record<string, unknown>;
    if (c.op === 'remove') {
      if (!(last in obj)) throw new Error(`remove missing key ${c.path}`);
      delete obj[last];
    } else {
      obj[last] = c.value;
    }
  }
  return out;
}

describe('shared zod ↔ JSON Schema differential cases (schema/differential-cases.json)', () => {
  it('base document passes zod and every case matches recorded jsonSchemaValid/expectZod', () => {
    const baseResult = sessionMapSchema.safeParse(DATA.base);
    expect(baseResult.success).toBe(true);

    expect(DATA.cases.length).toBeGreaterThanOrEqual(190);
    for (const c of DATA.cases) {
      const doc = applyOp(DATA.base, c);
      const r = sessionMapSchema.safeParse(doc);
      const detail = r.success
        ? ''
        : r.error.issues.slice(0, 3).map((i) => `${i.path.join('.')}: ${i.message}`).join('; ');
      expect(r.success, `${c.name} (expectZod=${c.expectZod}, jsonSchemaValid=${c.jsonSchemaValid}) ${detail}`).toBe(
        c.expectZod
      );
    }
  });

  it('divergence policy: all JSON Schema nulls accepted by zod without note; divergences need justification', () => {
    const names = new Set<string>();
    for (const c of DATA.cases) {
      expect(names.has(c.name), `duplicate case name ${c.name}`).toBe(false);
      names.add(c.name);
      if (c.group === 'nullable') {
        expect(c.jsonSchemaValid).toBe(true);
        expect(c.expectZod).toBe(true);
        expect(c.note).toBeUndefined();
      }
      if (c.group === 'positive') {
        expect(c.jsonSchemaValid).toBe(true);
        expect(c.expectZod).toBe(true);
      }
      if (c.expectZod === c.jsonSchemaValid) {
        expect(c.note).toBeUndefined();
      } else {
        expect(typeof c.note === 'string' && c.note.length >= 30).toBe(true);
      }
    }
  });
});
