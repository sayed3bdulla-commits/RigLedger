import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { InvoiceData } from "../api/partners";
import { makeMe, mockApi, renderApp, type Handler } from "../test/utils";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const NOTE_URL = "GET /api/invoice-notes?kind=gpu&partner_id=1&month=2026-11";
const DUES = {
  kind: "gpu", today: "2026-12-03", running: "2026-12", open_count: 1, open_usd: "21.00",
  months: [{
    month: "2026-11", running: false, from: null, to: "2026-11-30", due_on: "2026-12-01", days_left: -2, total_due_usd: "21.00", total_open_usd: "21.00",
    partners: [{
      id: 1, name: "أحمد", month: "2026-11", net_usd: "0", price_diff_usd: "0", profit_usd: "21.00", lines: [], due_usd: "21.00", paid_usd: "0",
      open_usd: "21.00", status: "open", paid_on: null, payment_id: null, running: false, due_on: "2026-12-01", payments: [],
    }],
    electricity: [],
  }],
};
const DATA = {
  partner: { id: 1, name: "أحمد", code: "P1" }, kind: "gpu", month: "2026-11", month_name: { ar: "نوفمبر 2026", en: "November 2026" },
  from: "2026-11-01", to: "2026-12-01", last: "2026-11-30", issued_on: "2026-12-03", number: null, days: 30,
  status: "open", whole_month: true, paid: null,
  money: { rental_usd: "20.00", mining_usd: "4.00", revenue_usd: "24.00", fees_usd: "1.00", electricity_usd: "2.00", electricity_local: "0.752",
    expenses_usd: "0", net_usd: "21.00", total_usd: "21.00", adjustments: [] },
  electricity: { kwh: "50", project_kwh: "50", cost_usd: "2.00", cost_local: "0.752", tariff_usd_per_kwh: "0.04", tariff_local_per_kwh: "0.015",
    effective_usd_per_kwh: "0.04", effective_local_per_kwh: "0.015", local_usd: "2.659574468" },
  work: { rental_days: "10", mining_days: "2", idle_days: "18", worked_days: "12", elapsed_days: "30", active_days: 12,
    rental_pct: "33.3", mining_pct: "6.7", idle_pct: "60.0" },
  recovery: { capital: "500", recovered: "21", remaining: "479", recovered_pct: "4.2", recent_net: "21", recent_days: 30, avg_daily: "0.7", days_left: null },
  projects: [], expenses: [],
} as unknown as InvoiceData;
const INVOICE_ROUTES: Record<string, Handler> = {
  "GET /api/dues?kind=gpu": ok(DUES),
  "GET /api/invoices?kind=gpu&partner_id=1": ok([]),
  "GET /api/invoices/period?month=2026-11": ok({ month: "2026-11", from: "2026-11-01", to: "2026-12-01" }),
  "GET /api/invoices/preview?kind=gpu&partner_id=1&from=2026-11-01&to=2026-12-01": ok(DATA),
};
const pic = (id: number) => ({ id, width: 1600, height: 1200, bytes: 180_000 });

async function openInvoice() {
  await renderApp("/?dues=all"); // «سجل الأشهر» on the overview
  const months = await screen.findByRole("dialog", { name: "سجل الأشهر" });
  await userEvent.click(await within(months).findByRole("button", { name: "فاتورة أحمد لشهر نوفمبر 2026" }));
  return screen.findByRole("dialog", { name: /فاتورة أحمد/ });
}

afterEach(() => localStorage.clear());

