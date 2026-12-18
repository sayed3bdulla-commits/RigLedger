import "@testing-library/jest-dom/vitest";
import i18n from "../i18n";
import { resetPanelSettings } from "../lib/panel";

import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// Every test starts with the server's defaults: Bahrain's time and dinars, whatever the machine's
// own zone (CI runs in UTC), so dates read the same everywhere.
beforeEach(() => resetPanelSettings("Asia/Bahrain"));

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
