// Mirrors backend/app/api/market.py. Decimal values travel as strings; prices are USD per card-hour.
import { api } from "./client";

export const PLATFORMS = ["clore", "vast", "akash", "simplepod", "nosana"] as const;
export type PlatformKey = (typeof PLATFORMS)[number];
/** clore: the owner's measured or Clore's published cut; host_price: the platform says what the
 *  host gets; assumed: nothing published, the owner's Clore cut stands in. */
export type FeeBasis = "measured" | "documented" | "host_price" | "assumed";
export interface PlatformStats {
  offers: number; gpus: number; rented_gpus: number | null; demand_percent: string | null; demand_week_percent: string | null;
  min: string | null; p25: string | null; median: string | null; p75: string | null; max: string | null; avg: string | null;
  rented_median: string | null;
  /** The fair range (each platform on its own, outlying listings dropped): price is halfway between low and high; wide: still too wide to trust. */
  fair: { low: string; high: string; price: string; kept: number | null; dropped: number | null; wide: boolean } | null;
  /** Far from the other platforms: left out of the card's figures. */
  left_out?: boolean;
  renters_pay: string | null; fee_percent: string | null; fee_basis: FeeBasis | null;
  you_earn: string | null; earn_day_full: string | null; net_day: string | null; occupancy_used: string | null;
  host: { min: string | null; max: string | null } | null;
  capped: boolean; countries: Record<string, number>; read_at: string;
}
export interface Economics {
  hour: { gross: string; fee: string; electricity: string; net: string };
  day: string; month: string; kwh_per_day: string; roi_months: string | null;
}
export interface UsedPrice { usd: number; low: number | null; high: number | null; sales: number | null; basis: "sold_median" | "lowest_offer"; source: string; as_of: string }
export interface MarketCard {
  key: string; name: string; generation: "20" | "30" | "40" | "50" | "pro"; vram_gb: string; tdp_w: number;
  msrp_usd: number | null; launched: string; buy_usd: string | null; buy_basis: "owner" | "sold_median" | "lowest_offer" | "msrp" | null;
  used: UsedPrice | null;
  price: string | null; price_low: string | null; price_high: string | null; platform_count: number;
  /** Platforms whose fair price was far from the others: not counted. */
  left_out?: PlatformKey[];
  /** clore: Clore's rented cards' price and share rented; market: the other platforms' middle. */
  /** clore_full: a little under the cheapest complete server free on Clore; clore_full_rented: the complete ones rented; clore: all rented on Clore; market: other platforms */
  basis: "clore_full" | "clore_full_rented" | "clore" | "market" | null;
  full: { servers: number; rented: number; free_min: string | null; rented_median: string | null; undercut_percent: string } | null; /** share of the time counted as rented in every money figure */ run_percent: string; market_price: string | null; market_demand_percent: string | null;
  demand_percent: string | null; demand_cards: number; demand_platforms: PlatformKey[];
  offers: number; owned: boolean; best_platform: PlatformKey | null;
  platforms: Record<PlatformKey, PlatformStats | null>; economics: Economics | null;
}
export interface MarketTerms { collected_at: string | null; fee_percent: string; fee_basis: "measured" | "documented"; tariff_usd_per_kwh: string | null }
export interface MarketOut extends MarketTerms { cards: MarketCard[] }
export interface HistoryRow { day: string; platform: PlatformKey; min: string | null; median: string | null; max: string | null; demand_percent: string | null; readings: number }
export interface CardDetail extends MarketCard, MarketTerms { history: HistoryRow[] }

/** What renting a card costs, per platform: the middle price an hour of each, from the panel's own
 *  hourly readings. "list" is a provider's price list (Verda), not a marketplace's listings. */
export interface RentalPlatform {
  /** median: the fair price, halfway between the reasonable low and high (outlying listings dropped). */
  platform: PlatformKey | "verda"; median: string; low: string | null; high: string | null;
  raw_low?: string | null; raw_high?: string | null; dropped?: number | null; wide?: boolean; left_out?: boolean;
  listings: number; cards: number | null; kind: "market" | "list"; read_at: string;
}
export interface RentalCard {
  key: string; name: string; vram_gb: string; group: "consumer" | "datacenter";
  typical: string; lowest: string; lowest_platform: PlatformKey | "verda"; platforms: RentalPlatform[];
}
export interface RentalOut { collected_at: string | null; usd_per_local: string | null; local_as_of: string | null; cards: RentalCard[] }

export const marketApi = {
  rental: () => api<RentalOut>("/api/gpu-market/rental"),
  cards: () => api<MarketOut>("/api/gpu-market"),
  card: (key: string) => api<CardDetail>(`/api/gpu-market/${encodeURIComponent(key)}`),
  setPrice: (key: string, usd: string) => api(`/api/gpu-market/${encodeURIComponent(key)}/price`, { method: "PUT", body: { usd } }),
  resetPrice: (key: string) => api(`/api/gpu-market/${encodeURIComponent(key)}/price`, { method: "DELETE" }),
};

/** The same sum as services/market.py, so the calculator moves as the owner changes a figure. */
export function economics(price: number | null, tdpW: number, occupancy: number | null, feePercent: number, tariff: number | null, buy: number | null) {
  if (price === null || occupancy === null || tariff === null) return null;
  const share = occupancy / 100;
  const gross = price * share;
  const fee = (gross * feePercent) / 100;
  const electricity = (tdpW / 1000) * tariff * share;
  const net = gross - fee - electricity;
  const month = net * 24 * 30;
  return { gross, fee, electricity, net, day: net * 24, month, kwhPerDay: (tdpW / 1000) * 24 * share, roiMonths: buy && month > 0 ? buy / month : null };
}
