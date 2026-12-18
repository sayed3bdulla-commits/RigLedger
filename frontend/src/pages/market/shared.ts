import type { MarketCard } from "../../api/market";
import type { Language } from "../../i18n";
import { formatMoney } from "../../lib/format";

/** Fewer cards than this across the platforms that say, and the share rented says little. */
const SMALL_SAMPLE = 10;
export const smallSample = (c: MarketCard) => c.demand_cards < SMALL_SAMPLE;

/** A price per card-hour: cents and a tenth, since most cards rent for well under a dollar. */
export function hourPrice(v: string | null, lang: Language) {
  return v === null ? "—" : formatMoney(v, lang, 3);
}
