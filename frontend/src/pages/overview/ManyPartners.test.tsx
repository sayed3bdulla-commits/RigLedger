import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { MonthlyDues, Statement } from "../../api/partners";
import { mockApi, renderApp } from "../../test/utils";
import { dues, ok, pageRoutes, project, projects, statement } from "./fixtures";

// The panel is open source (the owner, round 3): nothing on the overview may assume two partners.
// Every part that lists partners is drawn here with one, two and seven of them.
const NAMES = ["أحمد", "سارة", "علي", "منى", "خالد", "ريم", "يوسف"];
const named = (count: number) => NAMES.slice(0, count).map((name, i) => ({ id: i + 1, name }));

/** The month's statement with `count` partners, each with the same figures and an equal share. */
function statementOf(count: number): Statement {
  const base = statement();
  const template = base.partners[0];
  const percent = String(100 / count);
  return statement({
    partners: named(count).map(({ id, name }) => ({ ...template, id, name })),
    projects: [{ ...base.projects[0], partners: named(count).map(({ id, name }) => ({ id, name, percent, contributed_usd: "1000" })) }],
  });
}

/** November ended open for every one of `count` partners; December runs. */
function duesOf(count: number): MonthlyDues {
  const base = dues();
  const [running, ended] = base.months;
  return dues({
    months: [
      { ...running, partners: named(count).map(({ id, name }) => ({ ...running.partners[0], id, name })) },
      { ...ended, partners: named(count).map(({ id, name }) => ({ ...ended.partners[1], id, name })) },
    ],
  });
}

/** One project paid for by `count` partners, partner n putting in n × $1,000. */
const projectsOf = (count: number) =>
  projects([project(7, "RTX 3090", named(count).map(({ id, name }) => [id, name, String(id * 1000)] as [number, string, string]))]);

const routes = (count: number) => pageRoutes("partner_manager", {
  "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statementOf(count)),
  "GET /api/dues?kind=gpu": ok(duesOf(count)),
  "GET /api/projects?kind=gpu": ok(projectsOf(count)),
});

afterEach(() => localStorage.clear());

describe.each([1, 2, 7])("overview with %i partner(s)", (count) => {
  const names = NAMES.slice(0, count);

  it("draws each partner's part of the capital in a colour of its own", async () => {
    mockApi(routes(count));
    await renderApp("/");
    const box = await screen.findByRole("region", { name: "رأس المال" });
    const strip = await within(box).findByRole("img", { name: /^حصص الشركاء: / });
    const parts = [...strip.querySelectorAll("span")];
    expect(parts).toHaveLength(count);
    const colours = parts.map((p) => p.style.getPropertyValue("--part"));
    expect(new Set(colours).size).toBe(count);
    for (const name of names) expect(strip.getAttribute("aria-label")).toContain(name);
    const list = within(box).getByRole("list", { name: "حصة كل شريك" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(count);
  });

  it("gives every partner a row in the table, with their unpaid month to pay and its invoice", async () => {
    mockApi(routes(count));
    await renderApp("/");
    const table = await screen.findByRole("table", { name: "الشركاء" });
    const rows = within(table).getAllByRole("rowgroup")[1];
    expect(within(rows).getAllByRole("row")).toHaveLength(count);
    for (const name of names) {
      const open = await within(table).findByRole("list", { name: `أشهر ${name} التي لم تُدفع` });
      expect(within(open).getByRole("button", { name: `دفع مستحق ${name} عن شهر نوفمبر 2026` })).toBeInTheDocument();
      expect(within(open).getByRole("button", { name: `فاتورة ${name} لشهر نوفمبر 2026` })).toBeInTheDocument();
    }
  });

  it("lists every partner's line in the month list", async () => {
    mockApi(routes(count));
    await renderApp("/");
    await screen.findByRole("table", { name: "الشركاء" });
    await userEvent.click(screen.getByRole("button", { name: "سجل الأشهر" }));
    const dialog = await screen.findByRole("dialog", { name: "سجل الأشهر" });
    const november = await within(dialog).findByRole("list", { name: "الشركاء في شهر نوفمبر 2026" });
    expect(within(november).getAllByRole("listitem")).toHaveLength(count);
  });

  it("edits a project with every partner's amount, and adds two new partners to it", async () => {
    const calls = mockApi({ ...routes(count), "PUT /api/projects/7": ok(projectsOf(count)) });
    await renderApp("/");
    const box = await screen.findByRole("region", { name: "رأس المال" });
    await within(box).findByRole("list", { name: "المشاريع" });
    await userEvent.click(within(box).getByRole("button", { name: "خيارات RTX 3090" }));
    await userEvent.click(within(await screen.findByRole("menu", { hidden: true })).getByRole("menuitem", { name: "تعديل", hidden: true }));
    const form = await screen.findByRole("dialog", { name: "تعديل المشروع" });
    names.forEach((name, i) => expect(within(form).getByLabelText(`مبلغ ${name}`)).toHaveValue(String((i + 1) * 1000)));
    for (const [name, amount] of [["جديد 1", "10"], ["جديد 2", "20"]]) {
      await userEvent.click(within(form).getByRole("button", { name: "+ شريك" }));
      await userEvent.type(within(form).getAllByRole("combobox", { name: "اسم الشريك" }).at(-1)!, name);
      await userEvent.type(within(form).getAllByLabelText("المبلغ بالدولار").at(-1)!, amount);
    }
    await userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/projects/7")).toBe(true));
    const body = JSON.parse(calls.find((c) => c.method === "PUT" && c.url === "/api/projects/7")!.body!);
    expect(body.partners).toHaveLength(count + 2);
    expect(body.partners.slice(count)).toEqual([{ name: "جديد 1", amount_usd: "10" }, { name: "جديد 2", amount_usd: "20" }]);
  });
});

it("keeps a colour of its own for every partner past the palette's eight (none folds into grey)", async () => {
  const twelve = Array.from({ length: 12 }, (_, i) => [i + 1, `شريك ${i + 1}`, "1000"] as [number, string, string]);
  mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu": ok(projects([project(7, "RTX 3090", twelve)])) }));
  await renderApp("/");
  const strip = await within(await screen.findByRole("region", { name: "رأس المال" })).findByRole("img", { name: /^حصص الشركاء: / });
  const colours = [...strip.querySelectorAll("span")].map((p) => p.style.getPropertyValue("--part"));
  expect(colours).toHaveLength(12);
  expect(new Set(colours).size).toBe(12);
  expect(colours).not.toContain("#6b7389"); // the dark scheme's grey of «the rest»
});
