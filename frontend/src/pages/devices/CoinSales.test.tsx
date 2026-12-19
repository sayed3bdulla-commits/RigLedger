import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { Role } from "../../api/types";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { earningsBody } from "../earnings/testData";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const PARTNERS = [
  { id: 1, name: "أحمد", coins: { CLORE: "750", XMR: "2" }, book_usd: "4.50", now_usd: "2.85", difference_usd: "-1.65", realised_usd: "0.40" },
  { id: 2, name: "سارة", coins: { XMR: "1" }, book_usd: "1.50", now_usd: "1.84", difference_usd: "0.34", realised_usd: "0.00" },
];
const HOLDINGS = {
  partners: PARTNERS, prices: { CLORE: { avg_arrival: "0.006", now: "0.0038" } }, outside: ["XMR"],
  totals: { book_usd: "6.00", now_usd: "4.69", difference_usd: "-1.31", realised_usd: "0.40" },
  sales: [
    { id: 6, sold_on: "2026-12-07", left_at: null, auto: false, amount: "2.256", currency: "LOCAL", coins: { XMR: "5" }, book_usd: "5.00", proceeds_usd: "6.00", difference_usd: "1.00" },
    { id: 5, sold_on: "2026-12-05", left_at: "2026-12-05T10:00:00Z", auto: true, amount: "40.00", currency: "USD", coins: { CLORE: "27350.91" }, book_usd: "50.00", proceeds_usd: "40.00", difference_usd: "-10.00" },
  ],
};
const entry = (id: number, over = {}) => ({
  id, sold_on: "2026-12-07", created_at: "2026-12-07T12:00:00Z", amount: "6.00", currency: "USD", usd_amount: "6.00", market_usd: "6.10",
  undone: false, can_undo: false, partners: [], ...over,
});
const wallets = (over = {}) => ({
  read_at: "2026-12-07T12:00:00Z", total_usd: "3.00", credits: [], wallets: [{ currency: "CLORE", balance: "750", usd_rate: "0.0038", rate_at: null, usd: "2.85" }],
  shares: { partners: [], received: { CLORE: "28100.91" }, held: {}, withdrawn: { CLORE: "27350.91" }, unassigned: {} }, holdings: HOLDINGS,
  sales: { partners: PARTNERS, pending: {}, no_price: [], sales: [entry(6, { can_undo: true }), entry(5)] }, ...over,
});
const posted = (calls: ReturnType<typeof mockApi>, url: string) => calls.filter((c) => c.method === "POST" && c.url === url);

/** The ASIC side's «مبيعات العملات», folded at the foot of the earnings page (the cards' side has
 *  none since the owner took the Clore records off the page, round 3). */
async function openSales(role: Role, body: unknown, extra: Record<string, Handler> = {}) {
  localStorage.setItem("panel-section", "asic");
  const calls = mockApi({ "GET /api/auth/me": ok(makeMe(role)), "GET /api/wallets?kind=asic": ok(body),
    "GET /api/earnings?kind=asic&range=30": ok(earningsBody({ kind: "asic", series: [], daily: [], machines: [] })), ...extra });
  await renderApp("/earnings");
  await userEvent.click(await screen.findByRole("button", { name: "مبيعات العملات" }));
  // The folded part and the panel inside it share the name: the panel is the inner one, once read.
  await waitFor(() => expect(screen.getAllByRole("region", { name: "مبيعات العملات" })).toHaveLength(2));
  return { calls, panel: screen.getAllByRole("region", { name: "مبيعات العملات" })[1] };
}

afterEach(() => localStorage.clear());

