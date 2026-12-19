import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { earningsUrl, type EarningsData } from "../../api/earnings";
import { formatDay } from "../../lib/format";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { cellDate, cellOf } from "./Consistency";
import { normalizePick, parsePick } from "./MachinePicker";
import { sortMachines } from "./MachinesPanel";
import { chartRows, COMBINED, visibleTotal } from "./PerformanceChart";
import i18n from "../../i18n";
import { applyPanelSettings, localCurrency } from "../../lib/panel";
import { tariffText } from "./ElectricityCard";
import { exportHref } from "./shared";
import { deviceNow, earningsBody, GPU_MACHINES, machine } from "./testData";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
// Figures are wrapped in Unicode LTR isolates (format.ts); compare what a person reads.
const plain = (text: string | null | undefined) => (text ?? "").replace(/[⁦-⁩]/g, "").trim();
const MON = [deviceNow({ id: 5, name: "Rig-A" }), deviceNow({ id: 6, name: "Rig-B" }), deviceNow({ id: 7, name: "Rig 3060" })];

function routes(role: Parameters<typeof makeMe>[0] = "viewer", extra: Record<string, Handler> = {}) {
  return {
    "GET /api/auth/me": ok(makeMe(role)),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/monitoring": ok({ devices: MON }),
    "GET /api/alerts": ok([]),
    "GET /api/alert-rules": ok([]),
    "GET /api/earnings?kind=gpu&range=30": ok(earningsBody()),
    "GET /api/dashboard/home?kind=gpu&days=30": ok(HOME_VIEW),
    "GET /api/dashboard/home?kind=asic&days=30": ok(HOME_VIEW),
    ...extra,
  };
}
/** The home view the machine window reads its day rate and modes from. */
const HOME_VIEW = { machine_per_day: {}, machine_modes: {} };

const total = () => screen.getByRole("group", { name: "الإجمالي الظاهر" });
const chart = () => screen.getByRole("region", { name: "أداء الأجهزة" });
/** The machines the chart's legend names. */
const legend = () => within(within(chart()).getByRole("list", { name: "أداء الأجهزة" })).getAllByRole("listitem").map((li) => li.textContent);
async function loaded() {
  await waitFor(() => expect(plain(total().textContent)).toContain("$23.00"));
}
/** Ticks or unticks a machine (or «كل الأجهزة») in the choice at the top (Mantine keeps the popover
 *  aria-hidden in jsdom). */
async function pickMachine(name: string) {
  await userEvent.click(screen.getByRole("button", { name: /^الأجهزة: / }));
  const list = await screen.findByRole("list", { name: "الأجهزة", hidden: true });
  await userEvent.click(within(list).getByRole("checkbox", { name, hidden: true }));
  await userEvent.keyboard("{Escape}");
}
const kpi = (name: string) => plain(within(screen.getByRole("region", { name: "أرقام الأرباح" })).getByRole("group", { name }).textContent);
/** What the server says for Rig-B alone: its own figures in every part, the bill still the side's. */
function onlyB(): EarningsData {
  const base = earningsBody();
  return earningsBody({
    kpis: { ...base.kpis, d30: "40.00", lifetime: "300.00" },
    series: [{ key: "card:B", name: "RTX 3080 · Rig-B", index: 0, source: "mining" }],
    daily: base.daily.map((d) => ({ day: d.day, gross: { "card:B": d.gross["card:B"] }, net: { "card:B": d.net["card:B"] } })),
    totals: { gross: { "card:B": "5.00000000" }, net: { "card:B": "3.10000000" } },
    projections: { ...base.projections, current: { ...base.projections.current, d30: { gross: "60.00", net: "50.00" } } },
    consistency: { ...base.consistency, best: { day: "2026-12-16", net: "1.20000000" }, earning_days: 3, recorded_days: 3 },
    machines: [GPU_MACHINES[1]],
    electricity: { month_kwh: "150", month_cost: "15.00", bill_due: "12.40", side_wide: true, tariff_usd_per_kwh: "0.10000000" },
  });
}
/** Opens the export menu: each file's name and address. */
async function files() {
  await userEvent.click(screen.getByRole("button", { name: "تصدير" }));
  const items = await screen.findAllByRole("menuitem", { hidden: true });
  const found = items.map((a) => [a.textContent, a.getAttribute("href")]);
  await userEvent.keyboard("{Escape}");
  return found;
}

afterEach(() => { localStorage.clear(); });

