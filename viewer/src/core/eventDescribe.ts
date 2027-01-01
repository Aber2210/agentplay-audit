/**
 * Human-readable event titles and details for the Session Explorer.
 * Split out of sessionMapModel.ts (pure move, behaviour unchanged).
 */
import type { SessionMap, SessionMapEvent } from './schema';
import { hasRecordedCost, hasRecordedTokens } from './telemetry';
import {
  DELAY_CAUSE_LABEL,
  ERROR_SOURCE_LABEL,
  OP_GLYPH,
  OP_LABEL,
  agentLabel,
  ctxOf,
  errClassLabel,
  errClassOf,
  fmtBytes,
  fmtDur,
  fmtTok,
  fmtUsd,
  hookErrorTitle,
  isErrorSource,
  vcsActionLabel,
} from './sessionEventBasics';

// --- event descriptions -----------------------------------------------------

export interface EventDescription {
  title: string;
  detail: string;
}

const describeIndexCache = new WeakMap<
  SessionMap,
  {
    filesRef: SessionMap['files'];
    reposRef: SessionMap['repos'];
    fileById: Map<number, SessionMap['files'][number]>;
    repoNameById: Map<string, string>;
  }
>();

/** Memoized `file.id`/`repo.id` index per map arrays so `describeEvent` is O(1) per lookup. */
function describeLookup(map: SessionMap) {
  const hit = describeIndexCache.get(map);
  if (hit && hit.filesRef === map.files && hit.reposRef === map.repos) return hit;
  const fileById = new Map<number, SessionMap['files'][number]>();
  for (const f of map.files) if (!fileById.has(f.id)) fileById.set(f.id, f);
  const repoNameById = new Map<string, string>();
  for (const r of map.repos) if (!repoNameById.has(r.id)) repoNameById.set(r.id, r.name);
  const idx = { filesRef: map.files, reposRef: map.repos, fileById, repoNameById };
  describeIndexCache.set(map, idx);
  return idx;
}

