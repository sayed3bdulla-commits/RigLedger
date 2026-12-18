// Mirrors backend/app/api/integrations.py. Decimal values travel as strings.
import { api } from "./client";
import type { EarningBasis } from "./project";

export interface LastRun { status: string; started_at: string; finished_at: string | null; fetched: number; inserted: number; updated: number; skipped: number; error: string | null }
export interface Account {
  id: number; platform: string; label: string; is_enabled: boolean; status: string; coin: string | null;
  address: string | null; backoff_until: string | null; last_success_at: string | null;
  last_error_at: string | null; last_error: string | null; last_run: LastRun | null;
  /** The sides it serves, from its machines; whether it is in use (linked, or income in two weeks). */
  sides?: Array<"gpu" | "asic">; used?: boolean; used_why?: "linked" | "income" | "none"; machines?: string[]; last_income_at?: string | null;
}
export interface SyncStatus { last_success_at: string | null; failing: number; accounts: number; clore_key_set: boolean }
export interface External { integration_account_id: number; external_id: string; last_seen_at: string; link_id: number | null; device_id: number | null }
export interface Rental {
  id: number; platform: string; device_id: number | null; device_name: string | null; external_server_id: string | null;
  started_at: string; ended_at: string | null; expected_end_at: string | null; status: string; rental_type: string;
  evidence: string; currency: string | null; price: string | null; price_period: "hour" | "day" | null;
  gpu_count: number | null; money: { usd_per_day: string | null; usd_per_hour: string | null; price_per_day: string | null; received_per_day_usd?: string | null; received_hours?: string | null }; actual_usd: string | null; estimate_usd: string | null; /** What reached the wallet in its window, net of Clore's fee. */ received_usd?: string | null; notes: string | null;
}
export interface RentalsOut { rentals: Rental[]; wallets: { name: string; balance: string }[]; wallets_at: string | null }
/** On DeviceNow: the owner's stop/start choice for this machine. */
export interface MiningChoice { mining_wanted?: boolean }
export interface ManualIncome { id: number; device_id: number; device_name: string | null; day: string; amount: string; currency: string; usd: string | null; note: string | null }
export interface MachineNow {
  id: number; device_id: number; name: string; ip: string | null; ok: boolean; error: string | null; hashrate: string | null; temp_c: string | null; power_w: string | null;
  fans_rpm: number[]; accepted: number | null; rejected: number | null; stale: number | null; pool: string | null; uptime_seconds: number | null; read_at: string | null;
  month_usd?: string; month_unconfirmed_usd?: string; estimate_usd_per_day?: string | null; rated_power_w?: number | null; coin: string | null; address: string | null; balance: string | null; balance_usd: string | null; balance_at: string | null;
}
export interface MiningAccount {
  side?: "gpu" | "asic";
  device_ids?: number[];
  id: number; label: string; coin: string; status: string; last_error: string | null; last_success_at: string | null;
  address?: string | null; balance_usd?: string | null; earned_today?: string; earned_today_usd?: string;
  balance: { total?: number; confirmed?: number; unconfirmed?: number; threshold?: number } | null; balance_at: string | null;
  workers: {
    name: string; state: string; hashrate: string | null; unit: string | null; device_id: number | null;
    device_name?: string | null; mining_wanted?: boolean | null; running_seconds?: number | null; connected?: boolean | null; hashrate_24h?: string | null; valid?: number | null; stale?: number | null; invalid?: number | null;
    last_share?: string | null; software?: string | null;
  }[];
  payouts: { id: number; paid_at: string; amount: string; coin: string; txid: string | null; status: string | null; usd: string | null }[];
  rewards: { day: string; amount: string; usd: string | null; device_id: number | null }[];
}
/** One machine's earnings a day: the books, checked by the pool's chart and by its hashrate. */
export interface EarningDay { day: string; usd: string | null; unconfirmed: string | null; /** Part estimated from an entered hashrate. */ estimate?: string | null; full: boolean }
export interface MiningEarnings {
  device_id: number; name: string; side: "gpu" | "asic"; per_day: string | null; basis: EarningBasis | null; today: string | null; days: EarningDay[];
  measured: { usd: string; days: number } | null;
  pool: { usd: string; days: number; coin: string; currency: string } | null;
  expected: { usd: string; coin: string; currency: string } | null;
  hashrate: { hs: string; source: "machine" | "pool"; hours: string } | null;
  owner_estimate: string | null; pool_gap_percent: string | null; expected_gap_percent: string | null;
  /** This month's mining and the part the pool hasn't confirmed yet (counted all the same). */
  month_usd?: string; month_unconfirmed_usd?: string; month_estimated_usd?: string;
}
export interface GpuNow {
  fan_rpm?: number | null; hashrate_hs?: string | null;
  index: number; name: string | null; temp_c: string | null; memory_temp_c: string | null; fan_percent: string | null;
  utilization_percent: string | null; power_w: string | null; memory_used_mb: number | null; memory_total_mb: number | null;
}
export interface DeviceNow extends MiningChoice {
  id: number; name: string; device_type?: "gpu_rig" | "asic"; rated_power_w?: number | null; agent_configured: boolean; telemetry_at: string | null; telemetry_fresh: boolean;
  mining_mode?: "manual" | "automatic"; rental_linked?: boolean;
  /** The installed cards by model, from the inventory (known with or without a reading). */
  cards?: string[];
  state: string; online: boolean | null; state_at: string | null; gpus: GpuNow[];
  enrolment?: "waiting" | "done" | null;
}
export interface AlertRow {
  id: number; kind: string; severity: string; device_id: number | null; message: string; triggered_at: string;
  last_seen_at: string; acknowledged_at: string | null; resolved_at: string | null;
}
export interface Rule { id: number; kind: string; device_id: number | null; threshold: string | null; severity: string; is_enabled: boolean }
export interface CsvBody {
  csv_text: string; device_id: number; stream: "rental" | "mining"; platform: "clore" | "kryptex" | "manual";
  mapping: { date: string; amount: string; currency?: string; default_currency?: string; fee?: string; end_date?: string; record_id?: string };
}
export interface CsvPreview { new_rows: number; duplicates: number; errors: { line: number; error: string }[]; error_count: number; net_by_currency: Record<string, string> }

