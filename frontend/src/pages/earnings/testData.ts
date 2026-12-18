// Test fixtures for GET /api/earnings (spec.md contract), shared by the tests that open /earnings.
import type { EarningsData, EarningsMachine } from "../../api/earnings";
import type { DeviceNow } from "../../api/integrations";

const day = (offset: number) => new Date(Date.UTC(2026, 10, 18 + offset)).toISOString().slice(0, 10);

/** The last 30 days, 18 Nov – 17 Dec 2026 (today): no row for the first five, a loss on 1 Dec,
 *  nothing on 2 Dec, the best day on 16 Dec. */
export const CONSISTENCY_DAYS = Array.from({ length: 30 }, (_, i) => {
  const d = day(i);
  const net = i < 5 ? null
    : d === "2026-12-01" ? "-0.75000000"
      : d === "2026-12-02" ? "0.00000000"
        : d === "2026-12-15" ? "5.00000000"
          : d === "2026-12-16" ? "6.20000000"
            : d === "2026-12-17" ? "5.20000000" : "2.00000000";
  const state = i === 29 ? "today" as const : net === null ? "empty" as const : net.startsWith("-") ? "loss" as const : "profit" as const;
  return { day: d, net, gross: net, state };
});

export function machine(over: Partial<EarningsMachine> & Pick<EarningsMachine, "key" | "device_id" | "name">): EarningsMachine {
  return {
    source: "none", coin: null, state: "idle", per_hour: null, d1: "0", d7: "0", d30: "0",
    kwh_30: "0", electricity_30: "0", net_30: "0", uptime_pct: null, ...over,
  };
}

export const GPU_MACHINES: EarningsMachine[] = [
  machine({ key: "card:A", device_id: 5, name: "RTX 3090 · Rig-A", source: "clore", state: "rented", per_hour: "0.25000000",
    d1: "6", d7: "30", d30: "120", kwh_30: "216.4", electricity_30: "21.64", net_30: "25.00000000", uptime_pct: "97.5" }),
  machine({ key: "card:B", device_id: 6, name: "RTX 3080 · Rig-B", source: "mining", coin: "xmr", state: "mining", per_hour: "0.05",
    d1: "1", d7: "9", d30: "40", kwh_30: "150", electricity_30: "15", net_30: "98.36", uptime_pct: "88" }),
  machine({ key: "device:7", device_id: 7, name: "Rig 3060", source: "salad", state: "salad", per_hour: "0.08",
    d1: "0.5", d7: "6", d30: "20", kwh_30: "260", electricity_30: "26", net_30: "-6", uptime_pct: null }),
];

/** Three series over three days: gross 23 (A 15, B 5, PC 3), net 16.40 (A 12, B 3.10, PC 1.30). */
export function earningsBody(over: Partial<EarningsData> = {}): EarningsData {
  return {
    kind: "gpu", as_of: "2026-12-17T10:00:00Z", range: 30, from: "2026-11-18", to: "2026-12-17",
    kpis: { per_hour: "0.38000000", d1: "7.50", d7: "45.00", d30: "180.00", lifetime: "1250.50", net_per_day: "4.10" },
    series: [
      { key: "card:A", name: "RTX 3090 · Rig-A", index: 0, source: "clore" },
      { key: "card:B", name: "RTX 3080 · Rig-B", index: 1, source: "mining" },
      { key: "device:7", name: "Rig 3060", index: 2, source: "salad" },
    ],
    daily: [
      { day: "2026-12-15", gross: { "card:A": "4", "card:B": "2", "device:7": "1" }, net: { "card:A": "3", "card:B": "1.5", "device:7": "0.5" } },
      { day: "2026-12-16", gross: { "card:A": "5", "card:B": "2", "device:7": "1.5" }, net: { "card:A": "4", "card:B": "1.2", "device:7": "1" } },
      { day: "2026-12-17", gross: { "card:A": "6", "card:B": "1", "device:7": "0.5" }, net: { "card:A": "5", "card:B": "0.4", "device:7": "-0.2" } },
    ],
    totals: {
      gross: { "card:A": "15.00000000", "card:B": "5.00000000", "device:7": "3.00000000" },
      net: { "card:A": "12.00000000", "card:B": "3.10000000", "device:7": "1.30000000" },
    },
    projections: {
      current: { d1: { gross: "9.12", net: "6.40" }, d7: { gross: "63.84", net: "44.80" }, d30: { gross: "273.60", net: "192.00" }, year: { gross: "3328.80", net: "2336.00" } },
      recent: { days: 5, d1: { gross: "7.60", net: "5.50" }, d7: { gross: "53.20", net: "38.50" }, d30: { gross: "228.00", net: "165.00" }, year: { gross: "2774.00", net: "2007.50" } },
    },
    consistency: { days: CONSISTENCY_DAYS, best: { day: "2026-12-16", net: "6.20000000" }, average: "2.50000000", earning_days: 23, recorded_days: 25 },
    machines: GPU_MACHINES,
    electricity: { month_kwh: "412.5", month_cost: "41.25", bill_due: "12.40", tariff_usd_per_kwh: "0.10000000" },
    ...over,
  };
}

/** A reading of a machine as GET /api/monitoring gives it. */
export function deviceNow(over: Partial<DeviceNow> & Pick<DeviceNow, "id" | "name">): DeviceNow {
  return { agent_configured: false, telemetry_at: null, telemetry_fresh: false, state: "unknown", online: null, state_at: null, gpus: [],
    device_type: "gpu_rig", ...over } as DeviceNow;
}
