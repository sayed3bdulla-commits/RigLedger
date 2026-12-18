// Mirrors backend/app/schemas/partners.py. Money and percentages arrive as decimal
// strings and are only formatted for display — never parsed into floats for arithmetic.
import type { Section } from "../section";
import { api } from "./client";

export type Money = string;
export type AssetKind = "device" | "gpu_card" | "shared_pool";
export type OwnershipMethod = "fixed_percent" | "contribution";
export type TransactionKind = "withdrawal" | "distribution_paid" | "settlement" | "adjustment" | "fee";

export interface Partner { id: number; code: string; name: string; notes: string | null; is_active: boolean }
export interface Share { partner_id: number; percent: string }
export interface Asset {
  id: number; kind: AssetKind; name: string; ownership_method: OwnershipMethod;
  device_id: number | null; device_gpu_id: number | null; archived_at: string | null;
  current_shares: Share[]; current_since: string | null;
}
export interface Contribution {
  id: number; partner_id: number; asset_id: number; amount_usd: Money; contributed_on: string;
  description: string | null; corrects_id: number | null; created_at: string;
}
export interface OwnershipVersion { effective_from: string; method: OwnershipMethod; reason: string | null; shares: Share[] }
export interface Balance {
  partner_id: number; code: string; name: string; is_active: boolean;
  contributed_usd: Money; revenue_usd: Money; fees_usd: Money; electricity_usd: Money;
  expenses_usd: Money; net_realized_usd: Money; net_estimated_usd: Money;
  paid_out_usd: Money; balance_usd: Money;
}
export interface Transaction {
  id: number; partner_id: number; project_id: number | null; kind: TransactionKind; amount_usd: Money; occurred_on: string;
  reference: string | null; notes: string | null; voided_at: string | null; void_reason: string | null;
  /** A month's «تم الدفع»: the month paid (its 1st). */ due_month?: string | null;
}
export interface StatementPartner {
  id: number; name: string; revenue: Money; fees: Money; electricity: Money; expenses: Money; net: Money; paid: Money; price_diff?: Money; owed: Money; contributed: Money; unconfirmed: boolean;
  /** The part of revenue and net (the period) and of owed (all time) that is mining estimated from an entered hashrate. */
  estimated?: Money; estimated_owed?: Money;
  /** Their part of a real electricity bill's gap: in electricity and net (the period) and in owed (all time). */ electricity_bill?: Money; electricity_bill_owed?: Money;
  projects: { id: number; name: string; percent: string; contributed: Money; revenue: Money; electricity: Money; net: Money; month_net: Money; total_net: Money; paid_total: Money; price_diff?: Money; owed: Money; estimated?: Money; estimated_owed?: Money; electricity_bill?: Money; electricity_bill_owed?: Money }[];
  /** On a month's view: owed is that month's due; all_owed is all time; month is its line on the dues page. */
  all_owed?: Money;
  month?: null | Pick<DueLine, "due_usd" | "paid_usd" | "open_usd" | "status" | "paid_on" | "payment_id" | "lines"> & Partial<Pick<DueLine, "due_on" | "payments">>;
}
/** The money columns of a period, as the side's books and the hero have them (cents, half up). */
export type MoneyColumns = Record<"revenue" | "fees" | "electricity" | "expenses" | "net", Money>;
export interface Statement {
  from: string; to: string; partners: StatementPartner[];
  /** The whole side, the hero's figures: revenue − fees − electricity − expenses = net exactly. Column by
   *  column, totals + unassigned (+ price_diff on revenue and net) = side. */
  side?: MoneyColumns;
  /** The partners' coin revaluation, left out of their rows. */
  price_diff?: Money;
  /** What belongs to no partner (a machine in no project, for one). */
  unassigned?: MoneyColumns;
  totals: Record<"revenue" | "fees" | "electricity" | "expenses" | "net" | "paid" | "owed" | "contributed", Money> & { price_diff?: Money; estimated?: Money; estimated_owed?: Money; electricity_bill?: Money; electricity_bill_owed?: Money };
  projects: { id: number; name: string; capital_usd: Money; partners: { id: number; name: string; percent: string; contributed_usd: Money }[] }[];
  electricity: { project_id: number; project: string; kwh: string; cost_usd: Money; per_partner_usd: Money; partners: number; paid_usd: Money; due_usd: Money;
    /** What each partner is really charged (their own price or the tariff); the rest is charged to nobody. */
    charged?: { id: number; name: string; usd: Money }[]; uncharged_usd?: Money }[];
  electricity_payments: { id: number; project_id: number; amount_usd: Money; paid_on: string; reference: string | null; voided_at: string | null }[];
  /** Only on a month's view ("this month", "the month before", a whole month): which month, whether it runs, and what earlier months have open. */
  month?: { month: string; running: boolean; earlier_open_usd: Money;
    /** What the month's dues add to or take off its profit (owed, not net), signed as added. */
    adjustments?: { fee: Money; late: Money; loss: Money } };
}

