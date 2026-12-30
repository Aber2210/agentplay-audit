import { parseAsInteger, parseAsString } from 'nuqs';

/**
 * URL params for the scope (`?task=2&model=sonnet-5`): filters live in the
 * URL so reload, share and Back restore them. Shared by the explorer and the
 * session list (which clears them on a session switch, since task numbers
 * and models belong to one session). Lives in `explorer/` (not `core/`) because
 * it is URL/nuqs router state, not a pure map model primitive.
 */
export const SCOPE_PARAMS = {
  task: parseAsInteger,
  model: parseAsString,
  /** an open subagent (agent id): the replay is lensed onto that helper's
   * events (`?sub=<agentId>`), so a subagent view is linkable */
  sub: parseAsString,
  /** the session the scope was set on: a scope never carries over to
   * another session, however the selection changed (click, search, window) */
  ss: parseAsString,
};

export const CLEAR_SCOPE_PARAMS = {
  task: null,
  model: null,
  sub: null,
  ss: null,
};
