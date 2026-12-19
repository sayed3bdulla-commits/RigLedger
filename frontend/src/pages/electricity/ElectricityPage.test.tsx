import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ElectricityOverview } from "../../api/project";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { earningsBody } from "../earnings/testData";

// What is left of the old electricity page: each project's bill (`BillPanel`), opened from «إدخال فاتورة»
// on the earnings page by whoever may enter one and read by everyone in settings, where the tariff
// and the machine's own draw are corrected too.

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const A = "device:3";
const B = "device:8";

function overview(days = 7): ElectricityOverview {
  const daily = [...Array(days)].map((_, i) => ({
    day: `2026-10-${String(i + 1).padStart(2, "0")}`,
    kwh: { [A]: i === days - 1 ? "20" : "0", [B]: i === days - 1 ? "7.5" : "0" },
    cost: { [A]: i === days - 1 ? "2" : "0", [B]: i === days - 1 ? "0.75" : "0" },
  }));
  return {
    as_of_day: "2026-10-07", now_w: "2450", today: { kwh: "27.5", cost_usd: "2.75" },
    month: { kwh: "40", kwh_estimated: "12.5", cost_usd: "4", income_usd: "16.25", share_pct: "24.6", cost_local: "1.600" },
    projection: { kwh: "1764", usd: "176.40", local: "70.560" }, local_usd: "2.5", tariff_usd_per_kwh: "0.1",
    series: [{ key: A, name: "Rig-A", index: 0 }, { key: B, name: "Rig-B", index: 1 }],
    daily, period_totals: { kwh: { [A]: "20", [B]: "7.5" }, cost: { [A]: "2", [B]: "0.75" } },
    machines: [
      { key: A, id: 3, name: "Rig-A", index: 0, now_w: "1800", today_kwh: "20", today_cost_usd: "2", month_kwh: "32.5", month_kwh_estimated: "12.5",
        month_cost_usd: "3.25", month_income_usd: "14", share_pct: "23.2", avg_kwh_per_day: "16.25", measured_hours_today: null, first_reading_at: null },
      { key: B, id: 8, name: "Rig-B", index: 1, now_w: "650", today_kwh: "7.5", today_cost_usd: "0.75", month_kwh: "7.5", month_kwh_estimated: "0",
        month_cost_usd: "0.75", month_income_usd: "0", share_pct: null, avg_kwh_per_day: null, measured_hours_today: null, first_reading_at: null },
    ],
    bill: [
      { project_id: 7, project: "Main", kwh: "100.5", cost_usd: "12.40", paid_usd: "9.14", due_usd: "3.26", panel_cost_usd: "10.40", gap_usd: "2",
        partners: [{ id: 1, name: "Ali", percent: "60" }, { id: 2, name: "Badr", percent: "20" }, { id: 3, name: "Hasan", percent: "20" }] },
      { project_id: 9, project: "Other", kwh: "10", cost_usd: "1", paid_usd: "1", due_usd: "0" },
    ],
    bill_due_usd: "3.26",
    bills: [
      { id: 41, project_id: 7, project: "Main", period_start: "2026-09-01", period_end: "2026-09-30", amount: "4.5", currency: "LOCAL", amount_usd: "11.925",
        gap_usd: "2", panel_usd: "9.925", created_at: "2026-10-02T10:00:00Z", voided_at: null, void_reason: null,
        partners: [{ partner_id: 1, name: "Ali", percent: "75", gap_usd: "1.5" }, { partner_id: 2, name: "Badr", percent: "25", gap_usd: "0.5" }] },
    ],
  };
}

function routes(role: Parameters<typeof makeMe>[0], extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": ok(makeMe(role)),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/monitoring": ok({ devices: [] }),
    "GET /api/earnings?kind=gpu&range=30": ok(earningsBody()),
    "GET /api/electricity/overview?kind=gpu&days=30": ok(overview(30)),
    "GET /api/tariffs": ok([{ id: 1, kind: "gpu", effective_from: "2026-10-01", usd_per_kwh: "0.1", notes: null }]),
    "GET /api/electricity/summary?kind=gpu": ok({ overhead_w: "120" }),
    ...extra,
  };
}

/** The bill panel, in the window «إدخال فاتورة» opens on the earnings page. */
async function openBill() {
  await renderApp("/earnings");
  await userEvent.click(await screen.findByRole("button", { name: "إدخال فاتورة" }));
  return screen.findByRole("dialog", { name: "فاتورة الكهرباء" });
}
const SETTINGS = "/settings?tab=electricity";

