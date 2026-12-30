import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

/**
 * Architecture boundary gate (T2C-24): `src/core/` non-test modules are pure
 * TypeScript — non-type imports must not pull in React, nuqs (router), or upper
 * layers (`components/`, `explorer/`, `data/`) and modules must not reference
 * browser storage/DOM globals (`window`, `localStorage`) directly.
 */
describe('core/ pure TypeScript boundary', () => {
  it('has no forbidden non-type imports or window/localStorage references', () => {
    const coreDir = path.dirname(fileURLToPath(import.meta.url));
    const entries = readdirSync(coreDir, { recursive: true }) as string[];
    const files = entries
      .map((rel) => path.join(coreDir, rel))
      .filter((p) => p.endsWith('.ts') && !p.endsWith('.test.ts') && !p.endsWith('.d.ts'))
      .sort();
    expect(files.length).toBeGreaterThan(10);

    const violations: string[] = [];
    const forbiddenPkg = /^(react|react-dom|nuqs)(\/|$)/;
    const forbiddenAlias = /^@\/(components|explorer|data|lib)(\/|$)/;

    for (const file of files) {
      const text = readFileSync(file, 'utf-8');
      const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
      const rel = path.relative(coreDir, file).replace(/\\/g, '/');

      const visit = (node: ts.Node) => {
        if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
          let clauseTypeOnly = false;
          if (ts.isImportDeclaration(node)) {
            clauseTypeOnly = Boolean(
              node.importClause &&
                (node.importClause.isTypeOnly ||
                  (node.importClause.namedBindings &&
                    ts.isNamedImports(node.importClause.namedBindings) &&
                    node.importClause.namedBindings.elements.every((el) => el.isTypeOnly)))
            );
          } else {
            clauseTypeOnly = node.isTypeOnly;
          }
          const spec = node.moduleSpecifier;
          if (!clauseTypeOnly && spec && ts.isStringLiteral(spec)) {
            const s = spec.text;
            if (forbiddenPkg.test(s) || forbiddenAlias.test(s)) {
              violations.push(`${rel}: forbidden non-type import '${s}'`);
            }
            if (s.startsWith('.')) {
              const resolved = path.resolve(path.dirname(file), s);
              if (!resolved.startsWith(coreDir + path.sep) && resolved !== coreDir) {
                violations.push(`${rel}: relative import escapes core/ ('${s}')`);
              }
            }
          }
        }
        if (ts.isIdentifier(node) && (node.text === 'window' || node.text === 'localStorage')) {
          const parent = node.parent;
          const isPropName =
            (ts.isPropertyAccessExpression(parent) && parent.name === node) ||
            (ts.isPropertyAssignment(parent) && parent.name === node) ||
            ts.isPropertySignature(parent);
          if (!isPropName) {
            const { line } = ts.getLineAndCharacterOfPosition(sf, node.getStart(sf));
            violations.push(`${rel}:${line + 1} references global '${node.text}'`);
          }
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    }
    expect(violations).toEqual([]);
  });
});
