import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Role } from "../../api/types";
import { today } from "../../components/FormModal";
import { formatDateTime } from "../../lib/format";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
// The side switch in the header is a tab list too: only the settings one counts here.
const tabs = () => within(screen.getByRole("tablist", { name: "الإعدادات" })).getAllByRole("tab").map((tab) => tab.textContent);
const FEES = {
  kind: "gpu", running: "2026-12",
  versions: [{ from: "2026-01", default: { mode: "fixed", value: "1.25" }, partners: { "2": { mode: "percent", value: "5" } } }],
  partners: [{ id: 1, name: "Ali" }, { id: 2, name: "Sara" }],
};

function routes(role: Role, extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": ok(makeMe(role)),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/integrations": ok([]),
    "GET /api/integrations/externals": ok([]),
    "GET /api/devices": ok([]),
    "GET /api/tariffs": ok([{ id: 4, kind: "gpu", effective_from: "2026-01-01", usd_per_kwh: "0.0265", notes: null, created_at: "2026-01-01T00:00:00Z" }]),
    "GET /api/electricity/overview?kind=gpu&days=30": ok({ local_usd: "2.65", bill: [], bill_due_usd: "0", bills: [] }),
    "GET /api/electricity/summary?kind=gpu": ok({ overhead_w: "60" }),
    "GET /api/partners": ok([
      { id: 1, code: "P1", name: "Ali", notes: null, is_active: true },
      { id: 2, code: "P2", name: "Sara", notes: null, is_active: true },
      { id: 3, code: "P3", name: "Old", notes: null, is_active: false },
    ]),
    "GET /api/dues/fees?kind=gpu": ok(FEES),
    "GET /api/users": ok([makeMe("admin").user]),
    "GET /api/settings": ok({ timezone: "Asia/Bahrain" }),
    "GET /api/settings/history": ok([]),
    "GET /api/fx-rates": ok([]),
    "GET /api/undo/last": ok({ last: null }),
    "GET /api/invoice-notes/storage": ok({ images: 0, notes: 0, bytes: 0 }),
    ...extra,
  };
}

