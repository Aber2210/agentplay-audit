/**
 * Which metrics an agent actually records on disk (mirrors README's Supported
 * agents `Tokens` column). Keeping this in a pure helper lets cards show `n/a`
 * instead of `$0.00`/`0` for unrecorded telemetry without changing map shape.
 */

const NO_TOKEN_TOOLS = new Set([
  'cursor',
  'kiro',
  'antigravity',
  'zed',
  'workbuddy',
  'trae',
  'qoder',
]);

export function hasRecordedTokens(agentTool: string | undefined | null): boolean {
  return !agentTool || !NO_TOKEN_TOOLS.has(agentTool);
}

export function hasRecordedCost(agentTool: string | undefined | null): boolean {
  // Cost estimates derive from tokens: without recorded tokens cost is unknown.
  return hasRecordedTokens(agentTool);
}
