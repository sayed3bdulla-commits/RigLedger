import { afterEach, describe, expect, it } from "vitest";

import ar from "./ar.json";
import en from "./en.json";
import i18n, { PAGE_FILES, applyDocumentLanguage, mergeRoots, storedLanguage } from "./index";

/** Every key path of a strings file, a plural's forms folded into one (Arabic has more forms). */
const paths = (o: Record<string, unknown>, prefix = ""): string[] =>
  Object.entries(o).flatMap(([k, v]) => (v && typeof v === "object"
    ? paths(v as Record<string, unknown>, `${prefix}${k}.`)
    : [`${prefix}${k.replace(/_(zero|one|two|few|many|other)$/, "")}`]));
const unique = (list: string[]) => [...new Set(list)].sort();

describe("strings", () => {
  it("gives each page file its own root, never one the main file or another page already has", () => {
    for (const lang of ["ar", "en"] as const) {
      const taken = new Set(Object.keys(lang === "ar" ? ar : en));
      for (const file of PAGE_FILES[lang]) {
        for (const root of Object.keys(file)) {
          expect(taken.has(root), `${lang}: ${root}`).toBe(false);
          taken.add(root);
        }
      }
    }
  });

  it("has the same keys in Arabic and English, in the main file and in every page file", () => {
    expect(unique(paths(ar))).toEqual(unique(paths(en)));
    PAGE_FILES.ar.forEach((file, i) => expect(unique(paths(file))).toEqual(unique(paths(PAGE_FILES.en[i]))));
  });

  it("serves the page files' words with the rest", () => {
    expect(i18n.getFixedT("ar")("overviewPage.title")).toBe("نظرة عامة");
    expect(i18n.getFixedT("en")("earningsPage.title")).toBe("Earnings & machines");
    expect(i18n.getFixedT("ar")("settings.tabs.links")).toBe("ربط المنصات");
  });

  it("never lets a page file replace a root that is already there", () => {
    expect(mergeRoots({ nav: { a: 1 } }, [{ nav: { b: 2 } }, { extra: 3 }])).toEqual({ nav: { a: 1 }, extra: 3 });
  });
});

describe("first language", () => {
  afterEach(() => localStorage.clear());

  it("is English, left to right, for a viewer who never chose one", () => {
    localStorage.clear();
    expect(storedLanguage()).toBe("en");
    applyDocumentLanguage(storedLanguage());
    expect(document.documentElement).toHaveAttribute("dir", "ltr");
    expect(document.documentElement).toHaveAttribute("lang", "en");
    expect(document.title).toBe("RigLedger");
  });

  it("keeps Arabic once it was chosen, and anything unknown falls back to English", () => {
    localStorage.setItem("lang", "ar");
    expect(storedLanguage()).toBe("ar");
    localStorage.setItem("lang", "fr");
    expect(storedLanguage()).toBe("en");
  });
});
