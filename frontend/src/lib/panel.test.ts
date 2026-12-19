import { describe, expect, it, vi } from "vitest";

import i18n from "../i18n";
import { axisTime, chartRows, dayNumber } from "../pages/demand/shared";
import { formatDateTime } from "./format";
import {
  applyPanelSettings, currencyCode, currencyWords, DEFAULT_CURRENCY, hasSubunit, isLocalCode, localCurrency, localDecimals, localIsUsd,
  panelZone, readCurrency, subunitFactor, usdPerLocal, validZone,
} from "./panel";
import { arabicReason } from "./serverReasons";

// The setup puts every test back on one fixed install (Asia/Bahrain, Bahraini dinars).
// GET /api/settings → local_currency (round 6): an install in Saudi riyals (2 places, halalas)…
const SAR = {
  code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س", decimals: 2,
  subunit_en: "halalas", subunit_ar: "هللة", subunit_factor: 100, is_usd: false,
  rate: { usd_per_unit: "0.2667", as_of: "2026-12-01T00:00:00Z", source: "manual" }, auto_rate: false, in_use: true,
};
// …and one that keeps everything in dollars.
const USD = {
  code: "USD", name_en: "US dollars", name_ar: "الدولار الأمريكي", symbol_en: "$", symbol_ar: "$", decimals: 2,
  subunit_en: "cents", subunit_ar: "سنت", subunit_factor: 100, is_usd: true, rate: null, auto_rate: false, in_use: false,
};
const ar = i18n.getFixedT("ar");
const en = i18n.getFixedT("en");
const point = (at: string) => ({ at, tier: null, demand_pct: "50", avg: "0.1", top25: "0.2" });

describe("the panel's time zone", () => {
  it("takes the server's zone, ignores one the browser doesn't know, and formats times in it", () => {
    expect(validZone("Asia/Bahrain")).toBe(true);
    expect(validZone("Mars/Base")).toBe(false);
    expect(validZone(42)).toBe(false);
    const iso = "2026-07-01T12:00:00Z";
    const bahrain = formatDateTime(iso, "en");
    expect(bahrain).toContain("15:00");
    expect(applyPanelSettings({ timezone: "Mars/Base" })).toBe(false);
    expect(panelZone()).toBe("Asia/Bahrain");
    expect(applyPanelSettings({ timezone: "America/New_York" })).toBe(true);
    expect(formatDateTime(iso, "en")).toContain("08:00"); // summer: UTC−4
    expect(formatDateTime("2026-01-15T12:00:00Z", "en")).toContain("07:00"); // winter: UTC−5
    expect(applyPanelSettings({ timezone: "America/New_York" })).toBe(false); // nothing new
  });

  it("re-draws every translated part when the zone or the currency changes", () => {
    const heard = vi.fn();
    i18n.on("languageChanged", heard);
    applyPanelSettings({ timezone: "Europe/London" });
    applyPanelSettings({ local_currency: SAR });
    applyPanelSettings({ timezone: "Europe/London", local_currency: SAR });
    i18n.off("languageChanged", heard);
    expect(heard).toHaveBeenCalledTimes(2);
  });

  it("counts calendar days in the panel's zone, daylight saving included", () => {
    applyPanelSettings({ timezone: "Europe/London" });
    // 25 Oct 2026, the night the clocks go back: 23:30 UTC is still the 25th in London (GMT),
    // where a fixed +3 h would have called it the 26th.
    expect(dayNumber("2026-10-25T23:30:00Z") - dayNumber("2026-10-25T00:30:00Z")).toBe(0);
    expect(dayNumber("2026-10-25T23:30:00Z", "Asia/Bahrain") - dayNumber("2026-10-25T00:30:00Z", "Asia/Bahrain")).toBe(1);
    // 29 Mar 2026, the clocks go forward: 23:30 UTC is already the 30th (BST).
    expect(dayNumber("2026-03-29T23:30:00Z") - dayNumber("2026-03-29T00:30:00Z")).toBe(1);
    // One point a day at local midnight across the change: no false gap, no lost day.
    const rows = chartRows([point("2026-03-28T00:00:00Z"), point("2026-03-29T00:00:00Z"), point("2026-03-29T23:00:00Z")], "180d");
    expect(rows.map((r) => r.at)).toEqual(["2026-03-28T00:00:00Z", "2026-03-29T00:00:00Z", "2026-03-29T23:00:00Z"]);
    const gap = chartRows([point("2026-03-27T00:00:00Z"), point("2026-03-29T23:00:00Z")], "180d");
    expect(gap.map((r) => r.at)).toEqual(["2026-03-27T00:00:00Z", null, null, "2026-03-29T23:00:00Z"]);
    expect(axisTime("2026-07-01T12:00:00Z", "24h", "en")).toBe("13:00");
  });
});

