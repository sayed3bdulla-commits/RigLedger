import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import type { SaladEntry, SaladOverview } from "../../api/salad";
import type { Role } from "../../api/types";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";

const ok = (body: unknown, status = 200): Handler => () => ({ status, body });
const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const entry = (over: Partial<SaladEntry> = {}): SaladEntry => ({
  id: 1, at: ago(3.2), scope_device_id: null, scope_name: null, lifetime_usd: "12.50000000", earned_usd: "0", from: null,
  start_day: null, voided_at: null, void_reason: null, created_by: "Owner", ...over,
});
const DATA: SaladOverview = {
  machines: [{ device_id: 2, name: "Rig 3060", model: "RTX 3060", since: "2026-12-10", until: null, salad_machine_id: "chef-7f3a",
    state: "salad", rate_per_hour: "0.032197932794480680", rate_source: "salad_avg" }],
  entries: [
    entry({ id: 2, at: ago(3.2), lifetime_usd: "14.75000000", earned_usd: "2.25000000", from: ago(5) }),
    entry({ id: 1, at: ago(5) }),
    entry({ id: 3, at: ago(6), lifetime_usd: "99.00000000", earned_usd: null, voided_at: ago(6), void_reason: "رقم خطأ" }),
  ],
  last_entry_at: ago(3.2), estimate_since_last_usd: "1.23456789", demand: { fetched_at: ago(0), count: 44 },
};
const DEVICES = [
  { id: 2, name: "Rig 3060", device_type: "gpu_rig", archived_at: null, cards: [] },
  { id: 3, name: "Rig 3090", device_type: "gpu_rig", archived_at: null, cards: [] },
  { id: 4, name: "Miner-2", device_type: "asic", archived_at: null, cards: [] },
];

async function open(over: Record<string, Handler> = {}, role: Role = "editor") {
  const calls = mockApi({
    "GET /api/auth/me": ok(makeMe(role)), "GET /api/salad": ok(DATA), "GET /api/devices": ok(DEVICES),
    "GET /api/integrations": ok([]), "GET /api/integrations/externals": ok([]), ...over,
  });
  await renderApp("/settings?tab=links");
  const card = await screen.findByRole("region", { name: "Salad" });
  await within(card).findByText(/تقديري/);
  return { calls, card };
}
const plain = (el: Element) => el.textContent!.replace(/[⁦⁩]/g, "");
const sent = (calls: { method: string; url: string; body?: string }[], url: string) =>
  calls.filter((c) => c.method === "POST" && c.url === url).map((c) => JSON.parse(c.body!) as unknown);
const enter = async (card: HTMLElement, amount: string) => {
  await userEvent.click(within(card).getByRole("button", { name: "إدخال إجمالي الأرباح" }));
  const form = await screen.findByRole("form", { name: "إدخال إجمالي الأرباح" });
  await userEvent.type(within(form).getByLabelText("إجمالي الأرباح (USD)"), amount);
  return form;
};
const save = (form: HTMLElement) => userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
const pick = async (label: string, name: string) => {
  await userEvent.click(screen.getAllByLabelText(label).find((e) => e.tagName === "INPUT")!);
  await userEvent.click(await screen.findByRole("option", { name, hidden: true }), { pointerEventsCheck: 0 });
};

