/**
 * Session tree construction and radial cluster layout.
 * Split out of sessionMapModel.ts (pure move, behaviour unchanged).
 */
import type { SessionMap } from './schema';
import {
  ERROR_SOURCE_LABEL,
  OUTPUT_BUCKET_LABEL,
  agentLabel,
  errClassLabel,
  errClassOf,
  errSource,
  isOutputEvent,
  mcpToolNodeId,
  outputNodeOf,
  subagentOrdinal,
  type ErrorSource,
} from './sessionEventBasics';

export type NodeType =
  | 'root'
  | 'repo'
  | 'dir'
  | 'file'
  | 'group'
  | 'place'
  | 'server'
  | 'mcptool'
  | 'skill'
  | 'agent'
  | 'web'
  | 'errsrc'
  | 'errclass'
  // The model that drove each request, and what the session produced
  | 'model'
  | 'outgroup'
  | 'output';

export interface TreeNode {
  id: string;
  name: string;
  type: NodeType;
  children: TreeNode[];
  parent: TreeNode | null;
  depth: number;
  /** repo-relative path, files only */
  path?: string;
  repoName?: string;
  /** error source, errsrc/errclass nodes only */
  src?: ErrorSource;
  /** output event kind, output nodes only (drives the node colour) */
  kind?: string;
  /** angle (radians) and radius from layoutTree */
  a: number;
  r: number;
  x: number;
  y: number;
}

export interface SessionTree {
  root: TreeNode;
  /** every id, including ids folded away by chain collapsing, -> canonical node */
  byId: Map<string, TreeNode>;
  leaves: TreeNode[];
  maxDepth: number;
}

const GROUP_ORDER: Partial<Record<NodeType, number>> = { repo: 0, group: 1 };

const MAX_DIR_SEGMENTS = 64;
const DIR_HEAD_SEGMENTS = 32;