const post = <T>(url: string, body: unknown = {}) => api<T>(url, { method: "POST", body });

export const intApi = {
  status: () => api<SyncStatus>("/api/sync/status"),
  accounts: () => api<Account[]>("/api/integrations"),
  /** One that never brought anything is deleted; one with history leaves the list, its past kept. */
  removeAccounts: (ids: number[]) => post<{ deleted: number[]; hidden: number[] }>("/api/integrations/remove", { ids }),
  addKryptex: (body: { coin: string; address: string; price_id?: string; hashrate_unit?: string }) => post<Account>("/api/integrations/kryptex", body),
  /** Corrects a Kryptex account's coin (its short code, e.g. xmr), keeping its address. */
  setCoin: (id: number, coin: string) => post<Account>(`/api/integrations/${id}/coin`, { coin }),
  setEnabled: (id: number, is_enabled: boolean) => api<Account>(`/api/integrations/${id}`, { method: "PATCH", body: { is_enabled } }),
  runSync: () => post<{ accounts: { id: number; status: string; error?: string | null }[] }>("/api/sync/run"),
  externals: () => api<External[]>("/api/integrations/externals"),
  addLink: (body: { device_id: number; integration_account_id: number; role: "rental" | "mining"; external_id: string; active_from: string }) =>
    post<{ id: number; attached_records: number }>("/api/integrations/links", body),
  rentals: () => api<RentalsOut>("/api/rentals"),
  csvColumns: (csv_text: string) => post<{ columns: string[] }>("/api/imports/revenue/columns", { csv_text }),
  csvPreview: (body: CsvBody) => post<CsvPreview>("/api/imports/revenue/preview", body),
  csvCommit: (body: CsvBody) => post<{ imported: number; duplicates: number; estimates_replaced: number; without_fx_rate: number }>("/api/imports/revenue/commit", body),
  mining: () => api<{ accounts: MiningAccount[] }>("/api/mining/summary"),
  monitoring: () => api<{ devices: DeviceNow[] }>("/api/monitoring"),
  manualIncome: () => api<{ rows: ManualIncome[] }>("/api/mining/manual"),
  addManualIncome: (body: { device_id: number; day: string; amount: string; currency: string; note?: string }) => post<{ id: number }>("/api/mining/manual", body),
  deleteManualIncome: (id: number) => api<void>(`/api/mining/manual/${id}`, { method: "DELETE" }),
  machines: () => api<{ machines: MachineNow[] }>("/api/machines"),
  earnings: () => api<{ devices: MiningEarnings[] }>("/api/mining/earnings"),
  setControlPassword: (account_password: string, new_password: string) => api<{ password_set: boolean }>("/api/control/password", { method: "PUT", body: { account_password, new_password } }),
  alerts: () => api<AlertRow[]>("/api/alerts"),
  ack: (id: number) => post(`/api/alerts/${id}/ack`),
  rules: () => api<Rule[]>("/api/alert-rules"),
  addRule: (body: { kind: string; device_id?: number; threshold?: string; severity: string }) => post<Rule>("/api/alert-rules", body),
  editRule: (id: number, body: { threshold?: string; is_enabled?: boolean }) => api<Rule>(`/api/alert-rules/${id}`, { method: "PATCH", body }),
};
