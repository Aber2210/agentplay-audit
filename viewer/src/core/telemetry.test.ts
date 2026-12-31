import { describe, expect, it } from 'vitest';
import { hasRecordedCost, hasRecordedTokens } from './telemetry';

describe('agent telemetry support table', () => {
  it('marks known token-less agents as not recording tokens or cost', () => {
    for (const tool of ['cursor', 'kiro', 'antigravity', 'zed', 'workbuddy', 'trae', 'qoder']) {
      expect(hasRecordedTokens(tool)).toBe(false);
      expect(hasRecordedCost(tool)).toBe(false);
    }
  });

  it('keeps token/cost recording enabled for recording agents and unknown tools', () => {
    for (const tool of ['claude-code', 'codex', 'copilot', 'copilot-vscode', 'opencode', 'zcode', undefined]) {
      expect(hasRecordedTokens(tool)).toBe(true);
      expect(hasRecordedCost(tool)).toBe(true);
    }
  });
});
