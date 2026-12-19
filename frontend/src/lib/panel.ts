import i18n from "../i18n";

// What every install sets for itself and the server tells the panel (GET /api/settings): the time zone
// of its accounting days and its local currency. Until the answer arrives the browser's own zone and
// a neutral currency (US dollars only, as a fresh install starts) stand in. Kept here, outside React, so the plain formatting
// helpers read it; a change re-renders every translated part (see `applyPanelSettings`).

/** The rate the panel knows for the local currency: dollars for one unit. */
export interface LocalRate {
  usd_per_unit: string; as_of: string | null; source: string | null;
  /** What kind of rate it is, when the server says: "peg" (the seed's fixed rate pegged to the dollar,
   *  its date a placeholder), "manual", "auto" or "usd". */
  kind?: string | null;
  /** The stored rate's id, for deleting one entered by mistake (none for the dollar). */
  id?: number | null;
}

/** A fixed rate pegged to the dollar (the seed of an install kept in dinars): shown as such, with no date. */
export const isPegRate = (rate: LocalRate | null | undefined) =>
  !!rate && (rate.kind === "peg" || (rate.source ?? "").startsWith("manual:peg"));

/** The server's `local_currency` (GET /api/settings, round 6): the install's own currency, chosen in
 *  Settings › General. The database and the API keep the token "LOCAL" for it whatever it really is
 *  (older servers said "BHD"); these are its real code, names, signs and decimals. */
export interface LocalCurrency {
  code: string; name_en: string; name_ar: string; symbol_en: string; symbol_ar: string;
  /** 0–3 places: the quantum of every local amount. */
  decimals: number;
  subunit_en: string; subunit_ar: string;
  /** 10^decimals when the currency has a named sub-unit (fils, halala, cents), else null. */
  subunit_factor: number | null;
  /** The install keeps everything in dollars: no second figure is shown. */
  is_usd: boolean;
  rate: LocalRate | null;
  /** The server fetches the rate once a day. */
  auto_rate: boolean;
  /** Amounts are stored in it already: its code and decimals can no longer change. */
  in_use: boolean;
}

/** Until the server answers: dollars only, no second figure (what a fresh install starts with). */
export const DEFAULT_CURRENCY: LocalCurrency = {
  code: "USD", name_en: "US dollars", name_ar: "الدولار الأمريكي", symbol_en: "$", symbol_ar: "$",
  decimals: 2, subunit_en: "cents", subunit_ar: "سنت", subunit_factor: 100, is_usd: true, rate: null, auto_rate: false, in_use: false,
};