/** What the partner pays per kWh in a project: its own price, their price for all, or the tariff. */
export interface PeriodPrice { source: "own" | "all" | "tariff"; usd_per_kwh: Money | null; bhd_per_kwh: Money | null }
/** How a set of cards worked, in days: rented + mining + stopped = the period's days gone (today as far as it has gone). */
export interface PeriodWork {
  rental_days: string; mining_days: string; idle_days: string; worked_days: string; elapsed_days: string; active_days: number;
  rental_pct: string | null; mining_pct: string | null; idle_pct: string | null;
}
export interface Recovery { capital: Money; recovered: Money; remaining: Money; recovered_pct: string | null; recent_net: Money; recent_days: number; avg_daily: Money; days_left: number | null }
export interface PeriodProject extends PeriodWork {
  id: number; name: string; percent: string; contributed: Money; capital_usd: Money;
  revenue: Money; rental_usd: Money; mining_usd: Money; fees: Money; electricity: Money; electricity_bhd: Money | null; expenses: Money; net: Money;
  owed: Money; paid_total: Money; recovery: Recovery;
  kwh: string; project_kwh: string;
  price: PeriodPrice; effective_usd_per_kwh: Money | null; effective_bhd_per_kwh: Money | null;
}
/** GET /api/partners/{id}/period: one partner over a period (the details window; the invoice adds to it). */
export interface PartnerPeriod {
  partner: { id: number; name: string; code: string }; kind: Section; from: string; to: string; as_of: string; today: string; running: boolean; days: number;
  totals: Record<"revenue" | "fees" | "electricity" | "expenses" | "net" | "paid" | "owed" | "contributed" | "price_diff" | "rental_usd" | "mining_usd" | "expenses_total", Money> & { electricity_bhd: Money | null };
  electricity: { kwh: string; project_kwh: string; cost_usd: Money; cost_bhd: Money | null; tariff_usd_per_kwh: Money | null; tariff_bhd_per_kwh: Money | null; effective_usd_per_kwh: Money | null; effective_bhd_per_kwh: Money | null; bhd_usd: Money | null };
  work: PeriodWork; recovery: Recovery; projects: PeriodProject[];
  expenses: { id: number; day: string; category: string; description: string; amount_usd: Money }[];
}
/** An invoice (services/invoice.py): the period is [from, to), from a 1st to the next 1st by default. */
export interface InvoiceData {
  partner: { id: number; name: string; code: string }; kind: Section; month: string; month_name: { ar: string; en: string };
  from: string; to: string; last: string; issued_on: string; number: string | null; days: number;
  status: "running" | "paid" | "open" | "loss"; whole_month: boolean;
  /** The month's due date (the 1st after it) and the days left to it (negative once past). */
  due_on?: string; days_left?: number;
  paid: null | { usd: Money; bhd?: Money | null; on: string | null; month: string };
  /** The month's own payments: parts, withdrawals before the due date (with the reason), the press that closed it. */
  payments?: MonthPayment[]; other_paid_usd?: Money;
  /** Changed after it was paid (its fee, a late reward): settled on a later month (negative: taken off there). */
  moved?: { month: string; month_name: { ar: string; en: string }; usd: Money } | null;
  /** What is still open on the month after its payments (only shown when something was paid). */
  open_usd?: Money | null; open_bhd?: Money | null;
  /** A saved invoice follows the books until voided; final: its month is paid. */
  final?: boolean; updated_at?: string;
  money: {
    rental_usd: Money; mining_usd: Money; revenue_usd: Money; fees_usd: Money; electricity_usd: Money; electricity_bhd: Money | null;
    /** Their part of a real bill's gap (negative: a credit); electricity_usd is the panel's part without it. */
    bill_usd?: Money; panel_electricity_bhd?: Money | null;
    /** The month's fixed platform and withdrawal fee, inside fees_usd (with the platform's own fees). */
    platform_fees_usd?: Money; fixed_fee_usd?: Money; fixed_fee_bhd?: Money | null;
    /** The same amounts in Bahraini dinars at the stored rate. */
    net_bhd?: Money | null; total_bhd?: Money | null;
    expenses_usd: Money; net_usd: Money; total_usd: Money;
    adjustments: { type: "price_diff" | "late" | "loss" | "moved"; month: string; amount_usd: Money }[];
  };
  electricity: PartnerPeriod["electricity"]; work: PeriodWork; recovery: Recovery;
  projects: (Pick<PeriodProject, "id" | "name" | "percent" | "kwh" | "electricity_bhd" | "price" | "rental_pct" | "mining_pct" | "worked_days" | "net">
    & Partial<Pick<PeriodProject, "revenue" | "rental_usd" | "mining_usd" | "electricity">>)[];
  expenses: PartnerPeriod["expenses"];
  bills?: { project: string; from: string; to: string; amount: Money; currency: string; bill_usd: Money; panel_usd: Money; percent: Money | null; gap_usd: Money }[];
}
/** One press paying a month: `early` when made before the due date, `closes` when it paid the rest. */
export interface MonthPayment { id?: number; on: string; amount_usd: Money; notes: string | null; early: boolean; closes: boolean }
/** A saved invoice: kept as it was issued. `automatic`: saved by itself when the month was paid. */
export interface SavedInvoice {
  id: number; number: string; kind: Section; partner_id: number; partner: string; month: string; month_name: { ar: string; en: string };
  from: string; to: string; issued_on: string; status: InvoiceData["status"]; total_usd: Money; net_usd: Money;
  voided_at: string | null; void_reason: string | null; automatic: boolean;
  live?: boolean; updated_at?: string | null;
}
/** The platform and withdrawal fee (services/dues.py): versions by month, a default and any partner's own. */
export type FeeMode = "fixed" | "percent" | "none";
export interface FeeRule { mode: FeeMode; value: string }
export interface FeeRules {
  kind: Section; running: string;
  versions: { from: string; default: FeeRule; partners: Record<string, FeeRule> }[];
  partners: { id: number; name: string | null }[];
}
export type DueStatus = "running" | "paid" | "open" | "loss" | "settled";
/** A line under a month's figure: «تعديل متأخر على شهر M» (late), «خصم خسارة شهر M» (loss), or on a loss month where it was taken off (moved). */
export interface DueLineItem { type: "late" | "loss" | "moved" | "fee"; month: string; amount_usd: Money }
/** One partner's month: due = profit + its lines (a paid month: as it was paid); open = due − paid. */
export interface DueLine {
  month: string; net_usd: Money; price_diff_usd: Money; profit_usd: Money; lines: DueLineItem[];
  due_usd: Money; paid_usd: Money; open_usd: Money; status: DueStatus; paid_on: string | null; payment_id: number | null; running: boolean;
  due_on: string; payments: MonthPayment[];
}
export interface DueMonth {
  month: string; running: boolean; from: string | null; to: string;
  /** Due on the 1st after the month; days_left counts down to it (negative once past). */
  due_on: string; days_left: number;
  partners: (DueLine & { id: number; name: string })[];
  electricity: { project_id: number; project: string; cost_usd: Money; paid_usd: Money; open_usd: Money; status: "running" | "open" | "paid" }[];
  total_due_usd: Money; total_open_usd: Money;
}
/** GET /api/dues: every month from the first due month, newest first; open_count and open_usd: what is open on ended months. */
export interface MonthlyDues { kind: Section; today: string; running: string; months: DueMonth[]; open_count: number; open_usd: Money }
export interface DeviceBrief { id: number; name: string; device_type: string; status: string }
export interface RecomputeResult {
  from: string; to: string; days: number; device_days: number;
  unallocated: Array<Record<string, string | number>>; flags: Record<string, number>;
}

