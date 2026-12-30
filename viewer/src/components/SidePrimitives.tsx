import type { ReactNode } from 'react';
import type { DetailRow } from '@/core/sessionSignals';
import { cn } from '@/lib/utils';

export function SideCard({
  title,
  aside,
  children,
  collapsible = false,
  defaultOpen = true,
  className,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
  /** render as a <details> section that can be folded away */
  collapsible?: boolean;
  defaultOpen?: boolean;
  className?: string;
}) {
  if (collapsible) {
    return (
      <details
        open={defaultOpen}
        className="group rounded-xl border border-ds-border-subtlest bg-ds-surface-white p-3"
      >
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 ds-text-body-xs-semibold text-ds-text-subtle group-open:mb-2 [&::-webkit-details-marker]:hidden">
          <span>
            <span
              aria-hidden
              className="mr-1 inline-block group-open:rotate-90"
            >
              ▸
            </span>
            {title}
          </span>
          {aside}
        </summary>
        {children}
      </details>
    );
  }
  return (
    <section
      className={cn(
        'rounded-xl border border-ds-border-subtlest bg-ds-surface-white p-3',
        className
      )}
    >
      <div className="mb-2 flex shrink-0 items-center justify-between gap-2 ds-text-body-xs-semibold text-ds-text-subtle">
        <span>{title}</span>
        {aside}
      </div>
      {children}
    </section>
  );
}

export const toneClass = (tone?: 'bad' | 'warn') =>
  tone === 'bad'
    ? 'text-ds-danger-default'
    : tone === 'warn'
      ? 'text-ds-warning-default'
      : 'text-ds-text-darker';

interface NormalizedRow {
  key: string;
  label: string;
  value: ReactNode;
  valueClassName: string;
}

/** Single `<dl>` row-list renderer shared by tuple `DetailRows` and rich `Rows`. */
function RowDl({ items, className }: { items: readonly NormalizedRow[]; className: string }) {
  return (
    <dl className={className}>
      {items.map((r) => (
        <div key={r.key} className="contents">
          <dt className="text-ds-text-subtle">{r.label}</dt>
          <dd className={r.valueClassName}>{r.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function DetailRows({ rows }: { rows: [string, string][] }) {
  return (
    <RowDl
      className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 ds-text-body-xs-medium"
      items={rows.map(([k, v]) => ({
        key: k,
        label: k,
        value: v,
        valueClassName: 'text-right font-mono text-ds-text-darker',
      }))}
    />
  );
}

export function Rows({
  rows,
  onSeek,
}: {
  rows: DetailRow[];
  onSeek?: (index: number) => void;
}) {
  const items: NormalizedRow[] = rows.map((r) => {
    const idx = r.seek;
    const interactive = idx != null && onSeek != null;
    return {
      key: r.k,
      label: r.k,
      valueClassName: cn('truncate text-right font-mono', toneClass(r.tone)),
      value: interactive ? (
        <button
          type="button"
          onClick={() => onSeek(idx)}
          className="max-w-full cursor-pointer truncate rounded text-right underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ds-brand-subtler"
        >
          {r.v}
        </button>
      ) : (
        r.v
      ),
    };
  });
  return (
    <RowDl
      className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 ds-text-body-xs-medium"
      items={items}
    />
  );
}
