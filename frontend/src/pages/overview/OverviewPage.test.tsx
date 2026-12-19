import { screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";

import { formatDay } from "../../lib/format";
import userEvent from "@testing-library/user-event";
import { mockApi, renderApp } from "../../test/utils";
import { dues, ok, overviewData, pageRoutes, projects, statement } from "./fixtures";

const card = (name: string | RegExp) => screen.findByRole("group", { name });

afterEach(() => localStorage.clear());

describe("overview: the first screen", () => {
  it("answers this month, what is left of the capital and since the start", async () => {
    const calls = mockApi(pageRoutes("viewer"));
    await renderApp("/");
    expect(await screen.findByRole("heading", { level: 1, name: "نظرة عامة" })).toBeInTheDocument();
    const month = await card("صافي هذا الشهر");
    await waitFor(() => expect(month).toHaveTextContent("$1,032.15"));
    expect(month).toHaveTextContent(/الدخل .?\$1,250\.40.? · الكهرباء .?\$180\.25/);
    expect(month).not.toHaveTextContent("لك:"); // not linked to a partner
    const left = await card("باقي لاسترداد رأس المال");
    expect(left).toHaveTextContent("$5,750.00");
    expect(within(left).getByRole("progressbar", { name: "المسترد من رأس المال" })).toHaveAttribute("aria-valuenow", "42.5");
    expect(left).toHaveTextContent(/استُرد 42\.5% من .?\$10,000\.00/);
    expect(left).toHaveTextContent(/≈ 120 يوم/);
    const lifetime = await card("حصلت منذ البداية");
    expect(lifetime).toHaveTextContent("$4,250.00");
    expect(lifetime).toHaveTextContent(`منذ ${formatDay("2026-10-01", "ar")}`);
    expect(calls.some((c) => c.url === "/api/overview?kind=gpu")).toBe(true);
  });

  it("adds «لك» for a user linked to a partner", async () => {
    const linked = overviewData({ me: { partner_id: 1, name: "أحمد" } });
    linked.hero.month.mine = "619.29000000";
    linked.hero.lifetime.mine = "2550.00000000";
    linked.hero.recovery.mine = { capital: "6000", recovered: "2550", remaining: "3450.00000000", recovered_pct: "42.5" };
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(linked) }));
    await renderApp("/");
    await waitFor(async () => expect(await card("صافي هذا الشهر")).toHaveTextContent(/لك: .?\$619\.29/));
    expect(await card("حصلت منذ البداية")).toHaveTextContent(/لك: .?\$2,550\.00/);
    expect(await card("باقي لاسترداد رأس المال")).toHaveTextContent(/باقي لك: .?\$3,450\.00/);
  });

  it("says nothing about days when the pace is unknown, and a loss month in red", async () => {
    const slow = overviewData();
    slow.hero.recovery.days_left = null;
    slow.hero.month.net = "-40.00000000";
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(slow) }));
    await renderApp("/");
    const left = await card("باقي لاسترداد رأس المال");
    await waitFor(() => expect(left).toHaveTextContent("$5,750.00"));
    expect(left).not.toHaveTextContent("≈");
    const month = await card("صافي هذا الشهر");
    expect(month).toHaveTextContent("-$40.00");
    expect(month).toHaveAttribute("data-negative");
  });

  it("says the capital is back once nothing is left, and that none is recorded when there is none", async () => {
    const back = overviewData();
    back.hero.recovery = { ...back.hero.recovery, recovered: "10000", remaining: "0", recovered_pct: "100", days_left: 0 };
    const { unmount } = await (async () => { mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(back) })); return renderApp("/"); })();
    const left = await card("باقي لاسترداد رأس المال");
    await waitFor(() => expect(left).toHaveTextContent("استُرد رأس المال كاملًا"));
    expect(left).not.toHaveTextContent("≈");
    unmount();
    const none = overviewData();
    none.hero.recovery = { ...none.hero.recovery, capital: "0", recovered: "0", remaining: "0", recovered_pct: null, days_left: null };
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(none) }));
    await renderApp("/");
    const empty = await card("باقي لاسترداد رأس المال");
    await waitFor(() => expect(empty).toHaveTextContent("لا رأس مال مسجّل بعد"));
    expect(within(empty).queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("shows the income strip before electricity, and how many machines work", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const rate = await card("المعدل الحالي");
    await waitFor(() => expect(rate).toHaveTextContent(/\$2\.13.?\/ساعة/));
    expect(rate).toHaveTextContent(/الدخل · .?\$51\.00.? في اليوم إذا استمر/);
    expect(await card("آخر 24 ساعة")).toHaveTextContent("$49.80");
    expect(await card("آخر 24 ساعة")).toHaveTextContent("الدخل قبل الكهرباء");
    expect(await card("آخر 7 أيام")).toHaveTextContent("$331.10");
    const machines = await card("الأجهزة تعمل");
    expect(machines).toHaveTextContent("3 / 4");
    expect(machines).toHaveTextContent("متوقف: 1");
  });

  it("says nothing runs when there is no pace", async () => {
    const idle = overviewData();
    idle.kpis = { ...idle.kpis, per_hour: null, per_day: null, online: 0 };
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(idle) }));
    await renderApp("/");
    const rate = await card("المعدل الحالي");
    await waitFor(() => expect(rate).toHaveTextContent("لا شيء يعمل الآن"));
    expect(rate).toHaveTextContent("—");
  });

  it("says the rate is unknown, not that nothing runs, when machines run without one", async () => {
    const unknown = overviewData();
    unknown.kpis = { ...unknown.kpis, per_hour: null, per_day: null, estimate: true };
    unknown.projections = { day: null, month: null, net_day: null, top: null };
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(unknown) }));
    await renderApp("/");
    const rate = await card("المعدل الحالي");
    await waitFor(() => expect(rate).toHaveTextContent("لا سعر معروف للأجهزة العاملة"));
    expect(await card("أفضل جهاز")).toHaveTextContent("لا سعر معروف للأجهزة العاملة");
    expect(screen.queryByText("لا شيء يعمل الآن")).not.toBeInTheDocument();
    expect(screen.queryByText("تقديري")).not.toBeInTheDocument(); // nothing to mark
  });

  it("marks the pace and what it projects as an estimate when the server says so", async () => {
    const marked = ["المعدل الحالي", "المتوقع 24 ساعة", "المتوقع 30 يومًا", "الصافي المتوقع / يوم"];
    const est = overviewData();
    est.kpis.estimate = true;
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(est) }));
    const { unmount } = await renderApp("/");
    await waitFor(async () => expect(await card("المعدل الحالي")).toHaveTextContent("تقديري"));
    for (const name of marked) expect(await card(name)).toHaveTextContent("تقديري");
    expect(await card("أفضل جهاز")).not.toHaveTextContent("تقديري"); // rented: its rate is its rent
    expect(await card("آخر 24 ساعة")).not.toHaveTextContent("تقديري");
    unmount();
    est.projections.top = { key: "card:3", name: "Rig-C", per_day: "18.12" }; // on Salad
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(est) }));
    const second = await renderApp("/");
    await waitFor(async () => expect(await card("أفضل جهاز")).toHaveTextContent("تقديري"));
    second.unmount();
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    await waitFor(async () => expect(await card("المعدل الحالي")).toHaveTextContent("$2.13"));
    for (const name of marked) expect(await card(name)).not.toHaveTextContent("تقديري");
  });

  it("says what belongs to no partner, and gives it a line so the table's net is the card's", async () => {
    const data = overviewData();
    data.hero.month = { ...data.hero.month, net: "517.50000000", unassigned_net: "20.00000000" };
    data.hero.lifetime.unassigned_net = "-3.25000000";
    mockApi(pageRoutes("viewer", {
      "GET /api/overview?kind=gpu": ok(data),
      "GET /api/partners/statement?kind=gpu&preset=all": ok(statement({ month: undefined })),
      "GET /api/partners/statement?kind=gpu&preset=previous_month": ok(statement({ month: { month: "2026-11", running: false, earlier_open_usd: "0" } })),
    }));
    await renderApp("/");
    await waitFor(async () => expect(await card("صافي هذا الشهر")).toHaveTextContent(/غير موزّع على شريك: .?\$20\.00/));
    expect(await card("حصلت منذ البداية")).toHaveTextContent(/غير موزّع على شريك: .?-\$3\.25/);
    const table = await screen.findByRole("table", { name: "الشركاء" });
    const total = () => within(table).getByText("الإجمالي").closest("tr")!;
    expect(within(table).getByText("غير موزّع على شريك").closest("tr")).toHaveTextContent("$20.00");
    expect(total()).toHaveTextContent("$517.50"); // 497.50 of the partners and 20.00 of nobody
    const pick = (name: string) => userEvent.click(within(screen.getByRole("radiogroup", { name: "الفترة" })).getByRole("radio", { name }));
    await pick("منذ البداية");
    await waitFor(() => expect(total()).toHaveTextContent("$494.25"));
    await pick("الشهر الماضي"); // not known for it
    await waitFor(() => expect(within(table).queryByText("غير موزّع على شريك")).not.toBeInTheDocument());
  });

  it("leaves that line out when every cent has a partner", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    await waitFor(async () => expect(await card("صافي هذا الشهر")).toHaveTextContent("$1,032.15"));
    await screen.findByRole("table", { name: "الشركاء" });
    expect(screen.queryByText(/غير موزّع على شريك/)).not.toBeInTheDocument();
  });
});

