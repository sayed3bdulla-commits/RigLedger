import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { isLocalIp } from "../../api/machines";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { earningsBody, machine } from "../earnings/testData";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const base = (role: "admin" | "viewer" = "admin") => ({
  "GET /api/auth/me": ok(makeMe(role)),
  "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
  // A machine just added has no earnings yet: the table lists it after those that do.
  "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({ machines: [] })),
  "GET /api/earnings?kind=asic&range=30": ok(earningsBody({ kind: "asic", machines: [] })),
});
const linux = "curl -fsSL https://panel.example/agent/install.sh | sudo bash -s -- K7Q2-PX9M";
const windows = 'powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((irm https://panel.example/agent/install.ps1))) -Code K7Q2-PX9M"';
const issued = { device_id: 9, name: "New machine", code: "K7Q2-PX9M", commands: { linux, windows } };
const row = (over = {}) => ({ id: 9, name: "New machine", agent_configured: false, telemetry_at: null, telemetry_fresh: false, state: "unknown", online: null, state_at: null, gpus: [], enrolment: "waiting", ...over });
const gpu = (index: number, name: string) => ({ index, name, temp_c: "60", memory_temp_c: null, fan_percent: null, utilization_percent: null, power_w: null, memory_used_mb: null, memory_total_mb: null });
const body = (calls: ReturnType<typeof mockApi>, url: string) => JSON.parse(calls.find((c) => c.url === url)!.body!);

/** Opens «إضافة جهاز» and returns its dialog. */
async function openAdd(title: string) {
  await userEvent.click(await screen.findByRole("button", { name: "إضافة جهاز" }));
  return screen.findByRole("dialog", { name: title });
}
/** The machine's window, opened from its name in the earnings page's table. */
async function openWindow(name: string) {
  await userEvent.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog", { name });
}

afterEach(() => { vi.useRealTimers(); localStorage.clear(); });