describe("earnings page", () => {
  it("leads with six figures, before electricity and the net after it", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    expect(await screen.findByRole("heading", { level: 1, name: "الأرباح والأجهزة" })).toBeInTheDocument();
    const strip = screen.getByRole("region", { name: "أرقام الأرباح" });
    const card = (name: string) => plain(within(strip).getByRole("group", { name }).textContent);
    await waitFor(() => expect(card("الآن / ساعة")).toContain("$0.380"));
    expect(card("الآن / ساعة")).toContain("≈ $9.12 في اليوم");
    expect(card("24 ساعة")).toContain("$7.50");
    expect(card("7 أيام")).toContain("$45.00");
    expect(card("7 أيام")).toContain("$6.43 في اليوم");
    expect(card("30 يومًا")).toContain("$180.00");
    expect(card("منذ البداية")).toContain("$1,250.50");
    expect(card("متوسط الصافي / يوم")).toContain("$4.10");
    expect(card("متوسط الصافي / يوم")).toContain("بعد الكهرباء، منذ البداية");
    expect(within(strip).getAllByRole("group")).toHaveLength(6);
  });

  it("exports the shown days of the chosen period and side as CSV, Excel or PDF", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    await loaded();
    const file = (format: string) => `/api/reports/daily/export?from=2026-11-18&to=2026-12-17&kind=gpu&format=${format}&lang=ar`;
    expect(await files()).toEqual([["CSV", file("csv")], ["Excel", file("xlsx")], ["PDF", file("pdf")]]);
    // Before a period's days arrive, the report's own preset stands in; 90 days and a year wait.
    expect(exportHref("7", "asic", undefined, "en", "csv")).toBe("/api/reports/daily/export?preset=last_7_days&kind=asic&format=csv&lang=en");
    expect(exportHref("all", "gpu", undefined, "ar", "pdf")).toContain("preset=all&kind=gpu");
    expect(exportHref("90", "gpu", earningsBody(), "ar", "csv")).toBeUndefined(); // the 30 days' data is not the 90's
  });

  it("asks the server for the chosen period, and every chart and the export follow it", async () => {
    const ninety = earningsBody({ range: 90, from: "2026-09-19", totals: { gross: { "card:A": "60", "card:B": "20", "device:7": "10" }, net: { "card:A": "50", "card:B": "15", "device:7": "5" } } });
    const all = earningsBody({ range: "all", from: "2026-10-01", totals: { gross: { "card:A": "100", "card:B": "0", "device:7": "0" }, net: { "card:A": "80", "card:B": "0", "device:7": "0" } } });
    const calls = mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=90": ok(ninety), "GET /api/earnings?kind=gpu&range=all": ok(all) }));
    await renderApp("/earnings");
    await loaded();
    const range = within(chart()).getByRole("radiogroup", { name: "الفترة" });
    expect(within(range).getAllByRole("radio").map((r) => r.textContent)).toEqual(["7 أيام", "30 يومًا", "90 يومًا", "سنة", "الكل"]);
    expect(within(range).getByRole("radio", { name: "30 يومًا" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(within(range).getByRole("radio", { name: "90 يومًا" }));
    await waitFor(() => expect(plain(total().textContent)).toContain("$90.00"));
    expect(calls.some((c) => c.url === "/api/earnings?kind=gpu&range=90")).toBe(true);
    expect((await files())[0][1]).toContain("from=2026-09-19&to=2026-12-17&kind=gpu");
    await userEvent.click(within(range).getByRole("radio", { name: "الكل" }));
    await waitFor(() => expect(plain(total().textContent)).toContain("$100.00"));
    expect(calls.some((c) => c.url === "/api/earnings?kind=gpu&range=all")).toBe(true);
    expect((await files())[0][1]).toContain("from=2026-10-01&to=2026-12-17");
  });

  it("draws a line per machine in its colour, and one choice at the top asks for some machines only, for every part", async () => {
    const calls = mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30&devices=card:B": ok(onlyB()) }));
    await renderApp("/earnings");
    await loaded();
    expect(legend()).toEqual(["RTX 3090 · Rig-A", "RTX 3080 · Rig-B", "Rig 3060"]);
    expect(screen.getByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    await pickMachine("RTX 3080 · Rig-B");
    expect(await screen.findByRole("button", { name: "الأجهزة: RTX 3080 · Rig-B" })).toBeInTheDocument();
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$40.00"));
    expect(calls.some((c) => c.url === "/api/earnings?kind=gpu&range=30&devices=card:B")).toBe(true);
    expect(kpi("منذ البداية")).toContain("$300.00");
    expect(legend()).toEqual(["RTX 3080 · Rig-B"]);
    expect(plain(total().textContent)).toContain("$5.00");
    const proj = screen.getByRole("region", { name: "توقعات الصافي" });
    expect(plain(within(proj).getByRole("group", { name: "30 يومًا" }).textContent)).toContain("$50.00");
    expect(plain(screen.getByRole("region", { name: "انتظام الأرباح · 30 يومًا" }).textContent)).toContain("أفضل يوم$1.20");
    // The table lists the picked machine only: no machine of the others, not even one with no figures.
    const table = screen.getByRole("table", { name: "أجهزتك" });
    expect(within(table).getAllByRole("row").slice(1).map((r) => within(r).getByRole("button").textContent)).toEqual(["RTX 3080 · Rig-B"]);
    const elec = plain(screen.getByRole("region", { name: "الكهرباء منذ أول الشهر" }).textContent);
    expect(elec).toContain("150.0 KWH");
    expect(elec).toContain("باقي الفاتورة (القسم كله)$12.40");
    // Nothing on the page says «for all machines» any more: the choice above says it once.
    expect(screen.queryByText(/لكل الأجهزة/)).not.toBeInTheDocument();

    // The chip takes it out again: back to all.
    const chips = screen.getByRole("list", { name: "الأجهزة المختارة" });
    expect(within(chips).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["RTX 3080 · Rig-B"]);
    await userEvent.click(within(chips).getByRole("button", { name: "إزالة RTX 3080 · Rig-B" }));
    expect(await screen.findByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$180.00"));
    expect(screen.queryByRole("list", { name: "الأجهزة المختارة" })).not.toBeInTheDocument();
  });

  it("adds machines one by one, and goes back to all when every one or none is picked", async () => {
    const two = earningsBody({ kpis: { ...earningsBody().kpis, d30: "160.00" } });
    const calls = mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30&devices=card:B": ok(onlyB()),
      "GET /api/earnings?kind=gpu&range=30&devices=card:A,card:B": ok(two) }));
    await renderApp("/earnings");
    await loaded();
    await pickMachine("RTX 3080 · Rig-B");
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$40.00"));
    await pickMachine("RTX 3090 · Rig-A"); // in the side's order, whatever order they were picked in
    expect(await screen.findByRole("button", { name: "الأجهزة: 2 من 3 أجهزة" })).toBeInTheDocument();
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$160.00"));
    expect(calls.some((c) => c.url === "/api/earnings?kind=gpu&range=30&devices=card:A,card:B")).toBe(true);
    await pickMachine("Rig 3060"); // all three: the same as all
    expect(await screen.findByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$180.00"));
    expect(calls.some((c) => c.url.includes("devices=card:A,card:B,device:7"))).toBe(false);
    await pickMachine("RTX 3080 · Rig-B");
    await screen.findByRole("button", { name: "الأجهزة: RTX 3080 · Rig-B" });
    await pickMachine("RTX 3080 · Rig-B"); // the last one unticked: all again
    expect(await screen.findByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    await pickMachine("RTX 3080 · Rig-B");
    await screen.findByRole("button", { name: "الأجهزة: RTX 3080 · Rig-B" });
    await userEvent.click(screen.getByRole("button", { name: "عرض الكل" }));
    expect(await screen.findByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    // Pure rules: picking every machine is all; keys the side doesn't have are dropped.
    expect(normalizePick(["b", "a"], [{ key: "a" }, { key: "b" }, { key: "c" }])).toEqual(["a", "b"]);
    expect(normalizePick(["a", "b", "c"], [{ key: "a" }, { key: "b" }, { key: "c" }])).toEqual([]);
    expect(normalizePick(["z"], [{ key: "a" }])).toEqual([]);
    expect(parsePick(" card:A, ,device:7")).toEqual(["card:A", "device:7"]);
    expect(parsePick(null)).toEqual([]);
    expect(earningsUrl("gpu", "30", [])).toBe("/api/earnings?kind=gpu&range=30");
    expect(earningsUrl("asic", "all", ["device:9", "device:10"])).toBe("/api/earnings?kind=asic&range=all&devices=device:9,device:10");
  });

  it("keeps the choice in the address: opened with it, it asks for those machines; unknown ones are dropped", async () => {
    const calls = mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30&devices=card:B": ok(onlyB()) }));
    const view = await renderApp("/earnings?devices=card:B,card:Z");
    expect(await screen.findByRole("button", { name: "الأجهزة: RTX 3080 · Rig-B" })).toBeInTheDocument();
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$40.00"));
    expect(calls.some((c) => c.url.includes("card:Z"))).toBe(false);
    view.unmount();

    const again = mockApi(routes());
    await renderApp("/earnings?devices=card:Z"); // nothing of this side: all
    await loaded();
    expect(screen.getByRole("button", { name: "الأجهزة: كل الأجهزة (3)" })).toBeInTheDocument();
    expect(again.some((c) => c.url.includes("devices="))).toBe(false);
  });

  it("says when a picked machine is gone, and offers all again", async () => {
    mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30&devices=card:B": () => ({ status: 422, body: { detail: "unknown_device" } }) }));
    await renderApp("/earnings?devices=card:B");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("أحد الأجهزة المختارة لم يعد موجودًا.");
    await userEvent.click(within(alert).getByRole("button", { name: "عرض الكل" }));
    await loaded();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
  it("gives the same colour to a machine in the filter, the chart's legend and the table", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    await loaded();
    const swatch = (el: HTMLElement) => (el.querySelector(".gp-swatch, .earn-dot") as HTMLElement).style.background;
    const inLegend = within(chart()).getByText("RTX 3080 · Rig-B").closest("li")!;
    const inTable = within(screen.getByRole("table", { name: "أجهزتك" })).getByRole("button", { name: "RTX 3080 · Rig-B" }).closest("th")!;
    await userEvent.click(screen.getByRole("button", { name: /^الأجهزة: / }));
    const inPicker = within(await screen.findByRole("list", { name: "الأجهزة", hidden: true })).getByText("RTX 3080 · Rig-B").closest("li")!;
    expect(swatch(inLegend)).toBeTruthy();
    expect(swatch(inTable)).toBe(swatch(inLegend));
    expect(swatch(inPicker)).toBe(swatch(inLegend));
  });

  it("turns the lines and the total to after electricity", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    await loaded();
    expect(screen.getByRole("radio", { name: "قبل الكهرباء" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("radio", { name: "بعد الكهرباء" }));
    expect(plain(total().textContent)).toContain("$16.40");
  });

  it("combines the shown machines into one line that adds them up each day", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    await loaded();
    await userEvent.click(screen.getByRole("radio", { name: "مجمّع" }));
    expect(legend()).toEqual(["مجموع 3 أجهزة"]);
    expect(plain(total().textContent)).toContain("$23.00");

    const daily = earningsBody().daily;
    expect(chartRows(daily, ["card:A", "device:7"], "net", "combined").map((r) => r.values[COMBINED])).toEqual([3.5, 5, 4.8]);
    expect(chartRows(daily, ["card:B"], "gross", "split").map((r) => r.values)).toEqual([{ "card:B": 2 }, { "card:B": 2 }, { "card:B": 1 }]);
    // A day a series has no figure counts as nothing; the total adds the server's totals of the shown series.
    expect(chartRows([{ day: "2026-12-18", gross: {}, net: {} }], ["card:A"], "gross", "combined")[0].values[COMBINED]).toBe(0);
    expect(visibleTotal(earningsBody(), ["card:A", "device:7"], "net")).toBe("13.30000000");
  });

  it("keeps the shared costs out of the chart before electricity, and takes them off after it", async () => {
    const base = earningsBody();
    const pool = "-0.50";
    mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({
      series: [...base.series, { key: "pool", name: "pool", index: 3, source: "none" }],
      daily: base.daily.map((d) => ({ ...d, gross: { ...d.gross, pool: "0" }, net: { ...d.net, pool } })),
      totals: { gross: { ...base.totals.gross, pool: "0" }, net: { ...base.totals.net, pool: "-1.50" } },
    })) }));
    await renderApp("/earnings");
    await loaded();
    expect(legend()).toEqual(["RTX 3090 · Rig-A", "RTX 3080 · Rig-B", "Rig 3060"]);
    await userEvent.click(screen.getByRole("radio", { name: "بعد الكهرباء" }));
    expect(legend()).toEqual(["RTX 3090 · Rig-A", "RTX 3080 · Rig-B", "Rig 3060", "مصاريف مشتركة"]);
    expect(plain(total().textContent)).toContain("$14.90"); // 16.40 less 1.50
    await userEvent.click(screen.getByRole("radio", { name: "مجمّع" }));
    expect(legend()).toEqual(["مجموع 3 أجهزة"]); // they are no machine
    // Nor something to pick at the top.
    await userEvent.click(screen.getByRole("button", { name: /^الأجهزة: / }));
    const list = await screen.findByRole("list", { name: "الأجهزة", hidden: true });
    expect(within(list).getAllByRole("checkbox", { hidden: true }).map((c) => c.closest("label, .mantine-Checkbox-root")?.textContent))
      .toEqual(["كل الأجهزة", "RTX 3090 · Rig-A", "RTX 3080 · Rig-B", "Rig 3060"]);
  });

  it("marks the rate of a machine on Salad as an estimate, and the rate of all with it", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    const rate = (name: string) => within(table).getByRole("button", { name }).closest("tr")!.querySelectorAll("td")[2] as HTMLElement;
    expect(plain(rate("Rig 3060").textContent)).toContain("$0.080");
    expect(within(rate("Rig 3060")).getByText("تقديري")).toBeInTheDocument();
    expect(plain(rate("RTX 3090 · Rig-A").textContent)).toBe("$0.250"); // a rental's price is no estimate
    const strip = within(screen.getByRole("region", { name: "أرقام الأرباح" }));
    expect(within(strip.getByRole("group", { name: "الآن / ساعة" })).getByText("تقديري")).toBeInTheDocument();
    expect(within(strip.getByRole("group", { name: "24 ساعة" })).queryByText("تقديري")).not.toBeInTheDocument();
  });

  it("says when the period has nothing", async () => {
    mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=7": ok(earningsBody({ range: 7, series: [], daily: [], machines: [] })) }));
    await renderApp("/earnings");
    await loaded();
    await userEvent.click(screen.getByRole("radio", { name: "7 أيام" }));
    expect(await within(chart()).findByText("لا أرباح مسجلة في هذه الفترة.")).toBeInTheDocument();
    expect(plain(total().textContent)).toContain("—");
  });
  it("draws the last 30 days as wide cells: the date on top, the net under it, today outlined", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    const panel = await screen.findByRole("region", { name: "انتظام الأرباح · 30 يومًا" });
    const grid = await within(panel).findByRole("group", { name: "صافي كل يوم من آخر 30 يومًا" });
    const cells = within(grid).getAllByRole("button");
    expect(cells).toHaveLength(30);
    const cell = (day: string) => cells.find((c) => c.getAttribute("aria-label")?.startsWith(formatDay(day, "ar")))!;
    expect(plain(cell("2026-12-16").textContent)).toBe("16 ديس$6.20");
    expect(plain(cell("2026-12-16").getAttribute("aria-label"))).toBe(`${formatDay("2026-12-16", "ar")}: $6.20`);
    expect(cell("2026-12-16")).toHaveAttribute("data-best");
    expect(cell("2026-12-16")).toHaveAttribute("data-level", "4");
    expect(cell("2026-12-10")).toHaveAttribute("data-level", "2"); // $2.00 of $6.20
    expect(cell("2026-12-01")).toHaveAttribute("data-kind", "loss");
    expect(plain(cell("2026-12-01").textContent)).toBe("1 ديس-$0.75");
    expect(cell("2026-12-02")).toHaveAttribute("data-kind", "zero");
    expect(cell("2026-11-18")).toHaveAttribute("data-kind", "none");
    expect(plain(cell("2026-11-18").textContent)).toBe("18 نوف—");
    expect(cell("2026-11-18")).toHaveAttribute("aria-label", `${formatDay("2026-11-18", "ar")}: لا سجل`);
    expect(cell("2026-11-18")).toHaveAttribute("title", cell("2026-11-18").getAttribute("aria-label"));
    // Today, the last cell, is outlined and says so.
    expect(cells[29]).toHaveAttribute("data-today");
    expect(cells[29]).toHaveAttribute("aria-current", "date");
    expect(plain(cells[29].getAttribute("aria-label"))).toBe(`${formatDay("2026-12-17", "ar")}: $5.20 · اليوم`);
    expect(cells.filter((c) => c.hasAttribute("data-today"))).toHaveLength(1);
    const facts = plain(panel.textContent);
    expect(facts).toContain("أفضل يوم$6.20");
    expect(facts).toContain("متوسط اليوم المسجل$2.50");
    expect(facts).toContain("أيام بربح23 / 25");
    // One tab stop (today), the arrows move by day and by row of ten.
    expect(cells.filter((c) => c.tabIndex === 0)).toEqual([cells[29]]);
    cells[29].focus();
    await userEvent.keyboard("{ArrowUp}");
    expect(cells[19]).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}"); // Arabic reads right to left: left is the next day
    expect(cells[20]).toHaveFocus();
    await userEvent.keyboard("{Home}");
    expect(cells[0]).toHaveFocus();

    expect(cellOf("3", 6, 1)).toEqual({ kind: "gain", level: 2 });
    expect(cellOf("0.001", 6, 1)).toEqual({ kind: "zero", level: 0 });
    expect(cellOf(null, 6, 1)).toEqual({ kind: "none", level: 0 });
  });
  it("writes each cell's date the way the reader's language does, and an empty day as a dash", async () => {
    const days = earningsBody().consistency.days.map((d) => (d.day === "2026-12-10" ? { ...d, net: "2.00000000", state: "empty" as const } : d));
    mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({ consistency: { ...earningsBody().consistency, days } })) }));
    await renderApp("/earnings", "en");
    const grid = await screen.findByRole("group", { name: "Net of each of the last 30 days" });
    const cells = within(grid).getAllByRole("button");
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    // In the order of the panel's English locale (day first in en-GB), like every other date it shows.
    const date = (day: string) => cellDate(day, months, "en");
    expect(plain(cells[0].textContent)).toBe(`${date("2026-11-18")}—`);
    expect(plain(cells[13].textContent)).toBe(`${date("2026-12-01")}-$0.75`);
    expect(plain(cells[28].textContent)).toBe(`${date("2026-12-16")}$6.20`);
    expect(cells[29]).toHaveAccessibleName(/· Today$/);
    // The server's «empty» wins over any figure it still sends.
    expect(cells[22]).toHaveAttribute("data-kind", "none");
    expect(plain(cells[22].textContent)).toBe(`${date("2026-12-10")}—`);
    expect(cellDate("2027-01-05", months, "en", "en-GB")).toBe("5 Jan");
    expect(cellDate("2027-01-05", months, "en", "en-US")).toBe("Jan 5");
    expect(cellDate("2027-01-05", ["ينا"], "ar")).toBe("5 ينا");
  });
  it("opens a day's detail from its cell", async () => {
    const detail = { day: "2026-12-16", expenses: [], allocations: [],
      devices: [{ device_id: 5, device_name: "Rig-A", rental_revenue_actual: "5", mining_revenue_actual: "0", mining_revenue_unconfirmed: "0",
        mining_revenue_estimate: "0", electricity_cost: "1", other_expenses: "0", energy_kwh_measured: "10", energy_kwh_estimated: "0", net_profit_actual: "4", inputs: {} }],
      by_project: [{ partner_id: 1, project_id: 1, project: "مشروع 1", percent: "60.000000", net_usd: "2.40000000" }] };
    mockApi(routes("viewer", { "GET /api/reports/day/2026-12-16?kind=gpu": ok(detail),
      "GET /api/partners": ok([{ id: 1, code: "P1", name: "أحمد", notes: null, is_active: true }]) }));
    await renderApp("/earnings");
    const grid = await screen.findByRole("group", { name: "صافي كل يوم من آخر 30 يومًا" });
    await userEvent.click(within(grid).getAllByRole("button")[4]); // no row that day: nothing opens
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(within(grid).getAllByRole("button")[28]);
    const dialog = await screen.findByRole("dialog", { name: /2026-12-16/ });
    expect(await within(dialog).findByRole("table", { name: "نتيجة كل جهاز" })).toHaveTextContent("Rig-A");
    expect(await within(dialog).findByText("أحمد")).toBeInTheDocument();
  });

  it("opens any day of the chart's period from the keyboard too", async () => {
    mockApi(routes("viewer", { "GET /api/reports/day/2026-12-16?kind=gpu": ok({ day: "2026-12-16", expenses: [], allocations: [], devices: [], by_project: [] }),
      "GET /api/partners": ok([]) }));
    await renderApp("/earnings");
    const picker = await screen.findByRole("form", { name: "افتح اليوم" });
    const open = within(picker).getByRole("button", { name: "افتح اليوم" });
    expect(open).toBeDisabled();
    await userEvent.type(within(picker).getByLabelText("اليوم"), "2026-12-16");
    await userEvent.click(open);
    expect(await screen.findByRole("dialog", { name: /2026-12-16/ })).toBeInTheDocument();
  });

  it("shows the tariff in the unit typed in Settings, with the dollars beside it", () => {
    const before = localCurrency();
    try {
      applyPanelSettings({ local_currency: { code: "BHD", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", decimals: 3,
        subunit_en: "fils", subunit_ar: "فلس", subunit_factor: 1000, is_usd: false, rate: { usd_per_unit: "2.65957" } } });
      expect(plain(tariffText(i18n.t.bind(i18n), "0.04255312", "ar"))).toBe("التعرفة 16 فلس / KWH ($0.04255312)");
    } finally {
      applyPanelSettings({ local_currency: { ...before, rate: before.rate } });
    }
    expect(plain(tariffText(i18n.t.bind(i18n), "0.1", "ar"))).toBe("التعرفة $0.1 لكل KWH");
  });

  it("projects the net at the current pace, or at the recent days' average", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    const panel = await screen.findByRole("region", { name: "توقعات الصافي" });
    const cell = (name: string) => plain(within(panel).getByRole("group", { name }).textContent);
    await waitFor(() => expect(cell("30 يومًا")).toContain("$192.00"));
    expect(cell("30 يومًا")).toContain("قبل الكهرباء $273.60");
    expect(cell("سنة")).toContain("$2,336.00");
    expect(within(panel).getAllByRole("group").map((g) => g.firstChild?.textContent)).toEqual(["24 ساعة", "7 أيام", "30 يومًا", "سنة"]);
    await userEvent.click(within(panel).getByRole("radio", { name: "متوسط آخر الأيام" }));
    expect(cell("30 يومًا")).toContain("$165.00");
    expect(cell("24 ساعة")).toContain("قبل الكهرباء $7.60");
    expect(within(panel).getByText("متوسط آخر 5 أيام مكتملة.")).toBeInTheDocument();
  });

  it("lists every machine with its source, state and figures, sorts by net or name, and opens its window", async () => {
    mockApi(routes());
    await renderApp("/earnings");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    const names = () => within(table).getAllByRole("row").slice(1).map((r) => within(r).getByRole("button").textContent);
    const row = (name: string) => within(table).getByRole("button", { name }).closest("tr")!;
    expect(names()).toEqual(["RTX 3090 · Rig-A", "RTX 3080 · Rig-B", "Rig 3060"]);
    expect(row("RTX 3090 · Rig-A")).toHaveTextContent("Clore");
    expect(row("RTX 3090 · Rig-A")).toHaveTextContent("مؤجّر");
    expect(plain(row("RTX 3090 · Rig-A").textContent)).toContain("$21.64216.4 KWH");
    expect(row("RTX 3090 · Rig-A")).toHaveTextContent("97.5%");
    expect(row("RTX 3080 · Rig-B")).toHaveTextContent("تعدين XMR");
    expect(row("Rig 3060")).toHaveTextContent("على Salad");
    expect(plain(row("Rig 3060").textContent)).toContain("-$6.00");
    expect(row("Rig 3060").querySelector(".earn-net")).toHaveAttribute("data-negative");

    const net = within(table).getByRole("button", { name: "الصافي، 30 يومًا" });
    await userEvent.click(net);
    expect(net.closest("th")).toHaveAttribute("aria-sort", "descending");
    expect(names()).toEqual(["RTX 3080 · Rig-B", "RTX 3090 · Rig-A", "Rig 3060"]);
    await userEvent.click(net);
    expect(names()).toEqual(["Rig 3060", "RTX 3090 · Rig-A", "RTX 3080 · Rig-B"]);
    await userEvent.click(within(table).getByRole("button", { name: "الجهاز" }));
    expect(within(table).getByRole("button", { name: "الجهاز" }).closest("th")).toHaveAttribute("aria-sort", "ascending");
    expect(net.closest("th")).toHaveAttribute("aria-sort", "none");
    expect(names()).toEqual(["Rig 3060", "RTX 3080 · Rig-B", "RTX 3090 · Rig-A"]);

    await userEvent.click(row("RTX 3080 · Rig-B").querySelectorAll("td")[3]); // anywhere on the row
    expect(await screen.findByRole("dialog", { name: "Rig-B" })).toBeInTheDocument();
    expect(sortMachines(GPU_MACHINES, null, "ar")).toBe(GPU_MACHINES);
  });

  it("keeps a machine with no figures yet at the end, so its window opens too", async () => {
    mockApi(routes("viewer", { "GET /api/monitoring": ok({ devices: [...MON, deviceNow({ id: 9, name: "Rig-New" })] }) }));
    await renderApp("/earnings");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(5));
    const last = within(table).getAllByRole("row")[4];
    expect(last).toHaveTextContent("Rig-New");
    expect(last).toHaveTextContent("بانتظار أول قراءة");
    await userEvent.click(within(last).getByRole("button", { name: "Rig-New" }));
    expect(await screen.findByRole("dialog", { name: "Rig-New" })).toBeInTheDocument();
  });

  it("says why when the earnings can't be read, and still lists the machines", async () => {
    mockApi(routes("viewer", { "GET /api/earnings?kind=gpu&range=30": () => ({ status: 500, body: { detail: "boom" } }) }));
    await renderApp("/earnings");
    expect(await screen.findByRole("alert")).toHaveTextContent("500");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(4));
    expect(plain(within(screen.getByRole("region", { name: "أرقام الأرباح" })).getByRole("group", { name: "30 يومًا" }).textContent)).toContain("—");
  });

  it("says so when the readings or the day rates can't be loaded, instead of dropping them silently", async () => {
    mockApi(routes("viewer", {
      "GET /api/monitoring": () => ({ status: 500, body: { detail: "boom" } }),
      "GET /api/dashboard/home?kind=gpu&days=30": () => ({ status: 500, body: { detail: "boom" } }),
    }));
    await renderApp("/earnings");
    expect(await screen.findByText(/تعذّر تحميل قراءات الأجهزة والتنبيهات/)).toBeInTheDocument();
    expect(await screen.findByText("تعذّر تحميل المعدل اليومي للأجهزة.")).toBeInTheDocument();
  });

  it("says when there is no machine at all", async () => {
    mockApi(routes("viewer", { "GET /api/monitoring": ok({ devices: [] }),
      "GET /api/earnings?kind=gpu&range=30": ok(earningsBody({ series: [], daily: [], machines: [], consistency: { days: [], best: null, average: null, earning_days: 0, recorded_days: 0 } })) }));
    await renderApp("/earnings");
    expect(await screen.findByText("لا أجهزة بعد.")).toBeInTheDocument();
    expect(within(chart()).getByText("لا أرباح مسجلة في هذه الفترة.")).toBeInTheDocument();
    expect(plain(screen.getByRole("region", { name: "انتظام الأرباح · 30 يومًا" }).textContent)).toContain("أفضل يوم—");
  });

  it("sums up this month's electricity, and offers the bill only to who may enter one", async () => {
    mockApi(routes());
    const view = await renderApp("/earnings");
    const card = await screen.findByRole("region", { name: "الكهرباء منذ أول الشهر" });
    await waitFor(() => expect(plain(card.textContent)).toContain("412.5 KWH"));
    expect(plain(card.textContent)).toContain("$41.25");
    expect(plain(card.textContent)).toContain("باقي الفاتورة$12.40");
    expect(plain(card.textContent)).toContain("التعرفة $0.1 لكل KWH");
    expect(within(card).queryByRole("button", { name: "إدخال فاتورة" })).not.toBeInTheDocument();
    view.unmount();

    mockApi(routes("partner_manager", { "GET /api/electricity/overview?kind=gpu&days=30": ok({ bill: [], bill_due_usd: "0", bills: [] }) }));
    await renderApp("/earnings");
    await userEvent.click(await screen.findByRole("button", { name: "إدخال فاتورة" }));
    const dialog = await screen.findByRole("dialog", { name: "فاتورة الكهرباء" });
    expect(await within(dialog).findByText(/فاتورة الكهرباء لكل مشروع/)).toBeInTheDocument();
  });

  it("shows open alerts under the figures, and keeps the alert rules among the tools when there are none", async () => {
    const alert = { id: 3, kind: "temperature_high", severity: "warning", device_id: 5, message: "Rig-A GPU 0: 91°C", triggered_at: "2026-12-17T08:00:00Z",
      last_seen_at: "2026-12-17T08:00:00Z", acknowledged_at: null, resolved_at: null };
    mockApi(routes("viewer", { "GET /api/alerts": ok([alert]) }));
    const view = await renderApp("/earnings");
    const panel = await screen.findByRole("region", { name: "التنبيهات" });
    expect(within(panel).getByText("Rig-A GPU 0: 91°C")).toBeInTheDocument();
    view.unmount();

    mockApi(routes());
    await renderApp("/earnings");
    await loaded();
    expect(screen.queryByRole("region", { name: "التنبيهات" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "أدوات" }));
    expect(await screen.findByRole("region", { name: "التنبيهات" })).toHaveTextContent("لا توجد تنبيهات");
  });

  it("puts only the tools at the bottom, folded: no mining accounts, no Clore records, no manual rental", async () => {
    const calls = mockApi(routes("admin"));
    await renderApp("/earnings");
    const more = await screen.findByRole("region", { name: "سجلات وأدوات" });
    const parts = within(more).getAllByRole("button").map((b) => b.textContent);
    expect(parts).toEqual(["أدوات"]); // the owner (round 3): the rest repeated the figures above
    for (const b of within(more).getAllByRole("button")) expect(b).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(within(more).getByRole("button", { name: "أدوات" }));
    expect(await within(more).findByRole("button", { name: "استيراد أرباح CSV" })).toBeInTheDocument();
    expect(within(more).queryByRole("button", { name: "إضافة تأجير يدويًا" })).not.toBeInTheDocument();
    // Nothing on the page reads the removed records any more.
    expect(calls.some((c) => c.url.startsWith("/api/devices/rental-tab") || c.url.startsWith("/api/wallets")
      || c.url.startsWith("/api/mining/earnings"))).toBe(false);
    // One way to add a machine: the old form and the one-command dialog are gone (round 5).
    expect(screen.getAllByRole("button", { name: /إضافة جهاز/ })).toHaveLength(1);
  });

  it("shows the ASIC side's machines with its coin, and none of the Clore parts", async () => {
    localStorage.setItem("panel-section", "asic");
    const asic: EarningsData = earningsBody({ kind: "asic",
      series: [{ key: "device:9", name: "Miner-1", index: 0, source: "mining" }],
      daily: [{ day: "2026-12-17", gross: { "device:9": "2.8" }, net: { "device:9": "1.1" } }],
      totals: { gross: { "device:9": "2.80" }, net: { "device:9": "1.10" } },
      machines: [machine({ key: "device:9", device_id: 9, name: "Miner-1", source: "mining", coin: "btc", state: "mining", d30: "84" })] });
    const calls = mockApi(routes("admin", { "GET /api/earnings?kind=asic&range=30": ok(asic),
      "GET /api/monitoring": ok({ devices: [...MON, deviceNow({ id: 9, name: "Miner-1", device_type: "asic" })] }) }));
    await renderApp("/earnings");
    const table = await screen.findByRole("table", { name: "أجهزتك" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2)); // the GPU rigs are the other side's
    expect(within(table).getByRole("button", { name: "Miner-1" }).closest("tr")).toHaveTextContent("تعدين BTC");
    expect(calls.some((c) => c.url === "/api/earnings?kind=asic&range=30")).toBe(true);
    expect(calls.some((c) => c.url.startsWith("/api/earnings?kind=gpu"))).toBe(false);
    expect((await files())[0][1]).toContain("kind=asic");
    expect(screen.queryByRole("button", { name: "إضافة جهاز بأمر واحد" })).not.toBeInTheDocument();
    const more = screen.getByRole("region", { name: "سجلات وأدوات" });
    expect(within(more).getAllByRole("button").map((b) => b.textContent)).toEqual(["مبيعات العملات", "أدوات"]);
    expect(screen.queryByText(/لم يُضبط مفتاح Clore/)).not.toBeInTheDocument();
  });

  it("follows the side switch with its own figures, and drops the other side's machines", async () => {
    const asic = earningsBody({ kind: "asic", series: [], daily: [], machines: [], kpis: { ...earningsBody().kpis, d30: "84.00" } });
    const calls = mockApi(routes("viewer", { "GET /api/earnings?kind=asic&range=30": ok(asic),
      "GET /api/earnings?kind=gpu&range=30&devices=card:B": ok(onlyB()) }));
    await renderApp("/earnings?devices=card:B");
    await waitFor(() => expect(kpi("30 يومًا")).toContain("$40.00"));
    await userEvent.click(screen.getByRole("radio", { name: "أجهزة ASIC" }));
    const strip = screen.getByRole("region", { name: "أرقام الأرباح" });
    await waitFor(() => expect(plain(within(strip).getByRole("group", { name: "30 يومًا" }).textContent)).toContain("$84.00"));
    // The other side's machines are no choice here: the whole side, asked without them.
    expect(calls.some((c) => c.url.startsWith("/api/earnings?kind=asic") && c.url.includes("devices="))).toBe(false);
    await userEvent.click(screen.getByRole("radio", { name: "كروت الشاشة" }));
    await waitFor(() => expect(plain(within(strip).getByRole("group", { name: "30 يومًا" }).textContent)).toContain("$40.00"));
  });
});
