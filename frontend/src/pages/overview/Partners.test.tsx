import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";

import { mockApi, renderApp } from "../../test/utils";
import { dues, ok, overviewData, pageRoutes, statement } from "./fixtures";

const table = () => screen.findByRole("table", { name: "الشركاء" });
const row = (t: HTMLElement, name: string) => within(t).getByText(name).closest("tr") as HTMLElement;
const cells = (tr: HTMLElement) => within(tr).getAllByRole("cell").map((c) => c.textContent?.replace(/[⁦-⁩]/g, ""));

afterEach(() => localStorage.clear());

describe("overview: the partners table", () => {
  it("gives each partner's share, income, electricity, net, paid and owed, then electricity to pay and the totals", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const t = await table();
    expect(within(t).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["الشريك", "النسبة", "الدخل", "الكهرباء", "الصافي", "دُفع", "المستحق", "أشهر لم تُدفع"]);
    expect(cells(row(t, "أحمد")).slice(1, 7)).toEqual(["60%", "$600.00", "− $90.00", "$510.00", "$0.00", "$410.00"]);
    const sara = row(t, "سارة");
    expect(cells(sara).slice(1, 5)).toEqual(["40%", "$400.00", "− $60.00", "-$12.50"]);
    const losses = within(sara).getAllByText("-$12.50", { exact: false }); // net and owed, both red
    expect(losses).toHaveLength(2);
    losses.forEach((x) => expect(x).toHaveClass("ov-loss"));
    // the month's electricity still to pay, then the totals (paid = what was paid of this month)
    const power = within(t).getByText("الكهرباء · المتبقي للدفع").closest("tr")!;
    expect(power).toHaveTextContent("$30.00");
    const total = within(t).getByText("الإجمالي").closest("tr")!;
    expect(cells(total).slice(1, 6)).toEqual(["$1,000.00", "− $150.00", "$497.50", "$0.00", "$497.50"]);
    // no price-difference column: it stays inside «المستحق»
    expect(within(t).queryByRole("columnheader", { name: /فرق/ })).not.toBeInTheDocument();
    expect(screen.getByText(/نصيب الشهر حتى اليوم/)).toBeInTheDocument();
  });

  it("switches the period and asks for it, keeping all-time payments in «دُفع»", async () => {
    const calls = mockApi(pageRoutes("viewer", {
      "GET /api/partners/statement?kind=gpu&preset=all": ok(statement({ month: undefined, partners: statement().partners.map((p) => ({ ...p, paid: p.all_paid ?? p.paid })), totals: { ...statement().totals, revenue: "5100", paid: "200" } })),
      "GET /api/partners/statement?kind=gpu&preset=previous_month": ok(statement({ month: { month: "2026-11", running: false, earlier_open_usd: "0" } })),
    }));
    await renderApp("/");
    await table();
    const period = screen.getByRole("radiogroup", { name: "الفترة" });
    expect(within(period).getByRole("radio", { name: "هذا الشهر" })).toBeChecked();
    await userEvent.click(within(period).getByRole("radio", { name: "منذ البداية" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/partners/statement?kind=gpu&preset=all")).toBe(true));
    await waitFor(async () => expect(within(await table()).getByText("الإجمالي").closest("tr")).toHaveTextContent("$5,100.00"));
    const t = await table();
    expect(cells(row(t, "أحمد"))[5]).toBe("$100.00"); // all that was paid to him
    expect(cells(within(t).getByText("الإجمالي").closest("tr")!)[4]).toBe("$200.00");
    expect(screen.getByText(/كل ما لم يُدفع منذ البداية/)).toBeInTheDocument();
    await userEvent.click(within(period).getByRole("radio", { name: "الشهر الماضي" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/partners/statement?kind=gpu&preset=previous_month")).toBe(true));
  });

  it("lists only the projects whose electricity isn't all paid", async () => {
    const [line] = statement().electricity;
    const three = [line, { ...line, project_id: 8, project: "كرت 2", due_usd: "0.00000000" }, { ...line, project_id: 9, project: "كرت 3", due_usd: "0.004" }];
    mockApi(pageRoutes("admin", { "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statement({ electricity: three })) }));
    const { unmount } = await renderApp("/");
    const t = await table();
    expect(within(t).getByText("كهرباء RTX 3090 · المتبقي للدفع").closest("tr")).toHaveTextContent("$30.00");
    expect(within(t).queryByText(/كهرباء كرت/)).not.toBeInTheDocument();
    unmount();
    mockApi(pageRoutes("admin", { "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statement({ electricity: [three[1]] })) }));
    await renderApp("/");
    expect(within(await table()).queryByText(/المتبقي للدفع/)).not.toBeInTheDocument();
  });

  it("shows fees and expenses only when there are some", async () => {
    const withCosts = statement();
    withCosts.partners[0] = { ...withCosts.partners[0], fees: "4.00", expenses: "6.00" };
    withCosts.totals = { ...withCosts.totals, fees: "4.00", expenses: "6.00" };
    mockApi(pageRoutes("viewer", { "GET /api/partners/statement?kind=gpu&preset=this_month": ok(withCosts) }));
    await renderApp("/");
    const t = await table();
    expect(within(t).getByRole("columnheader", { name: "الرسوم" })).toBeInTheDocument();
    expect(within(t).getByRole("columnheader", { name: "المصروفات" })).toBeInTheDocument();
  });

  it("says how much of the revenue and the net is mining estimated from a hashrate", async () => {
    const est = statement();
    est.partners[0] = { ...est.partners[0], estimated: "3.00", estimated_owed: "4.50" };
    est.totals = { ...est.totals, estimated: "3.00", estimated_owed: "4.50" };
    mockApi(pageRoutes("viewer", {
      "GET /api/partners/statement?kind=gpu&preset=this_month": ok(est),
      "GET /api/partners/statement?kind=gpu&preset=all": ok({ ...est, month: null }),
    }));
    await renderApp("/");
    const t = await table();
    expect(within(row(t, "أحمد")).getAllByText(/منها تقديري \W*\$3\.00/)).toHaveLength(2); // revenue, net
    expect(row(t, "سارة")).not.toHaveTextContent("منها تقديري");
    // Over all time what is owed holds estimates too (a month's due doesn't say).
    expect(row(t, "أحمد")).not.toHaveTextContent("$4.50");
    await userEvent.click(within(screen.getByRole("radiogroup", { name: "الفترة" })).getByRole("radio", { name: "منذ البداية" }));
    await waitFor(() => expect(within(row(t, "أحمد")).getByText(/منها تقديري \W*\$4\.50/)).toBeInTheDocument());
  });

  it("says where a real electricity bill's gap is inside a partner's electricity and net", async () => {
    const billed = statement();
    billed.partners[0] = { ...billed.partners[0], electricity_bill: "3.00", electricity_bill_owed: "3.00" };
    mockApi(pageRoutes("viewer", { "GET /api/partners/statement?kind=gpu&preset=this_month": ok(billed) }));
    await renderApp("/");
    const t = await table();
    expect(within(row(t, "أحمد")).getAllByText(/تشمل فرق فاتورة الكهرباء \W*\$3\.00/)).toHaveLength(2); // electricity, net
    expect(row(t, "سارة")).not.toHaveTextContent("تشمل فرق فاتورة الكهرباء");
  });

  it("puts each partner's unpaid ended months on their row; only a manager can pay", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const t = await table();
    const open = within(row(t, "سارة")).getByRole("list", { name: "أشهر سارة التي لم تُدفع" });
    expect(open).toHaveTextContent(/نوفمبر 2026.*\$21\.00/);
    expect(within(open).getByRole("button", { name: "فاتورة سارة لشهر نوفمبر 2026" })).toBeInTheDocument();
    expect(within(row(t, "أحمد")).getByRole("list", { name: "أشهر أحمد التي لم تُدفع" })).toBeEmptyDOMElement(); // paid
    expect(within(t).queryByRole("button", { name: /^دفع/ })).not.toBeInTheDocument();
  });

  it("lets a manager pay an ended month through the action password, then opens its invoice", async () => {
    const replies: Array<{ status: number; body?: unknown }> = [{ status: 428, body: { detail: "action_password_required" } }];
    const calls = mockApi(pageRoutes("partner_manager", {
      "POST /api/dues/pay": () => replies.shift() ?? { status: 201, body: [] },
    }));
    await renderApp("/");
    const t = await table();
    await userEvent.click(within(row(t, "سارة")).getByRole("button", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" });
    expect(within(dialog).getByLabelText(/المبلغ \(USD\)/)).toHaveValue("21.00");
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    await userEvent.type(await screen.findByLabelText("كلمة السر"), "act-pass");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/dues/pay";
    await waitFor(() => expect(calls.filter(isPost)).toHaveLength(2));
    const sent = calls.filter(isPost)[1];
    expect(sent.headers["X-Action-Password"]).toBe("act-pass");
    expect(JSON.parse(sent.body!)).toEqual({ kind: "gpu", partner_id: 2, month: "2026-11", occurred_on: expect.any(String) });
    expect(await screen.findByRole("dialog", { name: /فاتورة سارة/ })).toBeInTheDocument();
  });

  it("shows the server's reason in Arabic when a payment is refused", async () => {
    mockApi(pageRoutes("admin", { "POST /api/dues/pay": () => ({ status: 422, body: { detail: "that month is already paid" } }) }));
    await renderApp("/");
    const t = await table();
    await userEvent.click(within(row(t, "سارة")).getByRole("button", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" }));
    const dialog = await screen.findByRole("dialog", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" });
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("هذا الشهر مدفوع من قبل");
  });

  it("lets a manager pay the electricity still owed, sending no amount when left as it is", async () => {
    const calls = mockApi(pageRoutes("admin", { "POST /api/electricity-payments": () => ({ status: 201, body: {} }) }));
    await renderApp("/");
    const t = await table();
    await userEvent.click(within(t).getByRole("button", { name: "دفع كهرباء RTX 3090" }));
    const dialog = await screen.findByRole("dialog", { name: "دفع كهرباء RTX 3090" });
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/electricity-payments";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toEqual({ project_id: 7, paid_on: expect.any(String) });
  });

  it("opens the month-by-month list, and one partner's from the address", async () => {
    mockApi(pageRoutes("partner_manager"));
    await renderApp("/");
    await table();
    await userEvent.click(screen.getByRole("button", { name: "سجل الأشهر" }));
    const list = await screen.findByRole("dialog", { name: "سجل الأشهر" });
    expect(await within(list).findByRole("region", { name: "شهر نوفمبر 2026" })).toBeInTheDocument();
    expect(within(list).getByRole("region", { name: "شهر ديسمبر 2026" })).toBeInTheDocument();
    expect(within(list).getAllByRole("button", { name: "دفع المستحق" })).toHaveLength(1);
  });

  it("closes only the window on top of the month list with Escape", async () => {
    mockApi(pageRoutes("partner_manager"));
    await renderApp("/?dues=all");
    const list = await screen.findByRole("dialog", { name: "سجل الأشهر" });
    await userEvent.click(await within(list).findByRole("button", { name: "دفع المستحق" }));
    await screen.findByRole("dialog", { name: "دفع مستحق سارة عن شهر نوفمبر 2026" });
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /^دفع مستحق/ })).not.toBeInTheDocument());
    expect(screen.getByRole("dialog", { name: "سجل الأشهر" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}"); // nothing over it now
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "سجل الأشهر" })).not.toBeInTheDocument());
  });

  it("opens one partner's months from ?dues=<id>, with no pay button for a viewer", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/?dues=2");
    const list = await screen.findByRole("dialog", { name: "سجل الأشهر · سارة" });
    expect(await within(list).findByText("مستحقات سارة فقط.", { exact: false })).toBeInTheDocument();
    expect(within(list).queryByText("أحمد")).not.toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: "دفع المستحق" })).not.toBeInTheDocument();
    await userEvent.click(within(list).getByText("عرض الكل"));
    await waitFor(() => expect(within(screen.getByRole("dialog", { name: "سجل الأشهر" })).getAllByText("أحمد").length).toBeGreaterThan(0));
  });

  it("invites adding a project when there are no partners", async () => {
    mockApi(pageRoutes("viewer", {
      "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statement({ partners: [], projects: [], electricity: [] })),
      "GET /api/dues?kind=gpu": ok(dues({ months: [], open_count: 0, open_usd: "0" })),
    }));
    await renderApp("/");
    const panel = await screen.findByRole("region", { name: "الشركاء" });
    expect(await within(panel).findByText("لا شركاء بعد. أضف مشروعًا في «رأس المال».")).toBeInTheDocument();
  });
});

describe("overview: the partners table's layout", () => {
  it("puts the partner on the start, the money on the end, and weights the net and what is owed", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const t = await table();
    const ahmad = row(t, "أحمد");
    const [name] = within(ahmad).getAllByRole("cell");
    expect(name).toHaveClass("ov-c-name");
    expect(within(ahmad).getByText("$510.00", { exact: false }).closest("td")).toHaveClass("ov-c-net");
    expect(within(ahmad).getByText("$410.00", { exact: false }).closest("td")).toHaveClass("ov-c-owed");
    const total = within(t).getByText("الإجمالي").closest("tr")!;
    expect(total).toHaveClass("ov-total-row");
    expect(within(total).getByText("الإجمالي")).toHaveClass("ov-c-name");
    // the rule that lines the columns up: every cell on the end but the names and the open months
    const css = readFileSync("src/pages/overview/overview.css", "utf8");
    expect(css).toMatch(/\.ov-table th, \.ov-table td \{[^}]*text-align: end/);
    expect(css).toMatch(/\.ov-table \.ov-c-name, \.ov-table \.ov-c-open \{ text-align: start; \}/);
  });
});

describe("overview: the partners table agrees with the hero (item L)", () => {
  const reconciled = () => statement({
    totals: { revenue: "1000", fees: "0", electricity: "150", expenses: "0", net: "850", paid: "200", owed: "497.5", contributed: "10000" },
    side: { revenue: "1045.90", fees: "1.20", electricity: "165.30", expenses: "0.00", net: "879.40" },
    unassigned: { revenue: "40.00", fees: "1.20", electricity: "15.30", expenses: "0.00", net: "23.50" },
    price_diff: "5.90",
    month: { month: "2026-12", running: true, earlier_open_usd: "21", adjustments: { fee: "-2.50", late: "0", loss: "0" } },
  });

  it("adds no one's line and the coin price change over the total, which is the side's to the cent", async () => {
    const hero = overviewData();
    hero.hero.month = { ...hero.hero.month, revenue: "1045.90", electricity: "165.30", net: "879.40", unassigned_net: "23.50" };
    mockApi(pageRoutes("viewer", {
      "GET /api/overview?kind=gpu": ok(hero),
      "GET /api/partners/statement?kind=gpu&preset=this_month": ok(reconciled()),
    }));
    await renderApp("/");
    const t = await table();
    await waitFor(() => expect(within(t).getAllByRole("columnheader").map((h) => h.textContent)).toContain("الرسوم"));
    // the fees column appears because the side has fees, though no partner row has any
    const nobody = within(t).getByText("غير موزّع على شريك").closest("tr")!;
    expect(cells(nobody).slice(1, 5)).toEqual(["$40.00", "− $1.20", "− $15.30", "$23.50"]);
    const moved = within(t).getByText("فرق سعر العملات").closest("tr")!;
    expect(cells(moved).filter((c) => c)).toEqual(["فرق سعر العملات", "$5.90", "$5.90"]);
    const total = within(t).getByText("الإجمالي").closest("tr")!;
    // income − fees − electricity − expenses = net: 1,045.90 − 1.20 − 165.30 − 0 = 879.40, the hero's net
    expect(cells(total).slice(1, 5)).toEqual(["$1,045.90", "− $1.20", "− $165.30", "$879.40"]);
    const month = await screen.findByRole("group", { name: "صافي هذا الشهر" });
    expect(month).toHaveTextContent("$879.40");
    // what the month's dues add or take off the owed, only the kinds that are not zero
    const adjust = screen.getByLabelText("على مستحق هذا الشهر:");
    expect(adjust.textContent!.replace(/[⁦-⁩]/g, "")).toContain("رسوم -$2.50");
    expect(adjust).not.toHaveTextContent("تعديلات متأخرة");
  });

  it("leaves out the price and no one's lines, and the adjustments, when they are zero", async () => {
    mockApi(pageRoutes("viewer", {
      "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statement({
        totals: { revenue: "1000", fees: "0", electricity: "150", expenses: "0", net: "850", paid: "200", owed: "497.5", contributed: "10000" },
        side: { revenue: "1000.00", fees: "0.00", electricity: "150.00", expenses: "0.00", net: "850.00" },
        unassigned: { revenue: "0.00", fees: "0.00", electricity: "0.00", expenses: "0.00", net: "0.00" },
        price_diff: "0.00",
        month: { month: "2026-12", running: true, earlier_open_usd: "0", adjustments: { fee: "0", late: "0", loss: "0" } },
      })),
    }));
    await renderApp("/");
    const t = await table();
    await waitFor(() => expect(cells(within(t).getByText("الإجمالي").closest("tr")!).slice(1, 4)).toEqual(["$1,000.00", "− $150.00", "$850.00"]));
    expect(within(t).queryByText("غير موزّع على شريك")).not.toBeInTheDocument();
    expect(within(t).queryByText("فرق سعر العملات")).not.toBeInTheDocument();
    expect(within(t).queryByRole("columnheader", { name: "الرسوم" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("على مستحق هذا الشهر:")).not.toBeInTheDocument();
  });
});