/** A zone the browser knows; anything else is refused rather than breaking every date on the page. */
export function validZone(zone: unknown): zone is string {
  if (typeof zone !== "string" || !zone) return false;
  try {
    new Intl.DateTimeFormat("en", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

function browserZone(): string {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return validZone(zone) ? zone : "UTC";
}

let zone = browserZone();
let currency = DEFAULT_CURRENCY;

/** The time zone the panel shows times in (the server's, once read). */
export const panelZone = () => zone;
/** The local currency (the server's, once read). */
export const localCurrency = () => currency;

/** The words the strings use for the local currency, from its names: `lc` the code, `lc_ar` the
 *  Arabic sign, `lc_sym_en` the English sign, `lc_name_ar`/`lc_name_en` the full names, `lc_word_ar`
 *  the bare noun ("دينار" from "الدينار البحريني"), `lc_indef_ar` the name without its articles
 *  ("دينار بحريني"), `lc_one_en` one unit ("Bahraini dinar"), `lc_word_en` the plural noun alone
 *  ("Dinars"), and the sub-unit (`lc_sub_ar`/`lc_sub_en`: fils, halala, cents…). */
export function currencyWords(c: LocalCurrency): Record<string, string> {
  const indef = c.name_ar.split(/\s+/).filter(Boolean).map((w) => w.replace(/^ال/, ""));
  const enWords = c.name_en.split(/\s+/).filter(Boolean);
  const last = enWords.at(-1) ?? c.code;
  return {
    lc: c.code, lc_ar: c.symbol_ar || c.code, lc_sym_en: c.symbol_en || c.code,
    lc_name_ar: c.name_ar || c.code, lc_name_en: c.name_en || c.code,
    lc_word_ar: indef[0] ?? c.code, lc_indef_ar: indef.join(" ") || c.code,
    lc_one_en: c.name_en.replace(/s$/, "") || c.code, lc_word_en: last.charAt(0).toUpperCase() + last.slice(1),
    lc_sub_ar: c.subunit_ar || c.subunit_en, lc_sub_en: c.subunit_en || c.subunit_ar,
  };
}

function setWords(c: LocalCurrency) {
  // In place: the translator reads this same options object on every call.
  if (i18n.options.interpolation) i18n.options.interpolation.defaultVariables = currencyWords(c);
}
setWords(currency);

// Places for a currency when an older server sends no decimals.
const KNOWN_DECIMALS: Record<string, number> = { BHD: 3, KWD: 3, OMR: 3, JOD: 3, TND: 3, LYD: 3, IQD: 3, JPY: 0, KRW: 0 };

/** The server's `local_currency` as the panel keeps it (older shapes read too); null when unusable. */
export function readCurrency(raw: unknown): LocalCurrency | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.code !== "string" || !r.code) return null;
  const text = (k: string) => (typeof r[k] === "string" ? (r[k] as string) : "");
  const code = r.code.toUpperCase();
  const is_usd = r.is_usd === true || code === "USD";
  const given = typeof r.decimals === "number" && Number.isInteger(r.decimals) && r.decimals >= 0 && r.decimals <= 3 ? r.decimals : null;
  const decimals = given ?? (is_usd ? 2 : KNOWN_DECIMALS[code] ?? 2);
  const subunit_en = text("subunit_en");
  const subunit_ar = text("subunit_ar");
  // A sub-unit worth naming: places to count it in, and a name for it.
  const named = decimals > 0 && !!(subunit_en || subunit_ar) && r.subunit_factor !== null;
  const rr = r.rate && typeof r.rate === "object" ? (r.rate as Record<string, unknown>) : null;
  const usd = rr && (typeof rr.usd_per_unit === "string" || typeof rr.usd_per_unit === "number") && Number(rr.usd_per_unit) > 0
    ? String(rr.usd_per_unit) : null;
  return {
    code, name_en: text("name_en"), name_ar: text("name_ar"),
    // `label_ar`: the Arabic sign's name before round 6.
    symbol_en: text("symbol_en"), symbol_ar: text("symbol_ar") || text("label_ar"),
    decimals, subunit_en, subunit_ar, subunit_factor: named ? 10 ** decimals : null,
    is_usd,
    rate: usd ? {
      usd_per_unit: usd, as_of: typeof rr?.as_of === "string" ? rr.as_of : null, source: typeof rr?.source === "string" ? rr.source : null,
      ...(typeof rr?.kind === "string" ? { kind: rr.kind } : {}),
      ...(typeof rr?.id === "number" ? { id: rr.id } : {}),
    } : null,
    auto_rate: r.auto_rate === true, in_use: r.in_use === true,
  };
}

/** Takes the server's settings: its time zone (a bad one is ignored) and its local currency. When
 *  either changes, every translated part draws again (as on a language change) so dates and
 *  currency names follow. Returns whether anything changed. */
export function applyPanelSettings(settings: { timezone?: unknown; local_currency?: unknown } | null | undefined): boolean {
  let changed = false;
  if (validZone(settings?.timezone) && settings.timezone !== zone) {
    zone = settings.timezone;
    changed = true;
  }
  const next = readCurrency(settings?.local_currency);
  if (next && JSON.stringify(next) !== JSON.stringify(currency)) {
    currency = next;
    setWords(next);
    changed = true;
  }
  if (changed) i18n.emit("languageChanged", i18n.language);
  return changed;
}

/** Back to the defaults, or to a given zone and currency: the tests' starting point (test/setup.ts). */
export function resetPanelSettings(timezone = browserZone(), start: LocalCurrency = DEFAULT_CURRENCY): void {
  zone = validZone(timezone) ? timezone : "UTC";
  currency = start;
  setWords(currency);
}

/** The token the database and the API keep for the local currency, whatever it really is. */
export const STORED_CODE = "LOCAL";

/** Whether a currency value is the local currency's stored token ("BHD" is what servers before
 *  round 6 kept). */
export const isLocalCode = (code: string | null | undefined) => code === STORED_CODE || code === "BHD";

/** A currency code for reading: the stored "LOCAL" shows as the install's own code (BHD, SAR, AED…). */
export const currencyCode = (code: string) => (isLocalCode(code) ? currency.code : code);

/** Places the local currency is kept to (3 for dinars, 2 for riyals and dollars, 0 for yen). */
export const localDecimals = () => currency.decimals;

/** How many sub-units make one unit (1000 fils, 100 halala), or null when there is none worth naming. */
export const subunitFactor = () => currency.subunit_factor;

/** Whether the local currency has a sub-unit worth naming (fils, halala, cents). */
export const hasSubunit = () => currency.subunit_factor !== null;

/** The install keeps everything in dollars: a "local" figure would only repeat the dollar one. */
export const localIsUsd = () => currency.is_usd;

/** Dollars for one unit of the local currency: what the server sent with the figures, else the rate in
 *  the settings; 1 when the local currency is the dollar; null when no rate is known. */
export function usdPerLocal(fromServer?: string | number | null): number | null {
  if (currency.is_usd) return 1;
  const v = Number(fromServer ?? currency.rate?.usd_per_unit ?? Number.NaN);
  return v > 0 ? v : null;
}

/** The shortest password the server takes by default (PASSWORD_MIN_LENGTH); the server checks again and
 *  says so if an install asks for more. */
export const MIN_PASSWORD = 12;
