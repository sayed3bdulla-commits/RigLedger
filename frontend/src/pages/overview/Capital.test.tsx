import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { mockApi, renderApp, type Handler } from "../../test/utils";
import { ok, pageRoutes, project, projects } from "./fixtures";

const panel = () => screen.findByRole("region", { name: "رأس المال" });
const clean = (s: string | null) => (s ?? "").replace(/[\u2066-\u2069]/g, "");
type Call = { method: string; url: string; body?: string | null };
const sent = (calls: Call[], method: string, url: string) => calls.find((c) => c.method === method && c.url === url);

const FIRST = project(7, "RTX 3090", [[1, "أحمد", "6000"], [2, "سارة", "4000"]], {
  device_ids: [5], rigs: [{ id: 5, name: "Rig-A", state: "rented" }] as never,
});
const SECOND = project(8, "كرت 2", [[1, "أحمد", "2000"]], { has_history: false });
const two = () => projects([FIRST, SECOND], {
  assignable: [{ kind: "device", id: 5, name: "Rig-A", project_id: 7 }, { kind: "device", id: 6, name: "Rig-B", project_id: null }] as never,
});

/** The projects request, answering with `after` once anything was written. */
function changing(after: unknown) {
  let written = false;
  return {
    list: (() => ({ status: 200, body: written ? after : two() })) as Handler,
    write: (body: unknown, status = 200): Handler => () => { written = status < 300; return { status, body }; },
  };
}
const menu = async (name: string) => {
  await userEvent.click(within(await panel()).getByRole("button", { name: `خيارات ${name}` }));
  // jsdom has no layout, so Mantine takes the menu's button as scrolled away and hides the menu.
  return screen.findByRole("menu", { hidden: true });
};

afterEach(() => localStorage.clear());

