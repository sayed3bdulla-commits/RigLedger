import { n } from "../../lib/figures";
import type { Section } from "../../section";

/** Every block of the page is read again each minute, like the old dashboard (one constant for the panel). */
export { REFRESH_MS } from "../../lib/figures";

/** The number in a decimal string (display only), shared with the rest of the panel. */
export { n };

/** A share as people say it: "40%", "33.3%". */
export const percentText = (v: number | string) => {
  const x = Number(v);
  return `${x.toFixed(Number.isInteger(x) ? 0 : 1)}%`;
};

/** Shown as an amount: a cent or more either way. */
export const shows = (v: string | number | null | undefined) => Math.abs(n(v)) >= 0.005;

/** Keep what is on screen while the next answer loads, but never one side's figures under the other
 *  (the side is the query key's third part). */
export const sameSide = (section: Section) =>
  <T,>(prev: T | undefined, prevQuery?: { queryKey: readonly unknown[] }) =>
    (prevQuery?.queryKey[2] === section ? prev : undefined);

/** The query keys this page shares with what is left of the old pages and the partner card, so one
 *  cache and one poll serve them and a change made elsewhere shows here. */
export const keys = {
  overview: (section: Section) => ["overview", "page", section] as const,
  statement: (section: Section, params: string) => ["partners", "statement", section, params] as const,
  dues: (section: Section) => ["dues", "months", section] as const,
  projects: (section: Section) => ["project", "overview", section] as const,
};