describe("the local currency", () => {
  it("starts neutral (US dollars only) until the server answers", () => {
    expect(DEFAULT_CURRENCY).toMatchObject({ code: "USD", is_usd: true, decimals: 2 });
  });

  it("reads as before with the tests' install (Bahraini dinars)", () => {
    expect(localCurrency().code).toBe("BHD");
    expect(ar("pay.col_tariff")).toBe("التعرفة (د.ب)");
    expect(en("pay.col_tariff")).toBe("Tariff (BD)"); // the English sign, not the code
    expect(ar("edits.subunit_kwh", { value: "10" })).toBe("10 فلس لكل KWH");
    expect(en("edits.subunit_kwh", { value: "10" })).toBe("10 fils per kWh");
    expect(ar("invoice.rate_v", { v: "2.65" })).toBe("1 د.ب = 2.65 دولار");
    expect(en("invoice.rate_v", { v: "2.65" })).toBe("1 BD = 2.65 USD");
    expect(ar("sale.local")).toBe("دينار");
    expect(en("electricity.page.bill_rate_note")).toBe("Dinars are turned into dollars at the stored rate on the period's last day.");
    expect(ar("invoice.note")).toContain("الكهرباء بالدينار البحريني بسعر الصرف المخزّن.");
    expect(en("invoice.note")).toContain("Electricity in Bahraini dinars at the stored rate.");
    expect(arabicReason("the currency is USD or the local currency")).toBe("العملة دولار أو دينار.");
    expect(arabicReason("no rate is stored for the local currency, so a bill in it can't be turned into USD"))
      .toBe("لا يوجد سعر صرف مخزَّن للدينار، فلا يمكن تحويل الفاتورة إلى دولار.");
    expect(currencyCode("LOCAL")).toBe("BHD");
    expect(currencyCode("BHD")).toBe("BHD"); // what servers before round 6 stored
    expect(hasSubunit()).toBe(true);
    expect(subunitFactor()).toBe(1000);
    expect(localDecimals()).toBe(3);
    expect(usdPerLocal("2.659574")).toBeCloseTo(2.659574);
    expect(usdPerLocal(null)).toBeNull(); // no rate known yet
    expect(localIsUsd()).toBe(false);
  });

  it("takes another install's currency from the server, everywhere its name is said", () => {
    expect(currencyWords(SAR)).toMatchObject({ lc: "SAR", lc_word_ar: "ريال", lc_indef_ar: "ريال سعودي", lc_one_en: "Saudi riyal", lc_word_en: "Riyals" });
    applyPanelSettings({ timezone: "Asia/Riyadh", local_currency: SAR });
    expect(ar("pay.col_tariff")).toBe("التعرفة (ر.س)");
    expect(en("pay.pd_tariff_value", { value: "0.02" })).toBe("0.02 SR per kWh");
    expect(ar("invoice.note")).toContain("الكهرباء بالريال السعودي");
    expect(en("electricity.page.bill_rate_note")).toMatch(/^Riyals are turned into dollars/);
    expect(arabicReason("the currency is USD or the local currency")).toBe("العملة دولار أو ريال.");
    expect(currencyCode("LOCAL")).toBe("SAR"); // the stored token shows as the install's own code
    expect(currencyCode("USD")).toBe("USD");
    // Two places, counted in halalas: the electricity price is typed per kWh in them.
    expect(localDecimals()).toBe(2);
    expect(hasSubunit()).toBe(true);
    expect(subunitFactor()).toBe(100);
    expect(ar("edits.subunit_kwh", { value: "18" })).toBe("18 هللة لكل KWH");
    expect(en("settings.quick.unit_sub")).toBe("halalas / kWh");
    expect(usdPerLocal()).toBeCloseTo(0.2667); // the settings' own rate
    expect(localCurrency().in_use).toBe(true);
    // A reply without a usable currency keeps the one there is.
    expect(applyPanelSettings({ local_currency: { code: "" } })).toBe(false);
    expect(localCurrency().code).toBe("SAR");
  });

  it("keeps everything in dollars when the local currency is the dollar", () => {
    applyPanelSettings({ local_currency: USD });
    expect(localIsUsd()).toBe(true);
    expect(usdPerLocal(null)).toBe(1); // no rate needed
    expect(currencyCode("LOCAL")).toBe("USD");
    expect(localDecimals()).toBe(2);
    expect(en("settings.quick.unit_sub")).toBe("cents / kWh");
  });

  it("reads a currency with no sub-unit, and an older server's answer", () => {
    // 0 places: no sub-unit, whatever the names say; the price is typed in the main unit.
    expect(readCurrency({ ...SAR, code: "JPY", decimals: 0, subunit_factor: null })).toMatchObject({ decimals: 0, subunit_factor: null });
    // No sub-unit name: none to count in.
    expect(readCurrency({ ...SAR, subunit_en: null, subunit_ar: null, subunit_factor: null })?.subunit_factor).toBeNull();
    // Before round 6: names only, the Arabic sign as label_ar, places from the code.
    expect(readCurrency({ code: "BHD", label_ar: "د.ب", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", subunit_en: "fils", subunit_ar: "فلس" }))
      .toMatchObject({ symbol_ar: "د.ب", decimals: 3, subunit_factor: 1000, is_usd: false });
    expect(readCurrency({ ...SAR, decimals: 7 })?.decimals).toBe(2); // out of range: the code's own
    expect(isLocalCode("LOCAL")).toBe(true);
    expect(isLocalCode("USD")).toBe(false);
  });
});
