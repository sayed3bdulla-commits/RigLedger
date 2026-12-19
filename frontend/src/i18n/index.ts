import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import ar from "./ar.json";
import en from "./en.json";
import demandAr from "./pages/demand.ar.json";
import demandEn from "./pages/demand.en.json";
import earningsAr from "./pages/earnings.ar.json";
import earningsEn from "./pages/earnings.en.json";
import overviewAr from "./pages/overview.ar.json";
import overviewEn from "./pages/overview.en.json";
import saladAr from "./pages/salad.ar.json";
import saladEn from "./pages/salad.en.json";
import moneyAr from "./pages/money.ar.json";
import moneyEn from "./pages/money.en.json";
import machinesAr from "./pages/machines.ar.json";
import machinesEn from "./pages/machines.en.json";

export type Language = "ar" | "en";
const STORAGE_KEY = "lang";

/** Each page keeps its words in its own file under one root key (overviewPage, earningsPage,
 *  demandPage, saladUi), so the pages can be worked on apart; the shell, the menu, settings and the
 *  shared pieces stay in ar.json / en.json. A root already taken is never overwritten: the main file
 *  wins and i18n.test.ts fails on the clash. */
export const PAGE_FILES: Record<Language, Record<string, unknown>[]> = {
  ar: [overviewAr, earningsAr, demandAr, saladAr, moneyAr, machinesAr],
  en: [overviewEn, earningsEn, demandEn, saladEn, moneyEn, machinesEn],
};

export function mergeRoots(base: Record<string, unknown>, parts: Record<string, unknown>[]): Record<string, unknown> {
  const out: Record<string, unknown> = { ...base };
  for (const part of parts) {
    for (const [root, value] of Object.entries(part)) {
      if (!(root in out)) out[root] = value;
    }
  }
  return out;
}

export function directionOf(lang: Language): "rtl" | "ltr" {
  return lang === "ar" ? "rtl" : "ltr";
}

// Per-viewer convenience only; storage may be unavailable (private mode), so never required.
// English until the viewer picks Arabic (the owner, 2026-12-18: the panel is open source now).
export function storedLanguage(): Language {
  try {
    return localStorage.getItem(STORAGE_KEY) === "ar" ? "ar" : "en";
  } catch {
    return "en";
  }
}

export function rememberLanguage(lang: Language): void {
  try {
    localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    /* ignore */
  }
}

export function applyDocumentLanguage(lang: Language): void {
  document.documentElement.lang = lang;
  document.documentElement.dir = directionOf(lang);
  const name = i18n.getFixedT(lang)("app.name");
  if (name && name !== "app.name") document.title = name;
}

void i18n.use(initReactI18next).init({
  resources: {
    ar: { translation: mergeRoots(ar, PAGE_FILES.ar) },
    en: { translation: mergeRoots(en, PAGE_FILES.en) },
  },
  lng: storedLanguage(),
  fallbackLng: "en",
  interpolation: { escapeValue: false }, // React already escapes
});

export default i18n;
