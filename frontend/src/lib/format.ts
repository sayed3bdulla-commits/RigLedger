import { arabicReason } from "./serverReasons";
import type { TFunction } from "i18next";

import { ApiError } from "../api/client";
import type { Language } from "../i18n";
import { currencyCode, panelZone } from "./panel";

/** The reader's English: the browser's own English (en-US, en-IN…) when it has one, else British
 *  English. Dates and number grouping follow it; the words stay the panel's English. */
function englishLocale(): string {
  try {
    const own = (typeof navigator !== "undefined" ? [...(navigator.languages ?? []), navigator.language] : [])
      .find((l) => typeof l === "string" && /^en(-|$)/i.test(l));
    if (own) return Intl.DateTimeFormat.supportedLocalesOf(own)[0] ?? "en-GB";
  } catch {
    /* an odd tag: fall through */
  }
  return "en-GB";
}

// Arabic UI, Western digits: financial figures stay unambiguous and copy-paste cleanly. No region:
// the panel is for any Arabic reader.
export function locale(lang: Language): string {
  return lang === "ar" ? "ar-u-nu-latn" : englishLocale();
}

/** A calendar day ("2026-11-17") for reading, in the panel's locale: "17 Nov 2026". */
export function formatDay(day: string, lang: Language): string {
  return new Intl.DateTimeFormat(locale(lang), { dateStyle: "medium", timeZone: "UTC" }).format(new Date(`${day.slice(0, 10)}T00:00:00Z`));
}

/** A moment in the panel's time zone (the server's setting, daylight saving included). */
export function formatDateTime(iso: string, lang: Language, timeZone = panelZone()): string {
  return new Intl.DateTimeFormat(locale(lang), {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone,
  }).format(new Date(iso));
}

/** Display only: values stay exact decimal strings everywhere else. Rounds half away
 *  from zero to `digits` (the default "half_up" policy). */
