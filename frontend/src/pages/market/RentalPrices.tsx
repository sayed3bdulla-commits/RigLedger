import type { Language } from "../../i18n";
import { locale } from "../../lib/format";
import { currencyCode, localDecimals } from "../../lib/panel";

export type Currency = "USD" | "LOCAL";
export const HOUR_PRESETS = [1, 24, 168, 720] as const;
export const NAMES: Record<string, string> = {
  clore: "Clore.ai", vast: "Vast.ai", akash: "Akash", simplepod: "SimplePod", nosana: "Nosana", verda: "Verda",
};

/** Prices in the chosen currency (USD, or the install's local one). The hourly price is rounded once
 * (to a tenth of a cent, or of the local currency's smallest unit) and every total is that shown price times the hours, so "$0.40 x 720" is $288.00. */
export function pricer(currency: Currency, rate: number | null, lang: Language) {
  const local = currency === "LOCAL";
  const cents = local ? localDecimals() : 2;
  const places = cents + 1;
  const per = (usd: number) => {
    const v = local && rate ? usd / rate : usd;
    return Math.round(v * 10 ** places) / 10 ** places;
  };
  const fmt = (v: number, max: number) => {
    const text = new Intl.NumberFormat(locale(lang), { minimumFractionDigits: cents, maximumFractionDigits: max }).format(v);
    return local ? `⁦${text} ${currencyCode("LOCAL")}⁩` : `⁦$${text}⁩`;
  };
  return {
    hour: (usd: number) => fmt(per(usd), places),
    total: (usd: number, hours: number) => fmt(per(usd) * hours, cents),
    less: (dear: number, cheap: number, hours: number) => fmt((per(dear) - per(cheap)) * hours, cents),
  };
}
