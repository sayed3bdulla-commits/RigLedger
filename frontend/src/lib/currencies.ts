// The local currencies the settings card offers ready-made: every current currency the browser knows
// (ISO 4217, from Intl), with its names in English and Arabic, its signs and its decimal places. Picking
// one fills the form (every field still editable before saving); anything else is entered by hand
// ("custom"). The server checks the values again (PUT /api/settings/local_currency).

/** What PUT /api/settings/local_currency takes. */
export interface CurrencyFields {
  code: string; name_en: string; name_ar: string; symbol_en: string; symbol_ar: string;
  decimals: number; subunit_en: string | null; subunit_ar: string | null;
}

// Hand-checked names and signs where Intl's are less usual (Arabic names with their article, the signs
// people write); the rest comes from Intl as it is.
const KNOWN: CurrencyFields[] = [
  { code: "AED", name_en: "UAE dirhams", name_ar: "الدرهم الإماراتي", symbol_en: "Dh", symbol_ar: "د.إ", decimals: 2, subunit_en: "fils", subunit_ar: "فلس" },
  { code: "BHD", name_en: "Bahraini dinars", name_ar: "الدينار البحريني", symbol_en: "BD", symbol_ar: "د.ب", decimals: 3, subunit_en: "fils", subunit_ar: "فلس" },
  { code: "EGP", name_en: "Egyptian pounds", name_ar: "الجنيه المصري", symbol_en: "E£", symbol_ar: "ج.م", decimals: 2, subunit_en: "piastres", subunit_ar: "قرش" },
  { code: "EUR", name_en: "Euros", name_ar: "اليورو", symbol_en: "€", symbol_ar: "€", decimals: 2, subunit_en: "cents", subunit_ar: "سنت" },
  { code: "GBP", name_en: "British pounds", name_ar: "الجنيه الإسترليني", symbol_en: "£", symbol_ar: "£", decimals: 2, subunit_en: "pence", subunit_ar: "بنس" },
  { code: "JOD", name_en: "Jordanian dinars", name_ar: "الدينار الأردني", symbol_en: "JD", symbol_ar: "د.أ", decimals: 3, subunit_en: "fils", subunit_ar: "فلس" },
  { code: "KWD", name_en: "Kuwaiti dinars", name_ar: "الدينار الكويتي", symbol_en: "KD", symbol_ar: "د.ك", decimals: 3, subunit_en: "fils", subunit_ar: "فلس" },
  { code: "OMR", name_en: "Omani rials", name_ar: "الريال العماني", symbol_en: "RO", symbol_ar: "ر.ع", decimals: 3, subunit_en: "baisa", subunit_ar: "بيسة" },
  { code: "QAR", name_en: "Qatari riyals", name_ar: "الريال القطري", symbol_en: "QR", symbol_ar: "ر.ق", decimals: 2, subunit_en: "dirhams", subunit_ar: "درهم" },
  { code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س", decimals: 2, subunit_en: "halalas", subunit_ar: "هللة" },
  { code: "USD", name_en: "US dollars", name_ar: "الدولار الأمريكي", symbol_en: "$", symbol_ar: "$", decimals: 2, subunit_en: "cents", subunit_ar: "سنت" },
];

// Sub-unit names Intl doesn't give, for the currencies that are counted in hundredths of a named coin.
const SUBUNITS: Record<string, [string, string]> = {
  AUD: ["cents", "سنت"], CAD: ["cents", "سنت"], NZD: ["cents", "سنت"], SGD: ["cents", "سنت"], HKD: ["cents", "سنت"],
  CHF: ["centimes", "سنتيم"], INR: ["paise", "بيسة"], PKR: ["paisa", "بيسة"], CNY: ["fen", "فين"], BRL: ["centavos", "سنتافو"],
  MXN: ["centavos", "سنتافو"], ZAR: ["cents", "سنت"], TRY: ["kuruş", "قرش"], RUB: ["kopeks", "كوبيك"], NGN: ["kobo", "كوبو"],
  MAD: ["centimes", "سنتيم"], TND: ["millimes", "مليم"], DZD: ["centimes", "سنتيم"], LYD: ["dirhams", "درهم"], IQD: ["fils", "فلس"],
};

const clean = (s: string) => s.replace(/[\u200e\u200f\u061c\u00a0]/g, " ").trim();

/** One currency as Intl describes it; null for one Intl can't name. */
function fromIntl(code: string, enNames: Intl.DisplayNames, arNames: Intl.DisplayNames): CurrencyFields | null {
  try {
    const en = new Intl.NumberFormat("en", { style: "currency", currency: code, currencyDisplay: "name" });
    // The plural ("Indian rupees"), as the panel's sentences use it.
    const plural = en.formatToParts(2).find((p) => p.type === "currency")?.value ?? enNames.of(code) ?? code;
    const sign = (lang: string) => clean(new Intl.NumberFormat(lang, { style: "currency", currency: code, currencyDisplay: "narrowSymbol" })
      .formatToParts(1).find((p) => p.type === "currency")?.value ?? code);
    const decimals = Math.min(3, en.resolvedOptions().maximumFractionDigits ?? 2);
    const sub = decimals > 0 ? SUBUNITS[code] : undefined;
    return {
      code, name_en: plural.charAt(0).toUpperCase() + plural.slice(1), name_ar: clean(arNames.of(code) ?? code),
      symbol_en: sign("en"), symbol_ar: sign("ar"), decimals, subunit_en: sub?.[0] ?? null, subunit_ar: sub?.[1] ?? null,
    };
  } catch {
    return null;
  }
}

let presets: CurrencyFields[] | null = null;

/** Every current currency, A–Z by code. Old and special codes (gold, test units, withdrawn currencies, whose
 *  English name carries a date or a bracket) are left out; "custom" still takes any three letters. */
export function currencyPresets(): CurrencyFields[] {
  if (presets) return presets;
  const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  const known = new Map(KNOWN.map((c) => [c.code, c]));
  let codes: string[] = [];
  try { codes = intl.supportedValuesOf?.("currency") ?? []; } catch { codes = []; }
  const out: CurrencyFields[] = [];
  try {
    const enNames = new Intl.DisplayNames(["en"], { type: "currency" });
    const arNames = new Intl.DisplayNames(["ar"], { type: "currency" });
    for (const code of codes) {
      if (known.has(code)) continue;
      const name = enNames.of(code) ?? "";
      if (/[\d()]/.test(name) || (code.startsWith("X") && !["XAF", "XCD", "XOF", "XPF"].includes(code))) continue;
      const c = fromIntl(code, enNames, arNames);
      if (c) out.push(c);
    }
  } catch {
    /* no DisplayNames: the hand-checked list alone */
  }
  presets = [...KNOWN, ...out].sort((a, b) => a.code.localeCompare(b.code));
  return presets;
}

export const presetFor = (code: string) => currencyPresets().find((p) => p.code === code) ?? null;

/** A code the server takes: three letters A–Z. */
export const CODE_RE = /^[A-Z]{3}$/;
