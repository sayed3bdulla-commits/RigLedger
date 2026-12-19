import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { PartnerCardData } from "../api/partnerCard";
import { dues, project, projects } from "../pages/overview/fixtures";
import { makeMe, mockApi, renderApp, type Handler } from "../test/utils";

const ok = (body: unknown): Handler => () => ({ status: 200, body });

const STATEMENT = {
  from: "2026-10-29", to: "2026-11-27",
  partners: [{
    id: 1, name: "أحمد", revenue: "50", fees: "0", electricity: "2.5", expenses: "0", net: "47.5", paid: "10", owed: "37.5", contributed: "300", unconfirmed: false,
    recovery: { capital: "300", recovered: "47.5", remaining: "252.5", recovered_pct: "15.8", recent_net: "47.5", recent_days: 3, avg_daily: "2.5", days_left: 101 },
    projects: [{ id: 7, name: "المشروع الأول", percent: "75", contributed: "300", revenue: "50", fees: "0", electricity: "2.5", expenses: "0", net: "47.5", month_net: "1.5", total_net: "47.5", paid_total: "10", owed: "37.5" }],
  }],
  totals: { revenue: "50", fees: "0", electricity: "2.5", expenses: "0", net: "47.5", paid: "10", owed: "37.5", contributed: "300" },
  projects: [{ id: 7, name: "المشروع الأول", capital_usd: "400", partners: [{ id: 1, name: "أحمد", percent: "75", contributed_usd: "300" }] }],
  electricity: [], electricity_payments: [],
};

const days = Array.from({ length: 30 }, (_, i) => ({ day: new Date(Date.UTC(2026, 9, 29 + i)).toISOString().slice(0, 10), net: i === 28 ? "4.5" : "0" }));

function card(over: Partial<PartnerCardData["electricity"]> = {}): PartnerCardData {
  return {
    id: 1, name: "أحمد", code: "A",
    totals: { contributed: "300.00", revenue: "50.00", fees: "0.00", electricity: "2.50", expenses: "0.00", net: "47.50", paid: "10.00", owed: "37.50", price_diff: "0.00" },
    recovery: { capital: "300", recovered: "47.5", remaining: "252.5", recovered_pct: "15.8", recent_net: "47.5", recent_days: 3, avg_daily: "2.5", days_left: 101 },
    daily: days.slice(0, 29).concat({ day: "2026-11-27", net: "-1.25" }),
    projects: [
      { id: 7, name: "المشروع الأول", contributed: "200.00", percent: "75.000000", net: "40.00", owed: "30.00" },
      { id: 8, name: "المشروع الثاني", contributed: "100.00", percent: "25.000000", net: "7.50", owed: "7.50" },
    ],
    electricity: {
      price: null, tariff_usd_per_kwh: "0.100000000000000000", local_usd: "2.659574468085106383", history: [], saved_usd: "0",
      projects: [{ id: 7, name: "المشروع الأول", price: null, applies: "tariff" }, { id: 8, name: "المشروع الثاني", price: null, applies: "tariff" }],
      ...over,
    },
    payments: [{ id: 3, occurred_on: "2026-11-20", amount_usd: "10.00000000", kind: "settlement", project: "المشروع الأول" }],
  };
}

const ALL_PRICE = { amount: "0.01600000", currency: "LOCAL" as const, usd_per_kwh: "0.04255319", since: "2026-11-27" };
const OWN = card({
  price: ALL_PRICE,
  projects: [{ id: 7, name: "المشروع الأول", price: ALL_PRICE, applies: "all" }, { id: 8, name: "المشروع الثاني", price: ALL_PRICE, applies: "all" }],
  history: [{ effective_from: "2026-11-27", amount: "0.01600000", currency: "LOCAL", project_id: null, project: null, use_tariff: false }],
  saved_usd: "3.00000000",
});
/** The second project has its own price, set after the price for all. */
const PER_PROJECT = card({
  price: ALL_PRICE,
  projects: [
    { id: 7, name: "المشروع الأول", price: ALL_PRICE, applies: "all" },
    { id: 8, name: "المشروع الثاني", price: { amount: "0.05000000", currency: "USD", usd_per_kwh: "0.05000000", since: "2026-11-27" }, applies: "own" },
  ],
  history: [
    { effective_from: "2026-11-27", amount: "0.05000000", currency: "USD", project_id: 8, project: "المشروع الثاني", use_tariff: false },
    { effective_from: "2026-11-26", amount: "0.01600000", currency: "LOCAL", project_id: null, project: null, use_tariff: false },
  ],
  saved_usd: "3.00000000",
});

