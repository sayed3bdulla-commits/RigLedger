import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import i18n from "../../i18n";
import { earningsBody, machine } from "../earnings/testData";
import { duration } from "./RentalParts";

// The machine window and the rarely used tools, which the earnings page took from the old Devices
// page: opened where they now are, on /earnings. The pool accounts and the Clore records left the page
// (the owner, round 3); a machine's own mining is in its window.
const ok = (body: unknown) => () => ({ status: 200, body });
/** The earnings page's own read, with the machines that have figures. */
const earnings = (kind: "gpu" | "asic" = "gpu", machines = [machine({ key: "device:5", device_id: 5, name: "Rig-A" })]) =>
  ({ [`GET /api/earnings?kind=${kind}&range=30`]: ok(earningsBody({ kind, machines })) });
const me = (role: "viewer" | "admin" = "viewer") => ({ "GET /api/auth/me": ok(makeMe(role)), ...earnings(), ...earnings("asic", []) });
const status = (over = {}) => ({ "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: false, ...over }) });
const rental = {
  id: 1, platform: "clore", device_id: 5, device_name: "Rig-A", external_server_id: "srv", started_at: "2026-10-30T00:00:00Z",
  ended_at: "2026-10-30T06:30:00Z", expected_end_at: null, status: "completed", rental_type: "on_demand", evidence: "observed",
  currency: "CLORE", price: "240.000000000000000000", price_period: "day", gpu_count: 1, money: { usd_per_day: "3.50000000", usd_per_hour: "0.14000000", price_per_day: "240" }, actual_usd: null, estimate_usd: "1.50000000", notes: null,
};
const device = (over = {}) => ({ id: 5, name: "Rig-A", agent_configured: false, telemetry_at: null, telemetry_fresh: false, state: "unknown", online: null, state_at: null, gpus: [], ...over });

// Figures are wrapped in Unicode LTR isolates (format.ts); compare what a person reads.
const plain = (text: string | null) => (text ?? "").replace(/[⁦-⁩]/g, "").trim();

/** Opens a folded part of «سجلات وأدوات» by its heading. */
const expand = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));
// The parts that left the page, to check they stay gone.
const RENTALS = "التأجير ومحفظة Clore";
const MINING = "حسابات التعدين وعناوينها";
const TOOLS = "أدوات";
/** Opens a machine's window from its name in the table, and returns the window. */
const openMachine = async (name: string) => {
  await userEvent.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog", { name });
};

afterEach(() => { localStorage.clear(); });