describe("adding a graphics machine: one code, one command", () => {
  it("asks only for an optional name, then shows the code and the Linux command", async () => {
    const calls = mockApi({ ...base(), "POST /api/machines/code": ok(issued), "GET /api/monitoring": ok({ devices: [row()] }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    // The old dialogs' fields are gone: no system, miner, start command, pool, wallet or password.
    for (const label of ["نظام التشغيل", "برنامج التعدين", "عنوان المحفظة", "اسم العامل (worker)", "كلمة سر الإجراءات", "سعر الكرت (USD)"]) {
      expect(within(dialog).queryByLabelText(label)).not.toBeInTheDocument();
    }
    expect(within(dialog).getByText("أنشئ رمز الجهاز")).toBeInTheDocument();
    expect(within(dialog).getByText("شغّل الأمر في طرفية الجهاز")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    expect(await within(dialog).findByLabelText("أمر التثبيت")).toHaveTextContent(linux);
    expect(within(dialog).getByText("K7Q2-PX9M")).toBeInTheDocument();
    expect(body(calls, "/api/machines/code")).toEqual({ name: null }); // the machine's own name comes when it connects
    expect(within(dialog).getByText("بانتظار اتصال الجهاز…")).toBeInTheDocument();
    expect(within(dialog).getByText("يبقى الرمز صالحًا حتى تنشئ رمزًا جديدًا لهذا الجهاز.")).toBeInTheDocument();
    expect(within(dialog).queryByText(/ينتهي/)).not.toBeInTheDocument(); // codes no longer expire
  });

  it("sends the name when one is given, and switches to the Windows command", async () => {
    const calls = mockApi({ ...base(), "POST /api/machines/code": ok({ ...issued, name: "Rig-9" }), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    await userEvent.type(within(dialog).getByLabelText("اسم الجهاز (اختياري)"), "  Rig-9 ");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    await within(dialog).findByLabelText("أمر التثبيت");
    expect(body(calls, "/api/machines/code")).toEqual({ name: "Rig-9" });
    await userEvent.click(within(dialog).getByText("Windows"));
    expect(within(dialog).getByLabelText("أمر التثبيت")).toHaveTextContent("powershell -ExecutionPolicy Bypass");
    expect(within(dialog).getByText(/افتح PowerShell على الجهاز \(لا يلزم حساب مسؤول\)/)).toBeInTheDocument();
  });

  it("asks the action password through the app's prompt, and says nothing when it is cancelled", async () => {
    let asked = 0;
    const calls = mockApi({ ...base(), "GET /api/monitoring": ok({ devices: [] }),
      "POST /api/machines/code": (init) => {
        asked += 1;
        const given = (init.headers as Record<string, string>)["X-Action-Password"];
        return given === "action-pass" ? { status: 200, body: issued } : { status: 403, body: { detail: "action_password_required" } };
      } });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    let ask = await screen.findByRole("dialog", { name: "كلمة السر مطلوبة" });
    await userEvent.click(within(ask).getByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "كلمة السر مطلوبة" })).not.toBeInTheDocument());
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "إنشاء الرمز" })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    ask = await screen.findByRole("dialog", { name: "كلمة السر مطلوبة" });
    await userEvent.type(within(ask).getByLabelText("كلمة السر"), "action-pass");
    await userEvent.click(within(ask).getByRole("button", { name: "تنفيذ" }));
    expect(await within(dialog).findByLabelText("أمر التثبيت")).toHaveTextContent(linux);
    expect(asked).toBe(3);
    expect(calls.every((c) => !c.body?.includes("action-pass"))).toBe(true); // the password travels in a header only
  });

  it("copies the command and says so, or says to copy it by hand", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    mockApi({ ...base(), "POST /api/machines/code": ok(issued), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    await userEvent.click(await within(dialog).findByRole("button", { name: "نسخ الأمر" }));
    expect(writeText).toHaveBeenCalledWith(linux);
    expect(await within(dialog).findByRole("button", { name: "تم النسخ" })).toBeInTheDocument();
    writeText.mockRejectedValueOnce(new Error("denied"));
    await userEvent.click(within(dialog).getByRole("button", { name: "تم النسخ" }));
    expect(await within(dialog).findByText("تعذّر النسخ. حدّد الأمر وانسخه يدويًا.")).toBeInTheDocument();
  });

  it("turns to connected when the machine's first reading arrives, with the cards its agent found", async () => {
    let arrived = false;
    mockApi({ ...base(), "POST /api/machines/code": ok(issued),
      "GET /api/monitoring": () => ({ status: 200, body: { devices: [!arrived ? row()
        : row({ name: "rig-host", telemetry_at: "2026-12-18T10:00:00Z", enrolment: "done", gpus: [gpu(0, "NVIDIA GeForce RTX 4070"), gpu(1, "NVIDIA GeForce RTX 4070")] })] } }) });
    await renderApp("/earnings");
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["setInterval", "clearInterval"] });
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    expect(await within(dialog).findByText("بانتظار اتصال الجهاز…")).toBeInTheDocument();
    arrived = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    expect(await within(dialog).findByText("اتصل rig-host")).toBeInTheDocument();
    expect(within(dialog).getByText("وجد كرتين:")).toBeInTheDocument();
    expect(within(dialog).getAllByText("NVIDIA GeForce RTX 4070")).toHaveLength(2);
  });

  it("never keeps the code once the dialog closes", async () => {
    mockApi({ ...base(), "POST /api/machines/code": ok(issued), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز كروت شاشة");
    await userEvent.click(within(dialog).getByRole("button", { name: "إنشاء الرمز" }));
    await within(dialog).findByLabelText("أمر التثبيت");
    await userEvent.click(within(dialog).getByRole("button", { name: "تم" }));
    await waitFor(() => expect(screen.queryByText(/sudo bash/)).not.toBeInTheDocument());
    expect(JSON.stringify({ ...localStorage })).not.toContain("K7Q2");
  });

  it("offers a viewer no way to add a machine", async () => {
    mockApi({ ...base("viewer"), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    await screen.findByRole("heading", { level: 1, name: "الأرباح والأجهزة" });
    expect(screen.queryByRole("button", { name: "إضافة جهاز" })).not.toBeInTheDocument();
  });
});

describe("a new code from a graphics machine's window", () => {
  const routes = (role: "admin" | "viewer" = "admin") => ({
    ...base(role), "GET /api/alerts": ok([]), "GET /api/alert-rules": ok([]),
    "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({ machines: [machine({ key: "device:4", device_id: 4, name: "Rig-4" })] })),
    "GET /api/monitoring": ok({ devices: [row({ id: 4, name: "Rig-4", device_type: "gpu_rig", agent_configured: true, enrolment: "done" })] }),
  });

  it("makes a new code for it and shows the same command, saying the old one stopped", async () => {
    const calls = mockApi({ ...routes(), "POST /api/machines/4/code": ok({ ...issued, device_id: 4, name: "Rig-4" }) });
    await renderApp("/earnings");
    const drawer = await openWindow("Rig-4");
    await userEvent.click(within(drawer).getByRole("button", { name: "رمز جديد" }));
    const dialog = await screen.findByRole("dialog", { name: "رمز جديد لـ Rig-4" });
    expect(within(dialog).getByText(/توقف الرمز السابق الآن/)).toBeInTheDocument();
    expect(within(dialog).getByLabelText("أمر التثبيت")).toHaveTextContent(linux);
    expect(calls.filter((c) => c.method === "POST").map((c) => c.url)).toEqual(["/api/machines/4/code"]);
  });

  it("is not offered to a viewer", async () => {
    mockApi(routes("viewer"));
    await renderApp("/earnings");
    const drawer = await openWindow("Rig-4");
    expect(within(drawer).queryByRole("button", { name: "رمز جديد" })).not.toBeInTheDocument();
  });
});

describe("adding an ASIC: a name and its local address", () => {
  const asicSide = () => localStorage.setItem("panel-section", "asic");

  it("asks for the address and an optional name, nothing of cards, and shows what answered there", async () => {
    asicSide();
    const calls = mockApi({ ...base(), "GET /api/monitoring": ok({ devices: [] }),
      "POST /api/machines/asic": ok({ device_id: 12, name: "Model-Z1", reachable: true, kind: "cgminer", model: "Model-Z1" }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز ASIC");
    expect(dialog).not.toHaveTextContent(/كرت|كروت|Salad|Clore|تأجير/);
    await userEvent.type(within(dialog).getByLabelText(/عنوان IP المحلي/), "192.168.1.50");
    await userEvent.click(within(dialog).getByRole("button", { name: "ربط الجهاز" }));
    expect(await within(dialog).findByText("تم الربط: Model-Z1")).toBeInTheDocument();
    expect(within(dialog).getByText("الموديل: Model-Z1")).toBeInTheDocument();
    expect(within(dialog).getByText("يُقرأ عبر واجهة cgminer")).toBeInTheDocument();
    expect(body(calls, "/api/machines/asic")).toEqual({ name: null, ip: "192.168.1.50" });
  });

  it("refuses an address outside the local network before asking the server", async () => {
    asicSide();
    const calls = mockApi({ ...base(), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز ASIC");
    await userEvent.type(within(dialog).getByLabelText(/عنوان IP المحلي/), "8.8.8.8");
    await userEvent.click(within(dialog).getByRole("button", { name: "ربط الجهاز" }));
    expect(await within(dialog).findByText(/اكتب عنوانًا محليًا صحيحًا/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("says it was saved when nothing answered, and names an address already in use", async () => {
    asicSide();
    let n = 0;
    const calls = mockApi({ ...base(), "GET /api/monitoring": ok({ devices: [] }),
      "POST /api/machines/asic": () => (++n === 1
        ? { status: 409, body: { detail: "ip_in_use" } }
        : { status: 200, body: { device_id: 13, name: "Miner-B", reachable: false, kind: null, model: null } }) });
    await renderApp("/earnings");
    const dialog = await openAdd("إضافة جهاز ASIC");
    await userEvent.type(within(dialog).getByLabelText(/عنوان IP المحلي/), "10.0.0.7");
    await userEvent.type(within(dialog).getByLabelText("اسم الجهاز (اختياري)"), "Miner-B");
    await userEvent.click(within(dialog).getByRole("button", { name: "ربط الجهاز" }));
    expect(await within(dialog).findByText("هذا العنوان لجهاز مضاف من قبل.")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "ربط الجهاز" }));
    expect(await within(dialog).findByText("حُفظ Miner-B، لكن لم يرد شيء على 10.0.0.7 الآن.")).toBeInTheDocument();
    expect(body(calls, "/api/machines/asic")).toEqual({ name: "Miner-B", ip: "10.0.0.7" });
    await userEvent.click(within(dialog).getByRole("button", { name: "إضافة جهاز آخر" }));
    expect(within(dialog).getByLabelText(/عنوان IP المحلي/)).toHaveValue("");
  });

  it("changes an ASIC's address from its window", async () => {
    asicSide();
    const reading = { id: 1, device_id: 9, name: "Miner-1", ip: "192.168.1.50", ok: false, error: null, hashrate: null, temp_c: null, power_w: null, fans_rpm: [], accepted: null, rejected: null, stale: null, pool: null, uptime_seconds: null, read_at: null, coin: null, address: null, balance: null, balance_usd: null, balance_at: null };
    const calls = mockApi({ ...base(), "GET /api/alerts": ok([]), "GET /api/alert-rules": ok([]),
      "GET /api/earnings?kind=asic&range=30": ok(earningsBody({ kind: "asic", machines: [machine({ key: "device:9", device_id: 9, name: "Miner-1", source: "mining" })] })),
      "GET /api/monitoring": ok({ devices: [row({ id: 9, name: "Miner-1", device_type: "asic", enrolment: null })] }),
      "GET /api/machines": ok({ machines: [reading] }),
      "PUT /api/machines/9/ip": ok({ device_id: 9, name: "Miner-1", reachable: true, kind: "iceriver", model: null }) });
    await renderApp("/earnings");
    const drawer = await openWindow("Miner-1");
    await userEvent.click(await within(drawer).findByRole("button", { name: "تعديل عنوان IP" }));
    const dialog = await screen.findByRole("dialog", { name: "عنوان Miner-1" });
    const field = within(dialog).getByLabelText(/عنوان IP المحلي/);
    expect(field).toHaveValue("192.168.1.50");
    await userEvent.clear(field);
    await userEvent.type(field, "192.168.1.51");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ العنوان" }));
    expect(await within(dialog).findByText("تم الربط: Miner-1")).toBeInTheDocument();
    expect(within(dialog).getByText("يُقرأ عبر واجهة IceRiver")).toBeInTheDocument();
    expect(body(calls, "/api/machines/9/ip")).toEqual({ ip: "192.168.1.51" });
  });
});

describe("a local address", () => {
  it("is private IPv4 or Tailscale's range, nothing else", () => {
    for (const ip of ["10.0.0.1", "172.16.4.2", "172.31.255.255", "192.168.0.10", "100.64.0.1", "100.127.1.1"]) expect(isLocalIp(ip)).toBe(true);
    for (const ip of ["8.8.8.8", "172.32.0.1", "192.169.0.1", "100.128.0.1", "10.0.0", "10.0.0.256", "miner.local", "", "1.2.3.4.5"]) expect(isLocalIp(ip)).toBe(false);
  });
});
