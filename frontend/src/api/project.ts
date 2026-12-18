// Mirrors backend/app/api/project.py. Decimal values travel as strings.
import { api } from "./client";

/** Where an estimate's hashrate came from (backend hashrate_estimate.label): the owner's entered
 *  figure, the machine's own learned real hashrate, or its card model's published reference (with
 *  the model and who published it). */
export interface EstimateSource {
  source: "entered" | "measured" | "reference";
  model?: string | null;
  site?: string | null;
}

export interface ProjectPartner {
  id: number; code: string; name: string; contributed_usd: string; percent: string;
  net_usd: string; estimated_usd: string; paid_out_usd: string; price_diff_usd?: string; balance_usd: string;
}
export interface PartnerTotal { id: number; name: string; contributed_usd: string; net_usd: string; paid_out_usd: string; price_diff_usd?: string; balance_usd: string; shown?: { net: string; paid: string; price_diff: string; owed: string } }
export interface MoneyFlow {
  rental: string; mining: string; revenue: string; fees: string; electricity: string; expenses: string;
  net: string; mining_unconfirmed?: string; /** The part of mining_unconfirmed estimated from an entered hashrate. */ mining_estimated?: string; estimated_revenue: string; expenses_by_category: Record<string, string>;
}
export type EarningBasis = "measured" | "expected" | "owner" | "hashrate_estimate";
export interface RentalMoney {
  started_at: string; expected_end_at: string | null; price_per_day: string | null; currency: string | null;
  usd_per_day: string | null; usd_per_hour: string | null;
  /** What really reached the wallet over the last day, as a day's worth. */
  received_per_day_usd?: string | null; received_hours?: string | null;
}
export interface RigNow {
  id: number; name: string; state: string; /** Last reading of a machine that has stopped reporting. */ stopped_since?: string | null; rental: RentalMoney | null; max_temp_c: string | null; rated_power_w?: number | null;
  mining_usd_per_day?: string | null; mining_basis?: EarningBasis | null; mining_days?: number | null;
  /** Where an estimated figure's hashrate came from (mining_basis "hashrate_estimate"). */
  mining_estimate?: EstimateSource | null;
  power_w: string | null; load_percent: string | null; hashrate?: string | null;
}
export interface Project {
  id: number; name: string; capital_usd: string; partners: ProjectPartner[]; all_time: MoneyFlow; month: MoneyFlow;
  recovered_percent: string; rigs: RigNow[]; device_ids: number[]; card_ids: number[];
  /** True while something the figures need is missing; `missing` names it. */
  incomplete?: boolean; missing?: ("contributions" | "purchase_price")[];
  /** Anything on the books. */
  has_history?: boolean;
  /** Archived (sold, thrown away, broken): out of every current figure, kept and restorable. */
  archived_at?: string | null;
  /** Deleted for good, still listed while it owes its partners or its electricity. */
  deleted_at?: string | null;
  /** On the archived list: the cards it held when it was archived. */
  archived_cards?: { id: number; name: string }[];
}
export interface Assignable { kind: "device" | "card"; id: number; name: string; project_id: number | null }
export interface Overview {
  projects: Project[]; capital_usd: string; all_time: MoneyFlow; month: MoneyFlow; partners: PartnerTotal[];
  assignable: Assignable[]; unassigned: Assignable[]; has_tariff: boolean; wallet_project_id?: number | null;
  /** How many are archived (or deleted and still owing), on GET /api/projects?archived=1. */
  archived_count?: number;
}
export interface ProjectInput {
  name: string; partners: { partner_id?: number; name: string; amount_usd: string }[]; device_ids: number[]; card_ids: number[]; kind?: "gpu" | "asic";
}
export interface WalletRow { currency: string; balance: string; usd_rate: string | null; rate_at: string | null; usd: string | null }
export interface Credit { id: number; at: string; amount: string; currency: string; usd: string | null; excluded: boolean }
export interface WalletShare { id: number; name: string; coins: Record<string, string>; usd: string }
export interface WalletShares {
  partners: WalletShare[]; received: Record<string, string>; held: Record<string, string>;
  withdrawn: Record<string, string>; unassigned: Record<string, string>;
}
export interface HoldingsPartner {
  id: number; name: string; coins: Record<string, string>;
  book_usd: string; now_usd: string; difference_usd: string; realised_usd: string;
}
/** Unsold coins, for display: what they were booked at, what they are worth now, and the gap. */
export interface Holdings {
  partners: HoldingsPartner[];
  prices: Record<string, { avg_arrival: string | null; now: string | null }>;
  totals: { book_usd: string; now_usd: string; difference_usd: string; realised_usd: string };
  /** Coins held outside the Clore wallet (a pool's coins), whose sale is entered by hand. */
  outside?: string[];
  /** This side's latest sales: the panel's at the market price when coins left Clore, or the owner's. */
  sales?: HoldingSale[];
}
export interface HoldingSale {
  id: number; sold_on: string; left_at: string | null; auto: boolean; amount: string; currency: SaleCurrency;
  coins: Record<string, string>; book_usd: string; proceeds_usd: string; difference_usd: string;
}
export interface Wallets { read_at: string | null; wallets: WalletRow[]; total_usd: string; credits: Credit[]; shares?: WalletShares; sales?: WalletSales; holdings?: Holdings }
export type SaleCurrency = "USD" | "BHD";
export interface SalePartner { id: number | null; name: string | null; coins: Record<string, string>; book_usd: string; proceeds_usd: string }
export interface WalletSales {
  partners: HoldingsPartner[];
  pending: Record<string, string>; no_price: string[];
  sales: {
    id: number; sold_on: string; created_at: string; amount: string; currency: SaleCurrency; usd_amount: string; market_usd: string;
    undone: boolean; can_undo: boolean; partners: SalePartner[];
    auto?: boolean; left_at?: string | null; coin?: string | null; units?: string | null;
  }[];
}
export interface HistoryPoint { gpu: number; at: string; temp_c: number | null; power_w: number | null; util: number | null }
export interface ElectricitySummary {
  month: string; days: { day: string; kwh_measured: string; kwh_estimated: string; cost_usd: string }[];
  kwh_measured: string; kwh_estimated: string; cost_usd: string; tariff_usd_per_kwh: string | null; bhd_usd: string | null;
  now_w: string | null; projected_month_usd: string | null; overhead_w: string;
  today?: EnergyUse; yesterday?: EnergyUse; this_month?: EnergyUse; avg_kwh_per_day?: string | null; projected_month_kwh?: string | null;
  machines?: MachineUse[]; recent_days?: (EnergyUse & { day: string })[]; months?: (EnergyUse & { month: string })[];
}
export interface EnergyUse { kwh: string; kwh_estimated: string; cost_usd: string }
export interface MachineUse {
  id: number; name: string; now_w: string | null; today: EnergyUse; yesterday: EnergyUse; this_month: EnergyUse;
  avg_kwh_per_day: string | null; measured_hours_today: string | null; first_reading_at: string | null;
}
/** The electricity page (GET /api/electricity/overview): one side, figures as the dashboard,
 *  reports and partners pages have them. Keys are "device:<id>", in the dashboard's machine order. */
