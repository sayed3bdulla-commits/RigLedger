import type { TFunction } from "i18next";

import type { RentalCard } from "../../api/market";
import type { DemandPoint, DemandRange, DemandTier } from "../../api/salad";
import type { Language } from "../../i18n";
import { formatMoney, locale } from "../../lib/format";
import { panelZone } from "../../lib/panel";

export const RANGES: DemandRange[] = ["24h", "7d", "30d", "180d", "365d"];
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
export const RANGE_MS: Record<DemandRange, number> = { "24h": DAY, "7d": 7 * DAY, "30d": 30 * DAY, "180d": 180 * DAY, "365d": 365 * DAY };
/** Up to 30 days the panel keeps a reading an hour; longer ranges come one point a day. */
export const isDaily = (r: DemandRange) => r === "180d" || r === "365d";

/** The KPI edge and the bar colour of a demand tier. The bar colours keep 3:1 against the panel (the
 *  darker amber of warning text, not the light KPI edge), and "low" is hatched as well, so the tier
 *  never rests on colour alone. */
export const TIER_ACCENT: Record<DemandTier, "green" | "amber" | "red"> = { high: "green", mid: "amber", low: "red" };
export const TIER_COLOR: Record<DemandTier, string> = { high: "var(--gp-good)", mid: "var(--gp-warn)", low: "var(--gp-bad)" };
/** The SVG pattern that hatches a "low" bar (drawn once by the chart). */
export const LOW_PATTERN = "dm-low-hatch";

/** «مرتفع / متوسط / منخفض»; a dash for a tier Salad didn't give (or a new one the panel doesn't know). */
export const tierWord = (t: TFunction, tier: DemandTier | null | undefined) =>
  tier && tier in TIER_COLOR ? t(`demandPage.tier.${tier}`) : "—";

const n = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));

/** A price an hour: cents and a tenth, since most cards earn well under a dollar an hour. */
export const hourMoney = (v: number | string | null | undefined, lang: Language) =>
  v === null || v === undefined ? "—" : formatMoney(typeof v === "number" ? v.toFixed(6) : v, lang, 3);
export const dayMoney = (v: number | null, lang: Language) => (v === null ? "—" : formatMoney(v.toFixed(6), lang));

/** A loss worth showing in red: at least half a cent. */
export const isLossDay = (v: number | null) => v !== null && v <= -0.005;

// ---- «أفضل خيار لهذا الكرت»

export type OptionKey = "salad" | "clore";
export interface Option { key: OptionKey; grossDay: number | null; netDay: number | null; gross30: number | null; net30: number | null }

/** Clore's fair price an hour for a card, null when Clore lists none. */
export const clorePrice = (card: RentalCard | undefined) => card?.platforms.find((p) => p.platform === "clore")?.median ?? null;

/** Electricity a day at a power draw (W) and a price ($/kWh); unknown when either is. */
export function powerDay(watts: number | null, price: number | null): number | null {
  return watts === null || price === null || !(watts >= 0) || !(price >= 0) ? null : (watts / 1000) * 24 * price;
}

/** Each way to rent one card out, a day and 30 days, before and after the electricity it draws (the
 *  same card, so the same draw for both): Salad at its average rate and Clore at its price for every
 *  hour of the day. The best is the highest after electricity (the same order as before it, since
 *  the draw is the same); when even that one loses after electricity, none is best. Clore's price is
 *  what the renter pays, so its host fee (`cloreFee`, a percent) comes off it, before electricity
 *  too; null when it isn't known. Salad's rate is already what reaches the machine's owner. Estimates. */
export function bestOptions({ saladHour, cloreHour, cloreFee = null, powerDay }: {
  saladHour: number | null; cloreHour: number | null; cloreFee?: number | null; powerDay: number | null;
}): { options: Option[]; best: OptionKey | null; allLose: boolean } {
  const gross: Record<OptionKey, number | null> = {
    salad: saladHour === null ? null : saladHour * 24,
    clore: cloreHour === null ? null : cloreHour * 24 * (1 - (cloreFee ?? 0) / 100),
  };
  const options = (["salad", "clore"] as const).map((key): Option => {
    const g = gross[key];
    const net = g === null || powerDay === null ? null : g - powerDay;
    return { key, grossDay: g, netDay: net, gross30: g === null ? null : g * 30, net30: net === null ? null : net * 30 };
  });
  let best: Option | null = null;
  for (const o of options) if (o.grossDay !== null && (!best || o.grossDay > best.grossDay!)) best = o;
  const allLose = best !== null && isLossDay(best.netDay);
  return { options, best: allLose ? null : best?.key ?? null, allLose };
}

// ---- «الطلب وفرصة الربح»

export interface ChartRow { at: string | null; pct: number | null; tier: DemandTier | null; avg: number | null; top25: number | null }

const dayParts = new Map<string, Intl.DateTimeFormat>();
/** A day number in the panel's time zone, for one-a-day points: the calendar day there (daylight
 *  saving included), counted from 1970-01-01. */
export function dayNumber(iso: string, zone = panelZone()): number {
  let f = dayParts.get(zone);
  if (!f) {
    f = new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
    dayParts.set(zone, f);
  }
  const p = Object.fromEntries(f.formatToParts(new Date(iso)).map((x) => [x.type, x.value]));
  return Math.round(Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day)) / DAY);
}

/** The chart's bars in time order. Where readings are missing (the panel was off, or Salad didn't
 *  answer) empty slots keep the gap's width instead of joining the two sides. */
export function chartRows(points: DemandPoint[], range: DemandRange): ChartRow[] {
  const rows: ChartRow[] = [];
  const cap = isDaily(range) ? 366 : 24 * 31; // never more slots than the range holds
  let prev: DemandPoint | null = null;
  for (const p of points) {
    if (prev) {
      const missing = isDaily(range) ? dayNumber(p.at) - dayNumber(prev.at) - 1
        : Math.round((Date.parse(p.at) - Date.parse(prev.at)) / HOUR) - 1;
      for (let i = 0; i < Math.min(missing, cap); i++) rows.push({ at: null, pct: null, tier: null, avg: null, top25: null });
    }
    rows.push({ at: p.at, pct: n(p.demand_pct), tier: p.tier, avg: n(p.avg), top25: n(p.top25) });
    prev = p;
  }
  return rows;
}

/** The stored history starts after the range does (the panel began reading later): more than two
 *  slots short, so a reading a few minutes late is not "short". */
export function historyShort(points: DemandPoint[], range: DemandRange, now = Date.now()): boolean {
  if (!points.length) return true;
  const slot = isDaily(range) ? DAY : HOUR;
  return Date.parse(points[0].at) - (now - RANGE_MS[range]) > 2 * slot;
}

/** A point's time on the axis: the hour for a day's range, the day and hour up to a month, the day after. */
export function axisTime(iso: string, range: DemandRange, lang: Language): string {
  const opts: Intl.DateTimeFormatOptions = range === "24h" ? { hour: "2-digit", minute: "2-digit" }
    : isDaily(range) ? { day: "numeric", month: "short" } : { day: "numeric", month: "short", hour: "2-digit" };
  return new Intl.DateTimeFormat(locale(lang), { ...opts, timeZone: panelZone() }).format(new Date(iso));
}