export function describeEvent(
  map: SessionMap,
  e: SessionMapEvent,
  ordinals?: Map<string, number>
): EventDescription {
  const { fileById, repoNameById } = describeLookup(map);
  const f = e.targets?.find((t) => t.scope !== 'outside' && t.file != null);
  const fo = f && f.file != null ? fileById.get(f.file) : undefined;
  const repo = fo ? (repoNameById.get(fo.repo) ?? fo.repo) : '';
  const place = e.targets?.find((t) => t.scope === 'outside');
  switch (e.kind) {
    case 'llm':
      return {
        title: `${e.model || 'model'} · ${hasRecordedCost(map.session.agentTool) ? fmtUsd(e.cost ?? 0) : 'n/a'}`,
        detail: `${hasRecordedTokens(map.session.agentTool) ? `${fmtTok(ctxOf(e))} context in · ${fmtTok(e.out ?? 0)} out` : 'tokens n/a'}${e.latency ? ` · ${fmtDur(e.latency)} latency` : ''}`,
      };
    case 'error':
      return {
        title: hookErrorTitle(e) ?? errClassLabel(errClassOf(e)),
        detail: `${isErrorSource(e.source) ? ERROR_SOURCE_LABEL[e.source] : (e.source ?? 'error')}${e.hook ? ` · ${e.hook}` : ''}${e.retry ? ' · retried' : ''}`,
      };
    case 'delay':
      return {
        title: `${DELAY_CAUSE_LABEL[e.cause ?? ''] ?? 'delay'} · ${fmtDur(e.ms ?? 0)}`,
        detail:
          e.ref != null
            ? `caused by event #${e.ref}`
            : 'no activity on the main agent',
      };
    case 'user': {
      const extras = [
        e.images ? `${e.images} image${e.images > 1 ? 's' : ''}` : '',
        e.urls ? `${e.urls} URL${e.urls > 1 ? 's' : ''}` : '',
      ].filter(Boolean);
      return {
        title: e.task != null ? `User turn · task ${e.task}` : 'User turn',
        detail: `${e.chars ?? 0} chars${extras.length ? ` · ${extras.join(' · ')}` : ''} (text not stored)`,
      };
    }
    case 'model_switch':
      return {
        title: `Model switched to ${e.to ?? 'another model'}`,
        detail: e.from ? `from ${e.from}` : 'model switch',
      };
    case 'commit':
      return {
        title: `Commit ${e.sha ? e.sha.slice(0, 7) : ''}`.trim(),
        detail: `${e.repo ?? ''}${e.files != null ? ` · ${e.files} file${e.files === 1 ? '' : 's'}` : ''}${e.ins != null || e.del != null ? ` · +${e.ins ?? 0} −${e.del ?? 0}` : ''}`,
      };
    case 'pr_merge':
    case 'pr_close':
    case 'pr_comment': {
      const verb =
        e.kind === 'pr_merge'
          ? 'merged'
          : e.kind === 'pr_close'
            ? 'closed without merging'
            : 'commented on';
      return {
        title: `PR ${e.number != null ? `#${e.number} ` : ''}${verb}`,
        detail: e.repo ?? e.url ?? 'pull request',
      };
    }
    case 'ticket':
      return {
        title: `Ticket ${e.action === 'create' ? 'created' : 'updated'}${e.id ? ` · ${e.id}` : ''}`,
        detail: `${e.tracker ?? 'tracker'}${e.tool ? ` · ${e.tool}` : ''}`,
      };
    case 'artifact':
      return {
        title: `Artifact published${e.title ? ` · ${e.title}` : ''}`,
        detail: `${e.bytes != null ? fmtBytes(e.bytes) : 'size unknown'}${e.version != null ? ` · version ${e.version}` : ''}`,
      };
    case 'skill_write':
      return {
        title: `Skill ${e.action === 'create' ? 'created' : 'updated'}${e.name ? ` · ${e.name}` : ''}`,
        detail: 'skill file written',
      };
    case 'compaction':
      return {
        title: `Context compacted${e.trigger ? ` (${e.trigger})` : ''}`,
        detail: `${fmtTok(e.preTokens ?? 0)} → ${fmtTok(e.postTokens ?? 0)} tokens`,
      };
    case 'mcp':
      return {
        title: `${e.server ?? 'MCP'} · ${e.tool ?? ''}`,
        detail: 'MCP call',
      };
    case 'skill':
      return { title: `/${e.skill ?? 'skill'}`, detail: 'Skill invoked' };
    case 'subagent':
      return {
        title: `Subagent · ${e.subagentType || 'general'}`,
        detail: e.child
          ? `spawned ${agentLabel(map, e.child, ordinals)}${e.model ? ` · ${e.model}` : ''}`
          : 'spawned a subagent',
      };
    case 'web':
      return { title: e.host ?? 'web', detail: e.tool ?? 'Web' };
    default: {
      const tool = e.tool ?? e.kind;
      const verb = e.verb ? ` · ${e.verb}` : '';
      if (e.vcs) {
        const prTail =
          e.vcs.action === 'pr_create' && e.vcs.number != null
            ? ` · ${e.vcs.provider} #${e.vcs.number}`
            : '';
        return {
          title: `${vcsActionLabel(e.vcs.action)}${e.vcs.repo ? ` · ${e.vcs.repo}` : ''}${e.vcs.number != null ? ` #${e.vcs.number}` : ''}`,
          detail: `${tool}${verb}${prTail}`,
        };
      }
      if (fo) {
        const op = f?.op;
        return {
          title: `${op ? `${OP_GLYPH[op]} ` : ''}${fo.path.split('/').pop() || fo.path}`,
          detail: `${repo}/${fo.path}${op ? ` · ${OP_LABEL[op]}` : ''}`,
        };
      }
      return {
        title: place?.label ?? e.verb ?? tool,
        detail: `${tool}${verb}`,
      };
    }
  }
}
