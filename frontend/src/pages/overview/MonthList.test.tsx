import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";

import { mockApi, renderApp } from "../../test/utils";
import { ok, pageRoutes } from "./fixtures";

const line = (id: number, name: string, month: string, extra: Record<string, unknown>) => ({
  id, name, month, net_usd: "0", price_diff_usd: "0", profit_usd: "0", lines: [], due_usd: "0", paid_usd: "0", open_usd: "0",
  status: "open", paid_on: null, payment_id: null, running: false, due_on: "2027-02-01", payments: [], ...extra,
});
const DUES = {
  kind: "gpu", today: "2027-01-12", running: "2027-01", open_count: 1, open_usd: "40.00",
  months: [
    {
      month: "2027-01", running: true, from: "2027-01-01", to: "2027-01-31", due_on: "2027-02-01", days_left: 2, total_due_usd: "33.00", total_open_usd: "0",
      partners: [line(1, "أحمد", "2027-01", { profit_usd: "30.00", due_usd: "33.00", open_usd: "33.00", status: "running", running: true,
        lines: [{ type: "late", month: "2026-11", amount_usd: "3.00" }] })],
      electricity: [{ project_id: 7, project: "الأول", cost_usd: "1.00", paid_usd: "0", open_usd: "1.00", status: "running" }],
    },
    {
      month: "2026-12", running: false, from: "2026-12-01", to: "2026-12-31", due_on: "2027-01-01", days_left: -11, total_due_usd: "40.00", total_open_usd: "40.00",
      partners: [
        line(1, "أحمد", "2026-12", { profit_usd: "-10.00", due_usd: "0", status: "loss", lines: [{ type: "moved", month: "2027-01", amount_usd: "10.00" }] }),
        line(2, "سارة", "2026-12", { profit_usd: "40.00", due_usd: "40.00", open_usd: "30.00", paid_usd: "10.00",
          payments: [{ id: 4, on: "2026-12-20", amount_usd: "10.00", notes: "سفر", early: true, closes: false }] }),
      ],
      electricity: [{ project_id: 7, project: "الأول", cost_usd: "4.00", paid_usd: "2.00", open_usd: "2.00", status: "open" }],
    },
    {
      month: "2026-11", running: false, from: null, to: "2026-11-30", due_on: "2026-12-01", days_left: -42, total_due_usd: "82.00", total_open_usd: "0",
      partners: [
        line(1, "أحمد", "2026-11", { profit_usd: "61.00", due_usd: "61.00", paid_usd: "61.00", status: "paid", paid_on: "2027-01-05", payment_id: 9 }),
        line(2, "سارة", "2026-11", { profit_usd: "21.00", due_usd: "21.00", paid_usd: "21.00", status: "settled" }),
      ],
      electricity: [],
    },
  ],
};

afterEach(() => localStorage.clear());

/** The month list, opened from the address: `/?dues=all`, or one partner's `/?dues=<id>`. */
const open = async (address: string) => {
  await renderApp(address);
  const list = await screen.findByRole("dialog", { name: /^سجل الأشهر/ });
  await within(list).findByRole("region", { name: "شهر يناير 2027" });
  return list;
};
const months = (list: HTMLElement) => within(list).getAllByRole("region");
const PAY = /^(دفع|سحب)/; // the pay window, over the list
const routes = (role: Parameters<typeof pageRoutes>[0], extra: Parameters<typeof pageRoutes>[1] = {}) =>
  pageRoutes(role, { "GET /api/dues?kind=gpu": ok(DUES), ...extra });

