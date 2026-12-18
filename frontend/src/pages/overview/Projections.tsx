import { useTranslation } from "react-i18next";

import type { OverviewData } from "../../api/overview";
import { KpiCard } from "../../components/ui/KpiCard";
import type { Language } from "../../i18n";
import { formatMoney, isLoss } from "../../lib/format";

/** What the machines bring at the current pace: the next day and month before electricity, a day
 *  after it, and the machine that brings the most. */
export function Projections({ data, loading }: { data?: OverviewData; loading: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const p = data?.projections;
  const estimate = !!data?.kpis.estimate;
  // A rented machine's rate is its rent, whatever the others are.
  const topEstimate = estimate && data?.fleet.find((m) => m.key === p?.top?.key)?.source !== "clore";
  const money = (v: string | null | undefined) => (v == null ? null : formatMoney(v, lang));
  return (
    <section className="ov-projections" aria-labelledby="ov-projections-title">
      <div className="ov-section-head">
        <p className="gp-eyebrow">{t("overviewPage.projections.eyebrow")}</p>
        <h2 className="gp-panel-title" id="ov-projections-title">{t("overviewPage.projections.title")}</h2>
      </div>
      <div className="gp-kpis">
        <KpiCard accent="green" loading={loading} label={t("overviewPage.projections.day")} estimate={p?.day != null && estimate}
          value={money(p?.day)} sub={p ? t("overviewPage.projections.income") : undefined} />
        <KpiCard accent="green" loading={loading} label={t("overviewPage.projections.month")} estimate={p?.month != null && estimate}
          value={money(p?.month)} sub={p ? t("overviewPage.projections.income") : undefined} />
        <KpiCard accent="blue" loading={loading} label={t("overviewPage.projections.net_day")} estimate={p?.net_day != null && estimate}
          value={money(p?.net_day)} negative={isLoss(p?.net_day)} sub={p ? t("overviewPage.projections.after_power") : undefined} />
        <KpiCard accent="violet" loading={loading} label={t("overviewPage.projections.top")} estimate={!!p?.top && topEstimate} valueDir="auto"
          value={p?.top ? <span dir="auto">{p.top.name}</span> : null}
          sub={data && p ? (p.top ? t("overviewPage.projections.top_sub", { value: formatMoney(p.top.per_day, lang) }) : t(data.kpis.online > 0 ? "overviewPage.kpi.rate_unknown" : "overviewPage.projections.none")) : undefined} />
      </div>
    </section>
  );
}
