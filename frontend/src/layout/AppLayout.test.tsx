import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { notifications } from "@mantine/notifications";
import { afterEach, describe, expect, it } from "vitest";

import { makeMe, mockApi, renderApp, type Handler } from "../test/utils";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const SYNC = ok({ last_success_at: null, failing: 0, accounts: 1, clore_key_set: true });
const machine = (until: string | null) => ({
  device_id: 5, name: "Rig-A", model: "RTX 3090", since: "2026-12-01", until, salad_machine_id: null,
  state: until ? null : "salad", rate_per_hour: null, rate_source: null,
});
const salad = (machines: unknown[]) => ok({
  machines, entries: [], last_entry_at: null, estimate_since_last_usd: "0", demand: { fetched_at: null, count: 0 },
});
const routes = (extra: Record<string, Handler> = {}) => ({
  "GET /api/auth/me": ok(makeMe("admin")),
  "GET /api/sync/status": SYNC,
  ...extra,
});

afterEach(() => { localStorage.clear(); notifications.clean(); });

describe("header: Open Salad", () => {
  it("opens Salad's site in a new tab once a machine is on Salad", async () => {
    mockApi(routes({ "GET /api/salad": salad([machine(null)]) }));
    await renderApp("/");
    const link = await screen.findByRole("link", { name: "افتح Salad (نافذة جديدة)" });
    expect(link).toHaveAttribute("href", "https://salad.com");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("is not there while no machine is on Salad (none, or only ones that left it)", async () => {
    const calls = mockApi(routes({ "GET /api/salad": salad([machine("2026-12-10")]) }));
    await renderApp("/");
    await waitFor(() => expect(calls.some((c) => c.url === "/api/salad")).toBe(true));
    await screen.findByRole("navigation", { name: "القائمة" });
    expect(screen.queryByRole("link", { name: /Salad/ })).not.toBeInTheDocument();
  });

  it("never asks on the ASIC side, where nothing runs on Salad", async () => {
    localStorage.setItem("panel-section", "asic");
    const calls = mockApi(routes({ "GET /api/salad": salad([machine(null)]) }));
    await renderApp("/");
    await screen.findByRole("navigation", { name: "القائمة" });
    expect(calls.some((c) => c.url.startsWith("/api/salad"))).toBe(false);
    expect(screen.queryByRole("link", { name: /Salad/ })).not.toBeInTheDocument();
  });

  it("says it in English too", async () => {
    mockApi(routes({ "GET /api/salad": salad([machine(null)]) }));
    await renderApp("/", "en");
    expect(await screen.findByRole("link", { name: "Open Salad (new tab)" })).toHaveTextContent("Open Salad");
  });
});

describe("header: refresh data", () => {
  it("runs a pass without asking for the action password", async () => {
    const calls = mockApi(routes({ "POST /api/sync/run": ok({ accounts: [] }) }));
    await renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "اجمع الآن" }));
    expect(await screen.findByText("جُمعت البيانات.")).toBeInTheDocument();
    const run = calls.find((c) => c.method === "POST" && c.url === "/api/sync/run")!;
    expect(run.headers["X-Action-Password"]).toBeUndefined();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("says nothing when an asked password is cancelled, and still says a real failure", async () => {
    let answer: "ask" | "fail" = "ask";
    mockApi(routes({
      "POST /api/sync/run": () => (answer === "ask"
        ? { status: 403, body: { detail: "action_password_required" } }
        : { status: 500, body: { detail: "server_error" } }),
    }));
    await renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "اجمع الآن" }));
    const ask = await screen.findByRole("dialog", { name: "كلمة السر مطلوبة" });
    await userEvent.click(within(ask).getByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.queryByText(/لم يُنفَّذ شيء/)).not.toBeInTheDocument();
    expect(document.querySelector(".mantine-Notification-root")).toBeNull();
    answer = "fail";
    await userEvent.click(screen.getByRole("button", { name: "اجمع الآن" }));
    expect(await screen.findByText(/500 server_error/)).toBeInTheDocument();
  });
});

describe("header: when the status can't be read", () => {
  it("says so instead of dropping the pill, and warns once when the panel's settings are unreadable", async () => {
    mockApi(routes({
      "GET /api/sync/status": () => ({ status: 500, body: { detail: "internal" } }),
      "GET /api/settings": () => ({ status: 500, body: { detail: "internal" } }),
    }));
    await renderApp("/");
    expect((await screen.findAllByText("تعذّرت قراءة حالة جمع البيانات")).length).toBeGreaterThan(0);
    expect(await screen.findByText(/تعذّرت قراءة إعدادات اللوحة/)).toBeInTheDocument();
  });
});
