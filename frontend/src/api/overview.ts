// Mirrors GET /api/overview (spec.md "New API contracts"). Money travels as decimal strings and is
// only formatted for display.
import type { Section } from "../section";
import { api } from "./client";

export type Money = string;
/** Where a machine's money comes from. */
export type Source = "clore" | "mining" | "salad" | "none";
/** What a machine is doing now. */
export type State = "rented" | "mining" | "salad" | "idle" | "stopped";

export interface OverviewData {
  kind: Section; as_of: string; today: string;
  /** The signed-in user's partner, when the user is linked to one. */
  me: { partner_id: number | null; name: string | null };
  hero: {
    /** This month to date, the whole side. net = after electricity (and fees, expenses). mine = me's part (null if not
     *  linked). unassigned_net = the part of net that belongs to no partner (a machine in no project, for one). */
    month: { revenue: Money; electricity: Money; net: Money; mine: Money | null; unassigned_net: Money };
    /** Capital of all live projects of the side vs. net recovered so far (same rule as the projects page). */
    recovery: {
      capital: Money; recovered: Money; remaining: Money; recovered_pct: string | null; days_left: number | null; avg_daily: Money;
      mine: null | { capital: Money; recovered: Money; remaining: Money; recovered_pct: string | null };
    };
    /** From the start of the books. */
    lifetime: { revenue: Money; electricity: Money; net: Money; since: string | null; mine: Money | null; unassigned_net: Money };
    /** Owed to partners on ended months and still unpaid (dues page open_usd). */
    open_due: Money; open_count: number;
  };
  /** Income before electricity, like the screenshots' strip. */
  /** `estimate`: the pace counts a rate that is not money received (Salad's average, an entered hashrate). */
  kpis: { per_hour: Money | null; per_day: Money | null; last_24h: Money; last_7d: Money; online: number; machines: number; estimate: boolean };
  pulse: {
    /** The last 7 days, oldest first, today last. */
    days: { day: string; revenue: Money; electricity: Money; net: Money }[];
    balance: { usd: Money | null; parts: { platform: "clore" | "salad"; usd: Money | null; read_at: string | null }[] };
  };
  fleet: { key: string; device_id: number; name: string; source: Source; state: State; per_hour: Money | null; since: string | null }[];
  projections: { day: Money | null; month: Money | null; net_day: Money | null; top: null | { key: string; name: string; per_day: Money } };
}

export const overviewApi = {
  get: (kind: Section) => api<OverviewData>(`/api/overview?kind=${kind}`),
};
