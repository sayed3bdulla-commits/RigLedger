import { useComputedColorScheme } from "@mantine/core";

export type Scheme = "light" | "dark";

/** Card or machine colours in a fixed order. Assign by ascending asset id within a section,
 *  never by rank, so a card keeps its colour on every chart. The same values are the --series-* CSS
 *  variables in styles.css (series.test.ts keeps the two equal); light ones are 3:1 or more on white. */
export const PALETTES: Record<Scheme, readonly string[]> = {
  light: ["#2a78d6", "#eb6834", "#179a6b", "#c48600", "#d65f8c", "#008300", "#6250d6", "#e34948"],
  dark: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767"],
};
/** The ninth series on folds into "Other". */
export const OTHER: Record<Scheme, string> = { light: "#848b9e", dark: "#6b7389" };

export const SERIES_SLOTS = PALETTES.light.length;

export function seriesColor(index: number, scheme: Scheme): string {
  return PALETTES[scheme][index] ?? OTHER[scheme];
}

/** A partner's colour: the palette first, then hues spread by the golden angle, so any number of
 *  partners each keep a colour of their own (a partner never folds into "Other", as a ninth machine
 *  does). Assign by ascending partner id, never by rank. Below zero (not found): the grey. */
export function partnerColor(index: number, scheme: Scheme): string {
  if (index < 0) return OTHER[scheme];
  const fixed = PALETTES[scheme][index];
  if (fixed) return fixed;
  const hue = Math.round(((index - SERIES_SLOTS) * 137.508 + 15) % 360);
  return scheme === "dark" ? `hsl(${hue} 62% 62%)` : `hsl(${hue} 62% 42%)`;
}

/** `seriesColor` for the scheme on screen now (dark until the page knows otherwise, like the panel's
 *  default), so a chart, its legend, the machine filter and a table dot agree. */
export function useSeriesColor(): (index: number) => string {
  const scheme = useComputedColorScheme("dark", { getInitialValueInEffect: false });
  return (index: number) => seriesColor(index, scheme);
}

/** `partnerColor` for the scheme on screen now. */
export function usePartnerColor(): (index: number) => string {
  const scheme = useComputedColorScheme("dark", { getInitialValueInEffect: false });
  return (index: number) => partnerColor(index, scheme);
}
