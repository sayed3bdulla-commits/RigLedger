import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { OTHER, PALETTES } from "./series";

// The chart colours live in two places (TS for recharts, CSS variables for the rest): kept equal here.
const css = readFileSync(resolve(__dirname, "../../styles.css"), "utf8");
const block = (selector: string) => {
  const at = css.indexOf(`${selector} {`);
  return css.slice(at, css.indexOf("}", at));
};
const vars = (text: string) => Object.fromEntries([...text.matchAll(/--series-(\w+):\s*(#[0-9a-f]{6})/gi)].map((m) => [m[1], m[2].toLowerCase()]));

/** WCAG relative-luminance contrast. */
function contrast(a: string, b: string): number {
  const lum = (hex: string) => {
    const [r, g, bl] = (hex.match(/\w\w/g) ?? []).map((x) => parseInt(x, 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

describe("chart colours", () => {
  it("are the same in styles.css and series.ts, light and dark", () => {
    for (const [scheme, selector] of [["light", ":root"], ["dark", ':root[data-mantine-color-scheme="dark"]']] as const) {
      const found = vars(block(selector));
      PALETTES[scheme].forEach((hex, i) => expect(found[String(i + 1)], `${scheme} ${i + 1}`).toBe(hex));
      expect(found.other).toBe(OTHER[scheme]);
    }
  });

  it("stand out from white at 3:1 or more in the light scheme (WCAG 1.4.11)", () => {
    for (const hex of [...PALETTES.light, OTHER.light]) expect(contrast(hex, "#ffffff"), hex).toBeGreaterThanOrEqual(3);
  });
});
