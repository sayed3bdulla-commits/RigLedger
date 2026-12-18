import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import { overviewApi } from "../../api/overview";
import { useAuth } from "../../auth/AuthProvider";
import { PageHeader } from "../../components/ui/PageHeader";
import { useSection } from "../../section";
import { Capital } from "./Capital";
import { Fleet } from "./Fleet";
import { Hero } from "./Hero";
import { KpiStrip } from "./KpiStrip";
import { MonthList } from "./MonthList";
import { Partners } from "./Partners";
import { Projections } from "./Projections";
import { Pulse } from "./Pulse";
import { keys, REFRESH_MS } from "./shared";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

/** Which month list the address asks for: `?dues=<partner id>` (the partner card's link), `?dues`
 *  or `?dues=all` for every partner; an old `/dues?partner=<id>` arrives here as `?partner=<id>`. */
function monthsFor(params: URLSearchParams): { open: boolean; partner: number | null } {
  const raw = params.has("dues") ? params.get("dues") : params.get("partner");
  if (raw === null) return { open: false, partner: null };
  const id = Number(raw);
  return { open: true, partner: raw !== "" && raw !== "all" && Number.isInteger(id) && id > 0 ? id : null };
}

/** «نظرة عامة» (`/`), top to bottom as spec.md "Page 1": this month, what is left of the capital
 *  and the net from the start; income now; the week's pulse and the machines; the partners' table;
 *  the capital and its projects; what the current pace brings. Each block loads, fails and empties
 *  on its own, and every figure belongs to the side chosen in the header. */
export function OverviewPage() {
  const { t } = useTranslation();
  const { section } = useSection();
  const manage = useAuth().can("manage_partners");
  const [params, setParams] = useSearchParams();
  const months = monthsFor(params);
  const q = useQuery({ queryKey: keys.overview(section), queryFn: () => overviewApi.get(section), refetchInterval: REFRESH_MS });
  const data = q.data;
  const loading = q.isPending;

  const setMonths = (value: string | null) => {
    const next = new URLSearchParams(params);
    next.delete("partner");
    if (value === null) next.delete("dues");
    else next.set("dues", value);
    setParams(next, { replace: true });
  };

  return (
    <div className="ov">
      <PageHeader eyebrow={t("overviewPage.eyebrow")} title={t("overviewPage.title")} subtitle={t("overviewPage.subtitle")} />
      <ErrorAlert error={q.error} className="ov-alert" />
      <Hero data={data} loading={loading} />
      <KpiStrip data={data} loading={loading} />
      <div className="ov-row">
        <Pulse data={data} loading={loading} />
        <Fleet data={data} loading={loading} />
      </div>
      <Partners section={section} manage={manage}
        unassigned={data && { this_month: data.hero.month.unassigned_net, all: data.hero.lifetime.unassigned_net }} onMonths={() => setMonths("all")} />
      <Capital section={section} manage={manage} />
      <Projections data={data} loading={loading} />
      <MonthList opened={months.open} section={section} manage={manage} partnerId={months.partner}
        onClose={() => setMonths(null)} onShowAll={() => setMonths("all")} />
    </div>
  );
}