describe("the coin sales", () => {
  it("lists what was sold, and lets the owner correct an amount through the action password", async () => {
    const replies = [{ status: 428, body: { detail: "action_password_required" } }];
    const { calls, panel } = await openSales("partner_manager", wallets(), {
      "POST /api/wallets/sales/5/amount": () => replies.shift() ?? { status: 200, body: { status: "ok" } },
    });
    const rows = within(within(panel).getByRole("list", { name: "ما بِيع" })).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("2.256 BHD");
    const row = rows[1];
    expect(row).toHaveTextContent("27,350.91 CLORE");
    expect(row).toHaveTextContent("$40.00");
    expect(row).toHaveTextContent("تلقائي بسعر السوق");
    expect(row).toHaveTextContent("-$10.00");
    await userEvent.click(within(row).getByRole("button", { name: "صحّح المبلغ" }));
    await userEvent.type(within(row).getByLabelText("المبلغ الذي طلع لك فعلًا من هذا البيع"), "45");
    await userEvent.click(within(row).getByRole("button", { name: "احفظ" }));
    await userEvent.type(await screen.findByLabelText("كلمة السر"), "act-pass");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    await waitFor(() => expect(posted(calls, "/api/wallets/sales/5/amount")).toHaveLength(2));
    const sent = posted(calls, "/api/wallets/sales/5/amount")[1];
    expect(sent.headers["X-Action-Password"]).toBe("act-pass");
    expect(JSON.parse(sent.body!)).toEqual({ amount: "45", currency: "USD" });
  });

  it("records a sale of coins the panel can't see leave, out of all that is held", async () => {
    const { calls, panel } = await openSales("admin", wallets(), { "POST /api/wallets/sales/coins": ok({ id: 7 }) });
    await userEvent.click(within(panel).getByRole("button", { name: "سجّل بيع عملات" }));
    const form = within(panel).getByRole("form", { name: "سجّل بيع عملات" });
    expect(within(form).getByText("المتاح: 3 XMR")).toBeInTheDocument(); // both partners' together
    await userEvent.type(within(form).getByLabelText("كم عملة بعت"), "2");
    await userEvent.type(within(form).getByLabelText("المبلغ الذي طلع لك"), "3.5");
    await userEvent.click(within(form).getByRole("button", { name: "سجّل البيع" }));
    await waitFor(() => expect(posted(calls, "/api/wallets/sales/coins").map((c) => JSON.parse(c.body!)))
      .toEqual([{ kind: "asic", coin: "XMR", units: "2", amount: "3.5", currency: "USD" }]));
  });

  it("takes back only the last entry, after asking", async () => {
    const { calls, panel } = await openSales("admin", wallets(), { "POST /api/wallets/sales/6/undo": ok({ status: "ok" }) });
    await userEvent.click(within(panel).getByRole("button", { name: "تراجع" })); // one button: the last entry's
    expect(posted(calls, "/api/wallets/sales/6/undo")).toHaveLength(0);
    await userEvent.click(within(panel).getByRole("button", { name: "تراجع" }));
    await waitFor(() => expect(posted(calls, "/api/wallets/sales/6/undo")).toHaveLength(1));
  });

  it("shows nobody whose the coins are or what they are worth, and a viewer no action", async () => {
    const { panel } = await openSales("viewer", wallets());
    expect(within(panel).getAllByRole("listitem")).toHaveLength(2);
    expect(within(panel).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByText("أحمد")).not.toBeInTheDocument();
    expect(screen.queryByText(/2\.85.*CLORE|750 CLORE \+/)).not.toBeInTheDocument();
  });

  it("offers a sale of held coins even when no wallet was read", async () => {
    const { panel } = await openSales("admin", wallets({ wallets: [] }));
    expect(within(panel).getByRole("button", { name: "سجّل بيع عملات" })).toBeInTheDocument();
  });

  it("gives the ASIC side its own folded part, with its coin", async () => {
    localStorage.setItem("panel-section", "asic");
    const bch = { ...HOLDINGS, outside: ["BCH"], partners: [{ ...PARTNERS[0], coins: { BCH: "0.35" } }], sales: [] };
    const calls = mockApi({
      "GET /api/auth/me": ok(makeMe("admin")), "GET /api/earnings?kind=asic&range=30": ok(earningsBody({ kind: "asic", series: [], daily: [], machines: [] })),
      "GET /api/wallets?kind=asic": ok(wallets({ holdings: bch })), "POST /api/wallets/sales/coins": ok({ id: 7 }),
    });
    await renderApp("/earnings");
    const part = await screen.findByRole("button", { name: "مبيعات العملات" });
    expect(part).toHaveAttribute("aria-expanded", "false");
    expect(calls.some((c) => c.url.startsWith("/api/wallets"))).toBe(false); // read only once opened
    await userEvent.click(part);
    await userEvent.click(await screen.findByRole("button", { name: "سجّل بيع عملات" }));
    expect(screen.getByText("لا مبيعات بعد.")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "سجّل بيع عملات" });
    await userEvent.type(within(form).getByLabelText("كم عملة بعت"), "0.35");
    await userEvent.type(within(form).getByLabelText("المبلغ الذي طلع لك"), "160");
    await userEvent.click(within(form).getByRole("button", { name: "سجّل البيع" }));
    await waitFor(() => expect(posted(calls, "/api/wallets/sales/coins").map((c) => JSON.parse(c.body!)))
      .toEqual([{ kind: "asic", coin: "BCH", units: "0.35", amount: "160", currency: "USD" }]));
  });
});
