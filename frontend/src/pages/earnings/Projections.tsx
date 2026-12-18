import { Skeleton } from "@mantine/core";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { EarningsData, Pair } from "../../api/earnings";
import { Panel } from "../../components/ui/Panel";
import { RangePicker } from "../../components/ui/RangePicker";
import type { Language } from "../../i18n";
import { formatMoney, isLoss } from "../../lib/format";

type Basis = "current" | "recent";
const SPANS = ["d1", "d7", "d30", "year"] as const;

/** «توقعات الصافي»: the next 24 hours, 7 days, 30 days and a year, after electricity in large and
 *  before it in small; at the current pace or at the recent days' average. For the page's machines. */
export function Projections({ data }: { data: EarningsData["projections"] | undefined }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [basis, setBasis] = useState<Basis>("current");
  const view = data?.[basis];
  const recentDays = data?.recent.days ?? 0;
  const hint = basis === "current"
    ? t("earningsPage.proj.hint_current")
    : recentDays > 0 ? t("earningsPage.proj.hint_recent", { count: recentDays }) : t("earningsPage.proj.hint_recent_none");

  return (
    <Panel eyebrow={t("earningsPage.proj.eyebrow")}
      title={t("earningsPage.proj.title")} hint={hint} className="earn-proj"
      actions={
        <RangePicker<Basis> label={t("earningsPage.proj.basis")} value={basis} onChange={setBasis}
          options={[{ value: "current", label: t("earningsPage.proj.current") }, { value: "recent", label: t("earningsPage.proj.recent") }]} />
      }>
      <div className="earn-proj-grid">
        {SPANS.map((span) => <Cell key={span} label={t(`earningsPage.proj.${span}`)} pair={view?.[span]} lang={lang} />)}
      </div>
    </Panel>
  );
}

function Cell({ label, pair, lang }: { label: string; pair: Pair | undefined; lang: Language }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="earn-proj-cell" role="group" aria-labelledby={id}>
      <span id={id} className="earn-proj-label">{label}</span>
      {pair ? (
        <>
          <b className="earn-proj-net gp-num" data-negative={isLoss(pair.net) || undefined}>{formatMoney(pair.net, lang)}</b>
          <small className="earn-proj-gross">{t("earningsPage.proj.gross", { amount: formatMoney(pair.gross, lang) })}</small>
        </>
      ) : (
        <>
          <Skeleton height={24} width="70%" radius="sm" />
          <Skeleton height={10} width="50%" radius="sm" />
        </>
      )}
    </div>
  );
}
