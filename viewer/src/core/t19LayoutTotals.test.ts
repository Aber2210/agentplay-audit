import { describe, expect, it } from 'vitest';
import { sessionMapSchema } from './schema';
import { agentOptions, outcomeParts } from './sessionLayout';

function mapWithEmptyTotals(): any {
  const doc = {
    schema: 'agentplay/v1',
    session: { id: 's1', startedAt: '2026-09-01T00:00:00Z' },
    totals: {},
    repos: [],
    files: [],
    prs: [{ provider: 'github', repo: 'acme/api', number: 1, url: 'https://example.com/pr/1', seq: 2 }],
    agents: [
      { id: 'main', parent: null, kind: 'main', calls: 0, cost: 0 },
      { id: 'sa1', parent: 'main', kind: 'subagent', calls: 0, cost: 0 },
    ],
    events: [
      { seq: 0, t: 0, kind: 'read', tool: 'Read', agent: 'main', targets: [] },
      { seq: 1, t: 1, kind: 'read', tool: 'Read', agent: 'sa1', targets: [] },
      { seq: 2, t: 2, kind: 'edit', tool: 'Edit', agent: 'main', targets: [] },
    ],
  };
  return sessionMapSchema.parse(doc);
}

describe('layout summaries consistent with event-derived totals', () => {
  it('outcomeParts falls back to map.prs instead of 0-filled totals.prsCreated', () => {
    const parts = outcomeParts(mapWithEmptyTotals());
    expect(parts).toContain('1 PR created');
  });

  it('agentOptions All agents row uses event-derived calls/cost rather than zero totals', () => {
    const opts = agentOptions(mapWithEmptyTotals(), new Map());
    const all = opts.find((o) => o.id === 'main');
    expect(all).toBeTruthy();
    expect(all!.calls).toBe(3);
  });
});