export function buildTree(map: SessionMap): SessionTree {
  const root: TreeNode = mkNode('root', 'session', 'root', null);
  const byId = new Map<string, TreeNode>([['root', root]]);
  const add = (
    parent: TreeNode,
    id: string,
    name: string,
    type: NodeType,
    extra: Partial<TreeNode> = {}
  ): TreeNode => {
    let nodeId = id;
    const existing = byId.get(nodeId);
    if (existing) {
      if (existing.type === type && existing.parent === parent) return existing;
      // Same external id reused under a different parent/type (e.g. duplicate
      // file.id): never silently graft onto one node; give it a distinct node id.
      let suffix = 2;
      while (byId.has(`${id}#${suffix}`)) suffix += 1;
      nodeId = `${id}#${suffix}`;
    }
    const n = { ...mkNode(nodeId, name, type, parent), ...extra };
    parent.children.push(n);
    byId.set(nodeId, n);
    return n;
  };
  const repoName = new Map(map.repos.map((r) => [r.id, r.name]));
  for (const r of map.repos) add(root, `repo:${r.id}`, r.name, 'repo');
  // Cap directory segments per file path so a pathological 50k-segment string
  // cannot create 50k Map keys per file (middle segments fold to one marker).
  const dirSegments = (dirParts: string[]): string[] => {
    if (dirParts.length <= MAX_DIR_SEGMENTS) return dirParts;
    return [
      ...dirParts.slice(0, DIR_HEAD_SEGMENTS),
      '…',
      ...dirParts.slice(dirParts.length - (MAX_DIR_SEGMENTS - DIR_HEAD_SEGMENTS - 1)),
    ];
  };
  for (const f of map.files) {
    let p = byId.get(`repo:${f.repo}`);
    if (!p) p = add(root, `repo:${f.repo}`, f.repo, 'repo');
    const parts = f.path.split('/').filter(Boolean);
    const dirs = dirSegments(parts.slice(0, -1));
    let dirId = `dir:${encodeURIComponent(f.repo)}`;
    for (let i = 0; i < dirs.length; i++) {
      dirId += `/${encodeURIComponent(dirs[i])}`;
      p = add(p, dirId, dirs[i], 'dir');
    }
    add(p, `file:${f.id}`, parts[parts.length - 1] ?? f.path, 'file', {
      path: f.path,
      repoName: repoName.get(f.repo) ?? f.repo,
    });
  }
  const group = (id: string, name: string) => add(root, id, name, 'group');
  for (const e of map.events) {
    for (const t of e.targets ?? []) {
      if (t.scope === 'outside' && t.label) {
        add(
          group('g:outside', 'outside repos'),
          `place:${t.label}`,
          t.label,
          'place'
        );
      }
    }
    if (e.kind === 'mcp' && e.server) {
      const s = add(
        group('g:mcp', 'MCP'),
        `srv:${e.server}`,
        e.server,
        'server'
      );
      add(s, mcpToolNodeId(e.server, e.tool), e.tool ?? 'tool', 'mcptool');
    }
    if (e.kind === 'skill' && e.skill) {
      add(group('g:skill', 'skills'), `skill:${e.skill}`, e.skill, 'skill');
    }
    if (e.kind === 'web' && e.host) {
      add(group('g:web', 'web'), `web:${e.host}`, e.host, 'web');
    }
    if (e.err) {
      const src = errSource(e);
      const cls = errClassOf(e);
      const sn = add(
        group('g:errors', 'errors'),
        `errsrc:${src}`,
        ERROR_SOURCE_LABEL[src],
        'errsrc',
        { src }
      );
      add(sn, `errc:${src}/${cls}`, errClassLabel(cls), 'errclass', { src });
    }
  }
  map.events.forEach((e, i) => {
    if ((e.kind === 'llm' || e.kind === 'model_switch') && (e.model || e.to)) {
      const m = (e.kind === 'model_switch' ? e.to : e.model) as string;
      add(group('g:models', 'models'), `model:${m}`, m, 'model');
    }
    const out = isOutputEvent(e) ? outputNodeOf(e, i) : null;
    if (out) {
      const b = add(
        group('g:outputs', 'outputs'),
        `outg:${out.bucket}`,
        OUTPUT_BUCKET_LABEL[out.bucket],
        'outgroup'
      );
      add(b, out.id, out.name, 'output', {
        kind: e.vcs?.action === 'pr_create' ? 'pr_create' : e.kind,
      });
    }
  });
  const ordinals = subagentOrdinal(map);
  for (const a of map.agents) {
    if (a.id === 'main') continue;
    add(
      group('g:agents', 'subagents'),
      `agent:${a.id}`,
      agentLabel(map, a.id, ordinals),
      'agent'
    );
  }

  // Collapse single-child dir chains (a/b/c with nothing beside b) into one
  // node so deep monorepo paths do not eat the radius. Folded ids keep
  // resolving to the surviving node.
  // Iterative post-order (children before parents): no call-stack recursion.
  const order: TreeNode[] = [];
  const preStack: TreeNode[] = [root];
  while (preStack.length) {
    const n = preStack.pop()!;
    order.push(n);
    for (const c of n.children) preStack.push(c);
  }
  const aliasOf = new Map<TreeNode, string[]>();
  for (let i = order.length - 1; i >= 0; i--) {
    const n = order[i];
    if (
      n.type === 'dir' &&
      n.children.length === 1 &&
      n.children[0].type === 'dir'
    ) {
      const c = n.children[0];
      n.name = `${n.name}/${c.name}`;
      n.children = c.children;
      for (const k of n.children) k.parent = n;
      const folded = [c.id, ...(aliasOf.get(c) ?? [])];
      for (const id of folded) byId.set(id, n);
      aliasOf.set(n, [...(aliasOf.get(n) ?? []), ...folded]);
    }
  }

  // repos, then groups; the errors group always last
  root.children.sort(
    (a, b) =>
      (GROUP_ORDER[a.type] ?? 2) - (GROUP_ORDER[b.type] ?? 2) ||
      Number(a.id === 'g:errors') - Number(b.id === 'g:errors')
  );

  let maxDepth = 0;
  const leaves: TreeNode[] = [];
  const walkStack: [TreeNode, number][] = [[root, 0]];
  while (walkStack.length) {
    const [n, d] = walkStack.pop()!;
    n.depth = d;
    if (d > maxDepth) maxDepth = d;
    if (!n.children.length && n !== root) leaves.push(n);
    for (let i = n.children.length - 1; i >= 0; i--) {
      walkStack.push([n.children[i], d + 1]);
    }
  }
  return { root, byId, leaves, maxDepth };
}

