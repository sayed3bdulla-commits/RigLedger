import { arabicReason } from "./serverReasons";
import type { TFunction } from "i18next";

import { ApiError } from "../api/client";
import type { Language } from "../i18n";
import { panelZone } from "./panel";

// Arabic UI, Western digits: financial figures stay unambiguous and copy-paste cleanly.
export function locale(lang: Language): string {
  return lang === "ar" ? "ar-BH-u-nu-latn" : "en-GB";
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

/** A loss worth showing in red: at least a cent once rounded. */
/** "2026-11" as the month's name and year in the reader's language. */
export function monthName(month: string, lang: Language): string {
  return new Intl.DateTimeFormat(locale(lang), { month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(`${month}-01T00:00:00Z`));
}

export const isLoss = (value: string | null | undefined) => Number(value ?? 0) <= -0.005;

/** Exact decimal string without trailing zeros ("0.100000000000000000" -> "0.1"). */
export function trimDecimal(value: string): string {
  return value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

/** Keep LTR runs (dates, codes) in order inside RTL sentences. */
/** The energy unit: KWH in Arabic (the owner's choice of 2026-11-28), kWh in English. */
export const kwhUnit = (lang: Language) => (lang === "ar" ? "KWH" : "kWh");

export const ltr = (text: string) => `⁦${text}⁩`;

/** Names joined the way the reader's language joins them: "A, B and C", "A وB". */
export function listText(items: string[], lang: Language): string {
  return new Intl.ListFormat(locale(lang), { style: "long", type: "conjunction" }).format(items);
}

export function formatPercent(value: string, lang: Language): string {
  return `${new Intl.NumberFormat(locale(lang), { maximumFractionDigits: 6 }).format(value as unknown as number)}%`;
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
        return t(`errors.${err.code}`);
      case "too_many_attempts":
        return t("errors.too_many_attempts", {
          minutes: Math.max(1, Math.ceil((err.retryAfterSeconds ?? 900) / 60)),
        });
      default:
        // 409/422 carry a human-readable reason from the server (e.g. shares not totalling 100).
        if ((err.status === 409 || err.status === 422) && err.code.includes(" ")) {
          return t("errors.rejected", { detail: t("errors.lang") === "ar" ? arabicReason(err.code) : err.code });
        }
        return t("errors.generic", { code: `${err.status} ${err.code}` });
    }
  }
  return t("errors.generic", { code: "client" });
}

/** The time here as `YYYY-MM-DDTHH:mm:ss`. toISOString alone gives UTC's: yesterday, just after midnight. */
export function localNow(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
}
