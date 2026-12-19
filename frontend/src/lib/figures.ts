import { useComputedColorScheme } from "@mantine/core";
import { useEffect, useState } from "react";

import type { HomeSeries } from "../api/home";
import { seriesColor, type Scheme } from "../components/ui/series";
import type { Language } from "../i18n";
import { locale, ltr } from "./format";

/** How often a page's figures are read again. */
export const REFRESH_MS = 60_000;

/** Figures that line up in columns: same-width digits, never broken across lines. */
export const TABULAR = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;

/** A chart axis's tick labels (recharts `tick`). */
export const AXIS_TICK = { fontSize: 11, fill: "var(--gp-muted)" } as const;

/** A missing figure counts as nothing (display only). */
export const n = (v: string | number | null | undefined) => Number(v ?? 0);

export const useScheme = (): Scheme => useComputedColorScheme("light");

/** The time now, moved on every `every` ms, for "N minutes ago" texts and countdowns. */
export function useNow(every = 15_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), every);
    return () => window.clearInterval(id);
  }, [every]);
  return now;
}

/** Colour follows the entity (its fixed index), never its rank. */
export function colorOf(key: string, series: HomeSeries[], scheme: Scheme): string {
  const found = series.find((s) => s.key === key);
  return seriesColor(found ? found.index : series.length, scheme);
}

// The amounts carry at most 8 decimals and stay far below 1e6, so a float sum is off by less
// than 1e-9: fixed to 8 places it is the exact decimal again. Display only.
export const addDecimals = (values: string[]) => values.reduce((sum, v) => sum + Number(v), 0).toFixed(8);

export function formatNumber(value: string | number, lang: Language, digits = 0): string {
  return new Intl.NumberFormat(locale(lang), { minimumFractionDigits: digits, maximumFractionDigits: digits })
    .format(Number(value));
}
/** Isolated left-to-right, like formatMoney, so it keeps its order inside Arabic sentences. */
export const formatKwh = (value: string, lang: Language) => ltr(formatNumber(value, lang, 1));

/** A share as people say it: "60%", "33.3%" (whole numbers without a decimal). */
export const percentText = (v: string | number) => {
  const x = Number(v);
  return `${x.toFixed(Number.isInteger(x) ? 0 : 1)}%`;
};