function mkNode(
  id: string,
  name: string,
  type: NodeType,
  parent: TreeNode | null
): TreeNode {
  return {
    id,
    name,
    type,
    children: [],
    parent,
    depth: 0,
    a: 0,
    r: 0,
    x: 0,
    y: 0,
  };
}

/** Internal nodes start on this fraction of R so group labels do not pile up
 * at the centre, and end at INNER_MAX; leaves sit on the outer ring R. */
export const INNER_MIN = 0.32;
export const INNER_MAX = 0.78;

/**
 * Radial cluster layout. Every leaf sits on the outer ring (where there is
 * circumference for labels); internal nodes spread from 0.32R to 0.78R by
 * depth. A small angular gap separates top-level branches. Mutates the nodes
 * and returns them in pre-order.
 */
export function layoutTree(tree: SessionTree, R: number): TreeNode[] {
  const { root } = tree;
  const top = root.children;
  // One iterative post-order pass to memoize leaf counts per node (no recursion).
  const pre: TreeNode[] = [];
  const preStack: TreeNode[] = [root];
  while (preStack.length) {
    const n = preStack.pop()!;
    pre.push(n);
    for (const c of n.children) preStack.push(c);
  }
  const lc = new Map<TreeNode, number>();
  for (let i = pre.length - 1; i >= 0; i--) {
    const n = pre[i];
    let count = 0;
    for (const c of n.children) count += lc.get(c) ?? 0;
    lc.set(n, n.children.length ? count : 1);
  }
  let slots = 0;
  for (const c of top) slots += (lc.get(c) ?? 1) + 1.2;
  const unit = (2 * Math.PI) / Math.max(slots, 1);
  let a = -Math.PI / 2 + unit * 0.6;
  // Iterative post-order `place`: leaves receive angles in left-to-right order,
  // internal nodes after all their children.
  for (const start of top) {
    const stack: [TreeNode, boolean][] = [[start, false]];
    while (stack.length) {
      const [n, visited] = stack.pop()!;
      if (n.children.length) {
        if (visited) {
          n.a = (n.children[0].a + n.children[n.children.length - 1].a) / 2;
        } else {
          stack.push([n, true]);
          for (let i = n.children.length - 1; i >= 0; i--) {
            stack.push([n.children[i], false]);
          }
        }
      } else {
        n.a = a;
        a += unit;
      }
    }
    a += unit * 1.2;
  }
  let maxInternal = 1;
  const mdStack: TreeNode[] = [root];
  while (mdStack.length) {
    const n = mdStack.pop()!;
    if (n.children.length && n !== root && n.depth > maxInternal) {
      maxInternal = n.depth;
    }
    for (const c of n.children) mdStack.push(c);
  }
  const step = (R * (INNER_MAX - INNER_MIN)) / Math.max(maxInternal - 1, 1);
  const all: TreeNode[] = [];
  const walkStack: TreeNode[] = [root];
  while (walkStack.length) {
    const n = walkStack.pop()!;
    n.r =
      n === root
        ? 0
        : n.children.length
          ? R * INNER_MIN + (n.depth - 1) * step
          : R;
    n.x = Math.cos(n.a) * n.r;
    n.y = Math.sin(n.a) * n.r;
    all.push(n);
    for (let i = n.children.length - 1; i >= 0; i--) {
      walkStack.push(n.children[i]);
    }
  }
  return all;
}