describe("rentals", () => {
  it("computes duration from the real interval", () => {
    expect(duration(i18n.t.bind(i18n), "2026-10-30T00:00:00Z", "2026-10-30T06:30:00Z")).toBe("6 ساعة و30 دقيقة");
    expect(duration(i18n.t.bind(i18n), "2026-10-30T00:00:00Z", "2026-10-30T00:05:00Z")).toBe("5 دقيقة");
  });

  it("warns at the top of the page when no Clore key is set, and not once it is", async () => {
    mockApi({ ...me(), ...status() });
    const view = await renderApp("/earnings");
    expect(await screen.findByText(/لم يُضبط مفتاح Clore/)).toBeInTheDocument();
    // Straight to the platforms tab, not through the old /integrations redirect.
    expect(screen.getByRole("link", { name: "ربط المنصات" })).toHaveAttribute("href", "/settings?tab=links");
    view.unmount();
    mockApi({ ...me(), ...status({ clore_key_set: true }) });
    await renderApp("/earnings");
    expect(await screen.findByRole("button", { name: "Rig-A" })).toBeInTheDocument();
    expect(screen.queryByText(/لم يُضبط مفتاح Clore/)).not.toBeInTheDocument();
  });

  it("leads with what really reaches the wallet, shows the gap to the price, and counts down the time left", async () => {
    const started = new Date(Date.now() - 45 * 3_600_000).toISOString();
    const ends = new Date(Date.now() + (2 * 1440 + 16 * 60 + 30) * 60_000 + 20_000).toISOString();
    const active = { ...rental, ended_at: null, status: "active", started_at: started, expected_end_at: ends,
      money: { usd_per_day: "3.80", usd_per_hour: "0.158", price_per_day: "3.80", received_per_day_usd: "3.10", received_hours: "24.0" } };
    mockApi({ ...me(), ...status({ clore_key_set: true }), "GET /api/rentals": ok({ rentals: [active], wallets: [], wallets_at: null }),
      "GET /api/monitoring": ok({ devices: [device({ device_type: "gpu_rig" })] }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    const now = await within(drawer).findByRole("region", { name: "التأجير الجاري" });
    expect(within(now).getByText("يصلك فعلًا في اليوم")).toBeInTheDocument();
    expect(within(now).getByText(/\$3\.10/)).toBeInTheDocument();
    expect(within(now).getByText("لا يصل إليك (رسوم Clore في الغالب)").closest("div")!).toHaveTextContent(/0\.70⁩? \(18%\)/);
    expect(within(now).getByRole("timer")).toHaveAccessibleName("يتبقى 2 يوم و16 ساعة و31 دقيقة");
    expect(within(now).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "41");
  });
});

describe("sections", () => {
  const gpu = device({ id: 5, name: "Card rig", device_type: "gpu_rig" });
  const asic = device({ id: 7, name: "Miner-X", device_type: "asic" });
  const base = { ...me("admin"), ...status(), "GET /api/alerts": ok([]), "GET /api/alert-rules": ok([]), "GET /api/monitoring": ok({ devices: [gpu, asic] }),
    ...earnings("gpu", [machine({ key: "device:5", device_id: 5, name: "Card rig" })]), ...earnings("asic", [machine({ key: "device:7", device_id: 7, name: "Miner-X" })]) };

  it("shows graphics cards or ASIC machines, never both, and on neither side the mining accounts or the Clore records", async () => {
    mockApi(base);
    await renderApp("/earnings");
    expect(await screen.findByRole("button", { name: "Card rig" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Miner-X" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: TOOLS })).toBeInTheDocument();
    for (const gone of [RENTALS, MINING]) expect(screen.queryByRole("button", { name: gone })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "أجهزة ASIC" }));
    expect(await screen.findByRole("button", { name: "Miner-X" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Card rig" })).not.toBeInTheDocument();
    for (const gone of [RENTALS, MINING]) expect(screen.queryByRole("button", { name: gone })).not.toBeInTheDocument();
    const drawer = await openMachine("Miner-X");
    expect(within(drawer).queryByRole("button", { name: "إيقاف التعدين" })).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(screen.getByRole("radio", { name: "كروت الشاشة" }));
  });

  it("records income by hand for a machine whose pool can't be read", async () => {
    const calls = mockApi({ ...me("admin"), ...status(), "GET /api/mining/summary": ok({ accounts: [] }), "POST /api/mining/manual": ok({ id: 1 }),
      "GET /api/mining/manual": ok({ rows: [{ id: 3, device_id: 7, device_name: "Miner-X", day: "2026-12-02", amount: "1.5", currency: "USD", usd: "1.50000000", note: null }] }),
      "GET /api/machines": ok({ machines: [{ id: 1, device_id: 7, name: "Miner-X", ip: "x", ok: true, error: null, hashrate: "1", temp_c: null, power_w: null, fans_rpm: [], accepted: null, rejected: null, stale: null, pool: null, uptime_seconds: null, read_at: null, coin: null, address: null, balance: null, balance_usd: null, balance_at: null }] }) });
    localStorage.setItem("panel-section", "asic");
    await renderApp("/earnings");
    await expand(TOOLS);
    // A table with its column names, the day written like every other date, a delete named by its row.
    const table = await screen.findByRole("table", { name: "أرباح مدخلة يدويًا" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["التاريخ", "الجهاز", "المبلغ", "بالدولار", "ملاحظات", "إجراءات"]);
    expect(within(table).getByRole("button", { name: /حذف إدخال .*2026.* للجهاز Miner-X/ })).toBeInTheDocument();
    expect(table).not.toHaveTextContent("2026-12-02");
    await userEvent.type(await screen.findByLabelText("المبلغ"), "2.5");
    localStorage.removeItem("panel-section");
    await userEvent.click(screen.getByRole("button", { name: "إضافة" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url === "/api/mining/manual");
      expect(JSON.parse(post!.body!)).toMatchObject({ device_id: 7, amount: "2.5", currency: "USD" });
    });
    await userEvent.click(screen.getByRole("radio", { name: "كروت الشاشة" }));
  });
});

describe("a machine's mining, in its window", () => {
  const rig = { "GET /api/monitoring": ok({ devices: [device({ device_type: "gpu_rig" })] }) };
  const summary = (accounts: object[]) => ({ "GET /api/mining/summary": ok({ accounts }) });

  it("shows each of its pool workers on one line, with the history kept apart", async () => {
    mockApi({ ...me(), ...status(), ...rig, ...summary([{
      id: 1, label: "ETC 0xabc", coin: "ETC", status: "ok", last_error: null, last_success_at: "2026-10-30T00:00:00Z",
      balance: { total: 0.1, threshold: 1 }, balance_usd: "0.20000000", balance_at: "2026-10-30T00:00:00Z", earned_today: "0.05", earned_today_usd: "0.12000000",
      workers: [{ name: "rig1", state: "running", hashrate: "1000000000000", unit: "H/s", device_id: 5, device_name: "Rig-A", running_seconds: 11700 }],
      rewards: [{ day: "2026-10-29", amount: "0.500000000000000000", usd: "1.00000000", device_id: 5 }],
      payouts: [{ id: 1, paid_at: "2026-10-28T00:00:00Z", amount: "0.400000000000000000", coin: "ETC", txid: "tx-1", status: "paid", usd: null }],
    }]) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    const row = (await within(drawer).findByText("rig1")).closest("tr")!;
    expect(row).toHaveTextContent("Rig-A");
    expect(row).toHaveTextContent("يعمل منذ 3 ساعة و15 دقيقة");
    expect(row).toHaveTextContent("1.00 TH/s");
    expect(row).toHaveTextContent("$0.12");
    expect(row).toHaveTextContent("0.1000 ETC");
    // The earnings and payouts log is gone (the owner, 2026-12-20).
    expect(within(drawer).queryByRole("button", { name: /سجل الأرباح والمدفوعات/ })).not.toBeInTheDocument();
  });

  it("reads hashrate in a person's units and says when a worker has no share yet", async () => {
    const worker = (over: object) => ({ name: "rig3060", state: "running", hashrate: "70055994203541.04", unit: "H/s", device_id: 5, connected: true, hashrate_24h: "1250999896491.8", valid: 12, stale: 1, invalid: 1, last_share: "2026-10-31T10:00:00Z", software: "SRBMiner-MULTI/3.8.0", ...over });
    mockApi({ ...me(), ...status(), ...rig, ...summary([{
      id: 1, label: "XMR xmr1", coin: "XMR", status: "ok", last_error: null, last_success_at: null, balance: null, balance_at: null, rewards: [], payouts: [],
      workers: [worker({}), worker({ name: "rental1", state: "stopped", hashrate: "0", hashrate_24h: "0", valid: 0, stale: 0, invalid: 0, last_share: null })],
    }]) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    expect(await within(drawer).findByText(/70\.06 TH\/s/)).toBeInTheDocument();
    expect(within(drawer).getByText(/1\.25 TH\/s/)).toBeInTheDocument();
    expect(within(drawer).getByText("12 صحيحة، 2 مرفوضة")).toBeInTheDocument();
    expect(within(drawer).getAllByText(/SRBMiner-MULTI/).length).toBeGreaterThan(0);
    expect(within(drawer).getByText("متصل، ينتظر أول حصة")).toBeInTheDocument();
  });

  it("shows its address to copy whole, and what it still needs before the pool pays", async () => {
    const NOW = "xmr1pexample7wallet0address0for0tests0only0not0a0real0one0q";
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    mockApi({ ...me(), ...status(), ...rig, ...summary([{ id: 2, label: "XMR xmr1", coin: "XMR", status: "ok", last_error: null, last_success_at: null,
      balance_at: null, rewards: [], payouts: [], address: NOW, balance: { total: 0.5419, threshold: 1 }, balance_usd: "0.86",
      workers: [{ name: "rig3090", state: "running", hashrate: "120100000000000", unit: "H/s", device_id: 5, device_name: "Rig-A" }] }]) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    const row = (await within(drawer).findByText("rig3090")).closest("tr")!;
    expect(within(row).getByTitle(NOW)).toHaveTextContent("xmr1pexample…0one0q");
    expect(plain(within(row).getByText(/حد الدفع/).textContent)).toBe("حد الدفع 1 XMR، باقي 0.4581 XMR");
    await userEvent.click(within(row).getByRole("button", { name: "انسخ عنوان المحفظة" }));
    expect(writeText).toHaveBeenCalledWith(NOW); // the whole address, not the short one shown
    expect(await within(row).findByRole("status")).toHaveTextContent("تم نسخ العنوان");

    // Where the browser refuses the clipboard, the whole address is there to select.
    writeText.mockRejectedValueOnce(new Error("denied"));
    await userEvent.click(within(row).getByRole("button", { name: "انسخ عنوان المحفظة" }));
    expect(await within(row).findByRole("alert")).toHaveTextContent("تعذّر النسخ تلقائيًا");
    expect(within(row).getByText(NOW)).toBeInTheDocument();
  });

  it("shows an ASIC as read directly, with a dash where nothing can be read", async () => {
    const machine7 = { id: 1, device_id: 7, name: "Miner-X", ip: "10.0.0.14", ok: true, error: null, hashrate: "89756220000000", temp_c: "70", power_w: "1761", fans_rpm: [5953, 6010], accepted: 27323, rejected: 16, stale: 45, pool: "x", uptime_seconds: 504929, read_at: "2026-10-31T10:00:00Z", coin: null, address: null, balance: null, balance_usd: null, balance_at: null };
    const second = { ...machine7, id: 2, name: "Miner-P", hashrate: "368580000", power_w: null, coin: "KAS", balance: "370.105845", balance_usd: "10.93" };
    localStorage.setItem("panel-section", "asic");
    mockApi({ ...me(), ...status(), ...earnings("asic", [machine({ key: "device:7", device_id: 7, name: "Miner-X" })]),
      "GET /api/monitoring": ok({ devices: [device({ id: 7, name: "Miner-X", device_type: "asic" })] }), ...summary([]),
      "GET /api/machines": ok({ machines: [machine7, { ...second, address: "kas1x" }] }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Miner-X");
    const table = await within(drawer).findByRole("table", { name: "الأجهزة على الشبكة" });
    localStorage.removeItem("panel-section");
    const first = within(table).getByText("Miner-X").closest("tr")!;
    expect(first).toHaveTextContent("89.76 TH/s");
    expect(first).toHaveTextContent("1761 W");
    expect(first).toHaveTextContent("6010 RPM");
    expect(first).toHaveTextContent("لا يمكن قراءتها");
    const other = within(table).getByText("Miner-P").closest("tr")!;
    expect(other).toHaveTextContent("368.58 MH/s");
    expect(other).toHaveTextContent("370.105845 KAS");
    expect(other).toHaveTextContent("—"); // this machine reports no power, so none is shown
    await userEvent.keyboard("{Escape}");
    await userEvent.click(screen.getByRole("radio", { name: "كروت الشاشة" }));
  });
});

describe("monitoring", () => {
  const base = { "GET /api/alerts": ok([]), "GET /api/alert-rules": ok([]) };

  it("shows no readings without an agent, never zeros", async () => {
    mockApi({ ...me(), ...status(), ...base, "GET /api/monitoring": ok({ devices: [device()] }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    expect(await within(drawer).findByText(/لا تصل قراءات من هذا الجهاز/)).toBeInTheDocument();
    expect(within(drawer).getByText("الحالة غير معروفة")).toBeInTheDocument();
    expect(screen.queryByText(/°C/)).not.toBeInTheDocument();
  });

  it("shows temperature large with the rest as meters; a missing sensor is a dash", async () => {
    mockApi({ ...me(), ...status(), ...base, "GET /api/monitoring/5/history?hours=24": ok({ points: [] }), "GET /api/monitoring": ok({ devices: [device({
      agent_configured: true, telemetry_at: "2026-10-30T00:00:00Z", telemetry_fresh: true, state: "rented",
      gpus: [{ index: 0, name: "NVIDIA GeForce RTX 3090", temp_c: "69.0", memory_temp_c: null, fan_percent: null, utilization_percent: "99.0", power_w: "300.50", memory_used_mb: 1024, memory_total_mb: 24576 }],
    })] }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    const readings = within(drawer).getByRole("region", { name: "القراءات" });
    expect(await within(readings).findByText("69°C")).toBeInTheDocument();
    expect(within(readings).getByText("99%")).toBeInTheDocument();
    expect(within(readings).getByText("—")).toBeInTheDocument();
    expect(within(readings).getByText("301 W")).toBeInTheDocument();
    expect(within(readings).getByText("1.0 / 24 GB")).toBeInTheDocument();
  });

  it("lets an editor acknowledge; a viewer can't", async () => {
    const alert = { id: 3, kind: "temperature_high", severity: "warning", device_id: 5, message: "Rig-A GPU 0: 91°C", triggered_at: "2026-10-30T00:00:00Z", last_seen_at: "2026-10-30T00:00:00Z", acknowledged_at: null, resolved_at: null };
    mockApi({ ...me(), ...status(), "GET /api/alerts": ok([alert]), "GET /api/alert-rules": ok([]), "GET /api/monitoring": ok({ devices: [] }) });
    await renderApp("/earnings");
    expect(await screen.findByText("Rig-A GPU 0: 91°C")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "علمت بذلك" })).not.toBeInTheDocument();
  });
});

// An archived machine's record (cards and costs, prices, maintenance) sits among the tools.
const DEVICE = { id: 5, name: "Rig-A", device_type: "gpu_rig", manufacturer: null, model: null, status: "active",
  other_components_cost_usd: "800", assembly_cost_usd: "50", shipping_customs_cost_usd: "25.5", internal_ip: null,
  purchased_on: null, commissioned_on: null, archived_at: null, notes: null, total_cost_usd: "2475.49",
  cards: [{ id: 9, gpu_model_id: 20, slot: 0, serial_number: null, purchase_price_usd: "1599.99", installed_on: null, removed_on: null, notes: null }],
  current_rate: null };

const posted = (calls: ReturnType<typeof mockApi>, url: string, method = "POST") =>
  calls.filter((c) => c.method === method && c.url === url).map((c) => JSON.parse(c.body!));

function base(role: Parameters<typeof makeMe>[0], extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": () => ({ status: 200, body: makeMe(role) }),
    ...earnings(),
    "GET /api/devices": () => ({ status: 200, body: [DEVICE] }),
    "GET /api/devices/5/rates": () => ({ status: 200, body: [] }),
    "GET /api/devices/5/maintenance": () => ({ status: 200, body: [] }),
    "GET /api/monitoring": () => ({ status: 200, body: { devices: [device({ device_type: "gpu_rig" })] } }),
    ...extra,
  };
}

describe("device records", () => {
  it("keeps a machine's record out of its window, and an archived one's record among the tools", async () => {
    const archived = { ...DEVICE, id: 8, name: "Rig-Old", status: "archived", archived_at: "2026-12-01T00:00:00Z" };
    const calls = mockApi(base("editor", { "GET /api/devices?include_archived=true": () => ({ status: 200, body: [DEVICE, archived] }),
      "GET /api/devices/8/rates": () => ({ status: 200, body: [] }), "GET /api/devices/8/maintenance": () => ({ status: 200, body: [] }),
      "POST /api/devices/8/restore": () => ({ status: 200, body: { ...archived, status: "active", archived_at: null } }) }));
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    expect(within(drawer).queryByLabelText("سجل Rig-A")).not.toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: "نسخة تسعير جديدة" })).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await expand(TOOLS);
    await userEvent.click(await screen.findByRole("button", { name: "Rig-Old" }));
    const record = await screen.findByLabelText("سجل Rig-Old");
    expect(record).toHaveTextContent("2,475.49");
    await userEvent.click(within(record).getByRole("button", { name: "استعادة" }));
    await waitFor(() => expect(posted(calls, "/api/devices/8/restore")).toHaveLength(1));
  });

  it("offers a viewer no new machine", async () => {
    mockApi(base("viewer"));
    await renderApp("/earnings");
    await screen.findByRole("button", { name: "Rig-A" });
    expect(screen.queryByRole("button", { name: "إضافة جهاز" })).not.toBeInTheDocument();
  });
  it("shows an archived ASIC's record with its cost and no cards", async () => {
    localStorage.setItem("panel-section", "asic");
    const miner = { ...DEVICE, id: 8, name: "Miner-Old", device_type: "asic", status: "archived", archived_at: "2026-12-01T00:00:00Z", total_cost_usd: "1200" };
    mockApi(base("editor", { ...earnings("asic", []), "GET /api/devices?include_archived=true": () => ({ status: 200, body: [miner] }),
      "GET /api/devices/8/rates": () => ({ status: 200, body: [] }), "GET /api/devices/8/maintenance": () => ({ status: 200, body: [] }) }));
    await renderApp("/earnings");
    await expand(TOOLS);
    await userEvent.click(await screen.findByRole("button", { name: "Miner-Old" }));
    const record = await screen.findByLabelText("سجل Miner-Old");
    expect(record).toHaveTextContent("التكلفة");
    expect(record).not.toHaveTextContent(/كرت|كروت/);
  });
});

describe("the machine window on the earnings page", () => {
  const gpuNow = (temp: string, power: string) => ({ index: 0, name: "NVIDIA GeForce RTX 3090", temp_c: temp, memory_temp_c: null, fan_percent: "50", utilization_percent: "90", power_w: power, memory_used_mb: null, memory_total_mb: null });
  const MON = { devices: [
    device({ id: 1, name: "Rig-A", device_type: "gpu_rig", agent_configured: true, telemetry_at: "2026-11-26T09:59:00Z", telemetry_fresh: true, state: "rented", online: true, gpus: [gpuNow("63", "300")], cards: ["RTX 3090"] }),
    device({ id: 2, name: "Rig-B", device_type: "gpu_rig", agent_configured: true, telemetry_at: "2026-11-26T09:59:00Z", telemetry_fresh: true, state: "running", online: true, gpus: [gpuNow("70", "250")] }),
    device({ id: 3, name: "Rig-C", device_type: "gpu_rig", agent_configured: true, telemetry_at: "2026-11-20T09:59:00Z", telemetry_fresh: false, gpus: [] }),
    device({ id: 9, name: "Miner-1", device_type: "asic" }),
  ] };
  const HOME = {
    today: null, yesterday: null, as_of: "2026-11-26T10:00:00Z", series: [], daily: [], period_totals: {},
    month: { revenue: "0", rental: "0", mining: "0", electricity: "0", kwh: "0", net: "0" },
    power: { cards: [], watts_now: "0", kwh_today: "0", cost_today: "0" },
    expected_day: "4.30", machine_modes: { 1: "rented", 2: "mining", 3: "idle" }, machine_per_day: { 1: "3.10", 2: "1.20" },
    sources: { rental_usd: "0", mining_usd: "0", items: [] }, note: "revenue_split_equally",
  };
  const ALERTS = [
    { id: 1, kind: "device_offline", severity: "critical", device_id: 3, message: "Rig-C offline", triggered_at: "2026-11-26T08:00:00Z", last_seen_at: "2026-11-26T08:00:00Z", acknowledged_at: null, resolved_at: null },
    { id: 2, kind: "temperature_high", severity: "warning", device_id: 2, message: "Rig-B 86°C", triggered_at: "2026-11-26T08:00:00Z", last_seen_at: "2026-11-26T08:00:00Z", acknowledged_at: "2026-11-26T09:00:00Z", resolved_at: null },
  ];
  const routes = (role: "viewer" | "admin" = "viewer") => ({
    ...me(role), ...status({ clore_key_set: true }), "GET /api/monitoring": ok(MON), "GET /api/alerts": ok(ALERTS), "GET /api/alert-rules": ok([]),
    "GET /api/dashboard/home?kind=gpu&days=30": ok(HOME),
    ...earnings("gpu", [machine({ key: "device:1", device_id: 1, name: "Rig-A", per_hour: "0.13" }), machine({ key: "device:2", device_id: 2, name: "Rig-B", per_hour: "0.875" }),
      machine({ key: "device:3", device_id: 3, name: "Rig-C", per_hour: "0.958" })]),
    ...earnings("asic", [machine({ key: "device:9", device_id: 9, name: "Miner-1", source: "mining", coin: "btc", state: "mining" })]),
  });

  it("shows no hashrate-estimate label, even if an older server still sends one", async () => {
    mockApi({ ...routes(), "GET /api/dashboard/home?kind=gpu&days=30": ok({ ...HOME, expected_day: "45.10",
      machine_modes: { 1: "rented", 2: "mining", 3: "mining" }, machine_per_day: { 1: "3.10", 2: "21.00", 3: "23.00" },
      machine_per_day_estimate: ["2", "3"], expected_day_estimate: true,
      machine_per_day_estimate_source: { 2: { source: "reference", model: "3080", site: "Kryptex" }, 3: { source: "measured" } } }) });
    await renderApp("/earnings");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    await within(table).findByRole("button", { name: "Rig-C" });
    // Nothing is estimated from a hashrate any more (round 5): no source words, no «تقديري» for it.
    expect(within(table).queryByText(/الهاش|تقديري/)).not.toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "أرقام الأرباح" })).queryByText(/تقديري/)).not.toBeInTheDocument();
    const drawer = await openMachine("Rig-C");
    await waitFor(() => expect(plain(within(drawer).getByText(/23\.00/).textContent)).toBe("$23.00"));
    expect(within(drawer).queryByText(/تقديري/)).not.toBeInTheDocument();
  });

  it("opens a machine's window from the keyboard, with only the sections that apply", async () => {
    mockApi({ ...routes("admin"), "GET /api/monitoring/2/history?hours=24": ok({ points: [] }), "GET /api/mining/summary": ok({ accounts: [{
      id: 1, label: "XMR xmr1", coin: "XMR", status: "ok", last_error: null, last_success_at: null, balance: null, balance_at: null, rewards: [], payouts: [],
      workers: [{ name: "rigb", state: "running", hashrate: "1000000000000", unit: "H/s", device_id: 2 }],
    }] }) });
    await renderApp("/earnings");
    const name = await screen.findByRole("button", { name: "Rig-B" });
    name.focus();
    await userEvent.keyboard("{Enter}");
    const drawer = await screen.findByRole("dialog", { name: "Rig-B" });
    expect(within(drawer).getByRole("heading", { name: "القراءات" })).toBeInTheDocument();
    expect(await within(drawer).findByRole("heading", { name: "التعدين" })).toBeInTheDocument();
    expect(within(drawer).getByText("rigb")).toBeInTheDocument();
    expect(within(drawer).queryByRole("region", { name: "التأجير الجاري" })).not.toBeInTheDocument(); // not rented
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("leads with what the machine does now and earns a day, its cards and its last reading, and offers only a new code", async () => {
    const calls = mockApi({ ...routes("admin"), "GET /api/monitoring/1/history?hours=24": ok({ points: [] }),
      "GET /api/mining/summary": ok({ accounts: [{ id: 1, label: "XMR", coin: "XMR", status: "ok", last_error: null, last_success_at: null,
        balance: null, balance_at: null, rewards: [], payouts: [], workers: [{ name: "riga", state: "running", hashrate: "1", unit: "H/s", device_id: 1 }] }] }),
      "GET /api/rentals": ok({ rentals: [{ ...rental, device_id: 1, status: "active", ended_at: null, evidence: "manual" }], wallets: [], wallets_at: null }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Rig-A");
    const band = drawer.querySelector(".mw-summary") as HTMLElement;
    const summary = (name: string) => plain(within(band).getByText(name).closest("div")!.textContent);
    await waitFor(() => expect(summary("يجلب في اليوم")).toContain("$3.10"));
    expect(summary("الآن")).toContain("مؤجّر");
    expect(summary("الكرت")).toContain("RTX 3090");
    expect(summary("آخر قراءة")).not.toContain("—");
    expect(await within(drawer).findByRole("region", { name: "التأجير الجاري" })).toBeInTheDocument();
    expect(await within(drawer).findByRole("heading", { name: "التعدين" })).toBeInTheDocument();
    const readings = within(drawer).getByRole("region", { name: "القراءات" });
    expect(within(readings).getByText("63°C")).toBeInTheDocument();
    expect(within(readings).getByText("مؤجَّر")).toBeInTheDocument(); // the agent's state, beside the heading
    // «الإجراءات» and all under it left the window: an admin sees only «رمز جديد», the machine's connection.
    expect(within(drawer).getByRole("button", { name: "رمز جديد" })).toBeInTheDocument();
    expect(within(drawer).queryByRole("heading", { name: "الإجراءات" })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole("heading", { name: "سجل الجهاز" })).not.toBeInTheDocument();
    for (const name of ["إيقاف التعدين", "تغيير عنوان المحفظة", "نقل إلى مشروع", "إضافة كرت", "صيانة", "نسخة تسعير جديدة",
      "إنهاء التأجير", "تجديد رمز الوكيل", "إنشاء رمز الوكيل", "أمر جديد", "تغيير"]) {
      expect(within(drawer).queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(calls.some((c) => c.url.startsWith("/api/devices") || c.url.startsWith("/api/project"))).toBe(false);
    // Archiving is offered and asks once before it acts (the owner, 2026-12-20).
    await userEvent.click(within(drawer).getByRole("button", { name: "أرشفة" }));
    expect(within(drawer).getByText(/أرشفة Rig-A؟/)).toBeInTheDocument();
  });

  it("shows an ASIC's machines with its address, and nothing of cards or Clore rental", async () => {
    localStorage.setItem("panel-section", "asic");
    const reading = { id: 1, device_id: 9, name: "Miner-1", ip: "192.168.1.50", ok: true, error: null, hashrate: "1", temp_c: null, power_w: null, fans_rpm: [], accepted: null, rejected: null, stale: null, pool: null, uptime_seconds: null, read_at: null, coin: null, address: null, balance: null, balance_usd: null, balance_at: null };
    mockApi({ ...routes("admin"), "GET /api/dashboard/home?kind=asic&days=30": ok({ ...HOME, machine_modes: { 9: "mining" }, machine_per_day: { 9: "2.80" }, expected_day: "2.80" }),
      // An old record may still list a "card" on an ASIC: the window never shows it.
      "GET /api/monitoring": ok({ devices: [...MON.devices.slice(0, 3), device({ id: 9, name: "Miner-1", device_type: "asic", cards: ["Hash board"] })] }),
      "GET /api/machines": ok({ machines: [reading] }),
      "GET /api/rentals": ok({ rentals: [{ ...rental, device_id: 9, status: "active", ended_at: null }], wallets: [], wallets_at: null }) });
    await renderApp("/earnings");
    const drawer = await openMachine("Miner-1");
    await waitFor(() => expect(plain(drawer.textContent)).toContain("$2.80"));
    expect(screen.queryByText(/لم يُضبط مفتاح Clore/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: RENTALS, hidden: true })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "إضافة جهاز بأمر واحد", hidden: true })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole("region", { name: "التأجير الجاري" })).not.toBeInTheDocument();
    const band = drawer.querySelector(".mw-summary") as HTMLElement;
    expect(await within(band).findByText("192.168.1.50")).toBeInTheDocument();
    expect(within(band).getByRole("button", { name: "تعديل عنوان IP" })).toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: "رمز جديد" })).not.toBeInTheDocument();
    expect(band).not.toHaveTextContent(/كرت|كروت|Hash board/);
  });

  it.each(["/devices", "/mining", "/rentals", "/monitoring", "/reports", "/electricity"])("sends the old address %s here", async (old) => {
    mockApi(routes());
    await renderApp(old);
    expect(await screen.findByRole("heading", { level: 1, name: "الأرباح والأجهزة" })).toBeInTheDocument();
  });
});