function routes(role: Parameters<typeof makeMe>[0], body: PartnerCardData = card(), extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": ok(makeMe(role)),
    "GET /api/partners/statement?kind=gpu&preset=this_month": ok(STATEMENT),
    "GET /api/partners/1/card?kind=gpu": ok(body),
    ...extra,
  };
}

async function openCard() {
  await renderApp("/");
  const table = await screen.findByRole("table", { name: "الشركاء" });
  await userEvent.click(within(table).getByRole("button", { name: "أحمد" }));
  const dialog = await screen.findByRole("dialog", { name: "أحمد" });
  await within(dialog).findByText("المستحق الآن");
  return dialog;
}

afterEach(() => localStorage.clear());

describe("partner card", () => {
  it("opens from a partner name and shows owed, put in, paid and net", async () => {
    const calls = mockApi(routes("viewer"));
    const dialog = await openCard();
    const figures = within(dialog).getByRole("region", { name: "أرقامه" });
    expect(within(figures).getByText("المستحق الآن").closest(".gp-figure")).toHaveTextContent("$37.50");
    expect(within(figures).getByText("ما وضعه").closest(".gp-figure")).toHaveTextContent("$300.00");
    expect(within(figures).getByText("ما دُفع له").closest(".gp-figure")).toHaveTextContent("$10.00");
    expect(within(figures).getByText("صافيه منذ البداية").closest(".gp-figure")).toHaveTextContent("$47.50");
    expect(within(dialog).getByTestId("pcard-days-left")).toHaveTextContent("101 يوم");
    expect(within(dialog).getByTestId("pcard-price")).toHaveTextContent("سعر الشبكة");
    expect(within(dialog).getByTestId("pcard-price")).toHaveTextContent("$0.10");
    expect(calls.some((c) => c.url === "/api/partners/1/card?kind=gpu")).toBe(true);
  });

  it("lists the months still open under what is owed, which stays all time", async () => {
    const body = card();
    body.open_months = [{ month: "2026-11", open_usd: "21.00" }, { month: "2026-12", open_usd: "16.50" }];
    mockApi(routes("viewer", body));
    const dialog = await openCard();
    const owed = within(within(dialog).getByRole("region", { name: "أرقامه" })).getByText("المستحق الآن").closest(".gp-figure")!;
    expect(owed).toHaveTextContent("$37.50");
    expect(owed).toHaveTextContent(/أشهر غير مدفوعة: نوفمبر 2026 \W*\$21\.00\W* وديسمبر 2026 \W*\$16\.50/);
    expect(within(owed as HTMLElement).getByRole("link", { name: "المستحقات" })).toHaveAttribute("href", "/?dues=1");
  });

  it("labels the estimated part of what is owed and of the net", async () => {
    const body = card();
    body.totals = { ...body.totals, estimated: "1.20", estimated_owed: "2.40" };
    body.projects = [{ ...body.projects[0], estimated_owed: "2.40" }, body.projects[1]];
    mockApi(routes("viewer", body));
    const dialog = await openCard();
    const figures = within(dialog).getByRole("region", { name: "أرقامه" });
    expect(within(figures).getByText("المستحق الآن").closest(".gp-figure")).toHaveTextContent(/منها تقديري \W*\$2\.40/);
    expect(within(figures).getByText("صافيه منذ البداية").closest(".gp-figure")).toHaveTextContent(/منها تقديري \W*\$1\.20/);
    const table = within(dialog).getByRole("table", { name: "حسب المشروع" });
    expect(within(table).getByText("المشروع الأول").closest("tr")!).toHaveTextContent(/منها تقديري \W*\$2\.40/);
    expect(within(table).getByText("المشروع الثاني").closest("tr")!).not.toHaveTextContent("منها تقديري");
  });

  it("shows the per-project rows", async () => {
    mockApi(routes("viewer"));
    const dialog = await openCard();
    const table = within(dialog).getByRole("table", { name: "حسب المشروع" });
    const first = within(table).getByText("المشروع الأول").closest("tr")!;
    expect(first).toHaveTextContent("$200.00");
    expect(first).toHaveTextContent("75%");
    expect(within(table).queryByRole("columnheader", { name: "نسبة الكهرباء" })).not.toBeInTheDocument();
    expect(first).toHaveTextContent("$40.00");
    expect(first).toHaveTextContent("$30.00");
    expect(within(table).getByText("المشروع الثاني").closest("tr")).toHaveTextContent("$7.50");
    const payments = within(dialog).getByRole("list", { name: "آخر الدفعات" });
    expect(payments).toHaveTextContent("$10.00");
  });

  it("shows their own price in dinars, the dollars it makes and the difference since then", async () => {
    mockApi(routes("viewer", OWN));
    const dialog = await openCard();
    const price = within(dialog).getByTestId("pcard-price");
    expect(price).toHaveTextContent(/0\.016\W* د\.ب/); // the figure is isolated left-to-right
    expect(price).toHaveTextContent("$0.0426");
    expect(within(dialog).getByTestId("pcard-saved")).toHaveTextContent("$3.00");
    expect(within(dialog).getByRole("list", { name: "سجل السعر" })).toHaveTextContent(/0\.016\W* د\.ب/);
  });

  it("edits the price in dinars and sends currency LOCAL with the action password", async () => {
    const replies: Array<{ status: number; body?: unknown }> = [{ status: 428, body: { detail: "action_password_required" } }];
    const calls = mockApi(routes("partner_manager", card(), {
      "POST /api/partners/1/electricity-price": () => replies.shift() ?? { status: 200, body: OWN },
    }));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    await userEvent.click(within(dialog).getByRole("radio", { name: "د.ب" }));
    await userEvent.type(within(dialog).getByLabelText(/السعر لكل KWH/), "0.016");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await userEvent.type(await screen.findByLabelText("كلمة السر"), "act-pass");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    await waitFor(() => {
      const sent = calls.filter((c) => c.method === "POST" && c.url === "/api/partners/1/electricity-price");
      expect(sent).toHaveLength(2);
      expect(JSON.parse(sent[1].body!)).toEqual({ amount: "0.016", currency: "LOCAL", kind: "gpu", project_id: null });
      expect(sent[1].headers["X-Action-Password"]).toBe("act-pass");
    });
    expect(await within(dialog).findByTestId("pcard-saved")).toHaveTextContent("$3.00");
  });

  it("sets the price of the project chip chosen, with its project_id", async () => {
    const calls = mockApi(routes("admin", card(), { "POST /api/partners/1/electricity-price": ok(PER_PROJECT) }));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    const scope = within(dialog).getByRole("radiogroup", { name: "لأي مشروع" });
    expect(within(scope).getByRole("radio", { name: "كل المشاريع" })).toBeChecked();
    await userEvent.click(within(scope).getByRole("radio", { name: "المشروع الثاني" }));
    await userEvent.click(within(dialog).getByRole("radio", { name: "$" }));
    await userEvent.type(within(dialog).getByLabelText(/السعر لكل KWH/), "0.05");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/partners/1/electricity-price");
      expect(JSON.parse(post!.body!)).toEqual({ amount: "0.05", currency: "USD", kind: "gpu", project_id: 8 });
    });
  });

  it("«كل المشاريع» sets the price for all projects: project_id null", async () => {
    const calls = mockApi(routes("admin", card(), { "POST /api/partners/1/electricity-price": ok(OWN) }));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    const scope = within(dialog).getByRole("radiogroup", { name: "لأي مشروع" });
    await userEvent.click(within(scope).getByRole("radio", { name: "المشروع الأول" }));
    await userEvent.click(within(scope).getByRole("radio", { name: "كل المشاريع" }));
    await userEvent.type(within(dialog).getByLabelText(/السعر لكل KWH/), "0.016");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/partners/1/electricity-price");
      expect(JSON.parse(post!.body!)).toEqual({ amount: "0.016", currency: "LOCAL", kind: "gpu", project_id: null });
    });
  });

  it("lists what each project pays today and why, and the scope of each change", async () => {
    mockApi(routes("viewer", PER_PROJECT));
    const dialog = await openCard();
    const list = within(dialog).getByRole("list", { name: "السعر في كل مشروع اليوم" });
    const first = within(list).getByText("المشروع الأول").closest("li")!;
    expect(first).toHaveTextContent("سعره لكل المشاريع");
    expect(first).toHaveTextContent(/0\.016\W* د\.ب/);
    const second = within(list).getByText("المشروع الثاني").closest("li")!;
    expect(second).toHaveTextContent("سعره لهذا المشروع");
    expect(second).toHaveTextContent("$0.05");
    const history = within(dialog).getByRole("list", { name: "سجل السعر" });
    expect(within(history).getByText("المشروع الثاني").closest("li")).toHaveTextContent("$0.05");
    expect(within(history).getByText("كل المشاريع").closest("li")).toHaveTextContent(/0\.016\W* د\.ب/);
  });

  it("shows the grid price as the source when nothing is set, and no chips for one project", async () => {
    const one = card();
    one.electricity.projects = one.electricity.projects.slice(0, 1);
    mockApi(routes("admin", one));
    const dialog = await openCard();
    expect(within(dialog).queryByRole("list", { name: "السعر في كل مشروع اليوم" })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    expect(within(dialog).queryByRole("radiogroup", { name: "لأي مشروع" })).not.toBeInTheDocument();
  });

  it("names the grid price as the source of each project without a price", async () => {
    mockApi(routes("viewer"));
    const dialog = await openCard();
    const list = within(dialog).getByRole("list", { name: "السعر في كل مشروع اليوم" });
    expect(within(list).getAllByText("سعر الشبكة")).toHaveLength(2);
  });

  it("puts one project on the grid price, or back on the price for all, with the right mode", async () => {
    const calls = mockApi(routes("admin", PER_PROJECT, { "POST /api/partners/1/electricity-price": ok(PER_PROJECT) }));
    const posts = () => calls.filter((c) => c.method === "POST" && c.url === "/api/partners/1/electricity-price").map((c) => JSON.parse(c.body!));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    const scope = within(dialog).getByRole("radiogroup", { name: "لأي مشروع" });
    // «كل المشاريع»: only the grid button for all, and the warning that it replaces the project's own price
    expect(within(dialog).getByRole("button", { name: "رجوع لسعر الشبكة" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "سعر الشبكة لهذا المشروع" })).not.toBeInTheDocument();
    expect(dialog).toHaveTextContent("يحل محل سعر كل مشروع له سعر خاص");
    // the second project has its own price: both buttons
    await userEvent.click(within(scope).getByRole("radio", { name: "المشروع الثاني" }));
    expect(within(dialog).queryByRole("button", { name: "رجوع لسعر الشبكة" })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "سعر الشبكة لهذا المشروع" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]).toEqual({ amount: null, currency: "USD", kind: "gpu", project_id: 8, mode: "tariff" });

    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    await userEvent.click(within(within(dialog).getByRole("radiogroup", { name: "لأي مشروع" })).getByRole("radio", { name: "المشروع الثاني" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "يتبع سعر كل المشاريع" }));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1]).toEqual({ amount: null, currency: "USD", kind: "gpu", project_id: 8, mode: "follow_all" });
  });

  it("offers no «follow all» without a price for all, and none for a project that follows it", async () => {
    const noAll = card({ projects: [
      { id: 7, name: "المشروع الأول", price: null, applies: "tariff" },
      { id: 8, name: "المشروع الثاني", price: { amount: "0.05000000", currency: "USD", usd_per_kwh: "0.05000000", since: "2026-11-27" }, applies: "own" },
    ] });
    mockApi(routes("admin", noAll));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    const scope = within(dialog).getByRole("radiogroup", { name: "لأي مشروع" });
    await userEvent.click(within(scope).getByRole("radio", { name: "المشروع الثاني" }));
    expect(within(dialog).getByRole("button", { name: "سعر الشبكة لهذا المشروع" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "يتبع سعر كل المشاريع" })).not.toBeInTheDocument();
    // already on the grid: nothing to press
    await userEvent.click(within(scope).getByRole("radio", { name: "المشروع الأول" }));
    expect(within(dialog).queryByRole("button", { name: "سعر الشبكة لهذا المشروع" })).not.toBeInTheDocument();
  });

  it("hides the edit button without manage_partners", async () => {
    mockApi(routes("viewer"));
    const dialog = await openCard();
    expect(within(dialog).queryByRole("button", { name: "تعديل السعر" })).not.toBeInTheDocument();
  });

  it("back to the grid price sends amount null", async () => {
    const calls = mockApi(routes("admin", OWN, { "POST /api/partners/1/electricity-price": ok(card()) }));
    const dialog = await openCard();
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "رجوع لسعر الشبكة" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/partners/1/electricity-price");
      expect(JSON.parse(post!.body!)).toEqual({ amount: null, currency: "LOCAL", kind: "gpu", project_id: null });
    });
  });

  it("opens from the capital's shares", async () => {
    mockApi(routes("viewer", card(), { "GET /api/projects?kind=gpu": ok(projects([project(7, "المشروع الأول", [[1, "أحمد", "300"]])])) }));
    await renderApp("/");
    const shares = await screen.findByRole("list", { name: "حصة كل شريك" });
    await userEvent.click(within(shares).getByRole("button", { name: "أحمد" }));
    const dialog = await screen.findByRole("dialog", { name: "أحمد" });
    expect(await within(dialog).findByText("المستحق الآن")).toBeInTheDocument();
  });

  it("keeps the keyboard in the card: into the amount when the form opens, back to the button when it closes", async () => {
    mockApi(routes("admin"));
    const dialog = await openCard();
    const edit = within(dialog).getByRole("button", { name: "تعديل السعر" });
    await userEvent.click(edit);
    await waitFor(() => expect(within(dialog).getByLabelText(/السعر لكل KWH/)).toHaveFocus());
    await userEvent.click(within(dialog).getByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "تعديل السعر" })).toHaveFocus());
    expect(within(dialog).queryByLabelText(/السعر لكل KWH/)).not.toBeInTheDocument();
  });

  it("never shows an approximately sign, and adds fees to the net's parts when there are any", async () => {
    const fees = { ...OWN, totals: { ...OWN.totals, fees: "5.00", net: "42.50" } };
    mockApi(routes("admin", fees));
    const dialog = await openCard();
    expect(within(dialog).getByTestId("pcard-price")).toHaveTextContent(/\$0\.0426\W*\/KWH/);
    expect(within(dialog).getByText("صافيه منذ البداية").closest(".gp-figure")).toHaveTextContent("الرسوم");
    await userEvent.click(within(dialog).getByRole("button", { name: "تعديل السعر" }));
    await userEvent.type(within(dialog).getByLabelText(/السعر لكل KWH/), "0.0165");
    expect(dialog).not.toHaveTextContent("≈");
  });

  it("opens over the month list, where Escape closes only the card, and its link shows that partner's months", async () => {
    const body = card();
    body.open_months = [{ month: "2026-11", open_usd: "21.00" }];
    mockApi(routes("viewer", body, { "GET /api/dues?kind=gpu": ok(dues()) }));
    await renderApp("/?dues=all");
    const months = await screen.findByRole("dialog", { name: "سجل الأشهر" });
    const open = async () => {
      await userEvent.click((await within(months).findAllByRole("button", { name: "أحمد" }))[0]);
      const dialog = await screen.findByRole("dialog", { name: "أحمد" });
      await within(dialog).findByText("المستحق الآن");
      return dialog;
    };
    await open();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "أحمد" })).not.toBeInTheDocument());
    expect(screen.getByRole("dialog", { name: "سجل الأشهر" })).toBeInTheDocument();

    const again = await open();
    const owed = within(within(again).getByRole("region", { name: "أرقامه" })).getByText("المستحق الآن").closest(".gp-figure")!;
    await userEvent.click(within(owed as HTMLElement).getByRole("link", { name: "المستحقات" }));
    expect(await screen.findByRole("dialog", { name: "سجل الأشهر · أحمد" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "أحمد" })).not.toBeInTheDocument());
  });

  it("opens on the side being looked at", async () => {
    localStorage.setItem("panel-section", "asic");
    const calls = mockApi({
      "GET /api/auth/me": ok(makeMe("viewer")),
      "GET /api/partners/statement?kind=asic&preset=this_month": ok(STATEMENT),
      "GET /api/partners/1/card?kind=asic": ok(card()),
    });
    const dialog = await openCard();
    expect(within(dialog).getByRole("region", { name: "أرقامه" })).toHaveTextContent("$37.50");
    expect(calls.some((c) => c.url === "/api/partners/1/card?kind=asic")).toBe(true);
    expect(calls.some((c) => c.url === "/api/partners/1/card?kind=gpu")).toBe(false);
  });
});