describe("Salad settings card", () => {
  beforeEach(() => localStorage.clear());

  it("shows the machines, the estimate since the last entry, and every entry", async () => {
    const { card } = await open();
    expect(within(card).getByText("لا تتصل اللوحة بحسابك؛ تدخل أنت إجمالي الأرباح من تطبيق Salad.")).toBeInTheDocument();
    const machine = within(within(card).getByRole("table", { name: "أجهزة Salad" })).getAllByRole("row")[1];
    expect(plain(machine)).toMatch(/Rig 3060.*RTX 3060 · chef-7f3a.*على Salad.*\$0\.032/);
    expect(plain(within(card).getByText(/تقديري/))).toBe("≈ $1.23 تقديري · آخر إدخال قبل 3 أيام");
    const rows = within(within(card).getByRole("table", { name: "سجل الإدخالات" })).getAllByRole("row").slice(1);
    expect(plain(rows[0])).toMatch(/كل الحساب\$14\.75\$2\.25Owner/);
    expect(plain(rows[1])).toMatch(/\$12\.50نقطة البداية/);
    expect(plain(rows[2])).toMatch(/\$99\.00مُبطَل: رقم خطأ/);
    expect(within(rows[2]).queryByRole("button")).not.toBeInTheDocument();
  });

  it("words a void the server made (an undo) instead of showing its code", async () => {
    const undone = { ...DATA, entries: [DATA.entries[0], DATA.entries[1], { ...DATA.entries[2], void_reason: "undone" }] };
    const { card } = await open({ "GET /api/salad": ok(undone) });
    const rows = within(within(card).getByRole("table", { name: "سجل الإدخالات" })).getAllByRole("row").slice(1);
    expect(plain(rows[2])).toMatch(/مُبطَل: تراجع عن آخر عملية/);
  });

  it("adds a machine from a day, offering only graphics machines not on Salad", async () => {
    const { calls, card } = await open({ "POST /api/salad/machines": ok({ device_id: 3, since: "2026-12-12", until: null }, 201) });
    await userEvent.click(within(card).getByRole("button", { name: "إضافة جهاز Salad" }));
    const form = await screen.findByRole("form", { name: "إضافة جهاز Salad" });
    await save(form);
    expect(within(form).getByText("هذا الحقل مطلوب.")).toBeInTheDocument();
    await userEvent.click(within(form).getAllByLabelText("الجهاز").find((e) => e.tagName === "INPUT")!);
    const options = await screen.findAllByRole("option", { hidden: true });
    expect(options.map((o) => o.textContent)).toEqual(["Rig 3090"]);
    await userEvent.click(options[0], { pointerEventsCheck: 0 });
    fireEvent.change(within(form).getByLabelText("من يوم"), { target: { value: "2026-12-12" } });
    await userEvent.type(within(form).getByLabelText("رقم الجهاز في Salad (اختياري)"), "chef-9");
    await save(form);
    await waitFor(() => expect(screen.queryByRole("form", { name: "إضافة جهاز Salad" })).not.toBeInTheDocument());
    expect(sent(calls, "/api/salad/machines")).toEqual([{ device_id: 3, from_day: "2026-12-12", salad_machine_id: "chef-9" }]);
    expect(calls.filter((c) => c.url === "/api/salad").length).toBeGreaterThan(1); // read again
  });

  it("stops a machine on a day, and says why when the server refuses", async () => {
    const { calls, card } = await open({ "POST /api/salad/machines/2/end": ok({ detail: "has_later_entries" }, 409) });
    await userEvent.click(within(card).getByRole("button", { name: "إيقاف Rig 3060 على Salad" }));
    const form = await screen.findByRole("form", { name: "إيقاف Rig 3060 على Salad" });
    fireEvent.change(within(form).getByLabelText("حتى يوم"), { target: { value: "2026-12-11" } });
    await userEvent.click(within(form).getByRole("button", { name: "إيقاف على Salad" })); // the button says what it does
    expect(await within(form).findByText("له إدخال بعد هذا اليوم. أبطِله أولًا.")).toBeInTheDocument();
    expect(sent(calls, "/api/salad/machines/2/end")).toEqual([{ to_day: "2026-12-11" }]);
  });

  it("sends the figure as typed and says what it added", async () => {
    const { calls, card } = await open({
      "POST /api/salad/entries": ok(entry({ id: 4, at: ago(0), lifetime_usd: "1234.5", earned_usd: "3.10000000", from: ago(3.2) }), 201),
    });
    const form = await enter(card, "$1,234.50");
    expect(within(form).queryByLabelText("يوم البداية (اختياري)")).not.toBeInTheDocument(); // not the first figure
    await save(form);
    expect(plain(await within(card).findByRole("status"))).toContain("تمت إضافة $3.10 منذ آخر إدخال.");
    expect(sent(calls, "/api/salad/entries")).toEqual([{ lifetime_usd: "1234.50" }]); // now, by the server's clock
  });

  it("sends a machine's first figure with its time and start day", async () => {
    const { calls, card } = await open({
      "POST /api/salad/entries": ok(entry({ id: 4, scope_device_id: 2, scope_name: "Rig 3060", lifetime_usd: "4", earned_usd: "4.00000000", from: ago(6), start_day: "2026-12-11" }), 201),
    });
    const form = await enter(card, "4");
    await pick("يشمل", "Rig 3060");
    fireEvent.change(within(form).getByLabelText("الوقت"), { target: { value: "2026-12-14T09:30" } });
    fireEvent.change(within(form).getByLabelText("يوم البداية (اختياري)"), { target: { value: "2026-12-11" } });
    await save(form);
    expect(plain(await within(card).findByRole("status"))).toMatch(/تمت إضافة \$4\.00 من .*11/);
    expect(sent(calls, "/api/salad/entries")).toEqual([
      { lifetime_usd: "4", device_id: 2, at: new Date("2026-12-14T09:30").toISOString(), start_day: "2026-12-11" },
    ]);
  });

  it("takes a stopped machine's last figure, and keeps it out of the machines on Salad", async () => {
    const [running] = DATA.machines;
    const ended = { ...running, state: "stopped" as const, rate_per_hour: null, rate_source: null };
    const { calls, card } = await open({
      "GET /api/salad": ok({ ...DATA, machines: [
        { ...ended, device_id: 3, name: "Rig 3090", until: "2026-11-02" }, { ...ended, device_id: 3, name: "Rig 3090", until: "2026-12-10" },
        { ...ended, until: "2026-12-01" }, running] }), // the PC came back
      "POST /api/salad/entries": ok(entry({ id: 6, scope_device_id: 3, earned_usd: "1.50000000", from: ago(2) }), 201),
    });
    const rows = within(within(card).getByRole("table", { name: "أجهزة Salad" })).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("Rig 3060");
    const form = await enter(card, "30");
    await userEvent.click(within(form).getAllByLabelText("يشمل").find((e) => e.tagName === "INPUT")!);
    const options = await screen.findAllByRole("option", { hidden: true });
    expect(options.map((o) => plain(o))).toEqual(["كل الحساب", "Rig 3060", expect.stringMatching(/^Rig 3090 · توقف في 10/)]);
    await userEvent.click(options[2], { pointerEventsCheck: 0 });
    await save(form);
    await within(card).findByRole("status");
    expect(sent(calls, "/api/salad/entries")).toEqual([{ lifetime_usd: "30", device_id: 3 }]);
  });

  it("lets a machine that stopped be put on Salad again", async () => {
    const [running] = DATA.machines;
    const { card } = await open({ "GET /api/salad": ok({ ...DATA, machines: [{ ...running, until: "2026-12-10", state: "stopped", rate_per_hour: null }] }) });
    expect(within(card).getByText("لا توجد أجهزة على Salad الآن.")).toBeInTheDocument();
    await userEvent.click(within(card).getByRole("button", { name: "إضافة جهاز Salad" }));
    await userEvent.click((await screen.findAllByLabelText("الجهاز")).find((e) => e.tagName === "INPUT")!);
    expect((await screen.findAllByRole("option", { hidden: true })).map((o) => o.textContent)).toEqual(["Rig 3060", "Rig 3090"]);
  });

  it("removes a machine marked by mistake, after asking", async () => {
    const { calls, card } = await open({ "DELETE /api/salad/machines/2": () => ({ status: 204 }) });
    await userEvent.click(within(card).getByRole("button", { name: "إزالة Rig 3060 من Salad" }));
    const form = await screen.findByRole("form", { name: "إزالة Rig 3060 من Salad" });
    expect(form).toHaveTextContent("لجهاز أُضيف بالخطأ");
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(form).getByRole("button", { name: "إزالة" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "إزالة Rig 3060 من Salad" })).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.url)).toEqual(["/api/salad/machines/2"]);
  });

  it.each([
    ["machine_has_entries", "له إدخالات وضعت عليه مبلغًا. أبطِلها أولًا."],
    ["some_new_code", "رفض الخادم الطلب: some_new_code"],
    ["entries already put money on it", "رفض الخادم الطلب: entries already put money on it"],
  ])("says why a machine can't be removed (%s)", async (detail, text) => {
    const { card } = await open({ "DELETE /api/salad/machines/2": ok({ detail }, 409) });
    await userEvent.click(within(card).getByRole("button", { name: "إزالة Rig 3060 من Salad" }));
    const form = await screen.findByRole("form", { name: "إزالة Rig 3060 من Salad" });
    await userEvent.click(within(form).getByRole("button", { name: "إزالة" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(text);
  });

  it("calls a first figure with no start day the starting point", async () => {
    const { card } = await open({
      "GET /api/salad": ok({ ...DATA, entries: [], last_entry_at: null, estimate_since_last_usd: "0" }),
      "POST /api/salad/entries": ok(entry({ earned_usd: "0" }), 201),
    });
    expect(within(card).getByText(/لا يوجد إدخال بعد/)).toBeInTheDocument();
    await save(await enter(card, "12.5"));
    expect(await within(card).findByRole("status")).toHaveTextContent("حُفظت نقطة البداية. يُحسب الربح من الإدخال التالي.");
  });

  it("shows a refusal beside its field, and clears it when the figure changes", async () => {
    const { calls, card } = await open({ "POST /api/salad/entries": ok({ detail: "lower_than_previous" }, 422) });
    const form = await enter(card, "12,5,0");
    await save(form);
    expect(within(form).getByText(/أدخل مبلغًا غير سالب/)).toBeInTheDocument();
    expect(sent(calls, "/api/salad/entries")).toEqual([]);
    const amount = within(form).getByLabelText("إجمالي الأرباح (USD)");
    await userEvent.clear(amount);
    await userEvent.type(amount, "3");
    await save(form);
    const message = await within(form).findByText("أقل من الإدخال السابق. أدخل إجمالي الأرباح وليس الرصيد.");
    expect(amount).toHaveAccessibleDescription(expect.stringContaining(message.textContent!));
    expect(within(form).queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.type(amount, "0");
    expect(message).not.toBeInTheDocument();
  });

  it("asks for the action password like the other money entries", async () => {
    const { calls, card } = await open({
      "POST /api/salad/entries": ({ headers }) => ((headers as Record<string, string>)["X-Action-Password"] === "secret-words"
        ? { status: 201, body: entry({ id: 4, earned_usd: "1", from: ago(3) }) } : { status: 428, body: { detail: "action_password_required" } }),
    });
    await save(await enter(card, "20"));
    const gate = await waitFor(() => {
      const input = document.querySelector<HTMLInputElement>("input[type=password]");
      expect(input).not.toBeNull();
      return input!;
    });
    await userEvent.type(gate, "secret-words{Enter}");
    expect(await within(card).findByRole("status")).toHaveTextContent(/تمت إضافة/);
    expect(sent(calls, "/api/salad/entries")).toHaveLength(2);
  });

  it("voids an entry with a reason", async () => {
    const { calls, card } = await open({ "POST /api/salad/entries/2/void": ok(entry({ id: 2, voided_at: ago(0), void_reason: "خطأ", earned_usd: null })) });
    const row = within(card).getByText("$2.25", { exact: false }).closest("tr")!;
    await userEvent.click(within(row).getByRole("button", { name: /إبطال إدخال/ }));
    const form = await screen.findByRole("form", { name: /إبطال إدخال/ });
    const voidIt = () => userEvent.click(within(form).getByRole("button", { name: "إبطال الإدخال" }));
    expect(within(form).getByRole("button", { name: "تراجع" })).toBeInTheDocument(); // not "إلغاء" beside «إبطال»
    await voidIt();
    expect(within(form).getByText("هذا الحقل مطلوب.")).toBeInTheDocument();
    expect(sent(calls, "/api/salad/entries/2/void")).toEqual([]);
    await userEvent.type(within(form).getByLabelText("السبب"), " خطأ ");
    await voidIt();
    await waitFor(() => expect(sent(calls, "/api/salad/entries/2/void")).toEqual([{ reason: "خطأ" }]));
    await waitFor(() => expect(screen.queryByRole("form", { name: /إبطال إدخال/ })).not.toBeInTheDocument());
  });

  it("gives a viewer the figures and no way to change them", async () => {
    const { card } = await open({}, "viewer");
    expect(within(card).getByRole("table", { name: "سجل الإدخالات" })).toBeInTheDocument();
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
  });

  it("stays off the ASIC side", async () => {
    localStorage.setItem("panel-section", "asic");
    const calls = mockApi({ "GET /api/auth/me": ok(makeMe("admin")), "GET /api/salad": ok(DATA), "GET /api/integrations": ok([]) });
    await renderApp("/settings?tab=links");
    expect(await screen.findByRole("region", { name: /ASIC/ })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Salad" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.url === "/api/salad")).toBe(false);
  });
});
