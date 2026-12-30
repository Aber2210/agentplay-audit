/**
 * Chart palette for the Session Explorer's tokens (CSS variables so light and
 * dark flip without a `dark:` prefix or JS theme state).
 *
 * Identity (`SERIES`, fixed slot order, never cycled) + `SERIES_OTHER` tail grey,
 * single-series `PRIMARY`/`PRIMARY_ACCENT`, and reserved `STATUS` state tokens.
 */

/** Categorical identity slots. Fixed order — assign in sequence, never cycle. */
export const SERIES = [
  'var(--ds-series-1)',
  'var(--ds-series-2)',
  'var(--ds-series-3)',
  'var(--ds-series-4)',
  'var(--ds-series-5)',
  'var(--ds-series-6)',
  'var(--ds-series-7)',
  'var(--ds-series-8)',
] as const;

/** Everything past slot 8, and the de-emphasised rest in an emphasis chart. */
export const SERIES_OTHER = 'var(--ds-series-other)';

/** Single series, and the "one hue + grey" emphasis chart. */
export const PRIMARY = 'var(--ds-brand-subtler)';
/** Active dot ring and other accents that sit on top of PRIMARY. */
export const PRIMARY_ACCENT = 'var(--ds-brand-subtle)';

/**
 * Reserved state colours. Never reuse one of these as "series 4" — a status
 * colour must only ever mean its state, and always ships with an icon or label.
 */
export const STATUS = {
  good: 'var(--ds-success-default)',
  info: 'var(--ds-blue-default)',
  warning: 'var(--ds-warning-default)',
  critical: 'var(--ds-danger-default)',
} as const;
