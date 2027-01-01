/**
 * Which metrics an agent actually records on disk (mirrors README's Supported
 * agents `Tokens` column). Keeping this in a pure helper lets cards show `n/a`
 * instead of `$0.00`/`0` for unrecorded telemetry without changing map shape.
 */

import type { SessionMapEvent } from './schema';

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

/** True when an event carries at least one token counter field. */
export function eventHasRecordedTokenFields(e: SessionMapEvent): boolean {
  return e.in != null || e.cw != null || e.cr != null || e.out != null;
}

/** Token telemetry recorded for an agent/model group (tool + group events). */
export function eventsHaveRecordedTokens(
  events: readonly SessionMapEvent[],
  agentTool?: string | null
): boolean {
  return hasRecordedTokens(agentTool) && events.some(eventHasRecordedTokenFields);
}

/** Cost telemetry recorded for an agent/model group: explicit cost or tokens. */
export function eventsHaveRecordedCost(
  events: readonly SessionMapEvent[],
  agentTool?: string | null
): boolean {
  return (
    hasRecordedCost(agentTool) &&
    events.some((e) => e.cost != null || eventHasRecordedTokenFields(e))
  );
}