describe("the note and pictures on an invoice", () => {
  it("shows the note under the figures, its pictures small, and opens one big", async () => {
    mockApi({
      ...INVOICE_ROUTES,
      "GET /api/auth/me": ok(makeMe("viewer")),
      [NOTE_URL]: ok({ text: "توقف الكرت 5 أيام للصيانة\nفقلّ العائد", updated_at: "2026-12-03T10:00:00Z", images: [pic(3), pic(4)] }),
    });
    const dialog = await openInvoice();
    const note = await within(dialog).findByRole("region", { name: "ملاحظة ومرفقات" });
    expect(note).toHaveTextContent("توقف الكرت 5 أيام للصيانة");
    expect(within(dialog).queryByRole("button", { name: "إرفاق صورة وملاحظة" })).not.toBeInTheDocument(); // a viewer only reads
    expect(within(note).queryByRole("button", { name: "تعديل الملاحظة والصور" })).not.toBeInTheDocument();
    const first = within(note).getByRole("button", { name: "عرض الصورة 1" });
    expect(first.querySelector("img")).toHaveAttribute("src", "/api/invoice-notes/images/3?size=thumb");
    await userEvent.click(first);
    const viewer = await screen.findByRole("dialog", { name: "صورة 1 من 2" });
    expect(within(viewer).getByRole("img")).toHaveAttribute("src", "/api/invoice-notes/images/3?size=full");
    expect(viewer).toHaveTextContent("1600×1200 · 176 KB");
    await userEvent.click(within(viewer).getByRole("button", { name: "التالية" }));
    expect(await screen.findByRole("dialog", { name: "صورة 2 من 2" })).toBeInTheDocument();
    expect(within(screen.getByRole("dialog", { name: "صورة 2 من 2" })).getByRole("img"))
      .toHaveAttribute("src", "/api/invoice-notes/images/4?size=full");
    await userEvent.keyboard("{Escape}"); // closes the picture only, not the invoice under it
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /^صورة/ })).not.toBeInTheDocument());
    expect(screen.getByRole("dialog", { name: /فاتورة أحمد/ })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /فاتورة أحمد/ })).not.toBeInTheDocument());
    expect(screen.getByRole("dialog", { name: "سجل الأشهر" })).toBeInTheDocument(); // the list under it stays
  });

  it("an invoice with no note shows none", async () => {
    mockApi({ ...INVOICE_ROUTES, "GET /api/auth/me": ok(makeMe("viewer")), [NOTE_URL]: ok({ text: null, updated_at: null, images: [] }) });
    const dialog = await openInvoice();
    await within(dialog).findByText("2026-11-01 → 2026-12-01");
    expect(within(dialog).queryByRole("region", { name: "ملاحظة ومرفقات" })).not.toBeInTheDocument();
  });

  it("the owner writes why, adds a picture and deletes one, from the button by the dates", async () => {
    let note = { text: null as string | null, updated_at: null, images: [] as ReturnType<typeof pic>[] };
    const calls = mockApi({
      ...INVOICE_ROUTES,
      "GET /api/auth/me": ok(makeMe("admin")),
      [NOTE_URL]: () => ({ status: 200, body: note }),
      "PUT /api/invoice-notes": (init) => {
        note = { ...note, text: JSON.parse(String(init.body)).text };
        return { status: 200, body: note };
      },
      "POST /api/invoice-notes/images": () => {
        note = { ...note, images: [...note.images, pic(9)] };
        return { status: 201, body: pic(9) };
      },
      "DELETE /api/invoice-notes/images/9": () => {
        note = { ...note, images: [] };
        return { status: 204 };
      },
    });
    const dialog = await openInvoice();
    await within(dialog).findByText("2026-11-01 → 2026-12-01");
    expect(within(dialog).queryByRole("region", { name: "ملاحظة ومرفقات" })).not.toBeInTheDocument();
    const dates = within(dialog).getByRole("button", { name: "حفظ الفاتورة" }).parentElement!;
    await userEvent.click(within(dates).getByRole("button", { name: "إرفاق صورة وملاحظة" }));
    const card = await within(dialog).findByRole("region", { name: "ملاحظة ومرفقات" });
    await userEvent.type(within(card).getByLabelText("الملاحظة"), "قلّ العائد بسبب الصيانة");
    await userEvent.click(within(card).getByRole("button", { name: "حفظ الملاحظة" }));
    const put = await waitFor(() => { const c = calls.find((x) => x.method === "PUT"); expect(c).toBeTruthy(); return c!; });
    expect(JSON.parse(put.body!)).toEqual({ kind: "gpu", partner_id: 1, month: "2026-11", text: "قلّ العائد بسبب الصيانة" });
    expect(await within(card).findByText("قلّ العائد بسبب الصيانة")).toBeInTheDocument(); // back to reading

    await userEvent.click(within(card).getByRole("button", { name: "تعديل الملاحظة والصور" }));
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    const file = new File([new Uint8Array([137, 80, 78, 71, 1, 2, 3])], "shot.png", { type: "image/png" });
    await userEvent.upload(input, file);
    const post = await waitFor(() => { const c = calls.find((x) => x.method === "POST" && x.url === "/api/invoice-notes/images"); expect(c).toBeTruthy(); return c!; });
    const sent = JSON.parse(post.body!);
    expect(sent).toMatchObject({ kind: "gpu", partner_id: 1, month: "2026-11" });
    expect(atob(sent.data).charCodeAt(1)).toBe(80); // the picture itself, as base64
    expect(await within(card).findByRole("button", { name: "عرض الصورة 1" })).toBeInTheDocument();
    expect(card).toHaveTextContent("1 من 12 صور");

    await userEvent.click(within(card).getByRole("button", { name: "حذف الصورة 1" }));
    // asked first: a deleted picture can't be brought back
    const ask = await screen.findByRole("dialog", { name: "حذف الصورة 1؟" });
    expect(ask).toHaveTextContent("تُحذف الصورة نهائيًا");
    expect(calls.some((x) => x.method === "DELETE")).toBe(false);
    await userEvent.click(within(ask).getByRole("button", { name: "حذف" }));
    await waitFor(() => expect(calls.some((x) => x.method === "DELETE" && x.url === "/api/invoice-notes/images/9")).toBe(true));
    await waitFor(() => expect(within(card).queryByRole("button", { name: "عرض الصورة 1" })).not.toBeInTheDocument());

    // a picture pasted in is added too; what isn't a picture is left alone
    const paste = new Event("paste", { bubbles: true }) as Event & { clipboardData: unknown };
    paste.clipboardData = { files: [new File(["x"], "notes.txt", { type: "text/plain" })] };
    fireEvent(within(card).getByLabelText("الملاحظة"), paste);
    expect(calls.filter((x) => x.method === "POST" && x.url === "/api/invoice-notes/images")).toHaveLength(1);
  });
});

