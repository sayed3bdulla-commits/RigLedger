import { useTranslation } from "react-i18next";

import type { EstimateSource } from "../api/project";
import type { Language } from "../i18n";
import { formatMoney } from "../lib/format";

export type { EstimateSource };

/** The words for an estimate and, when known, where its hashrate came from:
 *  «تقديري · من الهاش الفعلي» / «تقديري · متوسط 3080 من Kryptex» / «تقديري · الهاش المدخل». */
export function estimateLabel(t: (key: string, opts?: Record<string, unknown>) => string,
                              source?: EstimateSource | null): string {
  if (!source) return t("common.estimate");
  if (source.source === "reference") {
    const model = source.model ?? "";
    return source.site ? t("common.estimate_reference", { model, site: source.site })
      : t("common.estimate_reference_nosite", { model });
  }
  return t(`common.estimate_${source.source}`);
}

/** The one source every estimated figure in a sum shares, else none (the sum is then labelled
 *  «تقديري» alone). */
export function sharedSource(sources: (EstimateSource | null | undefined)[]): EstimateSource | null {
  const known = sources.filter((s): s is EstimateSource => !!s);
  if (!known.length || known.length !== sources.length) return null;
  const key = (s: EstimateSource) => `${s.source}|${s.model ?? ""}|${s.site ?? ""}`;
  return known.every((s) => key(s) === key(known[0])) ? known[0] : null;
}

/** The shared source of the machines whose part of a page's "per day" sum is estimated. */
export function stripSource(data: { machine_per_day_estimate?: string[];
                                    machine_per_day_estimate_source?: Record<string, EstimateSource | null> }) {
  const ids = data.machine_per_day_estimate ?? [];
  return sharedSource(ids.map((id) => data.machine_per_day_estimate_source?.[id]));
}

/** The word «تقديري» / "estimate" beside a figure estimated from a machine's hashrate
 *  (spec 2026-11-27, Part 2), saying briefly where the hashrate came from when it is known.
 *  Real data only: every estimate carries it. */
export function EstimateTag({ source }: { source?: EstimateSource | null }) {
  const { t } = useTranslation();
  return (
    <span className="estimate-tag" title={t("common.estimate_hint")}>
      {estimateLabel(t, source)}
    </span>
  );
}

/** Whether a figure carries an estimated part worth a label (a cent or more). */
export const hasEstimate = (usd: string | number | null | undefined) => Number(usd ?? 0) >= 0.005;

/** Under a figure that includes mining estimated from an entered hashrate: «منها تقديري $X»
 *  (nothing when there is none). */
export function EstimatePart({ usd }: { usd: string | number | null | undefined }) {
  const { t, i18n } = useTranslation();
  const value = Number(usd ?? 0);
  if (!(value >= 0.005)) return null;
  return (
    <div className="estimate-part" title={t("common.estimate_hint")}>
      {t("common.estimated_part", { amount: formatMoney(value.toFixed(2), i18n.language as Language) })}
    </div>
  );
}
