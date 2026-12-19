import "@testing-library/jest-dom/vitest";
import i18n from "../i18n";
import { readCurrency, resetPanelSettings, type LocalCurrency } from "../lib/panel";

import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// Every test starts on one fixed install: Bahrain's time and dinars (the tests were written against
// it), whatever the machine's own zone (CI runs in UTC), so dates and amounts read the same
// everywhere. The panel itself starts neutral (US dollars only) until the server answers.
export const TEST_CURRENCY = readCurrency({
  code: "BHD", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", symbol_en: "BD", symbol_ar: "د.ب",
  decimals: 3, subunit_en: "fils", subunit_ar: "فلس",
}) as LocalCurrency;
beforeEach(() => resetPanelSettings("Asia/Bahrain", TEST_CURRENCY));

// Dates and numbers in English follow the browser's English; the tests read British English.
Object.defineProperty(window.navigator, "language", { value: "en-GB", configurable: true });
Object.defineProperty(window.navigator, "languages", { value: ["en-GB"], configurable: true });

// The panel opens in English for a new viewer; the tests were written against the Arabic first
// screen, so they start there (renderApp picks the language per test).
void i18n.changeLanguage("ar");

// jsdom lacks these browser APIs that Mantine uses.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }),
});
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
window.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
window.HTMLElement.prototype.scrollIntoView = vi.fn();
// A Textarea that grows with its text waits for the fonts.
if (!("fonts" in document)) {
  Object.defineProperty(document, "fonts", {
    value: { addEventListener: vi.fn(), removeEventListener: vi.fn(), ready: Promise.resolve() },
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
