import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { currencyPresets, presetFor } from "../../lib/currencies";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";

// Round 6: the install's own local currency, in Settings › General, and what follows it.
const ok = (body: unknown): Handler => () => ({ status: 200, body });

const BHD = {
  code: "BHD", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", symbol_en: "BD", symbol_ar: "د.ب", decimals: 3,
  subunit_en: "fils", subunit_ar: "فلس", subunit_factor: 1000, is_usd: false,
  rate: { usd_per_unit: "2.659574", as_of: "2026-12-01T09:00:00Z", source: "manual" }, auto_rate: false, in_use: false,
};
const SAR = {
  code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س", decimals: 2,
  subunit_en: "halalas", subunit_ar: "هللة", subunit_factor: 100, is_usd: false,
  rate: { usd_per_unit: "0.2667", as_of: "2026-12-01T09:00:00Z", source: "open.er-api" }, auto_rate: true, in_use: true,
};
const USD = {
  code: "USD", name_en: "US dollars", name_ar: "الدولار الأمريكي", symbol_en: "$", symbol_ar: "$", decimals: 2,
  subunit_en: "cents", subunit_ar: "سنت", subunit_factor: 100, is_usd: true, rate: null, auto_rate: false, in_use: false,
};

function routes(currency: unknown, extra: Record<string, Handler> = {}, localUsd: string | null = "2.65") {
  return {
    "GET /api/auth/me": ok(makeMe("admin")),
    "GET /api/sync/status": ok({ last_success_at: null, failing: 0, accounts: 0, clore_key_set: true }),
    "GET /api/integrations": ok([]),
    "GET /api/integrations/externals": ok([]),
    "GET /api/devices": ok([]),
    "GET /api/tariffs": ok([{ id: 4, kind: "gpu", effective_from: "2026-01-01", usd_per_kwh: "0.0265", notes: null, created_at: "2026-01-01T00:00:00Z" }]),
    "GET /api/electricity/overview?kind=gpu&days=30": ok({ local_usd: localUsd, bill: [], bill_due_usd: "0", bills: [] }),
    "GET /api/electricity/summary?kind=gpu": ok({ overhead_w: "60" }),
    "GET /api/partners": ok([]),
    "GET /api/users": ok([makeMe("admin").user]),
    "GET /api/settings": ok({ timezone: "Asia/Bahrain", display_currency: "LOCAL", local_currency: currency }),
    "GET /api/settings/history": ok([]),
    "GET /api/fx/latest": ok([]),
    "GET /api/undo/last": ok({ last: null }),
    "GET /api/invoice-notes/storage": ok({ images: 0, notes: 0, bytes: 0 }),
    ...extra,
  };
}

const card = () => screen.findByRole("region", { name: "العملة المحلية" });
const form = async () => within(await card()).findByRole("form", { name: "العملة المحلية" });
const sent = (calls: ReturnType<typeof mockApi>, url: string) => {
  const call = calls.find((c) => c.method === "PUT" && c.url === url);
  return call ? JSON.parse(call.body!) : undefined;
};

