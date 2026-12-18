import i18n from "../i18n";

// What every install sets for itself and the server tells the panel (GET /api/settings): the time zone
// of its accounting days and its local currency. Until the answer arrives the browser's own zone and
// the server's defaults (Bahraini dinars) stand in. Kept here, outside React, so the plain formatting
// helpers read it; a change re-renders every translated part (see `applyPanelSettings`).

/** The server's `local_currency` (backend Settings.local_currency_names). The database keeps the code
 *  "BHD" for "the local currency" whatever it is; these are only the names shown. */
export interface LocalCurrency {
  code: string; label_ar: string; name_en: string; name_ar: string; subunit_en: string; subunit_ar: string;
}

export const DEFAULT_CURRENCY: LocalCurrency = {
  code: "BHD", label_ar: "د.ب", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", subunit_en: "fils", subunit_ar: "فلس",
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
/** The local currency's names (the server's, once read). */
export const localCurrency = () => currency;

/** The words the strings use for the local currency, from its names: `lc` the code, `lc_ar` the
 *  Arabic sign, `lc_name_ar`/`lc_name_en` the full names, `lc_word_ar` the bare noun ("دينار" from
 *  "الدينار البحريني"), `lc_indef_ar` the name without its articles ("دينار بحريني"), `lc_one_en` one
 *  unit ("Bahraini dinar"), `lc_word_en` the plural noun alone ("Dinars"), and the thousandth. */
export function currencyWords(c: LocalCurrency): Record<string, string> {
  const indef = c.name_ar.split(/\s+/).filter(Boolean).map((w) => w.replace(/^ال/, ""));
  const enWords = c.name_en.split(/\s+/).filter(Boolean);
  const last = enWords.at(-1) ?? c.code;
  return {
    lc: c.code, lc_ar: c.label_ar || c.code, lc_name_ar: c.name_ar || c.code, lc_name_en: c.name_en || c.code,
    lc_word_ar: indef[0] ?? c.code, lc_indef_ar: indef.join(" ") || c.code,
    lc_one_en: c.name_en.replace(/s$/, "") || c.code, lc_word_en: last.charAt(0).toUpperCase() + last.slice(1),
    lc_sub_ar: c.subunit_ar, lc_sub_en: c.subunit_en,
  };
}

function setWords(c: LocalCurrency) {
  // In place: the translator reads this same options object on every call.
  if (i18n.options.interpolation) i18n.options.interpolation.defaultVariables = currencyWords(c);
}
setWords(currency);

function readCurrency(raw: unknown): LocalCurrency | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.code !== "string" || !r.code) return null;
  const text = (k: keyof LocalCurrency) => (typeof r[k] === "string" ? (r[k] as string) : "");
  return { code: r.code, label_ar: text("label_ar"), name_en: text("name_en"), name_ar: text("name_ar"),
    subunit_en: text("subunit_en"), subunit_ar: text("subunit_ar") };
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

/** Back to the defaults (tests; a new sign-in reads the server again). */
export function resetPanelSettings(timezone = browserZone()): void {
  zone = validZone(timezone) ? timezone : "UTC";
  currency = DEFAULT_CURRENCY;
  setWords(currency);
}

/** The code the database and the API keep for the local currency, whatever it really is. */
export const STORED_CODE = "BHD";

/** A currency code for reading: the stored "BHD" shows as the install's own code (SAR, AED…). */
export const currencyCode = (code: string) => (code === STORED_CODE ? currency.code : code);

/** Whether the local currency has a thousandth worth naming (fils); an empty name on the server hides it. */
export const hasSubunit = () => !!(currency.subunit_en || currency.subunit_ar);
