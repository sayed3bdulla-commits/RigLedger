// Mirrors GET /api/earnings (spec.md "New API contracts"). Decimal values travel as strings.
import { api } from "./client";
import type { Section } from "../section";

export type Money = string;
/** Where a machine's money comes from; the same words as the UI kit's SourceTag. */
export type EarningsSource = "clore" | "mining" | "salad" | "none";
/** What a machine does now; the same words as the UI kit's StatusDot. */
export type EarningsState = "rented" | "mining" | "salad" | "idle" | "stopped";

/** The periods the page offers, as the query sends them. */
export const EARNINGS_RANGES = ["7", "30", "90", "365", "all"] as const;
export type EarningsRange = (typeof EARNINGS_RANGES)[number];

/** A day of the 30 days' grid: its net (after electricity) and gross, null with no row that day. */
export interface ConsistencyDay { day: string; net: Money | null; gross?: Money | null; state?: "profit" | "loss" | "empty" | "today" }

/** Income before electricity (gross) and after it (net). */
export interface Pair { gross: Money; net: Money }

/** A card (GPU side, "card:<ident>") or a machine ("device:<id>"); `index` fixes its colour. */
export interface EarningsSeries { key: string; name: string; index: number; source: EarningsSource }

export interface EarningsMachine {
  key: string; device_id: number; name: string; source: EarningsSource; coin: string | null; state: EarningsState;
  per_hour: Money | null; d1: Money; d7: Money; d30: Money;
  /** The last 30 days: kWh, its cost, and the income less it. */
  kwh_30: string; electricity_30: Money; net_30: Money;
  uptime_pct: string | null;
}

export interface EarningsData {
  kind: Section; as_of: string; range: 7 | 30 | 90 | 365 | "all"; from: string; to: string;
  kpis: { per_hour: Money | null; d1: Money; d7: Money; d30: Money; lifetime: Money; net_per_day: Money | null };
  series: EarningsSeries[];
  /** Per day of the range, per series key. A series with no figure that day may be left out. */
  daily: { day: string; gross: Record<string, Money>; net: Record<string, Money> }[];
  totals: { gross: Record<string, Money>; net: Record<string, Money> };
  projections: {
    current: { d1: Pair; d7: Pair; d30: Pair; year: Pair };
    /** The average of the last completed days (up to 7); `days` says how many. */
    recent: { days: number; d1: Pair; d7: Pair; d30: Pair; year: Pair };
  };
  consistency: {
    /** The last 30 days, oldest first; net null = no row that day. Today is last, as "today". */
    days: ConsistencyDay[];
    best: null | { day: string; net: Money };
    average: Money | null; earning_days: number; recorded_days: number;
  };
  machines: EarningsMachine[];
  /** For the machines asked, except the bill still due: the side's own, as `side_wide` says. */
  electricity: { month_kwh: string; month_cost: Money; bill_due: Money; side_wide?: boolean; tariff_usd_per_kwh: Money | null };
}

/** The query for a side and period, and for some of its machines only (their series keys); none or
 *  an empty list means every machine. An unknown key is refused (422 unknown_device). */
export function earningsUrl(kind: Section, range: EarningsRange, devices: string[] = []): string {
  const q = new URLSearchParams({ kind, range });
  if (devices.length) q.set("devices", devices.join(","));
  return `/api/earnings?${q.toString().replace(/%3A/g, ":").replace(/%2C/g, ",")}`;
}

export const earningsApi = {
  view: (kind: Section, range: EarningsRange, devices: string[] = []) => api<EarningsData>(earningsUrl(kind, range, devices)),
};
