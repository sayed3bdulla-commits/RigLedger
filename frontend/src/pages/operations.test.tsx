import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { makeMe, mockApi, renderApp, type Handler } from "../test/utils";

const MODELS = [{ id: 20, manufacturer: "NVIDIA", series: "GeForce RTX 40", model_name: "RTX 4090", architecture: "Ada Lovelace",
  vram_gb: 24, memory_type: "GDDR6X", reference_power_w: 450, release_year: 2022, spec_source: "NVIDIA reference",
  spec_as_of: "2026-10-29", is_builtin: true, notes: null }];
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
    "GET /api/devices": () => ({ status: 200, body: [DEVICE] }),
    "GET /api/gpu-models": () => ({ status: 200, body: MODELS }),
    "GET /api/devices/5/rates": () => ({ status: 200, body: [] }),
    "GET /api/devices/5/maintenance": () => ({ status: 200, body: [] }),
    ...extra,
  };
}

async function pick(label: string, option: string, root: HTMLElement = document.body) {
  await userEvent.click(within(root).getByLabelText(label, { selector: "input" }));
  // jsdom never finishes Mantine's open transition, so options stay aria-hidden there.
  await userEvent.click(await screen.findByRole("option", { name: option, hidden: true }));
}

describe("electricity & expenses", () => {
  it("warns when no tariff exists and requires a device for device-only expenses", async () => {
    const calls = mockApi(base("editor", {
      "GET /api/tariffs": () => ({ status: 200, body: [] }),
      ...Object.fromEntries([...Array(12)].map((_, i) => {
        const m = String(i + 1).padStart(2, "0");
        return [`GET /api/expenses?from=2026-${m}-01&to=2026-${m}-${new Date(Date.UTC(2026, i + 1, 0)).getUTCDate()}`, () => ({ status: 200, body: [] })];
      })),
    }));
    await renderApp("/settings?tab=electricity");
    expect(await screen.findByText(/لم تُحدد تعرفة بعد/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "إضافة مصروف" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("الوصف"), "مروحة");
    await userEvent.type(within(dialog).getByLabelText("المبلغ (USD)"), "12.50");
    await pick("طريقة التوزيع", "جهاز واحد", dialog);
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("هذا الحقل مطلوب.");
    expect(posted(calls, "/api/expenses")).toHaveLength(0);
  });
});

describe("settings & account", () => {
  it("shows current settings and saves a new version with a reason", async () => {
    const calls = mockApi(base("admin", {
      "GET /api/settings": () => ({ status: 200, body: { timezone: "Asia/Bahrain", loss_policy: "allocate", display_currency: "USD" } }),
      "GET /api/settings/history": () => ({ status: 200, body: [] }),
      "GET /api/fx-rates": () => ({ status: 200, body: [] }),
      "GET /api/users": () => ({ status: 200, body: [makeMe("admin").user] }),
      "PUT /api/settings/loss_policy": () => ({ status: 200, body: {} }),
    }));
    await renderApp("/settings?tab=general");
    const table = await screen.findByRole("table", { name: "الإعدادات العامة" });
    const row = (await within(table).findByText("توزيع الخسارة على الشركاء")).closest("tr")!;
    await userEvent.click(within(row).getByRole("button", { name: /^تغيير: / }));
    const dialog = await screen.findByRole("dialog");
    await pick("القيمة", "ترحيل الخسارة للأرباح القادمة", dialog);
    await userEvent.type(within(dialog).getByLabelText("السبب"), "اتفاق الشركاء");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(posted(calls, "/api/settings/loss_policy", "PUT")).toEqual([{ value: "carry_forward", reason: "اتفاق الشركاء" }]));
  });

  it("shows the last action and undoes it, then the one before it", async () => {
    const step = (id: number, who: string, amount: string) => ({ id, action: "create", entity_type: "partner_transaction", entity_id: String(id),
      what: "create partner_transaction", supported: true, detail: { amount_usd: amount, day: "2026-11-29", text: null, who } });
    const first = { key: "req-2", at: "2026-11-29T10:00:00Z", user: "owner", steps: [step(5, "سارة", "10.00"), step(6, "سارة", "10.00")], supported: true, refused: null };
    const before = { key: "req-1", at: "2026-11-28T10:00:00Z", user: "owner", steps: [{ ...step(3, "", "4.00"), entity_type: "expense", what: "create expense", detail: { amount_usd: "4.00", day: "2026-11-28", text: "مروحة" } }], supported: true, refused: null };
    let undone = false;
    const calls = mockApi(base("admin", {
      "GET /api/settings": () => ({ status: 200, body: { timezone: "Asia/Bahrain" } }),
      "GET /api/settings/history": () => ({ status: 200, body: [] }),
      "GET /api/fx-rates": () => ({ status: 200, body: [] }),
      "GET /api/users": () => ({ status: 200, body: [makeMe("admin").user] }),
      "GET /api/undo/last": () => ({ status: 200, body: { last: undone ? before : first } }),
      "POST /api/undo": () => { undone = true; return { status: 200, body: { undone: first, last: before } }; },
    }));
    await renderApp("/settings?tab=general");
    const panel = await screen.findByRole("region", { name: "التراجع عن آخر عملية" });
    await waitFor(() => expect(panel).toHaveTextContent("دفعة أو سحب لشريك: سارة"));
    expect(within(panel).getAllByRole("listitem")).toHaveLength(1); // one press over two projects is one line
    await userEvent.click(within(panel).getByRole("button", { name: "تراجع" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "تراجع" }));
    await waitFor(() => expect(posted(calls, "/api/undo", "POST")).toEqual([{ key: "req-2" }]));
    await waitFor(() => expect(screen.getByRole("region", { name: "التراجع عن آخر عملية" })).toHaveTextContent("مصروف جديد"));
  });

  it("lets any user change their own password from the user menu", async () => {
    const calls = mockApi(base("viewer", { "POST /api/auth/change-password": () => ({ status: 204 }) }));
    await renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "قائمة الحساب: Test viewer" }));
    await userEvent.click(await screen.findByText("تغيير كلمة المرور"));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/^كلمة المرور الحالية/), "Old-Password-1");
    await userEvent.type(within(dialog).getByLabelText(/^كلمة المرور الجديدة/), "New-Password-22");
    await userEvent.type(within(dialog).getByLabelText(/^أعد كتابة كلمة المرور الجديدة/), "New-Password-22");
    await userEvent.click(within(dialog).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(posted(calls, "/api/auth/change-password")).toEqual([
      { current_password: "Old-Password-1", new_password: "New-Password-22" },
    ]));
  });
});
