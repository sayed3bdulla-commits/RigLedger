// Mirrors backend/app/services/home.py (GET /api/dashboard/home). Decimal values travel as strings.
import { api } from "./client";
import type { EstimateSource } from "./project";
import type { Section } from "../section";

/** Added-up machine rows of one day (or the month to date), as the reports page reads them. */
export interface HomeDay { revenue: string; rental: string; mining: string; electricity: string; kwh: string; net: string; /** Part estimated from an entered hashrate. */ estimated?: string }
/** A card (GPU side) or a machine (ASIC side); "pool" is the shared costs, always last. */
export interface HomeSeries { key: string; name: string; index: number }
export interface PowerCard {
  /** Not unique: cards with no asset of their own in one machine share "device:<id>". */
  key: string; name: string; device: string;
  watts: string | null; share: string | null; kwh_today: string; cost_today: string;
  /** Null while running; the last reading's time once stopped (still null if it never read). */
  stopped_since: string | null;
  /** An ASIC with no power sensor: the watts entered for it stand in. */
  estimated?: boolean;
}
/** One card (or ASIC machine) over the chart's range: what it does now, its share of hours rented
 *  and mining, and its average day from each (income split equally between a machine's cards). */
export interface SourceItem {
  key: string; name: string; mode: "rented" | "mining" | "idle" | "stopped"; days: number;
  rental_usd: string; mining_usd: string; rental_pct: string; mining_pct: string;
  rental_per_day: string; mining_per_day: string; net_per_day: string;
  /** The part of mining_usd estimated from an entered hashrate. */
  estimated_usd?: string;
}
export interface HomeView {
  today: HomeDay | null; yesterday: HomeDay | null; month: HomeDay; as_of: string;
  series: HomeSeries[];
  daily: { day: string; values: Record<string, string> }[];
  period_totals: Record<string, string>;
  power: { cards: PowerCard[]; watts_now: string; kwh_today: string; cost_today: string };
  /** What a whole day brings at the current pace (rentals as received, mining as measured); null when nothing runs. */
  expected_day: string | null;
  /** A whole day of electricity at the current draw, and expected_day less it (what the chart's net would show). */
  expected_electricity_day?: string | null;
  expected_net_day?: string | null;
  /** What each machine of this side does now, by device id. */
  machine_modes: Record<string, SourceItem["mode"]>;
  /** Each machine's part of expected_day, by device id; a machine with no figure is left out. */
  machine_per_day?: Record<string, string>;
  /** Machines whose machine_per_day is estimated from their entered hashrate (labelled «تقديري»). */
  machine_per_day_estimate?: string[];
  /** Where each estimated machine's hashrate came from, by device id. */
  machine_per_day_estimate_source?: Record<string, EstimateSource | null>;
  /** expected_day includes such an estimate. */
  expected_day_estimate?: boolean;
  sources: { rental_usd: string; mining_usd: string; estimated_usd?: string; items: SourceItem[] };
  note: "revenue_split_equally";
}
export const HOME_WINDOWS = [7, 30, 90] as const;
export type HomeWindow = (typeof HOME_WINDOWS)[number];
export const POOL_KEY = "pool";

export const homeApi = {
  view: (kind: Section, days: HomeWindow) => api<HomeView>(`/api/dashboard/home?kind=${kind}&days=${days}`),
};