describe("settings page", () => {
  it("shows a viewer only the tabs they may open, the first one chosen", async () => {
    mockApi(routes("viewer"));
    await renderApp("/settings");
    expect(await screen.findByRole("heading", { level: 1, name: "الإعدادات" })).toBeInTheDocument();
    expect(tabs()).toEqual(["ربط المنصات", "الكهرباء", "الرسوم"]);
    expect(screen.getByRole("tab", { name: "ربط المنصات" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: /الحسابات المربوطة/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "مزامنة الآن" })).not.toBeInTheDocument();
  });

  it("shows an admin all five tabs and moves between them", async () => {
    mockApi(routes("admin"));
    await renderApp("/settings");
    await screen.findByRole("tab", { name: "ربط المنصات" });
    expect(tabs()).toEqual(["ربط المنصات", "الكهرباء", "الرسوم", "المستخدمون", "عام"]);
    await userEvent.click(screen.getByRole("tab", { name: "الرسوم" }));
    expect(screen.getByRole("tab", { name: "الرسوم" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText(/\$1\.25\W* شهريًا لكل شريك/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /الحسابات المربوطة/ })).not.toBeInTheDocument();
  });

  it("says so when the tab in the address is not this account's", async () => {
    mockApi(routes("editor"));
    await renderApp("/settings?tab=general");
    expect(await screen.findByRole("alert")).toHaveTextContent("لا تملك صلاحية لهذه الصفحة.");
    expect(screen.queryByRole("region", { name: "الإعدادات العامة" })).not.toBeInTheDocument();
  });

  it("opens the first tab for an unknown tab name", async () => {
    mockApi(routes("viewer"));
    await renderApp("/settings?tab=nothing");
    expect(await screen.findByRole("tab", { name: "ربط المنصات" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("electricity tab", () => {
  it("gives the tariff in fils, and lets an editor add one", async () => {
    mockApi(routes("editor"));
    await renderApp("/settings?tab=electricity");
    const tariffs = await screen.findByRole("region", { name: "تعرفة الكهرباء" });
    expect(await within(tariffs).findByText("10 فلس لكل KWH")).toBeInTheDocument();
    expect(within(tariffs).getByRole("button", { name: "تعرفة جديدة" })).toBeInTheDocument();
  });

  it("lists the active partners whose own price is set from their card, and gives a viewer no edit buttons", async () => {
    mockApi(routes("viewer"));
    await renderApp("/settings?tab=electricity");
    const prices = await screen.findByRole("region", { name: "أسعار الشركاء" });
    const list = await within(prices).findByRole("list");
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual(["Ali", "Sara"]);
    expect(screen.queryByRole("button", { name: "تعرفة جديدة" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "إضافة مصروف" })).not.toBeInTheDocument();
  });
});

describe("fees tab", () => {
  it("shows the fee in force and each partner's own, and the change window to a manager only", async () => {
    mockApi(routes("partner_manager"));
    await renderApp("/settings?tab=fees");
    const panel = await screen.findByRole("region", { name: "رسوم المنصة والسحب" });
    expect(await within(panel).findByText(/\$1\.25\W* شهريًا لكل شريك/)).toBeInTheDocument();
    const own = within(panel).getByRole("table", { name: "رسوم خاصة" });
    expect(within(own).getByText("Sara").closest("tr")!).toHaveTextContent("5% من ربح الشهر");
    await userEvent.click(within(panel).getByRole("button", { name: "تعديل الرسوم" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("changes the fee: a percentage, and one partner without any", async () => {
    const calls = mockApi(routes("admin", { "POST /api/dues/fees": ok(FEES) }));
    await renderApp("/settings?tab=fees");
    await userEvent.click(await screen.findByRole("button", { name: "تعديل الرسوم" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByText("نسبة من الربح"));
    const value = within(dialog).getByLabelText("النسبة");
    await userEvent.clear(value);
    await userEvent.type(value, "5");
    await userEvent.click(within(dialog).getByLabelText("رسوم Sara", { selector: "input" }));
    await userEvent.click((await screen.findAllByRole("option", { name: "بدون", hidden: true })).at(-1)!);
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/dues/fees";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toEqual({
      kind: "gpu", from_month: "2026-12", default: { mode: "percent", value: "5" }, partners: { 2: { mode: "none" } } });
  });

  it("offers a viewer no change", async () => {
    mockApi(routes("viewer"));
    await renderApp("/settings?tab=fees");
    await screen.findByText(/\$1\.25\W* شهريًا لكل شريك/);
    expect(screen.queryByRole("button", { name: "تعديل الرسوم" })).not.toBeInTheDocument();
  });
});

describe("users and general tabs", () => {
  it("adds any other account with its role from the users tab", async () => {
    const calls = mockApi(routes("admin", { "POST /api/users": ok({ ...makeMe("viewer").user, id: 7 }) }));
    await renderApp("/settings?tab=users");
    await userEvent.click(await screen.findByRole("button", { name: "إضافة مستخدم" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("اسم المستخدم"), "noor");
    await userEvent.type(within(dialog).getByLabelText("الاسم"), "Noor");
    await userEvent.type(within(dialog).getByLabelText(/كلمة المرور الجديدة/), "Long-enough-pass-1");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/users");
      expect(JSON.parse(post!.body!)).toEqual({ username: "noor", display_name: "Noor", password: "Long-enough-pass-1", role: "viewer" });
    });
  });

  it("lets the owner change the action password from the general tab", async () => {
    mockApi(routes("admin"));
    await renderApp("/settings?tab=general");
    const panel = await screen.findByRole("region", { name: "كلمة السر للتصرفات" });
    await userEvent.click(within(panel).getByRole("button", { name: "تغيير كلمة السر" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("shows another admin no action-password panel", async () => {
    const partner = makeMe("admin");
    mockApi(routes("admin", { "GET /api/auth/me": ok({ ...partner, user: { ...partner.user, is_owner: false } }) }));
    await renderApp("/settings?tab=general");
    await screen.findByRole("region", { name: "الإعدادات العامة" });
    expect(screen.queryByRole("region", { name: "كلمة السر للتصرفات" })).not.toBeInTheDocument();
  });
});

// Open source: any number of partners, never a fixed two (the owner, round 3).
describe.each([1, 2, 7])("settings with %i partner(s)", (count) => {
  const people = Array.from({ length: count }, (_, i) => ({ id: i + 1, name: `P${i + 1}` }));
  const many = () => routes("admin", {
    "GET /api/partners": ok(people.map((p) => ({ ...p, code: `C${p.id}`, notes: null, is_active: true }))),
    "GET /api/dues/fees?kind=gpu": ok({ ...FEES, versions: [{ ...FEES.versions[0], partners: {} }], partners: people }),
  });

  it("lists every partner whose own electricity price is set from their card", async () => {
    mockApi(many());
    await renderApp("/settings?tab=electricity");
    const prices = await screen.findByRole("region", { name: "أسعار الشركاء" });
    const list = await within(prices).findByRole("list");
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual(people.map((p) => p.name));
  });

  it("offers each partner their own fee", async () => {
    mockApi(many());
    await renderApp("/settings?tab=fees");
    await userEvent.click(await screen.findByRole("button", { name: "تعديل الرسوم" }));
    const dialog = await screen.findByRole("dialog");
    for (const p of people) expect(within(dialog).getByLabelText(`رسوم ${p.name}`, { selector: "input" })).toBeInTheDocument();
  });
});

// Another install: its own time zone and local currency, read from GET /api/settings (round 3).
describe("an install with its own time zone and currency", () => {
  // Riyals with no sub-unit named: the tariff reads in riyals themselves.
  const SAR = { code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س", decimals: 2,
    subunit_en: null, subunit_ar: null, subunit_factor: null, is_usd: false, rate: null, auto_rate: false, in_use: false };
  const own = (extra: Record<string, Handler> = {}) => routes("admin", {
    "GET /api/settings": ok({ timezone: "America/New_York", display_currency: "LOCAL", local_currency: SAR }),
    "GET /api/settings/history": ok([{ key: "timezone", value: "America/New_York", effective_from: "2026-07-01T12:00:00Z", reason: null, created_at: "2026-07-01T12:00:00Z" }]),
    ...extra,
  });

  it("names the currency by the install's code and shows times in its zone", async () => {
    mockApi(own());
    await renderApp("/settings?tab=general");
    const general = await screen.findByRole("table", { name: "الإعدادات العامة" });
    expect(await screen.findByRole("form", { name: "العملة المحلية" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText(/SAR/).length).toBeGreaterThan(0)); // the install's own code
    // New York in summer is UTC−4: 12:00 UTC reads 08:00 there.
    const since = await within(general).findByText(new RegExp(formatDateTime("2026-07-01T12:00:00Z", "ar", "America/New_York")));
    expect(since).toHaveTextContent("8:00");
  });

  it("gives the tariff in the currency itself when the install names no thousandth", async () => {
    mockApi(own());
    await renderApp("/settings?tab=electricity");
    const tariffs = await screen.findByRole("region", { name: "تعرفة الكهرباء" });
    expect(await within(tariffs).findByText("0.01 ر.س لكل KWH")).toBeInTheDocument(); // $0.0265 at 2.65 = 0.01
    expect(within(tariffs).queryByText(/فلس/)).not.toBeInTheDocument();
  });
});

describe("the data & electricity card", () => {
  const SETTINGS = ok({
    timezone: "Asia/Bahrain", machine_offline_minutes: 30,
    collection: { auto_sync: true, interval_minutes: 60, last_run_at: new Date(Date.now() - 5 * 60_000).toISOString() },
  });
  const card = () => screen.findByRole("region", { name: "البيانات والكهرباء" });

  it("says the collection is always on, the offline wait and the price in fils, on every tab", async () => {
    mockApi(routes("viewer", { "GET /api/settings": SETTINGS }));
    await renderApp("/settings?tab=fees");
    const box = await card();
    expect(await within(box).findByText("يعمل دائمًا")).toBeInTheDocument();
    expect(box).toHaveTextContent("كل 60 دقيقة");
    expect(box).toHaveTextContent("آخر جمع للبيانات قبل 5 دقائق");
    await waitFor(() => expect(within(box).getByRole("textbox", { name: "سعر الكهرباء" })).toHaveValue("10"));
    expect(box).toHaveTextContent("فلس / KWH");
    const wait = within(box).getByRole("radiogroup", { name: "اعتبر الجهاز متوقفًا بعد" });
    expect(within(wait).getAllByRole("radio").map((r) => r.textContent)).toEqual(["5 دقائق", "10 دقائق", "15 دقيقة", "30 دقيقة", "60 دقيقة"]);
    expect(within(wait).getByRole("radio", { name: "30 دقيقة" })).toHaveAttribute("aria-checked", "true");
    // a viewer reads, never changes
    expect(within(box).getByRole("textbox", { name: "سعر الكهرباء" })).toBeDisabled();
    within(wait).getAllByRole("radio").forEach((r) => expect(r).toBeDisabled());
  });

  it("says when the collection is off", async () => {
    mockApi(routes("viewer", { "GET /api/settings": ok({ machine_offline_minutes: 10, collection: { auto_sync: false, interval_minutes: null, last_run_at: null } }) }));
    await renderApp("/settings");
    const box = await card();
    expect(await within(box).findByText("متوقف")).toBeInTheDocument();
    expect(box).toHaveTextContent("لم تُجمع البيانات بعد");
  });

  it("lets an admin pick after how long a machine counts as stopped", async () => {
    const calls = mockApi(routes("admin", {
      "GET /api/settings": SETTINGS,
      "PUT /api/settings/machine_offline_minutes": ok({ key: "machine_offline_minutes", value: 15 }),
    }));
    await renderApp("/settings");
    const box = await card();
    const fifteen = within(within(box).getByRole("radiogroup", { name: "اعتبر الجهاز متوقفًا بعد" })).getByRole("radio", { name: "15 دقيقة" });
    await waitFor(() => expect(fifteen).toBeEnabled());
    await userEvent.click(fifteen);
    await waitFor(() => expect(calls.find((c) => c.method === "PUT" && c.url === "/api/settings/machine_offline_minutes")).toBeDefined());
    const put = calls.find((c) => c.method === "PUT" && c.url === "/api/settings/machine_offline_minutes")!;
    expect(JSON.parse(put.body!)).toEqual({ value: 15 });
  });

  it("saves a new price as a tariff from today, and puts right one that already starts today", async () => {
    const calls = mockApi(routes("editor", {
      "GET /api/settings": SETTINGS,
      "POST /api/tariffs": ok({ id: 9 }),
    }));
    await renderApp("/settings");
    const box = await card();
    const price = within(box).getByRole("textbox", { name: "سعر الكهرباء" });
    await waitFor(() => expect(price).toHaveValue("10"));
    expect(within(box).queryByRole("button", { name: "حفظ" })).not.toBeInTheDocument();
    await userEvent.clear(price);
    await userEvent.type(price, "12");
    await userEvent.click(within(box).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")).toBeDefined());
    const post = JSON.parse(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")!.body!);
    // As typed, in the local currency (12 fils = 0.012 BD); the server turns it into dollars day by day.
    expect(post).toEqual({ kind: "gpu", effective_from: today(), amount: "0.012", currency: "LOCAL" });
  });

  it("changes today's tariff in place rather than adding a second one for the same day", async () => {
    const calls = mockApi(routes("editor", {
      "GET /api/settings": SETTINGS,
      "GET /api/tariffs": ok([
        { id: 4, kind: "gpu", effective_from: "2026-01-01", usd_per_kwh: "0.0265", notes: null, created_at: "2026-01-01T00:00:00Z" },
        { id: 6, kind: "gpu", effective_from: today(), usd_per_kwh: "0.0318", notes: null, created_at: "2026-01-01T00:00:00Z" },
      ]),
      "PUT /api/tariffs/6": ok({ id: 6 }),
    }));
    await renderApp("/settings");
    const price = within(await card()).getByRole("textbox", { name: "سعر الكهرباء" });
    await waitFor(() => expect(price).toHaveValue("12"));
    await userEvent.clear(price);
    await userEvent.type(price, "13{enter}");
    await waitFor(() => expect(calls.find((c) => c.method === "PUT" && c.url === "/api/tariffs/6")).toBeDefined());
    expect(JSON.parse(calls.find((c) => c.url === "/api/tariffs/6")!.body!)).toEqual({ amount: "0.013", currency: "LOCAL" });
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/tariffs")).toBe(false);
  });
});