describe("invoice pictures in Settings", () => {
  it("says what they take and deletes them all after asking", async () => {
    let stored = { images: 5, notes: 2, bytes: 1_400_000 };
    const calls = mockApi({
      "GET /api/auth/me": ok(makeMe("admin")),
      "GET /api/settings": ok({ timezone: "Asia/Bahrain" }),
      "GET /api/settings/history": ok([]),
      "GET /api/fx-rates": ok([]),
      "GET /api/users": ok([makeMe("admin").user]),
      "GET /api/undo/last": ok({ last: null }),
      "GET /api/invoice-notes/storage": () => ({ status: 200, body: stored }),
      "DELETE /api/invoice-notes/images": () => {
        stored = { images: 0, notes: 0, bytes: 0 };
        return { status: 200, body: { deleted: 5 } };
      },
    });
    await renderApp("/settings?tab=general");
    const box = await screen.findByRole("region", { name: "صور الفواتير" });
    await waitFor(() => expect(box).toHaveTextContent("5 صورة في 2 فاتورة · تشغل 1.3 MB"));
    await userEvent.click(within(box).getByRole("button", { name: "مسح كل الصور" }));
    const ask = await screen.findByRole("dialog", { name: "مسح كل صور الفواتير؟" });
    expect(ask).toHaveTextContent("ستُحذف 5 صورة من كل الفواتير نهائيًا");
    expect(calls.some((x) => x.method === "DELETE")).toBe(false); // nothing until confirmed
    await userEvent.click(within(ask).getByRole("button", { name: "مسح كل الصور" }));
    await waitFor(() => expect(calls.some((x) => x.method === "DELETE" && x.url === "/api/invoice-notes/images")).toBe(true));
    expect(await screen.findByText("تم مسح 5 صورة.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "صور الفواتير" })).toHaveTextContent("لا توجد صور مرفقة بالفواتير."));
    expect(within(screen.getByRole("region", { name: "صور الفواتير" })).getByRole("button", { name: "مسح كل الصور" })).toBeDisabled();
  });
});