describe("overview: the capital and its projects", () => {
  it("gives the total, each partner's share across the projects, and each project's part", async () => {
    mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu": ok(two()) }));
    await renderApp("/");
    const box = await panel();
    expect(await within(box).findByText("المنفق على كل المشاريع")).toBeInTheDocument();
    expect(box).toHaveTextContent("$12,000.00");
    expect(within(box).getByRole("img", { name: /حصص الشركاء: أحمد 66\.7%.*سارة 33\.3%/ })).toBeInTheDocument();
    const list = within(within(box).getByRole("list", { name: "المشاريع" })).getAllByRole("listitem").map((li) => clean(li.textContent));
    expect(list[0]).toMatch(/RTX 3090.*\$10,000\.00.*83\.3%/);
    expect(list[1]).toMatch(/كرت 2.*\$2,000\.00.*16\.7%/);
    // a viewer changes nothing here
    expect(within(box).queryByRole("button", { name: "إضافة مشروع" })).not.toBeInTheDocument();
    expect(within(box).queryByRole("button", { name: /^خيارات/ })).not.toBeInTheDocument();
  });

  it("adds a project with each partner's amount, a new partner and its machines, then lists it", async () => {
    const third = project(9, "كرت 3", [[1, "أحمد", "500"], [3, "علي", "250.5"]]);
    const state = changing(projects([FIRST, SECOND, third]));
    const calls = mockApi(pageRoutes("partner_manager", { "GET /api/projects?kind=gpu": state.list, "POST /api/projects": state.write(projects([FIRST, SECOND, third])) }));
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "إضافة مشروع" }));
    const form = await screen.findByRole("dialog", { name: "مشروع جديد" });
    await userEvent.type(within(form).getByLabelText("اسم المشروع"), "كرت 3");
    await userEvent.type(within(form).getByLabelText("مبلغ أحمد"), "500");
    await userEvent.click(within(form).getByRole("button", { name: "+ شريك" }));
    await userEvent.type(within(form).getByRole("combobox", { name: "اسم الشريك" }), "علي");
    await userEvent.type(within(form).getByLabelText("المبلغ بالدولار"), "250.5");
    await userEvent.click(within(form).getByRole("checkbox", { name: "Rig-B" }));
    await userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects")).toBeDefined());
    // Sara was left empty: she isn't in this project
    expect(JSON.parse(sent(calls, "POST", "/api/projects")!.body!)).toEqual({
      name: "كرت 3", partners: [{ partner_id: 1, name: "أحمد", amount_usd: "500" }, { name: "علي", amount_usd: "250.5" }],
      device_ids: [6], card_ids: [], kind: "gpu",
    });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "مشروع جديد" })).not.toBeInTheDocument());
    const list = within(await panel()).getByRole("list", { name: "المشاريع" });
    expect(await within(list).findByText("كرت 3")).toBeInTheDocument();
  });

  it("asks for a name, every partner's name, a valid amount and at least one amount before saving", async () => {
    const calls = mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(two()) }));
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "إضافة مشروع" }));
    const form = await screen.findByRole("dialog", { name: "مشروع جديد" });
    const save = () => userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await save();
    expect(within(form).getByRole("alert")).toHaveTextContent("اكتب اسم المشروع.");
    await userEvent.type(within(form).getByLabelText("اسم المشروع"), "كرت 3");
    await userEvent.click(within(form).getByRole("button", { name: "+ شريك" }));
    await userEvent.type(within(form).getByLabelText("المبلغ بالدولار"), "10");
    await save();
    expect(within(form).getByRole("alert")).toHaveTextContent("اكتب اسم كل شريك.");
    await userEvent.click(within(form).getByRole("button", { name: "حذف السطر" }));
    await userEvent.type(within(form).getByLabelText("مبلغ أحمد"), "abc");
    await save();
    expect(within(form).getByRole("alert")).toHaveTextContent("أدخل مبلغًا غير سالب");
    await userEvent.clear(within(form).getByLabelText("مبلغ أحمد"));
    await userEvent.type(within(form).getByLabelText("مبلغ أحمد"), "0");
    await save();
    expect(within(form).getByRole("alert")).toHaveTextContent("اكتب المبلغ الذي دفعه شريك واحد على الأقل.");
    expect(sent(calls, "POST", "/api/projects")).toBeUndefined();
  });

  it("edits a project in the same window, its amounts and machines filled in", async () => {
    const calls = mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(two()), "PUT /api/projects/7": ok(two()) }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("RTX 3090")).getByRole("menuitem", { name: "تعديل", hidden: true }));
    const form = await screen.findByRole("dialog", { name: "تعديل المشروع" });
    expect(within(form).getByLabelText("اسم المشروع")).toHaveValue("RTX 3090");
    expect(within(form).getByLabelText("مبلغ سارة")).toHaveValue("4000");
    expect(within(form).getByRole("checkbox", { name: "Rig-A" })).toBeChecked();
    await userEvent.clear(within(form).getByLabelText("مبلغ سارة"));
    await userEvent.type(within(form).getByLabelText("مبلغ سارة"), "5000");
    await userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "PUT", "/api/projects/7")).toBeDefined());
    expect(JSON.parse(sent(calls, "PUT", "/api/projects/7")!.body!)).toEqual({
      name: "RTX 3090", partners: [{ partner_id: 1, name: "أحمد", amount_usd: "6000" }, { partner_id: 2, name: "سارة", amount_usd: "5000" }],
      device_ids: [5], card_ids: [], kind: "gpu",
    });
  });

  it("archives a project after saying what it means, and takes it off the list", async () => {
    const state = changing(projects([SECOND]));
    const calls = mockApi(pageRoutes("admin", {
      "GET /api/projects?kind=gpu": state.list, "POST /api/projects/7/archive": state.write({}),
    }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("RTX 3090")).getByRole("menuitem", { name: "أرشفة", hidden: true }));
    const ask = await screen.findByRole("dialog", { name: "أرشفة RTX 3090" });
    expect(ask).toHaveTextContent("تستطيع استرجاعه");
    expect(sent(calls, "POST", "/api/projects/7/archive")).toBeUndefined(); // nothing before the answer
    await userEvent.click(within(ask).getByRole("button", { name: "أرشفة" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects/7/archive")).toBeDefined());
    expect(sent(calls, "DELETE", "/api/projects/7")).toBeUndefined();
    const list = within(await panel()).getByRole("list", { name: "المشاريع" });
    await waitFor(() => expect(within(list).queryByText("RTX 3090")).not.toBeInTheDocument());
  });

  it("lists the archived projects behind a small link, and brings one back", async () => {
    const gone = project(12, "RTX 3080 مباع", [[1, "أحمد", "900"]], { archived_at: "2026-12-10T08:00:00Z" });
    const calls = mockApi(pageRoutes("partner_manager", {
      "GET /api/projects?kind=gpu&archived=1": ok(projects([gone])),
      "POST /api/projects/12/restore": ok({}),
    }));
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "المؤرشفة (1)" }));
    const box = await screen.findByRole("dialog", { name: "المشاريع المؤرشفة" });
    expect(box).toHaveTextContent("RTX 3080 مباع");
    expect(clean(box.textContent)).toContain("$900.00");
    await userEvent.click(within(box).getByRole("button", { name: "استرجاع RTX 3080 مباع" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects/12/restore")).toBeDefined());
    expect(await screen.findByText("رجع المشروع.")).toBeInTheDocument();
  });

  it("shows the archived link to a viewer without the restore button, and no link when none is archived", async () => {
    const gone = project(12, "قديم", [[1, "أحمد", "900"]], { archived_at: "2026-12-10T08:00:00Z" });
    const { unmount } = await (async () => { mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu&archived=1": ok(projects([gone])) })); return renderApp("/"); })();
    await userEvent.click(await within(await panel()).findByRole("button", { name: "المؤرشفة (1)" }));
    const box = await screen.findByRole("dialog", { name: "المشاريع المؤرشفة" });
    expect(within(box).queryByRole("button", { name: /استرجاع/ })).not.toBeInTheDocument();
    unmount();
    mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu&archived=1": ok(projects([])) }));
    await renderApp("/");
    await within(await panel()).findByText("المنفق على كل المشاريع");
    expect(within(await panel()).queryByRole("button", { name: /المؤرشفة/ })).not.toBeInTheDocument();
  });

  it("says in words what is still owed when a project can't be archived yet", async () => {
    mockApi(pageRoutes("admin", {
      "GET /api/projects?kind=gpu": ok(two()),
      "POST /api/projects/7/archive": () => ({ status: 422, body: { detail: "this project still has money owed: partners 72.50, electricity 12.50" } }),
    }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("RTX 3090")).getByRole("menuitem", { name: "أرشفة", hidden: true }));
    const ask = await screen.findByRole("dialog", { name: "أرشفة RTX 3090" });
    await userEvent.click(within(ask).getByRole("button", { name: "أرشفة" }));
    const alert = await within(ask).findByRole("alert");
    expect(alert).toHaveTextContent("لا يُؤرشف المشروع قبل تسوية حساباته");
    expect(clean(alert.textContent)).toContain("أرصدة الشركاء فيه $72.50");
    expect(clean(alert.textContent)).toContain("الكهرباء $12.50");
  });

  it("keeps a project with no money and no machine off the list, where a manager can still bring it up", async () => {
    const empty = project(9, "فارغ", [], { capital_usd: "0" });
    const withMachine = project(10, "بجهاز", [], { capital_usd: "0", device_ids: [5] });
    const withMoney = project(11, "له دخل", [], { capital_usd: "0", all_time: { ...empty.all_time, revenue: "3.5", net: "3.5" } });
    const list = ok(projects([FIRST, empty, withMachine, withMoney]));
    const names = (box: HTMLElement) => within(within(box).getByRole("list", { name: "المشاريع" })).getAllByRole("listitem").map((li) => li.querySelector("b")!.textContent);
    mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu": list }));
    const { unmount } = await renderApp("/");
    await within(await panel()).findByText("المنفق على كل المشاريع");
    expect(names(await panel())).toEqual(["RTX 3090", "بجهاز", "له دخل"]);
    expect(within(await panel()).queryByRole("button", { name: /الفارغة/ })).not.toBeInTheDocument();
    unmount();

    mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": list }));
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "إظهار المشاريع الفارغة (1)" }));
    expect(names(await panel())).toEqual(["RTX 3090", "فارغ", "بجهاز", "له دخل"]);
    expect(within(await panel()).getByRole("button", { name: "خيارات فارغ" })).toBeInTheDocument();
  });

  it("names a machine that is in no project", async () => {
    mockApi(pageRoutes("viewer", {
      "GET /api/projects?kind=gpu": ok(projects([FIRST], { unassigned: [{ kind: "device", id: 9, name: "Rig-B", project_id: null }] })),
    }));
    await renderApp("/");
    expect(await within(await panel()).findByText("خارج أي مشروع: Rig-B. أرباحه لا تدخل في حصص الشركاء.")).toBeInTheDocument();
  });

  it("deletes a project for good after asking and the action password, and says why when the server refuses", async () => {
    let tries = 0;
    const calls = mockApi(pageRoutes("admin", {
      "GET /api/projects?kind=gpu": ok(two()),
      "DELETE /api/projects/8": () => {
        tries += 1;
        return tries === 1
          ? { status: 403, body: { detail: "action_password_required" } }
          : { status: 422, body: { detail: "move its devices to another project first" } };
      },
    }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("كرت 2")).getByRole("menuitem", { name: "حذف نهائي", hidden: true }));
    const ask = await screen.findByRole("dialog", { name: "حذف كرت 2 نهائيًا" });
    expect(ask).toHaveTextContent("لا يمكن التراجع عن الحذف");
    await userEvent.click(within(ask).getByRole("button", { name: "حذف نهائي" }));
    const gate = await screen.findByRole("dialog", { name: "كلمة السر مطلوبة" });
    await userEvent.type(within(gate).getByLabelText("كلمة السر"), "s3cret");
    await userEvent.click(within(gate).getByRole("button", { name: "تنفيذ" }));
    expect(await within(ask).findByRole("alert")).toHaveTextContent("انقل أجهزته إلى مشروع آخر أولًا");
    expect(calls.filter((c) => c.method === "DELETE").at(-1)!.headers["X-Action-Password"]).toBe("s3cret");
  });

  it("says nothing when the action password is cancelled on a delete", async () => {
    mockApi(pageRoutes("admin", {
      "GET /api/projects?kind=gpu": ok(two()),
      "DELETE /api/projects/8": () => ({ status: 403, body: { detail: "action_password_required" } }),
    }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("كرت 2")).getByRole("menuitem", { name: "حذف نهائي", hidden: true }));
    const ask = await screen.findByRole("dialog", { name: "حذف كرت 2 نهائيًا" });
    await userEvent.click(within(ask).getByRole("button", { name: "حذف نهائي" }));
    const gate = await screen.findByRole("dialog", { name: "كلمة السر مطلوبة" });
    await userEvent.click(within(gate).getByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "كلمة السر مطلوبة" })).not.toBeInTheDocument());
    expect(within(ask).queryByRole("alert")).not.toBeInTheDocument();
    expect(ask).not.toHaveTextContent("لم يُنفَّذ شيء");
  });

  it("counts the archived from the list's own archived_count, and reads them only once the link is opened", async () => {
    const gone = project(12, "قديم", [[1, "أحمد", "900"]], { archived_at: "2026-12-10T08:00:00Z", archived_cards: [{ id: 3, name: "RTX 3080 MSI" }] });
    const owing = project(13, "محذوف عليه", [[1, "أحمد", "500"]], { archived_at: "2026-12-11T08:00:00Z", deleted_at: "2026-12-12T08:00:00Z" });
    const calls = mockApi(pageRoutes("partner_manager", {
      "GET /api/projects?kind=gpu": ok(projects([FIRST], { archived_count: 2 })),
      "GET /api/projects?kind=gpu&archived=1": ok({ kind: "gpu", archived: true, projects: [owing, gone] }),
    }));
    await renderApp("/");
    const link = await within(await panel()).findByRole("button", { name: "المؤرشفة (2)" });
    expect(calls.some((c) => c.url.endsWith("archived=1"))).toBe(false);
    await userEvent.click(link);
    const box = await screen.findByRole("dialog", { name: "المشاريع المؤرشفة" });
    const rows = await within(box).findAllByRole("listitem");
    // a deleted one still owing is there, marked, and can't be restored
    expect(rows[0]).toHaveTextContent("محذوف عليه(محذوف)");
    expect(rows[0]).toHaveTextContent("يبقى حتى يُدفع ما عليه");
    expect(within(rows[0]).queryByRole("button")).not.toBeInTheDocument();
    expect(rows[1]).toHaveTextContent("RTX 3080 MSI");
    expect(within(rows[1]).getByRole("button", { name: "استرجاع قديم" })).toBeInTheDocument();
  });

  it("says in words why a restore is refused", async () => {
    const old = project(12, "قديم", [[1, "أحمد", "900"]], { archived_at: "2026-10-10T08:00:00Z" });
    mockApi(pageRoutes("partner_manager", {
      "GET /api/projects?kind=gpu": ok(projects([FIRST], { archived_count: 1 })),
      "GET /api/projects?kind=gpu&archived=1": ok({ kind: "gpu", archived: true, projects: [old] }),
      "POST /api/projects/12/restore": () => ({ status: 409, body: { detail: "project_archived_before" } }),
    }));
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "المؤرشفة (1)" }));
    const box = await screen.findByRole("dialog", { name: "المشاريع المؤرشفة" });
    await userEvent.click(await within(box).findByRole("button", { name: "استرجاع قديم" }));
    expect(await within(box).findByRole("alert")).toHaveTextContent("أُرشف هذا المشروع قبل إضافة الاسترجاع");
  });

  it("says a deleted project that still owes stays marked until paid", async () => {
    mockApi(pageRoutes("admin", {
      "GET /api/projects?kind=gpu": ok(two()),
      "DELETE /api/projects/7": ok({ ...projects([SECOND]), project_id: 7, removed: "marked" }),
    }));
    await renderApp("/");
    await userEvent.click(within(await menuAfterLoad("RTX 3090")).getByRole("menuitem", { name: "حذف نهائي", hidden: true }));
    const ask = await screen.findByRole("dialog", { name: "حذف RTX 3090 نهائيًا" });
    await userEvent.click(within(ask).getByRole("button", { name: "حذف نهائي" }));
    expect(await screen.findByText("حُذف المشروع، ويبقى معلَّمًا (محذوف) حتى يُدفع ما عليه.")).toBeInTheDocument();
  });

  it("marks a deleted project that still owes, with no menu on it", async () => {
    const owing = project(13, "Rig قديم", [[1, "أحمد", "500"]], { deleted_at: "2026-12-15T08:00:00Z" });
    mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(projects([FIRST, owing])) }));
    await renderApp("/");
    const list = await within(await panel()).findByRole("list", { name: "المشاريع" });
    const row = (await within(list).findByText("Rig قديم")).closest("li")!;
    expect(row).toHaveTextContent("(محذوف)");
    expect(within(row).queryByRole("button", { name: /خيارات/ })).not.toBeInTheDocument();
  });

  it("moves a project's machine to another project from a chosen day", async () => {
    const calls = mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(two()), "POST /api/projects/8/move-device": ok(two()) }));
    await renderApp("/");
    const options = await menuAfterLoad("RTX 3090");
    await userEvent.click(within(options).getByRole("menuitem", { name: "نقل جهاز", hidden: true }));
    // one machine and one other project: both already chosen
    const form = await screen.findByRole("dialog", { name: "نقل جهاز من «RTX 3090»" });
    expect(form).toHaveTextContent("ما كسبه قبل ذلك يبقى لمشروع «RTX 3090» ولشركائه.");
    await userEvent.click(within(form).getByRole("button", { name: "انقل الجهاز" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects/8/move-device")).toBeDefined());
    expect(JSON.parse(sent(calls, "POST", "/api/projects/8/move-device")!.body!)).toEqual({ device_id: 5, from_day: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) });
  });

  it("offers no moving for a project without machines", async () => {
    mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(two()) }));
    await renderApp("/");
    const options = within(await menuAfterLoad("كرت 2"));
    expect(options.getByRole("menuitem", { name: "تعديل", hidden: true })).toBeInTheDocument();
    expect(options.queryByRole("menuitem", { name: "نقل جهاز", hidden: true })).not.toBeInTheDocument();
  });

  it("tells a manager which project misses figures, and opens it to fill them in", async () => {
    const lacking = { ...FIRST, incomplete: true, missing: ["contributions", "purchase_price"] as never };
    mockApi(pageRoutes("partner_manager", { "GET /api/projects?kind=gpu": ok(projects([lacking])) }));
    const view = await renderApp("/");
    const warning = await screen.findByRole("region", { name: "مشاريع بياناتها ناقصة" });
    expect(warning).toHaveTextContent(/RTX 3090.*مين دفع كم.*سعر شراء الكرت/);
    await userEvent.click(within(warning).getByRole("button", { name: "أكمل بيانات RTX 3090" }));
    expect(await screen.findByLabelText("اسم المشروع")).toHaveValue("RTX 3090");
    view.unmount();
    mockApi(pageRoutes("viewer", { "GET /api/projects?kind=gpu": ok(projects([lacking])) }));
    await renderApp("/");
    await within(await panel()).findByRole("list", { name: "المشاريع" });
    expect(screen.queryByRole("region", { name: "مشاريع بياناتها ناقصة" })).not.toBeInTheDocument();
  });

  it("says there are no projects yet, inventing no figure, and lets a manager add the first", async () => {
    const calls = mockApi(pageRoutes("admin", { "GET /api/projects?kind=gpu": ok(projects([])), "POST /api/projects": ok(projects([FIRST])) }));
    await renderApp("/");
    const box = await panel();
    expect(await within(box).findByText("لا توجد مشاريع بعد.")).toBeInTheDocument();
    expect(box).not.toHaveTextContent("$");
    await userEvent.click(within(box).getByRole("button", { name: "إضافة مشروع" }));
    const form = await screen.findByRole("dialog", { name: "مشروع جديد" });
    await userEvent.type(within(form).getByLabelText("اسم المشروع"), "RTX 3090");
    await userEvent.type(within(form).getByRole("combobox", { name: "اسم الشريك" }), "أحمد"); // an empty line is ready
    await userEvent.type(within(form).getByLabelText("المبلغ بالدولار"), "6000");
    await userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects")).toBeDefined());
    expect(JSON.parse(sent(calls, "POST", "/api/projects")!.body!)).toMatchObject({ name: "RTX 3090", partners: [{ name: "أحمد", amount_usd: "6000" }] });
  });

  it("saves a new project on the ASIC side when that side is open", async () => {
    localStorage.setItem("panel-section", "asic");
    const calls = mockApi({
      ...pageRoutes("admin"), "GET /api/projects?kind=asic": ok(projects([project(20, "Miner-1", [[1, "أحمد", "900"]])])), "POST /api/projects": ok(projects([])),
    });
    await renderApp("/");
    await userEvent.click(await within(await panel()).findByRole("button", { name: "إضافة مشروع" }));
    const form = await screen.findByRole("dialog", { name: "مشروع جديد" });
    await userEvent.type(within(form).getByLabelText("اسم المشروع"), "Miner-2");
    await userEvent.type(within(form).getByLabelText("مبلغ أحمد"), "100");
    await userEvent.click(within(form).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "POST", "/api/projects")).toBeDefined());
    expect(JSON.parse(sent(calls, "POST", "/api/projects")!.body!).kind).toBe("asic");
  });
});

/** Opens a project's menu once the list is there. */
async function menuAfterLoad(name: string) {
  await within(await panel()).findByRole("list", { name: "المشاريع" });
  return menu(name);
}