describe("the electricity bill", () => {
  it("lists each project's bill with its state in words, and pays it", async () => {
    const calls = mockApi(routes("admin", { "POST /api/electricity-payments": () => ({ status: 201, body: {} }) }));
    const table = await within(await openBill()).findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    const main = within(table).getByText("Main").closest("tr")!;
    expect(main).toHaveTextContent("$12.40");
    expect(main).toHaveTextContent("$9.14");
    expect(main).toHaveTextContent("$3.26");
    expect(within(main).getByText("عليها مبلغ")).toBeInTheDocument();
    const other = within(table).getByText("Other").closest("tr")!;
    expect(within(other).getByText("مسددة")).toBeInTheDocument();
    expect(within(other).getByRole("button", { name: "تم الدفع" })).toBeDisabled();
    await userEvent.click(within(main).getByRole("button", { name: "تم الدفع" }));
    const dialog = await screen.findByRole("dialog", { name: "دفع كهرباء Main" });
    await userEvent.type(within(dialog).getByLabelText("رقم الفاتورة (اختياري)"), "INV-11");
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/electricity-payments";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    const body = JSON.parse(calls.find(isPost)!.body!);
    expect(body.project_id).toBe(7);
    expect(body.reference).toBe("INV-11");
    expect(body.amount_usd).toBeUndefined();
  });

  it("gives a viewer no bill window on the earnings page", async () => {
    mockApi(routes("viewer"));
    await renderApp("/earnings");
    expect(await screen.findByRole("heading", { name: "الكهرباء منذ أول الشهر" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "إدخال فاتورة" })).not.toBeInTheDocument();
  });

  it("shows a viewer the bill without the button", async () => {
    mockApi(routes("viewer"));
    await renderApp(SETTINGS);
    const table = await screen.findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    expect(within(table).queryByRole("button", { name: "تم الدفع" })).not.toBeInTheDocument();
  });

  it("gathers several changes in edit mode and saves them together with one password", async () => {
    const replies: Array<{ status: number; body?: unknown }> = [{ status: 428, body: { detail: "action_password_required" } }];
    const calls = mockApi(routes("admin", {
      "PUT /api/tariffs/1": () => replies.shift() ?? { status: 200, body: { id: 1, kind: "gpu", effective_from: "2026-10-01", usd_per_kwh: "0.04", notes: null } },
      "PUT /api/electricity/overhead": ok({ overhead_w: "90" }),
    }));
    await renderApp(SETTINGS);
    // 0.1 USD at 2.5 USD a dinar: 40 fils, read as the owner reads it.
    expect(await screen.findByText("40 فلس لكل KWH")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "تعديل الأرقام" }));
    await userEvent.click(screen.getAllByRole("button", { name: "عدّل التعرفة من 2026-10-01" })[0]);
    const field = await screen.findByLabelText("التعرفة من 2026-10-01");
    await userEvent.clear(field);
    await userEvent.type(field, "16");
    await userEvent.click(await screen.findByRole("button", { name: "أضف للتعديلات" }));
    await userEvent.click(await screen.findByRole("button", { name: "عدّل سحب الجهاز غير الكروت" }));
    const watts = await screen.findByLabelText("سحب الجهاز غير الكروت");
    await userEvent.clear(watts);
    await userEvent.type(watts, "90");
    await userEvent.click(await screen.findByRole("button", { name: "أضف للتعديلات" }));
    const bar = screen.getByRole("region", { name: "التعديلات" });
    expect(bar).toHaveTextContent("تعديلان ينتظران الحفظ");
    expect(bar).toHaveTextContent("40 فلس لكل KWH");
    expect(bar).toHaveTextContent("16 فلس لكل KWH");
    expect(bar).toHaveTextContent("90 واط");
    expect(calls.some((c) => c.method === "PUT")).toBe(false); // nothing is sent before «احفظ»
    await userEvent.click(within(bar).getByRole("button", { name: "احفظ التعديلين" }));
    await userEvent.type(await screen.findByLabelText("كلمة السر"), "act-pass");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    await waitFor(() => expect(bar).toHaveTextContent("حُفظ التعديلان وأُعيد الحساب."));
    const tariff = calls.filter((c) => c.method === "PUT" && c.url === "/api/tariffs/1");
    expect(tariff.map((c) => c.headers["X-Action-Password"])).toEqual([undefined, "act-pass"]);
    expect(JSON.parse(tariff[1].body!)).toEqual({ usd_per_kwh: "0.04000000" });
    const overhead = calls.filter((c) => c.method === "PUT" && c.url === "/api/electricity/overhead");
    // The password is asked once: the second change carries it from the start.
    expect(overhead.map((c) => c.headers["X-Action-Password"])).toEqual(["act-pass"]);
    expect(screen.getAllByLabelText("كلمة السر").length).toBeLessThanOrEqual(1);
  });

  it("enters a real bill: a preview of the gap and each ticked partner's part, then saves", async () => {
    const preview = "/api/electricity-bills/preview?project_id=7&period_start=2026-10-01&period_end=2026-10-31&amount=30&currency=LOCAL&partner_ids=1&partner_ids=2";
    const calls = mockApi(routes("admin", {
      [`GET ${preview}`]: ok({
        project_id: 7, period_start: "2026-10-01", period_end: "2026-10-31", amount: "30", currency: "LOCAL",
        bill_usd: "79.5", panel_usd: "75.5", gap_usd: "4",
        partners: [{ partner_id: 1, name: "Ali", percent: "75", gap_usd: "3" }, { partner_id: 2, name: "Badr", percent: "25", gap_usd: "1", joined_after: true }],
      }),
      "POST /api/electricity-bills": () => ({ status: 201, body: { id: 42 } }),
    }));
    const table = await within(await openBill()).findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    const main = within(table).getByText("Main").closest("tr")!;
    expect(main).toHaveTextContent(/منها فرق الفاتورة ⁦?\$2\.00/);
    await userEvent.click(within(main).getByRole("button", { name: "إدخال الفاتورة الحقيقية" }));
    const dialog = await screen.findByRole("dialog", { name: "الفاتورة الحقيقية: Main" });
    // Every partner of the project is ticked to start with.
    for (const name of ["Ali (60%)", "Badr (20%)", "Hasan (20%)"]) expect(within(dialog).getByRole("checkbox", { name })).toBeChecked();
    fireEvent.change(within(dialog).getByLabelText("من"), { target: { value: "2026-10-01" } });
    fireEvent.change(within(dialog).getByLabelText("إلى"), { target: { value: "2026-10-31" } });
    await userEvent.type(within(dialog).getByLabelText("مبلغ الفاتورة"), "30");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "Hasan (20%)" }));
    const box = await within(dialog).findByRole("region", { name: "قبل الحفظ" });
    await waitFor(() => expect(box).toHaveTextContent("$75.50"));
    expect(box).toHaveTextContent("$79.50");
    expect(box).toHaveTextContent("$4.00");
    expect(box).toHaveTextContent("يُحمَّل على الشركاء المحددين");
    const shares = within(box).getByRole("table");
    expect(within(shares).getByText("Ali (75%)").closest("tr")).toHaveTextContent("$3.00");
    expect(within(shares).getByText("Badr (25%)").closest("tr")).toHaveTextContent("$1.00");
    expect(within(shares).getByText("Badr (25%)").closest("tr")).toHaveTextContent("أول مساهمة له بعد نهاية الفترة");
    expect(within(shares).getByText("Ali (75%)").closest("tr")).not.toHaveTextContent("أول مساهمة");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/electricity-bills";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toEqual({
      project_id: 7, period_start: "2026-10-01", period_end: "2026-10-31", amount: "30", currency: "LOCAL", partner_ids: [1, 2],
    });
  });

  it("says who gets the remainder when the real bill is below the panel's figure", async () => {
    const preview = "/api/electricity-bills/preview?project_id=7&period_start=2026-10-01&period_end=2026-10-31&amount=20&currency=LOCAL&partner_ids=1&partner_ids=2&partner_ids=3";
    mockApi(routes("admin", {
      [`GET ${preview}`]: ok({
        project_id: 7, period_start: "2026-10-01", period_end: "2026-10-31", amount: "20", currency: "LOCAL",
        bill_usd: "53", panel_usd: "60", gap_usd: "-7",
        partners: [{ partner_id: 1, name: "Ali", percent: "60", gap_usd: "-4.2" }, { partner_id: 2, name: "Badr", percent: "20", gap_usd: "-1.4" },
          { partner_id: 3, name: "Hasan", percent: "20", gap_usd: "-1.4" }],
      }),
    }));
    const table = await within(await openBill()).findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    await userEvent.click(within(within(table).getByText("Main").closest("tr")!).getByRole("button", { name: "إدخال الفاتورة الحقيقية" }));
    const dialog = await screen.findByRole("dialog", { name: "الفاتورة الحقيقية: Main" });
    expect(within(dialog).getByRole("group", { name: /الشركاء الذين يتحملون الفرق أو يحصلون على الباقي/ })).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("من"), { target: { value: "2026-10-01" } });
    fireEvent.change(within(dialog).getByLabelText("إلى"), { target: { value: "2026-10-31" } });
    await userEvent.type(within(dialog).getByLabelText("مبلغ الفاتورة"), "20");
    const box = await within(dialog).findByRole("region", { name: "قبل الحفظ" });
    await waitFor(() => expect(within(box).getByTestId("bill-gap-line")).toHaveTextContent("الباقي"));
    expect(within(box).getByTestId("bill-gap-line")).toHaveTextContent("$7.00");
    expect(box).toHaveTextContent("يحصل عليه الشركاء المحددون");
    expect(within(within(box).getByRole("table")).getByText("Ali (60%)").closest("tr")).toHaveTextContent(/يحصل على.*\$4\.20/);
  });

  it("shows a gap under half a cent as no gap", async () => {
    const preview = "/api/electricity-bills/preview?project_id=7&period_start=2026-10-01&period_end=2026-10-31&amount=20&currency=LOCAL&partner_ids=1&partner_ids=2&partner_ids=3";
    mockApi(routes("admin", {
      [`GET ${preview}`]: ok({
        project_id: 7, period_start: "2026-10-01", period_end: "2026-10-31", amount: "20", currency: "LOCAL",
        bill_usd: "53.197", panel_usd: "53.2", gap_usd: "-0.003",
        partners: [{ partner_id: 1, name: "Ali", percent: "60", gap_usd: "-0.002" }, { partner_id: 2, name: "Badr", percent: "20", gap_usd: "-0.0005" },
          { partner_id: 3, name: "Hasan", percent: "20", gap_usd: "-0.0005" }],
      }),
    }));
    const table = await within(await openBill()).findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    await userEvent.click(within(within(table).getByText("Main").closest("tr")!).getByRole("button", { name: "إدخال الفاتورة الحقيقية" }));
    const dialog = await screen.findByRole("dialog", { name: "الفاتورة الحقيقية: Main" });
    fireEvent.change(within(dialog).getByLabelText("من"), { target: { value: "2026-10-01" } });
    fireEvent.change(within(dialog).getByLabelText("إلى"), { target: { value: "2026-10-31" } });
    await userEvent.type(within(dialog).getByLabelText("مبلغ الفاتورة"), "20");
    const box = await within(dialog).findByRole("region", { name: "قبل الحفظ" });
    await waitFor(() => expect(within(box).getByTestId("bill-gap-line")).toHaveTextContent("الفرق"));
    expect(within(box).getByTestId("bill-gap-line")).not.toHaveTextContent("الباقي");
    expect(within(box).getByTestId("bill-gap-line")).toHaveTextContent("$0.00");
    expect(box).not.toHaveTextContent("يحصل عليه الشركاء المحددون");
  });

  it("names a negative gap in the bill table «منها الباقي», unsigned", async () => {
    const view = overview(30);
    view.bill = [{ ...view.bill[0], gap_usd: "-7" }, view.bill[1]];
    mockApi(routes("admin", { "GET /api/electricity/overview?kind=gpu&days=30": ok(view) }));
    const table = await within(await openBill()).findByRole("table", { name: "فاتورة الكهرباء لكل مشروع" });
    const row = within(table).getByText("Main").closest("tr")!;
    expect(row).toHaveTextContent(/منها الباقي \W*\$7\.00/);
    expect(row).not.toHaveTextContent("-$");
    expect(row).not.toHaveTextContent("فرق الفاتورة");
  });

  it("names a saved bill's negative gap «الباقي», unsigned", async () => {
    const view = overview(30);
    view.bills = [{ ...view.bills![0], gap_usd: "-7", partners: [{ partner_id: 1, name: "Ali", percent: "100", gap_usd: "-7" }] }];
    mockApi(routes("admin", { "GET /api/electricity/overview?kind=gpu&days=30": ok(view) }));
    const list = await within(await openBill()).findByRole("region", { name: "الفواتير الحقيقية المدخلة" });
    expect(list).toHaveTextContent(/الباقي: \W*\$7\.00/);
    expect(list).not.toHaveTextContent("-$");
    expect(list).toHaveTextContent(/Ali 100% يحصل على/);
  });

  it("lists the bills entered and voids one with a reason", async () => {
    const calls = mockApi(routes("admin", { "POST /api/electricity-bills/41/void": ok({ status: "ok" }) }));
    const list = await within(await openBill()).findByRole("region", { name: "الفواتير الحقيقية المدخلة" });
    expect(list).toHaveTextContent("4.500 BHD");
    expect(list).toHaveTextContent("$11.93");
    expect(list).toHaveTextContent("$9.93");
    expect(list).toHaveTextContent("Ali 75%");
    await userEvent.click(within(list).getByRole("button", { name: "إلغاء الفاتورة" }));
    const dialog = await screen.findByRole("dialog", { name: "إلغاء فاتورة Main" });
    const confirm = within(dialog).getByRole("button", { name: "إلغاء الفاتورة" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("السبب"), "wrong amount");
    await userEvent.click(confirm);
    const isVoid = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/electricity-bills/41/void";
    await waitFor(() => expect(calls.some(isVoid)).toBe(true));
    expect(JSON.parse(calls.find(isVoid)!.body!)).toEqual({ reason: "wrong amount" });
  });

  it("shows a viewer the bills without the actions", async () => {
    mockApi(routes("viewer"));
    await renderApp(SETTINGS);
    const list = await screen.findByRole("region", { name: "الفواتير الحقيقية المدخلة" });
    expect(within(list).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "إدخال الفاتورة الحقيقية" })).not.toBeInTheDocument();
  });
});
