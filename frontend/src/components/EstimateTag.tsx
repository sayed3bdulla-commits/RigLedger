import { useTranslation } from "react-i18next";

import type { Language } from "../i18n";
import { formatMoney } from "../lib/format";

/** The word «تقديري» / "estimate" beside a figure that is not money received yet (a rate, an
 *  average); its tooltip says why. Real data only: every estimate carries it. */
export function EstimateTag() {
  const { t } = useTranslation();
  return <span className="estimate-tag" title={t("common.estimate_hint")}>{t("common.estimate")}</span>;
}

/** Whether a figure carries an estimated part worth a label (a cent or more). */
export const hasEstimate = (usd: string | number | null | undefined) => Number(usd ?? 0) >= 0.005;

/** Under a figure that includes an estimated part: «منها تقديري $X»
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
