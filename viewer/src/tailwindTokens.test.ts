import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import postcss from 'postcss';
import tailwindcss from 'tailwindcss';
import { describe, expect, it } from 'vitest';
import config from '../tailwind.config';

/**
 * Static guard against `ds-*` utilities Tailwind cannot generate (T2C-29):
 * non-existent color rungs (like the old `gray.darkest` or `border.focus`) or
 * `/alpha` modifiers on bare `var(...)` colors fail silently in Tailwind's output
 * and in TypeScript. Compile the real Tailwind config over every `ds-*` color
 * token present in product source and require a CSS rule for each one.
 */
describe('Tailwind ds-* color utility generation gate', () => {
  it('every static bg/text/border/ring-ds-* class in src produces a CSS rule', async () => {
    const srcDir = path.resolve(process.cwd(), 'src');
    const walk = (dir: string): string[] => {
      const out: string[] = [];
      for (const ent of readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, ent.name);
        if (ent.isDirectory()) out.push(...walk(p));
        else if (/\.tsx?$/.test(ent.name) && !ent.name.includes('.test.')) out.push(p);
      }
      return out;
    };
    const files = walk(srcDir);
    const candidates = new Set<string>();
    // Base color utility after the last `:` of a whitespace-delimited token:
    // avoids slicing partial tokens out of arbitrary selectors like `data-[x=true]:`.
    const utilRx = /^(?:bg|text|border|ring)-ds-[a-zA-Z0-9-]+(?:\/[0-9.]+)?$/;
    for (const f of files) {
      const text = readFileSync(f, 'utf-8');
      for (const rawTok of text.split(/[\s"'`]+/)) {
        const lastColon = rawTok.lastIndexOf(':');
        const util = lastColon >= 0 ? rawTok.slice(lastColon + 1) : rawTok;
        if (utilRx.test(util)) candidates.add(util);
      }
    }
    const list = [...candidates].sort();
    expect(list.length).toBeGreaterThan(30);
    expect(list).toContain('bg-ds-surface-white/70');

    const result = await postcss([
      tailwindcss({
        ...config,
        content: [{ raw: list.join(' '), extension: 'html' }],
      }),
    ]).process('@tailwind utilities;', { from: undefined });
    const css = result.css;
    const escapeSelector = (s: string) => s.replace(/[^a-zA-Z0-9_-]/g, (m) => `\\${m}`);
    const missing = list.filter((cls) => !css.includes('.' + escapeSelector(cls)));
    expect(missing).toEqual([]);
  }, 60_000);
});
