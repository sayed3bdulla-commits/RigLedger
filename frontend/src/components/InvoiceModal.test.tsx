import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { InvoiceData, PeriodWork, SavedInvoice } from "../api/partners";
import { makeMe, mockApi, renderApp, type Handler } from "../test/utils";
import { rateText } from "./InvoiceModal";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const line = (id: number, name: string, month: string, extra: Record<string, unknown>) => ({
  id, name, month, net_usd: "0", price_diff_usd: "0", profit_usd: "0", lines: [], due_usd: "0", paid_usd: "0", open_usd: "0",
  status: "open", paid_on: null, payment_id: null, running: false, due_on: "2026-12-01", payments: [], ...extra,
});
const DUES = {
  kind: "gpu", today: "2026-12-03", running: "2026-12", open_count: 1, open_usd: "21.00",
  months: [{
    month: "2026-11", running: false, from: null, to: "2026-11-30", due_on: "2026-12-01", days_left: -2, total_due_usd: "82.00", total_open_usd: "21.00",
    partners: [
      line(1, "أحمد", "2026-11", { profit_usd: "61.00", due_usd: "61.00", paid_usd: "61.00", status: "paid", paid_on: "2026-12-01", payment_id: 9 }),
      line(2, "سارة", "2026-11", { profit_usd: "21.00", due_usd: "21.00", open_usd: "21.00" }),
    ],
    electricity: [],
  }],
};

const work: PeriodWork = { rental_days: "20.4", mining_days: "4.6", idle_days: "5.0", worked_days: "25.0", elapsed_days: "30.0", active_days: 28,
  rental_pct: "68.0", mining_pct: "15.3", idle_pct: "16.7" };
const DATA: InvoiceData = {
  partner: { id: 1, name: "أحمد", code: "P1" }, kind: "gpu", month: "2026-11", month_name: { ar: "نوفمبر 2026", en: "November 2026" },
  from: "2026-11-01", to: "2026-12-01", last: "2026-11-30", issued_on: "2026-12-03", number: "INV-G-202611-001", days: 30,
  status: "paid", whole_month: true, paid: { usd: "61.00", on: "2026-12-01", month: "2026-11" },
  money: { rental_usd: "70.00", mining_usd: "10.00", revenue_usd: "80.00", fees_usd: "4.00", electricity_usd: "12.76", electricity_local: "4.798",
    expenses_usd: "2.24", net_usd: "61.00", total_usd: "61.00", adjustments: [],
    platform_fees_usd: "2.75", fixed_fee_usd: "1.25", fixed_fee_local: "0.470", net_local: "22.936", total_local: "22.936" },
  electricity: { kwh: "300", project_kwh: "600", cost_usd: "12.76", cost_local: "4.798", tariff_usd_per_kwh: "0.04255319", tariff_local_per_kwh: "0.016000",
    effective_usd_per_kwh: "0.042533", effective_local_per_kwh: "0.015993", local_usd: "2.659574468" },
  work,
  recovery: { capital: "500", recovered: "125", remaining: "375", recovered_pct: "25.0", recent_net: "60", recent_days: 30, avg_daily: "2", days_left: 188 },
  projects: [{ id: 7, name: "RTX 3090", percent: "50", kwh: "300", electricity_local: "4.798", price: { source: "tariff", usd_per_kwh: "0.04255319", local_per_kwh: "0.016000" },
    rental_pct: "68.0", mining_pct: "15.3", worked_days: "25.0", net: "61", rental_usd: "70.00", mining_usd: "10.00", revenue: "80.00", electricity: "12.76" }],
  expenses: [{ id: 3, day: "2026-11-10", category: "cooling", description: "مروحة", amount_usd: "4.48" }],
};
const SAVED: SavedInvoice = {
  id: 5, number: "INV-G-202611-001", kind: "gpu", partner_id: 1, partner: "أحمد", month: "2026-11", month_name: DATA.month_name,
  from: "2026-11-01", to: "2026-12-01", issued_on: "2026-12-03", status: "paid", total_usd: "61.00", net_usd: "61.00",
  voided_at: null, void_reason: null, automatic: true,
};
const PERIOD = ok({ month: "2026-11", from: "2026-11-01", to: "2026-12-01" });

