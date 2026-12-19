import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeMe, mockApi, renderApp } from "../test/utils";

const ok = (body: unknown) => () => ({ status: 200, body });
const me = (role: "viewer" | "admin" = "viewer") => ({ "GET /api/auth/me": ok(makeMe(role)) });
const status = (over = {}) => ({ "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: false, ...over }) });

describe("partner accounts", () => {
  const user = (over: object) => ({ id: 2, username: "ali", display_name: "Ali", role: "admin", is_active: true, partner_id: 1, last_login_at: null, created_at: "2026-10-30T00:00:00Z", ...over });

  it("creates a partner's account, naming them from the partners list and offering only those without one", async () => {
    const calls = mockApi({ ...me("admin"), ...status(), "GET /api/users": ok([user({ id: 1, username: "admin", role: "admin", partner_id: null }), user({})]),
      "GET /api/partners": ok([{ id: 1, code: "P1", name: "Ali" }, { id: 2, code: "P2", name: "Sara" }]), "POST /api/users": ok(user({ id: 3, username: "sara", display_name: "Sara", partner_id: 2 })) });
    await renderApp("/settings?tab=users");
    await userEvent.click(await screen.findByRole("button", { name: "إضافة حساب شريك" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getAllByLabelText("الشريك")[0]);
    expect(within(dialog).queryByRole("option", { name: "Ali", hidden: true })).not.toBeInTheDocument();
    await userEvent.click(await within(dialog).findByRole("option", { name: "Sara", hidden: true }), { pointerEventsCheck: 0 });
    await userEvent.type(within(dialog).getByLabelText(/اسم المستخدم/), "Sara");
    await userEvent.type(within(dialog).getByLabelText(/كلمة المرور/), "short");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الحساب" }));
    expect(await within(dialog).findByText(/كلمة المرور أقل من/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/users")).toBe(false);
    await userEvent.type(within(dialog).getByLabelText(/كلمة المرور/), "-long-enough-1");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الحساب" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/users");
      expect(JSON.parse(post!.body!)).toEqual({ username: "sara", display_name: "Sara", password: "short-long-enough-1", role: "admin", partner_id: 2 });
    });
  });

  it("can stop an account, but never the one signed in", async () => {
    const calls = mockApi({ ...me("admin"), ...status(), "GET /api/users": ok([user({ id: 1, username: "admin", role: "admin", partner_id: null }), user({})]), "PATCH /api/users/2": ok(user({ is_active: false })) });
    await renderApp("/settings?tab=users");
    const buttons = await screen.findAllByRole("button", { name: /^إيقاف حساب/ });
    expect(buttons).toHaveLength(1);
    await userEvent.click(buttons[0]);
    // said first: the person is signed out at once
    const ask = await screen.findByRole("dialog");
    expect(ask).toHaveTextContent("يخرج");
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
    await userEvent.click(within(ask).getByRole("button", { name: "إيقاف" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.url === "/api/users/2" && c.body?.includes("false"))).toBe(true));
  });

  it("manages accounts for the owner only: another admin sees the list and nothing to change", async () => {
    const admin = makeMe("admin");
    mockApi({ "GET /api/auth/me": ok({ ...admin, user: { ...admin.user, is_owner: false } }), ...status(),
      "GET /api/users": ok([user({ id: 1, username: "admin", role: "admin", partner_id: null }), user({})]) });
    await renderApp("/settings?tab=users");
    expect(await screen.findByText("ali")).toBeInTheDocument();
    expect(screen.getByText("مالك اللوحة وحده يضيف الحسابات ويغيّرها.")).toBeInTheDocument();
    for (const name of [/^إضافة حساب/, /^إضافة مستخدم/, /^تغيير كلمة مرور/, /^إيقاف حساب/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("leaves 'stay signed in' off unless the person ticks it", async () => {
    const calls = mockApi({ "GET /api/auth/me": () => ({ status: 401, body: { detail: "not_authenticated" } }), "POST /api/auth/login": () => ({ status: 401, body: { detail: "invalid_credentials" } }) });
    await renderApp("/login");
    await userEvent.type(await screen.findByLabelText(/اسم المستخدم/), "ali");
    await userEvent.type(screen.getByLabelText(/كلمة المرور/), "x");
    expect(screen.getByRole("checkbox", { name: /ابقَ مسجلًا/ })).not.toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "دخول" }));
    await waitFor(() => expect(JSON.parse(calls.find((c) => c.method === "POST")!.body!)).toMatchObject({ remember: false }));
  });
});

describe("action password", () => {
  const saving = (replies: Array<{ status: number; body?: unknown }>) => {
    const left = [...replies];
    return () => left.shift() ?? { status: 200, body: { id: 1 } };
  };
  const routes = () => ({ ...me("admin"), ...status(), "GET /api/users": ok([]), "GET /api/partners": ok([{ id: 2, code: "P2", name: "Sara" }]) });
  const tryToAct = async () => {
    await renderApp("/settings?tab=users");
    await userEvent.click(await screen.findByRole("button", { name: "إضافة حساب شريك" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getAllByLabelText("الشريك")[0]);
    await userEvent.click(await within(dialog).findByRole("option", { name: "Sara", hidden: true }), { pointerEventsCheck: 0 });
    await userEvent.type(within(dialog).getByLabelText(/اسم المستخدم/), "sara");
    await userEvent.type(within(dialog).getByLabelText(/كلمة المرور/), "Long-enough-pass-1");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الحساب" }));
  };

  it("asks when the server asks, says when it's wrong, and carries on when it's right", async () => {
    const calls = mockApi({ ...routes(), "POST /api/users": saving([
      { status: 428, body: { detail: "action_password_required" } },
      { status: 400, body: { detail: "wrong_password" } },
    ]) });
    await tryToAct();
    await userEvent.type(await screen.findByLabelText("كلمة السر"), "first-try");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    expect(await screen.findByText(/كلمة السر غير صحيحة/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("كلمة السر"), "second-try");
    await userEvent.click(screen.getByRole("button", { name: "تنفيذ" }));
    await waitFor(() => {
      const sent = calls.filter((c) => c.method === "POST" && c.url === "/api/users");
      expect(sent.map((c) => c.headers["X-Action-Password"])).toEqual([undefined, "first-try", "second-try"]);
    });
  });

  it("sets the password the first time, then carries on with it", async () => {
    const calls = mockApi({ ...routes(), "POST /api/users": saving([{ status: 428, body: { detail: "action_password_not_set" } }]), "PUT /api/control/password": ok({ password_set: true }) });
    await tryToAct();
    await userEvent.type(await screen.findByLabelText(/كلمة مرور حسابك/), "my-login");
    await userEvent.type(screen.getByLabelText(/كلمة السر الجديدة/), "new-action-pass");
    await userEvent.type(screen.getByLabelText(/أعد كتابتها/), "new-action-pass");
    await userEvent.click(screen.getByRole("button", { name: "حفظ" }));
    await waitFor(() => {
      const sent = calls.filter((c) => c.method === "POST" && c.url === "/api/users");
      expect(sent.at(-1)?.headers["X-Action-Password"]).toBe("new-action-pass");
    });
  });

  it("does nothing when cancelled, and says nothing (the owner, 2026-12-18)", async () => {
    const calls = mockApi({ ...routes(), "POST /api/users": saving([{ status: 428, body: { detail: "action_password_required" } }]) });
    await tryToAct();
    const gate = await screen.findByLabelText("كلمة السر");
    await userEvent.click(within(gate.closest("form")!).getByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(screen.queryByLabelText("كلمة السر")).not.toBeInTheDocument());
    expect(screen.queryByText(/لم يُنفَّذ شيء/)).not.toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST" && c.url === "/api/users")).toHaveLength(1);
  });
});

describe("one action password", () => {
  const partner = () => { const m = makeMe("admin"); return { ...m, user: { ...m.user, is_owner: false } }; };

  it("tells a partner to ask the owner, and offers them no way to change it", async () => {
    mockApi({ "GET /api/auth/me": ok(partner()), ...status(), "GET /api/users": ok([{ ...partner().user, id: 9, username: "owner", display_name: "Owner", is_owner: true }]),
      "GET /api/partners": ok([{ id: 2, code: "P2", name: "Sara" }]), "POST /api/users": () => ({ status: 428, body: { detail: "action_password_required" } }) });
    await renderApp("/settings?tab=users");
    expect(await screen.findByText("المالك")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^إيقاف حساب/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Test admin/ }));
    expect(screen.queryByText("تغيير كلمة السر")).not.toBeInTheDocument();
  });
});

describe("integrations", () => {
  const account = { id: 1, platform: "clore", label: "Clore.ai", is_enabled: true, status: "error", coin: null, address: null, backoff_until: "2026-10-31T00:00:00Z", last_success_at: null, last_error_at: "2026-10-30T00:00:00Z", last_error: "auth: Clore refused the API key (code 3)", last_run: null };
  const routes = { ...status({ failing: 1, accounts: 1, clore_key_set: true }), "GET /api/integrations": ok([account]), "GET /api/integrations/externals": ok([]), "GET /api/devices": ok([]) };

  it("reports a failure plainly, in the shell too, and hides admin buttons from viewers", async () => {
    mockApi({ ...me(), ...routes });
    await renderApp("/settings?tab=links");
    expect(await screen.findByText(/Clore refused the API key/)).toBeInTheDocument();
    expect(screen.getByText("فشل")).toBeInTheDocument();
    expect(await screen.findAllByText("تعثّر جمع البيانات من حساب واحد")).not.toHaveLength(0);
    expect(screen.queryByRole("button", { name: "اجمع الآن" })).not.toBeInTheDocument();
  });

  it("lets the admin run a sync", async () => {
    const calls = mockApi({ ...me("admin"), ...routes, "POST /api/sync/run": ok({ accounts: [] }) });
    await renderApp("/settings?tab=links");
    const buttons = await screen.findAllByRole("button", { name: "اجمع الآن" }); // the header has one too
    await userEvent.click(buttons.find((b) => !b.closest("header"))!);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/sync/run")).toBe(true));
  });

  it("corrects a Kryptex account's coin typed wrong, keeping its address", async () => {
    const wrong = { ...account, id: 9, platform: "kryptex", label: "XMR-MINE xmr1pexample7", coin: "xmr-mine", address: "xmr1pexample7",
      backoff_until: null, last_error: "unavailable: https://pool.kryptex.com/xmr-mine/api/v1/miner/balance/xmr1pexample7: HTTP 502" };
    const calls = mockApi({ ...me("admin"), ...routes, "GET /api/integrations": ok([wrong]),
      "POST /api/integrations/9/coin": ok({ ...wrong, coin: "xmr", label: "XMR xmr1pexample7", status: "not_configured", last_error: null }) });
    await renderApp("/settings?tab=links");
    await userEvent.click(await screen.findByRole("button", { name: "تصحيح العملة" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("العملة")).toHaveValue("xmr"); // the suffix taken off
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    const isPost = (c: { method: string; url: string }) => c.method === "POST" && c.url === "/api/integrations/9/coin";
    await waitFor(() => expect(calls.some(isPost)).toBe(true));
    expect(JSON.parse(calls.find(isPost)!.body!)).toEqual({ coin: "xmr" });
  });

  it("keeps each side's accounts apart, says which are used, and removes the chosen ones", async () => {
    const base = { ...account, platform: "kryptex", status: "ok", last_error: null, backoff_until: null };
    const list = [
      { ...base, id: 1, platform: "clore", label: "Clore.ai", sides: ["gpu"], used: true, used_why: "linked", machines: ["1x RTX 3090"] },
      { ...base, id: 2, label: "XMR old", sides: ["gpu"], used: false, used_why: "none", machines: [], last_income_at: "2026-10-30T00:00:00Z" },
      { ...base, id: 3, label: "XMR never", sides: [], used: false, used_why: "none", machines: [] },
      { ...base, id: 4, label: "BCH Miner-2", sides: ["asic"], used: true, used_why: "linked", machines: ["Miner-2"] },
    ];
    const calls = mockApi({ ...me("admin"), ...routes, "GET /api/integrations": ok(list), "POST /api/integrations/remove": ok({ deleted: [3], hidden: [2] }) });
    await renderApp("/settings?tab=links");
    const table = await screen.findByRole("table", { name: "الحسابات" });
    expect(table).toHaveTextContent("Clore.ai");
    expect(table).not.toHaveTextContent("BCH Miner-2"); // the ASIC's own, on its side
    expect(within(table).getByText("Clore.ai").closest("tr")!).toHaveTextContent("مستعمل");
    expect(within(table).getByText("XMR old").closest("tr")!).toHaveTextContent("غير مستعمل");
    expect(screen.getByText("1 مستعمل · 2 غير مستعمل")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "اختر غير المستعمل (2)" }));
    await userEvent.click(screen.getByRole("button", { name: "إزالة المحدد (2)" }));
    const dialog = await screen.findByRole("dialog", { name: "إزالة حسابين" });
    expect(dialog).toHaveTextContent("XMR old");
    expect(dialog).toHaveTextContent("XMR never");
    await userEvent.click(within(dialog).getByRole("button", { name: "أزل" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/integrations/remove")?.body).toBe(JSON.stringify({ ids: [2, 3] })));
  });

  it("explains a missing Clore key without showing any secret", async () => {
    mockApi({ ...me(), ...routes, ...status(), "GET /api/integrations": ok([]) });
    await renderApp("/settings?tab=links");
    expect(await screen.findByText("مفتاح Clore غير مضبوط")).toBeInTheDocument();
    expect(screen.getByText(/CLORE_API_KEY/)).toBeInTheDocument(); // where it goes, never a command or a value
  });

  it("says nothing of Clore on the ASIC side", async () => {
    localStorage.setItem("panel-section", "asic");
    mockApi({ ...me(), ...routes, ...status(), "GET /api/integrations": ok([]) });
    await renderApp("/settings?tab=links");
    await screen.findByRole("heading", { name: /حسابات/ });
    expect(screen.queryByText("مفتاح Clore غير مضبوط")).not.toBeInTheDocument();
    localStorage.removeItem("panel-section");
  });
});