describe("overview: the month list", () => {
  it("lists each month with its due date, newest first, with its lines, and pays one partner's month", async () => {
    const calls = mockApi(routes("admin", {
      "POST /api/dues/pay": () => ({ status: 201, body: [] }),
    }));
    const list = await open("/?dues=all");
    const blocks = months(list);
    // open only (the default): the running month and the months with something open
    expect(blocks.map((b) => b.getAttribute("aria-label"))).toEqual(["شهر يناير 2027", "شهر ديسمبر 2026"]);
    const january = within(blocks[0]);
    expect(january.getByText("تعديل متأخر على شهر نوفمبر 2026", { exact: false })).toBeInTheDocument();
    // no «جارٍ»: the due date and how far it is
    expect(blocks[0]).not.toHaveTextContent("جارٍ");
    expect(blocks[0]).toHaveTextContent("بقي يومان");
    expect(january.queryByRole("button", { name: "دفع المستحق" })).not.toBeInTheDocument();
    expect(january.getByRole("button", { name: "سحب مبكر" })).toBeInTheDocument();
    const december = within(blocks[1]);
    expect(blocks[1]).toHaveTextContent("منذ 11 يوم");
    expect(december.getByText("خسارة")).toBeInTheDocument();
    expect(december.getByText("خُصمت من شهر يناير 2027", { exact: false })).toBeInTheDocument();
    expect(list).toHaveTextContent(/المفتوح\W*\$40\.00/);
    // Sara withdrew $10 before the due date: shown with its reason, $30 left of $40
    const sara = december.getByText("سارة").closest("li")! as HTMLElement;
    expect(sara).toHaveTextContent("سُحب قبل تاريخ الاستحقاق");
    expect(sara).toHaveTextContent("السبب: سفر");
    expect(sara).toHaveTextContent("$30.00");
    await userEvent.click(within(sara).getByRole("button", { name: "دفع المستحق" }));
    const dialog = await screen.findByRole("dialog", { name: PAY });
    expect(dialog).toHaveTextContent("$30.00");
    expect(within(dialog).getByLabelText(/المبلغ \(USD\)/)).toHaveValue("30.00");
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/dues/pay";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    const body = JSON.parse(calls.find(isPost)!.body!);
    expect(body).toMatchObject({ kind: "gpu", partner_id: 2, month: "2026-12" });
    expect(body.amount_usd).toBeUndefined(); // left as it is: all that is open
  });

  it("withdraws part of the running month before its due date, with a reason", async () => {
    const calls = mockApi(routes("admin", {
      "POST /api/dues/pay": () => ({ status: 201, body: [] }),
    }));
    const january = within(months(await open("/?dues=all"))[0]);
    await userEvent.click(january.getByRole("button", { name: "سحب مبكر" }));
    const dialog = await screen.findByRole("dialog", { name: PAY });
    expect(dialog).toHaveTextContent("سحب مبكر لـ أحمد من شهر يناير 2027");
    expect(dialog).toHaveTextContent("بقي يومان");
    const amount = within(dialog).getByLabelText(/المبلغ \(USD\)/);
    await userEvent.clear(amount);
    await userEvent.type(amount, "50");
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    expect(dialog).toHaveTextContent("المبلغ أكثر من المستحق.");
    await userEvent.clear(amount);
    await userEvent.type(amount, "12.50");
    await userEvent.type(within(dialog).getByLabelText(/سبب السحب قبل تاريخ الاستحقاق/), "علاج");
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/dues/pay";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toEqual({
      kind: "gpu", partner_id: 1, month: "2027-01", occurred_on: expect.any(String), amount_usd: "12.50", notes: "علاج" });
  });

  it("shows every month with «كل الأشهر», one partner from the address, and no button to a viewer", async () => {
    mockApi(routes("viewer"));
    const list = await open("/?dues=2");
    expect(list).toHaveTextContent("مستحقات سارة فقط.");
    expect(within(list).queryByText("أحمد")).not.toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: "دفع المستحق" })).not.toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: "سحب مبكر" })).not.toBeInTheDocument();
    await userEvent.click(within(list).getByText("كل الأشهر"));
    const blocks = months(list);
    expect(blocks).toHaveLength(3);
    expect(within(blocks[2]).getByText("مسدَّد")).toBeInTheDocument(); // Sara's November, covered by an older payment
  });

  it("pays a month's electricity with what is open on it", async () => {
    const calls = mockApi(routes("admin", {
      "POST /api/electricity-payments": () => ({ status: 201, body: {} }),
    }));
    const power = within(await open("/?dues=all")).getByRole("list", { name: "الكهرباء في شهر ديسمبر 2026" });
    await userEvent.click(within(power).getByRole("button", { name: "تم الدفع" }));
    const dialog = await screen.findByRole("dialog", { name: PAY });
    await userEvent.click(within(dialog).getByRole("button", { name: "تسجيل الدفعة" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/electricity-payments";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toMatchObject({ project_id: 7, amount_usd: "2.00" });
  });
});

describe("overview: the month list's look", () => {
  it("gives each month a head band with its name, due date and totals, and marks the running month", async () => {
    mockApi(routes("viewer"));
    const list = await open("/?dues=all");
    const [running, ended] = months(list);
    expect(running).toHaveAttribute("data-running");
    expect(ended).not.toHaveAttribute("data-running");
    const head = running.querySelector("header.ov-dues-month-head")!;
    expect(within(head as HTMLElement).getByRole("heading", { name: "شهر يناير 2027" })).toBeInTheDocument();
    expect(head).toHaveTextContent("$33.00");
    const css = readFileSync("src/pages/overview/overview.css", "utf8");
    expect(css).toMatch(/\.ov-dues-month-head \{[^}]*background: var\(--gp-raise\)/);
    // the running month's accent edge sits on the reading start in both directions
    expect(css).toMatch(/\.ov-dues-month\[data-running\] \{ box-shadow: inset 3px 0 0 var\(--gp-accent\); \}/);
    expect(css).toMatch(/\[dir="rtl"\] \.ov-dues-month\[data-running\] \{ box-shadow: inset -3px 0 0/);
  });
});
