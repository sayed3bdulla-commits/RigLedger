// Replies for the demand page's tests: three classes of a real Salad reading (2026-12-17), one of
// them ours, with the rental prices and the card catalogue around them.
import type { RentalOut } from "../../api/market";
import type { DemandHistory, DemandModel, DemandPoint } from "../../api/salad";

const HOUR = 3_600_000;
export const ago = (hours: number) => new Date(Date.now() - hours * HOUR).toISOString();

const model = (over: Partial<DemandModel> & { name: string }): DemandModel => ({
  display_name: over.name.replace("GeForce ", ""), tier: "high", demand_pct: "97", avg: "0.1", top25: "0.12", min: "0.07",
  max: "0.16", fetched_at: ago(0.2), our_model_ids: [], ...over,
});
export const MODELS: DemandModel[] = [
  model({ name: "NVIDIA GeForce RTX 3060", display_name: "NVIDIA RTX 3060 ", demand_pct: "94", avg: "0.032197932794480680", top25: "0.050196784620318964", our_model_ids: [1] }),
  model({ name: "NVIDIA GeForce RTX 5090", demand_pct: "98", avg: "0.23714539091466913", top25: "0.2764811366074787" }),
  model({ name: "NVIDIA GeForce RTX 4090 Laptop GPU", display_name: "NVIDIA RTX 4090 Laptop", tier: "mid", demand_pct: "77", avg: "0.06134263508213888", top25: "0.06451667317131542" }),
  model({ name: "NVIDIA GeForce RTX 4090", demand_pct: "100", avg: "0.2", top25: "0.25" }),
];

export const points = (hours: number[], over: Partial<DemandPoint> = {}): DemandPoint[] =>
  hours.map((h) => ({ at: ago(h), tier: "high", demand_pct: "94", avg: "0.0322", top25: "0.0502", ...over }));
export const history = (m: DemandModel, list: DemandPoint[]): DemandHistory => ({
  gpu: m.name, display_name: m.display_name,
  now: { tier: m.tier, demand_pct: m.demand_pct, avg: m.avg, top25: m.top25, min: m.min, max: m.max, fetched_at: m.fetched_at },
  points: list, potential: { per_day_avg: "0.77275039", per_30d_avg: "23.18251161" },
});

const platform = (name: "clore" | "vast" | "akash", median: string) => ({
  platform: name, median, low: null, high: null, listings: 4, cards: 9, kind: "market" as const, read_at: "2026-12-17T10:00:00Z",
});
export const RENTAL: RentalOut = {
  collected_at: "2026-12-17T10:00:00Z", usd_per_local: null, local_as_of: null,
  cards: [
    { key: "rtx3060", name: "RTX 3060", vram_gb: "12", group: "consumer", typical: "0.055", lowest: "0.041", lowest_platform: "vast",
      platforms: [platform("vast", "0.041"), platform("clore", "0.05")] },
    { key: "rtx3060ti", name: "RTX 3060 Ti", vram_gb: "8", group: "consumer", typical: "0.9", lowest: "0.8", lowest_platform: "clore",
      platforms: [platform("clore", "0.8")] },
    { key: "rtx4090", name: "RTX 4090", vram_gb: "24", group: "consumer", typical: "0.40", lowest: "0.30", lowest_platform: "akash",
      platforms: [platform("akash", "0.30")] },
  ],
};
/** Only what the page reads of the card catalogue: the reference watts, today's tariff and Clore's fee. */
export const CARDS = {
  tariff_usd_per_kwh: "0.100000", fee_percent: "10", fee_basis: "documented", cards: [
    { key: "rtx3060", name: "RTX 3060", tdp_w: 170 }, { key: "rtx4090", name: "RTX 4090", tdp_w: 450 },
  ],
};