/** «سجل الأشهر», the month-by-month list on the overview (the old dues page). */
async function openMonths() {
  await renderApp("/");
  await userEvent.click(await screen.findByRole("button", { name: "سجل الأشهر" }));
  return screen.findByRole("dialog", { name: "سجل الأشهر" });
}

afterEach(() => localStorage.clear());

describe("invoice", () => {
  it("writes a price per kWh with at least three decimals", () => {
    expect(rateText("0.016000")).toBe("0.016");
    expect(rateText("0.0300800")).toBe("0.03008");
    expect(rateText("2.659574468")).toBe("2.659574");
    expect(rateText(null)).toBe("—");
  });

  it("opens the month's saved invoice: paid, in days, each figure once, with its PDF", async () => {
    mockApi({
      "GET /api/auth/me": ok(makeMe("viewer")),
      "GET /api/dues?kind=gpu": ok(DUES),
      "GET /api/invoices?kind=gpu&partner_id=1": ok([SAVED]),
      "GET /api/invoices/period?month=2026-11": PERIOD,
      "GET /api/invoices/5": ok({ ...SAVED, data: DATA }),
    });
    const months = await openMonths();
    await userEvent.click(await within(months).findByRole("button", { name: "فاتورة أحمد لشهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: /فاتورة أحمد/ });
    await within(dialog).findAllByText("2026-11-01 → 2026-12-01");
    expect(within(dialog).getByRole("status")).toHaveTextContent("تم دفع المبلغ");
    expect(dialog).toHaveTextContent("20.4 يوم");
    expect(dialog).not.toHaveTextContent("ساعة");
    expect(dialog).not.toHaveTextContent("المستحق");
    expect(dialog).not.toHaveTextContent("المتبقي$");
    expect(dialog).toHaveTextContent("0.016 د.ب لكل KWH");
    expect(dialog).toHaveTextContent("نحو 188 يوم");
    expect(dialog).toHaveTextContent("رسوم المنصة والسحب (0.470 د.ب)"); // the fixed fee, in dinars too
    expect(dialog).toHaveTextContent("صافي الربح (22.936 د.ب)");
    expect(within(dialog).getByRole("link", { name: "تنزيل الفاتورة PDF" })).toHaveAttribute("href", "/api/invoices/5/pdf?lang=ar");
    expect(within(dialog).getByRole("link", { name: "نسخة إنجليزية" })).toHaveAttribute("href", "/api/invoices/5/pdf?lang=en");
    expect(within(dialog).getByRole("region", { name: "فواتير هذا الشريك المحفوظة" })).toHaveTextContent("حُفظت عند الدفع");
    expect(within(dialog).queryByLabelText("من")).not.toBeInTheDocument(); // a saved one isn't edited
    // One project is still shown, with what it earned and its electricity (the owner, 2026-12-13).
    const projects = within(dialog).getByRole("region", { name: "مشاريعك وما حصّله كل مشروع" });
    const row = within(projects).getByText("RTX 3090").closest("tr")!;
    expect(row).toHaveTextContent("$70.00");
    expect(row).toHaveTextContent("$10.00");
    expect(row).toHaveTextContent("4.798 د.ب");
    expect(row).toHaveTextContent("$61.00");
  });

  // Round 6: the install's own local currency, its places and sub-unit, or none beside the dollar.
  const openWith = async (currency: Record<string, unknown>, data: InvoiceData) => {
    mockApi({
      "GET /api/auth/me": ok(makeMe("viewer")),
      "GET /api/settings": ok({ timezone: "Asia/Bahrain", local_currency: currency }),
      "GET /api/dues?kind=gpu": ok(DUES),
      "GET /api/invoices?kind=gpu&partner_id=1": ok([SAVED]),
      "GET /api/invoices/period?month=2026-11": PERIOD,
      "GET /api/invoices/5": ok({ ...SAVED, data }),
    });
    const months = await openMonths();
    await userEvent.click(await within(months).findByRole("button", { name: "فاتورة أحمد لشهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: /فاتورة أحمد/ });
    await within(dialog).findAllByText("2026-11-01 → 2026-12-01");
    return dialog;
  };

  it("writes riyals to two places, with the tariff in halalas", async () => {
    const SAR = { code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س", decimals: 2,
      subunit_en: "halalas", subunit_ar: "هللة", subunit_factor: 100, is_usd: false, rate: null, auto_rate: false, in_use: true };
    const dialog = await openWith(SAR, {
      ...DATA,
      money: { ...DATA.money, electricity_local: "47.84", fixed_fee_local: "4.69", net_local: "228.72", total_local: "228.72" },
      electricity: { ...DATA.electricity, cost_local: "47.84", tariff_local_per_kwh: "0.160000", effective_local_per_kwh: "0.159500", local_usd: "0.2667" },
      projects: [{ ...DATA.projects[0], electricity_local: "47.84", price: { source: "tariff", usd_per_kwh: "0.04255319", local_per_kwh: "0.160000" } }],
    });
    await waitFor(() => expect(dialog).toHaveTextContent("صافي الربح (228.72 ر.س)"));
    expect(dialog).toHaveTextContent("رسوم المنصة والسحب (4.69 ر.س)");
    expect(dialog).toHaveTextContent("0.16 ر.س لكل KWH (16.0 هللة)");
    expect(dialog).not.toHaveTextContent("د.ب");
    expect(dialog).not.toHaveTextContent("فلس");
    const row = within(within(dialog).getByRole("region", { name: "مشاريعك وما حصّله كل مشروع" })).getByText("RTX 3090").closest("tr")!;
    expect(row).toHaveTextContent("47.84 ر.س");
  });

  it("shows each amount once when the local currency is the dollar", async () => {
    const USD = { code: "USD", name_en: "US dollars", name_ar: "الدولار الأمريكي", symbol_en: "$", symbol_ar: "$", decimals: 2,
      subunit_en: "cents", subunit_ar: "سنت", subunit_factor: 100, is_usd: true, rate: null, auto_rate: false, in_use: false };
    const dialog = await openWith(USD, {
      ...DATA,
      money: { ...DATA.money, electricity_local: "12.76", fixed_fee_local: "1.25", net_local: "61.00", total_local: "61.00" },
      electricity: { ...DATA.electricity, cost_local: "12.76", tariff_local_per_kwh: "0.04255319", effective_local_per_kwh: "0.042533", local_usd: "1" },
    });
    await waitFor(() => expect(dialog).not.toHaveTextContent("صافي الربح ("));
    expect(dialog).not.toHaveTextContent("رسوم المنصة والسحب (");
    expect(dialog).not.toHaveTextContent("الكهرباء (");
    expect(dialog).not.toHaveTextContent("د.ب");
    expect(dialog).not.toHaveTextContent("1 $ =");
  });

  it("says nothing of renting or cards on an ASIC partner's invoice", async () => {
    localStorage.setItem("panel-section", "asic");
    const asicWork: PeriodWork = { ...work, rental_days: "0", rental_pct: "0", mining_days: "25.0", mining_pct: "83.3" };
    const asicData: InvoiceData = { ...DATA, kind: "asic", work: asicWork, money: { ...DATA.money, rental_usd: "0.00", mining_usd: "80.00" },
      projects: [{ ...DATA.projects[0], name: "Miners A", rental_usd: "0.00", rental_pct: "0", mining_usd: "80.00", mining_pct: "83.3" }] };
    const asicSaved = { ...SAVED, kind: "asic" as const, number: "INV-A-202611-001" };
    mockApi({
      "GET /api/auth/me": ok(makeMe("viewer")),
      "GET /api/dues?kind=asic": ok({ ...DUES, kind: "asic" }),
      "GET /api/invoices?kind=asic&partner_id=1": ok([asicSaved]),
      "GET /api/invoices/period?month=2026-11": PERIOD,
      "GET /api/invoices/5": ok({ ...asicSaved, data: asicData }),
    });
    const months = await openMonths();
    await userEvent.click(await within(months).findByRole("button", { name: "فاتورة أحمد لشهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: /فاتورة أحمد/ });
    await within(dialog).findAllByText("2026-11-01 → 2026-12-01");
    expect(dialog).toHaveTextContent("التشغيل: التعدين");
    expect(dialog).toHaveTextContent("نسبة التشغيل");
    expect(dialog).not.toHaveTextContent(/تأجير|مؤجَّر|الإشغال|كرت|كروت/);
  });

  it("makes a new invoice for other dates, from the 1st to the next 1st by default, and saves it", async () => {
    const calls = mockApi({
      "GET /api/auth/me": ok(makeMe("admin")),
      "GET /api/dues?kind=gpu": ok(DUES),
      "GET /api/invoices?kind=gpu&partner_id=2": ok([]),
      "GET /api/invoices/period?month=2026-11": PERIOD,
      "GET /api/invoices/preview?kind=gpu&partner_id=2&from=2026-11-01&to=2026-12-01": ok({ ...DATA, number: null, status: "open", paid: null }),
      "GET /api/invoices/preview?kind=gpu&partner_id=2&from=2026-11-05&to=2026-12-01": ok({ ...DATA, from: "2026-11-05", number: null, status: "open", paid: null }),
      "POST /api/invoices": () => ({ status: 201, body: { ...SAVED, id: 6, partner_id: 2, automatic: false, data: DATA } }),
      "GET /api/invoices/6": ok({ ...SAVED, id: 6, data: DATA }),
    });
    const sara = (await within(await openMonths()).findByText("سارة")).closest("li")!;
    await userEvent.click(within(sara as HTMLElement).getByRole("button", { name: "فاتورة سارة لشهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: /فاتورة/ });
    const from = await within(dialog).findByLabelText("من");
    await waitFor(() => expect(from).toHaveValue("2026-11-01"));
    expect(within(dialog).getByLabelText(/^إلى/)).toHaveValue("2026-12-01");
    expect(within(dialog).queryByRole("link", { name: "تنزيل الفاتورة PDF" })).not.toBeInTheDocument(); // saved first
    await userEvent.clear(from);
    await userEvent.type(from, "2026-11-05");
    await within(dialog).findByText("2026-11-05 → 2026-12-01");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ الفاتورة" }));
    const post = await waitFor(() => { const c = calls.find((x) => x.method === "POST" && x.url === "/api/invoices"); expect(c).toBeTruthy(); return c!; });
    expect(JSON.parse(post.body!)).toEqual({ kind: "gpu", partner_id: 2, from: "2026-11-05", to: "2026-12-01" });
  });

  it("opens the invoice saved with a payment right after «تم الدفع»", async () => {
    mockApi({
      "GET /api/auth/me": ok(makeMe("admin")),
      "GET /api/dues?kind=gpu": ok(DUES),
      "POST /api/dues/pay": () => ({ status: 201, body: [] }),
      "GET /api/invoices?kind=gpu&partner_id=2": ok([{ ...SAVED, id: 7, partner_id: 2, partner: "سارة" }]),
      "GET /api/invoices/period?month=2026-11": PERIOD,
      "GET /api/invoices/7": ok({ ...SAVED, id: 7, data: { ...DATA, partner: { id: 2, name: "سارة", code: "P2" } } }),
    });
    const sara = (await within(await openMonths()).findByText("سارة")).closest("li")!;
    await userEvent.click(within(sara as HTMLElement).getByRole("button", { name: "دفع المستحق" }));
    const pay = await screen.findByRole("dialog", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" });
    await userEvent.click(within(pay).getByRole("button", { name: "تسجيل الدفعة" }));
    const dialog = await screen.findByRole("dialog", { name: /فاتورة سارة/ });
    expect(dialog).toHaveTextContent("سُجّل الدفع وحُفظت فاتورته مع الشريك");
    expect(await within(dialog).findByRole("link", { name: "تنزيل الفاتورة PDF" })).toHaveAttribute("href", "/api/invoices/7/pdf?lang=ar");
  });
});
