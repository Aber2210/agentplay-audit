import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { sessionMapSchema } from './schema';

/** Cross-language contract fixtures: Python parser -> map builder -> JSON Schema,
 * and the exact same generated map docs parsed here by viewer zod. */
interface FixtureEntry {
  name: string;
  agentTool: string;
  minEvents: number;
  minCalls: number;
  doc: unknown;
}

const entries: FixtureEntry[] = JSON.parse(
  readFileSync(
    path.resolve(process.cwd(), '../python/tests/contract_fixtures/zod_contract_inputs.json'),
    'utf-8',
  ),
) as FixtureEntry[];

describe('contract fixtures zod boundary', () => {
  it('every cross-language contract fixture parses with sessionMapSchema', () => {
    expect(entries.length).toBeGreaterThanOrEqual(6);
    for (const entry of entries) {
      const map = sessionMapSchema.parse(entry.doc);
      expect(map.session.agentTool).toBe(entry.agentTool);
      expect(map.events.length).toBeGreaterThanOrEqual(entry.minEvents);
      expect(map.totals.calls).toBeGreaterThanOrEqual(entry.minCalls);
    }
  });
});
