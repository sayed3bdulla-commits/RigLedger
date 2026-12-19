// Mirrors backend/app/schemas/operations.py. Decimal values travel as strings.
import { api } from "./client";
import type { CurrencyFields } from "../lib/currencies";
import type { Money } from "./partners";

export type DeviceType = "gpu_rig" | "asic";
export type DeviceStatus = "active" | "maintenance" | "offline" | "archived";
export type PricePeriod = "hour" | "day";
export type Recognition = "platform_reported" | "wallet_payout" | "hashrate_estimate" | "manual";
export type ExpenseCategory = "cooling" | "maintenance" | "internet" | "rent" | "hardware" | "platform_fee" | "other";
export type ExpenseAllocation = "device_only" | "equal_per_device" | "by_device_cost" | "shared_pool" | "custom";
export type MaintenanceKind = "failure" | "maintenance" | "cleaning" | "repair" | "upgrade";

export interface Card {
  id: number; gpu_model_id: number | null; slot: number | null; serial_number: string | null;
  purchase_price_usd: Money; installed_on: string | null; removed_on: string | null; notes: string | null;
  /** Its one name on every page ("RTX 3090 MSI SUPRIM X 1x"), model, maker and edition. */
  name?: string | null; model?: string | null; brand?: string | null; edition?: string | null;
}
export interface Rate {
  id: number; effective_from: string; rental_price: Money | null; rental_price_currency: string | null;
  rental_price_period: PricePeriod | null; rental_fee_percent: string; mining_coin: string | null;
  mining_algorithm: string | null; target_hashrate: string | null; target_hashrate_unit: string | null;
  mining_fee_percent: string; mining_recognition: Recognition; mining_estimate_usd_per_hour: Money | null;
  power_w_mining: number | null; power_w_rental: number | null; power_w_idle: number | null;
  revenue_net_of_electricity: boolean; notes: string | null; created_at: string;
}
export interface Device {
  id: number; name: string; device_type: DeviceType; manufacturer: string | null; model: string | null;
  status: DeviceStatus; other_components_cost_usd: Money; assembly_cost_usd: Money;
  shipping_customs_cost_usd: Money; internal_ip: string | null; purchased_on: string | null;
  commissioned_on: string | null; archived_at: string | null; notes: string | null;
  total_cost_usd: Money; cards: Card[]; current_rate: Rate | null;
  enrolment?: "waiting" | "done" | null; agent_configured?: boolean;
  /** A card split off into its own machine: the computer whose agent reports it. */
  host_device_id?: number | null;
}
export interface Maintenance { id: number; occurred_at: string; kind: MaintenanceKind; description: string; downtime_hours: string | null; created_at: string }
/** USD, or the install's local currency (stored as "LOCAL" whatever it really is). */
export type EnteredCurrency = "USD" | "LOCAL";
/** A price per kWh as entered (`amount` in `currency`; older servers send only `usd_per_kwh`). A local
 *  price is turned into dollars day by day at that day's rate; `usd_per_kwh` is it at its first day's rate. */
export interface Tariff {
  id: number; kind?: "gpu" | "asic"; effective_from: string; usd_per_kwh: string; notes: string | null; created_at: string;
  amount?: string; currency?: EnteredCurrency;
}
/** A tariff's price: as entered (amount + currency), or a dollar price from an older client. */
export type TariffPrice = { amount: string; currency: EnteredCurrency } | { usd_per_kwh: string };
export interface Expense {
  id: number; incurred_on: string; category: ExpenseCategory; description: string; amount_usd: Money;
  /** As entered (older servers send only `amount_usd`). */
  amount?: Money; currency?: EnteredCurrency;
  allocation: ExpenseAllocation; device_id: number | null; asset_id: number | null;
  allocation_detail: Record<string, unknown> | null; reference: string | null;
  voided_at: string | null; void_reason: string | null; created_at: string;
}
export interface FxRate { id: number; base: string; quote: string; rate: string; as_of: string; source: string }
export interface SettingVersion { key: string; value: unknown; effective_from: string; reason: string | null; created_at: string }


const post = <T>(url: string, body: unknown) => api<T>(url, { method: "POST", body });

export const opsApi = {
  devices: (includeArchived = false) => api<Device[]>(`/api/devices${includeArchived ? "?include_archived=true" : ""}`),
  restoreDevice: (id: number) => post<Device>(`/api/devices/${id}/restore`, {}),
  archiveDevice: (id: number) => post<Device>(`/api/devices/${id}/archive`, {}),
  rates: (id: number) => api<Rate[]>(`/api/devices/${id}/rates`),
  maintenance: (id: number) => api<Maintenance[]>(`/api/devices/${id}/maintenance`),
  tariffs: () => api<Tariff[]>("/api/tariffs"),
  /** A price put right where it stands: as entered, or (a plain string) a dollar price. */
  changeTariff: (id: number, price: string | TariffPrice) =>
    api<Tariff>(`/api/tariffs/${id}`, { method: "PUT", body: typeof price === "string" ? { usd_per_kwh: price } : price }),
  deleteTariff: (id: number) => api<void>(`/api/tariffs/${id}`, { method: "DELETE" }),
  addTariff: (body: { kind: "gpu" | "asic"; effective_from: string; notes?: string } & TariffPrice) => post<Tariff>("/api/tariffs", body),
  expenses: (from?: string, to?: string) => api<Expense[]>(`/api/expenses${from && to ? `?from=${from}&to=${to}` : ""}`),
  addExpense: (body: Record<string, unknown>) => post<Expense>("/api/expenses", body),
  voidExpense: (id: number, reason: string) => post<Expense>(`/api/expenses/${id}/void`, { reason }),
  addFxRate: (body: { base: string; quote: string; rate: string; as_of: string }) => post<FxRate>("/api/fx-rates", body),
  settings: () => api<Record<string, unknown>>("/api/settings"),
  settingsHistory: () => api<SettingVersion[]>("/api/settings/history"),
  setSetting: (key: string, value: unknown, reason?: string) =>
    api<SettingVersion>(`/api/settings/${key}`, { method: "PUT", body: { value, ...(reason ? { reason } : {}) } }),
  /** The install's own local currency (Admin + action password; 409 currency_in_use once amounts are
   *  stored in it and the code or decimals would change, 422 bad_currency). */
  setLocalCurrency: (body: CurrencyFields) => api<unknown>("/api/settings/local_currency", { method: "PUT", body }),
  /** Dollars for one unit of the local currency, by hand: from now, or from the start of `applies_from`. */
  setLocalRate: (usd_per_unit: string, applies_from?: string) =>
    api<unknown>("/api/settings/local_currency/rate", { method: "PUT", body: { usd_per_unit, ...(applies_from ? { applies_from } : {}) } }),
  /** A rate entered by mistake (or the seed's fixed peg) goes (409 rate_in_use while an amount names it). */
  deleteLocalRate: (id: number) => api<unknown>(`/api/settings/local_currency/rate/${id}`, { method: "DELETE" }),
  /** The daily automatic rate (open.er-api.com) on or off. */
  setAutoRate: (value: boolean) => api<unknown>("/api/settings/local_currency/auto_rate", { method: "PUT", body: { value } }),
};

