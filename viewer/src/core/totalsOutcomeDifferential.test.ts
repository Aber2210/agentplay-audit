import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { sessionMapEventSchema } from './schema';
import { classifyOutcomeEvents, recomputeTotals } from './sessionMapModel';

interface TotalsOutcomeSample {
  name: string;
  events: unknown[];
  expectedTotals: Record<string, number>;
  expectedOutcome: string;
}

interface TotalsOutcomeFile {
  fields: string[];
  dictFields: string[];
  samples: TotalsOutcomeSample[];
}

const DATA: TotalsOutcomeFile = JSON.parse(
  readFileSync(
    path.resolve(process.cwd(), 'src/core/totalsOutcomeDifferential.json'),
    'utf-8'
  )
) as TotalsOutcomeFile;

describe('Python aggregate_totals / classify_outcome vs TS differential samples', () => {
  it('has a substantial shared corpus with enough common fields and all outcome labels', () => {
    expect(DATA.samples.length).toBeGreaterThanOrEqual(15);
    expect(DATA.fields.length).toBeGreaterThanOrEqual(8);
    const outcomes = new Set(DATA.samples.map((s) => s.expectedOutcome));
    expect(outcomes.size).toBe(7);
    for (const label of [
      'verified',
      'pr_created',
      'interrupted',
      'blocked',
      'unresolved_errors',
      'incomplete',
      'completed',
    ]) {
      expect(outcomes.has(label)).toBe(true);
    }
  });

  for (const sample of DATA.samples) {
    it(`${sample.name}: totals and outcome match Python`, () => {
      const events = sample.events.map((e) => sessionMapEventSchema.parse(e));
      const totals = recomputeTotals(events) as unknown as Record<string, unknown>;
      for (const field of DATA.fields) {
        expect(totals[field], `${sample.name} field ${field}`).toEqual(
          sample.expectedTotals[field]
        );
      }
      for (const field of DATA.dictFields) {
        expect(totals[field], `${sample.name} histogram ${field}`).toEqual(
          sample.expectedTotals[field]
        );
      }
      expect(classifyOutcomeEvents(events)).toBe(sample.expectedOutcome);
    });
  }
});
