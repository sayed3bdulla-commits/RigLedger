import type { EarningsData, EarningsMachine, EarningsRange, Money } from "../../api/earnings";
import type { Language } from "../../i18n";
import { formatMoney, locale, ltr } from "../../lib/format";

export const REFRESH_MS = 60_000;
export const DEFAULT_RANGE: EarningsRange = "30";
/** Shared-pool expenses: a series of their own on the net side (home.view's "pool"), never a machine. */
export const POOL_KEY = "pool";

export const n = (v: string | null | undefined) => Number(v ?? 0);

// The amounts carry at most 8 decimals and stay far below 1e6, so a float sum is off by less than
// 1e-9: fixed to 8 places it is the exact decimal again. Display only; the books stay in the backend.
export const addMoney = (values: Array<Money | null | undefined>): Money =>
  values.reduce((sum, v) => sum + n(v), 0).toFixed(8);

/** A number for reading, in the panel's locale (Western digits in Arabic). */
export function formatNumber(value: string | number, lang: Language, digits = 0): string {
  return new Intl.NumberFormat(locale(lang), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(Number(value));
}

/** A rate an hour: three decimals, since a card earns a few cents an hour. */
export const formatRate = (value: Money, lang: Language) => formatMoney(value, lang, 3);

/** A busy Salad machine's rate is Salad's average for its card, not money received: an estimate. */
export const rateIsEstimate = (m: EarningsMachine) => m.source === "salad" && m.per_hour !== null && n(m.per_hour) > 0;

/** "17/12": the short day under a chart. */
export const shortDay = (day: string) => `${Number(day.slice(8, 10))}/${Number(day.slice(5, 7))}`;

/** "12.5%" from a decimal string, or a dash. */
export const percent = (v: string | null | undefined) =>
  v === null || v === undefined ? "—" : ltr(`${Number(v).toFixed(Number(v) % 1 === 0 ? 0 : 1)}%`);

/** The reports export for what the page shows: the exact days of the loaded range, or before they
 *  arrive the report's own preset for the same period (90 days and a year have none, so they wait). */
const PRESETS: Partial<Record<EarningsRange, string>> = { "7": "last_7_days", "30": "last_30_days", all: "all" };
export const EXPORT_FORMATS = ["csv", "xlsx", "pdf"] as const;
export type ExportFormat = (typeof EXPORT_FORMATS)[number];
export function exportHref(range: EarningsRange, kind: string, data: EarningsData | undefined, lang: Language, format: ExportFormat): string | undefined {
  const q = new URLSearchParams();
  if (data && String(data.range) === range) {
    q.set("from", data.from);
    q.set("to", data.to);
  } else if (PRESETS[range]) {
    q.set("preset", PRESETS[range]!);
  } else {
    return undefined;
  }
  q.set("kind", kind);
  q.set("format", format);
  q.set("lang", lang);
  return `/api/reports/daily/export?${q}`;
}
