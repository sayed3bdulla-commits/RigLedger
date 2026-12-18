import { describe, expect, it, vi } from "vitest";

import i18n from "../i18n";
import { axisTime, chartRows, dayNumber } from "../pages/demand/shared";
import { formatDateTime } from "./format";
import { applyPanelSettings, currencyCode, currencyWords, DEFAULT_CURRENCY, hasSubunit, localCurrency, panelZone, validZone } from "./panel";
import { arabicReason } from "./serverReasons";

// The setup puts every test back on the server's defaults (Asia/Bahrain, Bahraini dinars).
const SAR = { code: "SAR", label_ar: "ر.س", name_en: "Saudi riyals", name_ar: "الريال السعودي", subunit_en: "", subunit_ar: "" };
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
  it("reads as before with the server's defaults (Bahraini dinars)", () => {
    expect(localCurrency()).toEqual(DEFAULT_CURRENCY);
    expect(ar("rent.bhd")).toBe("دينار بحريني (BHD)");
    expect(en("rent.bhd")).toBe("Bahraini dinar (BHD)");
    expect(ar("rent.bhd_rate", { rate: "0.377", at: "x" })).toBe("الدولار = 0.377 دينار (سعر الصرف المسجّل x).");
    expect(ar("pay.col_tariff")).toBe("التعرفة (د.ب)");
    expect(en("pay.col_tariff")).toBe("Tariff (BHD)");
    expect(ar("edits.fils_kwh", { value: "10" })).toBe("10 فلس لكل KWH");
    expect(en("edits.fils_kwh", { value: "10" })).toBe("10 fils per KWH");
    expect(ar("invoice.rate_v", { v: "2.65" })).toBe("1 د.ب = 2.65 دولار");
    expect(ar("sale.bhd")).toBe("دينار");
    expect(en("electricity.page.bill_rate_note")).toBe("Dinars are turned into dollars at the stored rate on the period's last day.");
    expect(ar("invoice.note")).toContain("الكهرباء بالدينار البحريني بسعر الصرف المخزّن.");
    expect(en("invoice.note")).toContain("Electricity in Bahraini dinars at the stored rate.");
    expect(arabicReason("the currency is USD or BHD")).toBe("العملة دولار أو دينار.");
    expect(arabicReason("no BHD rate is stored, so a BHD bill can't be turned into USD"))
      .toBe("لا يوجد سعر صرف مخزَّن للدينار، فلا يمكن تحويل الفاتورة إلى دولار.");
    expect(currencyCode("BHD")).toBe("BHD");
    expect(hasSubunit()).toBe(true);
  });

  it("takes another install's currency from the server, everywhere its name is said", () => {
    expect(currencyWords(SAR)).toMatchObject({ lc: "SAR", lc_word_ar: "ريال", lc_indef_ar: "ريال سعودي", lc_one_en: "Saudi riyal", lc_word_en: "Riyals" });
    applyPanelSettings({ timezone: "Asia/Riyadh", local_currency: SAR });
    expect(ar("rent.bhd")).toBe("ريال سعودي (SAR)");
    expect(en("rent.bhd")).toBe("Saudi riyal (SAR)");
    expect(ar("pay.col_tariff")).toBe("التعرفة (ر.س)");
    expect(en("pay.pd_tariff_value", { value: "0.02" })).toBe("0.02 SAR per kWh");
    expect(ar("invoice.note")).toContain("الكهرباء بالريال السعودي");
    expect(en("electricity.page.bill_rate_note")).toMatch(/^Riyals are turned into dollars/);
    expect(arabicReason("the currency is USD or BHD")).toBe("العملة دولار أو ريال.");
    expect(currencyCode("BHD")).toBe("SAR"); // the stored code shows as the install's own
    expect(currencyCode("USD")).toBe("USD");
    expect(hasSubunit()).toBe(false);
    // A reply without a usable currency keeps the one there is.
    expect(applyPanelSettings({ local_currency: { code: "" } })).toBe(false);
    expect(localCurrency().code).toBe("SAR");
  });
});