describe("the local currency card", () => {
  it("offers every current currency, A–Z, with names in both languages (custom stays)", () => {
    const list = currencyPresets();
    expect(list.length).toBeGreaterThan(100);
    expect(list.map((c) => c.code)).toEqual([...list.map((c) => c.code)].sort());
    expect(presetFor("INR")).toMatchObject({ name_en: "Indian rupees", decimals: 2, subunit_en: "paise" });
    expect(presetFor("JPY")).toMatchObject({ decimals: 0, subunit_en: null });
    expect(presetFor("BHD")).toMatchObject({ name_ar: "الدينار البحريني", decimals: 3 });
    expect(presetFor("XAU")).toBeNull(); // gold is no currency to keep accounts in
    expect(list.every((c) => c.name_ar && c.symbol_en && c.symbol_ar)).toBe(true);
  });

  it("opens the stored rate rounded to the field's 8 places, with no error, and a peg as a fixed rate without its date", async () => {
    const peg = { ...BHD, rate: { usd_per_unit: "2.659574468085106383", as_of: "2000-01-01T00:00:00Z", source: "manual:peg_0.376" } };
    mockApi(routes(peg));
    await renderApp("/settings?tab=general");
    const box = await card();
    const field = await within(box).findByRole("textbox", { name: /بالدولار|USD/ });
    expect(field).toHaveValue("2.65957447");
    expect(within(box).queryByText(/خانات عشرية/)).not.toBeInTheDocument();
    expect(box).toHaveTextContent("سعر ثابت مربوط بالدولار");
    expect(box).not.toHaveTextContent("2000");
    // A typed Arabic-Indic amount is read as digits.
    await userEvent.clear(field);
    await userEvent.type(field, "٢٫٦٦");
    expect(field).toHaveValue("2.66");
  });

  it("shows the currency in force and fills everything from a preset (riyals: 2 places, halalas)", async () => {
    const calls = mockApi(routes(BHD, { "PUT /api/settings/local_currency": ok({}) }));
    await renderApp("/settings?tab=general");
    const box = await card();
    expect(await within(box).findByText("الدينار البحريني")).toBeInTheDocument();
    expect(box).toHaveTextContent("1 BHD = 1,000 فلس");
    expect(box).toHaveTextContent("1 BHD = 2.659574 USD");
    const f = await form();
    // Nothing changed yet: nothing to save.
    expect(within(f).getByRole("button", { name: "حفظ" })).toBeDisabled();

    await userEvent.click(within(f).getByRole("combobox", { name: "العملة" }));
    await userEvent.click(await screen.findByRole("option", { name: "SAR · الريال السعودي", hidden: true }), { pointerEventsCheck: 0 });
    expect(within(f).getByRole("textbox", { name: "رمز العملة (3 أحرف)" })).toHaveValue("SAR");
    expect(within(f).getByRole("textbox", { name: "الاسم بالعربية" })).toHaveValue("الريال السعودي");
    expect(within(f).getByRole("textbox", { name: "الرمز بالعربية" })).toHaveValue("ر.س");
    expect(within(f).getByRole("textbox", { name: "اسم الجزء بالعربية" })).toHaveValue("هللة");
    expect(within(f).getByRole("radio", { name: "2" })).toBeChecked();
    expect(f).toHaveTextContent("1,234.50 ر.س");
    expect(f).toHaveTextContent("سعر الكهرباء يُكتب بالهللة لكل KWH");

    await userEvent.click(within(f).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency")).toBeDefined());
    expect(sent(calls, "/api/settings/local_currency")).toEqual(presetFor("SAR"));
  });

  it("enters a currency by hand; with no decimal places there is no sub-unit", async () => {
    const calls = mockApi(routes(BHD, { "PUT /api/settings/local_currency": ok({}) }));
    await renderApp("/settings?tab=general");
    const f = await form();
    await userEvent.click(within(f).getByRole("combobox", { name: "العملة" }));
    await userEvent.click(await screen.findByRole("option", { name: "عملة أخرى (مخصصة)", hidden: true }), { pointerEventsCheck: 0 });
    const code = within(f).getByRole("textbox", { name: "رمز العملة (3 أحرف)" });
    await userEvent.clear(code);
    await userEvent.type(code, "iqd");
    expect(code).toHaveValue("IQD");
    await userEvent.click(within(f).getByRole("radio", { name: "0" }));
    expect(within(f).getByRole("textbox", { name: "اسم الجزء بالعربية" })).toBeDisabled();
    expect(f).toHaveTextContent("سعر الكهرباء يُكتب بعملة IQD لكل KWH");
    await userEvent.click(within(f).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency")).toBeDefined());
    expect(sent(calls, "/api/settings/local_currency")).toMatchObject({ code: "IQD", decimals: 0, subunit_en: null, subunit_ar: null });
  });

  it("says why the code and the places are locked once amounts are stored, and still renames", async () => {
    const calls = mockApi(routes(SAR, { "PUT /api/settings/local_currency": ok({}) }));
    await renderApp("/settings?tab=general");
    const box = await card();
    expect(await within(box).findByText("مستخدمة")).toBeInTheDocument();
    const f = await form();
    expect(f).toHaveTextContent("توجد مبالغ مخزّنة بعملة SAR بالفعل، لذلك رمز العملة وعدد خاناتها العشرية مقفلان");
    expect(within(f).getByRole("combobox", { name: "العملة" })).toBeDisabled();
    expect(within(f).getByRole("textbox", { name: "رمز العملة (3 أحرف)" })).toBeDisabled();
    within(f).getAllByRole("radio").forEach((r) => expect(r).toBeDisabled());
    const name = within(f).getByRole("textbox", { name: "الاسم بالإنجليزية (بصيغة الجمع)" });
    expect(name).toBeEnabled();
    await userEvent.clear(name);
    await userEvent.type(name, "Riyals");
    await userEvent.click(within(f).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency")).toBeDefined());
    expect(sent(calls, "/api/settings/local_currency")).toMatchObject({ code: "SAR", decimals: 2, name_en: "Riyals" });
  });

  it("explains the server's refusal when the currency is already in use", async () => {
    mockApi(routes(BHD, {
      "PUT /api/settings/local_currency": () => ({ status: 409, body: { detail: "currency_in_use", message: "amounts are stored in the local currency", count: 4 } }),
    }));
    await renderApp("/settings?tab=general");
    const f = await form();
    await userEvent.click(within(f).getByRole("radio", { name: "2" }));
    await userEvent.click(within(f).getByRole("button", { name: "حفظ" }));
    expect(await within(f).findByRole("alert")).toHaveTextContent("توجد مبالغ مخزّنة بهذه العملة (4)، فلا يمكن تغيير رمزها أو خاناتها العشرية.");
  });

  it("saves a rate by hand and turns the daily rate on", async () => {
    const calls = mockApi(routes(BHD, {
      "PUT /api/settings/local_currency/rate": ok({}),
      "PUT /api/settings/local_currency/auto_rate": ok({}),
    }));
    await renderApp("/settings?tab=general");
    const rate = await within(await card()).findByRole("form", { name: "سعر الصرف" });
    const input = within(rate).getByRole("textbox", { name: "قيمة 1 BHD بالدولار الأمريكي" });
    expect(input).toHaveValue("2.659574");
    await userEvent.clear(input);
    await userEvent.type(input, "2.66");
    expect(rate).toHaveTextContent("1 USD = 0.37594 BHD");
    await userEvent.click(within(rate).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency/rate")).toEqual({ usd_per_unit: "2.66" }));
    await userEvent.click(within(await card()).getByRole("switch", { name: /^حدّث السعر تلقائيًا كل يوم/ }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency/auto_rate")).toEqual({ value: true }));
  });

  it("dates a rate from a past day, and deletes one entered by mistake after asking", async () => {
    const calls = mockApi(routes({ ...BHD, rate: { ...BHD.rate, id: 3, kind: "manual" } }, {
      "PUT /api/settings/local_currency/rate": ok({}),
      "DELETE /api/settings/local_currency/rate/3": ok({}),
    }));
    await renderApp("/settings?tab=general");
    const rate = await within(await card()).findByRole("form", { name: "سعر الصرف" });
    const input = within(rate).getByRole("textbox", { name: "قيمة 1 BHD بالدولار الأمريكي" });
    await userEvent.clear(input);
    await userEvent.type(input, "2.66");
    await userEvent.type(within(rate).getByLabelText("يسري من"), "2026-12-01");
    await userEvent.click(within(rate).getByRole("button", { name: "حفظ" }));
    await waitFor(() => expect(sent(calls, "/api/settings/local_currency/rate")).toEqual({ usd_per_unit: "2.66", applies_from: "2026-12-01" }));
    await userEvent.click(within(await card()).getByRole("button", { name: "حذف هذا السعر" }));
    const ask = await screen.findByRole("dialog");
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(ask).getByRole("button", { name: "احذف السعر" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/settings/local_currency/rate/3")).toBe(true));
  });

  it("says where an automatic rate came from", async () => {
    mockApi(routes(SAR));
    await renderApp("/settings?tab=general");
    const box = await card();
    await waitFor(() => expect(box).toHaveTextContent("تلقائي (open.er-api.com)"));
    expect(within(box).getByRole("switch", { name: /^حدّث السعر تلقائيًا كل يوم/ })).toBeChecked();
  });

  it("needs no rate and no second display currency when the local currency is the dollar", async () => {
    mockApi(routes(USD, {}, null));
    await renderApp("/settings?tab=general");
    const box = await card();
    await waitFor(() => expect(box).toHaveTextContent("العملة المحلية هي الدولار الأمريكي: لا حاجة لسعر صرف"));
    expect(within(box).queryByRole("form", { name: "سعر الصرف" })).not.toBeInTheDocument();
    const general = await screen.findByRole("table", { name: "الإعدادات العامة" });
    await waitFor(() => expect(within(general).queryByText("عملة العرض")).not.toBeInTheDocument());
  });

  it("reads in English too", async () => {
    mockApi(routes(SAR));
    await renderApp("/settings?tab=general", "en");
    const box = await screen.findByRole("region", { name: "Local currency" });
    expect(await within(box).findByText("Saudi riyals")).toBeInTheDocument();
    expect(box).toHaveTextContent("1 SAR = 100 halalas");
    expect(box).toHaveTextContent("Amounts are already stored in SAR");
  });
});

describe("the electricity price follows the local currency", () => {
  const price = async () => {
    const box = await screen.findByRole("region", { name: "البيانات والكهرباء" });
    return { box, input: within(box).getByRole("textbox", { name: "سعر الكهرباء" }) };
  };

  it("is typed in halalas when the currency is the riyal", async () => {
    const calls = mockApi(routes(SAR, { "POST /api/tariffs": ok({ id: 9 }) }, "0.2667"));
    await renderApp("/settings?tab=general");
    const { box, input } = await price();
    // $0.0265 at 0.2667 $/SAR = 0.0994 SAR = 9.936 halalas.
    await waitFor(() => expect(input).toHaveValue("9.936"));
    expect(box).toHaveTextContent("هللة / KWH");
    expect(box).not.toHaveTextContent("فلس");
    await userEvent.clear(input);
    await userEvent.type(input, "10{enter}");
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")).toBeDefined());
    // 10 halalas = 0.1 SAR, sent as typed (the server keeps it in riyals)
    expect(JSON.parse(calls.find((c) => c.method === "POST" && c.url === "/api/tariffs")!.body!)).toMatchObject({ amount: "0.1", currency: "LOCAL" });
  });

  it("is typed in the main unit when the currency has no decimal places", async () => {
    const IQD = { ...SAR, code: "IQD", name_en: "Iraqi dinars", name_ar: "الدينار العراقي", symbol_ar: "د.ع", decimals: 0, subunit_en: null, subunit_ar: null, subunit_factor: null, in_use: false };
    mockApi(routes(IQD, {}, "0.00076"));
    await renderApp("/settings?tab=general");
    const { box, input } = await price();
    await waitFor(() => expect(box).toHaveTextContent("IQD / KWH"));
    expect(input).toHaveValue("34.868421"); // $0.0265 / 0.00076
  });

  it("is in cents of a dollar, with no rate needed, when the currency is the dollar", async () => {
    mockApi(routes(USD, {}, null));
    await renderApp("/settings?tab=general");
    const { box, input } = await price();
    await waitFor(() => expect(input).toHaveValue("2.65"));
    expect(box).toHaveTextContent("سنت / KWH");
  });

  it("keeps dinars in fils, as before", async () => {
    mockApi(routes(BHD));
    await renderApp("/settings?tab=general");
    const { box, input } = await price();
    await waitFor(() => expect(input).toHaveValue("10"));
    expect(box).toHaveTextContent("فلس / KWH");
  });
});
