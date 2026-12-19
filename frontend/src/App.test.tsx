import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeMe, mockApi, renderApp } from "./test/utils";

const unauthenticated = { "GET /api/auth/me": () => ({ status: 401, body: { detail: "not_authenticated" } }) };

describe("login", () => {
  it("renders in Arabic, right-to-left, and redirects anonymous users to it", async () => {
    mockApi(unauthenticated);
    await renderApp("/devices");
    expect(await screen.findByRole("heading", { name: "RigLedger" })).toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(document.documentElement).toHaveAttribute("lang", "ar");
  });

  it("requires both fields before calling the API", async () => {
    const calls = mockApi(unauthenticated);
    await renderApp("/login");
    await userEvent.click(await screen.findByRole("button", { name: "دخول" }));
    expect(screen.getAllByText("هذا الحقل مطلوب.")).toHaveLength(2);
    expect(calls.filter((c) => c.url === "/api/auth/login")).toHaveLength(0);
  });

  it("shows a clear message for wrong credentials", async () => {
    mockApi({
      ...unauthenticated,
      "POST /api/auth/login": () => ({ status: 401, body: { detail: "invalid_credentials" } }),
    });
    await renderApp("/login");
    await userEvent.type(await screen.findByLabelText("اسم المستخدم"), "admin");
    await userEvent.type(screen.getByLabelText("كلمة المرور"), "nope");
    await userEvent.click(screen.getByRole("button", { name: "دخول" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("اسم المستخدم أو كلمة المرور غير صحيحة.");
  });

  it("tells the user how long a lockout lasts", async () => {
    mockApi({
      ...unauthenticated,
      "POST /api/auth/login": () => ({
        status: 429, body: { detail: "too_many_attempts" }, headers: { "Retry-After": "600" },
      }),
    });
    await renderApp("/login");
    await userEvent.type(await screen.findByLabelText("اسم المستخدم"), "admin");
    await userEvent.type(screen.getByLabelText("كلمة المرور"), "x");
    await userEvent.click(screen.getByRole("button", { name: "دخول" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("بعد 10 دقائق");
  });

  it("signs in and returns to the page that was requested", async () => {
    const calls = mockApi({
      ...unauthenticated,
      "POST /api/auth/login": () => ({ status: 200, body: makeMe("admin") }),
      "GET /api/users": () => ({ status: 200, body: [makeMe("admin").user] }),
    });
    await renderApp("/settings?tab=users");
    await userEvent.type(await screen.findByLabelText("اسم المستخدم"), "admin");
    await userEvent.type(screen.getByLabelText("كلمة المرور"), "Correct-Horse-42");
    await userEvent.click(screen.getByRole("button", { name: "دخول" }));
    expect(await screen.findByRole("heading", { level: 1, name: "الإعدادات" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "المستخدمون" })).toHaveAttribute("aria-selected", "true");
    const login = calls.find((c) => c.url === "/api/auth/login")!;
    expect(JSON.parse(login.body!)).toEqual({ username: "admin", password: "Correct-Horse-42", remember: false });
  });
});

describe("app shell", () => {
  const me = (role: Parameters<typeof makeMe>[0]) => ({ "GET /api/auth/me": () => ({ status: 200, body: makeMe(role) }) });
  const links = (nav: HTMLElement, group: string) =>
    within(within(nav).getByRole("group", { name: group })).getAllByRole("link").map((a) => a.textContent);

  it.each(["viewer", "admin"] as const)("has four pages in two groups for a %s", async (role) => {
    mockApi(me(role));
    await renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "القائمة" });
    expect(links(nav, "مساحة العمل")).toEqual(["نظرة عامة", "الأرباح والأجهزة", "السوق والطلب"]);
    expect(links(nav, "الحساب")).toEqual(["الإعدادات"]);
    expect(within(nav).getByRole("link", { name: "نظرة عامة" })).toHaveAttribute("aria-current", "page");
  });

  it.each([
    ["/partners", "نظرة عامة"], ["/dues", "نظرة عامة"], ["/projects", "نظرة عامة"],
    ["/reports", "الأرباح والأجهزة"], ["/electricity", "الأرباح والأجهزة"], ["/devices", "الأرباح والأجهزة"],
    ["/calculator", "السوق والطلب"],
  ])("takes the old address %s to its new page", async (from, page) => {
    mockApi(me("admin"));
    await renderApp(from);
    const nav = await screen.findByRole("navigation", { name: "القائمة" });
    await waitFor(() => expect(within(nav).getByRole("link", { name: page })).toHaveAttribute("aria-current", "page"));
  });

  it("opens the matching settings tab from the old integrations and users addresses", async () => {
    mockApi({ ...me("admin"), "GET /api/users": () => ({ status: 200, body: [makeMe("admin").user] }) });
    await renderApp("/users");
    expect(await screen.findByRole("tab", { name: "المستخدمون" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("table", { name: "المستخدمون" })).toHaveTextContent("Test admin");
  });

  it("blocks a viewer who opens the users tab directly", async () => {
    mockApi(me("viewer"));
    await renderApp("/users");
    expect(await screen.findByRole("alert")).toHaveTextContent("لا تملك صلاحية لهذه الصفحة.");
    expect(screen.queryByRole("tab", { name: "المستخدمون" })).not.toBeInTheDocument();
  });

  it("says no sync has run until one really has", async () => {
    mockApi({
      ...me("admin"),
      "GET /api/sync/status": () => ({ status: 200, body: { last_success_at: null, failing: 0, accounts: 0, clore_key_set: false } }),
    });
    await renderApp("/");
    expect(await screen.findByText("لم تُجمع البيانات بعد")).toBeInTheDocument();
  });

  it("says how long ago the last sync was, or how many accounts are failing", async () => {
    const at = new Date(Date.now() - 5 * 60_000 - 5_000).toISOString();
    mockApi({ ...me("viewer"), "GET /api/sync/status": () => ({ status: 200, body: { last_success_at: at, failing: 0, accounts: 3, clore_key_set: true } }) });
    await renderApp("/");
    expect(await screen.findByText("جُمعت البيانات قبل 5 دقائق")).toBeInTheDocument();
  });

  it("names the failing accounts instead of the time", async () => {
    mockApi({ ...me("viewer"), "GET /api/sync/status": () => ({ status: 200, body: { last_success_at: "2026-11-01T10:00:00Z", failing: 2, accounts: 3, clore_key_set: true } }) });
    await renderApp("/");
    // In the pill, and said once to screen readers (the hidden live region).
    expect(await screen.findAllByText("تعثّر جمع البيانات من حسابين")).not.toHaveLength(0);
  });

  it("lets an admin refresh the data: one sync pass, then every figure is fetched again", async () => {
    let statusReads = 0;
    const calls = mockApi({
      ...me("admin"),
      "GET /api/sync/status": () => { statusReads += 1; return { status: 200, body: { last_success_at: null, failing: 0, accounts: 1, clore_key_set: true } }; },
      "POST /api/sync/run": () => ({ status: 200, body: { ok: true } }),
    });
    await renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "اجمع الآن" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/sync/run")).toBe(true));
    expect(await screen.findByText("جُمعت البيانات.")).toBeInTheDocument();
    await waitFor(() => expect(statusReads).toBeGreaterThanOrEqual(2));
  });

  it("gives the refresh button to admins only", async () => {
    mockApi({ ...me("editor"), "GET /api/sync/status": () => ({ status: 200, body: { last_success_at: null, failing: 0, accounts: 1, clore_key_set: true } }) });
    await renderApp("/");
    await screen.findByText("لم تُجمع البيانات بعد");
    expect(screen.queryByRole("button", { name: "اجمع الآن" })).not.toBeInTheDocument();
  });

  it("puts the open-dues count on the overview item", async () => {
    mockApi({ ...me("viewer"), "GET /api/dues/count?kind=gpu": () => ({ status: 200, body: { open_count: 3, open_usd: "40.00" } }) });
    await renderApp("/settings");
    const nav = await screen.findByRole("navigation", { name: "القائمة" });
    const badge = await within(nav).findByTestId("dues-badge");
    expect(badge).toHaveTextContent("3");
    expect(within(nav).getByRole("link", { name: /نظرة عامة/ })).toContainElement(badge);
  });

  it("shows no count when nothing is open", async () => {
    const calls = mockApi({ ...me("viewer"), "GET /api/dues/count?kind=gpu": () => ({ status: 200, body: { open_count: 0, open_usd: "0" } }) });
    await renderApp("/settings");
    await screen.findByRole("link", { name: "نظرة عامة" });
    await waitFor(() => expect(calls.some((c) => c.url === "/api/dues/count?kind=gpu")).toBe(true));
    expect(screen.queryByTestId("dues-badge")).not.toBeInTheDocument();
  });

  it("has no coin price cards in the header", async () => {
    const calls = mockApi(me("admin"));
    await renderApp("/");
    await screen.findByRole("navigation", { name: "القائمة" });
    expect(calls.some((c) => c.url.startsWith("/api/market"))).toBe(false);
  });

  it("switches to English and left-to-right", async () => {
    mockApi(me("admin"));
    await renderApp("/settings");
    await userEvent.click(await screen.findByRole("button", { name: "English" }));
    expect(await screen.findByText("Settings", { selector: "h1" })).toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute("dir", "ltr");
  });

  it("logs out with the CSRF token and returns to the login page", async () => {
    let loggedIn = true; // like the real server: /me returns 401 once the session is revoked
    const calls = mockApi({
      "GET /api/auth/me": () =>
        loggedIn ? { status: 200, body: makeMe("editor") } : { status: 401, body: { detail: "not_authenticated" } },
      "POST /api/auth/logout": () => {
        loggedIn = false;
        return { status: 204 };
      },
    });
    await renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "قائمة الحساب: Test editor" }));
    await userEvent.click(await screen.findByText("تسجيل الخروج"));
    await waitFor(() => expect(screen.getByRole("button", { name: "دخول" })).toBeInTheDocument());
    const logout = calls.find((c) => c.url === "/api/auth/logout")!;
    expect(logout.headers["X-CSRF-Token"]).toBe("csrf-123");
  });
});