/** The electricity chart's windows: the last days up to today, or every day from the side's first. */
export const ELECTRICITY_WINDOWS = [1, 7, 30, 90, "all"] as const;
export type ElectricityWindow = (typeof ELECTRICITY_WINDOWS)[number];
export interface ElectricityOverview {
  as_of_day: string; now_w: string | null;
  /** The window these days answer (the one asked for). */
  window?: ElectricityWindow;
  today: { kwh: string; cost_usd: string };
  month: { kwh: string; kwh_estimated: string; cost_usd: string; income_usd: string; share_pct: string | null; cost_bhd: string | null };
  projection: { kwh: string | null; usd: string | null; bhd: string | null };
  bhd_usd: string | null; tariff_usd_per_kwh: string | null;
  series: { key: string; name: string; index: number }[];
  daily: { day: string; kwh: Record<string, string>; cost: Record<string, string> }[];
  period_totals: { kwh: Record<string, string>; cost: Record<string, string> };
  machines: {
    key: string; id: number; name: string; index: number; now_w: string | null; today_kwh: string; today_cost_usd: string;
    month_kwh: string; month_kwh_estimated: string; month_cost_usd: string; month_income_usd: string; share_pct: string | null;
    avg_kwh_per_day: string | null; measured_hours_today: string | null; first_reading_at: string | null;
  }[];
  /** «التكلفة» is the real bill where one covers the period: the panel's figure plus the gap. */
  bill: {
    project_id: number; project: string; kwh: string; cost_usd: string; paid_usd: string; due_usd: string;
    panel_cost_usd?: string; gap_usd?: string; partners?: BillPartnerChoice[];
  }[];
  bill_due_usd: string;
  bills?: ElectricityBill[];
}
export type BillCurrency = "USD" | "BHD";
export interface BillPartnerChoice { id: number; name: string; percent: string }
/** A project's real electricity bill (spec 2026-11-27, Part 3). A voided one has no gap. */
export interface ElectricityBill {
  id: number; project_id: number; project: string | null; period_start: string; period_end: string;
  amount: string; currency: BillCurrency; amount_usd: string; gap_usd: string | null; panel_usd: string | null;
  created_at: string; voided_at: string | null; void_reason: string | null;
  /** Live, but its project has no pool asset any more, so its gap can't land. */ not_landed?: boolean;
  partners: { partner_id: number; name: string | null; percent: string | null; gap_usd: string | null }[];
}
export interface BillInput { project_id: number; period_start: string; period_end: string; amount: string; currency: BillCurrency; partner_ids: number[] }
export interface BillPreview {
  project_id: number; period_start: string; period_end: string; amount: string; currency: BillCurrency;
  bill_usd: string; panel_usd: string; gap_usd: string;
  partners: { partner_id: number; name: string | null; percent: string; gap_usd: string; /** First put money in after the period. */ joined_after?: boolean }[];
}
export interface MarketCoin { code: string; usd: string; change_24h: string | null; as_of: string | null; stale: boolean }
export interface FxLatest { base: string; rate: string; as_of: string; source: string }

