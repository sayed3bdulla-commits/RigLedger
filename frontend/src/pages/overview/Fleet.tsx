import { Skeleton } from "@mantine/core";
import { useTranslation } from "react-i18next";

import type { OverviewData } from "../../api/overview";
import { Panel } from "../../components/ui/Panel";
import { SourceTag, StatusDot } from "../../components/ui/StatusDot";
import type { Language } from "../../i18n";
import { sinceText } from "../../layout/AppLayout";
import { formatPrice } from "../../lib/format";

/** «صحة الأجهزة»: each machine with its state, where its money comes from and what it brings an
 *  hour now. Stopped ones first, so a problem is the first thing seen. */
export function Fleet({ data, loading }: { data?: OverviewData; loading: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const fleet = data?.fleet ?? [];
  // A stable sort: the server's order stays within each group.
  const sorted = [...fleet].sort((a, b) => Number(b.state === "stopped") - Number(a.state === "stopped"));
  const now = Date.now();
  const k = data?.kpis;
  return (
    <Panel className="ov-fleet" eyebrow={t("overviewPage.fleet.eyebrow")} title={t("overviewPage.fleet.title")}
      actions={k && k.machines > 0 ? <span className="gp-hint">{t("overviewPage.fleet.count", { online: k.online, machines: k.machines })}</span> : undefined}>
      {loading ? <Skeleton height={190} radius="md" /> : sorted.length === 0 ? <p className="gp-hint ov-empty">{t(data ? "overviewPage.fleet.empty" : "overviewPage.failed")}</p> : (
        <ul className="ov-fleet-list" aria-label={t("overviewPage.fleet.title")}>
          {sorted.map((m) => (
            <li key={m.key} data-state={m.state}>
              <StatusDot state={m.state} label={false} />
              <span className="ov-fleet-name">
                <b dir="auto">{m.name}</b>
                <small>
                  {t(`ui.state.${m.state}`)}
                  {m.state === "stopped" && m.since && <> · {sinceText(m.since, now, lang, t("header.just_now"))}</>}
                </small>
              </span>
              <SourceTag source={m.source} />
              <span className="ov-fleet-rate gp-num" dir="ltr">
                {m.per_hour != null ? <>{formatPrice(m.per_hour, lang)}<small className="ov-unit">{t("overviewPage.kpi.per_hour")}</small></> : "—"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
