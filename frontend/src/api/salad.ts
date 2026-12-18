// Mirrors backend/app/api/salad.py (salad.md, T1-report.md). Money and rates are decimal strings.
// The panel never signs in to Salad: machines and lifetime-earnings entries are the owner's own,
// and the demand list is Salad's public monitor, read by the panel once an hour.
import { api } from "./client";
import type { Money } from "./partners";

/** A Salad machine's state now: busy on Salad, online and idle, or no reading for 10 minutes. */
export type SaladState = "salad" | "idle" | "stopped";
export type DemandTier = "low" | "mid" | "high";
export type DemandRange = "24h" | "7d" | "30d" | "180d" | "365d";

/** A machine on Salad, or one that was: `until` set, stopped, with no rate. A machine that came back
 *  has a row for each time. */
export interface SaladMachine {
  device_id: number; name: string; model: string | null; since: string; until: string | null;
  salad_machine_id: string | null; state: SaladState | null;
  /** $/hour while busy: the latest Salad average of its card model. */
  rate_per_hour: Money | null; rate_source: "salad_avg" | null;
}
export interface SaladEntry {
  id: number; at: string; scope_device_id: number | null; scope_name: string | null;
  lifetime_usd: Money;
  /** What it added since the previous live entry of its scope: "0" for a starting point, null when voided. */
  earned_usd: Money | null; from: string | null; start_day: string | null;
  voided_at: string | null; void_reason: string | null; created_by: string | null;
}
export interface SaladOverview {
  machines: SaladMachine[]; entries: SaladEntry[]; last_entry_at: string | null;
  estimate_since_last_usd: Money; demand: { fetched_at: string | null; count: number };
}
export interface DemandModel {
  name: string; display_name: string | null; tier: DemandTier | null;
  /** Salad's utilization kept within 0..100. */
  demand_pct: string | null;
  avg: Money | null; top25: Money | null; min: Money | null; max: Money | null; fetched_at: string;
  /** Our card models (gpu_models ids) that are this class; ours come first in the list. */
  our_model_ids: number[];
}
export interface DemandPoint { at: string; tier: DemandTier | null; demand_pct: string | null; avg: Money | null; top25: Money | null }
export interface DemandHistory {
  gpu: string; display_name: string | null;
  now: { tier: DemandTier | null; demand_pct: string | null; avg: Money | null; top25: Money | null; min: Money | null; max: Money | null; fetched_at: string } | null;
  /** Up to 30 days every reading; longer ranges one point a day (the day's means). */
  points: DemandPoint[];
  potential: { per_day_avg: Money | null; per_30d_avg: Money | null };
}

export interface EntryBody { lifetime_usd: string; at?: string; device_id?: number; start_day?: string }

const post = <T>(url: string, body: unknown) => api<T>(url, { method: "POST", body });

export const saladApi = {
  overview: () => api<SaladOverview>("/api/salad"),
  addMachine: (body: { device_id: number; from_day: string; salad_machine_id?: string }) =>
    post<{ device_id: number; since: string; until: null }>("/api/salad/machines", body),
  endMachine: (deviceId: number, toDay: string) =>
    post<{ device_id: number; since: string; until: string }>(`/api/salad/machines/${deviceId}/end`, { to_day: toDay }),
  /** Marked by mistake: as if it was never on Salad. Refused once entries put money on it. */
  removeMachine: (deviceId: number) => api<unknown>(`/api/salad/machines/${deviceId}`, { method: "DELETE" }),
  addEntry: (body: EntryBody) => post<SaladEntry>("/api/salad/entries", body),
  voidEntry: (id: number, reason: string) => post<SaladEntry>(`/api/salad/entries/${id}/void`, { reason }),
  demandModels: () => api<DemandModel[]>("/api/salad/demand/models"),
  demand: (gpu: string, range: DemandRange) =>
    api<DemandHistory>(`/api/salad/demand?gpu=${encodeURIComponent(gpu)}&range=${range}`),
};

// ---- Card model names, matched as backend/app/integrations/salad.py does (model_key, same_key).

const SERIES = new Set(["rtx", "gtx", "rx", "arc", "titan", "quadro", "tesla"]);
// Words after the number that make another card, not another edition of one.
const VARIANTS = new Set(["ti", "super", "xt", "xtx", "laptop", "mobile"]);
export type ModelKey = { series: string | null; number: string; variants: string };

/** What makes a card model what it is, whoever made the board: "NVIDIA GeForce RTX 4070 Ti SUPER"
 *  is rtx · 4070 · super+ti; "RTX 3090" is rtx · 3090; the memory size is left out. */
export function modelKey(name: string | null | undefined): ModelKey | null {
  const text = (name ?? "").toLowerCase().replace(/\b\d+\s*g(?:i?b)?\b/g, " ");
  const tokens = text.match(/[a-z]*\d+|[a-z]+/g) ?? [];
  for (let i = 0; i < tokens.length; i++) {
    const found = /^([a-z]*)(\d{3,})$/.exec(tokens[i]);
    if (!found) continue;
    const [, prefix, digits] = found;
    let series: string | null;
    let number: string;
    if (SERIES.has(prefix)) {
      series = prefix; number = digits; // "rtx3090" written as one word
    } else {
      series = i > 0 && SERIES.has(tokens[i - 1]) ? tokens[i - 1] : null;
      number = tokens[i]; // "a5000" stays itself: not an RTX 5000
    }
    const variants: string[] = [];
    for (const word of tokens.slice(i + 1)) {
      if (!VARIANTS.has(word)) break;
      variants.push(word);
    }
    return { series, number, variants: [...new Set(variants)].sort().join("+") };
  }
  return null;
}

/** Two names are the same card model (a missing series matches any). */
export function sameModel(a: string | null | undefined, b: string | null | undefined): boolean {
  const x = modelKey(a), y = modelKey(b);
  if (!x || !y || x.number !== y.number || x.variants !== y.variants) return false;
  return !(x.series && y.series && x.series !== y.series);
}

/** A Salad class is this card when its own name or display name is (variants are other prices). */
export const isModel = (m: Pick<DemandModel, "name" | "display_name">, cardName: string | null | undefined) =>
  sameModel(m.name, cardName) || sameModel(m.display_name, cardName);
