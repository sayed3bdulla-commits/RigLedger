import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { earningsBody } from "../earnings/testData";

// What is left of the old reports page is the detail of one day; it opens from that day's cell in
// the earnings page's 30-day consistency grid.
const ok = (body: unknown): Handler => () => ({ status: 200, body });
const zero = { rental_revenue_actual: "0", rental_hours: "0", mining_revenue_actual: "0", mining_payouts_received: "0",
  revenue_estimate: "0", energy_kwh_measured: "0", energy_kwh_estimated: "0", electricity_cost: "0", fees: "0",
  other_expenses: "0", net_profit_actual: "0", net_profit_estimate: "0" };
const DETAIL = {
  day: "2026-10-01",
  devices: [
    { device_id: 5, device_name: "Rig-A", ...zero, rental_revenue_actual: "6", mining_revenue_actual: "4", mining_revenue_estimate: "5", net_profit_actual: "9", inputs: {} },
    { device_id: 6, device_name: "Idle", ...zero, net_profit_actual: "0", inputs: {} },
  ],
  by_project: [
    { partner_id: 1, project_id: 1, project: "مشروع 1", percent: "48.659921", net_usd: "4.50000000" },
    { partner_id: 2, project_id: 1, project: "مشروع 1", percent: "51.340079", net_usd: "4.50000000" },
    { partner_id: 2, project_id: 2, project: "مشروع 2", percent: "100.000000", net_usd: "0.00100000" },
  ],
  allocations: [], expenses: [],
};

function routes(detail: unknown = DETAIL) {
  return {
    "GET /api/auth/me": ok(makeMe("viewer")),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/monitoring": ok({ devices: [] }),
    "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({ consistency: {
      days: [{ day: "2026-09-30", net: null }, { day: "2026-10-01", net: "9.00000000" }],
      best: { day: "2026-10-01", net: "9.00000000" }, average: "9.00000000", earning_days: 1, recorded_days: 1 } })),
    "GET /api/reports/day/2026-10-01?kind=gpu": ok(detail),
    "GET /api/partners": ok([{ id: 1, code: "P1", name: "أحمد", notes: null, is_active: true }, { id: 2, code: "P2", name: "سارة", notes: null, is_active: true }]),
  };
}

async function openDay() {
  await renderApp("/earnings");
  const grid = await screen.findByRole("group", { name: "صافي كل يوم من آخر 30 يومًا" });
  await userEvent.click(within(grid).getByRole("button", { name: /\$9\.00/ }));
  return screen.findByRole("dialog", { name: /2026-10-01/ });
}

describe("a day's detail", () => {
  it("opens a day as two plain tables, leaving out idle machines and shares of nothing", async () => {
    mockApi(routes());
    const dialog = await openDay();
    const machines = await within(dialog).findByRole("table", { name: "نتيجة كل جهاز" });
    expect(within(machines).getByText("Rig-A")).toBeInTheDocument();
    expect(within(machines).queryByText("Idle")).not.toBeInTheDocument();
    const shares = within(dialog).getByRole("table", { name: "نصيب الشركاء" });
    expect(within(shares).getByText("48.7%")).toBeInTheDocument();
    expect(await within(shares).findByText("أحمد")).toBeInTheDocument();
    expect(within(shares).queryByText("مشروع 2")).not.toBeInTheDocument();
  });

  it("labels mining estimated from an entered hashrate", async () => {
    mockApi(routes({ ...DETAIL, devices: [{ ...DETAIL.devices[0], mining_revenue_actual: "0", mining_revenue_unconfirmed: "1.65", mining_estimate_hashrate: "1.65" }] }));
    const dialog = await openDay();
    expect(await within(dialog).findByText(/منها تقديري \W*\$1\.65/)).toBeInTheDocument();
  });
});
