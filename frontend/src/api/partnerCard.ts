// Mirrors backend/app/services/partner_card.py. Money arrives as decimal strings, dates as ISO days.
import type { Section } from "../section";
import { api } from "./client";
import type { Money, TransactionKind } from "./partners";

export type PriceCurrency = "USD" | "LOCAL";

/** The statement's capital recovery (backend `project._recovery`). */
export interface CardRecovery {
  capital: Money; recovered: Money; remaining: Money; recovered_pct: string | null;
  recent_net: Money; recent_days: number; avg_daily: Money; days_left: number | null;
}

/** A price per kWh as it was set, its dollars a kWh (null: a local-currency price with no rate stored) and its first day. */
export interface CardPrice { amount: Money; currency: PriceCurrency; usd_per_kwh: Money | null; since: string }

/** Where a project's price today comes from: its own price, their price for all projects, or the panel's tariff. */
export type PriceSource = "own" | "all" | "tariff";

export interface PartnerCardData {
  id: number; name: string; code: string;
  /** This partner's row of the partners statement from the start (the partners page's own figures). */
  totals: Record<"contributed" | "revenue" | "fees" | "electricity" | "expenses" | "net" | "paid" | "owed" | "price_diff", Money> & {
    /** The part of revenue and net (estimated) and of owed (estimated_owed) that is mining estimated from an entered hashrate. */
    estimated?: Money; estimated_owed?: Money;
    /** Their part of a real electricity bill's gap: in electricity and net (the period) and in owed (all time). */ electricity_bill?: Money; electricity_bill_owed?: Money;
  };
  recovery: CardRecovery;
  /** The ended months still open (each paid on its own on the dues page), oldest first. */
  open_months?: { month: string; open_usd: Money }[];
  /** Their realized net a day, the last 30 business days, oldest first, zero-filled. */
  daily: { day: string; net: Money }[];
  projects: { id: number; name: string; contributed: Money; percent: string; net: Money; owed: Money; estimated_owed?: Money; /** Their part of a real bill's gap, inside net and owed. */ electricity_bill?: Money }[];
  electricity: {
    /** Their price for all their projects; null: none (each project pays its own price, else the tariff). */
    price: CardPrice | null;
    /** Each of their projects on this side: the price that applies today (null: the tariff) and where it comes from. */
    projects: { id: number; name: string; price: CardPrice | null; applies: PriceSource }[];
    tariff_usd_per_kwh: Money | null;
    /** USD for one unit of the local currency, the latest stored rate. */
    local_usd: Money | null;
    /** The last one set first. `project_id` null: for all their projects. `amount: null` means the panel's tariff
     *  (all projects, or a project row with `use_tariff`) or back to their price for all projects (a project row
     *  without it) from that day. */
    history: { effective_from: string; amount: Money | null; currency: PriceCurrency; project_id: number | null; project: string | null; use_tariff: boolean }[];
    /** What they would have paid at the real tariff minus what they paid, over their priced days. */
    saved_usd: Money;
  };
  /** Their last 5 payments (not voided), newest first. */
  payments: { id: number; occurred_on: string; amount_usd: Money; kind: TransactionKind; project: string | null }[];
}

/** What a change asks for: a price (the default when an amount is sent), the panel's tariff (a project alone, even
 *  while a price for all is set) or, for a project, their price for all projects. */
export type PriceMode = "price" | "tariff" | "follow_all";

/** `project_id` null: for all their projects. No mode and no amount: all of them back to the panel's tariff. */
export interface PriceBody { amount: string | null; currency: PriceCurrency; kind: Section; project_id: number | null; mode?: PriceMode }

export const partnerCardApi = {
  card: (id: number, kind: Section) => api<PartnerCardData>(`/api/partners/${id}/card?kind=${kind}`),
  /** From today. The action password goes in the header, asked for by the gate when the server wants it. */
  setPrice: (id: number, body: PriceBody) =>
    api<PartnerCardData>(`/api/partners/${id}/electricity-price`, { method: "POST", body }),
};