describe("overview: pulse, machines and projections", () => {
  it("gives the week's income, electricity and net, and the balance held now", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const pulse = await screen.findByRole("region", { name: "آخر 7 أيام" });
    expect(pulse).toHaveTextContent("نبض الأرباح");
    const totals = await within(pulse).findByLabelText("مجموع 7 أيام");
    expect(totals).toHaveTextContent(/الدخل.?\$331\.10/);
    expect(totals).toHaveTextContent(/الكهرباء.?\$41\.00/);
    expect(totals).toHaveTextContent(/الصافي.?\$290\.10/);
    expect(pulse).toHaveTextContent(/الرصيد الحالي.?\$312\.40/);
  });

  it("leaves the balance out when it is unknown", async () => {
    const unknown = overviewData();
    unknown.pulse.balance = { usd: null, parts: [] };
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(unknown) }));
    await renderApp("/");
    const pulse = await screen.findByRole("region", { name: "آخر 7 أيام" });
    await within(pulse).findByLabelText("مجموع 7 أيام");
    expect(pulse).not.toHaveTextContent("الرصيد الحالي");
  });

  it("lists the machines with stopped ones first, each with its source and rate", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const health = await screen.findByRole("region", { name: "الأجهزة الآن" });
    const items = await within(health).findAllByRole("listitem");
    expect(items.map((li) => li.querySelector("b")?.textContent)).toEqual(["Rig-D", "Rig-A", "Rig-B", "Rig-C"]);
    expect(items[0]).toHaveTextContent("متوقف");
    expect(items[0]).toHaveTextContent("—");
    expect(items[1]).toHaveTextContent("Clore");
    expect(items[1]).toHaveTextContent(/\$0\.95.?\/ساعة/);
    expect(items[3]).toHaveTextContent("Salad");
    expect(items[3]).toHaveTextContent(/\$0\.755.?\/ساعة/);
    expect(within(items[1]).getByRole("img", { name: "مؤجّر" })).toBeInTheDocument();
  });

  it("says when there are no machines yet", async () => {
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": ok(overviewData({ fleet: [] })) }));
    await renderApp("/");
    const health = await screen.findByRole("region", { name: "الأجهزة الآن" });
    expect(await within(health).findByText("لا توجد أجهزة بعد")).toBeInTheDocument();
  });

  it("projects the next day and month, the net a day and the best machine", async () => {
    mockApi(pageRoutes("viewer"));
    await renderApp("/");
    const box = await screen.findByRole("region", { name: "التوقعات" });
    await waitFor(() => expect(within(box).getByRole("group", { name: "المتوقع 24 ساعة" })).toHaveTextContent("$51.00"));
    expect(within(box).getByRole("group", { name: "المتوقع 30 يومًا" })).toHaveTextContent("$1,530.00");
    expect(within(box).getByRole("group", { name: "الصافي المتوقع / يوم" })).toHaveTextContent("$45.00");
    expect(within(box).getByRole("group", { name: "الصافي المتوقع / يوم" })).toHaveTextContent("بعد الكهرباء");
    const best = within(box).getByRole("group", { name: "أفضل جهاز" });
    expect(best).toHaveTextContent("Rig-A");
    expect(best).toHaveTextContent(/\$22\.80.? في اليوم/);
  });
});