export function formatMoney(value: string, lang: Language, digits = 2): string {
  const signed = value.trim().startsWith("-");
  const number = new Intl.NumberFormat(locale(lang), {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format((signed ? value.trim().slice(1) : value) as unknown as number); // Intl reads decimal strings exactly
  // A loss too small to show is not "-$0.00".
  const negative = signed && /[1-9]/.test(number);
  // Wrapped in Unicode LTR isolates so "-$1,234.50" keeps its order inside Arabic text
  // (the Arabic currency pattern renders as "US$" reordered by the bidi algorithm).
  return `⁦${negative ? "-" : ""}$${number}⁩`;
}

/** A coin's price in dollars: two decimals from a dollar up ("$84,000.00"); below it, three significant
 *  digits with trailing zeros dropped but never fewer than two decimals ("$0.0015", "$0.50"). */
export function formatPrice(value: string, lang: Language): string {
  const v = Math.abs(Number(value));
  if (!(v > 0 && v < 1)) return formatMoney(value, lang);
  const digits = Math.min(12, 2 - Math.floor(Math.log10(v)));
  const trimmed = (v.toFixed(digits).split(".")[1] ?? "").replace(/0+$/, "").length;
  return formatMoney(value, lang, Math.max(2, Math.min(digits, trimmed)));
}

/** A real but tiny amount reads "<$0.01" rather than looking like nothing was charged. */
export function formatCost(value: string, lang: Language): string {
  const amount = Math.abs(Number(value));
  return amount > 0 && amount < 0.005 ? "⁦<$0.01⁩" : formatMoney(value, lang);
}

/** H/s in the unit a person reads: "70.06 TH/s". */
export function formatHashrate(hashesPerSecond: string | null | undefined): string {
  const value = Number(hashesPerSecond ?? 0);
  if (!(value > 0)) return "—";
  const units = ["H/s", "KH/s", "MH/s", "GH/s", "TH/s", "PH/s", "EH/s"];
  const step = Math.min(units.length - 1, Math.floor(Math.log10(value) / 3));
  return ltr(`${(value / 1000 ** step).toFixed(2)} ${units[step]}`); // in order inside Arabic text
}

/** "2026-11" as the month's name and year in the reader's language. */
export function monthName(month: string, lang: Language): string {
  return new Intl.DateTimeFormat(locale(lang), { month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(`${month}-01T00:00:00Z`));
}

/** A loss worth showing in red: at least a cent once rounded. */
export const isLoss = (value: string | null | undefined) => Number(value ?? 0) <= -0.005;

/** Exact decimal string without trailing zeros ("0.100000000000000000" -> "0.1"). */
export function trimDecimal(value: string): string {
  return value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

/** The energy unit: KWH in Arabic (the owner's choice of 2026-11-28), kWh in English. */
export const kwhUnit = (lang: Language) => (lang === "ar" ? "KWH" : "kWh");

/** Keep LTR runs (dates, codes) in order inside RTL sentences. */
export const ltr = (text: string) => `⁦${text}⁩`;

/** Names joined the way the reader's language joins them: "A, B and C", "A وB". */
export function listText(items: string[], lang: Language): string {
  return new Intl.ListFormat(locale(lang), { style: "long", type: "conjunction" }).format(items);
}

/** The person closed the action-password question: nothing was done and nothing is wrong, so
 *  nothing is said (the owner, 2026-12-18). */
export const isCancelled = (err: unknown) => err instanceof ApiError && err.code === "action_cancelled";

/** What went wrong, in words; empty when the person only cancelled (see isCancelled), so a
 *  message built from it shows nothing. */
export function errorMessage(t: TFunction, err: unknown): string {
  if (isCancelled(err)) return "";
  if (err instanceof ApiError) {
    switch (err.code) {
      case "invalid_credentials":
      case "network_error":
      case "forbidden":
      case "kryptex_no_pool":
      case "project_archived":
      case "project_not_archived":
      case "project_deleted":
      case "project_archived_before":
      case "project_not_found":
      case "busy":
      case "sync_running":
      case "same_as_sign_in_password":
      case "owner_only":
        return t(`errors.${err.code}`);
      case "too_many_attempts": // wrong sign-in, action or current passwords alike
        return t("errors.too_many_attempts", { count: Math.max(1, Math.ceil((err.retryAfterSeconds ?? 900) / 60)) });
      case "sync_too_soon": // one pass a minute
        return t("errors.sync_too_soon", { count: Math.max(1, Math.ceil(err.retryAfterSeconds ?? 60)) });
      default:
        // 409/422 carry a human-readable reason from the server (e.g. shares not totalling 100).
        if ((err.status === 409 || err.status === 422) && err.code.includes(" ")) {
          // English reads the server's sentence, with the stored token LOCAL shown as the install's code.
          return t("errors.rejected", { detail: t("errors.lang") === "ar" ? arabicReason(err.code) : err.code.replace(/\bLOCAL\b/g, () => currencyCode("LOCAL")) });
        }
        return t("errors.generic", { code: `${err.status} ${err.code}` });
    }
  }
  return t("errors.generic", { code: "client" });
}

/** A stored void reason in words: the codes the server writes itself ("undone" by an undo,
 *  "fee_changed" when the fee rules replaced a fee), else the reason as the person typed it. */
export function voidReason(reason: string | null | undefined, t: (key: string) => string): string {
  if (reason === "undone") return t("moneyUi.reason_undone");
  if (reason === "fee_changed") return t("moneyUi.reason_fee_changed");
  return reason ?? "";
}

/** Today in the panel's time zone (its accounting days), `YYYY-MM-DD`: the default and the latest day
 *  of date fields, whatever the viewer's own clock says. */
export function todayInPanel(now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: panelZone(), year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}

// Arabic-Indic (٠–٩) and Persian (۰–۹) digits, as phone keyboards type them.
const EASTERN_DIGITS = /[\u0660-\u0669\u06F0-\u06F9]/g;

/** An amount as typed, made plain before it is checked: Arabic-Indic and Persian digits become 0–9, the
 *  Arabic decimal sign (٫) a dot, and a single comma with no dot ("0,25", a European keyboard) a dot.
 *  Anything else (thousands separators, letters) is left for the check to refuse. */
export function normalizeAmount(typed: string): string {
  const ascii = typed.trim()
    .replace(EASTERN_DIGITS, (d) => String(d.charCodeAt(0) & 0xf))
    .replace(/\u066B/g, ".")
    .replace(/\u066C/g, ",");
  return !ascii.includes(".") && (ascii.match(/,/g) ?? []).length === 1 ? ascii.replace(",", ".") : ascii;
}

/** The time here as `YYYY-MM-DDTHH:mm:ss`. toISOString alone gives UTC's: yesterday, just after midnight. */
export function localNow(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
}
