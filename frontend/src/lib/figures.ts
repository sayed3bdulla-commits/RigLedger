import { useComputedColorScheme } from "@mantine/core";

import type { HomeSeries } from "../api/home";
import { seriesColor, type Scheme } from "../components/ui/series";
import type { Language } from "../i18n";
import { locale, ltr } from "./format";

export const REFRESH_MS = 60_000;

export const useScheme = (): Scheme => useComputedColorScheme("light");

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
