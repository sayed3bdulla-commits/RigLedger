import { useTranslation } from "react-i18next";

import type { Language } from "../i18n";
import { formatMoney } from "../lib/format";

/** Whether a figure carries a bill gap worth a label (a cent or more either way). */
export const hasBillGap = (usd: string | number | null | undefined) => Math.abs(Number(usd ?? 0)) >= 0.005;

/** Under a partner's electricity, net or owed that a real electricity bill moved (spec
 *  2026-11-27, Part 3): «تشمل فرق فاتورة الكهرباء $X», the part of the bill's gap in it (a
 *  negative one was credited back). Nothing when there is none. */
export function BillGapPart({ usd }: { usd: string | number | null | undefined }) {
  const { t, i18n } = useTranslation();
  const value = Number(usd ?? 0);
  if (!hasBillGap(value)) return null;
  return (
    <div className="estimate-part" title={t("common.bill_gap_hint")}>
      {t("common.bill_gap_part", { amount: formatMoney(value.toFixed(2), i18n.language as Language) })}
    </div>
  );
}