describe("overview: its stylesheet", () => {
  it("names the shared class it changes, since overview.css loads before styles.css", () => {
    const css = readFileSync("src/pages/overview/overview.css", "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const selectors = [...css.matchAll(/([^{}]+)\{/g)].flatMap((m) => m[1].split(",")).map((s) => s.trim());
    // the elements that carry one of the page's classes beside a kit class with the same property
    for (const bare of [".ov-hero", ".ov-strip", ".ov-missing"]) expect(selectors).not.toContain(bare);
    expect(selectors).toEqual(expect.arrayContaining([".gp-kpis.ov-hero", ".gp-kpis.ov-strip", ".gp-panel.ov-missing"]));
  });
});

describe("overview: loading, errors and the side", () => {
  it("holds the places while loading, and says why a block failed without hiding the others", async () => {
    mockApi(pageRoutes("viewer", { "GET /api/overview?kind=gpu": () => ({ status: 500, body: { detail: "boom" } }) }));
    await renderApp("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("500");
    expect(await card("صافي هذا الشهر")).toHaveTextContent("—");
    // and nothing is claimed about what could not be read
    expect(await screen.findByRole("region", { name: "الأجهزة الآن" })).toHaveTextContent("تعذّر تحميل الأرقام.");
    expect(screen.getByRole("region", { name: "آخر 7 أيام" })).toHaveTextContent("تعذّر تحميل الأرقام.");
    expect(screen.queryByText("لا توجد أجهزة بعد")).not.toBeInTheDocument();
    // the partners table comes from its own request and still shows
    expect(await screen.findByRole("table", { name: "الشركاء" })).toHaveTextContent("أحمد");
  });

  it("asks every block for the ASIC side when it is chosen, and never for the cards'", async () => {
    localStorage.setItem("panel-section", "asic");
    const asic = overviewData({ kind: "asic" });
    asic.hero.month.net = "77.00000000";
    const calls = mockApi({
      ...pageRoutes("viewer"),
      "GET /api/overview?kind=asic": ok(asic),
      "GET /api/partners/statement?kind=asic&preset=this_month": ok(statement()),
      "GET /api/dues?kind=asic": ok(dues({ kind: "asic" })),
      "GET /api/projects?kind=asic": ok(projects()),
    });
    await renderApp("/");
    await waitFor(async () => expect(await card("صافي هذا الشهر")).toHaveTextContent("$77.00"));
    await screen.findByRole("table", { name: "الشركاء" });
    const asked = calls.map((c) => c.url);
    for (const url of ["/api/overview?kind=asic", "/api/partners/statement?kind=asic&preset=this_month", "/api/dues?kind=asic", "/api/projects?kind=asic"]) {
      expect(asked).toContain(url);
    }
    expect(asked.some((u) => /kind=gpu/.test(u) && !u.startsWith("/api/dues/count"))).toBe(false);
  });
});