export const partnersApi = {
  partners: () => api<Partner[]>("/api/partners"),
  createPartner: (body: { code: string; name: string; notes?: string }) =>
    api<Partner>("/api/partners", { method: "POST", body }),
  balances: (kind: Section) => api<Balance[]>(`/api/partners/balances?kind=${kind}`),
  assets: (kind: Section) => api<Asset[]>(`/api/assets?kind=${kind}`),
  createAsset: (body: { kind: AssetKind; name: string; ownership_method: OwnershipMethod; device_id?: number }) =>
    api<Asset>("/api/assets", { method: "POST", body }),
  devices: () => api<DeviceBrief[]>("/api/devices"),
  contributions: (assetId: number) => api<Contribution[]>(`/api/contributions?asset_id=${assetId}`),
  addContribution: (body: { partner_id: number; asset_id: number; amount_usd: string; contributed_on: string; description?: string }) =>
    api<Contribution>("/api/contributions", { method: "POST", body }),
  ownership: (assetId: number) => api<OwnershipVersion[]>(`/api/assets/${assetId}/ownership`),
  setOwnership: (assetId: number, body: { effective_from: string; method: OwnershipMethod; shares?: Record<string, string>; reason?: string }) =>
    api<OwnershipVersion>(`/api/assets/${assetId}/ownership`, { method: "POST", body }),
  transactions: (kind: Section) => api<Transaction[]>(`/api/partner-transactions?kind=${kind}`),
  addTransaction: (body: { partner_id: number; project_id?: number; kind: TransactionKind; amount_usd: string; occurred_on: string; reference?: string }) =>
    api<Transaction>("/api/partner-transactions", { method: "POST", body }),
  statement: (kind: Section, params: string) => api<Statement>(`/api/partners/statement?kind=${kind}&${params}`),
  settle: (partnerId: number, body: { kind: Section; occurred_on: string; amount_usd?: string }) =>
    api<Transaction[]>(`/api/partners/${partnerId}/settle`, { method: "POST", body }),
  undoTransaction: (id: number) => api<unknown>(`/api/partner-transactions/${id}/undo`, { method: "POST", body: {} }),
  payElectricity: (body: { project_id: number; paid_on: string; amount_usd?: string; reference?: string }) =>
    api<unknown>("/api/electricity-payments", { method: "POST", body }),
  undoElectricity: (id: number) => api<unknown>(`/api/electricity-payments/${id}/undo`, { method: "POST", body: {} }),
  voidTransaction: (id: number, reason: string) =>
    api<Transaction>(`/api/partner-transactions/${id}/void`, { method: "POST", body: { reason } }),
  recompute: (from: string, to: string) =>
    api<RecomputeResult>("/api/accounting/recompute", { method: "POST", body: { from, to } }),
  monthlyDues: (kind: Section) => api<MonthlyDues>(`/api/dues?kind=${kind}`),
  duesCount: (kind: Section) => api<{ open_count: number; open_usd: Money }>(`/api/dues/count?kind=${kind}`),
  /** No amount: all that is open (closes the month). Less: a part. On the running month: a withdrawal before the due date. */
  payMonth: (body: { kind: Section; partner_id: number; month: string; occurred_on?: string; amount_usd?: string; notes?: string }) =>
    api<Transaction[]>("/api/dues/pay", { method: "POST", body }),
  feeRules: (kind: Section) => api<FeeRules>(`/api/dues/fees?kind=${kind}`),
  setFeeRules: (body: { kind: Section; from_month: string; default: { mode: FeeMode; value?: string }; partners: Record<string, { mode: FeeMode; value?: string }> }) =>
    api<FeeRules>("/api/dues/fees", { method: "POST", body }),
  partnerPeriod: (kind: Section, partnerId: number, params: string) =>
    api<PartnerPeriod>(`/api/partners/${partnerId}/period?kind=${kind}&${params}`),
  invoicePeriod: (month: string) => api<{ month: string; from: string; to: string }>(`/api/invoices/period?month=${month}`),
  invoicePreview: (kind: Section, partnerId: number, from: string, to: string) =>
    api<InvoiceData>(`/api/invoices/preview?kind=${kind}&partner_id=${partnerId}&from=${from}&to=${to}`),
  invoices: (kind: Section, partnerId: number) => api<SavedInvoice[]>(`/api/invoices?kind=${kind}&partner_id=${partnerId}`),
  savedInvoice: (id: number) => api<SavedInvoice & { data: InvoiceData }>(`/api/invoices/${id}`),
  saveInvoice: (body: { kind: Section; partner_id: number; from: string; to: string }) =>
    api<SavedInvoice & { data: InvoiceData }>("/api/invoices", { method: "POST", body }),
  voidInvoice: (id: number, reason: string) => api<SavedInvoice>(`/api/invoices/${id}/void`, { method: "POST", body: { reason } }),
  /** A saved invoice's PDF: a plain link, so the browser downloads it with the session cookie. */
  invoicePdfUrl: (id: number, lang: string) => `/api/invoices/${id}/pdf?lang=${lang}`,
};

/** Accepts "1234", "1234.5", "0.00000001"; rejects floats in exponent form and negatives. */
export const AMOUNT_RE = /^\d{1,12}(\.\d{1,8})?$/;
export const PERCENT_RE = /^\d{1,3}(\.\d{1,6})?$/;

/** Exact sum of decimal strings with up to 8 fraction digits (integer arithmetic). */
export function sumDecimals(values: string[], scale = 8): string {
  const factor = 10n ** BigInt(scale);
  let total = 0n;
  for (const v of values) {
    const neg = v.startsWith("-");
    const [i, f = ""] = v.replace("-", "").split(".");
    const units = BigInt(i || "0") * factor + BigInt((f + "0".repeat(scale)).slice(0, scale));
    total += neg ? -units : units;
  }
  const sign = total < 0n ? "-" : "";
  const abs = total < 0n ? -total : total;
  const frac = (abs % factor).toString().padStart(scale, "0").replace(/0+$/, "");
  return `${sign}${abs / factor}${frac ? "." + frac : ""}`;
}
