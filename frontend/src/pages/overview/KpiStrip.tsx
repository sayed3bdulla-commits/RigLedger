import { useTranslation } from "react-i18next";

import type { OverviewData } from "../../api/overview";
import { KpiCard } from "../../components/ui/KpiCard";
import type { Language } from "../../i18n";
import { formatMoney, formatPrice } from "../../lib/format";

/** Income before electricity, as the machines bring it now and over the last day and week, and how
 *  many machines work. The sub lines say «الدخل» so no one reads them as profit. */
export function KpiStrip({ data, loading }: { data?: OverviewData; loading: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const k = data?.kpis;
  const stopped = k ? Math.max(k.machines - k.online, 0) : 0;
  return (
    <section className="gp-kpis ov-strip" aria-label={t("overviewPage.kpi.label")}>
      <KpiCard accent="blue" loading={loading} label={t("overviewPage.kpi.rate")} estimate={k?.per_hour != null && k.estimate}
        value={k?.per_hour != null ? <>{formatPrice(k.per_hour, lang)}<small className="ov-unit">{t("overviewPage.kpi.per_hour")}</small></> : null}
        sub={!k ? undefined : k.per_day != null ? t("overviewPage.kpi.rate_sub", { day: formatMoney(k.per_day, lang) }) : t(k.online > 0 ? "overviewPage.kpi.rate_unknown" : "overviewPage.kpi.rate_none")} />
      <KpiCard accent="green" loading={loading} label={t("overviewPage.kpi.d1")}
        value={k ? formatMoney(k.last_24h, lang) : null} sub={k ? t("overviewPage.kpi.income") : undefined} />
      <KpiCard accent="green" loading={loading} label={t("overviewPage.kpi.d7")}
        value={k ? formatMoney(k.last_7d, lang) : null} sub={k ? t("overviewPage.kpi.income") : undefined} />
      <KpiCard accent={stopped > 0 ? "amber" : "violet"} loading={loading} label={t("overviewPage.kpi.machines")}
        value={k ? `${k.online} / ${k.machines}` : null}
        sub={!k ? undefined : k.machines === 0 ? t("overviewPage.kpi.no_machines")
          : stopped > 0 ? t("overviewPage.kpi.stopped", { count: stopped }) : t("overviewPage.kpi.all_on")} />
    </section>
  );
}
