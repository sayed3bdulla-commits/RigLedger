import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { economics } from "../../api/market";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const stats = (over = {}) => ({
  offers: 3, gpus: 4, rented_gpus: 3, demand_percent: "75.0", demand_week_percent: "70.0", min: "0.100000", p25: "0.150000",
  median: "0.200000", p75: "0.200000", max: "0.220000", avg: "0.180000", rented_median: "0.200000", capped: false,
  renters_pay: "0.200000", fee_percent: "19.7", fee_basis: "measured", you_earn: "0.160600", earn_day_full: "3.854400",
  net_day: "2.110000", occupancy_used: "70.0", host: null,
  countries: { DE: 2, US: 1 }, read_at: "2026-11-05T10:00:00Z", ...over,
});
const card = (over = {}) => ({
  key: "rtx3090", name: "RTX 3090", generation: "30", vram_gb: "24", tdp_w: 350, msrp_usd: 1499, launched: "2020-09",
  buy_usd: "1503", buy_basis: "sold_median", price: "0.200000", price_low: "0.150000", price_high: "0.200000", platform_count: 3, basis: "clore_full", full: { servers: 12, rented: 9, free_min: "0.210526", rented_median: "0.180000", undercut_percent: "5" }, run_percent: "90", market_price: "0.200000", market_demand_percent: "70.0", demand_percent: "70.0",
  used: { usd: 1503, low: 1375, high: 1607, sales: 370, basis: "sold_median", source: "https://www.pcprice.watch/search/RTX3090/US/GPU", as_of: "2026-11-05" },
  demand_cards: 40, demand_platforms: ["clore", "akash"], best_platform: "vast",
  offers: 5, owned: true, platforms: {
    clore: stats(),
    vast: stats({ rented_gpus: null, demand_percent: null, demand_week_percent: null, capped: true, countries: { US: 1 }, fee_percent: null, fee_basis: "host_price", you_earn: "0.180000", earn_day_full: "4.320000", net_day: "2.450000" }),
    akash: null, simplepod: null,
    nosana: stats({ renters_pay: null, median: null, fee_percent: null, fee_basis: "host_price", you_earn: "0.152700", earn_day_full: "3.664800", net_day: "1.900000", demand_week_percent: null, host: { min: "0.1309", max: "0.1745" } }),
  },
  economics: { hour: { gross: "0.14", fee: "0.028", electricity: "0.0098", net: "0.1022" }, day: "2.4528", month: "73.584", kwh_per_day: "5.88", roi_months: "20.4" },
  ...over,
});
const terms = { collected_at: "2026-11-05T10:00:00Z", fee_percent: "19.7", fee_basis: "measured", tariff_usd_per_kwh: "0.0425" };

describe("a card's market page", () => {
  it("opens a card with its platforms, and works the money out as the share rented changes", async () => {
    const detail = { ...card(), ...terms, history: [{ day: "2026-11-05", platform: "clore", min: "0.1", median: "0.2", max: "0.22", demand_percent: "75.0", readings: 2 }] };
    mockApi({ "GET /api/auth/me": ok(makeMe("viewer")), "GET /api/gpu-market/rtx3090": ok(detail) });
    await renderApp("/market/rtx3090");
    const calc = await screen.findByRole("group", { name: "احسبها بأرقامك" });
    // Every card counts as rented 90% of the time: $0.18 of $0.20, less 19.7% and 0.35 kW at $0.0425.
    expect(within(calc).getByText("الساعة").parentElement!).toHaveTextContent("$0.131");
    expect(screen.getByText("يوم واحد من القراءات حتى الآن، ويتكوّن المنحنى مع الأيام.")).toBeInTheDocument();
    // The headline says where it comes from: rented cards on Clore, not offers nobody took.
    expect(screen.getByText(/السعر أقل بـ5% من أرخص جهاز كامل فاضٍ في Clore الآن .*5.05.* في اليوم.*12 جهازًا كاملًا، المؤجَّر منها 9.*وسطها .*4.32/)).toBeInTheDocument();
    expect(screen.getByText("أقل قليلًا من أرخص جهاز كامل فاضٍ في Clore")).toBeInTheDocument();
    const compare = screen.getByRole("table", { name: "أين تؤجّره" });
    const order = within(compare).getAllByRole("row").slice(1).map((r) => r.querySelector("[role=cell]")!.textContent);
    expect(order.map((o) => o!.split(/الأفضل|يضيفها|19\.7|يدفع/)[0])).toEqual(["Vast.ai", "Clore.ai", "Nosana"]); // highest net a day first
    const row = (name: string) => within(compare).getByText(name).closest("[role=row]")!;
    expect(row("Vast.ai")).toHaveTextContent("الأفضل");
    expect(row("Vast.ai")).toHaveTextContent("يضيفها Vast على المستأجر");
    expect(row("Clore.ai")).toHaveTextContent("19.7% مقيسة من تأجيرك");
    expect(row("Clore.ai")).toHaveTextContent("70%"); // its 7-day share
    expect(row("Nosana")).toHaveTextContent("لا تنشره");
    expect(screen.getByText(/وسيط 370 عملية بيع على eBay/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حفظ" })).not.toBeInTheDocument(); // a viewer
  });

  it("sends the owner's buying price", async () => {
    const detail = { ...card(), ...terms, history: [] };
    const calls = mockApi({ "GET /api/auth/me": ok(makeMe("admin")), "GET /api/gpu-market/rtx3090": ok(detail), "PUT /api/gpu-market/rtx3090/price": ok({ card: "rtx3090", usd: "900.00" }) });
    await renderApp("/market/rtx3090");
    await userEvent.type(await screen.findByLabelText("سعر الشراء بالدولار"), "900");
    await userEvent.click(screen.getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/gpu-market/rtx3090/price")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")!.body!)).toEqual({ usd: "900" });
  });
});

describe("market sums", () => {
  it("matches the server's sum and has no payback when a card loses money", () => {
    const e = economics(0.2, 350, 50, 20, 0.04, 1499)!;
    expect(e.net).toBeCloseTo(0.073, 6);
    expect(e.month).toBeCloseTo(52.56, 6);
    expect(e.roiMonths).toBeCloseTo(28.52, 2);
    expect(economics(0.01, 450, 10, 10, 0.1, 1599)!.roiMonths).toBeNull();
    expect(economics(null, 350, 50, 10, 0.04, null)).toBeNull();
  });
});

describe("rental sums", () => {
  it("multiplies the hourly price it shows, so the line and the total agree", async () => {
    const { pricer } = await import("./RentalPrices");
    const usd = pricer("USD", null, "ar");
    expect(usd.hour(0.39996)).toBe("⁦$0.40⁩");
    expect(usd.total(0.39996, 720)).toBe("⁦$288.00⁩"); // not $287.97
    expect(usd.hour(0.041965)).toBe("⁦$0.042⁩");
    const local = pricer("LOCAL", 2.659574468, "ar");
    // The local currency by the install's own code (the server's default: BHD).
    expect(local.hour(0.4)).toBe("⁦0.1504 BHD⁩");
    expect(local.total(0.4, 168)).toBe("⁦25.267 BHD⁩");
  });
});
