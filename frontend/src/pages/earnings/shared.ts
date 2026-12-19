import { n } from "../../lib/figures";
import type { EarningsData, EarningsMachine, EarningsRange, Money } from "../../api/earnings";
import type { Language } from "../../i18n";
import { formatMoney, ltr } from "../../lib/format";

export const DEFAULT_RANGE: EarningsRange = "30";

/** The number in a decimal string (display only), shared with the rest of the panel. */
export { n };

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
