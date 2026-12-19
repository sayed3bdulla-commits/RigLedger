import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { today } from "../../components/FormModal";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";

// Round 7 (ACC-07): a tariff and an expense are kept as entered, in dollars or in the local
// currency; a local tariff reads as entered whatever the rate does since.
const ok = (body: unknown): Handler => () => ({ status: 200, body });
const DINAR = {
  code: "BHD", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", symbol_en: "BD", symbol_ar: "د.ب",
  decimals: 3, subunit_en: "fils", subunit_ar: "فلس", subunit_factor: 1000, is_usd: false,
  rate: { usd_per_unit: "2.65", as_of: "2026-10-01T00:00:00+00:00", source: "manual", kind: "manual", id: 3 },
  auto_rate: false, in_use: true,
};
const month = today().slice(0, 7);
const [y, m] = month.split("-").map(Number);
const last = String(new Date(Date.UTC(y, m, 0)).getUTCDate()).padStart(2, "0");

function routes(extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": ok(makeMe("editor")),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/devices": ok([]),
    // Entered as 16 fils at 2.65; the rate is 2.00 now: it still reads 16 fils.
    "GET /api/tariffs": ok([{ id: 4, kind: "gpu", effective_from: "2026-01-01", amount: "0.016", currency: "LOCAL",
      usd_per_kwh: "0.0424", notes: null, created_at: "2026-01-01T00:00:00Z" }]),
    "GET /api/electricity/overview?kind=gpu&days=30": ok({ local_usd: "2.00", bill: [], bill_due_usd: "0", bills: [] }),
    "GET /api/electricity/summary?kind=gpu": ok({ overhead_w: "60", local_usd: "2.00" }),
    "GET /api/electricity/summary": ok({ overhead_w: "60", local_usd: "2.00" }),
    "GET /api/partners": ok([]),
    "GET /api/assets?kind=gpu": ok([]),
    "GET /api/settings": ok({ timezone: "Asia/Bahrain", local_currency: DINAR }),
    "GET /api/undo/last": ok({ last: null }),
    [`GET /api/expenses?from=${month}-01&to=${month}-${last}`]: ok([
      { id: 7, incurred_on: `${month}-02`, category: "internet", description: "isp", amount: "15.000", currency: "LOCAL",
        amount_usd: "39.75", allocation: "equal_per_device", device_id: null, asset_id: null,
        allocation_detail: { kind: "gpu" }, reference: null, voided_at: null, void_reason: null, created_at: "" },
      { id: 8, incurred_on: `${month}-03`, category: "cooling", description: "fan", amount: "4", currency: "USD",
        amount_usd: "4", allocation: "equal_per_device", device_id: null, asset_id: null,
        allocation_detail: { kind: "gpu" }, reference: null, voided_at: "2026-12-01T00:00:00Z", void_reason: "undone", created_at: "" },
    ]),
    ...extra,
  };
}

describe("electricity tab: amounts kept as entered", () => {
  it("reads a local tariff as entered, an expense in its currency and a stored void code in words", async () => {
    mockApi(routes());
    await renderApp("/settings?tab=electricity");
    const tariffs = await screen.findByRole("region", { name: "تعرفة الكهرباء" });
    expect(await within(tariffs).findByText("16 فلس لكل KWH")).toBeInTheDocument();
    const expenses = await screen.findByRole("table", { name: "المصروفات التشغيلية" });
    expect(within(expenses).getByText("15.000 BHD")).toBeInTheDocument();
    expect(within(expenses).getByText(/تراجع عن آخر عملية/)).toBeInTheDocument();
    expect(within(expenses).queryByText(/undone/)).not.toBeInTheDocument();
  });

  it("sends a new tariff with its currency, as typed", async () => {
    const calls = mockApi(routes({ "POST /api/tariffs": ok({ id: 9 }) }));
    await renderApp("/settings?tab=electricity");
    await userEvent.click(await screen.findByRole("button", { name: "تعرفة جديدة" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "سعر الكيلوواط" }), "0.018");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")).toBeDefined());
    const body = JSON.parse(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")!.body!);
    expect(body).toEqual({ kind: "gpu", effective_from: today(), amount: "0.018", currency: "LOCAL" });
  });

  it("sends a new expense with its currency", async () => {
    const calls = mockApi(routes({ "POST /api/expenses": ok({ id: 10 }) }));
    await renderApp("/settings?tab=electricity");
    await userEvent.click(await screen.findByRole("button", { name: "إضافة مصروف" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "الوصف" }), "rent");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "المبلغ (USD)" }), "12.5");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/api/expenses")).toBeDefined());
    const body = JSON.parse(calls.find((c) => c.method === "POST" && c.url === "/api/expenses")!.body!);
    expect(body).toMatchObject({ amount: "12.5", currency: "LOCAL", description: "rent" });
    expect(body.amount_usd).toBeUndefined();
  });
});