export const projectApi = {
  overview: (kind: "gpu" | "asic" = "gpu") => api<Overview>(`/api/projects?kind=${kind}`),
  saveProject: (id: number | null, body: ProjectInput) =>
    api<Overview>(id ? `/api/projects/${id}` : "/api/projects", { method: id ? "PUT" : "POST", body }),
  /** Out of every current figure, kept, and back with restoreProject; what it earned stays in its months. */
  archiveProject: (id: number) => api<Overview & { project_id: number; state: "archived" }>(`/api/projects/${id}/archive`, { method: "POST", body: {} }),
  restoreProject: (id: number) => api<Overview & { project_id: number; state: "active" }>(`/api/projects/${id}/restore`, { method: "POST", body: {} }),
  /** For good (action password). "deleted": nothing was on its books, it is gone; "marked": it stays,
   *  archived and marked deleted, until what it owes is paid. */
  deleteProject: (id: number) => api<Overview & { project_id: number; removed: "deleted" | "marked" }>(`/api/projects/${id}`, { method: "DELETE" }),
  /** Archived, and deleted ones still owing, newest first. */
  archived: (kind: "gpu" | "asic" = "gpu") => api<{ kind: "gpu" | "asic"; archived: true; projects: Project[] }>(`/api/projects?kind=${kind}&archived=1`),
  moveDevice: (projectId: number, deviceId: number, fromDay: string) =>
    api<Overview>(`/api/projects/${projectId}/move-device`, { method: "POST", body: { device_id: deviceId, from_day: fromDay } }),
  setMiningEstimate: (deviceId: number, usdPerDay: string) =>
    api(`/api/devices/${deviceId}/mining-estimate`, { method: "PUT", body: { usd_per_day: usdPerDay } }),
  wallets: (kind?: "gpu" | "asic") => api<Wallets>(kind ? `/api/wallets?kind=${kind}` : "/api/wallets"),
  setSaleAmount: (id: number, amount: string, currency: SaleCurrency) =>
    api(`/api/wallets/sales/${id}/amount`, { method: "POST", body: { amount, currency } }),
  recordCoinSale: (body: { kind: "gpu" | "asic"; coin: string; units: string; amount: string; currency: SaleCurrency }) =>
    api<{ id: number }>("/api/wallets/sales/coins", { method: "POST", body }),
  undoSale: (id: number) => api(`/api/wallets/sales/${id}/undo`, { method: "POST", body: { reason: "" } }),
  history: (deviceId: number, hours = 24) => api<{ points: HistoryPoint[] }>(`/api/monitoring/${deviceId}/history?hours=${hours}`),
  electricity: (kind: "gpu" | "asic" = "gpu") => api<ElectricitySummary>(`/api/electricity/summary?kind=${kind}`),
  electricityOverview: (kind: "gpu" | "asic", days: ElectricityWindow) => api<ElectricityOverview>(`/api/electricity/overview?kind=${kind}&days=${days}`),
  previewBill: (b: BillInput) => {
    const q = new URLSearchParams({ project_id: String(b.project_id), period_start: b.period_start, period_end: b.period_end, amount: b.amount, currency: b.currency });
    b.partner_ids.forEach((id) => q.append("partner_ids", String(id)));
    return api<BillPreview>(`/api/electricity-bills/preview?${q.toString()}`);
  },
  enterBill: (body: BillInput) => api<{ id: number }>("/api/electricity-bills", { method: "POST", body }),
  voidBill: (id: number, reason: string) => api(`/api/electricity-bills/${id}/void`, { method: "POST", body: { reason } }),
  setOverhead: (watts: number) => api("/api/electricity/overhead", { method: "PUT", body: { watts } }),
  fxLatest: () => api<FxLatest[]>("/api/fx/latest"),
  market: () => api<{ coins: MarketCoin[]; source: string }>("/api/market"),
};
