import { readFileSync } from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import * as model from './sessionMapModel';
import type {
  CountersIndex,
  ErrorSource,
  EventDescription,
  FileCoverage,
  JumpKind,
  NodeRef,
  NodeState,
  NodeType,
  OutcomeMeta,
  OutputTotals,
  PlayheadCounters,
  RecomputedTotals,
  ReviewMetrics,
  SessionOutcome,
  SessionTree,
  ToolCategory,
  TouchLevel,
  TreeNode,
  VerificationState,
} from './sessionMapModel';

// Baseline runtime exports of sessionMapModel before the segment split.
const BASELINE_RUNTIME_EXPORTS = [
  'CAT_LABEL',
  'DELAY_CAUSE_LABEL',
  'ERROR_CLASS_LABEL',
  'ERROR_SOURCES',
  'ERROR_SOURCE_LABEL',
  'INNER_MAX',
  'INNER_MIN',
  'NON_CALL',
  'OP_GLYPH',
  'OP_LABEL',
  'OUTCOME_META',
  'OUTPUT_KINDS',
  'TOUCH_LEVEL',
  'activeSet',
  'agentLabel',
  'ancestorsOf',
  'blindEditIndices',
  'buildCountersIndex',
  'buildSeqRemap',
  'buildTree',
  'catBucket',
  'catLabel',
  'classifyOutcomeEvents',
  'clockAt',
  'countersAtIndex',
  'createStateWalker',
  'ctxOf',
  'cumulativeCost',
  'dayLabel',
  'deriveLensDoc',
  'describeEvent',
  'errClassLabel',
  'errClassOf',
  'errSource',
  'eventNodeRefs',
  'fileCoverage',
  'findNext',
  'findNextWhere',
  'fmtBytes',
  'fmtDur',
  'fmtTok',
  'fmtUsd',
  'hookErrorTitle',
  'initialPlayhead',
  'isOutputEvent',
  'lastTouch',
  'layoutTree',
  'leafCount',
  'litSet',
  'llmTokens',
  'nextTouchOf',
  'nodeRefsFor',
  'outcomeMeta',
  'outputNodeOf',
  'outputTotals',
  'recomputeTotals',
  'reviewMetrics',
  'shiftStartedAt',
  'srcSeqOf',
  'stateAt',
  'subagentOrdinal',
  'touchesOfFile',
  'vcsActionLabel',
].sort();

type BaselineTypeExports = [
  CountersIndex,
  ErrorSource,
  EventDescription,
  FileCoverage,
  JumpKind,
  NodeRef,
  NodeState,
  NodeType,
  OutcomeMeta,
  OutputTotals,
  PlayheadCounters,
  RecomputedTotals,
  ReviewMetrics,
  SessionOutcome,
  SessionTree,
  ToolCategory,
  TouchLevel,
  TreeNode,
  VerificationState,
];

const MODULES = [
  'sessionMapModel',
  'treeLayout',
  'lensTotals',
  'eventDescribe',
  'sessionEventBasics',
] as const;

type ModuleName = (typeof MODULES)[number];

/** Extract runtime relative import/re-export targets (`./name` without extension). */
function runtimeRelativeEdges(fileName: string, text: string): string[] {
  const sf = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true);
  const edges: string[] = [];
  const push = (spec: string) => {
    if (!spec.startsWith('./')) return;
    const base = path.posix.basename(spec.slice(2));
    edges.push(base);
  };
  for (const stmt of sf.statements) {
    if (ts.isImportDeclaration(stmt) && ts.isStringLiteral(stmt.moduleSpecifier)) {
      const clause = stmt.importClause;
      if (clause?.isTypeOnly) continue;
      if (
        clause &&
        !clause.name &&
        clause.namedBindings &&
        ts.isNamedImports(clause.namedBindings) &&
        clause.namedBindings.elements.every((el) => el.isTypeOnly)
      ) {
        continue;
      }
      push(stmt.moduleSpecifier.text);
    } else if (
      ts.isExportDeclaration(stmt) &&
      stmt.moduleSpecifier &&
      ts.isStringLiteral(stmt.moduleSpecifier)
    ) {
      if (stmt.isTypeOnly) continue;
      if (
        stmt.exportClause &&
        ts.isNamedExports(stmt.exportClause) &&
        stmt.exportClause.elements.every((el) => el.isTypeOnly)
      ) {
        continue;
      }
      push(stmt.moduleSpecifier.text);
    }
  }
  return edges;
}

describe('sessionMapModel split guards', () => {
  it('exposes the exact baseline runtime export set (no missing or extra keys)', () => {
    expect(Object.keys(model).sort()).toEqual(BASELINE_RUNTIME_EXPORTS);
  });

  it('can import all baseline exported types from the barrel', () => {
    const probe: BaselineTypeExports | null = null;
    expect(probe).toBeNull();
  });

  it('keeps a one-way, acyclic runtime dependency graph among split modules', () => {
    const graph = new Map<string, string[]>();
    for (const name of MODULES) {
      const filePath = path.resolve(process.cwd(), `src/core/${name}.ts`);
      const text = readFileSync(filePath, 'utf-8');
      const edges = runtimeRelativeEdges(`${name}.ts`, text).filter((target) =>
        (MODULES as readonly string[]).includes(target)
      );
      graph.set(name, edges);
    }

    // Every segment module must not depend back on the barrel at runtime.
    for (const name of MODULES.filter((m) => m !== 'sessionMapModel')) {
      expect(graph.get(name)).not.toContain('sessionMapModel');
    }
    // Shared basics sit at the bottom and import none of the sibling modules.
    expect(graph.get('sessionEventBasics')).toEqual([]);
    // The three segment modules are independent of one another.
    const segments: ModuleName[] = ['treeLayout', 'lensTotals', 'eventDescribe'];
    for (const seg of segments) {
      for (const other of segments) {
        if (seg !== other) expect(graph.get(seg)).not.toContain(other);
      }
    }

    // Generic DFS cycle check (self-loops included).
    const visiting = new Set<string>();
    const visited = new Set<string>();
    const visit = (node: string, trail: string[]): void => {
      expect(visiting.has(node), `runtime import cycle: ${[...trail, node].join(' -> ')}`).toBe(false);
      if (visited.has(node)) return;
      visiting.add(node);
      for (const next of graph.get(node) ?? []) visit(next, [...trail, node]);
      visiting.delete(node);
      visited.add(node);
    };
    for (const name of MODULES) visit(name, []);
  });
});
