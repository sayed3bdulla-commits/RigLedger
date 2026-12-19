import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import i18n from "../i18n";
import { sumDecimals } from "../api/partners";
import { errorMessage, formatMoney, listText, locale, normalizeAmount, todayInPanel } from "./format";
import { applyPanelSettings } from "./panel";

describe("decimal helpers", () => {
  it("sums decimal strings exactly", () => {
    expect(sumDecimals(["33.333333", "33.333333", "33.333334"], 6)).toBe("100");
    expect(sumDecimals(["0.1", "0.2"])).toBe("0.3"); // floats would give 0.30000000000000004
  });

  it("formats money from strings with Western digits in Arabic", () => {
    expect(formatMoney("1234.5", "ar")).toMatch(/1,234\.50/);
  });

  it("joins a list in the reader's language, not with a hard-coded Arabic comma", () => {
    expect(listText(["BTC", "ETH", "CLORE"], "en")).toBe("BTC, ETH and CLORE");
    expect(listText(["BTC", "ETH"], "ar")).toBe("BTC وETH");
    expect(listText(["BTC"], "ar")).toBe("BTC");
  });
});

describe("the reader's locale", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is Arabic with Western digits for no one country, and the browser's own English", () => {
    expect(locale("ar")).toBe("ar-u-nu-latn");
    vi.stubGlobal("navigator", { language: "en-US", languages: ["en-US", "en"] });
    expect(locale("en")).toBe("en-US");
    vi.stubGlobal("navigator", { language: "de-DE", languages: ["de-DE"] });
    expect(locale("en")).toBe("en-GB"); // no English in the browser: British English
  });
});

describe("today", () => {
  it("is the panel's day, not the viewer's", () => {
    const at = new Date("2026-12-19T22:30:00Z");
    applyPanelSettings({ timezone: "Pacific/Auckland" });
    expect(todayInPanel(at)).toBe("2026-12-20");
    applyPanelSettings({ timezone: "America/New_York" });
    expect(todayInPanel(at)).toBe("2026-12-19");
  });
});

describe("typed amounts", () => {
  it("reads Arabic-Indic and Persian digits, the Arabic decimal sign and a lone decimal comma", () => {
    expect(normalizeAmount("٠٫٢٥")).toBe("0.25");
    expect(normalizeAmount("۰٫۲۵")).toBe("0.25");
    expect(normalizeAmount(" 0,25 ")).toBe("0.25");
    expect(normalizeAmount("12.5")).toBe("12.5");
    expect(normalizeAmount("1,234.5")).toBe("1,234.5"); // a thousands separator stays, for the check to refuse
    expect(normalizeAmount("1,2,3")).toBe("1,2,3");
  });
});

describe("server refusals in English", () => {
  it("names the install's currency where the server wrote its stored token", () => {
    applyPanelSettings({ local_currency: { code: "EUR", name_en: "Euros", name_ar: "اليورو", symbol_en: "€", symbol_ar: "€", decimals: 2 } });
    const t = i18n.getFixedT("en");
    expect(errorMessage(t, new ApiError(422, "no exchange rate for LOCAL"))).toContain("no exchange rate for EUR");
  });
});

describe("the server's short answers, in words", () => {
  const ar = i18n.getFixedT("ar");
  const en = i18n.getFixedT("en");
  it("says the server is busy, a pass is running or too recent, and the action password may not be the sign-in one", () => {
    expect(errorMessage(ar, new ApiError(503, "busy"))).toBe("الخادم مشغول الآن. أعد المحاولة بعد قليل.");
    expect(errorMessage(en, new ApiError(503, "busy"))).toBe("The server is busy. Try again in a moment.");
    expect(errorMessage(ar, new ApiError(409, "sync_running"))).toBe("جمع البيانات يعمل الآن. انتظر حتى ينتهي.");
    expect(errorMessage(en, new ApiError(429, "sync_too_soon", 42))).toBe("The data was just collected. Try again in 42 s.");
    expect(errorMessage(ar, new ApiError(429, "sync_too_soon"))).toBe("جُمعت البيانات للتو. أعد المحاولة بعد 60 ثانية.");
    expect(errorMessage(en, new ApiError(422, "same_as_sign_in_password"))).toBe("The action password must differ from your sign-in password.");
    expect(errorMessage(ar, new ApiError(422, "same_as_sign_in_password"))).toBe("يجب أن تختلف كلمة السر عن كلمة مرور الدخول.");
    expect(errorMessage(en, new ApiError(403, "owner_only"))).toBe("Only the panel's owner can do this.");
  });

  it("speaks of attempts, not only sign-in, when too many were wrong", () => {
    expect(errorMessage(en, new ApiError(429, "too_many_attempts", 120))).toBe("Too many wrong attempts. Try again in 2 min.");
    expect(errorMessage(ar, new ApiError(429, "too_many_attempts", 120))).toBe("محاولات خاطئة كثيرة. أعد المحاولة بعد دقيقتين.");
  });
});
